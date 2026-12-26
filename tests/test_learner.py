"""The phrase bank and practice cards: each person's own, and how a card's
wait grows with right answers."""

from datetime import datetime, timedelta, timezone
from functools import wraps
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from bson import ObjectId
from flask import Flask, jsonify, session

from src.api.learner import INTERVALS, create_blueprint, fold, next_box


class FakeCollection:
    def __init__(self):
        self.docs = []

    def _match(self, q):
        return [d for d in self.docs if all(d.get(k) == v for k, v in q.items())]

    def create_index(self, *a, **k):
        pass

    def find(self, q):
        return [dict(d) for d in self._match(q)]

    def find_one(self, q):
        m = self._match(q)
        return dict(m[0]) if m else None

    def count_documents(self, q):
        return len(self._match(q))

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


def _login_required(f):
    @wraps(f)
    def inner(*a, **k):
        if not session.get("logged_in"):
            return jsonify({"error": "Authentication required"}), 401
        return f(*a, **k)

    return inner


@pytest.fixture
def site():
    clock = SimpleNamespace(now=datetime(2026, 12, 26, 12, tzinfo=timezone.utc))
    db = SimpleNamespace(db={"user_library": FakeCollection()})
    app = Flask(__name__)
    app.secret_key = "t"
    app.register_blueprint(create_blueprint(lambda: db, _login_required, lambda f: f(), lambda: clock.now))

    def client(email):
        c = app.test_client()
        with c.session_transaction() as s:
            s.update(logged_in=True, user_email=email)
        return c

    return SimpleNamespace(app=app, client=client, clock=clock, db=db)


PHRASE = {"chuukese": "fán  kirekiréch", "english": "kindly", "note": "fán + the quality", "word": "kirekiréch"}
CARD = {"word": "tongei", "chuukese": "Jiowa a tongei aramas.", "answer": "tongei", "english": "Jehovah loves people."}


def test_fold_treats_accents_and_umlauts_alike():
    assert fold("  Fán  KirekirÉch ") == fold("fän kirekirech") == "fan kirekirech"


def test_boxes():
    assert next_box(0, True) == 1 and next_box(3, False) == 0
    assert next_box(len(INTERVALS) - 1, True) == len(INTERVALS) - 1


def test_needs_login(site):
    c = site.app.test_client()
    assert c.get("/api/phrases").status_code == 401
    assert c.post("/api/practice/answer", json=CARD).status_code == 401


def test_phrases_are_saved_once_and_are_private(site):
    me, other = site.client("me@x.org"), site.client("other@x.org")
    first = me.post("/api/phrases", json=PHRASE)
    assert first.status_code == 201 and first.get_json()["phrase"]["chuukese"] == "fán kirekiréch"
    again = me.post("/api/phrases", json={**PHRASE, "chuukese": "Fan kirekirech"})
    assert again.status_code == 200 and again.get_json()["already"] is True
    assert len(me.get("/api/phrases").get_json()["phrases"]) == 1
    assert other.get("/api/phrases").get_json()["phrases"] == []
    pid = first.get_json()["phrase"]["id"]
    assert other.delete(f"/api/phrases/{pid}").status_code == 404
    assert me.delete(f"/api/phrases/{pid}").status_code == 200
    assert me.post("/api/phrases", json={"chuukese": "x"}).status_code == 400


def test_phrases_and_cards_share_a_collection_without_mixing(site):
    me = site.client("me@x.org")
    me.post("/api/phrases", json=PHRASE)
    me.post("/api/practice/answer", json={**CARD, "correct": False})
    assert len(me.get("/api/phrases").get_json()["phrases"]) == 1
    assert me.get("/api/practice/due").get_json()["total"] == 1


def test_a_card_waits_longer_each_time_it_is_right(site):
    me = site.client("me@x.org")
    made = me.post("/api/practice/answer", json={**CARD, "correct": True})
    assert made.status_code == 201 and made.get_json()["card"]["box"] == 0
    assert me.get("/api/practice/due").get_json() == {"cards": [], "due": 0, "total": 1}

    site.clock.now += timedelta(days=1, minutes=1)
    due = me.get("/api/practice/due").get_json()
    assert due["due"] == 1 and due["cards"][0]["answer"] == "tongei"
    assert me.post("/api/practice/answer", json={**CARD, "correct": True}).get_json()["card"]["box"] == 1
    kinds = [d["kind"] for d in site.db.db["user_library"].docs]
    assert kinds.count("card") == 1  # the same card, not a second one
    assert kinds.count("progress") == 1  # and the day's tally beside it

    site.clock.now += timedelta(days=1, minutes=1)
    assert me.get("/api/practice/due").get_json()["due"] == 0  # box 1 waits two days
    assert me.post("/api/practice/answer", json={**CARD, "correct": False}).get_json()["card"]["box"] == 0
    assert site.client("other@x.org").get("/api/practice/due").get_json()["total"] == 0


def test_a_card_needs_its_word_in_the_sentence(site):
    me = site.client("me@x.org")
    assert me.post("/api/practice/answer", json={**CARD, "answer": "kirekiréch"}).status_code == 400
    assert me.post("/api/practice/answer", json={**CARD, "answer": "TONGEI"}).status_code == 201
