from flask import Flask, session

from src.api import definition_reviews as dr


def _match(doc, query):
    for key, cond in query.items():
        value = doc
        for part in key.split("."):
            value = value.get(part) if isinstance(value, dict) else None
        if isinstance(cond, dict):
            for op, arg in cond.items():
                if op == "$in" and value not in arg:
                    return False
                if op == "$gte" and not (value is not None and value >= arg):
                    return False
                if op == "$lt" and not (value is not None and value < arg):
                    return False
                if op == "$lte" and not (value is not None and value <= arg):
                    return False
                if op == "$exists" and (value is not None) != arg:
                    return False
                if op == "$regex" and arg.lower() not in str(value or "").lower():
                    return False
        elif value != cond:
            return False
    return True


class Cursor(list):
    def sort(self, *_):
        return self

    def skip(self, n):
        return Cursor(self[n:])

    def limit(self, n):
        return Cursor(self[:n])


class Col:
    def __init__(self, docs):
        self.docs = docs

    def find(self, query=None, _proj=None):
        return Cursor(d for d in self.docs if _match(d, query or {}))

    def find_one(self, query):
        return next(iter(self.find(query)), None)

    def count_documents(self, query):
        return len(self.find(query))

    def update_one(self, query, update, upsert=False):
        doc = self.find_one(query)
        for k, v in update.get("$set", {}).items():
            target, parts = doc, k.split(".")
            for p in parts[:-1]:
                target = target.setdefault(p, {})
            target[parts[-1]] = v
        for k, v in update.get("$unset", {}).items():
            doc.pop(k, None)
        for k, v in update.get("$push", {}).items():
            doc.setdefault(k, []).append(v)


class FakeDB:
    def __init__(self, reviews, entries):
        self.db = {"translation_reviews": Col(reviews)}
        self.dictionary_collection = Col(entries)


class FakeUsers:
    def is_connected(self):
        return True

    def get_all_users(self):
        return [
            {"email": "t1@example.org", "name": "T One", "role": "translator"},
            {"email": "t2@example.org", "name": "T Two", "role": "translator"},
            {"email": "u@example.org", "name": "User", "role": "user"},
        ]


def _row(i, word, pct, assignee=None, **extra):
    return {
        "_id": f"r{i}", "entry_id": f"e{i}", "kind": "definition", "headword": word, "status": "pending",
        "confidence_pct": pct, "assignee": assignee, "verified": False,
        "proposed": {
            "gloss": "see, notice", "senses": [{"definition": "To see something.", "examples": []}],
            "form": "", "literal": "", "see": "", "grammar_note": "", "wol_refs": [],
        },
        "evidence": {"problems": []}, **extra,
    }


def _client(rows, entries):
    app = Flask(__name__)
    app.secret_key = "t"
    db = FakeDB(rows, entries)

    def role_required(*roles):
        def deco(f):
            def wrapped(*a, **k):
                if session.get("user_role") not in roles:
                    return {"error": "denied"}, 403
                return f(*a, **k)

            wrapped.__name__ = f.__name__
            return wrapped

        return deco

    dr.install(app, lambda: db, lambda: FakeUsers(), role_required)
    return app.test_client(), db


def _login(client, email, role):
    with client.session_transaction() as s:
        s["user_email"], s["user_role"] = email, role


def test_translator_sees_only_what_is_assigned_to_them():
    rows = [_row(1, "kúna", 90, "t1@example.org"), _row(2, "chá", 40, "t2@example.org"), _row(3, "ewin", 30)]
    client, _ = _client(rows, [])
    _login(client, "t1@example.org", "translator")
    got = client.get("/api/definition-reviews").get_json()
    assert [r["headword"] for r in got["items"]] == ["kúna"]
    _login(client, "boss@example.org", "admin")
    assert client.get("/api/definition-reviews").get_json()["total"] == 3
    assert client.get("/api/definition-reviews?assignee=none").get_json()["total"] == 1


def test_only_admins_assign_and_only_to_translators():
    rows = [_row(1, "kúna", 90), _row(2, "chá", 40)]
    entries = [{"_id": "e1"}, {"_id": "e2"}]
    client, db = _client(rows, entries)
    _login(client, "t1@example.org", "translator")
    assert client.post("/api/definition-reviews/assign", json={"ids": ["r1"], "assignee": "t1@example.org"}).status_code == 403
    _login(client, "boss@example.org", "admin")
    assert client.post("/api/definition-reviews/assign", json={"filter": {"unassigned": True}, "assignee": "u@example.org"}).status_code == 400
    ok = client.post(
        "/api/definition-reviews/assign",
        json={"filter": {"unassigned": True, "max_conf": 50}, "assignee": "t2@example.org"},
    ).get_json()
    assert ok["assigned"] == 1
    assert rows[1]["assignee"] == "t2@example.org" and rows[0]["assignee"] is None
    assert entries[1]["definition_review"]["assignee"] == "t2@example.org"


def test_accept_applies_to_the_entry_and_keeps_history():
    rows = [_row(1, "kúna", 90, "t1@example.org")]
    entries = [{"_id": "e1", "chuukese_word": "kúna", "english_translation": "see, saw", "definition": "old"}]
    client, _ = _client(rows, entries)
    _login(client, "t1@example.org", "translator")
    res = client.post("/api/definition-reviews/r1/decide", json={"action": "accept"})
    assert res.get_json()["status"] == "applied"
    e = entries[0]
    assert e["definition"] == "To see something." and e["english_translation"] == "see, notice"
    assert e["history"][0]["before"]["definition"] == "old" and e["definition_review"]["status"] == "applied"
    assert rows[0]["status"] == "applied" and rows[0]["decided_by"] == "t1@example.org"


def test_other_translators_cannot_decide_and_edits_must_follow_the_house_style():
    rows = [_row(1, "kúna", 90, "t1@example.org")]
    entries = [{"_id": "e1", "chuukese_word": "kúna"}]
    client, _ = _client(rows, entries)
    _login(client, "t2@example.org", "translator")
    assert client.post("/api/definition-reviews/r1/decide", json={"action": "accept"}).status_code == 403
    _login(client, "t1@example.org", "translator")
    bad = {"gloss": "see/notice", "senses": [{"definition": "to see", "examples": []}]}
    res = client.post("/api/definition-reviews/r1/decide", json={"action": "accept", "proposed": bad})
    assert res.status_code == 400 and "house style" in res.get_json()["error"]
    assert "definition" not in entries[0]


def test_bulk_accept_needs_a_high_confidence_floor():
    rows = [_row(1, "kúna", 95), _row(2, "chá", 60)]
    entries = [{"_id": "e1"}, {"_id": "e2"}]
    client, _ = _client(rows, entries)
    _login(client, "boss@example.org", "admin")
    assert client.post("/api/definition-reviews/bulk-accept", json={"min_conf": 50}).status_code == 400
    res = client.post("/api/definition-reviews/bulk-accept", json={"min_conf": 90}).get_json()
    assert res["accepted"] == 1 and rows[0]["status"] == "applied" and rows[1]["status"] == "pending"
