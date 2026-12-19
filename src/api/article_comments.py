"""A person's own comments under the study questions of an analysed article.

An article analysis is shared: everyone opens the same one. A comment is not.
Each belongs to the person who wrote it, is kept by their email, and no route
here reads or changes anyone else's.

A comment is typed in English or Chuukese. Claude gives it in both, sentence
by sentence; each Chuukese sentence is looked up word by word in the
dictionary and given a close-to-Chuukese English reading; and the stored
sentences (from wol.jw.org) closest in meaning are kept with it as examples.
The dictionary maps are not stored: they are read fresh each time, so a
corrected definition shows in old comments too.
"""

from __future__ import annotations

import re
from datetime import datetime, timezone

from flask import Blueprint, jsonify, request

from src.api import user_library as _lib
from src.core import sentence_analysis as _sa

COLLECTION = "article_comments"
MAX_TEXT = 800
MAX_PER_ARTICLE = 60
EXAMPLES = 5


def article_key(url: str) -> str:
    """One key per article however its address was typed."""
    url = re.sub(r"[#?].*$", "", (url or "").strip())
    return re.sub(r"^https?://(www\.)?", "", url, flags=re.I).rstrip("/").lower()


def first_sense(english: str) -> str:
    """The first meaning an entry lists, for the gloss line given to Claude."""
    plain = re.sub(r"\([^)]*\)|\[[^\]]*\]", " ", english or "")
    return next((s.strip() for s in re.split(r"[;,/]|\sor\s", plain) if s.strip()), "")


def from_wol(row: dict) -> bool:
    """A stored sentence that was published on wol.jw.org: an analysed article,
    or a library pair marked as coming from there. A person's own correction or
    a conversation line is not an example of published Chuukese."""
    return row.get("source") == "article" or "wol" in (row.get("reference") or "").lower() or "wol.jw.org" in (row.get("link") or "")


def create_blueprint(get_db, login_required, cosmos_retry, comment, comment_error, analyze_text, readings=None, find_similar=None):
    """`comment(text, question, question_english)` returns the sentences in both
    languages; `analyze_text(text)` the dictionary maps; `readings(items)` the
    close-to-Chuukese English of each sentence; `find_similar(english, chuukese,
    context)` stored sentences close in meaning."""
    bp = Blueprint("article_comments", __name__)

    def col():
        db = getattr(get_db(), "db", None)
        return db[COLLECTION] if db is not None else None

    def serialize(doc: dict) -> dict:
        return {
            "id": str(doc["_id"]),
            "paragraph": doc.get("paragraph"),
            "text": doc.get("text", ""),
            "written_in": doc.get("written_in", "english"),
            "sentences": [
                {**s, "words": [{"original": w, "key": w.lower()} for w in _sa.words_in(s.get("chk", ""))]}
                for s in doc.get("sentences") or []
            ],
            "examples": doc.get("examples") or [],
            "updated_at": doc["updated_at"].isoformat() if isinstance(doc.get("updated_at"), datetime) else None,
        }

    def maps_for(docs: list[dict]) -> dict:
        text = "\n".join(s.get("chk", "") for d in docs for s in d.get("sentences") or [])
        return analyze_text(text) if text.strip() else {"dictionary": {}, "similar": {}, "phrases": {}}

    def build(text: str, question: str, question_english: str) -> dict:
        """Everything kept with a comment, from the words the person typed."""
        got = comment(text, question, question_english)
        sentences = [{"chk": s["chk"], "en": s["en"], "reads_as": ""} for s in got["sentences"]]
        found = analyze_text("\n".join(s["chk"] for s in sentences)).get("dictionary") or {}
        if readings:
            items = []
            for s in sentences:
                glosses = [[w, first_sense((found.get(w.lower()) or {}).get("english") or "")] for w in _sa.words_in(s["chk"])]
                items.append({"chuukese": s["chk"], "glosses": glosses, "transliteration": " ".join(g or "?" for _, g in glosses), "english": s["en"]})
            try:
                for s, r in zip(sentences, readings(items)):
                    s["reads_as"] = r.get("sentence", "")
            except Exception:  # the comment is still worth keeping without this line
                pass
        examples = []
        if find_similar:
            try:
                hits = find_similar(" ".join(s["en"] for s in sentences), " ".join(s["chk"] for s in sentences), question_english)
                examples = [{k: h.get(k) or "" for k in ("chk", "en", "source", "reference", "link")} for h in hits if from_wol(h)][:EXAMPLES]
            except Exception:
                pass
        return {"written_in": got["written_in"], "sentences": sentences, "examples": examples}

    def payload():
        data = request.get_json(silent=True) or {}
        text = (data.get("text") or "").strip()
        if not text:
            return None, (jsonify({"error": "Type your comment first"}), 400)
        if len(text) > MAX_TEXT:
            return None, (jsonify({"error": f"A comment can be up to {MAX_TEXT} characters"}), 400)
        return {"text": text, "question": str(data.get("question") or "")[:1000], "question_english": str(data.get("question_english") or "")[:1000]}, None

    def object_id(comment_id):
        from bson import ObjectId
        from bson.errors import InvalidId

        try:
            return ObjectId(comment_id)
        except (InvalidId, TypeError):
            return None

    @bp.route("/api/article-comments", methods=["GET"])
    @login_required
    def api_list():
        """My comments on one article, with the dictionary maps for their words."""
        key = article_key(request.args.get("url", ""))
        c = col()
        if not key or c is None:
            return jsonify({"comments": [], "dictionary": {}, "similar": {}, "phrases": {}})
        docs = cosmos_retry(lambda: list(c.find({"user_email": _lib.current_email(), "article": key})))
        docs.sort(key=lambda d: (d.get("paragraph") or 0, d.get("created_at") or datetime.min.replace(tzinfo=timezone.utc)))
        return jsonify({"comments": [serialize(d) for d in docs], **maps_for(docs)})

    @bp.route("/api/article-comments", methods=["POST"])
    @login_required
    def api_add():
        data = request.get_json(silent=True) or {}
        key = article_key(data.get("url", ""))
        paragraph = data.get("paragraph")
        if not key or not isinstance(paragraph, int):
            return jsonify({"error": "url and paragraph are required"}), 400
        fields, bad = payload()
        if bad:
            return bad
        c = col()
        email = _lib.current_email()
        if c is None or not email:
            return jsonify({"error": "Database unavailable"}), 503
        if cosmos_retry(lambda: c.count_documents({"user_email": email, "article": key})) >= MAX_PER_ARTICLE:
            return jsonify({"error": f"You have {MAX_PER_ARTICLE} comments on this article. Delete one to add another."}), 400
        try:
            built = build(**fields)
        except Exception as e:
            return jsonify({"error": comment_error(e)}), 502
        now = datetime.now(timezone.utc)
        doc = {"user_email": email, "article": key, "paragraph": paragraph, "text": fields["text"], **built, "created_at": now, "updated_at": now}
        doc["_id"] = cosmos_retry(lambda: c.insert_one(doc)).inserted_id
        return jsonify({"comment": serialize(doc), **maps_for([doc])})

    @bp.route("/api/article-comments/<comment_id>", methods=["PUT"])
    @login_required
    def api_change(comment_id):
        """New words for one of my comments: translated and looked up again."""
        oid, c = object_id(comment_id), col()
        mine = {"_id": oid, "user_email": _lib.current_email()}
        doc = cosmos_retry(lambda: c.find_one(mine)) if oid and c is not None and mine["user_email"] else None
        if not doc:
            return jsonify({"error": "Not found"}), 404
        fields, bad = payload()
        if bad:
            return bad
        try:
            built = build(**fields)
        except Exception as e:
            return jsonify({"error": comment_error(e)}), 502
        change = {"text": fields["text"], **built, "updated_at": datetime.now(timezone.utc)}
        cosmos_retry(lambda: c.update_one(mine, {"$set": change}))
        doc.update(change)
        return jsonify({"comment": serialize(doc), **maps_for([doc])})

    @bp.route("/api/article-comments/<comment_id>", methods=["DELETE"])
    @login_required
    def api_delete(comment_id):
        oid, c = object_id(comment_id), col()
        email = _lib.current_email()
        if not oid or c is None or not email:
            return jsonify({"error": "Not found"}), 404
        gone = cosmos_retry(lambda: c.delete_one({"_id": oid, "user_email": email})).deleted_count
        return (jsonify({"success": True}), 200) if gone else (jsonify({"error": "Not found"}), 404)

    return bp
