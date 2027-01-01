"""My words: adding a word finds its other language, each word is a flashcard
on the Leitner boxes, and a day-by-day tally gives progress and a streak."""

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from flask import Flask

from src.api.learner import INTERVALS, LEARNED_BOX, create_blueprint, parse_list, streak
from test_learner import FakeCollection, _login_required

DICTIONARY = {"tong": ("tong", "love"), "love": ("tong", "love"), "help": ("álisi", "help")}


def _counterpart(text, language):
    hit = DICTIONARY.get(text.lower())
    if hit:
        return {"chuukese": hit[0], "english": hit[1], "source": "dictionary", "typed": language, "others": ["aninis"] if text == "help" else []}
    if text == "nothing":
        return None
    return {"chuukese": f"chk({text})", "english": text, "source": "claude", "typed": "en", "others": []}


@pytest.fixture
def site():
    clock = SimpleNamespace(now=datetime(2026, 12, 26, 12, tzinfo=timezone.utc))
    db = SimpleNamespace(db={"user_library": FakeCollection()})
    app = Flask(__name__)
    app.secret_key = "t"
    app.register_blueprint(create_blueprint(lambda: db, _login_required, lambda f: f(), lambda: clock.now, counterpart=_counterpart))

    def client(email):
        c = app.test_client()
        with c.session_transaction() as s:
            s.update(logged_in=True, user_email=email)
        return c

    return SimpleNamespace(app=app, client=client, clock=clock, db=db)


def test_needs_login(site):
    c = site.app.test_client()
    assert c.get("/api/my-words").status_code == 401
    assert c.post("/api/my-words", json={"text": "love"}).status_code == 401


def test_a_typed_word_gets_its_other_language_and_is_kept_once(site):
    me, other = site.client("me@x.org"), site.client("other@x.org")
    first = me.post("/api/my-words", json={"text": "love"})
    assert first.status_code == 201
    word = first.get_json()["word"]
    assert (word["chuukese"], word["english"], word["source"], word["box"]) == ("tong", "love", "dictionary", 0)
    again = me.post("/api/my-words", json={"text": "Tong"})
    assert again.status_code == 200 and again.get_json()["already"] is True
    listed = me.get("/api/my-words").get_json()
    assert len(listed["words"]) == 1 and listed["progress"]["total"] == 1 and listed["progress"]["due"] == 1
    assert other.get("/api/my-words").get_json()["words"] == []
    assert other.delete(f"/api/my-words/{word['id']}").status_code == 404


def test_other_chuukese_words_for_an_english_word_are_offered(site):
    word = site.client("me@x.org").post("/api/my-words", json={"text": "help", "language": "en"}).get_json()["word"]
    assert word["chuukese"] == "álisi" and word["others"] == ["aninis"]


def test_a_translation_is_marked_and_nothing_found_is_said(site):
    me = site.client("me@x.org")
    assert me.post("/api/my-words", json={"text": "spaceship"}).get_json()["word"]["source"] == "claude"
    assert me.post("/api/my-words", json={"text": "nothing"}).status_code == 404
    assert me.post("/api/my-words", json={}).status_code == 400


def test_both_sides_given_are_kept_as_they_are(site):
    word = site.client("me@x.org").post("/api/my-words", json={"chuukese": "ran annim", "english": "hello"}).get_json()["word"]
    assert (word["chuukese"], word["english"], word["source"]) == ("ran annim", "hello", "mine")


def test_knowing_a_word_moves_it_up_and_not_knowing_sends_it_back(site):
    me = site.client("me@x.org")
    wid = me.post("/api/my-words", json={"text": "love"}).get_json()["word"]["id"]
    for box in range(1, LEARNED_BOX + 1):
        got = me.post(f"/api/my-words/{wid}/answer", json={"correct": True}).get_json()["word"]
        assert got["box"] == box
        assert got["due"] == (site.clock.now + timedelta(days=INTERVALS[box])).isoformat()
    progress = me.get("/api/my-words").get_json()["progress"]
    assert progress["learned"] == 1 and progress["due"] == 0 and progress["reviews"] == LEARNED_BOX
    assert me.post(f"/api/my-words/{wid}/answer", json={"correct": False}).get_json()["word"]["box"] == 0
    assert site.client("other@x.org").post(f"/api/my-words/{wid}/answer", json={"correct": True}).status_code == 404


def test_a_word_can_be_corrected_but_not_into_one_already_held(site):
    me = site.client("me@x.org")
    love = me.post("/api/my-words", json={"text": "love"}).get_json()["word"]
    helped = me.post("/api/my-words", json={"text": "help"}).get_json()["word"]
    fixed = me.patch(f"/api/my-words/{helped['id']}", json={"english": "to help someone"}).get_json()["word"]
    assert fixed["english"] == "to help someone" and fixed["chuukese"] == "álisi" and fixed["source"] == "mine"
    assert me.patch(f"/api/my-words/{helped['id']}", json={"chuukese": "Tong"}).status_code == 409
    assert me.delete(f"/api/my-words/{love['id']}").status_code == 200


def test_progress_counts_days_and_a_streak(site):
    me = site.client("me@x.org")
    wid = me.post("/api/my-words", json={"text": "love"}).get_json()["word"]["id"]
    site.clock.now += timedelta(days=1)
    me.post(f"/api/my-words/{wid}/answer", json={"correct": True})
    progress = me.get("/api/my-words").get_json()["progress"]
    assert progress["streak"] == 2
    assert progress["days"][-1] == {"day": "2026-12-27", "reviews": 1, "right": 1, "added": 0}
    assert progress["days"][-2] == {"day": "2026-12-26", "reviews": 0, "right": 0, "added": 1}
    assert len(progress["days"]) == 14
    site.clock.now += timedelta(days=3)
    assert me.get("/api/my-words").get_json()["progress"]["streak"] == 0


def test_the_persons_own_date_is_used_when_it_is_believable(site):
    me = site.client("me@x.org")
    me.post("/api/my-words", json={"text": "love", "day": "2026-12-27"})  # already tomorrow where they are
    me.post("/api/my-words", json={"text": "help", "day": "2031-01-01"})  # not believable: the server's day
    days = {d["day"]: d["added"] for d in me.get("/api/my-words?day=2026-12-27").get_json()["progress"]["days"]}
    assert days["2026-12-27"] == 1 and days["2026-12-26"] == 1


def test_streak():
    days = {"2026-12-24": {"reviews": 2}, "2026-12-25": {"added": 1}, "2026-12-26": {"reviews": 0}}
    assert streak(days, "2026-12-26") == 2  # nothing yet today does not break it
    assert streak(days, "2026-12-27") == 0
    assert streak({}, "2026-12-26") == 0


def test_a_pasted_list_is_read_by_tab_dash_or_comma():
    text = "ran annim\thello\nkinisou - thank you\n\nfeiéch, blessed; happy\njust one side\nRan Annim\thi again\n"
    assert parse_list(text) == [("ran annim", "hello"), ("kinisou", "thank you"), ("feiéch", "blessed; happy")]
    assert parse_list("hello\tran annim", chuukese_first=False) == [("ran annim", "hello")]


def test_importing_a_list_adds_what_is_new(site):
    me = site.client("me@x.org")
    me.post("/api/my-words", json={"chuukese": "kinisou", "english": "thanks"})
    got = me.post("/api/my-words/import", json={"text": "ran annim\thello\nKinisou\tthank you\nfeiéch\tblessed"}).get_json()
    assert got == {"added": 2, "already": 1, "left_out": 0}
    listed = me.get("/api/my-words").get_json()
    assert listed["progress"]["total"] == 3 and {w["source"] for w in listed["words"]} == {"mine", "list"}
    assert me.post("/api/my-words/import", json={"text": "no pairs here"}).status_code == 400


def test_a_list_copied_from_a_flashcard_page_is_read_card_by_card():
    text = "Yes\nEwer\n\n\nGood Morning\nNessor Allim\n\n\nPronouns in Chuukese\nMe: Ngang, You: En\nImage: Pronouns in Chuukese\n\n\nlonely line\n\n\nSee you later\nSipwap Chu\n"
    assert parse_list(text, chuukese_first=False) == [
        ("Ewer", "Yes"), ("Nessor Allim", "Good Morning"), ("Me: Ngang, You: En", "Pronouns in Chuukese"), ("Sipwap Chu", "See you later"),
    ]


def test_a_pair_picked_from_the_dictionary_is_marked_as_the_dictionarys(site):
    word = site.client("me@x.org").post("/api/my-words", json={"chuukese": "kinisou", "english": "thank you", "from_dictionary": True}).get_json()["word"]
    assert word["source"] == "dictionary"


# ── Where my words are used in the articles I analysed ───────────────────────

class _Library(FakeCollection):
    def find(self, q, projection=None):
        return super().find(q)


def _site_with_articles():
    db = SimpleNamespace(db={"user_library": _Library(), "article_analyses": FakeCollection(), "article_analysis_paragraphs": FakeCollection()})
    app = Flask(__name__)
    app.secret_key = "t"
    app.register_blueprint(create_blueprint(lambda: db, _login_required, lambda f: f(), counterpart=_counterpart))

    def client(email):
        c = app.test_client()
        with c.session_transaction() as s:
            s.update(logged_in=True, user_email=email)
        return c

    def article(email, title, paragraphs):
        oid = db.db["article_analyses"].insert_one({"chuukese_title": title, "url": f"https://example.org/{title}"}).inserted_id
        for i, sentences in enumerate(paragraphs):
            db.db["article_analysis_paragraphs"].insert_one({"analysis_id": oid, "paragraph_index": i, "paragraph": {"sentences": [{"chuukese": c, "english_text": e} for c, e in sentences]}})
        db.db["user_library"].insert_one({"user_email": email, "kind": "article", "item_id": oid})

    return SimpleNamespace(client=client, article=article)


def test_a_word_is_counted_in_every_analysed_article_whatever_its_accents():
    site = _site_with_articles()
    site.article("me@x.org", "One", [[("Kot a tong.", "God is love."), ("Sipwe tongei Kot.", "We should love God.")], [("Ewe TONG mi enlet, tong.", "True love, love.")]])
    site.article("me@x.org", "Two", [[("A pwári an tóng.", "He showed his love.")]])
    site.article("other@x.org", "Theirs", [[("Tong e tong.", "Love.")]])
    me = site.client("me@x.org")
    word = me.post("/api/my-words", json={"chuukese": "tong", "english": "love"}).get_json()["word"]
    phrase = me.post("/api/my-words", json={"chuukese": "Tongei kot", "english": "love God"}).get_json()["word"]
    unused = me.post("/api/my-words", json={"chuukese": "sáát", "english": "sea"}).get_json()["word"]

    got = me.get("/api/my-words/usage").get_json()
    assert got["articles"] == 3
    # "tongei" is another word; an article someone else analysed counts too.
    assert got["usage"][word["id"]] == {"count": 6, "articles": 3}
    assert phrase["chuukese"] == "tongei kot"  # the list is all lowercase
    assert got["usage"][phrase["id"]] == {"count": 1, "articles": 1}
    assert got["usage"][unused["id"]] == {"count": 0, "articles": 0}
    # A word is counted as it is added, so it arrives with its number.
    assert word["used"] == {"count": 6, "articles": 3} and unused["used"] == {"count": 0, "articles": 0}
    # The numbers stay on the words: the list has them at once the next time.
    listed = {w["id"]: w["used"] for w in me.get("/api/my-words").get_json()["words"]}
    assert listed[word["id"]] == {"count": 6, "articles": 3} and listed[unused["id"]] == {"count": 0, "articles": 0}


def test_the_sentences_of_a_word_come_by_article_with_the_word_marked():
    site = _site_with_articles()
    site.article("me@x.org", "One", [[("Kot a tong.", "God is love."), ("Ewe TONG mi enlet, tong.", "True love, love.")]])
    site.article("me@x.org", "Two", [[("A pwári an tóng.", "He showed his love.")]])
    me = site.client("me@x.org")
    word = me.post("/api/my-words", json={"chuukese": "tong", "english": "love"}).get_json()["word"]

    got = me.get(f"/api/my-words/{word['id']}/usage").get_json()
    assert (got["word"], got["count"], got["shown"]) == ("tong", 4, 3)
    assert [(a["title"], a["count"]) for a in got["articles"]] == [("One", 3), ("Two", 1)]
    twice = got["articles"][0]["sentences"][1]
    assert twice["english"] == "True love, love."
    assert [twice["chuukese"][s:e] for s, e in twice["spans"]] == ["TONG", "tong"]
    marked = got["articles"][1]["sentences"][0]
    assert [marked["chuukese"][s:e] for s, e in marked["spans"]] == ["tóng"]
    # Not my word: nothing is shown.
    assert site.client("other@x.org").get(f"/api/my-words/{word['id']}/usage").status_code == 404


def test_my_words_are_all_lowercase_however_they_were_typed_or_stored(site):
    me = site.client("me@x.org")
    word = me.post("/api/my-words", json={"chuukese": "Ewe Kot", "english": "God"}).get_json()["word"]
    assert (word["chuukese"], word["english"]) == ("ewe kot", "God")
    # A word stored before the list was lowercase is shown lowercase too.
    site.db.db["user_library"].docs[0]["chuukese"] = "Ewe Kot"
    assert me.get("/api/my-words").get_json()["words"][0]["chuukese"] == "ewe kot"
    me.post("/api/my-words/import", json={"text": "Jiowa - Jehovah"})
    assert sorted(w["chuukese"] for w in me.get("/api/my-words").get_json()["words"]) == ["ewe kot", "jiowa"]
    edited = me.patch(f"/api/my-words/{word['id']}", json={"chuukese": "Kot"}).get_json()["word"]
    assert edited["chuukese"] == "kot"


def test_the_list_arrives_with_each_words_dictionary_entry():
    db = SimpleNamespace(db={"user_library": FakeCollection()})
    asked = []

    def entries(words):
        asked.append(list(words))
        return {w: {"entry": {"english": f"en({w})"}, "phrase": None, "words": []} for w in words if w != "unknown"}

    app = Flask(__name__)
    app.secret_key = "t"
    app.register_blueprint(create_blueprint(lambda: db, _login_required, lambda f: f(), counterpart=_counterpart, entries=entries))
    me = app.test_client()
    with me.session_transaction() as s:
        s.update(logged_in=True, user_email="me@x.org")
    added = me.post("/api/my-words", json={"chuukese": "Tong", "english": "love"}).get_json()["word"]
    assert added["dictionary"]["entry"] == {"english": "en(tong)"}
    me.post("/api/my-words", json={"chuukese": "unknown", "english": "?"})
    asked.clear()
    words = {w["chuukese"]: w for w in me.get("/api/my-words").get_json()["words"]}
    assert len(asked) == 1 and sorted(asked[0]) == ["tong", "unknown"]  # one lookup for the whole list
    assert words["tong"]["dictionary"]["entry"]["english"] == "en(tong)"
    assert "dictionary" not in words["unknown"]
