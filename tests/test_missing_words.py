"""
Words the Article Analysis page calls "not in dictionary".

A saved analysis keeps the dictionary as it was when it was made, so a word
added later stayed marked missing. These tests cover looking those words up
again when the analysis is opened, and the confirmed add of the words that
really are missing: nothing is added twice, and accents are part of the
spelling.
"""
from __future__ import annotations

import pytest

from src.core import sentence_analysis as sa
from test_game_word_pairs import FakeDB


def _block(words, dictionary=None, similar=None):
    block = {"sentences": [{"words": [{"original": w, "key": w.lower(), "found": w.lower() in (dictionary or {})} for w in words]}]}
    if dictionary is not None:
        block["dictionary"] = dictionary
        block["similar"] = similar or {}
    return block


ENTRY = {"english": "Goliath", "grammar": "noun", "definition": "", "entry_id": "x1", "source": "dictionary"}


class TestSavedAnalysisCatchesUp:
    def test_opening_a_saved_analysis_looks_its_missing_words_up_again(self, monkeypatch):
        import app

        asked = []
        monkeypatch.setattr(app, "_analyze_text", lambda text: asked.append(text) or {"dictionary": {"koliat": ENTRY}})
        blocks = [_block(["Koliat", "niweiti"], {}), _block(["a"], {"a": {"english": "he"}})]
        app._refresh_missing_words(blocks)
        assert asked == ["koliat niweiti"]
        assert list(blocks[0]["dictionary"]) == ["koliat"]

    def test_missing_keys_leave_out_numbers_and_known_words(self):
        block = _block(["Koliat", "a", "1914", "Koliat"], {"a": {"english": "he"}})
        assert sa.missing_keys([block]) == {"koliat"}

    def test_word_added_since_becomes_known_everywhere_it_occurs(self):
        block = _block(["Koliat", "a", "Koliat"], {"a": {"english": "he"}}, {"koliat": [{"word": "kol", "english": ""}]})
        assert sa.fill_missing([block], {"koliat": ENTRY}) == 2
        assert block["dictionary"]["koliat"]["english"] == "Goliath"
        assert "koliat" not in block["similar"]
        assert [w["found"] for w in block["sentences"][0]["words"]] == [True, True, True]
        assert block["sentences"][0]["words"][0]["entry_id"] == "x1"

    def test_still_missing_word_stays_missing(self):
        block = _block(["niweiti"], {})
        assert sa.fill_missing([block], {}) == 0
        assert block["dictionary"] == {}

    def test_analysis_saved_without_maps_updates_its_words(self):
        block = _block(["Koliat"])
        assert sa.missing_keys([block]) == {"koliat"}
        assert sa.fill_missing([block], {"koliat": ENTRY}) == 1
        assert block["sentences"][0]["words"][0]["english"] == "Goliath"


@pytest.fixture()
def fake_db(monkeypatch, flask_app):
    import app

    db = FakeDB()
    monkeypatch.setattr(app, "dict_db", db)
    monkeypatch.setattr(app, "_similar_index_cache", {"index": None, "timestamp": None})
    return db


@pytest.fixture()
def admin(client):
    with client.session_transaction() as session:
        session.update(logged_in=True, user_role="admin", user_email="t@example.com")
    return client


class TestConfirmedAdd:
    def test_adds_new_word_and_skips_one_we_hold(self, admin, fake_db):
        res = admin.post("/api/dictionary/add-missing", json={"words": [
            {"chuukese": "niweiti,", "english": "afraid of", "example": "Ese niweiti."},
            {"chuukese": "Tongei", "english": "love"},
            {"chuukese": "kilisou", "english": "thanks"},
            {"chuukese": "niweiti", "english": "fear"},
        ]})
        assert res.status_code == 201
        body = res.get_json()
        assert body["added"] == ["niweiti"]
        assert body["existing"] == ["Tongei", "kilisou"]
        rows = [r for r in fake_db.dictionary_collection.rows if r["chuukese_word"].lower() == "niweiti"]
        assert len(rows) == 1 and rows[0]["english_translation"] == "afraid of" and rows[0]["verified"]
        assert next(r for r in fake_db.dictionary_collection.rows if r["_id"] == "d1")["english_translation"] == "to love"
        assert body["dictionary"]["niweiti"]["english"] == "afraid of"

    def test_accent_only_lookalike_is_a_possible_duplicate(self, admin, fake_db):
        fake_db.dictionary_collection.rows.append({"_id": "d9", "chuukese_word": "lúkúlúk", "english_translation": "trust"})
        res = admin.post("/api/dictionary/add-missing", json={"words": [{"chuukese": "lukuluk", "english": "trust"}, {"chuukese": "Lúkúlúk", "english": "trust"}]})
        body = res.get_json()
        assert body["added"] == [] and body["existing"] == ["Lúkúlúk"]
        assert body["accent_matches"] == [{"word": "lukuluk", "entries": ["lúkúlúk"]}]
        assert len([r for r in fake_db.dictionary_collection.rows if "k" in r["chuukese_word"] and r["chuukese_word"].lower().startswith("l")]) == 1

    def test_lookalike_is_added_when_marked_a_separate_word(self, admin, fake_db):
        fake_db.dictionary_collection.rows.append({"_id": "d9", "chuukese_word": "an", "english_translation": "his"})
        res = admin.post("/api/dictionary/add-missing", json={"words": [{"chuukese": "án", "english": "road", "separate_word": True}]})
        assert res.get_json()["added"] == ["án"]

    def test_needs_english_and_one_word(self, admin, fake_db):
        before = len(fake_db.dictionary_collection.rows)
        res = admin.post("/api/dictionary/add-missing", json={"words": [{"chuukese": "epiti", "english": ""}, {"chuukese": "ewe Kot", "english": "God"}, {"chuukese": "1914", "english": "1914"}]})
        assert res.status_code == 200 and res.get_json()["added"] == []
        assert len(fake_db.dictionary_collection.rows) == before

    def test_only_admins_add(self, client, fake_db):
        with client.session_transaction() as session:
            session.update(logged_in=True, user_role="user")
        assert client.post("/api/dictionary/add-missing", json={"words": [{"chuukese": "epiti", "english": "x"}]}).status_code == 403


class TestMatchSpelling:
    def test_translator_matches_a_spelling_to_an_entry(self, client, fake_db):
        import app

        with client.session_transaction() as session:
            session.update(logged_in=True, user_role="translator")
        res = client.post("/api/dictionary/match-spelling", json={"word": "Tonge,", "headword": "tongei"})
        assert res.status_code == 200
        body = res.get_json()
        assert body["headword"] == "tongei" and body["entry"]["variant_of"] == "tongei" and body["entry"]["english"] == "to love"
        assert next(r for r in fake_db.dictionary_collection.rows if r["_id"] == "d1")["alt_spellings"] == ["tonge"]
        assert len(fake_db.dictionary_collection.rows) == 2  # no second entry
        # Every later lookup reads the spelling as that entry.
        got = app._analyze_text("Tonge Jiowa")["dictionary"]
        assert got["tonge"]["variant_of"] == "tongei" and got["tonge"]["english"] == "to love"

    def test_refuses_own_entry_unknown_headword_and_plain_users(self, admin, fake_db):
        assert admin.post("/api/dictionary/match-spelling", json={"word": "Jiowa", "headword": "tongei"}).status_code == 409
        assert admin.post("/api/dictionary/match-spelling", json={"word": "tonge", "headword": "nope"}).status_code == 404
        with admin.session_transaction() as session:
            session.update(user_role="user")
        assert admin.post("/api/dictionary/match-spelling", json={"word": "tonge", "headword": "tongei"}).status_code == 403
