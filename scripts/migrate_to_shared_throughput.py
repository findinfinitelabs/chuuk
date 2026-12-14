#!/usr/bin/env python3
"""Copy every collection from the legacy Cosmos database into the
shared-throughput database.

In the legacy database (``chuuk_dictionary``) each collection has its own
dedicated throughput, so every collection is billed separately. Cosmos DB
cannot convert those collections to shared throughput in place: the data has
to be copied into a database that was created with shared throughput.

Create the target database first (deploy-chuuk.sh does, or):

    az cosmosdb mongodb database create --account-name chuuk-dictionary-cosmos \
        --resource-group rg-chuuk-beta-eastus2 --name chuuk_dictionary_shared \
        --max-throughput 1000

Then, with the Cosmos credentials in .env:

    python scripts/migrate_to_shared_throughput.py            # copy
    python scripts/migrate_to_shared_throughput.py --verify   # compare counts only
    python scripts/migrate_to_shared_throughput.py --fresh    # drop target collections and copy again

The copy is safe to run again: documents already in the target are skipped,
so an interrupted run picks up where it stopped. It never writes to or deletes
from the source database. Stop the app (or stay off it) while the final copy
runs, since changes made to the source after a collection is copied are not
carried over unless you copy again with --fresh.
"""

import argparse
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import bson  # noqa: E402
from pymongo.errors import BulkWriteError, OperationFailure  # noqa: E402

from src.database.db_factory import DEFAULT_DATABASE_NAME, get_cosmos_client  # noqa: E402

THROTTLED = 16500  # Cosmos "request rate is large" (HTTP 429)
DUPLICATE = 11000
BATCH_DOCS = 200
BATCH_BYTES = 1_500_000


def retry(fn, what: str):
    """Run fn, waiting out Cosmos throttling."""
    delay = 0.5
    while True:
        try:
            return fn()
        except OperationFailure as e:
            if e.code != THROTTLED and "TooManyRequests" not in str(e) and "16500" not in str(e):
                raise
            time.sleep(delay)
            delay = min(delay * 1.6, 10)
            print(f"      throttled ({what}), waiting…", flush=True)


def copy_indexes(src, dst) -> int:
    made = 0
    for name, info in retry(src.index_information, "indexes").items():
        if name == "_id_":
            continue
        options = {k: info[k] for k in ("unique", "sparse", "expireAfterSeconds", "partialFilterExpression") if k in info}
        try:
            retry(lambda: dst.create_index(info["key"], name=name, **options), "create index")
            made += 1
        except OperationFailure as e:
            print(f"      ! index {name} not created: {e.details or e}")
    return made


def insert_batch(dst, docs: list[dict]) -> int:
    """Insert docs, skipping ones already there; returns how many were new."""
    inserted = 0
    pending = docs
    delay = 0.5
    while pending:
        try:
            dst.insert_many(pending, ordered=False)
            return inserted + len(pending)
        except BulkWriteError as e:
            errors = e.details.get("writeErrors", [])
            failed = {err["index"]: err.get("code") for err in errors}
            other = [err for err in errors if err.get("code") not in (THROTTLED, DUPLICATE)]
            if other:
                raise
            inserted += len(pending) - len(failed)
            pending = [pending[i] for i, code in sorted(failed.items()) if code == THROTTLED]
        except OperationFailure as e:
            if e.code != THROTTLED and "16500" not in str(e):
                raise
        if pending:
            time.sleep(delay)
            delay = min(delay * 1.6, 10)
    return inserted


def copy_collection(src, dst) -> tuple[int, int]:
    """Copy in _id order so a throttled read can resume after the last document."""
    copied = seen = 0
    last = None
    batch: list[dict] = []
    size = 0

    def flush():
        nonlocal copied, batch, size
        if batch:
            copied += insert_batch(dst, batch)
            batch, size = [], 0

    while True:
        query = {} if last is None else {"_id": {"$gt": last}}
        page = retry(lambda: list(src.find(query).sort("_id", 1).limit(BATCH_DOCS)), "read")
        if not page:
            break
        for doc in page:
            n = len(bson.encode(doc))
            if batch and (len(batch) >= BATCH_DOCS or size + n > BATCH_BYTES):
                flush()
            batch.append(doc)
            size += n
        seen += len(page)
        last = page[-1]["_id"]
        flush()
        print(f"      {seen} read, {copied} new", end="\r", flush=True)
    flush()
    return seen, copied


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--source", default=DEFAULT_DATABASE_NAME)
    ap.add_argument("--target", default="chuuk_dictionary_shared")
    ap.add_argument("--only", nargs="*", help="copy just these collections")
    ap.add_argument("--fresh", action="store_true", help="drop each target collection before copying it")
    ap.add_argument("--verify", action="store_true", help="only compare document counts")
    args = ap.parse_args()
    if args.source == args.target:
        ap.error("source and target are the same database")

    client = get_cosmos_client()
    if args.target not in client.list_database_names():
        print(f"Target database {args.target} does not exist. Create it with shared throughput first (see the top of this file).")
        return 2
    src_db, dst_db = client[args.source], client[args.target]
    names = sorted(args.only or src_db.list_collection_names())
    if len(names) > 25:
        print(f"{len(names)} collections: a shared-throughput database holds at most 25.")
        return 2

    mismatched = []
    started = time.time()
    for name in names:
        src, dst = src_db[name], dst_db[name]
        want = retry(lambda: src.count_documents({}), "count")
        if not args.verify:
            print(f"  {name}: {want} documents", flush=True)
            if args.fresh:
                dst.drop()
            copy_indexes(src, dst)
            if want == 0:
                # An empty collection still has to exist in the target.
                if name not in dst_db.list_collection_names():
                    dst_db.create_collection(name)
            else:
                seen, copied = copy_collection(src, dst)
                print(f"      {seen} read, {copied} new      ")
        have = retry(lambda: dst.count_documents({}), "count")
        ok = have == want
        if not ok:
            mismatched.append(name)
        print(f"  {'ok ' if ok else 'DIFFERENT'} {name}: source {want}, target {have}")

    print(f"\n{len(names)} collections in {time.time() - started:.0f}s; " + ("all counts match." if not mismatched else f"counts differ in: {', '.join(mismatched)}"))
    return 1 if mismatched else 0


if __name__ == "__main__":
    sys.exit(main())
