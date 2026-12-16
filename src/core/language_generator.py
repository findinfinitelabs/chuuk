"""Language generator: build Chuukese sentences from slot patterns.

Follows Chris's sheet "Universal Language Generators". A sentence is a row of
slots, and each level is one of the sheet's tables. Words come from
``language_generator_data.json``; each carries the source of its English.
Slots are only paired when their ``kinds`` agree (an empty house, not an empty
friend), but the meaning can still be silly: "possible sentences", as the sheet
says.

The present markers (Ua, Ka, A...) cover past and present in Chuukese, so a
past time such as naneu (yesterday) turns the English into the past.

Levels:
    1  Subject + Verb + ewe + Noun
    2  + Description
    3  + Tense: present, future, perfect (fen) or negative
    4  Subject + Verb + ewe + Where + Description + When
    5  Subject + Verb + ewe + Noun or Where + Description + ren + With
    6  Subject + Verb + Infinitive marker + Infinitive + Preposition + ewe + Place + Time
"""
from __future__ import annotations

import json
import os
import random
from typing import Any, Dict, List, Optional

LEVELS = {
    1: "Subject, verb, the noun",
    2: "Adds a description",
    3: "Adds tense: future, perfect, negative",
    4: "Where and when",
    5: "With (ren) someone",
    6: "Want to do something, somewhere, sometime",
}
TENSES = ("present", "future", "perfect", "negative")
WORD_LISTS = {
    "verbs": "Verb",
    "place_verbs": "Verb with a place",
    "nouns": "Noun",
    "descriptions": "Description",
    "times": "When",
    "companions": "With (ren)",
    "noun_subjects": "Subject",
    "want_verbs": "Verb before an infinitive",
    "infinitives": "Infinitive",
    "prepositions": "Preposition",
    "destinations": "Place",
    "want_times": "Time",
}

_DATA_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "language_generator_data.json")
_data: Optional[Dict[str, Any]] = None


def data() -> Dict[str, Any]:
    global _data
    if _data is None:
        with open(_DATA_PATH, encoding="utf-8") as fh:
            _data = json.load(fh)
    return _data


def _slot(role: str, chk: str, en: str) -> Dict[str, str]:
    return {"role": role, "chuukese": chk, "english": en}


def _capitalise(text: str) -> str:
    return text[:1].upper() + text[1:] if text else text


def _share(a: dict, b: dict) -> bool:
    return bool(set(a["kinds"]) & set(b["kinds"]))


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
        "chuukese": _capitalise(" ".join(s["chuukese"] for s in slots)) + ".",
        "english": _capitalise(" ".join(english)) + ".",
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

    verbs = {4: d["place_verbs"], 5: d["verbs"] + d["place_verbs"]}.get(level, d["verbs"])
    verb = rng.choice(verbs)
    noun = rng.choice([n for n in d["nouns"] if _share(n, verb)])
    description = rng.choice([x for x in d["descriptions"] if _share(x, noun)]) if level >= 2 else None

    when = None
    if level == 4:
        skip = {"future": "past", "perfect": "future"}.get(use_tense)
        when = rng.choice([t for t in d["times"] if not (skip and t.get(skip))])
    verb_en = _verb_en(person, verb, use_tense, bool(when and when.get("past")))
    noun_en = _noun_en(noun, description)

    slots = [
        _slot("Subject", person[use_tense], person["en"]),
        _slot("Verb", verb["chk"], verb_en),
        _slot("ewe", "ewe", "the"),
        _slot("Where" if level == 4 else "Noun", noun["chk"], noun["en"]),
    ]
    if description:
        slots.append(_slot("Description", description["chk"], description["en"]))
    english = [person["en"], verb_en, noun_en]
    if when:
        slots.append(_slot("When", when["chk"], when["en"]))
        english.append(when["en"])
    if level == 5:
        who = rng.choice(d["companions"])
        slots.append(_slot("With", f"ren {who['chk']}", f"with {who['en']}"))
        english.append(f"with {who['en']}")
    return _result(level, person, use_tense, slots, english)


def _want_to(person: Optional[dict], rng: random.Random, tense: Optional[str]) -> Dict[str, Any]:
    """'Ua mochen ai upwe feilo ngeni ewe sitowa ikkenai': I want to go to the store today."""
    d = data()
    by_id = {p["id"]: p for p in d["persons"]}
    subject_chk = subject_en = None
    if person is None and rng.random() < 0.4:
        who = rng.choice(d["noun_subjects"])
        person = by_id["3pl" if who.get("plural") else "3sg"]
        subject_chk, subject_en = f"{who['chk']} {person['present'].lower()}", who["en"]
    person = person or rng.choice(d["persons"])
    subject_chk, subject_en = subject_chk or person["present"], subject_en or person["en"]

    negative = tense == "negative" if tense else rng.random() < 0.25
    want, act = rng.choice(d["want_verbs"]), rng.choice(d["infinitives"])
    prep = rng.choice([p for p in d["prepositions"] if p["id"] in act["preps"]])
    place = rng.choice([p for p in d["destinations"] if _share(p, prep)])
    when = rng.choice(d["want_times"])

    marker = f"{person['poss']} {person['inf_negative' if negative else 'inf_future']}"
    want_en = _third(want["en"]) if person["en_third"] else want["en"]
    if want["frame"] == "that":
        pronoun = person["en"].split(" (")[0]
        marker_en = f"that {pronoun} will{' not' if negative else ''}"
    else:
        marker_en = "not to" if negative else "to"
    act_en = act["en"]
    place_en = place["en"] if place.get("no_ewe") else f"the {place['en']}"
    prep_en = prep["en"]

    slots = [
        _slot("Subject", subject_chk, subject_en),
        _slot("Verb", want["chk"], want_en),
        _slot("Infinitive marker", marker, marker_en),
        _slot("Infinitive", act["chk"], act_en),
        _slot("Preposition", prep["chk"], prep_en),
        _slot("Place", place["chk"] if place.get("no_ewe") else f"ewe {place['chk']}", place_en),
        _slot("Time", when["chk"], when["en"]),
    ]
    english = [s["english"] for s in slots]
    return _result(6, person, "negative" if negative else "future", slots, english)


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
    """Every word in use, with its English, dictionary spelling and source."""
    out, seen = [], set()
    for p in data()["persons"]:
        for field in p.get("inferred", []):
            out.append({"slot": "Infinitive marker", "chuukese": p[field], "english": p["en"], "dictionary": "", "source": "inferred"})
    for key, slot in WORD_LISTS.items():
        for w in data()[key]:
            mark = (slot, w["chk"], w["en"])
            if mark not in seen:
                seen.add(mark)
                out.append({"slot": slot, "chuukese": w["chk"], "english": w["en"], "dictionary": w.get("dict", ""), "source": w["source"]})
    return out
