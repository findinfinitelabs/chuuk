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
    assert sorted(roles[4][-3:-1]) == ["Description", "Where"] and roles[4][-1] == "When"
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
            assert s["english"].startswith("He or she likes")
            return
    pytest.fail("sani never chosen")


def test_description_wording_in_english():
    for seed in range(300):
        s = lg.build_sentence(2, random.Random(seed), "1sg", None)
        desc = s["slots"][-1]["chuukese"]
        if desc == "mi par":
            assert " red " in s["english"]
        if desc == "seni Merika":
            assert s["english"].rstrip(".").endswith("from America")


def want_sentences(**kw):
    return [lg.build_sentence(6, random.Random(i), **kw) for i in range(1500)]


def test_wanting_to_do_it_yourself_takes_the_bare_verb():
    """Real text has 'ua mochen feilo'; 'ai upwe' after mochen means someone else acts."""
    direct = [s for s in want_sentences(person_id="1sg", tense="future") if s["chuukese"].startswith("Ua mochen")]
    assert any(s["slots"][2]["chuukese"] == "" and s["english"].startswith("I want to ") for s in direct)
    assert not any("mochen ai upwe" in s["chuukese"] for s in direct)
    assert any("mochen om kopwe" in s["chuukese"] and "want you to" in s["english"] for s in direct)


def test_each_wanting_verb_has_its_own_link():
    text = " ".join(s["chuukese"] for s in want_sentences(person_id="1sg", tense="future"))
    for words in ("sani le ", "achocho le ", "lúkú pwe upwe ", "ekieki pwe upwe ", "oput ai ", "efich ai upwe "):
        assert words in text


def test_negative_wanting():
    text = " ".join(s["chuukese"] for s in want_sentences(person_id="1sg", tense="negative"))
    assert "Use mochen " in text and "lúkú pwe usapw " in text


def test_they_take_ar_repwe():
    text = " ".join(s["chuukese"] for s in want_sentences())
    assert "ar repwe" in text and "iir" not in text


def test_meeting_together_needs_more_than_one_person():
    for s in want_sentences(person_id="1sg"):
        if s["slots"][3]["chuukese"] == "chenfengen":
            assert s["slots"][2]["chuukese"] and "I will" not in s["english"] and s["slots"][1]["chuukese"] in ("mochen", "tingor")


def test_wanting_takes_a_thing_not_a_place():
    """No one says 'Ua mochen ewe posto'."""
    for level in (1, 2, 3, 5):
        for i in range(2500):
            slots = {x["role"]: x["chuukese"] for x in lg.build_sentence(level, random.Random(i))["slots"]}
            if slots["Verb"] == "mochen":
                assert slots["Noun"] in ("taraku", "puk", "foon")
            if slots["Noun"] == "posto":
                assert slots["Verb"] not in ("mochen", "mééni", "uwei", "sani", "tongei")


def test_people_take_ekkewe_and_small_comes_first():
    found = [lg.build_sentence(2, random.Random(i))["chuukese"] for i in range(2500)]
    assert not any("ewe aramas" in x.replace("ekkewe", "") for x in found)
    assert any("ekkewe aramas" in x for x in found)
    assert any(" ewe kukkun " in x for x in found) and not any("mi kukkun" in x for x in found)


def test_future_times_only_with_the_future():
    future = {t["chk"] for t in lg.data()["times"] if t.get("future")}
    for i in range(1500):
        s = lg.build_sentence(4, random.Random(i))
        if s["slots"][-1]["chuukese"] in future:
            assert s["tense"] == "future"


def test_words_the_dictionary_lacks_are_listed():
    words = {w["chuukese"]: w for w in lg.words()}
    assert words["posto"]["missing"] == ["posto"]
    assert words["silei"]["dictionary"].startswith("silei (verb)") and words["silei"]["sheet"] == "sile"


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


def test_no_slashes_or_quotes_in_either_language():
    for level in range(1, 7):
        for s in lg.generate(level, 50, seed=level):
            assert not set('/"') & set(s["chuukese"] + s["english"])


def test_past_time_makes_the_english_past_and_never_meets_the_future():
    seen = 0
    for seed in range(600):
        s = lg.build_sentence(4, random.Random(seed), "1sg", "present")
        if "naneu" in s["chuukese"]:
            seen += 1
            verb = next(v for v in lg.data()["place_verbs"] if v["chk"] == s["slots"][1]["chuukese"])
            assert verb["past"] in s["english"]
        assert "naneu" not in lg.build_sentence(4, random.Random(seed), None, "future")["chuukese"]
    assert seen


def test_every_word_can_be_generated():
    """No word on the list is stranded by the pairing rules."""
    used = set()
    rng = random.Random(0)
    for level in range(1, 7):
        for _ in range(6000):
            used.update(x["chuukese"].replace("fitifengen me ", "", 1) if x["role"] == "With" else x["chuukese"]
                        for x in lg.build_sentence(level, rng)["slots"])
    text = " | ".join(used)
    assert [w["chuukese"] for w in lg.words() if w["chuukese"] not in text] == []


def test_people_are_not_given_colours():
    for seed in range(1500):
        s = lg.build_sentence(2, random.Random(seed))
        if s["slots"][3]["chuukese"] in ("aramas", "chiechi"):
            assert s["slots"][4]["chuukese"] not in ("mi par", "mi pwech")


def sentences_with(level, role_text, tense=None, n=3000):
    out = []
    for seed in range(n):
        s = lg.build_sentence(level, random.Random(seed), None, tense)
        if any(role_text in x["chuukese"].split() for x in s["slots"]):
            out.append(s)
    assert out, role_text
    return out


def test_kan_and_epwele_are_tenses():
    assert sentence(3, tense="habit")["chuukese"].startswith("Ua kan ")
    assert sentence(3, tense="habit")["english"].startswith("I usually ")
    assert sentence(3, "3sg", "soon")["chuukese"].startswith("Epwele ")
    assert "is about to" in sentence(3, "3sg", "soon")["english"]


def test_no_one_hates_bethel_or_the_meetings():
    for level in (1, 6):
        for s in sentences_with(level, "oput"):
            assert not {"Betel", "mwich", "mwiich", "mwiichelap"} & set(s["chuukese"].strip(".").split())


def test_lefilen_takes_two_places():
    for s in sentences_with(6, "lefilen"):
        assert " me " in s["chuukese"].split("lefilen", 1)[1]
        assert " and " in s["english"].split("between", 1)[1]


def test_kuna_has_the_thing_seen():
    for s in sentences_with(6, "kuna"):
        assert s["chuukese"].split("kuna ", 1)[1].startswith("ewe ")


def test_asan_only_follows_going_up():
    for s in sentences_with(6, "asan"):
        assert "feitá asan" in s["chuukese"] and "go upstairs" in s["english"]


def test_every_sheet_word_looked_up_has_its_sentence():
    from src.core.word_links import fold

    for f in lg.data()["findings"]:
        assert fold(f["chk"]) in fold(f["chuukese"])
        assert f["literal"] and f["english"] and f["citation"] and f["use"]
        assert f["link"].startswith("https://wol.jw.org/")


def test_every_word_names_its_source():
    assert {w["source"] for w in lg.words()} == {"sheet", "dictionary", "WOL", "inferred"}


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
    assert len(o["findings"]) == 10
