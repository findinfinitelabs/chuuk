"""What a Chuukese word or phrase means, worked out from how wol.jw.org uses it.

The Watchtower Library page finds sentences containing a word and, for each,
the same sentence in the English edition. ``meaning_from_usage`` hands those
pairs to Claude and asks what the word means in them: each sense as a short
definition, the English words the published English used for it, and which of
the sentences show it. Claude is also shown our dictionary's entry so it can
say whether the usage agrees with it.

Only the sentences given are evidence. Nothing here reads wol.jw.org or the
database, and nothing is written anywhere.

Needs Anthropic credentials (``ANTHROPIC_API_KEY``); ``available()`` says
whether they are set.
"""

from __future__ import annotations

import os
from typing import Literal

from pydantic import BaseModel

MODEL = "claude-opus-5-5"
MAX_PAIRS = 16
MAX_SENSES = 4

SYSTEM = """You help English speakers who are learning Chuukese (the language of Chuuk, Micronesia) understand a word or phrase from how it is really used.

You are given a Chuukese word or phrase, numbered sentences from wol.jw.org that contain it, each with the published English of the same passage, and what our dictionary says about it (if anything).

Work out what the word or phrase means in these sentences.

Rules:
- The numbered sentences are your only evidence. Do not use anything you know about Chuukese from elsewhere, and do not guess a meaning the sentences do not show. The published English is the authority for meaning.
- In each pair, find the English word or words that stand for the Chuukese word. "renderings" lists them as they are written in the published English (lowercase unless a name), most frequent first, without repeats.
- Group the uses into senses. Most words have one or two; give a second sense only when the sentences really use the word differently, never just because the English wording varies. At most four.
- "definition" is a short plain-English definition of that sense, the way a learner's dictionary would write it: a few words to one line, no quote marks, no "/".
- "examples" are the numbers of the sentences that show that sense, clearest first. Every number must be one you were given.
- A pair marked "whole paragraph" has more English than the Chuukese sentence covers. Use it only when the matching part is plain.
- The word may appear with a suffix or prefix (a possessive or object ending, a reduplicated form). Treat those as the same word, and mention the forms you saw in "forms".
- Chuukese writes the same letters with accents (á, ó, ú) or umlauts (ä, ö, ü); they are the same word.
- "part_of_speech" is what the sentences show (noun, verb, adjective, adverb, particle, phrase...), or "" if they do not make it clear.
- "comparison" says how the usage relates to our dictionary's entry: "agrees" when the entry already says this; "adds" when the entry is right but the sentences show a sense or rendering it lacks; "differs" when the sentences use the word in a way the entry does not describe; "no_entry" when the dictionary has nothing for it or its entry has no English.
- "comparison_note" explains that in one plain sentence a translator can act on. Name the sense or rendering that is missing or different. Do not criticise the dictionary's wording.
- "confidence_pct" is a whole number 0-100: 85+ when several sentences agree; 50-84 when it rests on one or two; below 50 when the English could not be matched to the word. If you cannot tell what the word means from these sentences, return no senses, a low confidence_pct, and say why in "comparison_note"."""


class _Sense(BaseModel):
    definition: str
    renderings: list[str]
    examples: list[int]


class _Meaning(BaseModel):
    part_of_speech: str
    forms: list[str]
    senses: list[_Sense]
    comparison: Literal["agrees", "adds", "differs", "no_entry"]
    comparison_note: str
    confidence_pct: int


class Unavailable(RuntimeError):
    """No Anthropic credentials are configured."""


def available() -> bool:
    return bool(os.getenv("ANTHROPIC_API_KEY") or os.getenv("ANTHROPIC_AUTH_TOKEN"))


def usable_pairs(pairs: list[dict]) -> list[dict]:
    """The pairs worth sending: both sides present, lined-up sentences first."""
    kept = [
        {
            "chuukese": str(p.get("chuukese") or "").strip()[:1500],
            "english": str(p.get("english") or "").strip()[:2500],
            "scope": p.get("scope") if p.get("scope") in ("sentence", "paragraph", "verse") else "sentence",
            # The caller's own number for the sentence, when it sends one.
            "index": p["id"] if isinstance(p.get("id"), int) and not isinstance(p.get("id"), bool) else i,
        }
        for i, p in enumerate(pairs)
        if isinstance(p, dict)
    ]
    kept = [p for p in kept if p["chuukese"] and p["english"]]
    kept.sort(key=lambda p: p["scope"] == "paragraph")  # stable: paragraphs last
    return kept[:MAX_PAIRS]


def _dictionary_lines(dictionary: dict | None) -> list[str]:
    d = dictionary or {}
    lines = []
    entry = d.get("phrase") or d.get("entry")
    if entry and (entry.get("english") or entry.get("definition")):
        head = entry.get("variant_of") or entry.get("text")
        lines.append("Our dictionary's entry" + (f" (as {head})" if head else "") + ":")
        lines.append(f"  Translation: {entry.get('english') or '(none)'}")
        if entry.get("definition"):
            lines.append(f"  Definition: {entry['definition']}")
        if entry.get("grammar"):
            lines.append(f"  Part of speech: {entry['grammar']}")
    else:
        lines.append("Our dictionary: no entry with English for this.")
    words = [w for w in d.get("words") or [] if (w.get("entry") or {}).get("english")]
    if words:
        lines.append("Our dictionary, word by word:")
        lines.extend(f"  {w['word']} = {w['entry']['english']}" for w in words)
    return lines


def _prompt(word: str, pairs: list[dict], dictionary: dict | None) -> str:
    lines = [f"Chuukese word or phrase: {word}", ""]
    lines.extend(_dictionary_lines(dictionary))
    lines.append("")
    lines.append("Sentences from wol.jw.org:")
    for n, p in enumerate(pairs, 1):
        lines.append(f"{n}. Chuukese: {p['chuukese']}")
        label = "Published English (whole paragraph)" if p["scope"] == "paragraph" else "Published English"
        lines.append(f"   {label}: {p['english']}")
    return "\n".join(lines)


def _tidy(text: str) -> str:
    return " ".join((text or "").replace("“", "").replace("”", "").replace('"', "").split())


def _clean(parsed: _Meaning, pairs: list[dict], has_entry: bool) -> dict:
    senses = []
    for s in parsed.senses[:MAX_SENSES]:
        definition = _tidy(s.definition)
        if not definition:
            continue
        renderings: list[str] = []
        for r in s.renderings:
            r = _tidy(r)
            if r and r.lower() not in (x.lower() for x in renderings):
                renderings.append(r)
        examples: list[int] = []
        for n in s.examples:
            if 1 <= n <= len(pairs) and pairs[n - 1]["index"] not in examples:
                examples.append(pairs[n - 1]["index"])  # back to the caller's numbering
        senses.append({"definition": definition, "renderings": renderings[:8], "examples": examples})
    comparison = parsed.comparison
    if not has_entry:
        comparison = "no_entry"
    elif comparison == "no_entry":
        comparison = "adds"
    forms: list[str] = []
    for f in parsed.forms:
        f = _tidy(f)
        if f and f not in forms:
            forms.append(f)
    return {
        "part_of_speech": _tidy(parsed.part_of_speech),
        "forms": forms[:8],
        "senses": senses,
        "comparison": comparison,
        "comparison_note": _tidy(parsed.comparison_note),
        "confidence_pct": max(0, min(100, int(parsed.confidence_pct))),
        "sentences_read": len(pairs),
    }


def meaning_from_usage(word: str, pairs: list[dict], dictionary: dict | None = None) -> dict:
    """What ``word`` means in ``pairs``.

    Each pair is ``{"chuukese", "english", "scope", "id"?}``; ``dictionary`` is
    ``{"entry", "phrase", "words"}`` as the route builds it. Returns
    ``{"part_of_speech", "forms", "senses": [{"definition", "renderings",
    "examples"}], "comparison", "comparison_note", "confidence_pct",
    "sentences_read"}``; ``examples`` are the pairs' ``id`` (their position in
    ``pairs`` when they carry none).

    Raises ``ValueError`` when no pair has both languages or Claude gives no
    answer, ``Unavailable`` without credentials, and ``anthropic`` errors when
    the request fails.
    """
    word = (word or "").strip()
    sent = usable_pairs(pairs)
    if not word or not sent:
        raise ValueError("None of these sentences has an English equivalent, so the meaning cannot be read from them")
    if not available():
        raise Unavailable("ANTHROPIC_API_KEY is not set")
    import anthropic

    d = dictionary or {}
    entry = d.get("phrase") or d.get("entry") or {}
    has_entry = bool(entry.get("english") or entry.get("definition"))

    client = anthropic.Anthropic()
    response = client.messages.parse(
        model=MODEL,
        max_tokens=4000,
        system=SYSTEM,
        output_config={"effort": "low"},
        messages=[{"role": "user", "content": _prompt(word, sent, dictionary)}],
        output_format=_Meaning,
    )
    if response.stop_reason == "refusal" or response.parsed_output is None:
        raise ValueError("Claude returned no meaning")
    return _clean(response.parsed_output, sent, has_entry)
