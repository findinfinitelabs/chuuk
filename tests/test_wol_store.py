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
    wol_store._get_collection = None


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
