"""The Database page: rows in memory, search, and the evidence for a word."""
import re
import time

import pytest

from src.core import entry_browser as eb
from src.core import word_evidence as we
from src.database import entry_rows as er

ROWS = [
    {"_id": 1, "_collection": "dictionary_entries", "chuukese_word": "péchékkúl", "english_translation": "strong, firm", "type": "word", "grammar": "adjective", "definition": "Having strength.", "created_date": None},
    {"_id": 2, "_collection": "dictionary_entries", "chuukese_word": "apéchékkúla", "english_translation": "strengthen", "type": "word", "grammar": "verb", "definition_senses": [{"definition": "To make strong.", "examples": []}, {"definition": "To encourage.", "examples": []}]},
    {"_id": 3, "_collection": "phrases", "chuukese_sentence": "A péchékkúl.", "english_translation": "It is strong.", "type": "sentence"},
]


def words(found):
    return [eb.chuukese(r) for r in found[0]]


def test_search_ignores_accents_and_puts_the_word_itself_first():
    assert words(eb.browse(ROWS, search="pechekkul"))[0] == "péchékkúl" and eb.browse(ROWS, search="pechekkul")[1] == 3
    assert words(eb.browse(ROWS, search="strong", exact=True)) == []
    assert words(eb.browse(ROWS, search="Strengthen", exact=True)) == ["apéchékkúla"]
    assert words(eb.browse(ROWS, search="strong"))[0] == "péchékkúl"


def test_special_characters_in_a_search_are_plain_text():
    assert eb.browse(ROWS, search="(") == ([], 0)


def test_filters_and_pages():
    assert words(eb.browse(ROWS, type_="word", grammar="verb")) == ["apéchékkúla"]
    assert words(eb.browse(ROWS, type_="sentence")) == ["A péchékkúl."]
    found, total = eb.browse(ROWS, page=2, limit=2)
    assert total == 3 and [eb.chuukese(r) for r in found] == ["A péchékkúl."]
    assert words(eb.browse(ROWS, sort_by="grammar"))[-1] == "A péchékkúl."


def test_senses_fall_back_to_the_definition():
    assert [s["definition"] for s in eb.senses(ROWS[1])] == ["To make strong.", "To encourage."]
    assert eb.senses(ROWS[0]) == [{"definition": "Having strength.", "examples": []}]
    assert eb.senses(ROWS[2]) == []


def test_an_edited_definition_becomes_senses_and_keeps_unchanged_examples():
    before = [{"definition": "To see.", "examples": [{"chuukese": "x", "english": "y"}]}, {"definition": "To find.", "examples": []}]
    got = eb.senses_from_text("1. To see.\n2. To experience something.", before)
    assert [s["definition"] for s in got] == ["To see.", "To experience something."] and got[0]["examples"]
    assert eb.senses_from_text("To see 2. things.") == [{"definition": "To see 2. things.", "examples": []}]
    assert eb.senses_from_text("") == []


class Cursor(list):
    def sort(self, *_):
        return Cursor(sorted(self, key=lambda r: r["_id"]))

    def limit(self, n):
        return Cursor(self[:n])


class Collection:
    def __init__(self, rows):
        self.rows, self.reads, self.fail = {r["_id"]: r for r in rows}, 0, 0

    def find(self, q, _projection):
        self.reads += 1
        if self.fail:
            self.fail -= 1
            raise RuntimeError("Error=16500, RetryAfterMs=1")
        want = q.get("_id", {})
        return Cursor(dict(r) for i, r in self.rows.items() if ("$gt" not in want or i > want["$gt"]) and ("$in" not in want or i in want["$in"]))


@pytest.fixture
def store(tmp_path, monkeypatch):
    monkeypatch.setattr(er, "_dir", lambda: tmp_path)
    db = {"dictionary_entries": Collection([{"_id": f"a{i:04}", "chuukese_word": f"w{i}"} for i in range(900)]), "phrases": Collection([])}
    return db, lambda: er.EntryRows(lambda: db, pause=0)


def test_pages_cost_no_reads_after_the_first(store):
    db, make = store
    rows = make()
    assert len(rows.rows()) == 900
    reads = db["dictionary_entries"].reads
    for _ in range(20):
        rows.rows()
    assert db["dictionary_entries"].reads == reads == 3


def test_a_second_worker_takes_the_first_ones_copy(store):
    db, make = store
    make().rows()
    reads = db["dictionary_entries"].reads
    assert len(make().rows()) == 900 and db["dictionary_entries"].reads == reads


def test_every_worker_sees_an_edit_by_reading_one_row(store):
    db, make = store
    one, two = make(), make()
    one.rows(), two.rows()
    col = db["dictionary_entries"]
    col.rows["a0001"]["chuukese_word"] = "edited"
    del col.rows["a0002"]
    er.note("dictionary_entries", ["a0001", "a0002"])
    reads = col.reads
    for rows in (one, two):
        got = {r["_id"]: r["chuukese_word"] for r in rows.rows()}
        assert got["a0001"] == "edited" and "a0002" not in got
    assert col.reads == reads + 2


def test_throttling_is_waited_out(store):
    db, make = store
    db["dictionary_entries"].fail = 2
    assert len(make().rows()) == 900


def test_old_rows_are_served_while_new_ones_are_read(store):
    db, make = store
    rows = make()
    rows.rows()
    rows._at = time.time() - er.TTL - 1
    db["dictionary_entries"].fail = 1
    assert len(rows.rows()) == 900


def test_the_listener_notes_writes_by_id(store):
    class Event:
        command_name = "update"
        command = {"update": "dictionary_entries", "updates": [{"q": {"_id": "a0001"}, "u": {}}, {"q": {"x": 1}, "u": {}}]}

    er.WriteListener().started(Event())
    lines = er._journal().read_text().splitlines()
    assert [line.split("\t")[1:] for line in lines] == [["dictionary_entries", "str:a0001"], ["dictionary_entries", "*"]]


def test_headword_forms():
    assert we.headword_forms("eú / ew") == ["eú", "ew"]
    assert we.headword_forms("ina (1)") == ["ina"]
    assert we.headword_forms("kúna", ["küna"]) == ["kúna", "küna"]


def test_evidence_has_both_testaments_spellings_and_a_sentence():
    r = we.for_word("kúna")
    forms = {s["form"]: s for s in r["spellings"]}
    assert forms["kúna"]["count"] and forms["küna"]["count"] and forms["kuna"]["kind"] == "without accents"
    for part, first in (("old_testament", 1), ("new_testament", 40)):
        assert r[part]["count"] and len(r[part]["refs"]) == 5 and r[part]["verse"]["chuukese"]
        assert all(int(v["link"].split("v=")[1].split(":")[0]) >= first for v in r[part]["refs"])
    assert r["example"]["link"].startswith("https://wol.jw.org/chk/") and "kúna" in r["example"]["chuukese"].lower()
    assert r["search"] == "https://wol.jw.org/chk/wol/s/r303/lp-te?q=k%C3%BAna"


def test_a_look_alike_is_not_evidence():
    assert "cha" not in {s["form"] for s in we.for_word("chá")["spellings"] if s["count"]}  # cha is blood


def test_unknown_word_still_gets_its_spellings():
    r = we.for_word("zzúz")
    assert r["example"] is None and r["old_testament"] is None and {s["form"] for s in r["spellings"]} == {"zzúz", "zzuz", "zzüz"}


def test_wol_search_uses_the_spelling_the_site_prints(monkeypatch):
    monkeypatch.setattr(we, "_load", lambda: {"wór": {"wol_form": "wor"}, "kúna": {}})
    assert we.wol_spelling("wór") == "wor" and we.wol_spelling("kúna") == "kúna"
    assert we.wol_search_url(we.wol_spelling("wór")).endswith("q=wor")


def test_database_routes_answer_from_memory(monkeypatch):
    import app as app_module

    client = app_module.app.test_client()
    signed_in(client, "user")
    monkeypatch.setattr(app_module, "_wol_counts", lambda: {"péchékkúl": 1234})
    monkeypatch.setattr(app_module.entry_rows, "rows", lambda: ROWS)
    body = client.get("/api/database/entries?search=pechekkul&limit=5").get_json()
    assert body["entries"][0]["wol"]["count"] == 1234 and body["entries"][0]["senses"]
    assert client.get("/api/database/evidence").status_code == 400

    def busy():
        raise RuntimeError("16500 TooManyRequests")

    monkeypatch.setattr(app_module.entry_rows, "rows", busy)
    failed = client.get("/api/database/entries")
    assert failed.status_code == 503 and "busy" in failed.get_json()["error"] and "16500" not in failed.get_data(as_text=True)


def signed_in(client, role):
    with client.session_transaction() as s:
        s.update(logged_in=True, user_role=role, user_email="t@example.com")


def test_changing_the_dictionary_needs_a_login(monkeypatch):
    from unittest.mock import MagicMock

    import app as app_module

    db = MagicMock()
    monkeypatch.setattr(app_module, "dict_db", db)
    monkeypatch.setattr(app_module.entry_rows, "rows", lambda: ROWS)
    url = "/api/database/entries"
    calls = [("post", url), ("put", f"{url}/1"), ("delete", f"{url}/1"), ("post", "/api/database/import")]
    visitor = app_module.app.test_client()
    assert [getattr(visitor, m)(u, json={"chuukese_word": "x"}).status_code for m, u in calls] == [401] * 4

    user = app_module.app.test_client()
    signed_in(user, "user")
    assert [getattr(user, m)(u, json={"chuukese_word": "x"}).status_code for m, u in calls] == [403] * 4  # "x" exists in the mock
    db.dictionary_collection.update_one.assert_not_called()
    db.dictionary_collection.delete_one.assert_not_called()


def test_the_edit_form_saves_numbered_senses(monkeypatch):
    from unittest.mock import MagicMock

    import app as app_module

    db = MagicMock()
    db._normalize_grammar.side_effect = lambda g: g
    db.dictionary_collection.update_one.return_value.matched_count = 1
    monkeypatch.setattr(app_module, "dict_db", db)
    monkeypatch.setattr(app_module.entry_rows, "rows", lambda: ROWS)
    client = app_module.app.test_client()
    signed_in(client, "translator")
    sent = {
        "chuukese_word": "kúna", "english_translation": "see", "grammar": "verb", "grammar_modifier": "transitive", "see_also": "", "literal": "",
        "senses": [{"definition": "to see", "examples": [{"chuukese": "Ka kúner?", "english": "Do you see them?"}, {"chuukese": " "}]}, {"definition": "To find."}, {"definition": ""}],
    }
    assert client.put("/api/database/entries/1", json=sent).status_code == 200
    saved = db.dictionary_collection.update_one.call_args[0][1]["$set"]
    assert saved["definition"] == "1. To see.\n2. To find." and saved["grammar_modifier"] == "transitive"
    assert saved["definition_senses"][0]["examples"] == [{"chuukese": "Ka kúner?", "english": "Do you see them?"}]


def test_sorting_by_wol_count_puts_uncounted_words_last():
    uses = {"péchékkúl": 5, "apéchékkúla": 9}
    found = lambda down: [w for w in words(eb.browse(ROWS, sort_by="wol", descending=down, uses=lambda r: uses.get(eb.chuukese(r))))]  # noqa: E731
    assert found(False) == ["apéchékkúla", "péchékkúl", "A péchékkúl."] and found(True)[:2] == ["péchékkúl", "apéchékkúla"]


def test_every_route_needs_a_login_unless_listed():
    import app as app_module

    visitor = app_module.app.test_client()
    opened = []
    for rule in app_module.app.url_map.iter_rules():
        path = re.sub(r"<[^>]+>", "x", rule.rule)
        for method in rule.methods - {"HEAD", "OPTIONS"}:
            listed = path in app_module.PUBLIC_API or path.startswith(app_module.PUBLIC_API_PREFIXES)
            if (path.startswith("/api/") or method != "GET") and not listed:
                if visitor.open(path, method=method).status_code != 401:
                    opened.append((method, path))
    assert opened == []
    assert visitor.get("/api/version").status_code == 200

    user = app_module.app.test_client()
    signed_in(user, "user")
    for path in ("/api/ocr/process", "/ocr/reprocess", "/api/publications", "/api/publications/x/upload", "/train_helsinki", "/train_ollama"):
        assert user.post(path).status_code == 403, path


def test_suggestions_take_chuukese_or_english_and_leave_sentences_last():
    def offered(text, **kw):
        return [s["chuukese"] for s in eb.suggest(ROWS, text, **kw)]

    assert offered("pechek") == ["péchékkúl", "A péchékkúl."]
    assert offered("STRONG") == ["péchékkúl", "A péchékkúl."] and offered("stren") == ["apéchékkúla"]
    assert offered("firm") == ["péchékkúl"]
    assert offered("trong") == [] and offered(" ") == [] and offered("(") == []
    assert offered("strong", limit=1) == ["péchékkúl"]


def test_suggestions_offer_each_word_once_with_its_meanings():
    rows = [{"chuukese_word": "Wa", "english_translation": "canoe", "type": "word"}, {"chuukese_word": "wa", "english_translation": "vehicle", "type": "word"},
            {"chuukese_word": "wa", "english_translation": "Canoe", "type": "word"}, {"chuukese_word": "wax", "english_translation": "x", "search_direction": "en_to_chk"}]
    assert [(s["chuukese"], s["english"]) for s in eb.suggest(rows, "wa")] == [("Wa", "canoe; vehicle")]


def test_lookup_puts_the_word_first_and_keeps_each_meaning_once():
    assert [r["chuukese_word"] for r in eb.lookup(ROWS + [{**ROWS[0], "_id": 9}], "pechekkul", limit=2)] == ["péchékkúl", "apéchékkúla"]
    assert [r["chuukese_word"] for r in eb.lookup(ROWS, "pechekkul", exact=True)] == ["péchékkúl"]
    assert eb.lookup(ROWS, " ") == []


def test_lookup_and_suggest_routes(monkeypatch):
    from unittest.mock import MagicMock

    import app as app_module

    db, rows = MagicMock(), MagicMock()
    db.search_word.return_value = []
    rows.rows.return_value = ROWS
    monkeypatch.setattr(app_module, "dict_db", db)
    monkeypatch.setattr(app_module, "entry_rows", rows)
    client = app_module.app.test_client()
    assert client.get("/api/database/suggest?q=pe").status_code == 401
    signed_in(client, "user")
    assert client.get("/api/database/suggest?q=firm").get_json()["suggestions"] == [{"chuukese": "péchékkúl", "english": "strong, firm", "grammar": "adjective", "type": "word"}]
    assert client.get("/api/lookup?word=firm").get_json()["results"][0]["_id"] == "1"
    db.search_word.assert_not_called()

    rows.ready.return_value = False  # still being read: no waiting
    rows.rows.side_effect = AssertionError("must not wait for the read")
    assert client.get("/api/database/suggest?q=pe").get_json() == {"suggestions": [], "ready": False}
    assert client.get("/api/lookup?word=firm").status_code == 200
    db.search_word.assert_called_once()
    rows.warm.assert_called()


def test_saved_analyses_get_the_current_definitions():
    blocks = [
        {"dictionary": {"péchékkúl": {"entry_id": "1", "english": "strong", "definition": "old"}, "x": {"entry_id": "77", "definition": "kept"}, "y": {"english": "no id"}},
         "phrases": {"a pechekkul": {"text": "A Péchékkúl", "definition": ""}}},
        {},
    ]
    eb.freshen(blocks, ROWS + [{"_id": 8, "chuukese_phrase": "a péchékkúl", "definition": "It has strength."}])
    words = blocks[0]["dictionary"]
    assert words["péchékkúl"]["definition"] == "Having strength." and words["péchékkúl"]["english"] == "strong"
    assert words["x"]["definition"] == "kept" and words["y"] == {"english": "no id"}
    assert blocks[0]["phrases"]["a pechekkul"]["definition"] == "It has strength."


def test_the_word_index_is_reused_while_it_is_fresh(monkeypatch):
    from datetime import datetime, timezone

    import app as app_module

    index = {"by_norm": {}}
    monkeypatch.setattr(app_module, "_similar_index_cache", {"index": index, "timestamp": datetime.now(timezone.utc)})
    assert app_module._get_similarity_index() is index
