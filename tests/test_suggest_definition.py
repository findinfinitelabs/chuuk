from unittest.mock import patch

import app as flask_module


def _client():
    # No reload here: the shared flask_app fixture keeps open() patched for the
    # session, and a reload under it reads releases.json as empty.
    client = flask_module.app.test_client()
    with client.session_transaction() as session:
        session["logged_in"] = True
        session["user_email"] = "test@example.com"
        session["user_role"] = "user"
    return flask_module, client


def test_suggest_definition_passes_the_sentence_and_returns_the_proposal():
    flask_module, client = _client()
    proposal = {"english": "spear", "grammar": "noun", "definition": "A long weapon with a pointed head."}
    with patch.object(flask_module, "_translation_help", return_value=None), patch.object(
        flask_module.claude_translator, "define_word", return_value=proposal
    ) as define:
        res = client.post(
            "/api/dictionary/suggest-definition",
            json={"word": " wokun, ", "chuukese_sentence": "A uwei eu wokun.", "english_sentence": "He carried a spear.", "english": "spear"},
        )
    assert res.status_code == 200
    assert res.get_json() == {"word": "wokun", **proposal}
    assert define.call_args.args[:4] == ("wokun", "A uwei eu wokun.", "He carried a spear.", "spear")


def test_suggest_definition_needs_a_word_and_reports_claude_failures():
    flask_module, client = _client()
    assert client.post("/api/dictionary/suggest-definition", json={"word": "  "}).status_code == 400
    with patch.object(flask_module, "_translation_help", return_value=None), patch.object(
        flask_module.claude_translator, "define_word", side_effect=flask_module.claude_translator.Unavailable("no key")
    ):
        res = client.post("/api/dictionary/suggest-definition", json={"word": "wokun"})
    assert res.status_code == 502
    assert "not set up" in res.get_json()["error"]
