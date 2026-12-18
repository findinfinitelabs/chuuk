"""Translation by Claude: what it is given, and how the routes behave without it."""
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from src.translation import claude_translator as ct

ROWS = [
    {"_collection": "dictionary_entries", "chuukese_word": "mochen", "english_translation": "want, desire", "grammar": "verb", "definition": "1. To want.\n2. A wish."},
    {"_collection": "phrases", "chuukese_sentence": "Úa mochen chóni ena famili.", "english_translation": "I want to be part of that family.", "source_type": "wol_harvest"},
    {"_collection": "phrases", "chuukese_phrase": "Ua mochen feila", "english_translation": "I want to go", "source": "user_correction"},
    {"_collection": "phrases", "chuukese_phrase": "Ka mochen tipis me ngaw", "english_translation": "unchecked row"},
]


def reply(monkeypatch, text="I want.", stop="end_turn"):
    client = MagicMock()
    client.messages.create.return_value = SimpleNamespace(content=[SimpleNamespace(type="text", text=text)], stop_reason=stop)
    monkeypatch.setattr(ct, "_client", lambda: client)
    return client.messages.create


def test_claude_gets_the_dictionary_and_checked_sentences_only(monkeypatch):
    create = reply(monkeypatch)
    assert ct.translate("Ua MOCHEN", "chk_to_en", ct.Knowledge(ROWS)) == "I want."
    sent = create.call_args.kwargs["messages"][0]["content"]
    assert "mochen (verb): want, desire — 1. To want. 2. A wish." in sent and "part of that family" in sent
    assert "I want to go  (corrected by a person: follow it)" in sent and "unchecked row" not in sent
    assert sent.index("I want to go") < sent.index("part of that family")


def test_english_finds_the_chuukese_word(monkeypatch):
    create = reply(monkeypatch, "Ua mochen.")
    ct.translate("She wanted it", "en_to_chk", ct.Knowledge(ROWS))
    assert "mochen (verb)" in create.call_args.kwargs["messages"][0]["content"]
    assert "wol.jw.org" in create.call_args.kwargs["system"]


@pytest.mark.parametrize("text,stop", [("", "end_turn"), ("I wa", "max_tokens"), ("no", "refusal")])
def test_an_incomplete_answer_is_not_a_translation(monkeypatch, text, stop):
    reply(monkeypatch, text, stop)
    with pytest.raises(ValueError):
        ct.translate("Ua mochen", "chk_to_en")


def test_translate_route_gives_each_engine_or_the_reason(monkeypatch):
    import app as app_module

    client = app_module.app.test_client()
    assert client.post("/api/translate", json={"text": "x"}).status_code == 401
    with client.session_transaction() as s:
        s.update(logged_in=True, user_role="user", user_email="t@example.com")
    monkeypatch.setattr(app_module, "_translation_help", lambda: None)
    monkeypatch.setattr(app_module.claude_translator, "translate", lambda *a: "I want.")
    monkeypatch.delenv("GOOGLE_CLOUD_API_KEY", raising=False)
    body = client.post("/api/translate", json={"text": "Ua mochen", "direction": "chk_to_en"}).get_json()
    assert body["translations"] == {"claude": "I want."} and "not set up" in body["errors"]["google"]

    def broken(*a):
        raise ValueError("secret detail")

    monkeypatch.setattr(app_module.claude_translator, "translate", broken)
    monkeypatch.setattr(app_module, "_google_translate", lambda *a: "I want it.")
    body = client.post("/api/translate", json={"text": "Ua mochen", "direction": "chk_to_en"}).get_json()
    assert body["translations"] == {"google": "I want it."} and "secret" not in str(body)
    assert client.post("/api/sentences/translate", json={"text": "Ua mochen"}).status_code in (200, 502)


# ------------------------------------------------------------ a whole conversation

SCRIPT = [
    {"speaker": 0, "text": "Is it a big group?", "chk": ""},
    {"speaker": 1, "text": "Yes!", "chk": "Ewer!"},
    {"speaker": 2, "text": "Ewer Ewer!", "chk": ""},
]


def script_reply(monkeypatch, *lines):
    client = MagicMock()
    client.messages.parse.return_value = SimpleNamespace(parsed_output=SimpleNamespace(
        lines=[SimpleNamespace(number=n, chuukese=c, english=e) for n, c, e in lines]))
    monkeypatch.setattr(ct, "_client", lambda: client)
    return client.messages.parse


def test_conversation_keeps_settled_lines_and_lines_already_in_chuukese(monkeypatch):
    parse = script_reply(monkeypatch, (1, "Mi watte ewe mwicheich?", "changed by Claude"), (3, "Person 3: Ewer Ewer!", "Person 3: Yes, yes!"))
    got = ct.translate_conversation(SCRIPT, ct.Knowledge(ROWS))
    assert got == {0: {"chk": "Mi watte ewe mwicheich?", "en": "Is it a big group?"}, 2: {"chk": "Ewer Ewer!", "en": "Yes, yes!"}}
    sent = parse.call_args.kwargs["messages"][0]["content"]
    assert "do not return: Ewer!" in sent and "3. Person 3: Ewer Ewer!" in sent


def test_conversation_with_a_missing_line_is_an_error(monkeypatch):
    script_reply(monkeypatch, (1, "Mi watte?", "x"))
    with pytest.raises(ValueError):
        ct.translate_conversation(SCRIPT)


MINE, OTHER = "a" * 24, "b" * 24


@pytest.fixture
def conversation_api(monkeypatch):
    """The conversation routes on their own app, with a mock database and translator."""
    from bson import ObjectId
    from flask import Flask
    from src.api import conversation

    saved, translate = MagicMock(), MagicMock(return_value={0: {"chk": "Ewer", "en": "Yes"}})
    db = MagicMock()
    db.db = {conversation.SAVED: saved}
    monkeypatch.setattr(conversation._lib, "link", MagicMock())
    monkeypatch.setattr(conversation._lib, "item_ids", lambda *_: [ObjectId(MINE)])
    monkeypatch.setattr(conversation._lib, "current_email", lambda: "t@example.com")
    app = Flask(__name__)
    app.register_blueprint(conversation.create_blueprint(lambda: db, lambda f: f, lambda f: f(), translate, lambda e: "plain reason"))
    return app.test_client(), translate, saved


def test_translate_conversation_route(conversation_api):
    client, translate, _ = conversation_api
    post = lambda lines: client.post("/api/conversation/translate", json={"lines": lines})
    assert post([{"speaker": 0, "text": " Yes ", "chk": ""}]).get_json() == {"lines": [{"index": 0, "chk": "Ewer", "en": "Yes"}]}
    assert translate.call_args.args[0] == [{"speaker": 0, "text": "Yes", "chk": ""}]
    translate.reset_mock()
    for bad in ([], [{"text": " "}], ["x"], [{"text": "a"}] * 81, [{"text": "a" * 8001}]):
        assert post(bad).status_code == 400
    translate.assert_not_called()
    translate.side_effect = RuntimeError("secret detail")
    r = post([{"text": "Yes"}])
    assert r.status_code == 502 and r.get_json() == {"error": "plain reason"}


def test_saving_a_persons_own_conversation(conversation_api):
    client, _, saved = conversation_api
    saved.insert_one.return_value = SimpleNamespace(inserted_id=MINE)
    body = {"kind": "script", "title": " Visit ", "people": [{"id": "a", "name": " Debora "}, {"id": "b", "name": "Andrea"}],
            "lines": [{"id": "1", "person": "a", "en": "Hi", "chk": "Ran annim", "edited": True}, {"id": "2", "person": "nobody", "en": "x"}, {"id": "3", "person": "b"}]}
    assert client.post("/api/conversations", json=body).get_json() == {"success": True, "id": MINE}
    doc = saved.insert_one.call_args.args[0]
    assert doc["title"] == "Visit" and doc["kind"] == "script" and doc["step_count"] == 1
    assert doc["people"][0] == {"id": "a", "name": "Debora"}
    assert doc["lines"] == [{"id": "1", "person": "a", "en": "Hi", "chk": "Ran annim", "edited": True}]
    assert client.post("/api/conversations", json={"kind": "script", "people": [], "lines": []}).status_code == 400
    assert client.post("/api/conversations", json={"subject": "x"}).status_code == 400


def test_another_persons_conversation_is_not_found(conversation_api):
    client, _, saved = conversation_api
    saved.find_one.return_value = {"_id": MINE, "title": "Private"}
    assert client.get(f"/api/conversations/{MINE}").status_code == 200
    assert client.get(f"/api/conversations/{OTHER}").status_code == 404
    assert client.delete(f"/api/conversations/{OTHER}").status_code == 404
    assert client.post("/api/conversations", json={"id": OTHER, "path": [1]}).status_code == 404
    saved.update_one.assert_not_called(); saved.delete_one.assert_not_called()


# ------------------------------------------------------------- a practice visit

def test_householder_turn(monkeypatch):
    client = MagicMock()
    client.messages.parse.return_value = SimpleNamespace(parsed_output=SimpleNamespace(
        visitor_chuukese="Ran annim!", visitor_english="changed", householder_chuukese="Ewer, ran annim.", householder_english="Yes, hello.", visit_is_over=False))
    monkeypatch.setattr(ct, "_client", lambda: client)
    got = ct.householder_turn([{"who": "householder", "chk": "Ió?", "en": "Who is it?"}], "Hello!", "busy", "A fisherman", ct.Knowledge(ROWS))
    assert got == {"visitor": {"chk": "Ran annim!", "en": "Hello!"}, "householder": {"chk": "Ewer, ran annim.", "en": "Yes, hello."}, "over": False}
    sent = client.messages.parse.call_args.kwargs
    assert ct.HOUSEHOLDERS["busy"] in sent["system"] and "A fisherman" in sent["system"]
    assert "Householder: Ió?  = Who is it?" in sent["messages"][0]["content"]
    client.messages.parse.return_value = SimpleNamespace(parsed_output=None)
    with pytest.raises(ValueError):
        ct.householder_turn([], "Hello!")


def test_householder_route():
    from flask import Flask
    from src.api import conversation

    visit = MagicMock(return_value={"over": False})
    app = Flask(__name__)
    app.register_blueprint(conversation.create_blueprint(lambda: None, lambda f: f, lambda f: f(), None, lambda e: "plain reason", visit))
    post = lambda **body: app.test_client().post("/api/conversation/householder", json=body)
    assert post(text=" Hi  there ", turns=[{"who": "x", "en": "a", "chk": "b"}], notes="n" * 400).get_json() == {"over": False}
    assert visit.call_args.kwargs == {"turns": [{"who": "visitor", "en": "a", "chk": "b"}], "text": "Hi there", "mood": "", "notes": "n" * 300}
    for bad in ({"text": " "}, {"text": "a" * 1001}, {"text": "a", "turns": [{}] * 79}):
        assert post(**bad).status_code == 400
    visit.side_effect = RuntimeError("secret detail")
    assert post(text="Hi").get_json() == {"error": "plain reason"}
