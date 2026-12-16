"""Count how often dictionary words occur on wol.jw.org, a few at a time.

The Database page shows the count beside a word and links to the same search.
Words are taken by how often they appear in the stored texts, most common first,
and ones already counted are skipped, so each run carries on from the last.

One request per word, at least 5 seconds apart, at most --limit per run, and it
stops as soon as the site declines. Do not raise these.

    PYTHONPATH=. python scripts/fetch_wol_counts.py [--limit 200]
"""
from __future__ import annotations

import argparse
import os
import re
import sys
from datetime import datetime

from dotenv import load_dotenv

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
load_dotenv()

from scripts.harvest_wol_pairs import PoliteFetcher  # noqa: E402
from src.core import word_evidence as we  # noqa: E402
from src.core.wol_search import WOLSearch  # noqa: E402
from src.database.db_factory import get_cosmos_client, get_database_name  # noqa: E402
from src.utils.cosmos_retry import retry_throttled  # noqa: E402


class Declined(RuntimeError):
    pass


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int, default=200)
    args = ap.parse_args()
    limit = min(args.limit, 500)

    col = get_cosmos_client()[get_database_name()]["wol_counts"]
    have = {r["query"] for r in retry_throttled(lambda: list(col.find({"lang": "chk"}, {"query": 1})))}
    data = we._load()

    def uses(head: str) -> int:
        return sum(n for _, n in data[head].get("spell", []))

    words = []
    for head in sorted((h for h in data if "via" not in data[h]), key=uses, reverse=True):
        query = we.wol_query(we.wol_spelling(head)).lower()
        if query not in have and re.search(r"\w", query):
            have.add(query)
            words.append(query)
        if len(words) == limit:
            break

    fetcher = PoliteFetcher(5.0, 3.0, limit)
    search = WOLSearch()

    def fetch(query: str, _page: int, _timeout: int) -> str:
        html = fetcher.get(we.wol_search_url(query.strip('"')))
        if not html:
            raise Declined(query)
        return html

    search._fetch = fetch
    for n, query in enumerate(words, 1):
        try:
            row = search.count(query)
        except Declined:
            print(f"stopped at {query}: no answer from the site", flush=True)
            return 1
        row.update(query=query, lang="chk", fetched_at=datetime.utcnow())
        retry_throttled(lambda row=row: col.update_one({"query": row["query"], "lang": "chk"}, {"$set": row}, upsert=True))
        print(f"{n}/{len(words)} {query}: {row['total']}", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
