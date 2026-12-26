"""Game rewards: words are credited to the person who linked them, count when a
translator or native speaker stands behind them, and rewards are marked sent."""

from datetime import datetime, timezone
from functools import wraps
from types import SimpleNamespace

import pytest
from flask import Flask, jsonify, session

from src.api.rewards import clean_tiers, create_blueprint, pair_id
from test_learner import FakeCollection, _login_required


class Collection(FakeCollection):
    def find(self, q, projection=None):
        return super().find(q)

    def update_many(self, q, update):
        for d in self._match(q):
            d.update(update["$set"])


def _role_required(*roles):
    def decorator(f):
        @wraps(f)
        def inner(*a, **k):
            if session.get("user_role") not in roles:
                return jsonify({"error": "Access denied"}), 403
            return f(*a, **k)

        return inner

    return decorator


@pytest.fixture
def site():
    users = [
        {"email": "native@x.org", "name": "Native", "trusted_translator": True},
        {"email": "learner@x.org", "name": "Learner"},
        {"email": "other@x.org", "name": "Other"},
        {"email": "boss@x.org", "name": "Boss"},
    ]

    def set_trusted(email, trusted):
        hit = [u for u in users if u["email"] == email]
        for u in hit:
            u["trusted_translator"] = trusted
        return bool(hit)

    db = SimpleNamespace(db={"user_library": Collection()})
    app = Flask(__name__)
    app.secret_key = "t"
    bp = create_blueprint(lambda: db, _login_required, _role_required, lambda f: f(), lambda: users, set_trusted, lambda: datetime(2026, 12, 26, tzinfo=timezone.utc))
    app.register_blueprint(bp)

    @app.route("/link", methods=["POST"])
    def link():
        from flask import request

        return jsonify({"new": bp.record(request.get_json()["pairs"], "art1")})

    def client(email, role="user"):
        c = app.test_client()
        with c.session_transaction() as s:
            s.update(logged_in=True, user_email=email, user_role=role)
        return c

    return SimpleNamespace(client=client, db=db, users=users)


def pairs(*words):
    return {"pairs": [{"chuukese": w, "english": f"en-{w}"} for w in words]}


def test_pair_id_ignores_marks_and_case():
    assert pair_id("Kirekiréch", "Kind") == pair_id("kirekirech", "kind")


def test_a_translators_words_count_at_once_and_only_once(site):
    native = site.client("native@x.org")
    assert native.post("/link", json=pairs("tong", "álisi", "12")).get_json()["new"] == 2  # a number is not a word
    assert native.post("/link", json=pairs("tong", "Alisi")).get_json()["new"] == 0
    mine = native.get("/api/game/rewards").get_json()
    assert (mine["counted"], mine["waiting"], mine["trusted"]) == (2, 0, True)
    assert mine["next"]["words"] == 500 and [r["earned"] for r in mine["rewards"]] == [False, False]


def test_a_learners_words_wait_until_a_translator_makes_the_same_link(site):
    learner, native = site.client("learner@x.org"), site.client("native@x.org")
    learner.post("/link", json=pairs("tong", "feiéch"))
    assert learner.get("/api/game/rewards").get_json()["counted"] == 0
    native.post("/link", json=pairs("tong"))
    got = learner.get("/api/game/rewards").get_json()
    assert (got["counted"], got["waiting"], got["trusted"]) == (1, 1, False)
    # a link a translator already made counts for a learner straight away
    site.client("other@x.org").post("/link", json=pairs("tong"))
    assert site.client("other@x.org").get("/api/game/rewards").get_json()["counted"] == 1


def test_marking_someone_a_translator_counts_what_they_already_linked(site):
    learner, boss = site.client("learner@x.org"), site.client("boss@x.org", "admin")
    site.client("other@x.org").post("/link", json=pairs("tong"))
    learner.post("/link", json=pairs("tong", "feiéch"))
    assert learner.put("/api/admin/users/learner@x.org/trusted", json={"trusted": True}).status_code == 403
    assert boss.put("/api/admin/users/nobody@x.org/trusted", json={"trusted": True}).status_code == 404
    assert boss.put("/api/admin/users/learner@x.org/trusted", json={"trusted": True}).status_code == 200
    assert learner.get("/api/game/rewards").get_json()["counted"] == 2
    assert site.client("other@x.org").get("/api/game/rewards").get_json()["counted"] == 1


def test_rewards_are_reached_listed_and_marked_sent(site):
    native, boss = site.client("native@x.org"), site.client("boss@x.org", "admin")
    assert native.get("/api/admin/rewards").status_code == 403
    assert boss.put("/api/admin/rewards/tiers", json={"tiers": [{"words": 3, "amount": 25, "label": "gas card"}, {"words": 2, "amount": 10}, {"words": 0, "amount": 5}]}).get_json()["tiers"] == [
        {"words": 2, "amount": 10.0, "label": "gift card"}, {"words": 3, "amount": 25.0, "label": "gas card"},
    ]
    native.post("/link", json=pairs("a1", "b2"))
    listed = boss.get("/api/admin/rewards").get_json()["people"]
    assert [(p["email"], p["counted"], p["trusted"]) for p in listed] == [("native@x.org", 2, True)]
    assert [(r["words"], r["earned"], r["sent"]) for r in listed[0]["rewards"]] == [(2, True, False), (3, False, False)]
    assert boss.post("/api/admin/rewards/sent", json={"email": "native@x.org", "words": 3}).status_code == 400  # not reached
    assert boss.post("/api/admin/rewards/sent", json={"email": "native@x.org", "words": 2}).status_code == 200
    mine = native.get("/api/game/rewards").get_json()
    assert mine["rewards"][0]["sent"] is True and mine["next"]["words"] == 3
    assert boss.delete("/api/admin/rewards/sent", json={"email": "native@x.org", "words": 2}).status_code == 200
    assert native.get("/api/game/rewards").get_json()["rewards"][0]["sent"] is False


def test_tiers_are_cleaned():
    assert clean_tiers([{"words": "x"}, {"words": 5, "amount": -1}, None]) == []
