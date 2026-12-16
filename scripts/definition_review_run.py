"""Draft better definitions for every dictionary entry and queue them for review.

For each entry (sentences and verses excepted) Claude proposes a definition in
the house style, using the dictionary's own example sentences and the Bible
verses that contain the word as evidence. The proposal is stored as a row in
``translation_reviews`` (kind "definition") and the entry gets a small
``definition_review`` flag so it can be assigned to a translator. The entry's
own definition and gloss are NOT changed here; a person accepts or edits first.

It reads and writes slowly on purpose, so the live app is not throttled, and it
resumes where it stopped: an entry that already has the flag is skipped.

    PYTHONPATH=. python scripts/definition_review_run.py [--limit N] [--workers 3]

Create ``logs/definition_review.stop`` to make it finish its current batch and
exit.
"""

import argparse
import os
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone

from dotenv import load_dotenv

load_dotenv()

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from scripts.definition_dryrun import _example_text, _load_sentence_index, _wol_codes  # noqa: E402
from src.core import definition_style as ds  # noqa: E402
from src.database.db_factory import get_cosmos_client, get_database_name  # noqa: E402
from src.utils.cosmos_retry import retry_throttled  # noqa: E402

STOP_FILE = "logs/definition_review.stop"
WRITE_PAUSE = 0.15  # seconds between Cosmos writes
READ_PAUSE = 1.0  # seconds between pages of entries
PROJECTION = {
    "chuukese_word": 1, "english_translation": 1, "definition": 1, "grammar": 1, "examples": 1,
    "type": 1, "confidence_level": 1, "user_confirmed": 1, "definition_review": 1,
}


def log(msg):
    line = f"{datetime.now().strftime('%H:%M:%S')} {msg}"
    print(line, flush=True)


def pending_entries(col, limit):
    """Entries still without a flag, in id order, a page at a time."""
    last, yielded = None, 0
    while True:
        q = {} if last is None else {"_id": {"$gt": last}}
        page = retry_throttled(lambda: list(col.find(q, PROJECTION).sort("_id", 1).limit(200)))
        if not page:
            return
        last = page[-1]["_id"]
        for e in page:
            if e.get("definition_review") or ds.is_sentence_entry(e) or not e.get("chuukese_word"):
                continue
            yield e
            yielded += 1
            if limit and yielded >= limit:
                return
        time.sleep(READ_PAUSE)


def to_item(e, index):
    return {
        "id": str(e["_id"]),
        "chuukese": e["chuukese_word"],
        "gloss": e.get("english_translation") or "",
        "definition": e.get("definition") or "",
        "grammar": e.get("grammar") or "",
        "examples": _example_text(e.get("examples")),
        "sentences": index.find(e["chuukese_word"]),
        "verified": str(e.get("user_confirmed")) == "True" or e.get("confidence_level") == "verified",
    }


def store(db, entry, item, res):
    """Write the review row, then the flag on the entry."""
    now = datetime.now(timezone.utc)
    pct = res["confidence_pct"]
    proposed = {
        "gloss": res["gloss"],
        "senses": res["senses"],
        "form": res["form"],
        "literal": res["literal"],
        "see": res["see"],
        "grammar_note": res["grammar_note"],
        "wol_refs": _wol_codes(entry.get("examples")),
    }
    row = {
        "entry_id": item["id"],
        "headword": item["chuukese"],
        "kind": "definition",
        "outcome": "restyle" if item["verified"] else "improve",
        "tier": None,
        "status": "pending",
        "verified": item["verified"],
        "confidence_pct": pct,
        "confidence": ds.confidence_label(pct),
        "current": {"gloss": item["gloss"], "definition": item["definition"], "grammar": item["grammar"]},
        "proposed": proposed,
        "evidence": {
            "summary": res["evidence"],
            "note": res["note"],
            "dropped": res["dropped"],
            "sentences": [{"chuukese": c, "english": en, "source": lab} for c, en, lab in item["sentences"]],
            "problems": ds.style_problems(res),
        },
        "assignee": None,
        "source": "claude",
        "model": ds.MODEL,
        "updated_at": now,
    }
    reviews = db["translation_reviews"]
    retry_throttled(
        lambda: reviews.update_one(
            {"entry_id": item["id"], "kind": "definition"},
            {"$set": row, "$setOnInsert": {"created_at": now}},
            upsert=True,
        )
    )
    time.sleep(WRITE_PAUSE)
    review = retry_throttled(lambda: reviews.find_one({"entry_id": item["id"], "kind": "definition"}, {"_id": 1}))
    flag = {"status": "pending", "confidence_pct": pct, "review_id": str(review["_id"]), "assignee": None}
    retry_throttled(lambda: db["dictionary_entries"].update_one({"_id": entry["_id"]}, {"$set": {"definition_review": flag}}))
    time.sleep(WRITE_PAUSE)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--workers", type=int, default=3)
    args = ap.parse_args()

    db = get_cosmos_client()[get_database_name()]
    log("Loading evidence (dictionary sentences and Bible verses)...")
    index, n = _load_sentence_index()
    log(f"{n} texts indexed")

    batches = []
    batch = []
    for e in pending_entries(db["dictionary_entries"], args.limit):
        batch.append(e)
        if len(batch) == ds.BATCH:
            batches.append(batch)
            batch = []
            if len(batches) * ds.BATCH >= (args.limit or 10**9):
                break
    if batch:
        batches.append(batch)
    total = sum(len(b) for b in batches)
    log(f"{total} entries in {len(batches)} batches to draft")
    # Note: entries are listed up front (ids only matter), then drafted and
    # written as results arrive.

    done = flagged_low = 0
    started = time.time()
    with ThreadPoolExecutor(max_workers=args.workers) as pool:
        futures = {}
        it = iter(batches)

        def submit_next():
            if os.path.exists(STOP_FILE):
                return False
            try:
                b = next(it)
            except StopIteration:
                return False
            items = [to_item(e, index) for e in b]
            futures[pool.submit(ds.standardize, items)] = (b, items)
            return True

        for _ in range(args.workers):
            submit_next()
        while futures:
            for fut in as_completed(list(futures)):
                b, items = futures.pop(fut)
                try:
                    results = fut.result()
                except Exception as exc:  # keep going; these entries stay unflagged and are retried next run
                    log(f"batch failed ({len(b)} entries): {type(exc).__name__}: {str(exc)[:200]}")
                    submit_next()
                    continue
                for e, item, res in zip(b, items, results):
                    store(db, e, item, res)
                    done += 1
                    flagged_low += res["confidence_pct"] < 50
                u = ds.USAGE
                rate = done / max(1, time.time() - started)
                log(f"{done}/{total} drafted ({flagged_low} low); tokens in {u['input_tokens']:,} out {u['output_tokens']:,}; "
                    f"{rate * 60:.0f} entries/min")
                submit_next()
                break
    log(f"finished: {done} entries queued for review" + (" (stopped early)" if os.path.exists(STOP_FILE) else ""))


if __name__ == "__main__":
    main()
