"""Definition review: proposals for better dictionary definitions, assigned to
translators.

Claude drafts a definition for each entry (scripts/definition_review_run.py).
The draft is a row in ``translation_reviews`` with ``kind: "definition"``, and
the entry carries a small ``definition_review`` flag (status, confidence,
assignee). Nothing in the entry's own definition changes until a person
accepts, or edits and accepts, the proposal here; the previous values go into
the entry's ``history``.

Admins see every row and assign them; a translator sees, and may decide, only
the rows assigned to them.
"""

from __future__ import annotations

import re
import time
from datetime import datetime, timezone

from flask import Blueprint, jsonify, request, session

from src.core import definition_style as ds
from src.utils.cosmos_retry import retry_throttled

KIND = "definition"
PER_PAGE = 50
MAX_ASSIGN = 500
SUMMARY_TTL = 60
_summary_cache: dict = {"at": 0.0, "data": None}


def _entry_filter(entry_id: str) -> dict:
    from bson import ObjectId
    from bson.errors import InvalidId

    try:
        return {"_id": ObjectId(entry_id)}
    except (InvalidId, TypeError):
        return {"_id": entry_id}


def _clean_proposed(raw: dict) -> dict:
    """The fields of a proposal a reviewer may send back, in the house style."""
    senses = []
    for s in raw.get("senses") or []:
        examples = [
            {"chuukese": str(e.get("chuukese", "")).strip(), "english": str(e.get("english", "")).strip()}
            for e in (s.get("examples") or [])
            if str(e.get("chuukese", "")).strip()
        ]
        senses.append({"definition": str(s.get("definition", "")).strip(), "examples": examples})
    return {
        "gloss": str(raw.get("gloss", "")).strip(),
        "senses": [s for s in senses if s["definition"]],
        "form": str(raw.get("form", "")).strip(),
        "literal": str(raw.get("literal", "")).strip(),
        "see": str(raw.get("see", "")).strip(),
        "grammar_note": str(raw.get("grammar_note", "")).strip(),
        "wol_refs": [c for c in (raw.get("wol_refs") or []) if re.fullmatch(r"W\d{6,}(\.\d+)?", str(c))],
    }


def _serialize(doc: dict) -> dict:
    out = dict(doc)
    out["id"] = str(out.pop("_id", ""))
    for f in ("created_at", "updated_at", "decided_at", "assigned_at"):
        if hasattr(out.get(f), "isoformat"):
            out[f] = out[f].isoformat()
    return out


def install(app, get_db, get_user_db, role_required) -> Blueprint:
    bp = Blueprint("definition_reviews", __name__)

    def reviews():
        db = get_db()
        return None if db is None or db.db is None else db.db["translation_reviews"]

    def entries():
        db = get_db()
        return None if db is None else db.dictionary_collection

    def me() -> tuple[str, str]:
        return (session.get("user_email") or "").lower(), session.get("user_role") or "user"

    def can_decide(row: dict) -> bool:
        email, role = me()
        return role == "admin" or (bool(email) and (row.get("assignee") or "").lower() == email)

    def build_query() -> dict:
        email, role = me()
        q: dict = {"kind": KIND}
        status = (request.args.get("status") or "").strip()
        if status:
            q["status"] = status
        assignee = (request.args.get("assignee") or "").strip().lower()
        if role != "admin":
            q["assignee"] = email  # translators only ever see their own
        elif assignee == "none":
            q["assignee"] = None
        elif assignee:
            q["assignee"] = assignee
        lo, hi = request.args.get("min_conf", type=int), request.args.get("max_conf", type=int)
        if lo is not None or hi is not None:
            q["confidence_pct"] = {
                **({"$gte": lo} if lo is not None else {}),
                **({"$lte": hi} if hi is not None else {}),
            }
        if request.args.get("verified") in ("0", "1"):
            q["verified"] = request.args["verified"] == "1"
        text = (request.args.get("q") or "").strip()
        if text:
            q["headword"] = {"$regex": re.escape(text), "$options": "i"}
        return q

    @bp.route("/api/definition-reviews", methods=["GET"])
    @role_required("admin", "translator")
    def list_reviews():
        col = reviews()
        if col is None:
            return jsonify({"error": "Database unavailable"}), 503
        try:
            q = build_query()
            page = max(1, request.args.get("page", 1, type=int))
            per = max(1, min(request.args.get("per_page", PER_PAGE, type=int), 200))
            total = retry_throttled(lambda: col.count_documents(q))
            docs = retry_throttled(
                lambda: list(col.find(q).sort("_id", 1).skip((page - 1) * per).limit(per))
            )
            return jsonify({"items": [_serialize(d) for d in docs], "total": total, "page": page, "per_page": per})
        except Exception as e:
            return jsonify({"error": str(e)}), 500

    @bp.route("/api/definition-reviews/summary", methods=["GET"])
    @role_required("admin", "translator")
    def summary():
        col = reviews()
        if col is None:
            return jsonify({"error": "Database unavailable"}), 503
        email, role = me()
        now = time.time()
        key = "all" if role == "admin" else email
        cached = _summary_cache.get(key)
        if cached and now - cached["at"] < SUMMARY_TTL:
            return jsonify(cached["data"])
        try:
            base = {"kind": KIND} if role == "admin" else {"kind": KIND, "assignee": email}

            def n(extra):
                return retry_throttled(lambda: col.count_documents({**base, **extra}))

            data = {
                "total": n({}),
                "status": {s: n({"status": s}) for s in ("pending", "applied", "rejected")},
                "pending_bands": {
                    "high": n({"status": "pending", "confidence_pct": {"$gte": 85}}),
                    "medium": n({"status": "pending", "confidence_pct": {"$gte": 50, "$lt": 85}}),
                    "low": n({"status": "pending", "confidence_pct": {"$lt": 50}}),
                },
            }
            if role == "admin":
                data["unassigned"] = n({"status": "pending", "assignee": None})
                data["assigned"] = {}
                for u in _translators(get_user_db):
                    count = n({"status": "pending", "assignee": u["email"].lower()})
                    if count:
                        data["assigned"][u["email"].lower()] = count
            _summary_cache[key] = {"at": now, "data": data}
            return jsonify(data)
        except Exception as e:
            return jsonify({"error": str(e)}), 500

    @bp.route("/api/definition-reviews/assignees", methods=["GET"])
    @role_required("admin")
    def assignees():
        return jsonify({"assignees": _translators(get_user_db)})

    @bp.route("/api/definition-reviews/assign", methods=["POST"])
    @role_required("admin")
    def assign():
        col, entry_col = reviews(), entries()
        if col is None or entry_col is None:
            return jsonify({"error": "Database unavailable"}), 503
        data = request.get_json(silent=True) or {}
        target = (data.get("assignee") or "").strip().lower() or None
        if target and target not in {u["email"].lower() for u in _translators(get_user_db)}:
            return jsonify({"error": "That person is not a translator or admin"}), 400
        try:
            from bson import ObjectId

            if data.get("ids"):
                q = {"kind": KIND, "_id": {"$in": [ObjectId(i) for i in data["ids"][:MAX_ASSIGN]]}}
                limit = MAX_ASSIGN
            else:
                flt = data.get("filter") or {}
                q = {"kind": KIND, "status": "pending"}
                if flt.get("unassigned"):
                    q["assignee"] = None
                if flt.get("min_conf") is not None or flt.get("max_conf") is not None:
                    q["confidence_pct"] = {
                        **({"$gte": int(flt["min_conf"])} if flt.get("min_conf") is not None else {}),
                        **({"$lte": int(flt["max_conf"])} if flt.get("max_conf") is not None else {}),
                    }
                if len(q) == 2:
                    return jsonify({"error": "A filter or ids are required"}), 400
                limit = min(int(flt.get("limit") or 100), MAX_ASSIGN)
            rows = retry_throttled(lambda: list(col.find(q, {"entry_id": 1}).sort("_id", 1).limit(limit)))
            now = datetime.now(timezone.utc)
            by = me()[0]
            for r in rows:
                retry_throttled(
                    lambda r=r: col.update_one(
                        {"_id": r["_id"]},
                        {"$set": {"assignee": target, "assigned_by": by, "assigned_at": now, "updated_at": now}},
                    )
                )
                retry_throttled(
                    lambda r=r: entry_col.update_one(
                        _entry_filter(r["entry_id"]), {"$set": {"definition_review.assignee": target}}
                    )
                )
                time.sleep(0.1)
            _summary_cache.clear()
            return jsonify({"success": True, "assigned": len(rows), "assignee": target})
        except Exception as e:
            return jsonify({"error": str(e)}), 500

    def apply_row(row: dict, proposed: dict, by: str) -> dict:
        entry_col = entries()
        flt = _entry_filter(row["entry_id"])
        entry = retry_throttled(lambda: entry_col.find_one(flt))
        if not entry:
            raise LookupError("Dictionary entry no longer exists")
        problems = ds.style_problems({**proposed, "senses": proposed["senses"]})
        if problems:
            raise ValueError("Not in house style: " + "; ".join(problems[:3]))
        if not proposed["senses"] or not proposed["gloss"]:
            raise ValueError("A gloss and at least one definition are required")
        changes = {
            "english_translation": proposed["gloss"],
            "definition": ds.render_definition(proposed["senses"]),
            "definition_senses": proposed["senses"],
            "form": proposed["form"],
            "literal": proposed["literal"],
            "see_also": proposed["see"],
            "grammar_note": proposed["grammar_note"],
            "wol_refs": proposed["wol_refs"],
        }
        now = datetime.now(timezone.utc)
        before = {k: entry.get(k) for k in changes}
        retry_throttled(
            lambda: entry_col.update_one(
                flt,
                {
                    "$set": {
                        **changes,
                        "date_modified": now,
                        "edited_by": by,
                        "definition_review.status": "applied",
                    },
                    "$push": {
                        "history": {
                            "at": now,
                            "by": by,
                            "review_id": str(row["_id"]),
                            "kind": KIND,
                            "before": before,
                            "after": changes,
                        }
                    },
                },
            )
        )
        return changes

    def decide_one(row: dict, action: str, proposed_raw: dict | None, note: str, by: str) -> str:
        col, entry_col = reviews(), entries()
        now = datetime.now(timezone.utc)
        if action == "reopen":
            status = "pending"
            retry_throttled(
                lambda: col.update_one(
                    {"_id": row["_id"]},
                    {"$set": {"status": status, "updated_at": now}, "$unset": {"decided_by": "", "decided_at": ""}},
                )
            )
        elif action == "reject":
            status = "rejected"
            retry_throttled(
                lambda: col.update_one(
                    {"_id": row["_id"]},
                    {"$set": {"status": status, "decided_by": by, "decided_at": now, "decision_note": note, "updated_at": now}},
                )
            )
        else:
            status = "applied"
            proposed = _clean_proposed(proposed_raw if proposed_raw is not None else row.get("proposed") or {})
            applied = apply_row(row, proposed, by)
            retry_throttled(
                lambda: col.update_one(
                    {"_id": row["_id"]},
                    {
                        "$set": {
                            "status": status,
                            "proposed": proposed,
                            "applied_changes": applied,
                            "decided_by": by,
                            "decided_at": now,
                            "decision_note": note,
                            "updated_at": now,
                        }
                    },
                )
            )
        if status != "applied":
            retry_throttled(
                lambda: entry_col.update_one(
                    _entry_filter(row["entry_id"]), {"$set": {"definition_review.status": status}}
                )
            )
        _summary_cache.clear()
        return status

    @bp.route("/api/definition-reviews/<review_id>/decide", methods=["POST"])
    @role_required("admin", "translator")
    def decide(review_id):
        col = reviews()
        if col is None:
            return jsonify({"error": "Database unavailable"}), 503
        try:
            row = retry_throttled(lambda: col.find_one({**_entry_filter(review_id), "kind": KIND}))
            if not row:
                return jsonify({"error": "Not found"}), 404
            if not can_decide(row):
                return jsonify({"error": "This definition is not assigned to you"}), 403
            data = request.get_json(silent=True) or {}
            action = data.get("action")
            if action not in ("accept", "reject", "reopen"):
                return jsonify({"error": "action must be accept, reject or reopen"}), 400
            status = decide_one(row, action, data.get("proposed"), data.get("note", ""), me()[0])
            return jsonify({"success": True, "status": status})
        except (ValueError, LookupError) as e:
            return jsonify({"error": str(e)}), 400
        except Exception as e:
            return jsonify({"error": str(e)}), 500

    @bp.route("/api/definition-reviews/bulk-accept", methods=["POST"])
    @role_required("admin")
    def bulk_accept():
        """Accept pending proposals at or above a confidence, a page at a time."""
        col = reviews()
        if col is None:
            return jsonify({"error": "Database unavailable"}), 503
        data = request.get_json(silent=True) or {}
        min_conf = int(data.get("min_conf") or 0)
        if min_conf < 85:
            return jsonify({"error": "Bulk accept needs a minimum confidence of at least 85"}), 400
        limit = max(1, min(int(data.get("limit") or 50), 200))
        try:
            rows = retry_throttled(
                lambda: list(
                    col.find(
                        {
                            "kind": KIND,
                            "status": "pending",
                            "confidence_pct": {"$gte": min_conf},
                            "evidence.problems.0": {"$exists": False},
                        }
                    )
                    .sort("_id", 1)
                    .limit(limit)
                )
            )
            done, failed = 0, []
            for row in rows:
                try:
                    decide_one(row, "accept", None, "bulk accepted", me()[0])
                    done += 1
                except (ValueError, LookupError) as e:
                    failed.append({"headword": row.get("headword"), "error": str(e)})
                time.sleep(0.15)
            return jsonify({"success": True, "accepted": done, "failed": failed, "more": len(rows) == limit})
        except Exception as e:
            return jsonify({"error": str(e)}), 500

    app.register_blueprint(bp)
    return bp


def _translators(get_user_db) -> list[dict]:
    udb = get_user_db()
    if not udb or not udb.is_connected():
        return []
    out = []
    for u in udb.get_all_users():
        if u.get("role") in ("translator", "admin") and u.get("email"):
            out.append({"email": u["email"], "name": u.get("name") or u["email"], "role": u["role"]})
    return sorted(out, key=lambda u: u["name"].lower())
