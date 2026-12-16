"""Search, filter, sort and page the dictionary rows in memory."""
from __future__ import annotations

import re
from collections import Counter
from functools import lru_cache

from src.core.word_links import fold

SORTS = {
    "chuukese": "chuukese_word", "english": "english_translation", "type": "type", "grammar": "grammar",
    "scripture": "scripture", "search_direction": "search_direction", "definition": "definition",
}
SENTENCE_TYPES = ("sentence", "scripture", "question", "paragraph")
PHRASE_TYPES = ("sentence", "phrase", "question")


# A search box asks on every pause in typing, over the same rows each time.
_folded = lru_cache(maxsize=200_000)(fold)


def chuukese(row: dict) -> str:
    return str(row.get("chuukese_word") or row.get("chuukese_sentence") or row.get("chuukese_phrase") or row.get("chuukese") or "")


def english(row: dict) -> str:
    return str(row.get("english_translation") or row.get("english") or "")


def _type_rank(row: dict) -> int:
    t = (row.get("type") or "").lower()
    return 0 if t == "word" else 1 if t == "phrase" else 2 if t in ("sentence", "question") else 3


def senses(row: dict) -> list[dict]:
    """The numbered meanings; a row without them has its definition as one."""
    out = []
    for s in row.get("definition_senses") or []:
        if isinstance(s, dict) and (s.get("definition") or "").strip():
            out.append({"definition": s["definition"], "examples": [e for e in s.get("examples") or [] if isinstance(e, dict) and e.get("chuukese")]})
    if not out and (row.get("definition") or "").strip():
        out = [{"definition": row["definition"].strip(), "examples": []}]
    return out


def senses_from_text(text: str, before: list | None = None) -> list[dict]:
    """The senses of a definition typed as one text, numbered ("1. … 2. …") or
    not. A sense whose words did not change keeps its examples."""
    parts = [p.strip() for p in re.split(r"(?m)^\s*\d{1,2}\.\s+", text or "") if p.strip()]
    kept = {s.get("definition"): s.get("examples") or [] for s in before or [] if isinstance(s, dict)}
    return [{"definition": p, "examples": kept.get(p, [])} for p in parts]


def _text(row: dict) -> str:
    examples = row.get("examples")
    parts = [chuukese(row), english(row), str(row.get("definition") or ""), *(str(a) for a in row.get("aliases") or [])]
    parts += [str(e) for e in examples] if isinstance(examples, list) else [str(examples or "")]
    return fold(" \n ".join(parts))


def _match_rank(row: dict, q: str) -> int:
    """0 the word itself, 1 an English equivalent, 2 starts with it, 3 in the word, 4 anywhere."""
    c, e = fold(chuukese(row)), fold(english(row))
    if c == q or q in (fold(str(a)) for a in row.get("aliases") or []):
        return 0
    if q in [p.strip() for p in e.replace(";", ",").split(",")]:
        return 1
    return 2 if c.startswith(q) else 3 if q in c else 4


def browse(rows: list[dict], *, search="", exact=False, sort_by="", descending=False, type_="", grammar="", modifier="", scripture="", source_type="", page=1, limit=20, uses=None) -> tuple[list[dict], int]:
    """One page of matching rows, and how many match. Accents do not matter in a search.

    `uses(row)` gives how often a word occurs on wol.jw.org (None when not counted), for sort_by "wol"."""
    q = fold(search.strip())
    want = scripture.lower()
    out = []
    for r in rows:
        if type_ and r.get("type") != type_:
            continue
        if type_ == "word" and r.get("_collection") == "phrases" or type_ in PHRASE_TYPES and r.get("_collection") == "dictionary_entries":
            continue
        if grammar and r.get("grammar") != grammar or modifier and r.get("grammar_modifier") != modifier or source_type and r.get("source_type") != source_type:
            continue
        if want and want not in str(r.get("scripture") or "").lower():
            continue
        if q and (q not in (fold(chuukese(r)), fold(english(r))) if exact else q not in _text(r)):
            continue
        out.append(r)

    if sort_by == "wol" and uses:
        # the most used first on the first click; words not counted yet always come last
        counted = [(n, i) for i, r in enumerate(out) if r.get("type") not in SENTENCE_TYPES and (n := uses(r)) is not None]
        have = {i for _, i in counted}
        counted.sort(key=lambda x: (x[0] if descending else -x[0], x[1]))
        out = [out[i] for _, i in counted] + [r for i, r in enumerate(out) if i not in have]
    elif sort_by in SORTS and sort_by != "chuukese":
        field = SORTS[sort_by]
        out.sort(key=lambda r: ((v := str((english(r) if sort_by == "english" else r.get(field)) or "").lower()) == "", v), reverse=descending)
    else:
        out.sort(key=lambda r: (_type_rank(r), fold(chuukese(r)), chuukese(r).lower()), reverse=descending)
        if q:
            out.sort(key=lambda r: _match_rank(r, q))
    start = max(0, page - 1) * limit
    return out[start : start + limit], len(out)


def _suggest_rank(row: dict, q: str) -> int | None:
    """As _match_rank, but only where a word begins with what is typed; None is no match."""
    c = _folded(chuukese(row))
    if c == q or q in (_folded(str(a)) for a in row.get("aliases") or []):
        return 0
    e = _folded(english(row))
    if q in (p.strip() for p in re.split("[,;]", e)):
        return 1
    if c.startswith(q):
        return 2
    starts = re.compile(r"(?<!\w)" + re.escape(q))
    return 3 if starts.search(e) else 4 if starts.search(c) else None


def suggest(rows: list[dict], text: str, limit: int = 10) -> list[dict]:
    """What to offer while someone types in a search box: words and phrases,
    Chuukese or English, accents or not. Whole sentences only fill what is left."""
    q = fold(text.strip())
    if not q:
        return []
    found = []
    for r in rows:
        if r.get("search_direction") != "en_to_chk" and chuukese(r) and (rank := _suggest_rank(r, q)) is not None:
            found.append((r.get("type") in SENTENCE_TYPES, rank, len(chuukese(r)), _folded(chuukese(r)), r))
    found.sort(key=lambda f: f[:4])
    out: dict[str, dict] = {}
    for *_, r in found:
        word, meaning = chuukese(r).strip(), english(r).strip()
        have = out.get(word.lower())
        if have is None:
            if len(out) < limit:
                out[word.lower()] = {"chuukese": word, "english": [meaning] if meaning else [], "grammar": r.get("grammar") or "", "type": r.get("type") or ""}
        elif meaning and len(have["english"]) < 3 and meaning.lower() not in (m.lower() for m in have["english"]):
            have["english"].append(meaning)
    return [{**s, "english": "; ".join(s["english"])} for s in out.values()]


def lookup(rows: list[dict], text: str, *, limit: int = 50, exact: bool = False) -> list[dict]:
    """The rows the Lookup page shows for a search, best matches first, each word and meaning once."""
    if not text.strip():
        return []
    found, _ = browse([r for r in rows if r.get("search_direction") != "en_to_chk"], search=text, exact=exact, limit=len(rows) or 1)
    out: dict[tuple, dict] = {}
    for r in found:
        key = (chuukese(r).strip().lower(), english(r).strip())
        if key not in out:
            out[key] = {f: r.get(f) for f in ("type", "grammar", "grammar_modifier", "definition", "examples", "scripture", "confidence_score")}
            out[key].update(_id=str(r.get("_id", "")), chuukese_word=chuukese(r), english_translation=english(r))
            if len(out) == limit:
                break
    return list(out.values())


def freshen(blocks: list[dict], rows: list[dict]) -> None:
    """Put today's definitions into saved analyses, which keep the dictionary as it
    was when they were made. Each block has the `dictionary` and `phrases` maps."""
    held = [e for b in blocks for e in (b.get("dictionary") or {}).values() if isinstance(e, dict) and e.get("entry_id")]
    phrases = [p for b in blocks for p in (b.get("phrases") or {}).values() if isinstance(p, dict) and p.get("text")]
    ids, texts = {str(e["entry_id"]) for e in held}, {p["text"].strip().lower() for p in phrases}
    if not ids and not texts:
        return
    by_id, by_text = {}, {}
    for r in rows:
        definition = str(r.get("definition") or "").strip()
        if not definition:
            continue
        if str(r.get("_id")) in ids:
            by_id[str(r["_id"])] = definition
        if (text := chuukese(r).strip().lower()) in texts:
            by_text.setdefault(text, definition)
    for e in held:
        e["definition"] = by_id.get(str(e["entry_id"]), e.get("definition") or "")
    for p in phrases:
        p["definition"] = by_text.get(p["text"].strip().lower(), p.get("definition") or "")


def distinct(rows: list[dict], field: str) -> list[str]:
    return sorted({str(r[field]) for r in rows if r.get("_collection") == "dictionary_entries" and str(r.get(field) or "").strip()})


def stats(rows: list[dict]) -> dict:
    d = [r for r in rows if r.get("_collection") == "dictionary_entries"]
    p = [r for r in rows if r.get("_collection") == "phrases"]
    spaced = sum(" " in str(r.get("chuukese_word") or "") for r in d)
    created = next((r.get("created_date") for r in d if r.get("created_date")), None)
    return {
        "total_entries": len(d),
        "total_chuukese_words": len({r.get("chuukese_word") for r in d}),
        "total_english_words": len({r.get("english_translation") for r in d}),
        "total_words": len(d) - spaced,
        "total_phrases": spaced + len(p),
        "total_sentences": sum(r.get("type") == "sentence" for r in rows),
        "total_with_scripture": sum(bool(r.get("scripture")) for r in d),
        "grammar_breakdown": dict(Counter(r["grammar"] for r in d if r.get("grammar")).most_common()),
        "last_updated": created.isoformat() if hasattr(created, "isoformat") else created,
    }
