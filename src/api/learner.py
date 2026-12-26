"""A learner's own phrase bank and practice cards.

Both belong to the person who made them, are kept by their email, and no route
here reads or changes anyone else's.

Phrase bank: constructions worth reusing (in a talk, a comment, a
conversation), saved from the Watchtower Library page with their English, how
they are built and one real sentence.

Practice cards: a real sentence with one word left out. Answering a card moves
it between boxes (Leitner): right, and it comes back after a longer wait;
wrong, and it comes back tomorrow. Nothing here contacts wol.jw.org or Claude.

Both are kept in the ``user_library`` collection, as kinds "phrase" and "card"
beside the links to saved searches and analyses: the shared-throughput
database is at its limit of 25 collections and refuses new ones. ``item_id``
is a hash of the folded text, so the collection's unique index on (user_email,
kind, item_id) keeps one of each per person.
"""

from __future__ import annotations

import hashlib
from datetime import datetime, timedelta, timezone

from flask import Blueprint, jsonify, request

from src.api import user_library as _lib
from src.core.word_evidence import plain

PHRASES = "phrase"
CARDS = "card"
MAX_PHRASES = 500
MAX_CARDS = 2000
DUE_BATCH = 20
# Days until a card comes back, by box. A wrong answer returns it to box 0.
INTERVALS = (1, 2, 4, 8, 16, 32)


def fold(text: str) -> str:
    """Case, accents, umlauts and spacing aside: á and ä are the same letter."""
    return " ".join(plain(text or "").lower().split())


def item_id(key: str) -> str:
    return hashlib.sha1(key.encode("utf-8")).hexdigest()


def next_box(box: int, correct: bool) -> int:
    return min(box + 1, len(INTERVALS) - 1) if correct else 0


def _text(data: dict, key: str, limit: int) -> str:
    return " ".join(str(data.get(key) or "").split())[:limit]


def create_blueprint(get_db, login_required, cosmos_retry, now=lambda: datetime.now(timezone.utc)):
    bp = Blueprint("learner", __name__)

    def col(kind: str):
        return _lib.collection(get_db())

    def object_id(value):
        from bson import ObjectId
        from bson.errors import InvalidId

        try:
            return ObjectId(value)
        except (InvalidId, TypeError):
            return None

    def iso(value):
        return value.isoformat() if isinstance(value, datetime) else None

    def aware(value):
        """Cosmos hands datetimes back without a zone; they were stored as UTC."""
        return value.replace(tzinfo=timezone.utc) if isinstance(value, datetime) and value.tzinfo is None else value

    # ── Phrase bank ──────────────────────────────────────────────────────────

    def phrase(doc: dict) -> dict:
        out = {k: doc.get(k, "") for k in ("chuukese", "english", "note", "word", "example", "example_english", "citation")}
        return {"id": str(doc["_id"]), **out, "created_at": iso(doc.get("created_at"))}

    @bp.route("/api/phrases", methods=["GET"])
    @login_required
    def phrases_list():
        c, email = col(PHRASES), _lib.current_email()
        if c is None or not email:
            return jsonify({"phrases": []})
        docs = cosmos_retry(lambda: list(c.find({"user_email": email, "kind": PHRASES})))
        docs.sort(key=lambda d: aware(d.get("created_at")) or datetime.min.replace(tzinfo=timezone.utc), reverse=True)
        return jsonify({"phrases": [phrase(d) for d in docs]})

    @bp.route("/api/phrases", methods=["POST"])
    @login_required
    def phrases_add():
        """Save a phrase. Saving the same Chuukese again keeps the first one."""
        data = request.get_json(silent=True) or {}
        chuukese, english = _text(data, "chuukese", 200), _text(data, "english", 300)
        if not chuukese or not english:
            return jsonify({"error": "A phrase needs its Chuukese and its English"}), 400
        c, email = col(PHRASES), _lib.current_email()
        if c is None or not email:
            return jsonify({"error": "Database unavailable"}), 503
        key = item_id(fold(chuukese))
        held = cosmos_retry(lambda: c.find_one({"user_email": email, "kind": PHRASES, "item_id": key}))
        if held:
            return jsonify({"phrase": phrase(held), "already": True})
        if cosmos_retry(lambda: c.count_documents({"user_email": email, "kind": PHRASES})) >= MAX_PHRASES:
            return jsonify({"error": f"Your phrase bank holds {MAX_PHRASES} phrases. Remove one to add another."}), 400
        doc = {
            "user_email": email,
            "kind": PHRASES,
            "item_id": key,
            "chuukese": chuukese,
            "english": english,
            "note": _text(data, "note", 600),
            "word": _text(data, "word", 200),
            "example": _text(data, "example", 1500),
            "example_english": _text(data, "example_english", 2500),
            "citation": _text(data, "citation", 200),
            "created_at": now(),
        }
        doc["_id"] = cosmos_retry(lambda: c.insert_one(doc)).inserted_id
        return jsonify({"phrase": phrase(doc)}), 201

    @bp.route("/api/phrases/<phrase_id>", methods=["DELETE"])
    @login_required
    def phrases_delete(phrase_id):
        oid, c, email = object_id(phrase_id), col(PHRASES), _lib.current_email()
        if not oid or c is None or not email:
            return jsonify({"error": "Not found"}), 404
        gone = cosmos_retry(lambda: c.delete_one({"_id": oid, "user_email": email, "kind": PHRASES})).deleted_count
        return (jsonify({"success": True}), 200) if gone else (jsonify({"error": "Not found"}), 404)

    # ── Practice cards ───────────────────────────────────────────────────────

    def card(doc: dict) -> dict:
        out = {k: doc.get(k, "") for k in ("word", "chuukese", "answer", "english", "citation")}
        return {"id": str(doc["_id"]), **out, "box": doc.get("box", 0), "due": iso(doc.get("due"))}

    @bp.route("/api/practice/due", methods=["GET"])
    @login_required
    def practice_due():
        """My cards whose wait is over, longest overdue first, and how many there are."""
        c, email = col(CARDS), _lib.current_email()
        if c is None or not email:
            return jsonify({"cards": [], "due": 0, "total": 0})
        docs = cosmos_retry(lambda: list(c.find({"user_email": email, "kind": CARDS})))
        moment = now()
        due = sorted((d for d in docs if (aware(d.get("due")) or moment) <= moment), key=lambda d: aware(d.get("due")) or moment)
        return jsonify({"cards": [card(d) for d in due[:DUE_BATCH]], "due": len(due), "total": len(docs)})

    @bp.route("/api/practice/answer", methods=["POST"])
    @login_required
    def practice_answer():
        """Record one answer. The card is made the first time its sentence is practised."""
        data = request.get_json(silent=True) or {}
        chuukese, answer = _text(data, "chuukese", 1500), _text(data, "answer", 200)
        if not chuukese or not answer or fold(answer) not in fold(chuukese):
            return jsonify({"error": "A card needs a sentence and the word left out of it"}), 400
        correct = bool(data.get("correct"))
        c, email = col(CARDS), _lib.current_email()
        if c is None or not email:
            return jsonify({"error": "Database unavailable"}), 503
        key = item_id(f"{fold(answer)}|{fold(chuukese)}")
        moment = now()
        held = cosmos_retry(lambda: c.find_one({"user_email": email, "kind": CARDS, "item_id": key}))
        if held:
            box = next_box(int(held.get("box") or 0), correct)
            change = {
                "box": box,
                "due": moment + timedelta(days=INTERVALS[box]),
                "seen": int(held.get("seen") or 0) + 1,
                "right": int(held.get("right") or 0) + (1 if correct else 0),
                "updated_at": moment,
            }
            cosmos_retry(lambda: c.update_one({"_id": held["_id"], "user_email": email}, {"$set": change}))
            held.update(change)
            return jsonify({"card": card(held)})
        if cosmos_retry(lambda: c.count_documents({"user_email": email, "kind": CARDS})) >= MAX_CARDS:
            return jsonify({"error": f"You have {MAX_CARDS} practice cards, which is the most that are kept."}), 400
        box = next_box(-1, correct)  # first time right starts in box 0: back tomorrow
        doc = {
            "user_email": email,
            "kind": CARDS,
            "item_id": key,
            "word": _text(data, "word", 200) or answer,
            "chuukese": chuukese,
            "answer": answer,
            "english": _text(data, "english", 2500),
            "citation": _text(data, "citation", 200),
            "box": box,
            "due": moment + timedelta(days=INTERVALS[box]),
            "seen": 1,
            "right": 1 if correct else 0,
            "created_at": moment,
            "updated_at": moment,
        }
        doc["_id"] = cosmos_retry(lambda: c.insert_one(doc)).inserted_id
        return jsonify({"card": card(doc)}), 201

    return bp
