"""Tests for reading a question without a model call (PRD section 9.1)."""

from __future__ import annotations

import pytest

from sfs_assistant.retrieval.entities import (
    ProductMention,
    detect_language,
    expand_with_glossary,
    find_article_numbers,
    find_products,
)

# A small synthetic registry of normalised keys, as the product list would pass it in.
KEYS = frozenset(
    {
        "BS6.1",
        "ASTL50",
        "IFIGC82X40",
        "RP45",
        "RP48",
        "RP48N",
        "DT4.8",
        "ISOFAST",
        "ISOTAK",
    }
)
NUMBERS = frozenset({"1234567", "12345678", "654321"})


def keys_and_variants(mentions: list[ProductMention]) -> list[tuple[str, str | None]]:
    return [(m.key, m.variant) for m in mentions]


# --- find_products: question shapes --------------------------------------------


def test_german_question_with_length_elsewhere_has_no_variant() -> None:
    question = "Welche Länge der BS-6,1 brauche ich für 120 mm Dämmung?"
    mentions = find_products(question, KEYS)
    assert mentions == [ProductMention("BS6.1", None, "BS-6,1", 17, 23)]
    assert question[17:23] == "BS-6,1"


def test_length_after_the_code_separated_by_a_word_has_no_variant() -> None:
    mentions = find_products("Gibt es die BS-6,1 auch in 300 mm?", KEYS)
    assert keys_and_variants(mentions) == [("BS6.1", None)]


def test_size_attached_with_multiplication_sign() -> None:
    question = "Welche Artikelnummer hat BS-6,1×100?"
    mentions = find_products(question, KEYS)
    assert len(mentions) == 1
    assert mentions[0].key == "BS6.1"
    assert mentions[0].variant == "100"
    assert mentions[0].surface == "BS-6,1×100"
    assert question[mentions[0].start : mentions[0].end] == "BS-6,1×100"


def test_code_and_size_written_across_tokens() -> None:
    mentions = find_products("Packungsgrösse von BS 6,1 x 300", KEYS)
    assert keys_and_variants(mentions) == [("BS6.1", "300")]
    assert mentions[0].surface == "BS 6,1 x 300"


def test_code_with_space_and_decimal_across_tokens() -> None:
    mentions = find_products("Is DT 4,8 suitable for steel decks?", KEYS)
    assert keys_and_variants(mentions) == [("DT4.8", None)]
    assert mentions[0].surface == "DT 4,8"


def test_registered_code_ending_in_size_stays_whole() -> None:
    for question in ("Data for IF/IG-C-82×40 please", "Data for IF-IG-C-82x40 please"):
        assert keys_and_variants(find_products(question, KEYS)) == [("IFIGC82X40", None)]


def test_registered_code_ending_in_size_with_extra_size() -> None:
    mentions = find_products("IF/IG-C-82×40×100 in stock?", KEYS)
    assert keys_and_variants(mentions) == [("IFIGC82X40", "100")]


def test_unregistered_full_code_falls_back_to_base_plus_size() -> None:
    mentions = find_products("Data for IF/IG-C-82×40", {"IFIGC82"})
    assert keys_and_variants(mentions) == [("IFIGC82", "40")]


def test_two_products_with_generation_letter() -> None:
    mentions = find_products("Was ist der Unterschied zwischen RP48 und RP48n?", KEYS)
    assert keys_and_variants(mentions) == [("RP48", None), ("RP48N", None)]
    assert [m.surface for m in mentions] == ["RP48", "RP48n"]


def test_three_products_in_order_of_position() -> None:
    mentions = find_products("Compare RP48N, ASTL-50 and RP45.", KEYS)
    assert [m.key for m in mentions] == ["RP48N", "ASTL50", "RP45"]


def test_system_name_lower_case_with_registered_sign() -> None:
    question = "Welche Befestiger gehören zum isofast® System?"
    mentions = find_products(question, KEYS)
    assert keys_and_variants(mentions) == [("ISOFAST", None)]
    assert mentions[0].surface == "isofast"


def test_system_name_with_trademark_sign_and_brackets() -> None:
    mentions = find_products("Gilt das auch für (Isotak™)?", KEYS)
    assert keys_and_variants(mentions) == [("ISOTAK", None)]


def test_question_without_product() -> None:
    assert find_products("Wie hoch ist die Windlast auf einem Flachdach nach ISO 9001?", KEYS) == []


def test_question_with_only_an_article_number() -> None:
    question = "Zu welchem Produkt gehört die Artikelnummer 1234567?"
    assert find_products(question, KEYS) == []
    assert find_article_numbers(question, NUMBERS) == ["1234567"]


@pytest.mark.parametrize("after", [".", ",", "?", ")", "!", ":"])
def test_code_followed_directly_by_punctuation(after: str) -> None:
    question = f"Info zu (RP48N{after} bitte"
    mentions = find_products(question, KEYS)
    assert keys_and_variants(mentions) == [("RP48N", None)]
    assert mentions[0].surface == "RP48N"


@pytest.mark.parametrize("after", [".", ",", "?", ")"])
def test_decimal_code_followed_directly_by_punctuation(after: str) -> None:
    mentions = find_products(f"Länge von BS-6,1{after}", KEYS)
    assert keys_and_variants(mentions) == [("BS6.1", None)]
    assert mentions[0].surface == "BS-6,1"


def test_more_than_four_products_returns_first_four() -> None:
    question = "RP45, RP48, RP48N, BS-6,1, ASTL-50 und isofast"
    mentions = find_products(question, KEYS)
    assert [m.key for m in mentions] == ["RP45", "RP48", "RP48N", "BS6.1"]


def test_max_products_can_be_lowered() -> None:
    assert [m.key for m in find_products("RP45 und RP48", KEYS, max_products=1)] == ["RP45"]


def test_same_product_twice_is_returned_once() -> None:
    mentions = find_products("RP48 oder doch RP48?", KEYS)
    assert keys_and_variants(mentions) == [("RP48", None)]


def test_same_product_with_two_sizes_gives_two_mentions() -> None:
    mentions = find_products("BS-6,1×300 oder BS-6,1×400?", KEYS)
    assert keys_and_variants(mentions) == [("BS6.1", "300"), ("BS6.1", "400")]


def test_unicode_dashes_and_spaces_in_question() -> None:
    mentions = find_products("BS‑6,1 und ASTL–50 und IF/IG-C-82 × 40", KEYS)
    assert keys_and_variants(mentions) == [("BS6.1", None), ("ASTL50", None), ("IFIGC82X40", None)]


def test_no_substring_match_inside_words() -> None:
    # 'RP48' inside a longer alphanumeric word, and 'ISOFAST' split across a comma list.
    assert find_products("Typ XRP48 und RP480", KEYS) == []
    assert find_products("iso, fast", KEYS) == []


def test_list_separated_by_comma_does_not_merge_codes() -> None:
    assert [m.key for m in find_products("RP48,RP48N", KEYS)] == ["RP48", "RP48N"]


def test_empty_question() -> None:
    assert find_products("", KEYS) == []
    assert find_products("   ", KEYS) == []


def test_known_keys_can_be_any_collection() -> None:
    assert [m.key for m in find_products("RP48N?", ["RP48", "RP48N"])] == ["RP48N"]


# --- find_products: size written before a generation letter --------------------------

BOTH_GENERATIONS = frozenset({"FIR20", "FIR20N", "BS6.1", "RP50N"})


def test_infix_size_with_both_generations_known() -> None:
    question = "Die Artikelnummer 1814780 lautet FI-R-20×70n"
    mentions = find_products(question, BOTH_GENERATIONS)
    assert mentions == [ProductMention("FIR20N", "70", "FI-R-20×70n", 33, 44)]
    assert question[33:44] == "FI-R-20×70n"


def test_infix_size_with_only_the_generation_key_known() -> None:
    mentions = find_products("FI-R-20×70n", {"FIR20N"})
    assert keys_and_variants(mentions) == [("FIR20N", "70")]


def test_infix_size_with_only_the_base_known_keeps_the_letter_in_the_variant() -> None:
    mentions = find_products("FI-R-20×70n", {"FIR20"})
    assert keys_and_variants(mentions) == [("FIR20", "70N")]
    assert mentions[0].surface == "FI-R-20×70n"


def test_infix_size_mixed_with_trailing_size() -> None:
    mentions = find_products("RP50×210n und BS-6,1×300", BOTH_GENERATIONS)
    assert keys_and_variants(mentions) == [("RP50N", "210"), ("BS6.1", "300")]
    assert [m.surface for m in mentions] == ["RP50×210n", "BS-6,1×300"]


def test_trailing_size_without_letter_stays_on_the_base() -> None:
    mentions = find_products("FI-R-20×70", BOTH_GENERATIONS)
    assert keys_and_variants(mentions) == [("FIR20", "70")]


@pytest.mark.parametrize("written", ["FI-R-20 x 70n", "FI-R-20×70 n", "FI-R-20 × 70n"])
def test_infix_size_spaced_forms(written: str) -> None:
    mentions = find_products(f"Länge von {written}?", BOTH_GENERATIONS)
    assert keys_and_variants(mentions) == [("FIR20N", "70")]
    assert mentions[0].surface == written


def test_generation_key_alone_still_resolves_whole() -> None:
    assert keys_and_variants(find_products("Gibt es RP50N?", BOTH_GENERATIONS)) == [("RP50N", None)]
    assert keys_and_variants(find_products("Gibt es RP48N?", KEYS)) == [("RP48N", None)]


def test_infix_letter_of_unknown_generation_and_unknown_base_matches_nothing() -> None:
    # Neither 'XY30' nor 'XY30Q' is known, so the whole code is not a product.
    assert find_products("XY-30×70q", BOTH_GENERATIONS) == []


# --- find_article_numbers ----------------------------------------------------------


def test_article_numbers_in_order_without_duplicates() -> None:
    text = "Nummern 12345678, 654321 und nochmals 12345678."
    assert find_article_numbers(text, NUMBERS) == ["12345678", "654321"]


def test_unknown_numbers_are_ignored() -> None:
    assert find_article_numbers("Art.-Nr. 7654321 oder 1234567", NUMBERS) == ["1234567"]


@pytest.mark.parametrize(
    "text",
    [
        "123456789",  # longer digit run contains 1234567 and 12345678
        "01234567",  # eight digits, but not a known number
        "Wert 1.234567",  # decimal part
        "Wert 1234567,5",  # integer part of a decimal
        "Wert 1234567.25",
        "Code AB1234567",  # part of an alphanumeric code
        "12345",  # too short
    ],
)
def test_digits_inside_longer_numbers_do_not_count(text: str) -> None:
    assert find_article_numbers(text, NUMBERS) == []


def test_article_number_followed_by_full_stop_counts() -> None:
    assert find_article_numbers("Artikel 654321.", NUMBERS) == ["654321"]


# --- expand_with_glossary -----------------------------------------------------------

GLOSSARY: dict[str, list[str]] = {
    "tülle": ["sleeve"],
    "länge": ["length"],
    "flachdach": ["flat roof"],
    "befestiger": ["fastener"],
    "dach": ["roof"],
    "pe": ["polyethylene"],
    "abmessung": ["length", "dimension"],
    "toiture plate": ["flat roof"],
}


def test_glossary_finds_terms_inside_german_compounds() -> None:
    question = "Welche Tüllenlänge hat das Tüllensystem?"
    assert expand_with_glossary(question, GLOSSARY) == question + " sleeve length"


def test_glossary_compound_flat_roof_fastener() -> None:
    question = "Welcher Flachdachbefestiger passt?"
    # 'dach' (4 letters) only matches at a word start, so it does not hit inside 'Flachdach'.
    assert expand_with_glossary(question, GLOSSARY) == question + " flat roof fastener"


def test_four_letter_term_matches_at_word_start() -> None:
    question = "Wie wird der Dachrand befestigt?"
    assert expand_with_glossary(question, GLOSSARY) == question + " roof"


def test_short_term_matches_whole_word_only() -> None:
    assert expand_with_glossary("Gibt es Typen mit Pegel?", GLOSSARY) == "Gibt es Typen mit Pegel?"
    question = "Geht das mit PE-Folie?"
    assert expand_with_glossary(question, GLOSSARY) == question + " polyethylene"


def test_glossary_is_case_insensitive() -> None:
    question = "TÜLLE ODER LÄNGE"
    assert expand_with_glossary(question, GLOSSARY) == question + " sleeve length"


def test_each_english_term_added_once() -> None:
    question = "Länge und Abmessung"
    assert expand_with_glossary(question, GLOSSARY) == question + " length dimension"


def test_multi_word_term_with_any_spacing() -> None:
    question = "Fixation pour toiture  plate?"
    assert expand_with_glossary(question, GLOSSARY) == question + " flat roof"


def test_glossary_without_hits_returns_question_unchanged() -> None:
    question = "Which screw for steel decks?"
    assert expand_with_glossary(question, GLOSSARY) == question


def test_original_question_stays_at_start() -> None:
    question = "Tüllenlänge für RP48N?"
    expanded = expand_with_glossary(question, GLOSSARY)
    assert expanded.startswith(question)
    assert expanded == question + " sleeve length"


# --- detect_language ---------------------------------------------------------------


@pytest.mark.parametrize(
    ("question", "language"),
    [
        ("Welche Längen sind für den BS-6,1 Befestiger auf Stahltrapezblech erhältlich?", "de"),
        ("Which lengths of the BS-6,1 fastener are available for steel decks?", "en"),
        ("Quelle est la longueur de la vis BS-6,1 pour une toiture plate en béton?", "fr"),
        ("Quali lunghezze del fissaggio BS-6,1 sono disponibili per il tetto piano?", "it"),
    ],
)
def test_detect_language_of_technical_questions(question: str, language: str) -> None:
    assert detect_language(question) == language


@pytest.mark.parametrize("text", ["", "   ", "BS-6,1", "RP48N 1234567", "IF/IG-C-82×40", "ok?"])
def test_short_or_code_only_input_returns_default(text: str) -> None:
    assert detect_language(text) == "en"
    assert detect_language(text, default="de") == "de"


def test_low_confidence_word_returns_default() -> None:
    # A bare system name gives lingua no clear winner among the four languages.
    assert detect_language("isofast", default="it") == "it"


def test_detect_language_respects_allowed() -> None:
    assert detect_language("Welche Länge hat die Schraube?", allowed=("de",)) == "de"
    assert detect_language("Welche Länge hat die Schraube?", allowed=("DE", "EN")) == "de"


def test_detect_language_is_deterministic() -> None:
    question = "Welche Länge hat RP48N?"
    assert {detect_language(question) for _ in range(5)} == {"de"}
