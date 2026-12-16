"""Language generator: build Chuukese sentences from slot patterns.

Follows Chris's sheet "Universal Language Generators". A sentence is a row of
slots, and each level is one of the sheet's tables. Words come from
``language_generator_data.json``; each carries the source of its English.
A noun's ``kinds`` say what can be done with it, and a verb lists the kinds it
accepts: a person carries a book, not a post office. Wanting takes a thing; a
place needs an action (mochen ... feilo ngeni, level 6), as in real Chuukese text.
A noun's ``traits`` say which descriptions suit it.

The present markers (Ua, Ka, A...) cover past and present in Chuukese, so a
past time such as naneu (yesterday) turns the English into the past.

Levels:
    1  Subject + Verb + ewe + Noun
    2  + Description
    3  + Tense: present, future, about to (epwele), perfect (fen), usually (kan) or negative
    4  Subject + Verb + ewe + Where + Description + When
    5  Subject + Verb + ewe + Noun or Where + Description + fitifengen me + With
    6  Subject + Verb + Link + Infinitive + Preposition + ewe + Place + Time

The patterns follow how real sentences are built, counted in
docs/CHUUKESE_SENTENCE_PATTERNS.md. Level 6 links the two verbs by the first
verb's ``frames``: mochen feilo (want to go), sani le feilo (like to go), lúkú
pwe upwe feilo (believe that I will go), mochen om kopwe feilo (want you to go).
"""
from __future__ import annotations

import json
import os
import random
from typing import Any, Dict, List, Optional, Tuple

LEVELS = {
    1: "Subject, verb, the noun",
    2: "Adds a description",
    3: "Adds tense: future, perfect, negative",
    4: "Where and when",
    5: "Together with (fitifengen me) someone",
    6: "Want to do something, somewhere, sometime",
}
# soon: upwele, "about to"; habit: ua kan, "usually"
TENSES = ("present", "future", "soon", "perfect", "habit", "negative")
WORD_LISTS = {
    "verbs": "Verb",
    "place_verbs": "Verb with a place",
    "nouns": "Noun",
    "descriptions": "Description",
    "times": "When",
    "companions": "With",
    "noun_subjects": "Subject",
    "want_verbs": "Verb before an infinitive",
    "infinitives": "Infinitive",
    "prepositions": "Preposition",
    "destinations": "Place",
    "want_times": "Time",
}

_DATA_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "language_generator_data.json")
with open(_DATA_PATH, encoding="utf-8") as _fh:
    _data: Dict[str, Any] = json.load(_fh)


def data() -> Dict[str, Any]:
    return _data


def _slot(role: str, chk: str, en: str) -> Dict[str, str]:
    return {"role": role, "chuukese": chk, "english": en}


def _capitalise(text: str) -> str:
    return text[:1].upper() + text[1:] if text else text


def _share(a: dict, b: dict) -> bool:
    return bool(set(a["kinds"]) & set(b["kinds"]))


def _fits(description: dict, noun: dict) -> bool:
    return description["trait"] in noun["traits"]


def _third(phrase: str) -> str:
    """Third person singular of the first word: 'go to' -> 'goes to'."""
    head, _, rest = phrase.partition(" ")
    if head.endswith("y") and head[-2] not in "aeiou":
        head = head[:-1] + "ies"
    elif head.endswith(("s", "sh", "ch", "x", "o")):
        head += "es"
    else:
        head += "s"
    return f"{head} {rest}".strip()


def _verb_en(person: dict, verb: dict, tense: str, past: bool = False) -> str:
    """English verb group, e.g. 'does not want' or, with a past time, 'went to'."""
    base, third = verb["en"], person["en_third"]
    if tense == "future":
        return f"will {base}"
    if tense == "soon":
        return f"{'am' if person['id'] == '1sg' else 'is' if third else 'are'} about to {base}"
    if tense == "habit":
        return f"usually {_third(base) if third else base}"
    if tense == "negative":
        return f"{'did' if past else 'does' if third else 'do'} not {base}"
    if past:
        return verb["past"]
    if tense == "perfect":
        return f"{'has' if third else 'have'} {verb['past_participle']}"
    return _third(base) if third else base


def _noun_en(noun: dict, description: Optional[dict]) -> str:
    """'the red truck', 'the friend from America' or 'Bethel'."""
    if not description:
        return noun["en"] if noun.get("name") else f"the {noun['en']}"
    the = "" if noun.get("name") else "the "
    if description.get("after"):
        return f"{the}{noun['en']} {description['en']}"
    return f"{the}{description['en']} {noun['en']}"


def _result(level: int, person: dict, tense: str, slots: List[dict], english: List[str]) -> Dict[str, Any]:
    return {
        "level": level,
        "person": person["id"],
        "tense": tense,
        "chuukese": _capitalise(" ".join(s["chuukese"] for s in slots if s["chuukese"])) + ".",
        "english": _capitalise(" ".join(x for x in english if x)) + ".",
        "slots": slots,
    }


def build_sentence(
    level: int,
    rng: random.Random,
    person_id: Optional[str] = None,
    tense: Optional[str] = None,
) -> Dict[str, Any]:
    """One generated sentence. Raises ValueError for an unknown level, person or tense."""
    if level not in LEVELS:
        raise ValueError(f"level must be one of {sorted(LEVELS)}")
    if tense and tense not in TENSES:
        raise ValueError(f"tense must be one of {TENSES}")
    d = data()
    person = None
    if person_id:
        person = next((p for p in d["persons"] if p["id"] == person_id), None)
        if person is None:
            raise ValueError(f"unknown person: {person_id}")
    if level == 6:
        return _want_to(person, rng, tense)
    person = person or rng.choice(d["persons"])
    use_tense = (tense or rng.choice(TENSES)) if level >= 3 else "present"

    verbs = {4: d["place_verbs"], 5: [v for v in d["verbs"] + d["place_verbs"] if not v.get("state")]}.get(level, d["verbs"])
    # no one is "about to know" something
    verb = rng.choice([v for v in verbs if not (use_tense == "soon" and v.get("state"))])
    noun = rng.choice([n for n in d["nouns"] if _share(n, verb)])
    description = rng.choice([x for x in d["descriptions"] if _fits(x, noun)]) if level >= 2 else None

    when = None
    if level == 4:
        # Only the future markers (Upwe, Kopwe...) go with tomorrow; Ua and Use are past or present.
        # "About to" and "usually" go with neither a past time nor a future one.
        skip = {"future": ["past"], "soon": ["past", "future"], "habit": ["past", "future"]}.get(use_tense, ["future"])
        when = rng.choice([t for t in d["times"] if not any(t.get(x) for x in skip)])
    verb_en = _verb_en(person, verb, use_tense, bool(when and when.get("past")))
    noun_en = _noun_en(noun, description)

    article = "" if noun.get("name") else noun.get("article", "ewe")
    noun_slot = _slot("Where" if level == 4 else "Noun", noun["chk"], noun["en"])
    slots = [
        _slot("Subject", person[use_tense], person["en"]),
        _slot("Verb", verb["chk"], verb_en),
        _slot("ewe", article, "the" if article else ""),
        noun_slot,
    ]
    if description:
        desc_slot = _slot("Description", description["chk"], description["en"])
        # ewe imw mi watte, but ewe kukkun imw
        slots.insert(3 if description.get("before") else 4, desc_slot)
    english = [person["en"], verb_en, noun_en]
    if when:
        slots.append(_slot("When", when["chk"], when["en"]))
        english.append(when["en"])
    if level == 5:
        who = rng.choice(d["companions"])
        slots.append(_slot("With", f"{d['with']['chk']} {who['chk']}", f"{d['with']['en']} {who['en']}"))
        english.append(f"{d['with']['en']} {who['en']}")
    return _result(level, person, use_tense, slots, english)


def _link(frame: str, person: dict, doer: dict, negative: bool) -> Tuple[str, str]:
    """What joins a wanting verb to the next verb, in Chuukese and English."""
    if frame == "direct":
        return "", "to"
    if frame == "le":
        return "le", "to"
    if frame == "own":
        return person["poss"], "to"
    if frame == "other":
        return f"{doer['poss']} {doer['inf_future']}", f"{doer['en_object']} to"
    marker = person["inf_negative" if negative else "inf_future"]
    if frame == "pwe":
        return f"pwe {marker}", f"that {person['en'].split(' (')[0]} will{' not' if negative else ''}"
    return f"{person['poss']} {marker}", "not to" if negative else "to"


def _place(place: dict) -> Tuple[str, str]:
    if place.get("no_ewe"):
        return place["chk"], place["en"]
    return f"ewe {place['chk']}", f"the {place['en']}"


def _want_to(person: Optional[dict], rng: random.Random, tense: Optional[str]) -> Dict[str, Any]:
    """'Ua mochen feilo ngeni ewe sitowa ikkenai': I want to go to the store today."""
    d = data()
    by_id = {p["id"]: p for p in d["persons"]}
    who = None
    if person is None and rng.random() < 0.4:
        who = rng.choice(d["noun_subjects"])
        person = by_id["3pl" if who.get("plural") else "3sg"]
    person = person or rng.choice(d["persons"])

    negative = tense == "negative" if tense else rng.random() < 0.25
    want = rng.choice(d["want_verbs"])
    frame = rng.choice(want["frames"])
    doer = person
    if frame == "other":
        # someone else acts; "we" wanting "us", or "you" wanting "you all", is no one else
        doer = rng.choice([p for p in d["persons"] if p["id"][0] != person["id"][0]])
    # pwe and the marker say "that I will not"; the other links negate the wanting: Use mochen
    negate_main = negative and frame not in ("pwe", "marker")
    subject_chk = person["negative" if negate_main else "present"]
    subject_en = person["en"]
    if who:
        subject_chk, subject_en = f"{who['chk']} {subject_chk.lower()}", who["en"]

    # "meet together" needs more than one person
    act = rng.choice([a for a in d["infinitives"] if doer["plural"] or not a.get("together")])
    prep = rng.choice([p for p in d["prepositions"] if p["id"] in act["preps"]])
    places = [p for p in d["destinations"] if _share(p, prep) and p["chk"] not in want.get("never", [])]
    place = rng.choice(places)
    # before, after or during an event already says when; only a day can be added
    when = rng.choice([t for t in d["want_times"] if t.get("day") or prep["id"] not in ("before", "after", "during")])

    link, link_en = _link(frame, person, doer, negative)
    place_chk, place_en = _place(place)
    if prep.get("pair"):  # lefilen ewe sitowa me ewe bank
        other_chk, other_en = _place(rng.choice([p for p in places if p is not place]))
        place_chk, place_en = f"{place_chk} me {other_chk}", f"{place_en} and {other_en}"
    act_chk, act_en = act["chk"], act["en"]
    if act.get("object"):  # kuna needs the thing that is seen
        thing = rng.choice([n for n in d["nouns"] if "portable" in n["kinds"]])
        act_chk, act_en = f"{act_chk} ewe {thing['chk']}", f"{act_en} the {thing['en']}"
    slots = [
        _slot("Subject", subject_chk, subject_en),
        _slot("Verb", want["chk"], _verb_en(person, want, "negative" if negate_main else "present")),
        _slot("Link", link, link_en),
        _slot("Infinitive", act_chk, act_en),
        _slot("Preposition", prep["chk"], prep["en"]),
        _slot("Place", place_chk, place_en),
        _slot("Time", when["chk"], when["en"]),
    ]
    return _result(6, person, "negative" if negative else "future", slots, [s["english"] for s in slots])


def generate(
    level: int,
    count: int = 10,
    seed: Optional[int] = None,
    person_id: Optional[str] = None,
    tense: Optional[str] = None,
) -> List[Dict[str, Any]]:
    """``count`` distinct sentences (up to 50), repeatable with a seed."""
    count = max(1, min(int(count), 50))
    rng = random.Random(seed)
    out: List[Dict[str, Any]] = []
    seen = set()
    for _ in range(count * 20):
        s = build_sentence(level, rng, person_id, tense)
        if s["chuukese"] in seen:
            continue
        seen.add(s["chuukese"])
        out.append(s)
        if len(out) >= count:
            break
    return out


def words() -> List[Dict[str, str]]:
    """Every word in use, with its English, source and dictionary entry.

    ``missing`` lists the words the dictionary does not have.
    """
    out, seen = [], set()
    for p in data()["persons"]:
        for field in p.get("inferred", []):
            out.append({"slot": "Link", "chuukese": p[field], "english": p["en"], "sheet": "", "dictionary": "", "missing": [], "source": "inferred"})
    for person in data()["persons"]:
        out.append({"slot": "Subject, about to", "chuukese": person["soon"], "english": person["en"], "sheet": "", "dictionary": "", "missing": [], "source": "WOL"})
    for key, slot in WORD_LISTS.items():
        for w in data()[key]:
            mark = (slot, w["chk"], w["en"])
            if w["chk"] and mark not in seen:
                seen.add(mark)
                out.append({"slot": slot, "chuukese": w["chk"], "english": w["en"], "sheet": w.get("sheet", ""), "dictionary": w["entry"], "missing": w["missing"], "source": w["source"]})
    return out
