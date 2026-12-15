"""Dry run of the definition house style: reads entries from a JSON file, asks
Claude to restyle them, and writes a review file. Never writes to the database.

    python scripts/definition_dryrun.py entries.json review.md
"""

import ast
import json
import sys

from dotenv import load_dotenv

load_dotenv()

from src.core import definition_style as ds  # noqa: E402


def _example_text(raw):
    if not raw:
        return ""
    try:
        parts = ast.literal_eval(raw) if isinstance(raw, str) else raw
    except (ValueError, SyntaxError):
        parts = [raw]
    if not isinstance(parts, (list, tuple)):
        parts = [parts]
    return " | ".join(t for t in (ds.strip_urls(str(p)).strip() for p in parts) if t)


def _wol_codes(raw):
    return ds.codes_in(str(raw or ""))


def render(r: dict, codes: list[str]) -> str:
    head = f"**{r['chuukese']}**"
    lines = [head + (f" ({r['grammar']})" if r.get("grammar") else "")]
    if r["form"]:
        lines.append(f"Form: {r['form']}")
    if r["grammar_note"]:
        lines.append(f"[{r['grammar_note']}]")
    lines.append(f"Gloss: {r['gloss']}")
    for i, s in enumerate(r["senses"], 1):
        n = f"{i}. " if len(r["senses"]) > 1 else ""
        lines.append(f"{n}{s['definition']}")
        for e in s["examples"]:
            eng = f" {e['english']}" if e["english"] else ""
            lines.append(f"   - *{e['chuukese']}*{eng}")
    if r["literal"]:
        lines.append(f"Literally, {r['literal']}.")
    if r["see"]:
        lines.append(f"See {r['see']}.")
    if codes:
        lines.append("WOL: " + ", ".join(codes))
    return "\n".join(lines)


def _load_sentence_index():
    """Every example sentence, phrase and Bible verse in the database, read once
    and slowly (pages with a pause between them), as evidence for definitions."""
    import time

    from src.core.nwt_bible import BOOKS
    from src.database.db_factory import get_cosmos_client, get_database_name
    from src.utils.cosmos_retry import retry_throttled

    db = get_cosmos_client()[get_database_name()]

    def pages(col, query, proj, size):
        last = None
        while True:
            q = dict(query)
            if last is not None:
                q["_id"] = {"$gt": last}
            page = retry_throttled(lambda: list(col.find(q, proj).sort("_id", 1).limit(size)))
            if not page:
                return
            yield from page
            last = page[-1]["_id"]
            time.sleep(1.0)

    index = ds.SentenceIndex()
    for e in pages(db.dictionary_entries, {"$or": [{"type": "sentence"}, {"definition": "Scripture"}]},
                   {"chuukese_word": 1, "english_translation": 1}, 500):
        index.add(e.get("chuukese_word"), e.get("english_translation"), "dictionary sentence", "phrase")
    for e in pages(db.phrases, {}, {"chuukese_phrase": 1, "english_translation": 1}, 500):
        index.add(e.get("chuukese_phrase"), e.get("english_translation"), "dictionary example", "phrase")

    # Bible: English NWT is the common side; Chuukese NWT and Liebenzell pair with it by verse.
    projection = {"book": 1, "chapter": 1, "verses": 1}
    english = {}
    for d in pages(db.bible_chapters, {"lang": "en"}, projection, 40):
        english[(d["book"], d["chapter"])] = d.get("verses") or {}
    for lang, label in (("chk", "NWT"), ("chk_lm", "Liebenzell")):
        for d in pages(db.bible_chapters, {"lang": lang}, projection, 40):
            en_verses = english.get((d["book"], d["chapter"]), {})
            for v, text in (d.get("verses") or {}).items():
                ref = f"{BOOKS[d['book'] - 1]} {d['chapter']}:{v} {label}"
                index.add(text, en_verses.get(v, ""), ref, "verse")
    return index, len(index)


def main(src, dest):
    all_rows = json.load(open(src))
    rows = [r for r in all_rows if not ds.is_sentence_entry(r)]
    skipped = len(all_rows) - len(rows)
    index, n_sent = _load_sentence_index()
    print(f"{n_sent} sentences/verses indexed; {skipped} sentence entries left alone")
    items = [
        {
            "id": r["_id"],
            "chuukese": r["chuukese_word"],
            "gloss": r.get("english_translation") or "",
            "definition": r.get("definition") or "",
            "grammar": r.get("grammar") or "",
            "examples": _example_text(r.get("examples")),
            "sentences": index.find(r["chuukese_word"]),
            "verified": str(r.get("user_confirmed")) == "True" or r.get("confidence_level") == "verified",
        }
        for r in rows
    ]
    results = ds.standardize(items)
    out = ["# Definition style dry run", "", "Nothing here was saved to the database.", ""]
    out.append(f"{skipped} sentence/verse entries were left alone; they are used as evidence only.")
    flagged = 0
    for row, item, res in zip(rows, items, results):
        problems = ds.style_problems(res)
        flagged += bool(problems)
        pct = res["confidence_pct"]
        res = {**res, "chuukese": item["chuukese"], "grammar": item["grammar"]}
        out += [
            f"## {item['chuukese']}" + ("  (verified)" if item["verified"] else ""),
            "",
            "**Now**",
            f"- gloss: {item['gloss']}",
            f"- definition: {item['definition']}",
        ]
        if item["examples"]:
            out.append(f"- examples: {item['examples'][:200]}")
        out += ["", "**Proposed**", "", render(res, _wol_codes(row.get("examples")))]
        out += ["", f"**Confidence: {pct}% ({ds.confidence_label(pct)})**" + (f" — {res['note']}" if res["note"] else "")]
        out.append(f"_evidence: {len(item['sentences'])} sentence(s) found" + (f"; {res['evidence']}" if res["evidence"] else "") + "_")
        if res["dropped"]:
            out.append(f"_dropped: {'; '.join(res['dropped'])}_")
        for p in problems:
            out.append(f"**STYLE PROBLEM:** {p}")
        out.append("")
    pcts = [r["confidence_pct"] for r in results]
    out.insert(3, f"{len(results)} entries; {flagged} with a remaining style problem; "
               f"confidence high {sum(p >= 85 for p in pcts)}, medium {sum(50 <= p < 85 for p in pcts)}, low {sum(p < 50 for p in pcts)}.")
    open(dest, "w").write("\n".join(out))
    import csv

    with open(dest.rsplit(".", 1)[0] + ".csv", "w", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["id", "chuukese", "verified", "confidence_pct", "gloss_now", "definition_now",
                    "gloss_proposed", "form", "literal", "see", "definitions_proposed", "evidence", "note"])
        for row, item, res in zip(rows, items, results):
            w.writerow([item["id"], item["chuukese"], item["verified"], res["confidence_pct"], item["gloss"],
                        item["definition"], res["gloss"], res["form"], res["literal"], res["see"],
                        " | ".join(f"{i}. {x['definition']}" for i, x in enumerate(res["senses"], 1)),
                        res["evidence"], res["note"]])
    print(len(results), "entries;", flagged, "flagged ->", dest)


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2])
