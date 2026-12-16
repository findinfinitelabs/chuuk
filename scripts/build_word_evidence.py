"""Build the evidence file for dictionary words and phrases.

For every headword: Old and New Testament verses that use it (stored Bibles:
Chuukese NWT for Matthew to Revelation, Liebenzell for Genesis to Malachi), a
sentence from wol.jw.org with its English and reference, and the spellings it
has in those texts. The result is one compressed file that the server loads, so
showing it costs the database nothing.

Matching
    Accents and umlauts are the same letters (word_links.fold). When two
    headwords fold to one spelling, a verse counts only if its spelling is this
    headword's own or its English has this headword's meaning.
    The Liebenzell text also has older spellings (pöchökül for péchékkúl); those
    are accepted only when the English of the verse has the meaning.
    "ok" on a verse or sentence means its English has a word of the gloss.

Reads the database only, slowly. wol.jw.org is not contacted.

    PYTHONPATH=. python scripts/build_word_evidence.py [--dump DIR]

--dump reads dictionary_entries.json, phrases.json and bible_chapters.json from
DIR instead of the database.
"""
from __future__ import annotations

import argparse
import ast
import gzip
import json
import os
import re
import sys
import time
import unicodedata
from collections import Counter, defaultdict

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from src.core.word_evidence import PATH, headword_forms  # noqa: E402
from src.core.word_links import _STOP, fold, stem  # noqa: E402

TOKEN = re.compile(r"[^\W\d_]+(?:[-‑][^\W\d_]+)*", re.UNICODE)
PER_TESTAMENT = 5
# Never chosen as the sentence or verse shown for a word.
UNSUITABLE = re.compile(r"prostitut|harlot|whore|sexual|fornicat|adulter|rape|miscarr|suicid|semen|genital|naked|breasts?\b|concubine|intercourse|circumcis|menstru", re.I)


SAME_WORD = 0.3  # share of rows whose English must agree before a doubled-letter spelling counts as the word
glosses: dict[str, set[str]] = {}  # what each headword means, as word stems
doubled: list[tuple] = []  # what that rule accepted, for checking


def toks(text: str) -> list[str]:
    return [t.lower() for t in TOKEN.findall(text or "")]


def loose(word: str) -> str:
    """Older spelling: é is written ö, and doubled letters are written once."""
    w = unicodedata.normalize("NFC", word.lower()).replace("é", "o").replace("ö", "o")
    return re.sub(r"(.)\1+", r"\1", fold(w))


def single(word: str) -> str:
    """Accents folded and doubled letters written once; é stays e."""
    return re.sub(r"(.)\1+", r"\1", fold(word))


def stems(text: str, keep_stop: bool = False) -> set[str]:
    return {stem(w) for w in re.findall(r"[a-z'’]+", (text or "").lower().replace("·", "")) if keep_stop or w not in _STOP}


def read_all(col, projection: dict, pause: float = 0.4, size: int = 400) -> list[dict]:
    from src.utils.cosmos_retry import retry_throttled

    out, last = [], None
    while True:
        q = {} if last is None else {"_id": {"$gt": last}}
        page = retry_throttled(lambda: list(col.find(q, projection).sort("_id", 1).limit(size)))
        if not page:
            return out
        out += page
        last = page[-1]["_id"]
        time.sleep(pause)


def load(dump: str | None) -> tuple[list, list, list]:
    names = ("dictionary_entries", "phrases", "bible_chapters")
    if dump:
        return tuple(json.load(open(os.path.join(dump, f"{n}.json"), encoding="utf-8")) for n in names)
    from dotenv import load_dotenv

    load_dotenv()
    from src.database.db_factory import get_cosmos_client, get_database_name

    db = get_cosmos_client()[get_database_name()]
    drop = {"history": 0, "embedding": 0, "edit_history": 0}
    return read_all(db[names[0]], drop), read_all(db[names[1]], drop), read_all(db[names[2]], {}, size=60)


class Text:
    """One searchable set of (id, Chuukese, English) with an index by token."""

    def __init__(self, rows: list[tuple]):
        self.rows = rows
        self.tokens = [toks(r[1]) for r in rows]
        self.english = [None] * len(rows)
        self.strict, self.loose = defaultdict(list), defaultdict(list)
        for n, ts in enumerate(self.tokens):
            for i, t in enumerate(ts):
                self.strict[fold(t)].append((n, i))
                self.loose[loose(t)].append((n, i))

    def has(self, n: int, want: set[str], keep_stop: bool) -> bool:
        if not want:
            return False
        if keep_stop:
            return bool(want & stems(self.rows[n][2], True))
        if self.english[n] is None:
            self.english[n] = stems(self.rows[n][2])
        return bool(want & self.english[n])

    def find(self, word: list[str], how) -> dict[int, str]:
        """{row: the spelling it has there} for a word or phrase."""
        index = self.strict if how is fold else self.loose
        keys = [how(w) for w in word]
        out: dict[int, str] = {}
        for n, i in index.get(keys[0], ()):
            got = self.tokens[n][i : i + len(keys)]
            if n not in out and [how(g) for g in got] == keys:
                out[n] = " ".join(got)
        return out


def gloss_stems(gloss: str) -> tuple[set[str], bool]:
    want = stems(gloss)
    return (want, False) if want else (stems(gloss, True), True)


def search(text: Text, forms: list[str], want: set[str], keep: bool, shared: bool, older: bool) -> dict[int, tuple[str, bool]]:
    """{row: (spelling there, the English agrees)}."""
    out: dict[int, tuple[str, bool]] = {}
    own = {" ".join(toks(f)) for f in forms}
    for f in forms:
        word = toks(f)
        if not word:
            continue
        for n, seen in text.find(word, fold).items():
            ok = text.has(n, want, keep)
            if ok or seen in own or not shared:
                out.setdefault(n, (seen, ok))
        if older and len("".join(word)) > 3:
            for n, seen in text.find(word, loose).items():
                if n not in out and text.has(n, want, keep):
                    out[n] = (seen, True)
        elif len("".join(word)) > 3:
            # The dictionary's "usun" is "ussun" today: take a spelling that differs only
            # in doubled letters when it is the usual one and the English regularly agrees.
            by: dict[str, dict[int, bool]] = {}
            for n, seen in text.find(word, loose).items():
                if n not in out and [single(g) for g in seen.split()] == [single(w) for w in word]:
                    by.setdefault(seen, {})[n] = text.has(n, want, keep)
            for seen, rows in by.items():
                # One with an entry of its own must share a meaning with this one.
                other = glosses.get(seen)
                if other is not None and not want & other:
                    continue
                share = SAME_WORD / 3 if other else SAME_WORD
                if len(rows) > 5 * len(out) and sum(rows.values()) >= max(2, share * len(rows)):
                    doubled.append((f, seen, sum(rows.values()), len(rows)))
                    own.add(seen)
                    out.update({n: (seen, ok) for n, ok in rows.items()})
    # A spelling that is not the headword's own belongs to it only when the
    # English agrees regularly: "cha" (blood) is not "chá" (appease).
    total, agree = Counter(s for s, _ in out.values()), Counter(s for s, ok in out.values() if ok)
    trusted = {s for s in total if s in own or agree[s] >= max(1, 0.1 * total[s])}
    long = {s for s in total if s in own or len(s) > 6 or agree[s] >= 0.25 * total[s]}
    return {n: (s, ok) for n, (s, ok) in out.items() if s in trusted or (not agree[s] and s in long and not shared)}


def pick_verses(text: Text, hits: dict, limit: int = PER_TESTAMENT) -> list[int]:
    """Agreeing verses first, readable lengths first, one to a book while there are books."""
    def key(n):
        # English that stops mid-sentence or starts in one has a neighbouring verse mixed in
        cut = text.rows[n][2].strip()[:1].islower() or not re.search(r"[.!?;:,—][”’\"')\]]*$", text.rows[n][2].strip())
        return (not hits[n][1], bool(UNSUITABLE.search(text.rows[n][2])), cut, abs(len(text.rows[n][1]) - 90))

    order = sorted(hits, key=key)
    chosen, books = [], set()
    for n in order:
        book = text.rows[n][0][0]
        if book not in books:
            books.add(book)
            chosen.append(n)
        if len(chosen) == limit:
            return chosen
    return (chosen + [n for n in order if n not in chosen])[:limit]


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dump")
    args = ap.parse_args()
    entries, phrases, chapters = load(args.dump)

    verses: dict[str, dict] = {"chk": {}, "chk_lm": {}, "en": {}}
    for b in chapters:
        v = b["verses"] if isinstance(b["verses"], dict) else ast.literal_eval(b["verses"])
        for num, t in v.items():
            verses[b["lang"]][(int(b["book"]), int(b["chapter"]), int(num))] = re.sub(r"\s+", " ", t).strip()
    bible = {
        "ot": Text([(k, t, verses["en"].get(k, "")) for k, t in verses["chk_lm"].items() if k[0] < 40]),
        "nt": Text([(k, t, verses["en"].get(k, "")) for k, t in verses["chk"].items() if k[0] >= 40]),
    }
    harvested = [p for p in phrases if p.get("harvested") and p.get("chuukese_sentence") and p.get("link")]
    wol = Text([(p, p["chuukese_sentence"], p.get("english_translation") or "") for p in harvested])
    print(f"{len(bible['ot'].rows)} OT verses, {len(bible['nt'].rows)} NT verses, {len(wol.rows)} wol.jw.org sentences", flush=True)

    words: dict[str, dict] = {}
    for e in entries + phrases:
        head = "" if e.get("chuukese_sentence") else e.get("chuukese_phrase") or e.get("chuukese_word") or ""
        if not head.strip() or e.get("grammar") == "number" or e.get("type") in ("sentence", "scripture", "question", "paragraph"):
            continue
        w = words.setdefault(head.strip().lower(), {"gloss": "", "aliases": [], "see": ""})
        w["gloss"] += " " + re.sub(r"\([^)]*\)", " ", e.get("english_translation") or "")
        w["aliases"] += [a for a in e.get("aliases") or [] if isinstance(a, str)]
        w["see"] = w["see"] or (e.get("see_also") or "").strip().lower()
    shared = Counter(fold(" ".join(toks(f))) for h in words for f in headword_forms(h))

    glosses.update({h: gloss_stems(w["gloss"])[0] for h, w in words.items()})

    out, got = {}, Counter()
    for head, w in words.items():
        forms = headword_forms(head, w["aliases"])
        want, keep = gloss_stems(w["gloss"])
        is_shared = any(shared[fold(" ".join(toks(f)))] > 1 for f in forms)
        rec: dict = {}
        spell: Counter = Counter()
        current: Counter = Counter()  # spellings wol.jw.org uses today: not the older Old Testament
        for part, text in bible.items():
            hits = search(text, forms, want, keep, is_shared, older=part == "ot")
            if not hits:
                continue
            spell.update(s for s, _ in hits.values())
            if part == "nt":
                current.update(s for s, _ in hits.values())
            best = pick_verses(text, hits)
            first = text.rows[best[0]]
            rec[part] = {
                "n": len(hits), "ok": sum(o for _, o in hits.values()),
                "refs": [[*text.rows[n][0], int(hits[n][1])] for n in best],
            }
            if not UNSUITABLE.search(first[2]):
                rec[part]["text"] = [first[1], first[2], hits[best[0]][0]]
            got[part] += 1
            got[part + " agrees"] += hits[best[0]][1]
        hits = search(wol, forms, want, keep, is_shared, older=False)
        if hits:
            spell.update(s for s, _ in hits.values())
            current.update(s for s, _ in hits.values())

            def key(n, hits=hits, own={" ".join(toks(f)) for f in forms}):
                t = wol.rows[n][1]
                rough = not t[0].isupper() or t.isupper() or t[-1] not in ".?!”" or "parakraf" in t or t.count("“") != t.count("”")
                return (not hits[n][1], bool(UNSUITABLE.search(wol.rows[n][2])), rough, hits[n][0] not in own, abs(len(t) - 55))

            best = min(hits, key=key)
            p = wol.rows[best][0]
            rec["wol"] = {"n": len(hits)}
            sure = hits[best][1] or (hits[best][0] in {" ".join(toks(f)) for f in forms} and len(head) > 5 and not is_shared)
            if sure and not UNSUITABLE.search(wol.rows[best][2]):
                rec["wol"].update(chk=p["chuukese_sentence"], en=p["english_translation"], cite=p["citation"], link=p["link"], link_en=p.get("link_en") or "", ok=int(hits[best][1]), form=hits[best][0])
                got["wol"] += 1
                got["wol agrees"] += hits[best][1]
        if spell:
            rec["spell"] = spell.most_common(12)
        own = (headword_forms(head) or [head])[0].lower()
        if current and not re.search(r"\d", own) and current.most_common(1)[0][0] != own and current.most_common(1)[0][1] > current[own]:
            rec["wol_form"] = current.most_common(1)[0][0]
        if rec:
            got["any"] += 1
            out[head] = rec
        elif w["see"] in words:
            out[head] = {"via": w["see"]}
    for head in [h for h, r in out.items() if "via" in r and not {"ot", "nt", "wol"} & set(out.get(r["via"], {}))]:
        del out[head]
    got["through base word"] = sum("via" in r for r in out.values())

    os.makedirs(os.path.dirname(PATH), exist_ok=True)
    with gzip.GzipFile(PATH, "wb", mtime=0) as f:
        f.write(json.dumps(out, ensure_ascii=False, separators=(",", ":")).encode())
    print(f"{len(words)} words and phrases: {dict(got)}; {os.path.getsize(PATH) / 1e6:.1f} MB")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
