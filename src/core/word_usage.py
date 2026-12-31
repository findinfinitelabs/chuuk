"""Where a word or phrase is used in a set of sentences.

My Words shows, for each word of a person's list, how often it appears in the
articles they analysed and the sentences it appears in. ``UsageIndex`` is built
once from those sentences; looking a word up is then a dictionary read.

A word matches whole words only, whatever its case, accents or umlauts (á and ä
are the same letter); a phrase matches its words in a row. Nothing here reads
the database.
"""

from __future__ import annotations

import re
import unicodedata

_TOKEN = re.compile(r"[^\W\d_]+(?:['’ʼ\-][^\W\d_]+)*")


def fold(word: str) -> str:
    """Lowercase, without accents, umlauts, hyphens or apostrophes."""
    d = unicodedata.normalize("NFD", (word or "").lower())
    return "".join(c for c in d if not unicodedata.combining(c) and c not in "'’ʼ-")


def tokens(text: str) -> list[tuple[int, int, str]]:
    """``(start, end, folded)`` for every word of ``text``."""
    return [(m.start(), m.end(), fold(m.group())) for m in _TOKEN.finditer(text or "")]


class UsageIndex:
    """``articles`` is ``[{"id", "title", "url", "sentences": [{"chuukese", "english"}]}]``."""

    def __init__(self, articles: list[dict]):
        self.articles = articles
        self._tokens: dict[tuple[int, int], list[tuple[int, int, str]]] = {}
        self._where: dict[str, list[tuple[int, int, int]]] = {}
        for a, article in enumerate(articles):
            for s, sentence in enumerate(article.get("sentences") or []):
                found = tokens(sentence.get("chuukese") or "")
                self._tokens[(a, s)] = found
                for t, (_start, _end, word) in enumerate(found):
                    self._where.setdefault(word, []).append((a, s, t))

    def _hits(self, term: str) -> list[tuple[int, int, int, int]]:
        """``(article, sentence, first token, last token)`` of every use of ``term``."""
        want = [w for _s, _e, w in tokens(term)]
        if not want:
            return []
        hits = []
        for a, s, t in self._where.get(want[0], []):
            found = self._tokens[(a, s)]
            if [w for _s, _e, w in found[t : t + len(want)]] == want:
                hits.append((a, s, t, t + len(want) - 1))
        return hits

    def count(self, term: str) -> dict:
        """``{"count": uses, "articles": articles it is used in}``."""
        hits = self._hits(term)
        return {"count": len(hits), "articles": len({a for a, _s, _t, _l in hits})}

    def uses(self, term: str, limit: int = 200) -> dict:
        """The sentences ``term`` is used in, grouped by article in the order
        given, each with the character spans of the term so it can be marked:
        ``{"count", "shown", "articles": [{"id", "title", "url", "count",
        "sentences": [{"chuukese", "english", "spans": [[start, end]]}]}]}``."""
        hits = self._hits(term)
        by_sentence: dict[tuple[int, int], list[list[int]]] = {}
        for a, s, first, last in hits:
            found = self._tokens[(a, s)]
            by_sentence.setdefault((a, s), []).append([found[first][0], found[last][1]])
        out: dict[int, dict] = {}
        shown = 0
        for (a, s), spans in by_sentence.items():
            article = self.articles[a]
            group = out.setdefault(a, {"id": article.get("id"), "title": article.get("title") or "", "url": article.get("url") or "", "count": 0, "sentences": []})
            group["count"] += len(spans)
            if shown < limit:
                sentence = article["sentences"][s]
                group["sentences"].append({"chuukese": sentence.get("chuukese") or "", "english": sentence.get("english") or "", "spans": spans})
                shown += 1
        return {"count": len(hits), "shown": shown, "articles": [g for g in out.values() if g["sentences"]]}
