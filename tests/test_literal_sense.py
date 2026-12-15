"""literal_sense: the prompt it builds and how it checks Claude's reply."""

import types

import pytest

from src.core import literal_sense

ITEMS = [
    {"chuukese": "Ewe Paipel a osuni.", "glosses": [["Ewe", "the"], ["osuni", ""]], "english": "The Bible foretold."},
    {"chuukese": "Aramas resap sile kilisou.", "glosses": [["Aramas", "people"]], "english": ""},
]


def _reading(sentence, links=()):
    return types.SimpleNamespace(
        sentence=sentence, links=[types.SimpleNamespace(word=w, literal=lit, wol=wol) for w, lit, wol in links]
    )


def _fake_client(monkeypatch, readings, stop_reason="end_turn"):
    import anthropic

    calls = {}

    def parse(**kwargs):
        calls.update(kwargs)
        parsed = None if readings is None else types.SimpleNamespace(readings=readings)
        return types.SimpleNamespace(stop_reason=stop_reason, parsed_output=parsed)

    client = types.SimpleNamespace(messages=types.SimpleNamespace(parse=parse))
    monkeypatch.setattr(anthropic, "Anthropic", lambda: client)
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test")
    return calls


def test_prompt_numbers_sentences_and_marks_missing_glosses():
    prompt = literal_sense._prompt(ITEMS)
    assert "1. Chuukese: Ewe Paipel a osuni." in prompt
    assert "1. Ewe = the" in prompt and "2. osuni = ?" in prompt
    assert "Published English: The Bible foretold." in prompt
    assert prompt.count("Published English") == 1  # none for the sentence without English


def test_returns_one_sentence_per_item(monkeypatch):
    calls = _fake_client(monkeypatch, [_reading(" The Bible foretells. "), _reading("People will not know thanks.")])
    assert literal_sense.literal_sentences(ITEMS) == ["The Bible foretells.", "People will not know thanks."]
    assert calls["model"] == literal_sense.MODEL


def test_mismatched_reply_is_an_error(monkeypatch):
    _fake_client(monkeypatch, [_reading("Only one.")])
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


def test_readings_carry_cleaned_links(monkeypatch):
    _fake_client(
        monkeypatch,
        [
            _reading("The Bible foretold.", [(1, "The", "The"), (2, "foretold", ""), (9, "x", "y"), (2, " ", "")]),
            _reading("People.", []),
        ],
    )
    out = literal_sense.literal_readings(ITEMS)
    assert out[0]["sentence"] == "The Bible foretold."
    # word 9 is outside the two words; the blank link is dropped
    assert out[0]["links"] == [
        {"word": 1, "literal": "The", "wol": "The"},
        {"word": 2, "literal": "foretold", "wol": ""},
    ]
    assert out[1]["links"] == []
