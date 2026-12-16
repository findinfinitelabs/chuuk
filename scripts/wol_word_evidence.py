#!/usr/bin/env python3
"""Look words up on wol.jw.org and save each sentence with its English.

For every word: one search on the Chuukese library, then the English edition's
matching sentence for the best few hits. Goes through PoliteFetcher, so it is
one request at a time, several seconds apart, cached, and capped.

    PYTHONPATH=. python scripts/wol_word_evidence.py OUT.json "kukkuto chek" lefilen ...
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import requests

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from scripts.harvest_wol_pairs import PoliteFetcher, log  # noqa: E402
from src.core.word_links import fold  # noqa: E402
from src.core.wol_search import WOLSearch  # noqa: E402


class PoliteSearch(WOLSearch):
    """WOLSearch whose every request is spaced out and cached on disk."""

    def __init__(self, fetcher: PoliteFetcher):
        super().__init__("chk")
        self.fetcher = fetcher

    def _get(self, url: str, timeout: int) -> str:
        html = self.fetcher.get(url, timeout)
        if html is not None and not html.strip():
            # An empty answer is the site declining; never keep it, and stop.
            self.fetcher._cache_path(url).unlink(missing_ok=True)
            raise RuntimeError("wol.jw.org answered with an empty page; stopping")
        if html is None:
            raise requests.RequestException(f"no page for {url}")
        return html


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("out")
    ap.add_argument("words", nargs="+")
    ap.add_argument("--examples", type=int, default=3)
    ap.add_argument("--max-requests", type=int, default=90)
    args = ap.parse_args()

    wol = PoliteSearch(PoliteFetcher(min_interval=5, jitter=3, max_requests=args.max_requests))
    out = {}
    for word in args.words:
        total = wol.count(word)["total"]
        hits = wol.search(word, pages=1)["results"]
        want = fold(word)
        exact = [h for h in hits if f" {want} " in f" {' '.join(fold(''.join(c if c.isalnum() else ' ' for c in h['text'])).split())} "]
        rows, docs = [], set()
        for h in sorted(exact or hits, key=lambda h: len(h["text"])):
            if len(rows) >= args.examples or h["docId"] in docs:
                continue
            docs.add(h["docId"])
            en = wol.english_for(h)
            if en:
                rows.append({"chuukese": h["text"], "matched": [s["text"] for s in h["segments"] if s["match"]],
                             "english": en["text"], "scope": en["scope"], "citation": h["citation"], "link": h["link"]})
        out[word] = {"total": total, "hits": len(hits), "exact": len(exact),
                     "matched": sorted({s["text"].strip().lower() for h in hits for s in h["segments"] if s["match"]}), "examples": rows}
        log(f"{word}: {total} on WOL, {len(hits)} read, {len(exact)} with the word itself, {len(rows)} with English")
        Path(args.out).write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
