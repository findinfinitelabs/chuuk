"""wol_store: a page is kept once and read back; listings go stale, articles do not."""

from datetime import datetime, timedelta, timezone

import pytest

from src.core import wol_store

ARTICLE = "https://wol.jw.org/chk/wol/d/r303/lp-te/2024001"
SEARCH = "https://wol.jw.org/chk/wol/s/r303/lp-te?q=tong"
PAGE = "<html>" + "Jiowa a tongei aramas. " * 60 + "</html>"


class FakeCollection:
    def __init__(self):
        self.docs = {}
        self.indexes = []

    def create_index(self, field):
        self.indexes.append(field)

    def find_one(self, q):
        return self.docs.get(q["_id"])

    def update_one(self, q, update, upsert=False):
        self.docs.setdefault(q["_id"], {"_id": q["_id"]}).update(update["$set"])


@pytest.fixture
def col():
    c = FakeCollection()
    wol_store.configure(lambda: c)
    yield c
    wol_store.configure(None)


def test_without_a_collection_nothing_is_held():
    wol_store._get_collection = None
    assert wol_store.put(ARTICLE, PAGE) is False and wol_store.get(ARTICLE) is None


def test_a_page_is_kept_compressed_and_read_back(col):
    assert wol_store.put(ARTICLE + "#h=3", PAGE) is True
    assert wol_store.get(ARTICLE) == PAGE and wol_store.get(ARTICLE + "#p=9") == PAGE
    (doc,) = col.docs.values()
    assert doc["_id"].startswith("page:") and len(doc["gz"]) < len(PAGE) / 4
    assert col.indexes == ["talk_id"]  # a talk's images are still found without scanning pages


def test_articles_are_kept_for_good_and_listings_for_a_week(col):
    then = datetime(2026, 1, 1, tzinfo=timezone.utc)
    wol_store.put(ARTICLE, PAGE, now=then)
    wol_store.put(SEARCH, PAGE, now=then)
    later = then + timedelta(days=400)
    assert wol_store.get(ARTICLE, now=later) == PAGE
    assert wol_store.get(SEARCH, now=then + timedelta(days=6)) == PAGE
    assert wol_store.get(SEARCH, now=then + timedelta(days=8)) is None


def test_an_empty_answer_is_not_kept(col):
    assert wol_store.put(ARTICLE, "") is False and wol_store.put(ARTICLE, "<html></html>") is False
    assert col.docs == {}


def test_a_failing_database_is_a_miss_not_an_error():
    class Broken(FakeCollection):
        def find_one(self, q):
            raise RuntimeError("429")

        def update_one(self, *a, **k):
            raise RuntimeError("429")

    wol_store.configure(lambda: Broken())
    try:
        assert wol_store.get(ARTICLE) is None and wol_store.put(ARTICLE, PAGE) is False
    finally:
        wol_store._get_collection = None


def test_one_copy_per_article_however_it_was_linked(col):
    wol_store.put("https://wol.jw.org/chk/wol/d/r303/lp-te/2024001", PAGE)
    for other in (
        "https://wol.jw.org/chk/wol/d/r303/lp-te/2024001?q=tong&p=par",
        "http://wol.jw.org/chk/wol/d/r1/lp-te/2024001#h=12",
        "https://WOL.JW.ORG/chk/wol/d/r303/lp-te/2024001/",
    ):
        assert wol_store.get(other) == PAGE
    assert wol_store.get("https://wol.jw.org/en/wol/d/r1/lp-e/2024001") is None  # the English is its own page
    assert wol_store.canonical("https://wol.jw.org/chk/wol/b/r303/lp-te/nwt/40/5#study=discover") == "bible:chk:nwt:40:5"
    assert len(col.docs) == 1


def test_searches_are_kept_by_their_whole_address(col):
    wol_store.put(SEARCH, PAGE)
    assert wol_store.get(SEARCH + "&pg=2") is None and wol_store.get(SEARCH) == PAGE


def test_through_fetches_once_and_then_reads_the_copy(col):
    calls = []

    def fetch():
        calls.append(1)
        return PAGE

    assert wol_store.through(ARTICLE, fetch) == PAGE
    assert wol_store.through(ARTICLE + "#h=2", fetch) == PAGE
    assert len(calls) == 1


def test_through_passes_on_a_failure_and_keeps_nothing(col):
    assert wol_store.through(ARTICLE, lambda: None) is None
    with pytest.raises(RuntimeError):
        wol_store.through(ARTICLE, lambda: (_ for _ in ()).throw(RuntimeError("down")))
    assert col.docs == {}


def test_callers_wanting_the_same_page_at_once_share_one_request(col):
    import threading
    import time

    calls = []

    def fetch():
        calls.append(1)
        time.sleep(0.05)
        return PAGE

    got = []
    threads = [threading.Thread(target=lambda: got.append(wol_store.through(ARTICLE, fetch))) for _ in range(6)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert got == [PAGE] * 6 and len(calls) == 1


def test_a_recent_page_is_read_from_memory(col):
    wol_store.put(ARTICLE, PAGE)
    col.find_one = lambda q: (_ for _ in ()).throw(AssertionError("the database was asked"))
    assert wol_store.get(ARTICLE) == PAGE
