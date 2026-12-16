"""Language generator API: random Chuukese sentences from slot patterns."""
from __future__ import annotations

from flask import Blueprint, jsonify, request

from src.core import language_generator as lg


def install(app, role_required) -> Blueprint:
    bp = Blueprint("language_generator", __name__)

    @bp.route("/api/language-generator/options")
    @role_required("admin", "translator", "user")
    def options():
        d = lg.data()
        return jsonify(
            {
                "levels": [{"level": k, "label": v} for k, v in lg.LEVELS.items()],
                "tenses": list(lg.TENSES),
                "persons": [{"id": p["id"], "en": p["en"]} for p in d["persons"]],
                "counts": {k: len(d[k]) for k in ("verbs", "nouns", "descriptions", "places", "times", "companions")},
                "inferred": lg.inferred_notes(),
                "to_do": d.get("to_do", ""),
            }
        )

    @bp.route("/api/language-generator/generate", methods=["POST"])
    @role_required("admin", "translator", "user")
    def generate():
        body = request.get_json(silent=True) or {}
        try:
            level = int(body.get("level", 1))
            count = int(body.get("count", 10))
            seed = body.get("seed")
            sentences = lg.generate(
                level,
                count,
                seed=int(seed) if seed not in (None, "") else None,
                person_id=body.get("person") or None,
                tense=body.get("tense") or None,
            )
        except (ValueError, TypeError) as e:
            return jsonify({"error": str(e)}), 400
        return jsonify({"success": True, "level": level, "sentences": sentences})

    app.register_blueprint(bp)
    return bp
