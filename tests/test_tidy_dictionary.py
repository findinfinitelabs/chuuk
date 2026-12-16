"""Rules used to tidy dictionary entries: numbers and the person named by an ending."""
from scripts.tidy_dictionary import in_words, value, wrong_person


def test_numbers_add_up_only_from_attested_words():
    assert value("fépúkú walik me wanu / wálú") == 488
    assert value("engol me ulungat / unungat / únúngat") == 13
    assert value("ruu ngúnú me eú / ew") is None  # ngúnú is in no stored text
    assert value("tiwepúkú time me wonu / onu") is None
    assert (in_words(85), in_words(643), in_words(1000)) == ("eighty-five", "six hundred forty-three", "one thousand")


def test_endings_name_the_person():
    assert wrong_person("saanikem", "like him/her") == "like us (exclusive)"
    assert wrong_person("saanikemi", "like us") == "like you (plural)"
    assert wrong_person("saanikich", "like us (incl.)") is None
    assert wrong_person("lólileniesinikem", "he is worried about") == ""


def test_corrected_definitions_name_the_right_person():
    from scripts.apply_dictionary_review import english_for, meaning_for

    assert english_for("ningeringeriitikem", "furious with him, furious with her") == "furious with us (exclusive)"
    assert meaning_for("attolakemi", "To watch us, including the person spoken to.") == "To watch you, said to two or more people."
    assert meaning_for("attolakich", "To watch them.") == "To watch us, including the person spoken to."
