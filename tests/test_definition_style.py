from src.core import definition_style as ds


def test_clean_result_fixes_what_claude_can_miss():
    r = ds.clean_result(
        {
            "gloss": "his/her friend",
            "form": "chiechi + -an",
            "literal": "",
            "grammar_note": "",
            "see": "",
            "senses": [{"definition": "god’s kingdom, a thing/other", "examples": [{"chuukese": "a", "english": "“hi”"}]}],
            "confidence_pct": 140,
        }
    )
    assert r["gloss"] == "his or her friend"
    assert r["senses"][0]["definition"] == "God's kingdom, a thing or other."
    assert r["senses"][0]["examples"][0]["english"] == "hi"
    assert r["confidence_pct"] == 100
    assert ds.style_problems(r) == []


def test_style_problems_flags_slash_quote_and_missing_full_stop():
    bad = {"gloss": "a/b", "form": "", "literal": "", "senses": [{"definition": "lower case", "examples": []}]}
    found = " ".join(ds.style_problems(bad))
    assert "slash" in found and "capital+full stop" in found


def test_render_definition_numbers_only_several_senses():
    one = [{"definition": "To see."}]
    two = [{"definition": "To see."}, {"definition": "To understand."}]
    assert ds.render_definition(one) == "To see."
    assert ds.render_definition(two) == "1. To see.\n2. To understand."


def test_wol_urls_become_codes_and_back():
    url = "https://wol.jw.org/chk/wol/d/r303/lp-te/1102011098"
    assert ds.url_to_code(url) == "W1102011098"
    assert ds.url_to_code("https://wol.jw.org/en/wol/dsync/r1/lp-e/r303/lp-te/1102023316") == "W1102023316"
    assert ds.codes_in(f"['x', '{url}', '{url}']") == ["W1102011098"]
    assert ds.code_to_urls("W2017123.4")["en"] == "https://wol.jw.org/en/wol/d/r1/lp-e/2017123#p=4"
    assert "wol.jw.org" not in ds.strip_urls(f"see {url} here")


def test_sentence_index_folds_accents_and_prefers_short_phrases_and_verses():
    idx = ds.SentenceIndex()
    idx.add("Ka kúna ewe mwiichen.", "You see the man.", "dictionary example", "phrase")
    idx.add("Kuna fän ekis.", "Short.", "dictionary example", "phrase")
    idx.add("A kúna Jises.", "He saw Jesus.", "John 1:1 NWT", "verse")
    idx.add("Nge ese wor.", "But there is none.", "John 1:2 NWT", "verse")
    found = idx.find("kúna")
    assert [f[2] for f in found] == ["dictionary example", "dictionary example", "John 1:1 NWT"]
    assert idx.find("kuna")[0][0] == "Kuna fän ekis."  # ú and u fold together; shorter first


def test_sentence_entries_are_recognised():
    assert ds.is_sentence_entry({"chuukese_word": "Ren ewe kapas allim, án Kot pwúng a pwááló", "type": "word"})
    assert ds.is_sentence_entry({"chuukese_word": "x", "definition": "Scripture"})
    assert not ds.is_sentence_entry({"chuukese_word": "chá", "type": "word", "definition": "cool down anger"})
