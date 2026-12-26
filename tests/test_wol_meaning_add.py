"""POST /api/wol/meaning/add: a construction from the Meaning panel becomes a
dictionary entry, and an entry we already hold is never touched."""

from unittest.mock import MagicMock

import pytest

ENTRY = {
    "headword": "fán  kirekiréch",
    "gloss": "kindly",
    "definition": "In a kind way.",
    "grammar": "Adverb",
    "example": "A fós fán kirekiréch.",
}


@pytest.fixture()
def api(flask_app, client, monkeypatch):
    import app as module

    db = MagicMock()
    db.dictionary_collection.insert_one.return_value = MagicMock(inserted_id="abc123")
    db.dictionary_collection.find_one.return_value = None
    monkeypatch.setattr(module, "dict_db", db)
    monkeypatch.setattr(module, "_dictionary_sources", lambda: [(db.dictionary_collection, "chuukese_word")])
    monkeypatch.setattr(module, "_held_headword", lambda headword: None)
    with client.session_transaction() as sess:
        sess["logged_in"] = True
        sess["user_email"] = "someone@example.com"
    return module, db, client


def test_needs_a_login(client):
    with client.session_transaction() as sess:
        sess.clear()
    assert client.post("/api/wol/meaning/add", json=ENTRY).status_code == 401


def test_adds_an_unverified_entry_and_forgets_the_word_index(api):
    module, db, client = api
    module._similar_index_cache["index"] = {"phrases": {}}
    res = client.post("/api/wol/meaning/add", json=ENTRY)
    assert res.status_code == 201 and res.get_json()["headword"] == "fán kirekiréch"
    saved = db.dictionary_collection.insert_one.call_args[0][0]
    assert saved["chuukese_word"] == "fán kirekiréch" and saved["english_translation"] == "kindly"
    assert saved["definition"] == "In a kind way." and saved["grammar"] == "adverb"
    assert saved["type"] == "phrase" and saved["verified"] is False
    assert saved["examples"] == ["A fós fán kirekiréch."] and "wol.jw.org" in saved["source"]
    assert module._similar_index_cache["index"] is None


def test_an_entry_we_hold_is_left_alone(api, monkeypatch):
    module, db, client = api
    monkeypatch.setattr(module, "_held_headword", lambda headword: {"text": "fán kirekiréch", "english": "kindly"})
    assert client.post("/api/wol/meaning/add", json=ENTRY).status_code == 409
    db.dictionary_collection.insert_one.assert_not_called()


def test_an_entry_added_through_another_worker_is_found_in_the_database(api):
    module, db, client = api
    db.dictionary_collection.find_one.return_value = {"chuukese_word": "fán kirekiréch", "english_translation": "kindly"}
    assert client.post("/api/wol/meaning/add", json=ENTRY).status_code == 409
    db.dictionary_collection.insert_one.assert_not_called()


@pytest.mark.parametrize("change", [{"definition": ""}, {"gloss": " "}, {"headword": ""}, {"headword": "a b c d e f"}])
def test_incomplete_or_overlong_entries_are_refused(api, change):
    module, db, client = api
    assert client.post("/api/wol/meaning/add", json={**ENTRY, **change}).status_code == 400
    db.dictionary_collection.insert_one.assert_not_called()
