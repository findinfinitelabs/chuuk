"""literal_sense: the prompt it builds and how it checks Claude's reply."""

import types

import pytest

from src.core import literal_sense

ITEMS = [
    {"chuukese": "Ewe Paipel a osuni.", "glosses": [["Ewe", "the"], ["osuni", ""]], "english": "The Bible foretold."},
    {"chuukese": "Aramas resap sile kilisou.", "glosses": [["Aramas", "people"]], "english": ""},
]


def _fake_client(monkeypatch, sentences, stop_reason="end_turn"):
    import anthropic

    calls = {}

    def parse(**kwargs):
        calls.update(kwargs)
        parsed = None if sentences is None else types.SimpleNamespace(sentences=sentences)
        return types.SimpleNamespace(stop_reason=stop_reason, parsed_output=parsed)

    client = types.SimpleNamespace(messages=types.SimpleNamespace(parse=parse))
    monkeypatch.setattr(anthropic, "Anthropic", lambda: client)
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test")
    return calls


def test_prompt_numbers_sentences_and_marks_missing_glosses():
    prompt = literal_sense._prompt(ITEMS)
    assert "1. Chuukese: Ewe Paipel a osuni." in prompt
    assert "Ewe = the · osuni = ?" in prompt
    assert "Published English: The Bible foretold." in prompt
    assert prompt.count("Published English") == 1  # none for the sentence without English


def test_returns_one_sentence_per_item(monkeypatch):
    calls = _fake_client(monkeypatch, [" The Bible foretells. ", "People will not know thanks."])
    assert literal_sense.literal_sentences(ITEMS) == ["The Bible foretells.", "People will not know thanks."]
    assert calls["model"] == literal_sense.MODEL


def test_mismatched_reply_is_an_error(monkeypatch):
    _fake_client(monkeypatch, ["Only one."])
    with pytest.raises(ValueError):
        literal_sense.literal_sentences(ITEMS)


def test_refusal_is_an_error(monkeypatch):
    _fake_client(monkeypatch, None, stop_reason="refusal")
    with pytest.raises(ValueError):
        literal_sense.literal_sentences(ITEMS)


def test_without_credentials(monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.delenv("ANTHROPIC_AUTH_TOKEN", raising=False)
    assert literal_sense.literal_sentences([]) == []
    with pytest.raises(literal_sense.Unavailable):
        literal_sense.literal_sentences(ITEMS)


def test_prompt_includes_the_transliteration():
    prompt = literal_sense._prompt([{"chuukese": "A kilisou.", "glosses": [], "transliteration": "he thank", "english": ""}])
    assert "Transliteration (what the learner sees): he thank" in prompt
