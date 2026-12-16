"""Where a dictionary word is used: verses, a wol.jw.org sentence, spellings.

Reads the file that scripts/build_word_evidence.py writes. It is loaded once
per worker, on first use, and never touches the database or wol.jw.org.
"""
from __future__ import annotations

import gzip
import json
import re
import threading
import unicodedata
from pathlib import Path
from urllib.parse import quote

ROOT = Path(__file__).resolve().parent.parent.parent
PATH = str(ROOT / "config" / "data" / "word_evidence.json.gz")
_lock = threading.Lock()
_data: dict | None = None
_books: list[str] | None = None


def _load() -> dict:
    global _data
    if _data is None:
        with _lock:
            if _data is None:
                try:
                    with gzip.open(PATH, "rt", encoding="utf-8") as f:
                        _data = json.load(f)
                except FileNotFoundError:
                    _data = {}
    return _data


def book_name(number: int) -> str:
    global _books
    if _books is None:
        with open(ROOT / "config" / "bible_books.json", encoding="utf-8") as f:
            _books = sorted(books := json.load(f)["books"], key=lambda n: books[n]["num"])
    return _books[number - 1]


def headword_forms(head: str, aliases: list[str] | None = None) -> list[str]:
    """The spellings a headword names: "onu / ew", "fa(n)" and its aliases."""
    out: list[str] = []
    for part in re.split(r"\s*[/;,]\s*|\s*→\s*", head or ""):
        for form in (re.sub(r"\s*\([^)]*\)", "", part), part.replace("(", "").replace(")", "")) if "(" in part and not re.search(r"\s\(", part) else (re.sub(r"\s*\([^)]*\)", "", part),):
            form = form.strip(" .?!-‑")
            if form and form not in out:
                out.append(form)
    for a in aliases or []:
        if a.strip() and a.strip() not in out:
            out.append(a.strip())
    return out


def plain(word: str) -> str:
    """The word without accents or umlauts."""
    d = unicodedata.normalize("NFD", word or "")
    return unicodedata.normalize("NFC", "".join(c for c in d if not unicodedata.combining(c)))


def umlauts(word: str) -> str:
    """The word as older books write it: á, ó and ú as ä, ö and ü, é as ö."""
    return unicodedata.normalize("NFC", word or "").translate(str.maketrans("áóúéÁÓÚÉ", "äöüöÄÖÜÖ"))


def wol_spelling(head: str) -> str:
    """The spelling wol.jw.org itself uses for a headword. Its search tells accents
    apart, so "wór" finds one page where "wor" finds thousands."""
    rec = _load().get((head or "").strip().lower()) or {}
    return rec.get("wol_form") or (headword_forms(head) or [(head or "").strip()])[0]


def wol_query(word: str) -> str:
    """What to type in the wol.jw.org search box: phrases go in quotes."""
    word = (word or "").strip()
    return f'"{word}"' if " " in word else word


def wol_search_url(word: str) -> str:
    """The wol.jw.org results page for a word, or an exact phrase."""
    return f"https://wol.jw.org/chk/wol/s/r303/lp-te?q={quote(wol_query(word))}"


def _verses(part: dict | None) -> dict | None:
    if not part:
        return None
    refs = [
        {
            "ref": f"{book_name(b)} {c}:{v}", "agrees": bool(ok),
            "link": f"https://wol.jw.org/{'chk' if b >= 40 else 'en'}/wol/b/{'r303/lp-te/nwt' if b >= 40 else 'r1/lp-e/nwtsty'}/{b}/{c}#study=discover&v={b}:{c}:{v}",
        }
        for b, c, v, ok in part["refs"]
    ]
    text = part.get("text")
    return {"count": part["n"], "refs": refs, "verse": {"ref": refs[0]["ref"], "chuukese": text[0], "english": text[1], "form": text[2]} if text else None}


def for_word(word: str) -> dict:
    """Everything known about one headword, ready for the page."""
    data = _load()
    key = (word or "").strip().lower()
    rec, via = data.get(key) or {}, ""
    if "via" in rec:
        via = rec["via"]
        rec = data.get(via) or {}
    form = (headword_forms(word) or [word or ""])[0]
    seen = {s: n for s, n in rec.get("spell", [])} if not via else {}
    spellings = [{"form": s, "count": n} for s, n in seen.items()]
    for label, s in (("headword", form), ("without accents", plain(form)), ("umlauts", umlauts(form))):
        row = next((r for r in spellings if r["form"] == s.lower()), None)
        if row:
            row.setdefault("kind", label)
        elif s:
            spellings.append({"form": s.lower(), "count": 0, "kind": label})
    spellings.sort(key=lambda r: (r.get("kind") != "headword", -r["count"]))
    wol = rec.get("wol")
    return {
        "word": word, "via": via, "spellings": spellings, "search": wol_search_url(wol_spelling(word)),
        "old_testament": _verses(rec.get("ot")), "new_testament": _verses(rec.get("nt")),
        "example": {"chuukese": wol["chk"], "english": wol["en"], "citation": wol["cite"], "link": wol["link"], "link_en": wol["link_en"], "form": wol["form"]} if wol and wol.get("chk") else None,
    }
