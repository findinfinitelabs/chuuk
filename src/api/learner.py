"""A learner's own phrase bank and practice cards.

Both belong to the person who made them, are kept by their email, and no route
here reads or changes anyone else's.

Phrase bank: constructions worth reusing (in a talk, a comment, a
conversation), saved from the Watchtower Library page with their English, how
they are built and one real sentence.

Practice cards: a real sentence with one word left out. Answering a card moves
it between boxes (Leitner): right, and it comes back after a longer wait;
wrong, and it comes back tomorrow. Nothing here contacts wol.jw.org or Claude.

My words: a person's own word list. They type (or say) a word in either
language, the other language is found for them, and each word becomes a
flashcard on the same boxes. A day-by-day tally of what they added and
reviewed gives their progress and streak.

All are kept in the ``user_library`` collection, as kinds "phrase", "card",
"word" and "progress"
beside the links to saved searches and analyses: the shared-throughput
database is at its limit of 25 collections and refuses new ones. ``item_id``
is a hash of the folded text, so the collection's unique index on (user_email,
kind, item_id) keeps one of each per person.
"""

from __future__ import annotations

import hashlib
import re
import time
from datetime import datetime, timedelta, timezone

from flask import Blueprint, jsonify, request

from src.api import user_library as _lib
from src.core.word_evidence import plain
from src.core.word_usage import UsageIndex

PHRASES = "phrase"
CARDS = "card"
WORDS = "word"
PROGRESS = "progress"
MAX_WORDS = 2000
# A word counts as learned once it has been right this many times in a row.
LEARNED_BOX = 3
DAYS_KEPT = 120
DAYS_SHOWN = 14
USAGE_KEPT = 300  # seconds the sentences of a person's articles are kept
_DAY = re.compile(r"^\d{4}-\d{2}-\d{2}$")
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


def streak(days: dict, today: str) -> int:
    """Days in a row, up to today, on which something was added or reviewed.
    A day not yet touched today does not break a streak that reached yesterday."""
    def active(day: str) -> bool:
        d = days.get(day) or {}
        return bool(d.get("reviews") or d.get("added"))

    at = datetime.strptime(today, "%Y-%m-%d")
    if not active(today):
        at -= timedelta(days=1)
    count = 0
    while active(at.strftime("%Y-%m-%d")):
        count += 1
        at -= timedelta(days=1)
    return count


MAX_IMPORT = 600
_SPLIT = re.compile(r"\t+|\s+[-–—=]\s+|\s*[,;]\s+")


def _sides(text: str) -> list[tuple[str, str]]:
    """The two sides of each pair in a pasted list, in the order written.

    Two layouts are read. One pair a line, divided by a tab when the line has
    one, otherwise by the first " - ", " = " or comma. Or, as a flashcard page
    copies: one side on a line, the other on the next, and an empty line
    between cards."""
    blocks = [[ln.strip() for ln in block.splitlines() if ln.strip() and not ln.strip().lower().startswith("image:")]
              for block in re.split(r"\n\s*\n", text.replace("\r\n", "\n"))]
    blocks = [b for b in blocks if b]
    stacked = "\t" not in text and len(blocks) > 1 and sum(1 for b in blocks if len(b) >= 2) * 2 >= len(blocks)
    if stacked:
        return [(b[0], b[1]) for b in blocks if len(b) >= 2]
    out = []
    for line in text.splitlines():
        line = line.strip()
        parts = line.split("\t", 1) if "\t" in line else _SPLIT.split(line, maxsplit=1)
        if len(parts) == 2:
            out.append((parts[0], parts[1]))
    return out


def parse_list(text: str, chuukese_first: bool = True) -> list[tuple[str, str]]:
    """(chuukese, english) for each pair of a pasted list, once each."""
    out: list[tuple[str, str]] = []
    seen: set[str] = set()
    for a, b in _sides(text)[: MAX_IMPORT * 2]:
        a, b = " ".join(a.split())[:300], " ".join(b.split())[:300]
        if not a or not b:
            continue
        chuukese, english = (a, b) if chuukese_first else (b, a)
        chuukese = chuukese[:200]
        if fold(chuukese) in seen:
            continue
        seen.add(fold(chuukese))
        out.append((chuukese, english))
        if len(out) >= MAX_IMPORT:
            break
    return out


def create_blueprint(get_db, login_required, cosmos_retry, now=lambda: datetime.now(timezone.utc), counterpart=None, entries=None):
    """``counterpart(text, language)`` finds the other language for a word a
    person adds to their list: {"chuukese", "english", "source", "others"} or
    None when nothing was found. ``language`` is "auto", "en" or "chk".
    ``entries(words)`` gives what the dictionary holds for each Chuukese word of
    a list, ``{word: {"entry", "phrase", "words"}}``, from one lookup."""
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
            tally(c, email, today(data), reviews=1, right=1 if correct else 0)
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
        tally(c, email, today(data), reviews=1, right=1 if correct else 0)
        return jsonify({"card": card(doc)}), 201

    # ── Progress ─────────────────────────────────────────────────────────────

    def today(data) -> str:
        """The person's own date when they send a believable one (their day is
        not the server's), else today in UTC."""
        moment = now()
        asked = str((data or {}).get("day") or "")
        if _DAY.match(asked):
            try:
                given = datetime.strptime(asked, "%Y-%m-%d").replace(tzinfo=timezone.utc)
                if abs((given - moment).total_seconds()) <= 36 * 3600:
                    return asked
            except ValueError:
                pass
        return moment.strftime("%Y-%m-%d")

    def days_of(c, email) -> dict:
        doc = cosmos_retry(lambda: c.find_one({"user_email": email, "kind": PROGRESS, "item_id": "days"}))
        return dict((doc or {}).get("days") or {})

    def tally(c, email, day: str, reviews: int = 0, right: int = 0, added: int = 0) -> None:
        """Count something done on a day. Progress is a nicety: failing to
        count never fails the answer or the word being saved."""
        try:
            days = days_of(c, email)
            entry = dict(days.get(day) or {})
            for key, more in (("reviews", reviews), ("right", right), ("added", added)):
                entry[key] = int(entry.get(key) or 0) + more
            days[day] = entry
            for old in sorted(days)[:-DAYS_KEPT]:
                del days[old]
            query = {"user_email": email, "kind": PROGRESS, "item_id": "days"}
            if cosmos_retry(lambda: c.find_one(query)):
                cosmos_retry(lambda: c.update_one(query, {"$set": {"days": days, "updated_at": now()}}))
            else:
                cosmos_retry(lambda: c.insert_one({**query, "days": days, "created_at": now(), "updated_at": now()}))
        except Exception:  # noqa: BLE001
            pass

    def progress(c, email, docs: list[dict], day: str) -> dict:
        days = days_of(c, email)
        moment = now()
        at = datetime.strptime(day, "%Y-%m-%d")
        shown = [(at - timedelta(days=n)).strftime("%Y-%m-%d") for n in range(DAYS_SHOWN - 1, -1, -1)]
        return {
            "total": len(docs),
            "learned": sum(1 for d in docs if int(d.get("box") or 0) >= LEARNED_BOX),
            "due": sum(1 for d in docs if (aware(d.get("due")) or moment) <= moment),
            "streak": streak(days, day),
            "reviews": sum(int(v.get("reviews") or 0) for v in days.values()),
            "days": [{"day": d, **{k: int((days.get(d) or {}).get(k) or 0) for k in ("reviews", "right", "added")}} for d in shown],
        }

    # ── My words ─────────────────────────────────────────────────────────────

    def word(doc: dict) -> dict:
        out = {k: doc.get(k, "") for k in ("chuukese", "english", "source", "typed")}
        # The list is all lowercase, whatever was typed or stored before it was.
        out["chuukese"] = str(out["chuukese"] or "").lower()
        return {
            "id": str(doc["_id"]),
            **out,
            "others": [str(o).lower() for o in (doc.get("others") or [])],
            # How often it was used in the analysed articles when last counted; None before the first count.
            "used": {"count": int(used.get("count") or 0), "articles": int(used.get("articles") or 0)} if isinstance(used := doc.get("used"), dict) else None,
            "box": int(doc.get("box") or 0),
            "seen": int(doc.get("seen") or 0),
            "right": int(doc.get("right") or 0),
            "due": iso(aware(doc.get("due"))),
            "created_at": iso(aware(doc.get("created_at"))),
        }

    def with_dictionary(words: list[dict]) -> list[dict]:
        """Each word with the dictionary's entry beside it, so opening a row
        asks for nothing. Without it the page reads the entry when opened."""
        if entries is None or not words:
            return words
        try:
            found = entries([w["chuukese"] for w in words])
        except Exception:
            return words
        return [{**w, "dictionary": found[w["chuukese"]]} if w["chuukese"] in found else w for w in words]

    def my_words(c, email) -> list[dict]:
        docs = cosmos_retry(lambda: list(c.find({"user_email": email, "kind": WORDS})))
        docs.sort(key=lambda d: aware(d.get("created_at")) or datetime.min.replace(tzinfo=timezone.utc), reverse=True)
        return docs

    @bp.route("/api/my-words", methods=["GET"])
    @login_required
    def words_list():
        c, email = col(WORDS), _lib.current_email()
        if c is None or not email:
            return jsonify({"words": [], "progress": None})
        docs = my_words(c, email)
        return jsonify({"words": with_dictionary([word(d) for d in docs]), "progress": progress(c, email, docs, today(request.args))})

    # ── Where my words are used ──────────────────────────────────────────────
    # Counted in every article saved in Article Analysis, whoever analysed it.
    # The sentences are read once and kept a few minutes: every word of the
    # list is looked up in them, and again when its sentences are opened.
    usage_cache: dict = {}

    def usage_index():
        db = get_db()
        if db is None or getattr(db, "db", None) is None:
            return UsageIndex([])
        if usage_cache and usage_cache["until"] > time.monotonic():
            return usage_cache["index"]
        ids = sorted((d["_id"] for d in cosmos_retry(lambda: list(db.db["article_analyses"].find({})))), key=str)
        articles = []
        for oid in ids:
            doc = cosmos_retry(lambda o=oid: db.db["article_analyses"].find_one({"_id": o}))
            if not doc:
                continue
            rows = cosmos_retry(lambda o=oid: list(db.db["article_analysis_paragraphs"].find({"analysis_id": o})))
            rows.sort(key=lambda r: r.get("paragraph_index", 0))
            paragraphs = [r.get("paragraph") or {} for r in rows] or doc.get("paragraphs") or []
            sentences = [
                {"chuukese": str(sn.get("chuukese") or ""), "english": str(sn.get("english_text") or "")}
                for p in paragraphs for sn in (p.get("sentences") or []) if isinstance(sn, dict) and sn.get("chuukese")
            ]
            articles.append({"id": str(oid), "title": doc.get("chuukese_title") or "", "url": doc.get("url") or "", "sentences": sentences})
        index = UsageIndex(articles)
        usage_cache.update(until=time.monotonic() + USAGE_KEPT, index=index)
        return index

    @bp.route("/api/my-words/usage", methods=["GET"])
    @login_required
    def words_usage():
        """How often each of my words is used in the analysed articles, counted
        now. The page shows the numbers kept from last time and asks this in the
        background to bring them up to date."""
        c, email = col(WORDS), _lib.current_email()
        if c is None or not email:
            return jsonify({"usage": {}, "articles": 0})
        index = usage_index()
        usage = {}
        for d in my_words(c, email):
            counted = index.count(d.get("chuukese") or "")
            usage[str(d["_id"])] = counted
            # Kept on the word, so the list shows the number at once next time;
            # written only when it changed.
            if d.get("used") != counted:
                cosmos_retry(lambda d=d, counted=counted: c.update_one({"_id": d["_id"], "user_email": email}, {"$set": {"used": counted}}))
        return jsonify({"usage": usage, "articles": len(index.articles)})

    @bp.route("/api/my-words/<word_id>/usage", methods=["GET"])
    @login_required
    def word_usage(word_id):
        """The sentences one of my words is used in, by article, with where
        the word stands in each so the page can mark it."""
        c, email, oid = col(WORDS), _lib.current_email(), object_id(word_id)
        if c is None or not email or oid is None:
            return jsonify({"error": "Not found"}), 404
        doc = cosmos_retry(lambda: c.find_one({"_id": oid, "user_email": email, "kind": WORDS}))
        if not doc:
            return jsonify({"error": "Not found"}), 404
        return jsonify({"word": doc.get("chuukese") or "", **usage_index().uses(doc.get("chuukese") or "")})

    @bp.route("/api/my-words", methods=["POST"])
    @login_required
    def words_add():
        """Add a word to my list. With only "text", the other language is
        found (dictionary first, then a translation); with "chuukese" and
        "english" both given, they are kept as they are."""
        data = request.get_json(silent=True) or {}
        c, email = col(WORDS), _lib.current_email()
        if c is None or not email:
            return jsonify({"error": "Database unavailable"}), 503
        chuukese, english = _text(data, "chuukese", 200), _text(data, "english", 300)
        # A pair picked from the dictionary's own suggestions is the dictionary's, not the person's.
        found = {"chuukese": chuukese, "english": english, "source": "dictionary" if data.get("from_dictionary") else "mine", "others": [], "typed": ""}
        if not (chuukese and english):
            text = _text(data, "text", 200)
            if not text:
                return jsonify({"error": "Type a word or phrase in English or Chuukese"}), 400
            language = data.get("language") if data.get("language") in ("en", "chk") else "auto"
            if counterpart is None:
                return jsonify({"error": "Words cannot be looked up on this server"}), 503
            found = counterpart(text, language)
            if not found or not found.get("chuukese") or not found.get("english"):
                return jsonify({"error": f"Nothing was found for “{text}”. Try another spelling, or say which language it is."}), 404
        key = item_id(fold(found["chuukese"]))
        held = cosmos_retry(lambda: c.find_one({"user_email": email, "kind": WORDS, "item_id": key}))
        if held:
            return jsonify({"word": with_dictionary([word(held)])[0], "already": True})
        if cosmos_retry(lambda: c.count_documents({"user_email": email, "kind": WORDS})) >= MAX_WORDS:
            return jsonify({"error": f"Your list holds {MAX_WORDS} words. Remove one to add another."}), 400
        moment = now()
        doc = {
            "user_email": email,
            "kind": WORDS,
            "item_id": key,
            "chuukese": str(found["chuukese"])[:200].lower(),
            "english": str(found["english"])[:300],
            "source": str(found.get("source") or "mine")[:40],
            "typed": str(found.get("typed") or "")[:10],
            "others": [str(o)[:200] for o in (found.get("others") or [])][:6],
            "box": 0,
            "due": moment,  # a new word is ready to practise straight away
            "seen": 0,
            "right": 0,
            "created_at": moment,
            "updated_at": moment,
        }
        # Counted in the analysed articles as it is added, so the word arrives
        # with its number. A count that fails only means it is counted later.
        try:
            doc["used"] = usage_index().count(doc["chuukese"])
        except Exception:
            pass
        doc["_id"] = cosmos_retry(lambda: c.insert_one(doc)).inserted_id
        tally(c, email, today(data), added=1)
        return jsonify({"word": with_dictionary([word(doc)])[0]}), 201

    @bp.route("/api/my-words/import", methods=["POST"])
    @login_required
    def words_import():
        """Add a pasted list to my words: one pair a line (tab, " - ", " = "
        or comma between the sides), or one side a line with an empty line
        between cards. "first" says which side comes first: "chk" or "en".
        The pairs are kept as given, for this person only."""
        data = request.get_json(silent=True) or {}
        c, email = col(WORDS), _lib.current_email()
        if c is None or not email:
            return jsonify({"error": "Database unavailable"}), 503
        pairs = parse_list(str(data.get("text") or ""), chuukese_first=data.get("first") != "en")
        if not pairs:
            return jsonify({"error": "No pairs were found. Put one pair on each line with a tab or “ - ” between the two languages, or each side on its own line with an empty line between cards."}), 400
        have = {d.get("item_id") for d in cosmos_retry(lambda: list(c.find({"user_email": email, "kind": WORDS})))}
        moment = now()
        added = skipped = 0
        for chuukese, english in pairs:
            chuukese = chuukese.lower()
            key = item_id(fold(chuukese))
            if key in have:
                skipped += 1
                continue
            if len(have) >= MAX_WORDS:
                break
            doc = {
                "user_email": email, "kind": WORDS, "item_id": key, "chuukese": chuukese, "english": english,
                "source": "list", "typed": "", "others": [], "box": 0, "due": moment, "seen": 0, "right": 0,
                "created_at": moment, "updated_at": moment,
            }
            cosmos_retry(lambda doc=doc: c.insert_one(doc))
            have.add(key)
            added += 1
        if added:
            tally(c, email, today(data), added=added)
        return jsonify({"added": added, "already": skipped, "left_out": len(pairs) - added - skipped})

    @bp.route("/api/my-words/<word_id>", methods=["PATCH"])
    @login_required
    def words_edit(word_id):
        """Correct either side of one of my words."""
        data = request.get_json(silent=True) or {}
        oid, c, email = object_id(word_id), col(WORDS), _lib.current_email()
        if not oid or c is None or not email:
            return jsonify({"error": "Not found"}), 404
        held = cosmos_retry(lambda: c.find_one({"_id": oid, "user_email": email, "kind": WORDS}))
        if not held:
            return jsonify({"error": "Not found"}), 404
        chuukese = (_text(data, "chuukese", 200) or held.get("chuukese", "")).lower()
        english = _text(data, "english", 300) or held.get("english", "")
        key = item_id(fold(chuukese))
        if key != held.get("item_id"):
            clash = cosmos_retry(lambda: c.find_one({"user_email": email, "kind": WORDS, "item_id": key}))
            if clash:
                return jsonify({"error": f"“{chuukese}” is already in your list"}), 409
        change = {"chuukese": chuukese, "english": english, "item_id": key, "updated_at": now()}
        if chuukese != str(held.get("chuukese") or "").lower() or english != held.get("english"):
            change["source"] = "mine"
        cosmos_retry(lambda: c.update_one({"_id": oid, "user_email": email}, {"$set": change}))
        held.update(change)
        return jsonify({"word": with_dictionary([word(held)])[0]})

    @bp.route("/api/my-words/<word_id>", methods=["DELETE"])
    @login_required
    def words_delete(word_id):
        oid, c, email = object_id(word_id), col(WORDS), _lib.current_email()
        if not oid or c is None or not email:
            return jsonify({"error": "Not found"}), 404
        gone = cosmos_retry(lambda: c.delete_one({"_id": oid, "user_email": email, "kind": WORDS})).deleted_count
        return (jsonify({"success": True}), 200) if gone else (jsonify({"error": "Not found"}), 404)

    @bp.route("/api/my-words/<word_id>/answer", methods=["POST"])
    @login_required
    def words_answer(word_id):
        """Record whether I knew a word; it moves between the same boxes as the cards."""
        data = request.get_json(silent=True) or {}
        oid, c, email = object_id(word_id), col(WORDS), _lib.current_email()
        if not oid or c is None or not email:
            return jsonify({"error": "Not found"}), 404
        held = cosmos_retry(lambda: c.find_one({"_id": oid, "user_email": email, "kind": WORDS}))
        if not held:
            return jsonify({"error": "Not found"}), 404
        correct = bool(data.get("correct"))
        moment = now()
        box = next_box(int(held.get("box") or 0), correct)
        change = {
            "box": box,
            "due": moment + timedelta(days=INTERVALS[box]),
            "seen": int(held.get("seen") or 0) + 1,
            "right": int(held.get("right") or 0) + (1 if correct else 0),
            "updated_at": moment,
        }
        cosmos_retry(lambda: c.update_one({"_id": oid, "user_email": email}, {"$set": change}))
        held.update(change)
        tally(c, email, today(data), reviews=1, right=1 if correct else 0)
        return jsonify({"word": word(held)})

    return bp
