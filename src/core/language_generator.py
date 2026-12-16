"""Language generator: build Chuukese sentences from slot patterns.

Follows Chris's sheet "Universal Language Generators". A sentence is a row of
slots (Subject, Verb, "ewe" Noun, Description, Where, When, With "ren"), and
each level of the sheet adds slots. Every slot is filled from a small word list
in ``language_generator_data.json``, so the sentences are grammatical in shape
but may be silly in meaning ("possible sentences", as the sheet says).

Each result carries its slots, so the page can show the sheet's columns, and an
English rendering built from the same slots.

Levels:
    1  Subject + Verb + ewe + Noun
    2  + Description (mi + adjective, or from/in a place)
    3  + Tense: present, future (-pwe), perfect (fen) or negative
    4  + Where and When
    5  + With (ren + companion)
    6  Want-to: Subject + want + (a)n/ai + upwe + action + ewe noun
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
    4: "Adds where and when",
    5: "Adds with (ren) a companion",
    6: "Want to do something",
}
TENSES = ("present", "future", "perfect", "negative")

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


def _verb_phrase_en(person: dict, verb: dict, tense: str) -> str:
    """English verb group for a person and tense, e.g. 'does not want'."""
    base, third = verb["en"], person["en_third"]
    if tense == "future":
        return f"will {base}"
    if tense == "perfect":
        return f"{'has' if third else 'have'} {verb['past_participle']}"
    if tense == "negative":
        return f"{'does' if third else 'do'} not {base}"
    return f"{base}s" if third else base


def _noun_en(noun: dict, description: Optional[dict]) -> str:
    """'the red truck' or 'the friend from America'."""
    if description and description["kind"] == "adjective":
        return f"the {description['en']} {noun['en']}"
    if description:
        return f"the {noun['en']} {description['en']}"
    return f"the {noun['en']}"


def subject_form(person: dict, tense: str) -> str:
    return person[tense]


def build_sentence(
    level: int,
    rng: random.Random,
    person_id: Optional[str] = None,
    tense: Optional[str] = None,
) -> Dict[str, Any]:
    """One generated sentence. Raises ValueError for an unknown level, person or tense."""
    if level not in LEVELS:
        raise ValueError(f"level must be one of {sorted(LEVELS)}")
    d = data()
    persons = d["persons"]
    if person_id:
        person = next((p for p in persons if p["id"] == person_id), None)
        if person is None:
            raise ValueError(f"unknown person: {person_id}")
    else:
        person = rng.choice(persons)
    if tense and tense not in TENSES:
        raise ValueError(f"tense must be one of {TENSES}")

    if level == 6:
        return _want_to(person, rng, tense)

    use_tense = (tense or rng.choice(TENSES)) if level >= 3 else "present"
    verb = rng.choice(d["verbs"])
    noun = rng.choice(d["nouns"])
    description = rng.choice(d["descriptions"]) if level >= 2 else None

    slots = [
        _slot("Subject", subject_form(person, use_tense), person["en"]),
        _slot("Verb", verb["chk"], _verb_phrase_en(person, verb, use_tense)),
        _slot("ewe", "ewe", ""),
        _slot("Noun", noun["chk"], _noun_en(noun, description)),
    ]
    if description:
        slots.append(_slot("Description", description["chk"], ""))
    english = [person["en"], _verb_phrase_en(person, verb, use_tense), _noun_en(noun, description)]

    if level >= 4:
        place, when = rng.choice(d["places"]), rng.choice(d["times"])
        slots.append(_slot("Where", place["chk"], place["en"]))
        slots.append(_slot("When", when["chk"], when["en"]))
        english += [place["en"], when["en"]]
    if level >= 5:
        who = rng.choice(d["companions"])
        slots.append(_slot("With", f"ren {who['chk']}", f"with {who['en']}"))
        english.append(f"with {who['en']}")

    chuukese = " ".join(s["chuukese"] for s in slots)
    return {
        "level": level,
        "person": person["id"],
        "tense": use_tense,
        "chuukese": _capitalise(chuukese) + ".",
        "english": _capitalise(" ".join(english)) + ".",
        "slots": slots,
    }


def _want_to(person: dict, rng: random.Random, tense: Optional[str]) -> Dict[str, Any]:
    """'Ua mochen ai upwe feilo ngeni ewe imw': I want to go to the house."""
    d = data()
    negative = tense == "negative" if tense else rng.random() < 0.25
    want = rng.choice(d["want_verbs"])
    action = rng.choice(d["wanted_actions"])
    noun = rng.choice(d["nouns"])
    marker = f"{person['poss']} {person['inf_negative' if negative else 'inf_future']}"
    third = person["en_third"]
    want_en = f"{want['en']}s" if third else want["en"]
    action_en = f"not {action['en']}" if negative else action["en"]

    slots = [
        _slot("Subject", person["present"], person["en"]),
        _slot("Verb", want["chk"], want_en),
        _slot("Infinitive marker", marker, "to"),
        _slot("Infinitive", action["chk"], action_en),
        _slot("ewe", "ewe", ""),
        _slot("Noun", noun["chk"], f"the {noun['en']}"),
    ]
    chuukese = " ".join(s["chuukese"] for s in slots)
    return {
        "level": 6,
        "person": person["id"],
        "tense": "negative" if negative else "future",
        "chuukese": _capitalise(chuukese) + ".",
        "english": _capitalise(f"{person['en']} {want_en} to {action_en} the {noun['en']}") + ".",
        "slots": slots,
    }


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


def inferred_notes() -> List[str]:
    """Words that are not on Chris's sheet, so a speaker should check them."""
    notes = []
    for p in data()["persons"]:
        for field in p.get("inferred", []):
            notes.append(f"{p['en']}: {field} = {p[field]}")
    return notes
