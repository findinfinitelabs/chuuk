"""Check every language generator word against the dictionary.

Looks each word up in dictionary_entries and in the dictionary's phrases (accents
folded, as everywhere in the app) and stores what it found in the word file, so
the page can show it:

    entry    the dictionary's headword, part of speech and English; for an
             expression that has no entry of its own, its parts
    missing  the words that are in neither

Reads the database only; writes src/core/language_generator_data.json.

    PYTHONPATH=. python scripts/check_generator_words.py
"""
from __future__ import annotations

import json
import os
import sys

from dotenv import load_dotenv

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
load_dotenv()

from src.core import language_generator as lg  # noqa: E402
from src.core.word_links import fold  # noqa: E402


def key(text: str) -> str:
    return " ".join(fold(text).split())


def index(db) -> dict[str, list[dict]]:
    """Folded headword -> entries, dictionary words before phrases."""
    from src.utils.cosmos_retry import retry_throttled

    fields = {"chuukese_word": 1, "chuukese_phrase": 1, "english_translation": 1, "grammar": 1}
    out: dict[str, list[dict]] = {}
    for coll, head in ((db.dictionary_entries, "chuukese_word"), (db.phrases, "chuukese_phrase")):
        for e in retry_throttled(lambda: list(coll.find({}, fields))):
            if e.get(head):
                out.setdefault(key(e[head]), []).append({"head": e[head].strip(), "en": e.get("english_translation") or "", "grammar": e.get("grammar") or ""})
    return out


def describe(entries: list[dict], spelling: str) -> str:
    """The entry spelled like the word when there is one, else the first."""
    e = next((x for x in entries if x["head"].lower() == spelling.lower()), entries[0])
    return f"{e['head']} ({e['grammar']}): {e['en']}" if e["grammar"] else f"{e['head']}: {e['en']}"


def look_up(word: dict, ix: dict[str, list[dict]]) -> tuple[str, list[str]]:
    """(what the dictionary says, the words it does not have)."""
    for text in filter(None, (word.get("dict"), word["chk"])):
        if key(text) in ix:
            return describe(ix[key(text)], text), []
    found, missing = [], []
    parts = (word.get("dict") or word["chk"]).split()
    for part in parts:
        if key(part) in ix:
            found.append(describe(ix[key(part)], part))
        else:
            missing.append(part)
    return "; ".join(found), missing


def dump(d: dict) -> str:
    """The word file's own layout: one word to a line."""
    rows = []
    for k, v in d.items():
        if isinstance(v, list):
            body = ",\n".join("    " + json.dumps(x, ensure_ascii=False) for x in v)
            rows.append(f"  {json.dumps(k)}: [\n{body}\n  ]")
        else:
            rows.append(f"  {json.dumps(k)}: {json.dumps(v, ensure_ascii=False)}")
    return "{\n" + ",\n".join(rows) + "\n}\n"


def main() -> int:
    from src.database.db_factory import get_cosmos_client, get_database_name

    ix = index(get_cosmos_client()[get_database_name()])
    d = lg.data()
    for name in lg.WORD_LISTS:
        for w in d[name]:
            if not w["chk"]:
                continue
            w["entry"], w["missing"] = look_up(w, ix)
            if w["missing"]:
                print(f"{name:14} {w['chk']} ({w['en']}): not in the dictionary: {', '.join(w['missing'])}")
    with open(lg._DATA_PATH, "w", encoding="utf-8") as fh:
        fh.write(dump(d))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
