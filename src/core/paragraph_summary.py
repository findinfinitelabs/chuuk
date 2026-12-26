"""One-sentence summaries of an article's paragraphs.

Article Analysis folds each study question and its paragraphs away; what is
left on screen is the question and a short statement of what each paragraph
says. ``summarize`` asks Claude for those statements: one sentence a
paragraph, two at the most, reporting what the paragraph says and nothing
more.

Needs Anthropic credentials (``ANTHROPIC_API_KEY``).
"""

import os

from pydantic import BaseModel

MODEL = "claude-opus-5-5"
MAX_PARAGRAPHS = 12
MAX_CHARS = 6000

SYSTEM = """You summarize paragraphs of Bible study articles for people who are learning Chuukese (the language of Chuuk, Micronesia) and study these articles in Chuukese and English.

For each numbered paragraph you are given its Chuukese text and, when there is one, the published English of the same paragraph. Write a summary of each paragraph in English.

Rules:
- One sentence of about 30 words or fewer, giving the paragraph's main point. Leave out examples, supporting details and lists; name at most one of them when the point cannot be understood without it.
- A second short sentence is allowed only when the paragraph makes two separate main points. Most paragraphs need one sentence. Never more than two.
- Report what the paragraph says. Do not interpret it, apply it, evaluate it, or add anything the paragraph does not say, and do not answer the study question on its behalf beyond what the paragraph states.
- The summary is of the whole paragraph: the point it arrives at, not only how it begins.
- Keep the paragraph's own terms and names (Jehovah, the names of people and places) as the published English writes them. When there is no published English, summarize from the Chuukese.
- State the point directly. Do not begin with "This paragraph", "The paragraph says", "The writer" or the like.
- Leave out the paragraph number, scripture citations in parentheses, and footnote markers. A scripture the paragraph discusses may be named in the sentence.
- Plain words and short sentences.

Return exactly one summary per numbered paragraph, in the same order."""


class Unavailable(RuntimeError):
    """No Anthropic credentials are set."""


class _Summaries(BaseModel):
    summaries: list[str]


def available() -> bool:
    return bool(os.getenv("ANTHROPIC_API_KEY") or os.getenv("ANTHROPIC_AUTH_TOKEN"))


def _prompt(items: list[dict]) -> str:
    parts = []
    for n, item in enumerate(items, 1):
        lines = [f"{n}. Chuukese: {item['chuukese']}"]
        if item.get("english"):
            lines.append(f"   Published English: {item['english']}")
        parts.append("\n".join(lines))
    return "\n\n".join(parts)


def _tidy(text: str) -> str:
    return " ".join(str(text or "").split())


def summarize(items: list[dict]) -> list[str]:
    """One summary per item, in order. Each item is ``{"chuukese": str,
    "english": str | None}``. Raises ``Unavailable`` without credentials and
    ``anthropic`` errors when the request fails; a reply that does not line up
    with the items one to one, or leaves one empty, raises ``ValueError``."""
    if not items:
        return []
    if not available():
        raise Unavailable("ANTHROPIC_API_KEY is not set")
    import anthropic

    client = anthropic.Anthropic()
    response = client.messages.parse(
        model=MODEL,
        max_tokens=4000,
        system=SYSTEM,
        output_config={"effort": "low"},
        messages=[{"role": "user", "content": _prompt(items)}],
        output_format=_Summaries,
    )
    if response.stop_reason == "refusal" or response.parsed_output is None:
        raise ValueError("Claude returned no summaries")
    summaries = [_tidy(s) for s in response.parsed_output.summaries]
    if len(summaries) != len(items):
        raise ValueError(f"Expected {len(items)} summaries, got {len(summaries)}")
    if not all(summaries):
        raise ValueError("Claude left a summary empty")
    return summaries
