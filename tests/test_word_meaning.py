"""word_meaning: the prompt it builds and how it checks Claude's reply."""

import types

import pytest

from src.core import word_meaning

PAIRS = [
    {"id": 4, "chuukese": "Jiowa a tongei aramas.", "english": "Jehovah loves people.", "scope": "sentence",
     "article": "d1", "title": "Kot a Tong", "glosses": [["Jiowa", "Jehovah"], ["a", ""], ["tongei", "love"]],
     "paragraph": "God is love. Jehovah loves people."},
    {"id": 7, "chuukese": "Sipwe tongei chón oruch.", "english": "A long paragraph. We should love our neighbor.", "scope": "paragraph", "article": "d2"},
    {"id": 9, "chuukese": "Kot a tongei fénúfan.", "english": "", "scope": "sentence", "article": "d3"},
    {"id": 11, "chuukese": "Ka tongei Jiowa?", "english": "Do you love Jehovah?", "scope": "verse", "article": "d1"},
]
ENTRY = {"entry": {"english": "love", "definition": "to love someone", "grammar": "verb"}, "phrase": None, "words": []}

# Sentence numbers are the order sent: 1 = id 4, 2 = id 11, 3 = id 7 (the paragraph goes last).
USES = [(1, 1, "loves", "a tongei"), (2, 1, "love", ""), (3, 1, "Love", ""), (9, 1, "adore", ""), (2, 1, "again", "")]


def _parsed(senses=("to love someone",), uses=USES, patterns=(), comparison="agrees", confidence=90, forms=("tongei",)):
    ns = types.SimpleNamespace
    return ns(
        part_of_speech=" verb ",
        forms=list(forms),
        senses=[ns(definition=d) for d in senses],
        uses=[ns(sentence=n, sense=k, rendering=r, construction=c) for n, k, r, c in uses],
        patterns=[
            ns(chuukese=c, english=e, structure=how, reason=why, examples=list(ex),
               headword=c, gloss=e.replace("…", "").strip(), definition=how, part_of_speech="Verb")
            for c, e, how, why, ex in patterns
        ],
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


def test_prompt_shows_the_dictionary_glosses_and_context():
    prompt = word_meaning._prompt("tongei", word_meaning.usable_pairs(PAIRS), ENTRY)
    assert "Chuukese word or phrase: tongei" in prompt
    assert "Translation: love" in prompt and "Definition: to love someone" in prompt
    assert "1. Chuukese: Jiowa a tongei aramas." in prompt
    assert "Word by word: Jiowa = Jehovah | a = ? | tongei = love" in prompt
    assert "English paragraph it is from: God is love. Jehovah loves people." in prompt
    assert "Article: Kot a Tong" in prompt
    assert "3. Chuukese: Sipwe tongei chón oruch." in prompt
    assert prompt.count("(whole paragraph)") == 1
    assert "no entry" in word_meaning._prompt("tongei", word_meaning.usable_pairs(PAIRS), None)


def test_uses_are_counted_by_rendering_and_article(monkeypatch):
    calls = _fake_client(monkeypatch, _parsed())
    out = word_meaning.meaning_from_usage("tongei", PAIRS, ENTRY)
    assert calls["model"] == word_meaning.MODEL
    # "love" twice (ids 11 and 7, two articles), "loves" once; the use of a
    # sentence that was never sent and the second use of sentence 2 are dropped.
    assert out["senses"] == [
        {
            "definition": "to love someone",
            "renderings": [{"english": "love", "count": 2, "articles": 2}, {"english": "loves", "count": 1, "articles": 1}],
            "examples": [4, 11, 7],
            "count": 3,
            "articles": 2,
        }
    ]
    assert out["renderings"] == out["senses"][0]["renderings"]
    assert out["sentences_used"] == 3 and out["sentences_read"] == 3 and out["articles_read"] == 2
    assert out["part_of_speech"] == "verb" and out["comparison"] == "agrees"
    assert out["comparison_note"] == "The entry says love."
    assert out["version"] == word_meaning.VERSION


def test_a_sense_no_sentence_shows_is_dropped(monkeypatch):
    _fake_client(monkeypatch, _parsed(senses=("to love someone", "to pity")))
    assert [s["definition"] for s in word_meaning.meaning_from_usage("tongei", PAIRS, ENTRY)["senses"]] == ["to love someone"]


def test_patterns_name_their_sentences_and_articles(monkeypatch):
    patterns = [
        ("tongei …", "love …", "The verb takes its object directly.", "English love is transitive too.", [3, 8]),
        ("a tongei …", "loves …", ' The marker "a" comes first. ', "English marks it on the verb.", [1, 2, 2]),
        ("", "nothing", "", "", [1]),
        ("pwal", "also", "", "", [12]),
    ]
    _fake_client(monkeypatch, _parsed(patterns=patterns))
    out = word_meaning.meaning_from_usage("tongei", PAIRS, ENTRY)["patterns"]
    assert [(p["chuukese"], p["examples"], p["count"], p["articles"]) for p in out] == [
        ("a tongei …", [4, 11], 2, 1),
        ("tongei …", [7], 1, 1),
    ]
    assert out[0]["structure"] == "The marker a comes first."
    # Written up as an entry: the headword loses its slot.
    assert out[0]["entry"] == {"headword": "a tongei", "gloss": "loves", "definition": "The marker a comes first.", "grammar": "verb"}


def test_a_pattern_without_a_definition_has_no_entry():
    ns = types.SimpleNamespace
    base = dict(chuukese="x", english="y", structure="", reason="", examples=[1], part_of_speech="verb")
    assert word_meaning._entry(ns(**base, headword="fán kirekiréch (…)", gloss="kindly", definition="")) is None
    assert word_meaning._entry(ns(**base, headword="a b c d e f", gloss="g", definition="d")) is None
    assert word_meaning._entry(ns(**base, headword="fán kirekiréch (…)", gloss="kindly/gently", definition="In a kind way."))["headword"] == "fán kirekiréch"


def test_comparison_follows_whether_we_hold_an_entry(monkeypatch):
    _fake_client(monkeypatch, _parsed(comparison="agrees"))
    assert word_meaning.meaning_from_usage("tongei", PAIRS, None)["comparison"] == "no_entry"
    _fake_client(monkeypatch, _parsed(comparison="no_entry"))
    assert word_meaning.meaning_from_usage("tongei", PAIRS, ENTRY)["comparison"] == "adds"


def test_nothing_to_read_is_an_error(monkeypatch):
    _fake_client(monkeypatch, _parsed())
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
