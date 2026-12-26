"""word_meaning: the prompt it builds and how it checks Claude's reply."""

import types

import pytest

from src.core import word_meaning

PAIRS = [
    {"id": 4, "chuukese": "Jiowa a tongei aramas.", "english": "Jehovah loves people.", "scope": "sentence"},
    {"id": 7, "chuukese": "Sipwe tongei chón oruch.", "english": "A long paragraph. We should love our neighbor.", "scope": "paragraph"},
    {"id": 9, "chuukese": "Kot a tongei fénúfan.", "english": "", "scope": "sentence"},
    {"id": 11, "chuukese": "Ka tongei Jiowa?", "english": "Do you love Jehovah?", "scope": "verse"},
]
ENTRY = {"entry": {"english": "love", "definition": "to love someone", "grammar": "verb"}, "phrase": None, "words": []}


def _parsed(senses, comparison="agrees", confidence=90, forms=("tongei",)):
    return types.SimpleNamespace(
        part_of_speech=" verb ",
        forms=list(forms),
        senses=[types.SimpleNamespace(definition=d, renderings=list(r), examples=list(e)) for d, r, e in senses],
        comparison=comparison,
        comparison_note=' The entry says "love". ',
        confidence_pct=confidence,
    )


def _fake_client(monkeypatch, parsed, stop_reason="end_turn"):
    import anthropic

    calls = {}

    def parse(**kwargs):
        calls.update(kwargs)
        return types.SimpleNamespace(stop_reason=stop_reason, parsed_output=parsed)

    client = types.SimpleNamespace(messages=types.SimpleNamespace(parse=parse))
    monkeypatch.setattr(anthropic, "Anthropic", lambda: client)
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test")
    return calls


def test_pairs_without_english_are_dropped_and_paragraphs_go_last():
    sent = word_meaning.usable_pairs(PAIRS)
    assert [p["index"] for p in sent] == [4, 11, 7]


def test_prompt_shows_the_dictionary_and_marks_paragraphs():
    prompt = word_meaning._prompt("tongei", word_meaning.usable_pairs(PAIRS), ENTRY)
    assert "Chuukese word or phrase: tongei" in prompt
    assert "Translation: love" in prompt and "Definition: to love someone" in prompt
    assert "1. Chuukese: Jiowa a tongei aramas." in prompt
    assert "3. Chuukese: Sipwe tongei chón oruch." in prompt
    assert prompt.count("(whole paragraph)") == 1
    assert "no entry" in word_meaning._prompt("tongei", word_meaning.usable_pairs(PAIRS), None)


def test_examples_come_back_as_the_callers_ids(monkeypatch):
    calls = _fake_client(monkeypatch, _parsed([(' to "love" someone ', ["love", "Love", "loves"], [2, 1, 9, 2])]))
    out = word_meaning.meaning_from_usage("tongei", PAIRS, ENTRY)
    assert calls["model"] == word_meaning.MODEL
    assert out["senses"] == [{"definition": "to love someone", "renderings": ["love", "loves"], "examples": [11, 4]}]
    assert out["part_of_speech"] == "verb" and out["comparison"] == "agrees"
    assert out["comparison_note"] == "The entry says love."
    assert out["sentences_read"] == 3


def test_comparison_follows_whether_we_hold_an_entry(monkeypatch):
    _fake_client(monkeypatch, _parsed([("to love", ["love"], [1])], comparison="agrees"))
    assert word_meaning.meaning_from_usage("tongei", PAIRS, None)["comparison"] == "no_entry"
    _fake_client(monkeypatch, _parsed([("to love", ["love"], [1])], comparison="no_entry"))
    assert word_meaning.meaning_from_usage("tongei", PAIRS, ENTRY)["comparison"] == "adds"


def test_nothing_to_read_is_an_error(monkeypatch):
    _fake_client(monkeypatch, _parsed([]))
    with pytest.raises(ValueError):
        word_meaning.meaning_from_usage("tongei", [PAIRS[2]], ENTRY)


def test_refusal_is_an_error(monkeypatch):
    _fake_client(monkeypatch, None, stop_reason="refusal")
    with pytest.raises(ValueError):
        word_meaning.meaning_from_usage("tongei", PAIRS, ENTRY)


def test_without_credentials(monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.delenv("ANTHROPIC_AUTH_TOKEN", raising=False)
    with pytest.raises(word_meaning.Unavailable):
        word_meaning.meaning_from_usage("tongei", PAIRS, ENTRY)
