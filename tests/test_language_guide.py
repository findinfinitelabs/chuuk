"""The home page's language guide: the served file and its copy, and its shape."""
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SERVED = ROOT / "frontend/public/data/grammar/language_guide.json"
COPY = ROOT / "config/data/grammar/language_guide.json"


def test_both_copies_are_the_same():
    assert json.loads(SERVED.read_text()) == json.loads(COPY.read_text())


def test_every_section_has_text_the_page_can_draw():
    sections = json.loads(SERVED.read_text())["sections"]
    assert len({s["id"] for s in sections}) == len(sections) >= 10
    for s in sections:
        assert s["title"] and s["blocks"]
        for b in s["blocks"]:
            kinds = {"text", "table", "examples"} & (set(b) | {b.get("type")})
            assert kinds, (s["id"], b)
            if "rows" in b:
                assert {len(r) for r in b["rows"]} == {len(b["head"] if "head" in b else b["columns"])}


def test_every_example_and_word_links_to_wol():
    for s in json.loads(SERVED.read_text())["sections"]:
        for b in s["blocks"]:
            cited = list(b.get("items", []))
            for row in b.get("rows", []):
                for j in b.get("chuukese", []):
                    if row[j] not in ("", "—") and not row[j].endswith(("-", "‑")):
                        source = b["sources"][row[j]]
                        assert row[j].lower() in source["chuukese"].lower()
                        cited.append(source)
            for c in cited:
                assert c["chuukese"] and c["english"] and c["citation"], (s["id"], c)
                assert c["link"].startswith("https://wol.jw.org/chk/wol/"), (s["id"], c)
                assert c["link_en"].startswith("https://wol.jw.org/en/wol/"), (s["id"], c)
