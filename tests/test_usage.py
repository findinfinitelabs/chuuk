from datetime import datetime, timezone

from flask import Flask, jsonify, session

from src.api import usage


class ListWriter:
    def __init__(self):
        self.events = []

    def add(self, event):
        self.events.append(event)


def _app(writer):
    app = Flask(__name__)
    app.secret_key = "test"
    usage.install(app, lambda: None, lambda *roles: (lambda f: f), writer=writer)

    @app.route("/api/auth/track-page", methods=["POST"])
    def track():
        return jsonify({})

    @app.route("/api/translate", methods=["POST"])
    def translate():
        return jsonify({}), 500

    @app.route("/api/version")
    def version():
        return jsonify({})

    @app.route("/login-as")
    def login_as():
        session["user_email"] = "A@example.org"
        return ""

    return app


def test_records_pages_and_features_without_typed_text():
    writer = ListWriter()
    client = _app(writer).test_client()
    client.post("/api/translate", json={"text": "secret"})  # signed out
    client.get("/login-as")
    client.post("/api/auth/track-page", json={"page": "/publications/20260101120000_abcdef12?q=secret"})
    client.post("/api/translate", json={"text": "secret"})
    client.get("/api/version")
    assert [(e["kind"], e["name"], e["status"]) for e in writer.events] == [
        ("page", "/publications/:id", 200),
        ("action", "Translation", 500),
    ]
    assert writer.events[0]["user"] == "a@example.org"
    assert "secret" not in str(writer.events)


def test_summary_breaks_days_at_the_viewers_midnight():
    now = datetime(2026, 12, 3, 20, 0, tzinfo=timezone.utc)
    events = [
        {"ts": "2026-12-03T05:00:00+00:00", "user": "a", "kind": "page", "name": "/lookup"},
        {"ts": "2026-12-03T18:00:00+00:00", "user": "a", "kind": "action", "name": "Translation", "status": 500, "ms": 100},
    ]
    users = [{"email": "A", "name": "Ann"}, {"email": "b"}]
    docs = [("Talks", ["2026-12-03T00:00:00", datetime(2025, 1, 1), None])]
    out = usage.summarize(events, users, docs, 2, -480, now)
    assert [(d["day"], d["views"], d["actions"]) for d in out["daily"]] == [("2026-12-02", 1, 0), ("2026-12-03", 0, 1)]
    assert out["totals"] == {"active_users": 1, "page_views": 1, "actions": 1, "errors": 1}
    assert out["documents"] == [{"label": "Talks", "total": 3, "in_period": 1}]
    assert [(u["email"], u["views"] + u["actions"]) for u in out["users"]] == [("a", 2), ("b", 0)]
