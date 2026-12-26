"""Rewards for words verified in the Translation Game.

Linking a Chuukese word to its English inside a confirmed match earns the
person that word, once. A word counts toward a reward when the person is a
translator or native speaker (marked by an admin on the Users page), or when
such a person has made the same link. Until then it waits.

Rewards are thresholds of counted words (500 words: a $10 gift card). Nothing
is sent from here: an admin sees who has reached what, sends the card
themselves, and marks it sent.

Everything is kept in ``user_library`` (the database takes no new
collections): kind "game_word" per person and word pair, kind "reward" per
person and reward sent, and one "reward_settings" row for the thresholds.
"""

from __future__ import annotations

from datetime import datetime, timezone

from flask import Blueprint, jsonify, request

from src.api import user_library as _lib
from src.api.learner import fold, item_id

WORDS = "game_word"
SENT = "reward"
SETTINGS = "reward_settings"
SITE = "__site__"
DEFAULT_TIERS = [
    {"words": 500, "amount": 10, "label": "gift card"},
    {"words": 1000, "amount": 25, "label": "gift card"},
]
MAX_TIERS = 8


def pair_id(chuukese: str, english: str) -> str:
    return item_id(f"{fold(chuukese)}|{fold(english)}")


def clean_tiers(raw) -> list[dict]:
    """Thresholds as kept: whole words above zero, each once, smallest first."""
    out: dict[int, dict] = {}
    for t in (raw or [])[: MAX_TIERS * 2]:
        try:
            words, amount = int(t.get("words")), float(t.get("amount"))
        except (TypeError, ValueError, AttributeError):
            continue
        if words > 0 and amount > 0:
            out[words] = {"words": words, "amount": round(amount, 2), "label": " ".join(str(t.get("label") or "gift card").split())[:60]}
    return [out[w] for w in sorted(out)][:MAX_TIERS]


def create_blueprint(get_db, login_required, role_required, cosmos_retry, get_users, set_trusted, now=lambda: datetime.now(timezone.utc)):
    """``get_users()`` lists the users ({"email", "name", "trusted_translator"});
    ``set_trusted(email, bool)`` stores the mark and says whether the user exists."""
    bp = Blueprint("rewards", __name__)

    def col():
        return _lib.collection(get_db())

    def trusted_emails() -> set[str]:
        return {str(u.get("email") or "").lower() for u in get_users() if u.get("trusted_translator")}

    def tiers(c) -> list[dict]:
        doc = cosmos_retry(lambda: c.find_one({"user_email": SITE, "kind": SETTINGS, "item_id": "tiers"}))
        return clean_tiers((doc or {}).get("tiers")) or DEFAULT_TIERS

    def record(pairs: list[dict], article_id: str = "") -> int:
        """Credit the signed-in person with the word pairs they just linked.
        Returns how many were new to them. Called by the game when it saves
        word pairs; never raises, so a reward problem cannot lose a match."""
        try:
            c, email = col(), _lib.current_email()
            if c is None or not email:
                return 0
            trusted = email in trusted_emails()
            moment, new = now(), 0
            for pair in pairs:
                chuukese, english = " ".join(str(pair.get("chuukese") or "").split())[:200], " ".join(str(pair.get("english") or "").split())[:300]
                if not chuukese or not english or chuukese.isdigit():
                    continue
                key = pair_id(chuukese, english)
                if cosmos_retry(lambda key=key: c.find_one({"user_email": email, "kind": WORDS, "item_id": key})):
                    continue
                # Counted at once for a translator; for anyone else, when a translator has linked the same pair.
                counted = trusted or bool(cosmos_retry(lambda key=key: c.find_one({"kind": WORDS, "item_id": key, "by_trusted": True})))
                cosmos_retry(lambda key=key, chuukese=chuukese, english=english, counted=counted: c.insert_one({
                    "user_email": email, "kind": WORDS, "item_id": key, "chuukese": chuukese, "english": english,
                    "counted": counted, "by_trusted": trusted, "article_id": str(article_id or ""), "created_at": moment,
                }))
                new += 1
                if trusted:  # the same link made earlier by others now counts for them
                    cosmos_retry(lambda key=key: c.update_many({"kind": WORDS, "item_id": key, "counted": False}, {"$set": {"counted": True, "counted_at": moment}}))
            return new
        except Exception:  # noqa: BLE001
            return 0

    def standing(c, email: str, levels: list[dict]) -> dict:
        docs = cosmos_retry(lambda: list(c.find({"user_email": email, "kind": WORDS})))
        counted = sum(1 for d in docs if d.get("counted"))
        sent = {d.get("item_id"): d for d in cosmos_retry(lambda: list(c.find({"user_email": email, "kind": SENT})))}
        rewards = []
        for t in levels:
            got = sent.get(f"tier:{t['words']}")
            rewards.append({**t, "earned": counted >= t["words"], "sent": bool(got), "sent_at": got["sent_at"].isoformat() if got and isinstance(got.get("sent_at"), datetime) else None})
        ahead = next((t for t in levels if counted < t["words"]), None)
        return {"counted": counted, "waiting": len(docs) - counted, "rewards": rewards, "next": ahead}

    @bp.route("/api/game/rewards", methods=["GET"])
    @login_required
    def my_rewards():
        """My verified words and how far they are toward each reward."""
        c, email = col(), _lib.current_email()
        if c is None or not email:
            return jsonify({"counted": 0, "waiting": 0, "rewards": [], "next": None, "trusted": False})
        return jsonify({**standing(c, email, tiers(c)), "trusted": email in trusted_emails()})

    @bp.route("/api/admin/rewards", methods=["GET"])
    @role_required("admin")
    def admin_rewards():
        """Everyone with game words: their count, and the rewards they have reached."""
        c = col()
        if c is None:
            return jsonify({"people": [], "tiers": DEFAULT_TIERS})
        levels = tiers(c)
        users = {str(u.get("email") or "").lower(): u for u in get_users()}
        emails = {d.get("user_email") for d in cosmos_retry(lambda: list(c.find({"kind": WORDS}, {"user_email": 1})))}
        people = []
        for email in sorted(e for e in emails if e):
            user = users.get(email) or {}
            people.append({"email": email, "name": user.get("name") or "", "trusted": bool(user.get("trusted_translator")), **standing(c, email, levels)})
        people.sort(key=lambda p: -p["counted"])
        return jsonify({"people": people, "tiers": levels})

    @bp.route("/api/admin/rewards/tiers", methods=["PUT"])
    @role_required("admin")
    def admin_tiers():
        c = col()
        levels = clean_tiers((request.get_json(silent=True) or {}).get("tiers"))
        if c is None:
            return jsonify({"error": "Database unavailable"}), 503
        if not levels:
            return jsonify({"error": "Give at least one reward: a number of words and an amount"}), 400
        query = {"user_email": SITE, "kind": SETTINGS, "item_id": "tiers"}
        if cosmos_retry(lambda: c.find_one(query)):
            cosmos_retry(lambda: c.update_one(query, {"$set": {"tiers": levels, "updated_at": now()}}))
        else:
            cosmos_retry(lambda: c.insert_one({**query, "tiers": levels, "updated_at": now()}))
        return jsonify({"tiers": levels})

    @bp.route("/api/admin/rewards/sent", methods=["POST", "DELETE"])
    @role_required("admin")
    def admin_sent():
        """Mark a reward as sent to someone (POST), or take the mark back (DELETE)."""
        data = request.get_json(silent=True) or {}
        email = str(data.get("email") or "").strip().lower()
        c = col()
        try:
            words = int(data.get("words"))
        except (TypeError, ValueError):
            return jsonify({"error": "Which reward?"}), 400
        if c is None or not email:
            return jsonify({"error": "Which person?"}), 400
        query = {"user_email": email, "kind": SENT, "item_id": f"tier:{words}"}
        if request.method == "DELETE":
            cosmos_retry(lambda: c.delete_one(query))
            return jsonify({"success": True})
        level = next((t for t in tiers(c) if t["words"] == words), None)
        if level is None:
            return jsonify({"error": "There is no reward at that number of words"}), 404
        if standing(c, email, [level])["counted"] < words:
            return jsonify({"error": "This person has not reached that reward yet"}), 400
        if not cosmos_retry(lambda: c.find_one(query)):
            cosmos_retry(lambda: c.insert_one({**query, "amount": level["amount"], "label": level["label"], "sent_at": now(), "sent_by": _lib.current_email()}))
        return jsonify({"success": True})

    @bp.route("/api/admin/users/<email>/trusted", methods=["PUT"])
    @role_required("admin")
    def admin_trusted(email):
        """Mark someone a translator or native speaker (or take the mark away).
        Marking them counts the words they have already linked."""
        trusted = bool((request.get_json(silent=True) or {}).get("trusted"))
        email = email.strip().lower()
        if not set_trusted(email, trusted):
            return jsonify({"error": "No such user"}), 404
        c = col()
        if c is not None and trusted:
            mine = cosmos_retry(lambda: list(c.find({"user_email": email, "kind": WORDS})))
            cosmos_retry(lambda: c.update_many({"user_email": email, "kind": WORDS}, {"$set": {"counted": True, "by_trusted": True}}))
            for key in {d.get("item_id") for d in mine}:  # and the same links made by others
                cosmos_retry(lambda key=key: c.update_many({"kind": WORDS, "item_id": key, "counted": False}, {"$set": {"counted": True}}))
        return jsonify({"success": True, "trusted": trusted})

    bp.record = record  # the game calls this when word pairs are saved
    return bp
