"""Language generator: slot patterns, English renderings and the API."""
import random

import pytest

from src.core import language_generator as lg


def sentence(level, person="1sg", tense=None, seed=1):
    return lg.build_sentence(level, random.Random(seed), person, tense)


def test_level_one_is_subject_verb_ewe_noun():
    s = sentence(1)
    assert [x["role"] for x in s["slots"]] == ["Subject", "Verb", "ewe", "Noun"]
    assert s["chuukese"].startswith("Ua ")
    assert " ewe " in s["chuukese"] and s["chuukese"].endswith(".")


def test_each_level_adds_slots():
    roles = {n: [x["role"] for x in sentence(n, tense="present")["slots"]] for n in range(1, 6)}
    assert "Description" in roles[2] and "Description" not in roles[1]
    assert roles[4][-2:] == ["Where", "When"] or roles[5][-3:-1] == ["Where", "When"]
    assert roles[5][-1] == "With"


@pytest.mark.parametrize("tense,subject,english", [
    ("present", "Ua", "I want"),
    ("future", "Upwe", "I will want"),
    ("perfect", "Ua fen", "I have wanted"),
    ("negative", "Use", "I do not want"),
])
def test_tense_changes_subject_marker_and_english(tense, subject, english):
    rng = random.Random(0)
    d = lg.data()
    verbs = d["verbs"]
    # pin the verb by trying seeds until mochen is chosen
    for seed in range(200):
        s = lg.build_sentence(3, random.Random(seed), "1sg", tense)
        if s["slots"][1]["chuukese"] == "mochen":
            assert s["chuukese"].startswith(subject + " mochen")
            assert s["english"].startswith(english)
            return
    pytest.fail("mochen never chosen")


def test_third_person_english_agreement():
    for seed in range(200):
        s = lg.build_sentence(1, random.Random(seed), "3sg", None)
        if s["slots"][1]["chuukese"] == "sani":
            assert s["english"].startswith("He/she/it likes")
            return
    pytest.fail("sani never chosen")


def test_description_wording_in_english():
    for seed in range(300):
        s = lg.build_sentence(2, random.Random(seed), "1sg", None)
        desc = s["slots"][-1]["chuukese"]
        if desc == "mi par":
            assert "the red " in s["english"]
        if desc == "seni Merika":
            assert s["english"].rstrip(".").endswith("from America")


def test_want_to_uses_possessive_infinitive_marker():
    s = sentence(6, "1sg", "future")
    assert "ai upwe" in s["chuukese"]
    n = sentence(6, "1sg", "negative")
    assert "ai usapw" in n["chuukese"] and " not " in n["english"]
    t = sentence(6, "3sg", "future")
    assert "an epwe" in t["chuukese"]


def test_seed_repeats_and_sentences_are_distinct():
    a = lg.generate(4, 10, seed=5)
    b = lg.generate(4, 10, seed=5)
    assert [x["chuukese"] for x in a] == [x["chuukese"] for x in b]
    assert len({x["chuukese"] for x in a}) == len(a) == 10


def test_bad_input_is_rejected():
    with pytest.raises(ValueError):
        lg.generate(9)
    with pytest.raises(ValueError):
        lg.generate(1, person_id="nobody")
    with pytest.raises(ValueError):
        lg.generate(3, tense="past")


def test_no_slashes_or_quotes_in_chuukese():
    for level in range(1, 7):
        for s in lg.generate(level, 20, seed=level):
            assert "/" not in s["chuukese"] and '"' not in s["chuukese"]


def test_api_generates_and_rejects(monkeypatch):
    from flask import Flask
    from src.api.language_generator import install

    app = Flask(__name__)
    install(app, lambda *roles: (lambda f: f))
    c = app.test_client()
    r = c.post("/api/language-generator/generate", json={"level": 3, "count": 5, "seed": 2})
    assert r.status_code == 200 and len(r.get_json()["sentences"]) == 5
    assert c.post("/api/language-generator/generate", json={"level": 99}).status_code == 400
    o = c.get("/api/language-generator/options").get_json()
    assert len(o["levels"]) == 6 and len(o["persons"]) == 7
