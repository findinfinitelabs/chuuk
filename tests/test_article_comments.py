"""A person's own comments under an article's study questions: built from what
Claude, the dictionary and the stored sentences return, and private to them."""

from functools import wraps
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from bson import ObjectId
from flask import Flask, jsonify, session

from src.api.article_comments import article_key, create_blueprint, first_sense

pytestmark = pytest.mark.unit

URL = "https://wol.jw.org/chk/wol/d/r303/lp-te/2026001"


def _login_required(f):
    @wraps(f)
    def inner(*a, **kw):
        if not session.get("logged_in"):
            return jsonify({"error": "Authentication required"}), 401
        return f(*a, **kw)

    return inner


class FakeCollection:
    def __init__(self):
        self.docs = []

    def _match(self, q):
        return [d for d in self.docs if all(d.get(k) == v for k, v in q.items())]

    def count_documents(self, q):
        return len(self._match(q))

    def find(self, q):
        return [dict(d) for d in self._match(q)]

    def find_one(self, q):
        m = self._match(q)
        return dict(m[0]) if m else None

    def insert_one(self, doc):
        doc = {"_id": ObjectId(), **doc}
        self.docs.append(doc)
        return MagicMock(inserted_id=doc["_id"])

    def update_one(self, q, update):
        for d in self._match(q):
            d.update(update["$set"])

    def delete_one(self, q):
        gone = self._match(q)[:1]
        self.docs = [d for d in self.docs if d not in gone]
        return MagicMock(deleted_count=len(gone))


@pytest.fixture
def site():
    col = FakeCollection()
    calls = SimpleNamespace(comment=[], readings=[], similar=[])

    def comment(text, question, question_english):
        calls.comment.append((text, question, question_english))
        if text == "fail":
            raise RuntimeError("no")
        return {"written_in": "english", "sentences": [{"chk": "Jiowa a tongei kich.", "en": text}]}

    def analyze(text):
        return {"dictionary": {"tongei": {"english": "love (someone); to cherish"}, "kich": {"english": "us"}}, "similar": {}, "phrases": {}}

    def readings(items):
        calls.readings.append(items)
        return [{"sentence": "Jehovah, he loves us."} for _ in items]

    def similar(english, chuukese, context):
        calls.similar.append((english, chuukese, context))
        return [
            {"chk": "A tongei aramas.", "en": "He loves people.", "source": "article", "reference": "w26", "link": None, "score": 0.8},
            {"chk": "Ua tongei.", "en": "I love.", "source": "library", "reference": "user_correction", "link": None},
            {"chk": "Ran annim.", "en": "Hello.", "source": "conversation", "reference": "", "link": None},
        ]

    app = Flask(__name__)
    app.secret_key = "t"
    db = SimpleNamespace(db={"article_comments": col})
    app.register_blueprint(create_blueprint(lambda: db, _login_required, lambda f: f(), comment, lambda e: "Claude could not translate this.", analyze, readings, similar))

    def client(email):
        c = app.test_client()
        with c.session_transaction() as s:
            s.update(logged_in=True, user_email=email)
        return c

    return SimpleNamespace(col=col, calls=calls, client=client, app=app)


def test_article_key_ignores_scheme_fragment_and_case():
    assert article_key(" HTTPS://wol.jw.org/chk/x/#h=3 ") == article_key("http://wol.jw.org/chk/x") == "wol.jw.org/chk/x"


def test_first_sense():
    assert first_sense("love (someone); to cherish") == "love"
    assert first_sense("") == ""


def test_needs_login(site):
    assert site.app.test_client().get("/api/article-comments?url=" + URL).status_code == 401


def test_comment_is_built_and_returned(site):
    me = site.client("a@example.com")
    r = me.post("/api/article-comments", json={"url": URL, "paragraph": 4, "text": "Jehovah loves us.", "question": "Q chk", "question_english": "Q en"})
    assert r.status_code == 200
    body = r.get_json()
    c = body["comment"]
    assert c["paragraph"] == 4 and c["text"] == "Jehovah loves us."
    s = c["sentences"][0]
    assert s["chk"] == "Jiowa a tongei kich." and s["en"] == "Jehovah loves us." and s["reads_as"] == "Jehovah, he loves us."
    assert [w["original"] for w in s["words"]] == ["Jiowa", "a", "tongei", "kich"]
    assert c["examples"] == [{"chk": "A tongei aramas.", "en": "He loves people.", "source": "article", "reference": "w26", "link": ""}]
    assert body["dictionary"]["kich"]["english"] == "us"
    # Claude is told what the learner sees: one first-sense gloss per word, "?" where there is none.
    item = site.calls.readings[0][0]
    assert item["glosses"] == [["Jiowa", ""], ["a", ""], ["tongei", "love"], ["kich", "us"]]
    assert item["transliteration"] == "? ? love us"
    assert site.calls.comment == [("Jehovah loves us.", "Q chk", "Q en")]
    assert site.calls.similar[0][2] == "Q en"
    assert site.col.docs[0]["user_email"] == "a@example.com" and "dictionary" not in site.col.docs[0]


def test_comments_are_private_to_their_writer(site):
    a, b = site.client("a@example.com"), site.client("b@example.com")
    cid = a.post("/api/article-comments", json={"url": URL, "paragraph": 1, "text": "Mine"}).get_json()["comment"]["id"]
    assert [c["text"] for c in a.get("/api/article-comments?url=" + URL).get_json()["comments"]] == ["Mine"]
    assert b.get("/api/article-comments?url=" + URL).get_json()["comments"] == []
    assert b.put(f"/api/article-comments/{cid}", json={"text": "Theirs"}).status_code == 404
    assert b.delete(f"/api/article-comments/{cid}").status_code == 404
    assert site.col.docs[0]["text"] == "Mine"
    assert a.put(f"/api/article-comments/{cid}", json={"text": "Mine, changed"}).get_json()["comment"]["text"] == "Mine, changed"
    assert a.delete(f"/api/article-comments/{cid}").status_code == 200
    assert site.col.docs == []


def test_bad_input_and_failures_store_nothing(site):
    me = site.client("a@example.com")
    assert me.post("/api/article-comments", json={"url": URL, "paragraph": 1, "text": " "}).status_code == 400
    assert me.post("/api/article-comments", json={"url": URL, "paragraph": 1, "text": "x" * 801}).status_code == 400
    assert me.post("/api/article-comments", json={"url": URL, "text": "no paragraph"}).status_code == 400
    r = me.post("/api/article-comments", json={"url": URL, "paragraph": 1, "text": "fail"})
    assert r.status_code == 502 and r.get_json()["error"] == "Claude could not translate this."
    assert me.put("/api/article-comments/not-an-id", json={"text": "x"}).status_code == 404
    assert site.col.docs == []
