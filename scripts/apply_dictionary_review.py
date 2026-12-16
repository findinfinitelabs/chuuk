"""Carry out a reviewed list from scripts/tidy_dictionary.py (logs/dictionary_review_*.csv).

"wrong person" rows get the proposed English and, in dictionary_entries, a
definition naming the right person; "number" rows are removed. Every row is
saved to logs/ first, and one that changed since the list was made is skipped.

    PYTHONPATH=. python scripts/apply_dictionary_review.py LIST.csv [--apply]
"""
from __future__ import annotations

import argparse
import csv
import json
import os
import re
import sys
import time
from datetime import datetime

from bson import ObjectId
from dotenv import load_dotenv

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
load_dotenv()

from scripts.tidy_dictionary import OBJECT, person, wrong_person  # noqa: E402
from src.utils.cosmos_retry import retry_throttled  # noqa: E402

BY = "person correction (chris.lundy)"
# wording where swapping the pronoun is not enough; {p} is us or you, {o} our or your
ENGLISH = {"eliwiningawa": "refused {o} request", "lólileniesini": "worried about {p}", "lólileniiti": "worried about {p}", "lu": "{o} stomach"}
MEANING = {
    "eliwiningawa": "To refuse {o} request", "lólileniesini": "To be worried about {p}", "lu": "{O} stomach",
    "niwowoménú": "To repeat what has been said after {p}", "nni": "To kill or hit {p}", "ónupu": "To startle {p}", "ókkókkouna": "To keep swearing at {p}",
    "etipeppósa": "To make {p} firm or steadfast", "ppwosu": "To stab {p}", "oppwosu": "To give {p} an injection", "lúkúlúkú": "To trust {p}",
    "alúkúlúkú": "To convince {p}", "ápilúkúlúkú": "To trust in {p} or put one's hope in {p}", "ningeringeriiti": "To be furious with {p}",
    "apéchékkúlafengeni": "To strengthen and encourage {p} mutually",
}


def ending(word: str) -> tuple[str, str, str]:
    """(stem, who, the qualifier a definition adds)."""
    m = re.match(r"(.*?)-?(kemi|kem|kich)$", word.strip().lower())
    return m[1], {"kemi": "plural", "kem": "exclusive", "kich": "inclusive"}[m[2]], {
        "kemi": "said to two or more people", "kem": "not including the person spoken to", "kich": "including the person spoken to"}[m[2]]


def english_for(word: str, english: str) -> str:
    stem, kind, _ = ending(word)
    p = person(word)
    if stem in ENGLISH:
        return ENGLISH[stem].format(p=f"{p} ({kind})", o=f"{'our' if p == 'us' else 'your'} ({kind})")
    return ", ".join(dict.fromkeys(wrong_person(word, english).split(", ")))


def meaning_for(word: str, now: str) -> str:
    """The definition with the right person; unchanged when it already has it."""
    stem, _, said = ending(word)
    p = person(word)
    if stem in MEANING:
        return f"{MEANING[stem].format(p=p, o='our' if p == 'us' else 'your', O='Our' if p == 'us' else 'Your')}, {said}."
    if p == "us" and re.search(r"\bus\b", now) or p == "you" and re.search(r"\byou\b", now):
        return now if "you, said" not in now and "make you" not in now else f"{now.split(',')[0]}, {said}."
    base = re.sub(r", (not )?including the person spoken to|, said to more than one person", "", now).rstrip(".")
    return f"{re.sub(OBJECT, p, base)}, {said}."


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("list")
    ap.add_argument("--apply", action="store_true")
    args = ap.parse_args()
    from src.database.db_factory import get_cosmos_client, get_database_name  # noqa: PLC0415

    db = get_cosmos_client()[get_database_name()]
    with open(args.list, encoding="utf-8-sig") as f:
        todo = list(csv.DictReader(f))
    names = {"dictionary": ("dictionary_entries", "chuukese_word"), "phrases": ("phrases", "chuukese_phrase")}
    live: dict[str, dict] = {}
    for name, (col, _) in names.items():
        ids = [ObjectId(r["id"]) for r in todo if r["collection"] == name]
        for i in range(0, len(ids), 200):
            for e in retry_throttled(lambda c=col, part=ids[i : i + 200]: list(db[c].find({"_id": {"$in": part}}))):
                live[str(e["_id"])] = e
            time.sleep(0.4)

    edits, removals, skipped = [], [], 0
    for r in todo:
        col, field = names[r["collection"]]
        e = live.get(r["id"])
        if not e or (e.get(field) or "").strip() != r["chuukese"] or str(e.get("english_translation") or "").strip() != r["english now"].strip():
            skipped += 1
        elif r["kind"] == "number":
            removals.append((col, e))
        else:
            new = {"english_translation": english_for(r["chuukese"], r["english now"])}
            if col == "dictionary_entries":
                text = meaning_for(r["chuukese"], e.get("definition") or "")
                if text != e.get("definition"):
                    old = e.get("definition_senses") or [{}]
                    new.update(definition=text, definition_senses=[{"definition": text, "examples": old[0].get("examples", [])}])
            edits.append((col, e, new))
            print(f"  {r['chuukese']}: {new['english_translation']}" + (f" | {new['definition']}" if "definition" in new else ""))
    print(f"to correct: {len(edits)} | to remove: {len(removals)} | changed or gone since the list: {skipped}")
    if not args.apply:
        return 0

    path = f"logs/dictionary_review_backup_{datetime.now():%Y%m%d_%H%M}.json"
    with open(path, "w", encoding="utf-8") as f:
        json.dump({"corrected": [[c, e] for c, e, _ in edits], "removed": [[c, e] for c, e in removals]}, f, ensure_ascii=False, default=str)
    print("backup:", path, flush=True)
    done = gone = 0
    for col, e, new in edits:
        row = {**new, "edited_by": BY, "date_modified": datetime.utcnow()}
        done += retry_throttled(lambda c=col, e=e, r=row: db[c].update_one({"_id": e["_id"], "english_translation": e["english_translation"]}, {"$set": r})).modified_count
        time.sleep(0.12)
    for col, e in removals:
        gone += retry_throttled(lambda c=col, e=e: db[c].delete_one({"_id": e["_id"], "english_translation": e["english_translation"]})).deleted_count
        time.sleep(0.12)
    print(f"corrected: {done} of {len(edits)} | removed: {gone} of {len(removals)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
