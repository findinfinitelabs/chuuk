"""
Verb suggestions and the most used verbs come from the rows held in memory.
Verb lookup route: a verb with its subject pronouns, object suffixes and
stored examples. See src/core/verb_forms.py. No wol.jw.org access here; the
page uses the existing /api/wol/verb-examples behind a button for that.
"""

from __future__ import annotations

import datetime as dt
import logging
import time
from typing import Callable

import requests
from flask import Blueprint, jsonify, request

from src.core import entry_browser, verb_forms

log = logging.getLogger(__name__)

COUNTS_COLLECTION = "wol_counts"
COUNT_TTL_DAYS = 30
MAX_COUNT_WORDS = 6
SPACING_SECONDS = 1.5


def create_blueprint(get_db: Callable, login_required: Callable, wol_search: Callable | None = None, entry_rows=None) -> Blueprint:
    """`wol_search()` returns the shared WOLSearch client; used only by the
    counts route, which runs on an explicit click and caches its answers."""
    bp = Blueprint("verb_lookup", __name__)
    built: dict = {}  # the verbs and the most used ones, remade when the rows change

    def verbs() -> dict | None:
        """None while the dictionary is still being read into memory."""
        if entry_rows is None or not entry_rows.ready():
            if entry_rows is not None:
                entry_rows.warm()
            return None
        rows = entry_rows.rows()
        stamp = entry_rows.stamp()
        if built.get("stamp") != stamp:
            built.update(stamp=stamp, rows=verb_forms.verb_rows(rows), common=verb_forms.common_verbs(rows), said=verb_forms.sentence_words(rows), people=verb_forms.person_words(rows), spelled=verb_forms.marker_spellings(rows))
        return built

    @bp.route("/api/verbs/suggest", methods=["GET"])
    @login_required
    def verb_suggest():
        """Verbs to offer while someone types, in Chuukese or English."""
        have = verbs()
        return jsonify({"suggestions": entry_browser.suggest(have["rows"], request.args.get("q", "")[:60]) if have else [], "ready": have is not None})

    @bp.route("/api/verbs/common", methods=["GET"])
    @login_required
    def verb_common():
        """The verbs used most in the stored sentences, and the words for I, you, we, my, our…"""
        have = verbs()
        return jsonify({"verbs": have["common"] if have else [], "people": have["people"] if have else [], "ready": have is not None})

    @bp.route("/api/verbs/lookup", methods=["GET"])
    @login_required
    def verb_lookup():
        q = (request.args.get("q") or "").strip()
        if not q:
            return jsonify({"error": "A verb is required"}), 400
        if len(q) > 60:
            return jsonify({"error": "Too long (60 characters max)"}), 400
        try:
            limit = max(5, min(int(request.args.get("limit", 30) or 30), 100))
        except ValueError:
            limit = 30
        found = verb_forms.lookup(get_db(), q, example_limit=limit)
        # Which forms are used in the stored sentences; None while those are still being read.
        have = verbs()
        said = have["said"] if have else None
        if have:  # markers as wol.jw.org spells them: úa, áúpwe
            for row in found["subjects"]:
                for cell in row["cells"]:
                    marker = have["spelled"].get(verb_forms.norm(cell["marker"]), cell["marker"])
                    cell.update(marker=marker, chuukese=f"{marker} {cell['chuukese'].split(' ', 1)[1]}")
        used = {verb_forms.norm(e["form"]) for e in found["examples"]}
        for o in found["objects"]:
            o["in_sentences"] = verb_forms.norm(o["form"]) in used or (verb_forms.norm(o["form"]) in said if said is not None else None)
        return jsonify(found), 200

    @bp.route("/api/verbs/wol-counts", methods=["POST"])
    @login_required
    def wol_counts():
        """Occurrence counts on wol.jw.org for a few words, from the cache when
        fresh, else one spaced request per word. Never called automatically."""
        data = request.get_json(silent=True) or {}
        words = [str(w).strip() for w in (data.get("words") or []) if str(w).strip()][:MAX_COUNT_WORDS]
        if not words:
            return jsonify({"error": "words are required"}), 400
        db = get_db()
        col = db.db[COUNTS_COLLECTION] if db is not None and getattr(db, "db", None) is not None else None
        now = dt.datetime.utcnow()
        out, fetched = [], 0
        for w in words:
            cached = None
            if col is not None:
                try:
                    cached = col.find_one({"query": w.lower(), "lang": "chk"}, {"_id": 0})
                except Exception as e:  # pragma: no cover
                    log.warning("wol_counts cache read: %s", e)
            if cached and (now - (cached.get("fetched_at") or dt.datetime.min)).days < COUNT_TTL_DAYS:
                out.append({**cached, "cached": True})
                continue
            if wol_search is None:
                out.append({"query": w, "error": "wol.jw.org search is not available"})
                continue
            try:
                if fetched:
                    time.sleep(SPACING_SECONDS)
                c = wol_search().count(w)
                fetched += 1
                row = {**c, "query": w.lower(), "lang": "chk", "fetched_at": now}
                if col is not None:
                    try:
                        col.update_one({"query": w.lower(), "lang": "chk"}, {"$set": row}, upsert=True)
                    except Exception as e:  # pragma: no cover
                        log.warning("wol_counts cache write: %s", e)
                out.append({**row, "cached": False})
            except requests.RequestException as e:
                out.append({"query": w, "error": f"wol.jw.org: {e}"})
        return jsonify({"counts": out, "fetched": fetched}), 200

    return bp
