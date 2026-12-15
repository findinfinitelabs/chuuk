"""Readable literal English for Chuukese sentences.

A word-by-word gloss shows what each Chuukese word means but reads as a string
of words; the published English reads well but hides how Chuukese says it.
``literal_sentences`` asks Claude for the sentence in between: one English
sentence that stays as close to the Chuukese wording as it can while still
making sense, so a learner sees how the language describes things.

Needs Anthropic credentials (``ANTHROPIC_API_KEY``); ``available()`` says
whether they are set.
"""

import os

from pydantic import BaseModel

MODEL = "claude-opus-5-5"
MAX_SENTENCES = 40

SYSTEM = """You help English speakers who are learning Chuukese (the language of Chuuk, Micronesia) read Chuukese sentences from Bible study articles.

For each numbered sentence you are given:
- the Chuukese sentence,
- a word-by-word gloss from a dictionary ("?" where the dictionary has no entry; a gloss can be wrong for this context, since a word may have several meanings),
- the transliteration: those glosses joined into one line, in Chuukese order, which the learner sees directly above your sentence,
- sometimes the published English of the same sentence.

Write one English sentence for each that is a close-to-Chuukese literal rendering: it keeps what the Chuukese actually says, in the Chuukese order of ideas and with the Chuukese way of describing things, but is a real sentence a reader can understand, not a list of words.

What this means in practice:
- Stay closer to the Chuukese than to natural English. Where Chuukese describes something differently from English, keep the Chuukese description: "ránin lesópwólóón" is "the days of the end", not "the last days"; "resap sile kilisou" is "will not know thanks", not "would be unthankful".
- Add only the small words English grammar needs (articles, "is", "of", tense). Drop Chuukese particles that have no English equivalent, such as the subject marker repeated after a noun, when keeping them would make the sentence unreadable.
- The published English is there so you understand the meaning and choose the right sense of each word. Do not copy its phrasing; where it paraphrases, follow the Chuukese instead.
- Your sentence is read right under the transliteration, so hold to its words and phrases wherever they make sense: if it says "days of the end", your sentence says "days of the end". Change a gloss only when it is plainly wrong for this sentence, and add only the small words that turn the line into a sentence.
- Where the dictionary gloss is missing or does not fit, work the word out from the sentence and the published English.
- Leave out scripture citations such as "(2 Tim. 3:2)", leading paragraph or question numbers, and footnote markers. Keep question markers like "(a)" and "(b)".
- Do not add explanations, notes, alternatives or surrounding parentheses.

For each sentence also say which English words each numbered Chuukese word became, so the learner can see where it went:
- "links" has an entry per Chuukese word that has an English counterpart: its number from the Words list, "literal" the word or short phrase of YOUR sentence that carries it, and "wol" the word or short phrase of the Published English that carries it.
- Copy "literal" and "wol" exactly as they are written in those sentences, one word or a short run of consecutive words; leave one empty ("") if that sentence has nothing for it.
- Many words have no word-for-word equivalent, only a counterpart in meaning: pwal "also" may be "Furthermore" in the published English; a marker such as "a" may be only the tense of a verb. Link those to the nearest equivalent. Skip a word only when nothing in a sentence corresponds to it.
- A Chuukese word may be linked once; do not link the same English word to two Chuukese words.

Return exactly one entry per numbered input, in the same order."""


class _Link(BaseModel):
    word: int
    literal: str
    wol: str


class _Reading(BaseModel):
    sentence: str
    links: list[_Link]


class _Readings(BaseModel):
    readings: list[_Reading]


class Unavailable(RuntimeError):
    """No Anthropic credentials are configured."""


def available() -> bool:
    return bool(os.getenv("ANTHROPIC_API_KEY") or os.getenv("ANTHROPIC_AUTH_TOKEN"))


def _prompt(items: list[dict]) -> str:
    blocks = []
    for n, item in enumerate(items, 1):
        words = "\n".join(
            f"      {i}. {word} = {english or '?'}" for i, (word, english) in enumerate(item.get("glosses") or [], 1)
        )
        lines = [f"{n}. Chuukese: {item['chuukese']}", f"   Words:\n{words or '      ?'}"]
        if item.get("transliteration"):
            lines.append(f"   Transliteration (what the learner sees): {item['transliteration']}")
        if item.get("english"):
            lines.append(f"   Published English: {item['english']}")
        blocks.append("\n".join(lines))
    return "\n\n".join(blocks)


def _clean_links(links, count: int) -> list[dict]:
    out = []
    for link in links:
        if 1 <= link.word <= count and (link.literal.strip() or link.wol.strip()):
            out.append({"word": link.word, "literal": link.literal.strip(), "wol": link.wol.strip()})
    return out


def literal_readings(items: list[dict]) -> list[dict]:
    """One reading per item, in order: ``{"sentence": str, "links": [{"word",
    "literal", "wol"}]}``. ``links`` say which words of the sentence and of the
    published English each numbered Chuukese word became.

    Each item is ``{"chuukese": str, "glosses": [[word, english], ...],
    "transliteration": str, "english": str | None}``. Raises ``Unavailable``
    without credentials and ``anthropic`` errors when the request fails; a reply
    that does not line up with the items one to one raises ``ValueError``.
    """
    if not items:
        return []
    if not available():
        raise Unavailable("ANTHROPIC_API_KEY is not set")
    import anthropic

    client = anthropic.Anthropic()
    response = client.messages.parse(
        model=MODEL,
        max_tokens=16000,
        system=SYSTEM,
        output_config={"effort": "medium"},
        messages=[{"role": "user", "content": _prompt(items)}],
        output_format=_Readings,
    )
    if response.stop_reason == "refusal" or response.parsed_output is None:
        raise ValueError("Claude returned no sentences")
    readings = response.parsed_output.readings
    if len(readings) != len(items):
        raise ValueError(f"Expected {len(items)} sentences, got {len(readings)}")
    return [
        {"sentence": r.sentence.strip(), "links": _clean_links(r.links, len(item.get("glosses") or []))}
        for r, item in zip(readings, items)
    ]


def literal_sentences(items: list[dict]) -> list[str]:
    """Just the sentences of ``literal_readings``."""
    return [r["sentence"] for r in literal_readings(items)]
