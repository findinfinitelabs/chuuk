"""Rule-based tidying of dictionary_entries, plus a list of what a person must decide.

Writes (only with --apply, after a backup, slowly):
  * numbers: "The cardinal number eighty-five (85)." for entries still saying
    "cardinal number", where the Chuukese words are found in the stored texts and
    add up to the English number;
  * grammar: the word-by-word list in GRAMMAR, and labels typed with a capital.

Lists for review (never written): numbers built from words no stored text uses,
and -kem/-kemi/-kich forms whose English names the wrong person.

    PYTHONPATH=. python scripts/tidy_dictionary.py [--apply]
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

BY = "tidy_dictionary"
ONES = {"eú": 1, "ew": 1, "ruu": 2, "ulungat": 3, "unungat": 3, "únúngat": 3, "rúánú": 4, "nimu": 5, "wonu": 6, "onu": 6, "fisu": 7, "wanu": 8, "wálú": 8, "tiu": 9}
TENS = {"engol": 10, "rúe": 20, "inik": 30, "fáik": 40, "fiik": 70, "walik": 80, "tiwe": 90}
HUNDREDS = {"ipúkú": 100, "rúepúkú": 200, "úlúpúkú": 300, "fépúkú": 400, "nimepúkú": 500, "wonepúkú": 600, "onepúkú": 600, "fúpúkú": 700, "wanúpúkú": 800, "tiwepúkú": 900}
# the dictionary's 50 and 60 ("time", "wine") are not in any stored text; the Bible has lime and wone
UNSURE = {"time": "The stored Bible writes fifty as lime", "wine": "The stored Bible writes sixty as wone"}

# word, label now, modifier now -> label, modifier. Definition and real use agree on each.
GRAMMAR = {
    ("eéreni", "verb"): ("noun", None),
    ("ekiekin", "verb"): ("noun", "possessive"),
    ("ekiekiir", "verb"): ("noun", "possessive"),
    ("pwikilin", "verb"): ("noun", "relational"),
    ("pinini", "noun"): ("verb", "transitive"),
    ("fefeitä", "noun"): ("verb", None),
    ("aumwesi", "noun"): ("verb", "transitive"),
    ("winneni", "noun"): ("verb", "transitive"),
    ("me", "adjective"): ("conjunction", None),
    ("me pwata", "adjective"): ("conjunction", "phrase"),
    ("ANGANGEN AFALAFAL", "verb"): ("noun", "phrase"),
    ("chúngngaw", "adjective"): ("noun", None),
    ("liwini", "possessive"): ("verb", "or noun"),
    ("lúkúei", "possessive"): ("verb", "transitive + suffix"),
    ("kesaamwo", "adverb"): ("auxiliary", None),
    # no label before
    **{(w, ""): ("verb", m) for w, m in {
        "chemeni": "transitive", "chechchemeni": "transitive", "chem": None, "mwenge": None, "attama": None, "apépééi 1 tim. 2:1": "transitive",
        "urumwotiiti": "transitive", "iótekittam": None, "chiechi ngeni": "phrase", "kapas chofóna": "phrase", "chéú ngeni": "phrase", "aale ngeni": "phrase",
        "aleló ngeni": "phrase", "afalafala ewe kapas allim": "phrase", "afalafala aramas": "phrase", "álefila lefilen": "phrase", "attong ngeni": "phrase",
    }.items()},
    **{(w, ""): ("noun", m) for w, m in {
        "aninis": None, "Messaia": None, "penasamen": None, "minen áchepetek": "phrase", "chénún mas": "phrase", "chénún oup": "phrase", "chéén taropwe": "phrase",
        "chéén irá": "phrase", "aalen manawach": "phrase", "chon afféér": "phrase", "féfférun akkachofesa": "phrase", "kapas allim": "phrase", "kapasen amoson": "phrase",
        "án kot we muu": "phrase", "appanen siip": "phrase", "leenien áppirú": "phrase", "sou awarawar": "phrase", "Kapasen lepoputáán": "phrase",
        "attauwen ewe paari": "phrase",
    }.items()},
    **{(w, ""): ("auxiliary", None) for w in ("kopwe", "aupwele", "ausaamwo", "sisaamwo")},
    ("ese chúen", ""): ("auxiliary", "phrase"),
    ("esap chúen", ""): ("auxiliary", "phrase"),
    ("pún", ""): ("conjunction", None),
    ("pwata", ""): ("interrogative", "or noun"),
    ("iei chék", ""): ("adverb", "phrase"),
    ("iwe ekiseló", ""): ("adverb", "phrase"),
    ("serlupwan", ""): ("adverb", None),
}

PERSON = {"us": r"\b(us|our|ours|we)\b", "you": r"\b(you|your|yours)\b", "other": r"\b(them|their|they|him|his|her|he|she|me|my|i)\b"}
OBJECT = r"him/her|him or her|(?:us|you|them)\s*\([^)]*\)|\b(?:him|her|us|you|them)\b(?!\s+(?:request|stomach))"


def in_words(n: int) -> str:
    ones = "zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen seventeen eighteen nineteen".split()
    tens = "_ _ twenty thirty forty fifty sixty seventy eighty ninety".split()
    if n < 20:
        return ones[n]
    if n < 100:
        return tens[n // 10] + (f"-{ones[n % 10]}" if n % 10 else "")
    if n < 1000:
        return f"{ones[n // 100]} hundred" + (f" {in_words(n % 100)}" if n % 100 else "")
    return "one thousand" if n == 1000 else str(n)


def value(chuukese: str) -> int | None:
    """What a Chuukese number adds up to; None when a word is not an attested number word."""
    total = 0
    for group in re.split(r"\s+(?!/)(?<!/\s)", chuukese.strip().lower()):
        if group == "me":
            continue
        sizes = {next((t[w] for t in (ONES, TENS, HUNDREDS) if w in t), None) for w in re.split(r"\s*/\s*", group)}
        if len(sizes) != 1 or None in sizes:
            return None
        total += sizes.pop()
    return total


def person(word: str) -> str | None:
    word = word.lower().strip(" .")
    return "you" if word.endswith("kemi") else "us" if re.search(r"(kem|kich)$", word) else None


def wrong_person(word: str, english: str) -> str | None:
    """Proposed English when a form's English names the wrong person ("" = needs wording)."""
    want, has = person(word), {k for k, v in PERSON.items() if re.search(v, (english or "").lower())}
    if not want or not has or want in has:
        return None
    who = {"kemi": "you (plural)", "kich": "us (inclusive)"}.get(word.lower().strip(" .")[-4:], "us (exclusive)")
    new, n = re.subn(OBJECT, who, english)
    return new if n and not re.match(r"(he|she|we|they|i)\b", english.lower()) else ""


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--apply", action="store_true")
    args = ap.parse_args()
    from src.database.db_factory import get_cosmos_client, get_database_name  # noqa: PLC0415

    db = get_cosmos_client()[get_database_name()]

    def read(name: str) -> list[dict]:
        rows, last = [], None
        while True:
            q = {"_id": {"$gt": last}} if last else {}
            page = retry_throttled(lambda q=q: list(db[name].find(q).sort("_id", 1).limit(400)))
            if not page:
                return rows
            rows += page
            last = page[-1]["_id"]
            time.sleep(0.4)

    entries, phrases = read("dictionary_entries"), read("phrases")
    changes, review = [], []
    for e in entries:
        word, english = (e.get("chuukese_word") or "").strip(), str(e.get("english_translation") or "").strip()
        label = (e.get("grammar") or "").strip()
        if not e.get("definition_senses") and e.get("definition") in ("cardinal number", "base cardinal number") and english.isdigit():
            if value(word) == int(english):
                text = f"The cardinal number {in_words(int(english))} ({english})."
                changes.append((e, {"definition": text, "definition_senses": [{"definition": text, "examples": []}]}, "number"))
            else:
                why = next((t for w, t in UNSURE.items() if w in word.split()), "Uses number words (ngúnú, éés, áán, ngónú, fúúluw, fánú, tiók) found in no stored text")
                review.append(["number", "dictionary", e["_id"], word, english, "", why])
        fix = GRAMMAR.get((word, label)) or ((label.lower(), e.get("grammar_modifier")) if label in ("Noun", "Verb") else None)
        if fix and (label, e.get("grammar_modifier") or None) != fix:
            changes.append((e, {"grammar": fix[0], "grammar_modifier": fix[1]}, "grammar"))
    for name, rows, field in (("dictionary", entries, "chuukese_word"), ("phrases", phrases, "chuukese_phrase")):
        for e in rows:
            word, english = (e.get(field) or "").strip(), str(e.get("english_translation") or "")
            if 0 < len(word.split()) <= 2 and e.get("type") != "sentence":
                new = wrong_person(word, english)
                if new is not None:
                    review.append(["wrong person", name, e["_id"], word, english, new, f"the ending means {person(word)}"])

    stamp = datetime.now().strftime("%Y%m%d_%H%M")
    kinds = {k: sum(c[2] == k for c in changes) for k in ("number", "grammar")}
    print("to write:", kinds, "| for review:", {k: sum(r[0] == k for r in review) for k in ("number", "wrong person")})
    with open(f"logs/dictionary_review_{stamp}.csv", "w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f)
        w.writerow(["kind", "collection", "id", "chuukese", "english now", "proposed english", "why"])
        w.writerows(review)
    print("review list:", f.name)
    for e, new, kind in changes:
        if kind == "grammar":
            print(f"  {e['chuukese_word']} = {e.get('english_translation')}: {e.get('grammar')}/{e.get('grammar_modifier')} -> {new['grammar']}/{new['grammar_modifier']}")
    if not args.apply:
        print([c[1]["definition"] for c in changes if c[2] == "number"][::40])
        return 0

    with open(f"logs/dictionary_backup_{stamp}.json", "w", encoding="utf-8") as f:
        json.dump([c[0] for c in changes], f, ensure_ascii=False, default=str)
    print("backup:", f.name, flush=True)
    done = 0
    for e, new, kind in changes:
        guard = {"_id": e["_id"] if isinstance(e["_id"], ObjectId) else ObjectId(e["_id"]), **{k: e.get(k) for k in new if k != "definition_senses"}}
        row = {**new, "edited_by": BY, "date_modified": datetime.utcnow()}
        done += retry_throttled(lambda g=guard, r=row: db["dictionary_entries"].update_one(g, {"$set": r})).modified_count
        time.sleep(0.12)
    print(f"written: {done} of {len(changes)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
