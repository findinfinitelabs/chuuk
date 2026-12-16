"""Write house-style definitions for the rows of `phrases` that are words or phrases.

Claude drafts each one from the row's translation and notes and from real
sentences that use it: the saved wol.jw.org sentences first, then the Bibles.
Whole sentences are left alone. A draft under --min-confidence, or one whose
English names another person than the word's ending, is listed in logs/ and not
written. The row's earlier text is kept in its history. Resumes where it stopped.

    PYTHONPATH=. python scripts/define_phrases.py [--limit N] [--apply]
"""
from __future__ import annotations

import argparse
import csv
import os
import re
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone

from dotenv import load_dotenv

load_dotenv()
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from scripts.definition_dryrun import _example_text, _load_sentence_index  # noqa: E402
from scripts.tidy_dictionary import PERSON, person  # noqa: E402
from src.core import definition_style as ds  # noqa: E402
from src.database.db_factory import get_cosmos_client, get_database_name  # noqa: E402
from src.utils.cosmos_retry import retry_throttled  # noqa: E402

BY = "phrase definitions (Claude)"
ENDINGS = {"kemi": "you, said to two or more people", "kem": "us, not including the person spoken to", "kich": "us, including the person spoken to"}


def ending_note(word: str) -> str:
    m = re.search(r"(kemi|kem|kich)$", word.lower())
    return f"The object ending -{m[1]} means {ENDINGS[m[1]]}." if m else ""


def whole_sentence(text: str) -> bool:
    n = len(text.split())
    return n >= 5 or n >= 4 and text.strip()[-1] in ".?!…"


def names_person(word: str, text: str) -> bool:
    want = person(word) if ending_note(word) else None
    return not want or bool(re.search(PERSON[want], text.lower()))


def to_item(row: dict, index) -> dict:
    word = row["chuukese_phrase"].strip()
    note = ending_note(word)
    return {
        "id": str(row["_id"]), "chuukese": word, "gloss": row.get("english_translation") or "", "grammar": row.get("grammar") or "",
        # the old notes on these endings were wrong, so the right one replaces them
        "definition": note or (row.get("definition") or "").strip(" —"),
        "examples": _example_text(row.get("examples")), "sentences": index.find(word), "verified": False,
    }


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--workers", type=int, default=3)
    ap.add_argument("--min-confidence", type=int, default=50)
    ap.add_argument("--apply", action="store_true")
    args = ap.parse_args()
    db = get_cosmos_client()[get_database_name()]
    col = db["phrases"]

    rows, last = [], None
    while page := retry_throttled(lambda: list(col.find({"_id": {"$gt": last}} if last else {}).sort("_id", 1).limit(400))):
        rows += page
        last = page[-1]["_id"]
        time.sleep(0.4)
    index, _ = _load_sentence_index()
    for r in rows:
        if r.get("harvested") and r.get("chuukese_sentence"):
            index.add(r["chuukese_sentence"], r.get("english_translation"), f"wol.jw.org {r.get('citation') or ''}".strip(), "phrase")
    todo = [r for r in rows if (r.get("chuukese_phrase") or "").strip() and r.get("type") == "phrase" and not r.get("definition_senses") and not whole_sentence(r["chuukese_phrase"])]
    todo = todo[: args.limit or None]
    print(f"{len(todo)} to define, {len(index)} sentences and verses", flush=True)

    stamp = datetime.now().strftime("%Y%m%d_%H%M")
    path = f"logs/phrase_definitions_{stamp}.csv"
    done = held = 0
    batches = [todo[i : i + ds.BATCH] for i in range(0, len(todo), ds.BATCH)]
    with open(path, "w", newline="", encoding="utf-8-sig") as f, ThreadPoolExecutor(args.workers) as pool:
        out = csv.writer(f)
        out.writerow(["written", "id", "chuukese", "translation", "definition", "built", "see", "confidence", "sentences", "note"])
        jobs = {}
        for b in batches:
            items = [to_item(r, index) for r in b]
            jobs[pool.submit(ds.standardize, items)] = (b, items)
        for job in as_completed(jobs):
            b, items = jobs[job]
            try:
                results = job.result()
            except Exception as e:  # the rest go on; these are picked up by the next run
                print(f"batch failed ({len(b)}): {type(e).__name__}: {str(e)[:160]}", flush=True)
                continue
            for row, item, res in zip(b, items, results):
                text = ds.render_definition(res["senses"])
                problems = ds.style_problems({**res, "gloss": ""})
                good = bool(text) and not problems and res["confidence_pct"] >= args.min_confidence and names_person(item["chuukese"], text)
                if good and args.apply:
                    now = datetime.now(timezone.utc)
                    new = {
                        "definition": text, "definition_senses": res["senses"], "form": res["form"], "literal": res["literal"], "see_also": res["see"],
                        "grammar_note": res["grammar_note"], "definition_confidence_pct": res["confidence_pct"],
                    }
                    before = {k: row.get(k) for k in (*new, "edited_by")}
                    change = {"$set": {**new, "edited_by": BY, "date_modified": now}, "$push": {"history": {"at": now, "by": BY, "kind": "definition", "before": before}}}
                    good = bool(retry_throttled(lambda i=row["_id"], c=change: col.update_one({"_id": i}, c)).modified_count)
                    time.sleep(0.15)
                done += good
                held += not good
                out.writerow([good and args.apply, item["id"], item["chuukese"], item["gloss"], text, res["form"], res["see"], res["confidence_pct"], len(item["sentences"]), "; ".join(problems) or res["note"]])
            f.flush()
            u = ds.USAGE
            print(f"{done} defined, {held} held of {len(todo)}; tokens in {u['input_tokens']:,} out {u['output_tokens']:,}", flush=True)
    print("list:", path)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
