"""Accept every pending definition draft, at the admin's request.

Applies the same change the review page's Accept button makes: the entry gets
the new gloss, definition, form, literal, see-also, grammar note and WOL codes,
and its history keeps the wording it had before. Drafts that break the house
style are skipped and listed. Resumable: only pending drafts are read, so a
re-run carries on where it stopped. Create logs/definition_accept.stop to stop.

    PYTHONPATH=. python -u scripts/definition_accept_all.py [--limit N]
"""
from __future__ import annotations

import argparse
import os
import sys
import time
from datetime import datetime, timezone

from dotenv import load_dotenv

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
load_dotenv()

from src.api.definition_reviews import KIND, _clean_proposed, _entry_filter  # noqa: E402
from src.core import definition_style as ds  # noqa: E402
from src.database.db_factory import get_cosmos_client, get_database_name  # noqa: E402
from src.utils.cosmos_retry import retry_throttled  # noqa: E402

BY = "accept-all (chris.lundy)"
STOP = "logs/definition_accept.stop"


def log(msg: str) -> None:
    print(f"{time.strftime('%H:%M:%S')} {msg}", flush=True)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int, default=0)
    args = ap.parse_args()

    db = get_cosmos_client()[get_database_name()]
    reviews, entries = db.translation_reviews, db.dictionary_entries
    done = skipped = 0
    skipped_rows: list[str] = []
    last_id = None

    while True:
        if os.path.exists(STOP):
            log("stop file found, exiting")
            break
        q = {"kind": KIND, "status": "pending"}
        if last_id is not None:
            q["_id"] = {"$gt": last_id}
        page = retry_throttled(lambda: list(reviews.find(q).sort("_id", 1).limit(200)))
        if not page:
            break
        for row in page:
            last_id = row["_id"]
            try:
                proposed = _clean_proposed(row.get("proposed") or {})
                problems = ds.style_problems(proposed)
                if problems or not proposed["senses"] or not proposed["gloss"]:
                    raise ValueError("; ".join(problems[:2]) or "missing gloss or definition")
                flt = _entry_filter(row["entry_id"])
                entry = retry_throttled(lambda: entries.find_one(flt))
                if not entry:
                    raise LookupError("entry gone")
                changes = {
                    "english_translation": proposed["gloss"],
                    "definition": ds.render_definition(proposed["senses"]),
                    "definition_senses": proposed["senses"],
                    "form": proposed["form"],
                    "literal": proposed["literal"],
                    "see_also": proposed["see"],
                    "grammar_note": proposed["grammar_note"],
                    "wol_refs": proposed["wol_refs"],
                }
                now = datetime.now(timezone.utc)
                before = {k: entry.get(k) for k in changes}
                retry_throttled(
                    lambda: entries.update_one(
                        flt,
                        {
                            "$set": {**changes, "date_modified": now, "edited_by": BY,
                                     "definition_review.status": "applied"},
                            "$push": {"history": {"at": now, "by": BY, "review_id": str(row["_id"]),
                                                  "kind": KIND, "before": before, "after": changes}},
                        },
                    )
                )
                time.sleep(0.15)
                retry_throttled(
                    lambda: reviews.update_one(
                        {"_id": row["_id"]},
                        {"$set": {"status": "applied", "proposed": proposed, "applied_changes": changes,
                                  "decided_by": BY, "decided_at": now, "decision_note": "accept all",
                                  "updated_at": now}},
                    )
                )
                time.sleep(0.15)
                done += 1
            except (ValueError, LookupError) as e:
                skipped += 1
                skipped_rows.append(f"{row.get('entry_id')}: {e}")
                log(f"skipped {row.get('entry_id')}: {e}")
            if done and done % 100 == 0:
                log(f"{done} accepted, {skipped} skipped")
            if args.limit and done >= args.limit:
                break
        if args.limit and done >= args.limit:
            break
        time.sleep(1.0)

    log(f"finished: {done} accepted, {skipped} skipped (left pending for a person)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
