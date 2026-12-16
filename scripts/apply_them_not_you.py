"""Second reviewed list (2026-12-16): forms ending in -r name "them", not "you (plural)",
and the rest of the number series that no Chuukese text uses is removed.

    PYTHONPATH=. python scripts/apply_them_not_you.py logs/them_not_you_review_20261216.csv [--apply]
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

from src.utils.cosmos_retry import retry_throttled  # noqa: E402

BY = "person correction (chris.lundy)"
SERIES = "cardinals_1_1000_UPDATED.csv"
# where swapping the person is not enough: English, definition ("" keeps the rule's own)
WORDING = {
    "luwóór": ("tired of, said of them", "To be tired of something, said of them."),
    "wikkitiir": ("wait for them", "To wait for them."),
    "tingorer": ("request of them", "A request made of them."),
    "únúkúr": ("next to them", "Next to them; beside them."),
    "lúwer": ("their provocative acting", ""),
    "lólileniesiniir": ("worried about them", "To be worried about them."),
    "lólileniitiir": ("worried about them", ""),
    "ápilúkúlúkúngawer": ("they are discouraged", "Discouraged, said of several people: they are discouraged."),
    "lúkúer": ("their belief", "Their belief or faith."),
    "ningeringeriitiir": ("furious with them", "To be furious with them."),
    "niwowoménúúr": ("repeat after them", "To repeat what has been said after them."),
    "nniir": ("kill them, hit them", "To kill or hit them."),
    "ónupuur": ("startle them", "To startle them."),
    "ókkókkounaer": ("always swear at them", "To keep swearing at them, as a habit."),
    "etipeppósaer*": ("make them firm", "To make them firm or steadfast."),
    "ppwosuur": ("stab them", "To stab them."),
    "oppwosuur": ("inject them", "To give them an injection."),
    "pilóór": ("their contemporaries", "People of their own age or generation."),
}


def swap(text: str) -> str:
    """"you (pl.)" and "your" said of several people, as "them" and "their"."""
    plural = r"(?:\s*\((?:pl\.|plural|second person plural)\))?"
    text = re.sub(r",? (?:said|addressed) to (?:more than one person|(?:two or more|several) people)", "", text)
    text = re.sub(r"\byou\b" + plural + r", (?:two or more people|more than one person),?", "them", text)
    text = re.sub(r"\bYour\b" + plural, "Their", re.sub(r"\byour\b" + plural, "their", text))
    return re.sub(r"\s+", " ", re.sub(r"\byou\b" + plural + r"(?:, plural| plural)?", "them", text)).strip()


def meaning(word: str, english: str, now: str) -> str:
    if WORDING.get(word, ("", ""))[1]:
        return WORDING[word][1]
    if re.match(r"[A-Z].*\.$", now, re.S):  # already a definition
        return swap(now)
    return f"To {'be ' if english.split()[0].endswith('ing') else ''}{english}."


def built(form: str) -> str:
    return re.sub(r"\byour, plural\b", "their", re.sub(r"\byou,? plural\b", "them", form or ""))


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("list")
    ap.add_argument("--apply", action="store_true")
    args = ap.parse_args()
    from src.database.db_factory import get_cosmos_client, get_database_name  # noqa: PLC0415

    db = get_cosmos_client()[get_database_name()]
    with open(args.list, encoding="utf-8-sig") as f:
        todo = list(csv.DictReader(f))
    edits = []
    for name, col in (("dictionary", "dictionary_entries"), ("phrases", "phrases")):
        mine = {r["id"]: r for r in todo if r["collection"] == name}
        ids = [ObjectId(i) for i in mine]
        for e in retry_throttled(lambda c=col, i=ids: list(db[c].find({"_id": {"$in": i}}))):
            r = mine[str(e["_id"])]
            if e.get("english_translation") != r["english now"]:
                print("changed since the list, skipped:", r["chuukese"])
                continue
            word = r["chuukese"]
            english = WORDING[word][0] if word in WORDING else swap(r["english now"])
            text = meaning(word, english, e.get("definition") or "")
            old = e.get("definition_senses") or [{}]
            new = {"english_translation": english, "definition": text, "definition_senses": [{"definition": text, "examples": old[0].get("examples") or []}], "form": built(e.get("form"))}
            edits.append((col, e, new))
            print(f"  {word}: {english} | {text} | {new['form']}")
    entries = db["dictionary_entries"]
    removals = retry_throttled(lambda: list(entries.find({"filename": SERIES, "grammar": "number"})))
    removals += retry_throttled(lambda: list(entries.find({"chuukese_word": {"$in": ["time", "wine"]}, "grammar": "number"})))
    shadow = next((e for e in removals if e["chuukese_word"] == "ngúnú"), None)
    removals = [e for e in removals if e["chuukese_word"] != "ngúnú"]
    if shadow:  # the number goes, the word stays
        senses = [s for s in shadow.get("definition_senses") or [] if "number" not in s["definition"]]
        edits.append(("dictionary_entries", shadow, {"english_translation": "shadow", "grammar": "noun", "definition": senses[0]["definition"], "definition_senses": senses}))
        print("  ngúnú: shadow |", senses)
    print(f"to correct: {len(edits)} | to remove: {len(removals)}:", ", ".join(e["chuukese_word"] + " " + e["english_translation"] for e in removals)[:400])
    if not args.apply:
        return 0

    path = f"logs/dictionary_review_backup_{datetime.now():%Y%m%d_%H%M}.json"
    with open(path, "w", encoding="utf-8") as f:
        json.dump({"corrected": [[c, e] for c, e, _ in edits], "removed": removals}, f, ensure_ascii=False, default=str)
    print("backup:", path, flush=True)
    done = gone = 0
    for col, e, new in edits:
        row = {**new, "edited_by": BY, "date_modified": datetime.utcnow()}
        done += retry_throttled(lambda c=col, e=e, r=row: db[c].update_one({"_id": e["_id"], "english_translation": e["english_translation"]}, {"$set": r})).modified_count
        time.sleep(0.12)
    for e in removals:
        gone += retry_throttled(lambda e=e: entries.delete_one({"_id": e["_id"], "english_translation": e["english_translation"]})).deleted_count
        time.sleep(0.12)
    print(f"corrected: {done} of {len(edits)} | removed: {gone} of {len(removals)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
