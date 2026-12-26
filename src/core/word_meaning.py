"""What a Chuukese word or phrase means, worked out from how wol.jw.org uses it.

The Watchtower Library page finds sentences containing a word and, for each,
the same sentence in the English edition. ``meaning_from_usage`` hands those
pairs to Claude and asks how the translators handle the word: for every
sentence, which English stands for it and what construction it sits in; the
senses that come out of that; and the patterns that repeat (a construction, the
English it is given, how the Chuukese is put together and why the English reads
as it does). The counting is done here, not by Claude: how often each rendering
and pattern occurs and in how many different articles, which is what shows
whether the translators are consistent. Claude is also shown our dictionary's
entry so it can say whether the usage agrees with it.

Only the sentences given are evidence. Nothing here reads wol.jw.org or the
database, and nothing is written anywhere.

Needs Anthropic credentials (``ANTHROPIC_API_KEY``); ``available()`` says
whether they are set.
"""

from __future__ import annotations

import os
from collections import Counter
from typing import Literal

from pydantic import BaseModel

MODEL = "claude-opus-5-5"
MAX_PAIRS = 16
MAX_SENSES = 4
MAX_PATTERNS = 6
VERSION = 3  # of the answer's shape; saved answers of another version are asked again

SYSTEM = """You help English speakers who are learning Chuukese (the language of Chuuk, Micronesia) understand a word or phrase from how the translators of wol.jw.org really use it.

The Chuukese publications are translated from English. You are given a Chuukese word or phrase and numbered sentences that contain it. Each has the published English of the same passage (the source the translators worked from), often a word-by-word gloss from our dictionary so you can see how the Chuukese sentence is put together ("?" where the dictionary has no entry; a gloss can be wrong for the context), sometimes the whole English paragraph for context, and the article it is from. You are also told what our dictionary says about the word.

Your job is to find the patterns in how the translators use this word: which English it stands for, in which constructions, and why.

Evidence:
- The numbered sentences are your only evidence. Do not use anything you know about Chuukese from elsewhere, and do not guess what the sentences do not show. The published English is the authority for meaning. The word-by-word gloss is a reading aid, never evidence of meaning by itself.
- A pair marked "whole paragraph" has more English than the Chuukese sentence covers. Use it only when the matching part is plain.
- The word may carry a suffix or prefix (a possessive or object ending, a reduplicated form). Treat those as the same word and list the forms you saw in "forms". Chuukese writes the same letters with accents (á, ó, ú) or umlauts (ä, ö, ü); they are the same word.

"uses": one entry for every sentence in which you can tell what the word is doing.
- "sentence" is its number. "sense" is the number of the sense it shows (1 for the first in "senses").
- "rendering" is the English that stands for the Chuukese word itself in the published English, not for the whole construction around it: where "pwáári kirekiréch" answers "showed kindness", the rendering of kirekiréch is "kindness" (the construction and its English go in "patterns"). Write it in its dictionary form so the same wording counts as the same: "kindness" not "kindnesses", "love" not "loved" or "loving", lowercase unless a name. Keep different English words apart ("kind" and "kindness" are two renderings). Leave it "" when the English expresses the idea without a word for it.
- "construction" is the Chuukese words the word is working with in that sentence, copied from the sentence, when they belong together: a verb with its directional or preposition ("kirekiréch ngeni"), a noun with its possessive or modifier, a fixed expression. Write the same construction the same way every time so they can be counted. Leave it "" when the word stands alone.

"senses": the meanings the uses fall into. Most words have one or two; give another only when the sentences really use the word differently, never just because the English wording varies. At most four. "definition" is a short plain-English definition the way a learner's dictionary would write it: a few words to one line, no quote marks, no "/".

"patterns": what repeats in how the translators handle the word. This is the most useful part, so look for it carefully.
- A pattern is a construction (or the bare word in a certain role) that the translators use for a certain English expression. "chuukese" is the construction as written, with … for a slot ("kirekiréch ngeni …"); "english" is the English it answers to ("treat … kindly").
- "structure" says in one plain sentence how the Chuukese is put together: what each part contributes, in the order Chuukese says it.
- "reason" says in one plain sentence why the English reads as it does and the translators chose this: what in the English called for this construction, or why Chuukese needs to say it this way. Say only what the sentences show; if you cannot tell why, say what the sentences do show.
- Each pattern is also written up as a dictionary entry, so a translator can add it to our dictionary as it stands:
  - "headword" is the construction as a dictionary would list it: its fixed Chuukese words only, in order, with no … and no brackets ("kirekiréch ngeni", "fán kirekiréch"). One to five words, spelled as in the sentences.
  - "gloss" is its English translation: one to three short equivalents separated by commas ("treat kindly, be kind to"), no "/", no quote marks.
  - "definition" is one plain line that defines the headword the way a learner's dictionary would ("To treat someone kindly or well; ngeni marks the person treated."). It must stand by itself, without the sentences.
  - "part_of_speech" is what the headword works as: noun, verb, adjective, adverb, or phrase.
  - If the sentences do not show enough to define it, leave "definition" empty rather than guess.
- "examples" are the numbers of the sentences that show the pattern. A pattern needs at least two sentences, unless the word has fewer than four sentences in all. At most six patterns, strongest first.
- Also report as a pattern when one English word is answered by different Chuukese constructions, or one construction by different English, if the sentences show what decides it.

"comparison" says how the usage relates to our dictionary's entry: "agrees" when the entry already says this; "adds" when the entry is right but the sentences show a sense, rendering or construction it lacks; "differs" when the sentences use the word in a way the entry does not describe; "no_entry" when the dictionary has nothing for it or its entry has no English. "comparison_note" explains that in one plain sentence a translator can act on, naming what is missing or different. Do not criticise the dictionary's wording.

"part_of_speech" is what the sentences show (noun, verb, adjective, adverb, particle, phrase...), or "" if they do not make it clear.

"confidence_pct" is a whole number 0-100: 85+ when several sentences agree; 50-84 when it rests on one or two; below 50 when the English could not be matched to the word. If you cannot tell what the word means from these sentences, return no senses, uses or patterns, a low confidence_pct, and say why in "comparison_note"."""


class _Sense(BaseModel):
    definition: str


class _Use(BaseModel):
    sentence: int
    sense: int
    rendering: str
    construction: str


class _Pattern(BaseModel):
    chuukese: str
    english: str
    structure: str
    reason: str
    headword: str
    gloss: str
    definition: str
    part_of_speech: str
    examples: list[int]


class _Meaning(BaseModel):
    part_of_speech: str
    forms: list[str]
    senses: list[_Sense]
    uses: list[_Use]
    patterns: list[_Pattern]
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
            "paragraph": str(p.get("paragraph") or "").strip()[:2500],
            "title": str(p.get("title") or "").strip()[:200],
            # What tells one article from another, for counting how widely a
            # rendering is used; a sentence with neither counts as its own.
            "article": str(p.get("article") or p.get("title") or "").strip() or f"#{i}",
            "glosses": [
                (str(g[0]), str(g[1] or ""))
                for g in (p.get("glosses") or [])[:120]
                if isinstance(g, (list, tuple)) and len(g) == 2
            ],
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
        if p["glosses"]:
            lines.append("   Word by word: " + " | ".join(f"{w} = {e or '?'}" for w, e in p["glosses"]))
        label = "Published English (whole paragraph)" if p["scope"] == "paragraph" else "Published English"
        lines.append(f"   {label}: {p['english']}")
        if p["paragraph"] and p["scope"] == "sentence" and p["paragraph"] != p["english"]:
            lines.append(f"   English paragraph it is from: {p['paragraph']}")
        if p["title"]:
            lines.append(f"   Article: {p['title']}")
    return "\n".join(lines)


def _headword(text: str) -> str:
    """A construction as a dictionary lists it: no slots, brackets or stray marks."""
    text = _tidy(text).replace("…", " ").replace("...", " ")
    return " ".join("".join(c for c in text if c.isalnum() or c in " -'’").split())


def _tidy(text: str) -> str:
    return " ".join((text or "").replace("“", "").replace("”", "").replace('"', "").split())


def _tally(texts: list[tuple[str, str]]) -> list[dict]:
    """``(text, article)`` pairs counted by text, case and spacing aside: most
    frequent first, each with the number of sentences and of articles."""
    spelling: dict[str, str] = {}
    count: Counter = Counter()
    articles: dict[str, set] = {}
    for text, article in texts:
        key = text.lower()
        spelling.setdefault(key, text)
        count[key] += 1
        articles.setdefault(key, set()).add(article)
    return [{"english": spelling[k], "count": n, "articles": len(articles[k])} for k, n in count.most_common()]


def _entry(p: _Pattern) -> dict | None:
    """The pattern written up as a dictionary entry, or None when it has no
    definition or its headword is not one to five words."""
    headword, gloss, definition = _headword(p.headword), _tidy(p.gloss).replace("/", ", "), _tidy(p.definition)
    if not gloss or not definition or not 1 <= len(headword.split()) <= 5:
        return None
    return {"headword": headword, "gloss": gloss, "definition": definition, "grammar": _tidy(p.part_of_speech).lower()}


def _clean(parsed: _Meaning, pairs: list[dict], has_entry: bool) -> dict:
    definitions = [_tidy(s.definition) for s in parsed.senses[:MAX_SENSES]]

    # One use per sentence, and only of a sentence and sense that exist.
    uses: dict[int, dict] = {}
    for u in parsed.uses:
        if 1 <= u.sentence <= len(pairs) and 1 <= u.sense <= len(definitions) and definitions[u.sense - 1]:
            uses.setdefault(
                u.sentence, {"sense": u.sense, "rendering": _tidy(u.rendering), "construction": _tidy(u.construction)}
            )

    senses = []
    for number, definition in enumerate(definitions, 1):
        mine = [(n, u) for n, u in uses.items() if u["sense"] == number]
        if not mine:  # a sense no sentence shows is a guess
            continue
        senses.append(
            {
                "definition": definition,
                "renderings": _tally([(u["rendering"], pairs[n - 1]["article"]) for n, u in mine if u["rendering"]])[:8],
                "examples": [pairs[n - 1]["index"] for n, _ in mine],  # back to the caller's numbering
                "count": len(mine),
                "articles": len({pairs[n - 1]["article"] for n, _ in mine}),
            }
        )

    patterns = []
    for p in parsed.patterns:
        numbers = list(dict.fromkeys(n for n in p.examples if 1 <= n <= len(pairs)))
        chuukese, english = _tidy(p.chuukese), _tidy(p.english)
        if not numbers or not chuukese or not english:
            continue
        patterns.append(
            {
                "chuukese": chuukese,
                "english": english,
                "structure": _tidy(p.structure),
                "reason": _tidy(p.reason),
                # The pattern as a dictionary entry, for adding it to ours.
                "entry": _entry(p),
                "examples": [pairs[n - 1]["index"] for n in numbers],
                "count": len(numbers),
                "articles": len({pairs[n - 1]["article"] for n in numbers}),
            }
        )
    patterns.sort(key=lambda p: -p["count"])  # stable: Claude's order within a count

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
        "version": VERSION,
        "part_of_speech": _tidy(parsed.part_of_speech),
        "forms": forms[:8],
        "senses": senses,
        "patterns": patterns[:MAX_PATTERNS],
        # Across every sense: how steadily one English word answers the Chuukese.
        "renderings": _tally([(u["rendering"], pairs[n - 1]["article"]) for n, u in uses.items() if u["rendering"]])[:10],
        "sentences_used": len(uses),
        "comparison": comparison,
        "comparison_note": _tidy(parsed.comparison_note),
        "confidence_pct": max(0, min(100, int(parsed.confidence_pct))),
        "sentences_read": len(pairs),
        "articles_read": len({p["article"] for p in pairs}),
    }


def meaning_from_usage(word: str, pairs: list[dict], dictionary: dict | None = None) -> dict:
    """What ``word`` means in ``pairs``.

    Each pair is ``{"chuukese", "english", "scope"}`` and may carry ``id``,
    ``article`` (what identifies its article), ``title``, ``paragraph`` (the
    English paragraph) and ``glosses`` (``[[word, english], ...]``);
    ``dictionary`` is ``{"entry", "phrase", "words"}`` as the route builds it.

    Returns ``{"version", "part_of_speech", "forms", "senses": [{"definition",
    "renderings", "examples", "count", "articles"}], "patterns": [{"chuukese",
    "english", "structure", "reason", "entry", "examples", "count", "articles"}]
    (``entry`` is the pattern as a dictionary entry, ``{"headword", "gloss",
    "definition", "grammar"}``, or None when it could not be defined),
    "renderings", "sentences_used", "comparison", "comparison_note",
    "confidence_pct", "sentences_read", "articles_read"}``. Every ``renderings``
    is ``[{"english", "count", "articles"}]``, most frequent first; ``examples``
    are the pairs' ``id`` (their position in ``pairs`` when they carry none).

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
        max_tokens=8000,
        system=SYSTEM,
        output_config={"effort": "low"},
        messages=[{"role": "user", "content": _prompt(word, sent, dictionary)}],
        output_format=_Meaning,
    )
    if response.stop_reason == "refusal" or response.parsed_output is None:
        raise ValueError("Claude returned no meaning")
    return _clean(response.parsed_output, sent, has_entry)
