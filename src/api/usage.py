"""
Usage tracking and the admin Usage dashboard (/api/admin/usage).

Each page view and each feature the app is asked for becomes one small event:
who, what, when, the HTTP status and how long it took. The text people type is
never stored. Events are written on a background thread so tracking cannot slow
a request down or fail it, and are tagged with the environment so that running
the app locally against the shared database does not count as production use.

Documents processed are counted from the collections that already hold them,
so those figures reach back before tracking began.

Registered from app.py::

    from src.api.usage import install
    install(app, lambda: dict_db, role_required)
"""

from __future__ import annotations

import os
import queue
import re
import threading
import time
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone

from flask import Blueprint, g, jsonify, request, session

COLLECTION = "usage_events"
MAX_DAYS = 365

# (method, URL rule) → what the person did. Anything not listed is not recorded.
FEATURES = {
    ("POST", "/api/auth/login"): "Signed in",
    ("GET", "/auth/magic/<token>"): "Signed in",
    ("GET", "/api/lookup"): "Word lookup",
    ("POST", "/api/translate"): "Translation",
    ("POST", "/api/conversation/householder"): "Practice visit, one exchange",
    ("POST", "/api/conversation/translate"): "Conversation translated",
    ("POST", "/api/article-comments"): "Study comment written",
    ("POST", "/api/translate/correction"): "Translation correction",
    ("POST", "/api/sentences/analyze"): "Sentence analyzed",
    ("POST", "/api/sentences/analyze-url"): "Article analyzed",
    ("GET", "/api/article-analyses/<analysis_id>"): "Saved article opened",
    ("POST", "/api/articles/fetch"): "Game article fetched",
    ("POST", "/api/brochures/match"): "Game sentence matched",
    ("POST", "/api/publications"): "Publication created",
    ("POST", "/api/publications/<pub_id>/upload"): "Page uploaded",
    ("POST", "/api/publications/<pub_id>/upload_csv"): "CSV uploaded",
    ("POST", "/api/ocr/process"): "OCR run",
    ("POST", "/api/ocr/reprocess"): "OCR run",
    ("POST", "/api/database/entries"): "Dictionary entry added",
    ("PUT", "/api/database/entries/<entry_id>"): "Dictionary entry edited",
    ("DELETE", "/api/database/entries/<entry_id>"): "Dictionary entry deleted",
    ("POST", "/api/dictionary/add"): "Dictionary entry added",
    ("PUT", "/api/dictionary/update"): "Dictionary entry edited",
    ("POST", "/api/database/import"): "Dictionary import",
    ("POST", "/api/wol/search"): "Library search",
    ("POST", "/api/verbs/lookup-examples"): "Verb examples",
    ("POST", "/api/wol/verb-examples"): "Verb examples",
    ("POST", "/api/reviews/<review_id>/decide"): "Review decided",
    ("POST", "/api/reviews/bulk"): "Reviews decided in bulk",
    ("POST", "/api/conversations"): "Conversation saved",
    ("POST", "/api/talks"): "Talk created",
    ("POST", "/api/talks/parse-outline"): "Talk outline read",
    ("POST", "/api/ai-training/start"): "Training started",
}

# (label, collection, date field)
DOCUMENTS = (
    ("Publication pages processed", "dictionary_pages", "processed_date"),
    ("Articles analyzed", "article_analyses", "created_at"),
    ("Sentences analyzed", "sentence_analyses", "created_at"),
    ("Library searches saved", "wol_searches", "created_at"),
    ("Talks", "talks", "created_at"),
    ("Game articles", "game_articles", "created_at"),
    ("Game sentence matches", "brochure_matches", "timestamp"),
)

_ID_SEGMENT = re.compile(r"/(?:\d{14}_[a-f0-9]{8}|[a-f0-9]{24}|[a-f0-9-]{36}|\d+)(?=/|$)")


def environment() -> str:
    return "production" if os.getenv("FLASK_ENV") == "production" else "local"


def page_name(path: str) -> str:
    """A page path without query strings or record ids."""
    path = (path or "").split("?")[0].split("#")[0].strip()[:120]
    return _ID_SEGMENT.sub("/:id", path)


def parse_time(value) -> datetime | None:
    """A stored date (datetime or ISO string) as aware UTC."""
    if isinstance(value, str):
        try:
            value = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            return None
    if not isinstance(value, datetime):
        return None
    return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value.astimezone(timezone.utc)


class Writer:
    """Stores events on a daemon thread. A full queue or a failed insert drops
    the event: tracking must never get in the way of the app."""

    def __init__(self, get_db):
        self.get_db = get_db
        self.queue: queue.Queue = queue.Queue(maxsize=2000)
        self.thread: threading.Thread | None = None
        self.lock = threading.Lock()
        self.indexed = False

    def add(self, event: dict) -> None:
        try:
            self.queue.put_nowait(event)
        except queue.Full:
            return
        with self.lock:
            if self.thread is None or not self.thread.is_alive():
                self.thread = threading.Thread(target=self._run, daemon=True)
                self.thread.start()

    def _run(self) -> None:
        while True:
            event = self.queue.get()
            try:
                self.store(event)
            except Exception as e:
                print(f"⚠️ Usage event not stored: {e}")
            finally:
                self.queue.task_done()

    def store(self, event: dict) -> None:
        db = self.get_db()
        if db is None or db.db is None:
            return
        col = db.db[COLLECTION]
        if not self.indexed:
            self.indexed = True
            try:
                col.create_index("ts")
            except Exception as e:
                print(f"⚠️ Could not index {COLLECTION}: {e}")
        for attempt in range(3):
            try:
                col.insert_one(event)
                return
            except Exception:
                if attempt == 2:
                    raise
                time.sleep(0.5 * (attempt + 1))


def summarize(events: list[dict], users: list[dict], documents: list[tuple[str, list]], days: int, tz_minutes: int, now: datetime) -> dict:
    """The dashboard's figures. ``tz_minutes`` is the viewer's offset from UTC,
    so that days break at their midnight."""
    offset = timedelta(minutes=tz_minutes)
    today = (now + offset).date()
    labels = [(today - timedelta(days=i)).isoformat() for i in range(days - 1, -1, -1)]
    wanted = set(labels)

    def day_of(moment: datetime) -> str:
        return (moment + offset).date().isoformat()

    daily = {d: {"users": set(), "views": 0, "actions": 0} for d in labels}
    pages: dict[str, dict] = defaultdict(lambda: {"count": 0, "users": set()})
    features: dict[str, dict] = defaultdict(lambda: {"count": 0, "errors": 0, "users": set(), "ms": 0})
    people: dict[str, dict] = defaultdict(lambda: {"views": 0, "actions": 0, "days": set(), "last": None, "pages": Counter()})

    for event in events:
        moment = parse_time(event.get("ts"))
        if moment is None or day_of(moment) not in wanted:
            continue
        day, who, name = day_of(moment), event.get("user") or "", event.get("name") or ""
        person = people[who]
        daily[day]["users"].add(who)
        person["days"].add(day)
        person["last"] = max(person["last"] or moment, moment)
        if event.get("kind") == "page":
            daily[day]["views"] += 1
            person["views"] += 1
            person["pages"][name] += 1
            pages[name]["count"] += 1
            pages[name]["users"].add(who)
        else:
            daily[day]["actions"] += 1
            person["actions"] += 1
            feature = features[name]
            feature["count"] += 1
            feature["errors"] += int((event.get("status") or 0) >= 400)
            feature["users"].add(who)
            feature["ms"] += event.get("ms") or 0

    last_login = {(u.get("email") or "").lower(): u for u in users}
    rows = []
    for email in set(people) | set(last_login):
        if not email:
            continue
        person, account = people.get(email), last_login.get(email, {})
        login = parse_time(account.get("last_login_at"))
        rows.append(
            {
                "email": email,
                "name": account.get("name") or email,
                "views": person["views"] if person else 0,
                "actions": person["actions"] if person else 0,
                "active_days": len(person["days"]) if person else 0,
                "top_page": person["pages"].most_common(1)[0][0] if person and person["pages"] else "",
                "last_seen": person["last"].isoformat() if person else None,
                "last_login": login.isoformat() if login else None,
            }
        )
    rows.sort(key=lambda r: (-(r["views"] + r["actions"]), r["email"]))

    counted = []
    for label, dates in documents:
        moments = [parse_time(d) for d in dates]
        counted.append(
            {"label": label, "total": len(dates), "in_period": sum(1 for m in moments if m and day_of(m) in wanted)}
        )

    first = min((m for m in (parse_time(e.get("ts")) for e in events) if m), default=None)
    return {
        "days": days,
        "since": first.isoformat() if first else None,
        "totals": {
            "active_users": sum(1 for email in people if email),
            "page_views": sum(d["views"] for d in daily.values()),
            "actions": sum(d["actions"] for d in daily.values()),
            "errors": sum(f["errors"] for f in features.values()),
        },
        "daily": [
            {"day": d, "users": len(v["users"] - {""}), "views": v["views"], "actions": v["actions"]}
            for d, v in daily.items()
        ],
        "pages": sorted(
            ({"name": n, "count": v["count"], "users": len(v["users"])} for n, v in pages.items()),
            key=lambda r: (-r["count"], r["name"]),
        ),
        "features": sorted(
            (
                {"name": n, "count": v["count"], "errors": v["errors"], "users": len(v["users"] - {""}), "avg_ms": round(v["ms"] / v["count"])}
                for n, v in features.items()
            ),
            key=lambda r: (-r["count"], r["name"]),
        ),
        "users": rows,
        "documents": counted,
    }


def install(app, get_db, role_required, writer: Writer | None = None) -> Writer:
    writer = writer or Writer(get_db)
    bp = Blueprint("usage", __name__)

    @app.before_request
    def _usage_start():
        g.usage_started = time.monotonic()

    @app.after_request
    def _usage_record(response):
        try:
            rule = request.url_rule.rule if request.url_rule else ""
            kind, name = "action", FEATURES.get((request.method, rule))
            if request.method == "POST" and rule == "/api/auth/track-page":
                kind, name = "page", page_name((request.get_json(silent=True) or {}).get("page", ""))
            if not name:
                return response
            user = (session.get("user_email") or "").lower()
            if not user:
                return response  # signed-out requests and failed sign-ins
            started = g.get("usage_started")
            writer.add(
                {
                    "ts": datetime.now(timezone.utc).isoformat(),
                    "env": environment(),
                    "user": user,
                    "kind": kind,
                    "name": name,
                    "status": response.status_code,
                    "ms": int((time.monotonic() - started) * 1000) if started else 0,
                }
            )
        except Exception as e:
            print(f"⚠️ Usage tracking skipped: {e}")
        return response

    @bp.route("/api/admin/usage", methods=["GET"])
    @role_required("admin")
    def usage_summary():
        days = min(max(request.args.get("days", 30, type=int), 1), MAX_DAYS)
        tz_minutes = min(max(request.args.get("tz", 0, type=int), -840), 840)
        db = get_db()
        if db is None or db.db is None:
            return jsonify({"error": "Database unavailable"}), 503
        try:
            now = datetime.now(timezone.utc)
            cutoff = (now - timedelta(days=days + 1)).isoformat()
            events = list(db.db[COLLECTION].find({"ts": {"$gte": cutoff}, "env": environment()}, {"_id": 0}))
            users = list(db.db["users"].find({}, {"_id": 0, "email": 1, "name": 1, "last_login_at": 1}))
            documents = [
                (label, [doc.get(field) for doc in db.db[name].find({}, {field: 1})])
                for label, name, field in DOCUMENTS
            ]
            out = summarize(events, users, documents, days, tz_minutes, now)
            out["environment"] = environment()
            return jsonify(out)
        except Exception as e:
            print(f"❌ Usage summary failed: {e}")
            return jsonify({"error": str(e)}), 500

    app.register_blueprint(bp)
    return writer
