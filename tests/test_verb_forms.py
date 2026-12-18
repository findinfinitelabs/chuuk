"""Verb lookup: object suffix rules, attestation, clause detection, route."""
from __future__ import annotations

import re
from unittest.mock import MagicMock

import app as app_module  # noqa: F401  (imported before conftest patches `open`, like the other route tests)
from src.core import verb_forms as vf


def test_candidates_for_ei_stem():
    c = vf.candidates("tongei")
    assert c["me"][0] == "tongeei"
    assert c["you"][0] == "tongeek"
    assert c["us_incl"] == ["tongeikich"]
    assert c["them"][0] == "tongeir"


def test_candidates_for_i_stem():
    c = vf.candidates("álisi")
    assert c["me"][0] == "álisiei"
    assert "álisuk" in c["you"]
    assert c["them"][0] == "álisiir"
    assert c["him"] == ["álisi"]


def test_object_series_prefers_attested_forms():
    related = [
        {"chuukese_word": "álisuk", "english_translation": "help you", "grammar": "verb"},
        {"chuukese_word": "álisikich", "english_translation": "helps us", "grammar": "verb"},
        {"chuukese_word": "attauwei → attauweiei", "english_translation": "caught fish for me"},
    ]
    rows = {r["object"]: r for r in vf.object_series("álisi", related)}
    assert rows["you"]["form"] == "álisuk" and rows["you"]["attested"] and rows["you"]["gloss"] == "help you"
    assert rows["us_incl"]["form"] == "álisikich" and rows["us_incl"]["attested"]
    assert rows["me"]["form"] == "álisiei" and not rows["me"]["attested"]
    assert rows["him"]["form"] == "álisi"


def test_arrow_entries_name_the_derived_form():
    rows = {r["object"]: r for r in vf.object_series("attauwei", [{"chuukese_word": "attauwei → attauweiei", "english_translation": "caught fish for me"}])}
    assert rows["me"]["form"] == "attauweiei" and rows["me"]["attested"]


def test_subject_table_has_seven_persons_and_seven_tenses():
    t = vf.subject_table("álisi")
    assert len(t) == 7 and all(len(r["cells"]) == 7 for r in t)
    assert t[0]["cells"][0]["chuukese"] == "ua álisi"
    assert t[2]["cells"][1]["chuukese"] == "epwe álisi"
    assert t[6]["cells"][3]["chuukese"] == "rese álisi"


def test_find_clause_detects_marker_aspect_and_form():
    pat = vf.clause_pattern(["álisikich", "álisi"])
    hit = vf.find_clause("Áwewe chék, eli sia fen tingorei Jiowa an epwe álisikich.", pat)
    assert hit["marker"] == "epwe" and hit["person"] == "3s" and hit["tense"] == "future" and hit["form"] == "álisikich"
    hit = vf.find_clause("Jiowa a fen álisi ekkewe aramas", pat)
    assert hit["marker"] == "a" and hit["aspect"] == "fen"
    # "ach álisi" is a possessive, not a subject marker
    assert vf.find_clause("ach álisi", pat) is None
    # The marker must be a whole word: "ra" inside "Jiowa" does not count.
    assert vf.find_clause("Jiowaálisi", pat) is None


def test_examples_from_db_keeps_only_marker_plus_verb():
    db = MagicMock()
    db.phrases_collection.find.return_value.limit.return_value = [
        {"chuukese_phrase": "Ua álisi ewe mwán.", "english_translation": "I helped the man."},
        {"chuukese_phrase": "Án álisi a múrinné.", "english_translation": "His help is good."},
    ]
    db.db.__getitem__.return_value.find.return_value.limit.return_value = []
    db.dictionary_collection.find.return_value.limit.return_value = []
    ex = vf.examples_from_db(db, ["álisi"])
    assert [e["chk"] for e in ex] == ["Ua álisi ewe mwán."]
    assert ex[0]["person"] == "1s" and ex[0]["source"] == "library"


def test_lookup_without_db_still_forms_the_series():
    r = vf.lookup(None, "tongei")
    assert r["found"] is False and r["verb"] == "tongei"
    assert len(r["subjects"]) == 7 and len(r["objects"]) == 7 and r["examples"] == []


def _client(monkeypatch, db):
    monkeypatch.setattr(app_module, "dict_db", db)
    app_module.app.config["TESTING"] = True
    c = app_module.app.test_client()
    with c.session_transaction() as sess:
        sess["logged_in"] = True
        sess["user_email"] = "test@example.com"
    return c


def test_lookup_route_requires_query(monkeypatch):
    c = _client(monkeypatch, MagicMock())
    assert c.get("/api/verbs/lookup").status_code == 400


def test_lookup_route_returns_series(monkeypatch):
    db = MagicMock()
    db.dictionary_collection.find.return_value.limit.return_value = [
        {"chuukese_word": "tongei", "english_translation": "to love", "grammar": "verb", "grammar_modifier": "transitive"},
        {"chuukese_word": "tongeek", "english_translation": "love you", "grammar": "verb"},
    ]
    db.phrases_collection.find.return_value.limit.return_value = []
    db.db.__getitem__.return_value.find.return_value.limit.return_value = []
    c = _client(monkeypatch, db)
    r = c.get("/api/verbs/lookup?q=tongei")
    assert r.status_code == 200
    d = r.get_json()
    assert d["found"] and d["english"] == "to love"
    you = next(o for o in d["objects"] if o["object"] == "you")
    assert you["form"] == "tongeek" and you["attested"]


def test_english_query_offers_chuukese_words():
    db = MagicMock()
    rows = [
        {"chuukese_word": "lamot", "english_translation": "important, need", "grammar": "adjective"},
        {"chuukese_word": "osun", "english_translation": "in need of, require, lack", "grammar": "verb", "grammar_modifier": "or adjective"},
        {"chuukese_word": "tikek", "english_translation": "needle (sewing)", "grammar": "noun"},
        {"chuukese_word": "Ren ach sipwe lúkúlúk", "english_translation": "we need to be balanced", "grammar": ""},
    ]
    db.dictionary_collection.find.return_value.limit.return_value = rows
    m = vf.english_matches(db.dictionary_collection, "need")
    assert [x["chuukese"] for x in m] == ["osun", "lamot"]  # verb first; 'needle' and the sentence are left out
    db.phrases_collection.find.return_value.limit.return_value = []
    db.db.__getitem__.return_value.find.return_value.limit.return_value = []
    r = vf.lookup(db, "need")
    assert r["matches"][0]["chuukese"] == "osun" and r["verb"] in ("osun", "lamot")


# ── wol.jw.org occurrence counts ────────────────────────────────────────────

_COUNT_HTML = """
<div class="resultsNav"><p>Fán 2216 (A nóm lón ewe eú chék sentence).</p></div>
<ul class="results resultContentDocument">
  <li class="caption"><a class="lnk" href="/chk/wol/d/r303/lp-te/2014445?q=tongei&amp;p=par">Kopwe Tongei</a><span class="count">(Fán 6)</span></li>
  <li class="result"><ul class="resultItems">
    <li class="searchResult pub-w docId-2014445 pub-w14"><div class="document"><p>Kopwe <span class="mk">tongei</span> Jiowa.</p></div></li>
    <li class="ref">w14 6/1 p. 7-11 - Ewe Leenien Mas—2014</li>
  </ul></li>
</ul>
<ul class="results resultContentDocument">
  <li class="caption"><a class="lnk" href="/chk/wol/d/r303/lp-te/2024246?q=tongei&amp;p=par">Jiowa A Fókkun Tongeek</a><span class="count">(Fán 3)</span></li>
  <li class="result"><ul class="resultItems">
    <li class="searchResult pub-w docId-2024246 pub-w24"><div class="document"><p>Án Kot tong a fókkun lapalap me a <span class="mk">tongei</span> kich.</p></div></li>
    <li class="ref">w24 January p. 26-31 - Ewe Leenien Mas—2024</li>
  </ul></li>
</ul>
"""


def test_count_reads_the_header_total_and_recent_share(monkeypatch):
    from src.core.wol_search import WOLSearch

    w = WOLSearch()
    monkeypatch.setattr(w, "_fetch", lambda q, page, timeout: _COUNT_HTML)
    monkeypatch.setattr("src.core.wol_search.BeautifulSoup", __import__("bs4").BeautifulSoup)
    import datetime as dt
    c = w.count("tongei", recent_years=3)
    assert c["total"] == 2216  # the per-document "(Fán 6)" is not mistaken for the total
    assert c["sample"] == 2
    assert c["recent"] == (1 if dt.date.today().year - 3 < 2024 else 0)
    assert c["since"] == dt.date.today().year - 2


def test_wol_counts_route_uses_cache_then_fetches(monkeypatch):
    import datetime as dt

    db = MagicMock()
    fresh = {"query": "tongei", "lang": "chk", "total": 2216, "recent": 1, "sample": 2, "since": 2024, "fetched_at": dt.datetime.utcnow()}
    db.db.__getitem__.return_value.find_one.side_effect = lambda q, *a, **k: fresh if q["query"] == "tongei" else None
    calls = []

    class FakeWol:
        def count(self, w):
            calls.append(w)
            return {"query": w, "total": 5, "recent": 0, "sample": 0, "since": 2024}

    from src.api import verbs as verbs_api
    monkeypatch.setattr(verbs_api, "SPACING_SECONDS", 0)
    monkeypatch.setattr(app_module, "_get_wol_search", lambda: FakeWol())
    c = _client(monkeypatch, db)
    r = c.post("/api/verbs/wol-counts", json={"words": ["tongei", "tonge", ""]})
    assert r.status_code == 200
    rows = {x["query"]: x for x in r.get_json()["counts"]}
    assert rows["tongei"]["cached"] is True and rows["tongei"]["total"] == 2216
    assert rows["tonge"]["cached"] is False and rows["tonge"]["total"] == 5
    assert calls == ["tonge"]
    db.db.__getitem__.return_value.update_one.assert_called_once()


def test_wol_counts_route_requires_words(monkeypatch):
    c = _client(monkeypatch, MagicMock())
    assert c.post("/api/verbs/wol-counts", json={"words": []}).status_code == 400


def test_accents_are_optional_in_matching():
    assert re.fullmatch(vf.accent_rx("alisi"), "álisi", re.IGNORECASE)
    assert re.fullmatch(vf.accent_rx("álisi"), "alisi", re.IGNORECASE)
    pat = vf.clause_pattern(["álisikich"])
    assert vf.find_clause("epwe alisikich", pat)["form"] == "alisikich"
    assert vf.find_clause("Epwe Álisikich", pat)["form"] == "Álisikich"


def test_lookup_without_accents_finds_the_accented_headword():
    db = MagicMock()
    db.dictionary_collection.find.return_value.limit.return_value = [
        {"chuukese_word": "álisi", "english_translation": "help", "grammar": "verb", "grammar_modifier": "transitive"},
        {"chuukese_word": "álisuk", "english_translation": "help you", "grammar": "verb"},
    ]
    db.phrases_collection.find.return_value.limit.return_value = []
    db.db.__getitem__.return_value.find.return_value.limit.return_value = []
    r = vf.lookup(db, "alisi")
    assert r["found"] and r["verb"] == "álisi" and r["matches"] == []
    assert next(o for o in r["objects"] if o["object"] == "you")["form"] == "álisuk"
    # The Mongo query itself must accept either spelling.
    pattern = db.dictionary_collection.find.call_args_list[0].args[0]["chuukese_word"]["$regex"]
    assert re.match(pattern, "álisi", re.IGNORECASE) and re.match(pattern, "alisi", re.IGNORECASE)


# ── verbs to offer ───────────────────────────────────────────────────────────

def _entry(word, english, grammar="verb"):
    return {"_collection": "dictionary_entries", "chuukese_word": word, "english_translation": english, "grammar": grammar}


def _sentence(text):
    return {"_collection": "phrases", "chuukese_sentence": text, "type": "sentence"}


OFFER = [
    _entry("álisi", "help, assist"), _entry("mochen", "want; desire"), _entry("mwó", "sink"), _entry("mwo", "yet", "particle"),
    _entry("famili", "family", "noun"), _entry("ngeni", "to", "preposition"),
    _sentence("Jiowa a alisikich. Ua álisuk, nge repwe fen álisi ewe famili."), _sentence("Ese mwo feito. Ka mochen? Ua mochen."),
    _sentence("Ewe mochen a watte."),  # no subject marker before it: not counted
]


def test_common_verbs_count_object_forms_for_their_verb():
    assert vf.common_verbs(OFFER) == [{"chuukese": "álisi", "english": "help", "count": 3}, {"chuukese": "mochen", "english": "want", "count": 2}]
    assert vf.common_verbs(OFFER, limit=1)[0]["chuukese"] == "álisi"


def test_verb_routes_offer_verbs_only_and_wait_for_the_rows():
    from flask import Flask
    from src.api import verbs

    rows = MagicMock(**{"ready.return_value": False})
    app = Flask(__name__)
    app.register_blueprint(verbs.create_blueprint(lambda: None, lambda f: f, None, rows))
    client = app.test_client()
    assert client.get("/api/verbs/common").get_json() == {"verbs": [], "people": [], "ready": False}
    rows.warm.assert_called()
    rows.configure_mock(**{"ready.return_value": True, "rows.return_value": OFFER, "stamp.return_value": (1, 0)})
    assert [v["chuukese"] for v in client.get("/api/verbs/common").get_json()["verbs"]] == ["álisi", "mochen"]
    assert [s["chuukese"] for s in client.get("/api/verbs/suggest?q=alis").get_json()["suggestions"]] == ["álisi"]
    assert [s["chuukese"] for s in client.get("/api/verbs/suggest?q=want").get_json()["suggestions"]] == ["mochen"]
    assert client.get("/api/verbs/suggest?q=fam").get_json()["suggestions"] == []


def test_lookup_says_which_object_forms_the_stored_sentences_use(monkeypatch):
    from flask import Flask
    from src.api import verbs

    monkeypatch.setattr(vf, "lookup", lambda *a, **k: {"subjects": [{"cells": [{"marker": "ua", "chuukese": "ua álisi"}]}], "examples": [{"form": "Álisuk"}], "objects": [{"form": f} for f in ("alisikich", "álisuk", "álisikem")]})
    rows = MagicMock(**{"ready.return_value": True, "rows.return_value": OFFER, "stamp.return_value": (1, 0)})
    app = Flask(__name__)
    app.register_blueprint(verbs.create_blueprint(lambda: None, lambda f: f, None, rows))
    got = app.test_client().get("/api/verbs/lookup?q=alisi").get_json()["objects"]
    assert [o["in_sentences"] for o in got] == [True, True, False]


def test_person_words_come_from_the_dictionary_only():
    rows = [_entry(w, "", "pronoun") for w in ("ngang", "ua", "upwe", "ai", "am", "ach")] + [_entry("Kot", "God", "noun"), _wol("Úa mochen. Úa feito.", "I want."), _wol("ua", "I"), _wol("Sia silei pwe Jiowa i ach Kot.", "We know that Jehovah is our God."), _wol("Ach sipwe feito ngeni ach Kot ren 12 iótek", "Our coming")]
    got = {w["person"]: w for w in vf.person_words(rows)}
    assert got["1s"] == {"person": "1s", "subject": "I", "alone": "ngang", "marker": "úa", "future": "upwe", "object": "me", "suffix": "-ei", "owner_english": "my", "owner": "ái", "example": None}
    assert got["1pe"]["owner"] == "ám" and got["1pe"]["alone"] == "ám" and got["1pi"]["owner"] == "ach"  # accents folded
    assert got["2s"]["alone"] == "" and got["2s"]["owner"] == "" and got["3p"]["suffix"] == "-ir, -r"
    assert got["1pi"]["example"] == {"chk": "Sia silei pwe Jiowa i ach Kot.", "en": "We know that Jehovah is our God.", "start": 22, "end": 29, "citation": "w25", "link": "https://wol.jw.org/x"}


def _wol(chk, en):
    return {"_collection": "phrases", "chuukese_sentence": chk, "english_translation": en, "source_type": "wol_harvest", "citation": "w25", "link": "https://wol.jw.org/x"}


def test_markers_match_with_or_without_accents():
    hit = vf.find_clause("Iei áúa fen álisi ewe famili.", vf.clause_pattern(["álisi"]))
    assert hit["marker"] == "áúa" and hit["person"] == "1pe" and hit["aspect"] == "fen"


def test_no_umlauts_in_the_person_table():
    rows = [_entry(w, "", "pronoun") for w in ("usap", "ach")] + [_entry("Kot", "God", "noun"), _wol("Üsap feito. Üsap mochen. Usap.", "I must not come."), _wol("Jiowa i ach Kot me ü.", "Jehovah is our God.")]
    assert vf.marker_spellings(rows) == {"usap": "úsap"}
    assert {w["person"]: w for w in vf.person_words(rows)}["1pi"]["example"] is None
