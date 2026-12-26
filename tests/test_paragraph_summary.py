"""paragraph_summary: the prompt it builds and how it checks Claude's reply."""

import types

import pytest

from src.core import paragraph_summary

ITEMS = [
    {"chuukese": "1 Jiowa a tongei néún kewe aramas.", "english": "1 Jehovah loves his people."},
    {"chuukese": "2 Sipwe lúkú i.", "english": ""},
]


def _fake_client(monkeypatch, summaries, stop_reason="end_turn"):
    import anthropic

    calls = {}

    def parse(**kwargs):
        calls.update(kwargs)
        parsed = None if summaries is None else types.SimpleNamespace(summaries=summaries)
        return types.SimpleNamespace(stop_reason=stop_reason, parsed_output=parsed)

    client = types.SimpleNamespace(messages=types.SimpleNamespace(parse=parse))
    monkeypatch.setattr(anthropic, "Anthropic", lambda: client)
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test")
    return calls


def test_prompt_numbers_paragraphs_and_gives_english_only_when_there_is_some():
    prompt = paragraph_summary._prompt(ITEMS)
    assert "1. Chuukese: 1 Jiowa a tongei néún kewe aramas." in prompt
    assert "Published English: 1 Jehovah loves his people." in prompt
    assert "2. Chuukese: 2 Sipwe lúkú i." in prompt
    assert prompt.count("Published English") == 1


def test_instructions_ask_for_a_report_not_an_interpretation():
    assert "Do not interpret" in paragraph_summary.SYSTEM
    assert "Never more than two" in paragraph_summary.SYSTEM


def test_one_tidy_summary_per_paragraph(monkeypatch):
    calls = _fake_client(monkeypatch, ["  Jehovah loves\n his people. ", "We should trust him."])
    assert paragraph_summary.summarize(ITEMS) == ["Jehovah loves his people.", "We should trust him."]
    assert calls["model"] == paragraph_summary.MODEL
    assert calls["system"] == paragraph_summary.SYSTEM


def test_nothing_to_summarize_asks_nothing(monkeypatch):
    calls = _fake_client(monkeypatch, [])
    assert paragraph_summary.summarize([]) == []
    assert calls == {}


def test_no_credentials(monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.delenv("ANTHROPIC_AUTH_TOKEN", raising=False)
    with pytest.raises(paragraph_summary.Unavailable):
        paragraph_summary.summarize(ITEMS)


@pytest.mark.parametrize("summaries", [["only one"], ["one", ""], None])
def test_a_reply_that_does_not_line_up_is_refused(monkeypatch, summaries):
    _fake_client(monkeypatch, summaries)
    with pytest.raises(ValueError):
        paragraph_summary.summarize(ITEMS)


def test_a_refusal_is_refused(monkeypatch):
    _fake_client(monkeypatch, ["a", "b"], stop_reason="refusal")
    with pytest.raises(ValueError):
        paragraph_summary.summarize(ITEMS)
