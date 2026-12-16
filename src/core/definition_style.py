"""House style for dictionary definitions, and Claude drafts that follow it.

``standardize`` asks Claude to rewrite entries in the house style (a numbered
list of short definitions, a form line, plain "or" in place of "/", no quote
marks). It only ever returns proposals: nothing here writes to the database.

WOL addresses never go into a definition. ``url_to_code`` turns one into a short
code such as ``W1102011098``; WOL document ids are the same in every language, so
``code_to_urls`` can rebuild the Chuukese and English addresses from it.

Needs Anthropic credentials (``ANTHROPIC_API_KEY``).
"""

from __future__ import annotations

import os
import re

from pydantic import BaseModel

MODEL = "claude-opus-5-5"
BATCH = 25

_WOL_DOC = re.compile(r"wol\.jw\.org/[^\s'\",\]]*?/(\d{6,})(?:[#?][^\s'\",\]]*)?")
_PARAGRAPH = re.compile(r"[#?&](?:p|par)=?(\d+)")
_CODE = re.compile(r"\bW(\d{6,})(?:\.(\d+))?\b")


def url_to_code(url: str) -> str | None:
    """``https://wol.jw.org/chk/wol/d/r303/lp-te/1102011098`` -> ``W1102011098``."""
    m = _WOL_DOC.search(url or "")
    if not m:
        return None
    par = _PARAGRAPH.search(url)
    return f"W{m.group(1)}" + (f".{par.group(1)}" if par else "")


def codes_in(text: str) -> list[str]:
    """Every WOL address in ``text`` as a code, without repeats, in order."""
    seen: list[str] = []
    for m in re.finditer(r"https?://wol\.jw\.org[^\s'\",\]]+", text or ""):
        code = url_to_code(m.group(0))
        if code and code not in seen:
            seen.append(code)
    return seen


def strip_urls(text: str) -> str:
    return re.sub(r"https?://wol\.jw\.org[^\s'\",\]]+", "", text or "")


def code_to_urls(code: str) -> dict[str, str] | None:
    m = _CODE.fullmatch(code or "")
    if not m:
        return None
    doc = m.group(1)
    anchor = f"#p={m.group(2)}" if m.group(2) else ""
    return {
        "chk": f"https://wol.jw.org/chk/wol/d/r303/lp-te/{doc}{anchor}",
        "en": f"https://wol.jw.org/en/wol/d/r1/lp-e/{doc}{anchor}",
    }


SYSTEM = """You tidy the entries of a Chuukese-English dictionary so they all follow one house style, modelled on Merriam-Webster and Oxford. You are given the current data of each entry, and sometimes real Chuukese sentences (many from Bible study material and scripture) that use the word, with their English. Rewrite each entry so its definition is as clear and useful as a good dictionary's. You may make a thin or vague definition better, but only from what the entry and the sentences show: read how the word is used in the sentences and its English, and say what it means there. Never invent a meaning, a usage or an example that the data does not support.

HOUSE STYLE

Definitions (English):
- A short phrase or sentence that starts with a capital letter and ends with a full stop: "A tiny glowing particle thrown off by a fire."
- Verbs start with "To": "To move through the air by flying, as a bird or an aircraft does." Nouns start with "A", "An" or "The".
- Separate meanings are separate numbered senses, the core everyday meaning first. Related shades of one meaning stay in one sense. One sense is normal; use several only when the entry's data shows distinct meanings.
- A restriction goes inside the definition in plain words ("... as a bird or an aircraft does"), not as "for birds/airplanes".
- A gloss is the short list of English equivalents, separated by commas: "see, notice". A word's gloss is a list of translations, not a definition.

Characters:
- Never use "/" anywhere. Alternatives become "or" ("emotional or mental"); lists become commas. Possessives use "their" ("his/her" -> "their").
- Never use quotation marks of any kind (straight or curly, single or double). Use plain apostrophes (') only inside words such as "mother's".
- No arrows, no "Example:" prefixes, no page or line citations such as "(pg.1 #2)"; list anything you drop under "dropped".

Parts:
- "form": how the word is built, when the entry says so: "chiechi + -an (possessive, their)". Otherwise "".
- "literal": the word-for-word meaning when the entry gives one, as a plain English phrase with no quotes and no "literally" ("flowing water"). Otherwise "".
- "see": the base word to look up, when this entry is only a derived form (possessive, reduplicated, causative) of another word; otherwise "". A derived form gets one short sense and "see".
- "grammar_note": a bracketed-style note such as "transitive" or "intransitive" only when the entry already says so; otherwise "".
- "examples": keep only examples that are already in the entry, split into "chuukese" and "english". Never invent an example. Take away WOL addresses and any "Example:" prefix. If the entry's example has no English, leave "english" empty.
- No pronunciation.

RULES
- A better definition says what the word means and how it is used (who or what does it, what it applies to), in plain English a learner can follow, not just a synonym. Use the sentences as evidence; mention in "evidence" which sentence numbers you relied on.
- "confidence_pct" is a whole number 0-100 for how sure you are the proposed definition is right: 85+ when the entry and several sentences agree; 50-84 when it rests on one sentence or on the entry alone; below 50 when the data is thin or conflicts. "note" says why in one sentence.
- If the data is too thin to say more, keep the definition minimal and give a low confidence_pct.
- If you are unsure a gloss or sense is right, keep the original meaning, do not improve it, and say so in "note".
- Entries marked verified by a person are people's work: restyle them only, never change what they mean (you may still report confidence_pct).
- "gloss" is the entry's English translation cleaned the same way (no "/", no quotes, commas between equivalents).
- Return exactly one result per entry, in the same order, echoing "id"."""


class _Example(BaseModel):
    chuukese: str
    english: str


class _Sense(BaseModel):
    definition: str
    examples: list[_Example]


class _Result(BaseModel):
    id: str
    gloss: str
    grammar_note: str
    form: str
    literal: str
    see: str
    senses: list[_Sense]
    dropped: list[str]
    confidence_pct: int
    evidence: str
    note: str


class _Results(BaseModel):
    results: list[_Result]


class Unavailable(RuntimeError):
    pass


USAGE = {"calls": 0, "input_tokens": 0, "output_tokens": 0}


def available() -> bool:
    return bool(os.getenv("ANTHROPIC_API_KEY"))


def _prompt(items: list[dict]) -> str:
    lines = ["Rewrite these entries in the house style.\n"]
    for it in items:
        lines.append(f"### id: {it['id']}")
        lines.append(f"Chuukese: {it['chuukese']}")
        lines.append(f"Part of speech: {it.get('grammar') or '(none)'}")
        lines.append(f"Gloss (English translation): {it.get('gloss') or '(none)'}")
        lines.append(f"Definition now: {it.get('definition') or '(none)'}")
        if it.get("examples"):
            lines.append(f"Examples now: {it['examples']}")
        for n, (ck, en, label) in enumerate(it.get("sentences") or [], 1):
            lines.append(f"Sentence {n} ({label}): {ck}  =  {en}")
        if it.get("verified"):
            lines.append("Status: verified by a person")
        lines.append("")
    return "\n".join(lines)


def standardize(items: list[dict]) -> list[dict]:
    """One proposal per item, in order. Each item is ``{"id", "chuukese",
    "gloss", "definition", "grammar", "examples", "verified"}``."""
    if not items:
        return []
    if not available():
        raise Unavailable("ANTHROPIC_API_KEY is not set")
    import anthropic

    client = anthropic.Anthropic()
    out: list[dict] = []
    for start in range(0, len(items), BATCH):
        chunk = items[start : start + BATCH]
        results = _ask(client, chunk)
        out.extend(clean_result(r.model_dump()) for r in results)
    return out


def _ask(client, chunk: list[dict], tries: int = 5):
    """One request, retried with a growing pause when Anthropic is busy."""
    import time

    import anthropic

    for attempt in range(tries):
        try:
            response = client.messages.parse(
                model=MODEL,
                max_tokens=16000,
                system=SYSTEM,
                output_config={"effort": "medium"},
                messages=[{"role": "user", "content": _prompt(chunk)}],
                output_format=_Results,
            )
        except (anthropic.RateLimitError, anthropic.APIConnectionError, anthropic.InternalServerError) as exc:
            if attempt == tries - 1:
                raise
            time.sleep(min(60, 5 * 2**attempt))
            continue
        USAGE["calls"] += 1
        USAGE["input_tokens"] += getattr(response.usage, "input_tokens", 0) or 0
        USAGE["output_tokens"] += getattr(response.usage, "output_tokens", 0) or 0
        if response.stop_reason == "refusal" or response.parsed_output is None:
            raise ValueError("Claude returned no results")
        results = response.parsed_output.results
        if [r.id for r in results] != [c["id"] for c in chunk]:
            raise ValueError("Results do not line up with the entries sent")
        return results
    raise RuntimeError("unreachable")


def _tidy(text: str) -> str:
    text = (text or "").replace("’", "'").replace("‘", "'").replace("“", "").replace("”", "").replace('"', "")
    text = text.replace("/", " or ")
    return re.sub(r"\s+", " ", text).strip()


def clean_result(result: dict) -> dict:
    """Mechanical fixes Claude can miss: plain apostrophes, no slashes or quote
    marks, a capital letter and a full stop on every definition."""
    for key in ("gloss", "form", "literal", "grammar_note", "see"):
        result[key] = _tidy(result.get(key, ""))
    for sense in result.get("senses", []):
        d = _tidy(sense["definition"])
        if d:
            d = d[0].upper() + d[1:]
            if d[-1] not in ".!?":
                d += "."
        sense["definition"] = d
        for ex in sense.get("examples", []):
            ex["english"] = _tidy(ex["english"])
    result["confidence_pct"] = max(0, min(100, int(result.get("confidence_pct", 0))))
    return result


def render_definition(senses: list[dict]) -> str:
    """The text kept in an entry's ``definition``: the sentence itself for one
    sense, a numbered list for several."""
    defs = [s["definition"] for s in senses if s.get("definition")]
    if len(defs) <= 1:
        return defs[0] if defs else ""
    return "\n".join(f"{i}. {d}" for i, d in enumerate(defs, 1))


def style_problems(result: dict) -> list[str]:
    """What is still wrong with a proposal, so a review can flag it."""
    texts = [result.get("gloss", ""), result.get("form", ""), result.get("literal", "")]
    for s in result.get("senses", []):
        texts.append(s["definition"])
        for e in s.get("examples", []):
            texts.append(e["english"])
    found = []
    for t in texts:
        if "/" in t:
            found.append(f"slash in: {t}")
        if re.search(r"[\"“”„«»‘’]", t.replace("'", "")):
            found.append(f"quote mark in: {t}")
    for s in result.get("senses", []):
        d = s["definition"].strip()
        if d and (not d[0].isupper() or d[-1] not in ".!?"):
            found.append(f"not capital+full stop: {d}")
    return found


def confidence_label(pct: int) -> str:
    return "high" if pct >= 85 else "medium" if pct >= 50 else "low"


def fold(text: str) -> str:
    """Lower-case and strip accents; umlauts count the same as acute accents."""
    import unicodedata

    t = unicodedata.normalize("NFD", (text or "").lower())
    return "".join(c for c in t if not unicodedata.combining(c))


def is_sentence_entry(entry: dict) -> bool:
    """Sentences and verses are kept as translation evidence, not restyled."""
    word = entry.get("chuukese_word") or ""
    return (
        entry.get("type") == "sentence"
        or (entry.get("definition") or "").strip().lower() == "scripture"
        or len(word.split()) >= 5
    )


class SentenceIndex:
    """Finds the sentences and Bible verses that contain a word, ignoring accents.

    Each row is a Chuukese text, its English, a label that says where it comes
    from, and a kind ("phrase" or "verse")."""

    def __init__(self):
        self.rows: list[tuple[str, str, str, str, str]] = []

    def add(self, chuukese: str, english: str, label: str, kind: str) -> None:
        if chuukese and english:
            hay = " " + re.sub(r"[^\w]+", " ", fold(chuukese)) + " "
            self.rows.append((chuukese, english, label, kind, hay))

    def __len__(self) -> int:
        return len(self.rows)

    def find(self, word: str, phrases: int = 3, verses: int = 3) -> list[tuple[str, str, str]]:
        needle = " " + re.sub(r"[^\w]+", " ", fold(word)).strip() + " "
        found: dict[str, list] = {"phrase": [], "verse": []}
        for ck, en, label, kind, hay in self.rows:
            if needle in hay:
                found[kind].append((ck, en, label))
        for lst in found.values():
            lst.sort(key=lambda h: len(h[0]))
        return found["phrase"][:phrases] + found["verse"][:verses]
