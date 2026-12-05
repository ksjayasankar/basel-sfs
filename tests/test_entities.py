"""Tests for reading a question without a model call (PRD section 9.1)."""

from __future__ import annotations

import pytest

from sfs_assistant.retrieval.entities import (
    ProductMention,
    code_keys_in_text,
    code_shaped_tokens,
    code_stem,
    detect_language,
    expand_with_glossary,
    find_article_numbers,
    find_products,
    find_unknown_codes,
    has_code_shape,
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


# --- find_products: numbers after a code are not part of the size -------------------


def test_numbers_after_a_sized_code_are_not_joined_into_the_size() -> None:
    text = "BS-6,1×300 300 2156413"
    mentions = find_products(text, KEYS)
    assert mentions == [ProductMention("BS6.1", "300", "BS-6,1×300", 0, 10)]
    assert find_article_numbers(text, {"2156413"}) == ["2156413"]


def test_german_question_with_quantity_after_sized_code() -> None:
    mentions = find_products("Gibt es BS-6,1×100 100 Stück pro Karton?", KEYS)
    assert keys_and_variants(mentions) == [("BS6.1", "100")]
    assert mentions[0].surface == "BS-6,1×100"


def test_english_question_with_quantity_after_sized_code() -> None:
    mentions = find_products("Is BS-6,1×100 100 pieces per box, or BS 6,1 x 300 50 pieces?", KEYS)
    assert keys_and_variants(mentions) == [("BS6.1", "100"), ("BS6.1", "300")]
    assert [m.surface for m in mentions] == ["BS-6,1×100", "BS 6,1 x 300"]


def test_flattened_table_row_with_three_codes_and_their_numbers() -> None:
    keys = KEYS | {"FIR20N", "R50LN"}
    row = "BS-6,1×300 300 2156413 R50-LN×100 100 2156414 FI-R-20×70n 70 1814780"
    mentions = find_products(row, keys)
    assert keys_and_variants(mentions) == [("BS6.1", "300"), ("R50LN", "100"), ("FIR20N", "70")]
    assert [m.surface for m in mentions] == ["BS-6,1×300", "R50-LN×100", "FI-R-20×70n"]
    assert find_article_numbers(row, {"2156413", "2156414", "1814780"}) == ["2156413", "2156414", "1814780"]


def test_code_without_size_followed_by_numbers_has_no_variant() -> None:
    assert keys_and_variants(find_products("RP48N 100 1234567", KEYS)) == [("RP48N", None)]
    assert keys_and_variants(find_products("BS-6,1 300 1234567", KEYS)) == [("BS6.1", None)]


@pytest.mark.parametrize("written", ["BS-6,1×300 400", "BS-6,1×300-400", "BS-6,1×300 - 400", "BS-6,1×300/400"])
def test_size_is_one_number_never_two(written: str) -> None:
    mentions = find_products(written, KEYS)
    assert keys_and_variants(mentions) == [("BS6.1", "300")]
    assert mentions[0].surface == "BS-6,1×300"


def test_decimal_size_still_joins() -> None:
    assert keys_and_variants(find_products("BS-6,1×12,5 100", KEYS)) == [("BS6.1", "12.5")]


def test_spaced_multiplication_between_numbers_still_joins() -> None:
    mentions = find_products("IF/IG-C-82 × 40 × 100 200", KEYS)
    assert keys_and_variants(mentions) == [("IFIGC82X40", "100")]
    assert mentions[0].surface == "IF/IG-C-82 × 40 × 100"


# A key whose spelling may hold two numbers separated by a space or a dash.
SPACED_KEYS = frozenset({"AB1020", "E32025M6"})


def test_known_key_with_a_space_between_numbers_matches_whole() -> None:
    assert keys_and_variants(find_products("Gibt es AB 10 20?", SPACED_KEYS)) == [("AB1020", None)]
    assert keys_and_variants(find_products("E320-25-M6 und E320 25 M6", SPACED_KEYS)) == [("E32025M6", None)]


def test_known_key_with_a_space_between_numbers_plus_one_size() -> None:
    mentions = find_products("AB 10 20×300 300 1234567", SPACED_KEYS)
    assert keys_and_variants(mentions) == [("AB1020", "300")]
    assert mentions[0].surface == "AB 10 20×300"


def test_numbers_after_a_spaced_known_key_are_not_a_size() -> None:
    mentions = find_products("AB 10 20 300", SPACED_KEYS)
    assert keys_and_variants(mentions) == [("AB1020", None)]
    assert mentions[0].surface == "AB 10 20"


def test_numbers_across_a_space_never_form_a_size_of_a_shorter_key() -> None:
    # 'AB10' plus a size would need the size '20' and '300' joined across spaces; there is no sign either.
    assert keys_and_variants(find_products("AB 10 20 300", {"AB10"})) == [("AB10", None)]
    assert keys_and_variants(find_products("AB 10×20 300", {"AB10"})) == [("AB10", "20")]


# --- find_products: size after a code that ends in a letter ------------------------

LETTER_KEYS = frozenset({"R50", "R50LN", "RP48N", "BS6.1", "SX", "SX14", "SP70D", "SP70DX", "HEX9X80", "HEX9"})


@pytest.mark.parametrize(
    "written", ["R50-LN×100", "R50-LN x 100", "R50-LN x100", "R50LN*100", "r50-ln×100", "R50-LN × 100"]
)
def test_size_after_code_ending_in_a_letter(written: str) -> None:
    mentions = find_products(f"Artikelnummer für {written}?", LETTER_KEYS)
    assert keys_and_variants(mentions) == [("R50LN", "100")]
    assert mentions[0].surface == written


def test_size_after_code_ending_in_a_letter_in_german_question() -> None:
    mentions = find_products("Welche Artikelnummer hat R50-LN×100 und wie viele sind im Karton?", LETTER_KEYS)
    assert keys_and_variants(mentions) == [("R50LN", "100")]


def test_size_after_code_ending_in_a_letter_in_english_question() -> None:
    mentions = find_products("Which drill bit fits R50-LN x 100 compared with RP48N×200 in 100 pcs?", LETTER_KEYS)
    assert keys_and_variants(mentions) == [("R50LN", "100"), ("RP48N", "200")]
    assert [m.surface for m in mentions] == ["R50-LN x 100", "RP48N×200"]


def test_decimal_size_after_code_ending_in_a_letter() -> None:
    assert keys_and_variants(find_products("R50-LN×12,5", LETTER_KEYS)) == [("R50LN", "12.5")]


def test_size_after_letter_needs_a_known_base() -> None:
    assert find_products("XY-LN×100", LETTER_KEYS) == []


def test_numbers_after_a_letter_code_size_are_not_joined() -> None:
    mentions = find_products("R50-LN x 100 100 Stück", LETTER_KEYS)
    assert keys_and_variants(mentions) == [("R50LN", "100")]
    assert mentions[0].surface == "R50-LN x 100"


def test_known_key_ending_in_x_and_digits_wins() -> None:
    # 'SX14' is a key; it is not 'S' plus a size, nor 'SX' plus a size.
    assert keys_and_variants(find_products("SX14", LETTER_KEYS | {"S"})) == [("SX14", None)]
    assert keys_and_variants(find_products("SX 14", LETTER_KEYS)) == [("SX14", None)]
    assert keys_and_variants(find_products("SX14×100", LETTER_KEYS)) == [("SX14", "100")]
    # A registered code that ends in a size stays whole even when its base is known.
    assert keys_and_variants(find_products("HEX9×80", LETTER_KEYS)) == [("HEX9X80", None)]
    assert keys_and_variants(find_products("HEX9×80×100", LETTER_KEYS)) == [("HEX9X80", "100")]


def test_letter_x_inside_a_code_is_not_a_size_marker() -> None:
    # 'SP-70-DX' is a key; its X is not the sign before a size of 'SP-70-D'.
    assert keys_and_variants(find_products("SP-70-DX 100", LETTER_KEYS)) == [("SP70DX", None)]
    # Glued: 'SP70DX' is known, so the X belongs to the code and no size marker was written.
    assert keys_and_variants(find_products("SP-70-DX100", LETTER_KEYS)) == [("SP70DX", None)]
    assert keys_and_variants(find_products("SP-70-DX×100", LETTER_KEYS)) == [("SP70DX", "100")]
    assert keys_and_variants(find_products("SP-70-DX x 100", LETTER_KEYS)) == [("SP70DX", "100")]
    assert keys_and_variants(find_products("SP-70-D x 100", LETTER_KEYS)) == [("SP70D", "100")]


@pytest.mark.parametrize("written", ["R50-LNx100", "r50lnx100", "R50LNx100", "R50-LN-x100", "R50-LNX100"])
def test_x_glued_to_a_letter_code_is_a_size_marker(written: str) -> None:
    # 'R50' is another product; the longer known key 'R50LN' must win, with the size.
    mentions = find_products(f"Info {written} bitte", LETTER_KEYS)
    assert keys_and_variants(mentions) == [("R50LN", "100")]
    assert mentions[0].surface == written


def test_x_glued_to_a_letter_code_in_german_question() -> None:
    question = "Welche Bohrtiefe braucht der R50-LNx100 im Vergleich zum R50?"
    assert keys_and_variants(find_products(question, LETTER_KEYS)) == [("R50LN", "100"), ("R50", None)]


def test_x_glued_to_a_letter_code_in_english_question() -> None:
    question = "What is the article number of r50lnx100 in a box of 100 pieces?"
    mentions = find_products(question, LETTER_KEYS)
    assert keys_and_variants(mentions) == [("R50LN", "100")]
    assert mentions[0].surface == "r50lnx100"


@pytest.mark.parametrize(
    ("written", "expected"),
    [
        ("SP-70-DX", [("SP70DX", None)]),
        ("SP70DX", [("SP70DX", None)]),
        ("SP-70-D", [("SP70D", None)]),
        ("SP-70-DX100", [("SP70DX", None)]),
        ("SP70DX100", [("SP70DX", None)]),
        ("SP-70-DX 100", [("SP70DX", None)]),
        ("SP-70-DX×100", [("SP70DX", "100")]),
        ("SP-70-DX x 100", [("SP70DX", "100")]),
        ("SP-70-DX x100", [("SP70DX", "100")]),
        ("SP-70-D×100", [("SP70D", "100")]),
        ("SP-70-D x 100", [("SP70D", "100")]),
        ("SP-70-D x100", [("SP70D", "100")]),
        # Glued x after 'D': the longer known key 'SP70DX' wins, and no size was marked.
        ("SP-70-Dx100", [("SP70DX", None)]),
    ],
)
def test_code_and_the_same_code_with_x_both_known(written: str, expected: list[tuple[str, str | None]]) -> None:
    assert keys_and_variants(find_products(f"Gibt es {written}?", LETTER_KEYS)) == expected


def test_known_keys_with_x_and_digits_stay_whole_with_glued_x() -> None:
    assert keys_and_variants(find_products("HEX9x80 und HEX9×80", LETTER_KEYS)) == [("HEX9X80", None)]
    assert keys_and_variants(find_products("SX14", LETTER_KEYS)) == [("SX14", None)]


AB_KEYS = frozenset({"AB", "ABX"})


@pytest.mark.parametrize(
    ("written", "expected"),
    [
        ("ABx100", [("ABX", None)]),  # glued x: 'ABX' is a known key, so it wins
        ("ABX", [("ABX", None)]),
        ("AB", [("AB", None)]),
        ("ABX×100", [("ABX", "100")]),
        ("ABX x 100", [("ABX", "100")]),
        ("AB×100", [("AB", "100")]),
        ("AB x 100", [("AB", "100")]),  # an x apart from the letters is a size marker
        ("AB-x100", [("AB", "100")]),
        ("ABX 100", [("ABX", None)]),
    ],
)
def test_made_up_keys_ab_and_abx(written: str, expected: list[tuple[str, str | None]]) -> None:
    assert keys_and_variants(find_products(f"Typ {written} bitte", AB_KEYS)) == expected


def test_x_glued_to_a_letter_needs_a_known_code_before_it() -> None:
    # Neither 'XY' nor 'XYX' is known.
    assert find_products("XYx100", LETTER_KEYS | AB_KEYS) == []


def test_unknown_code_with_x_does_not_split_into_known_shorter_key() -> None:
    # 'SX7' is unknown; 'S' is not a key and 'SX' has no written size sign.
    assert find_products("SX7", LETTER_KEYS) == []


def test_generation_letter_code_with_size_after_letter() -> None:
    assert keys_and_variants(find_products("RP48n×100", LETTER_KEYS)) == [("RP48N", "100")]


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


# --------------------------------------------------------------------------- codes that name no product
#
# Invented codes only. QZ-7,5 and QR-20n stand for registry products; ZQ, WV and XK are codes nobody has.

UNKNOWN_KEYS = frozenset({"QZ7.5", "QR20N", "QVTA"})


def unknown(text: str, present: frozenset[str] = frozenset(), limit: int = 3) -> list[str]:
    return [token.surface for token in find_unknown_codes(text, UNKNOWN_KEYS, present, limit=limit)]


@pytest.mark.parametrize("key", ["QZ7.5", "ZQ12", "WVK123X40", "XKVT9", "QZ7.5X40N"])
def test_code_shape_accepts_letters_then_a_short_number(key: str) -> None:
    assert has_code_shape(key)


@pytest.mark.parametrize(
    "key",
    [
        "M8",  # thread size: one letter
        "A470",  # strength class: one letter
        "S235JR",  # steel grade: one letter
        "4.8X38",  # dimension: starts with a digit
        "50MM",  # quantity with unit
        "12.05.2026",  # date
        "1234567",  # article number
        "QVTA",  # no digit
        "ABCDEF12",  # six letters before the number: a word, not a prefix
        "ETA120183",  # digit groups of an approval number joined into one long run
    ],
)
def test_code_shape_rejects_technical_tokens(key: str) -> None:
    assert not has_code_shape(key)


def test_code_shaped_tokens_strip_punctuation_and_keep_the_spelling() -> None:
    tokens = code_shaped_tokens("Passt (ZQ-12,5×40) oder zq-9?")
    assert [(t.surface, t.key) for t in tokens] == [("ZQ-12,5×40", "ZQ12.5X40"), ("zq-9", "ZQ9")]
    assert "Passt (ZQ-12,5×40) oder zq-9?"[tokens[0].start : tokens[0].end] == "ZQ-12,5×40"


@pytest.mark.parametrize(
    "text",
    [
        "Nr.123 bitte",  # a point between letters and digits is no code connector
        "Fläche in mm² oder mm2",  # superscript digit; one lower-case atom
        "zq12 klein geschrieben",  # one atom, all lower case: cannot be told from a unit or word
        "ZQ 12 mit Leerzeichen",  # two tokens: neither has the shape alone
        "M8 und A4-70 und 4,8×38 mm am 12.05.2026",
        "mail an a@zq12.ch",
    ],
)
def test_code_shaped_tokens_skip_what_is_not_written_like_a_code(text: str) -> None:
    assert code_shaped_tokens(text) == []


def test_code_stem_drops_letters_after_the_last_digit() -> None:
    assert code_stem("QR20N") == "QR20"
    assert code_stem("ZQ12MM") == "ZQ12"
    assert code_stem("QZ7.5") == "QZ7.5"
    assert code_stem("QVTA") == "QVTA"


def test_code_keys_in_text_join_atoms_like_the_reader() -> None:
    keys = code_keys_in_text("Typ ZQ 12 und WV-7,5×40n sowie Länge 300 mm, M8.")
    assert {"ZQ12", "WV7.5", "WV7.5X40N", "WV7.5X40"} <= keys
    assert "M8" not in keys  # one-letter prefix
    assert not any(key.startswith("SOWIE") for key in keys)  # 'sowie Länge 300': ten letters before the number


def test_code_keys_in_text_stop_at_a_line_break_and_a_table_bar() -> None:
    keys = code_keys_in_text("| ZQ | 12 |\nWV\n7")
    assert "ZQ12" not in keys and "WV7" not in keys


@pytest.mark.parametrize(
    "text",
    [
        "Welche Länge hat QZ-7,5?",
        "Welche Länge hat QZ 7,5?",  # space instead of a hyphen
        "Welche Länge hat qz-7.5?",  # lower case, point as decimal sign
        "Welche Länge hat QZ7,5?",
        "Welche Länge hat QZ-7,5×40?",  # with a size
        "Welche Länge hat QZ-7,5 x 40 mm?",
        "Was ist QR-20×70n?",  # size before the generation letter
        "Was ist QR-20N?",
        "Was ist QR-20?",  # generation letter left out
        "Was ist QR-20 mm?",
        "Was ist QZ-7,5mm?",  # unit glued to a real code
    ],
)
def test_spellings_of_a_real_code_are_never_unknown(text: str) -> None:
    assert unknown(text) == []


def test_a_code_nobody_has_is_unknown() -> None:
    assert unknown("Welche Länge hat ZQ-12?") == ["ZQ-12"]
    assert unknown("Welche Länge hat ZQ-12×80?") == ["ZQ-12×80"]


def test_a_code_on_a_page_is_not_unknown() -> None:
    present = frozenset(code_keys_in_text("Zubehör: ZQ 12 und WV-3n"))
    assert unknown("Welche Länge hat ZQ-12?", present) == []
    assert unknown("Welche Länge hat ZQ-12×80?", present) == []  # base on a page, size added
    assert unknown("Passt WV-3?", present) == []  # page writes it with a generation letter


def test_unknown_next_to_a_real_product_and_in_question_order() -> None:
    assert unknown("Ist ZQ-12 wie QZ-7,5 oder XK-40?") == ["ZQ-12", "XK-40"]


def test_unknown_codes_are_capped_and_given_once() -> None:
    assert unknown("ZQ-12, zq-12, XK-40, WV-77, ZQ-31", limit=3) == ["ZQ-12", "XK-40", "WV-77"]
    assert unknown("ZQ-12", limit=0) == []


# --- find_products: a one-letter word after a size (retrieval.size_letter_across_space) ----------

ONLY_BASE = frozenset({"AB4.8", "CD5"})


def test_letter_across_space_default_keeps_the_old_reading() -> None:
    mentions = find_products("Lunghezza di AB-4,8×120 e AB-4,8×220?", ONLY_BASE)
    assert keys_and_variants(mentions) == [("AB4.8", "120E"), ("AB4.8", "220")]
    assert mentions[0].surface == "AB-4,8×120 e"


def test_letter_across_space_off_drops_the_word() -> None:
    question = "Lunghezza di AB-4,8×120 e AB-4,8×220?"
    mentions = find_products(question, ONLY_BASE, size_letter_across_space=False)
    assert keys_and_variants(mentions) == [("AB4.8", "120"), ("AB4.8", "220")]
    assert [m.surface for m in mentions] == ["AB-4,8×120", "AB-4,8×220"]
    assert question[mentions[0].start : mentions[0].end] == "AB-4,8×120"


@pytest.mark.parametrize(
    "question",
    [
        "Länge von AB-4,8×120 u AB-4,8×220?",  # de (a one-letter word as written in short notes)
        "Is it AB-4,8×120 a AB-4,8×220 or both?",  # en
        "Longueur de AB-4,8×120 a AB-4,8×220 ou y AB-4,8×220?",  # fr
        "Lunghezza di AB-4,8×120 o AB-4,8×220?",  # it
        "Lunghezza di AB-4,8×120 e AB-4,8×220?",  # it
        "Lunghezza di AB-4,8 × 120 a AB-4,8×220?",  # spaced sign
    ],
)
def test_one_letter_words_in_four_languages(question: str) -> None:
    off = find_products(question, ONLY_BASE, size_letter_across_space=False)
    assert keys_and_variants(off)[:2] == [("AB4.8", "120"), ("AB4.8", "220")]
    assert not off[0].surface[-1].isalpha()
    on = find_products(question, ONLY_BASE)
    assert on[0].variant is not None and on[0].variant[-1].isalpha()  # the old reading, unchanged


def test_letter_glued_to_the_size_is_still_kept() -> None:
    assert keys_and_variants(find_products("FI-R-20×70n", {"FIR20"}, size_letter_across_space=False)) == [
        ("FIR20", "70N")
    ]
    assert keys_and_variants(find_products("AB-4,8×120e und AB-4,8×220", ONLY_BASE, size_letter_across_space=False)) == [
        ("AB4.8", "120E"),
        ("AB4.8", "220"),
    ]


def test_base_plus_letter_known_still_resolves_across_a_space() -> None:
    # Rule 3: the registry knows the key with the letter, so the spaced letter is a generation letter.
    mentions = find_products("Länge von FI-R-20×70 n?", BOTH_GENERATIONS, size_letter_across_space=False)
    assert keys_and_variants(mentions) == [("FIR20N", "70")]
    assert mentions[0].surface == "FI-R-20×70 n"


def test_full_key_written_with_spaces_still_resolves() -> None:
    # Rule 1: a registered key that itself ends in a size and a letter.
    keys = ONLY_BASE | {"CD5X60E"}
    mentions = find_products("Gibt es CD-5×60 e?", keys, size_letter_across_space=False)
    assert keys_and_variants(mentions) == [("CD5X60E", None)]
    assert mentions[0].surface == "CD-5×60 e"
    assert keys_and_variants(find_products("Gibt es CD-5×80 e?", keys, size_letter_across_space=False)) == [
        ("CD5", "80")
    ]


def test_letter_across_space_setting_default() -> None:
    from sfs_assistant.config import load_settings

    settings = load_settings(load_env_file=False)
    # The shipped default since 5 December 2026: the registry decides about a letter written apart.
    assert settings.retrieval.size_letter_across_space is False
    assert settings.with_overrides("retrieval.size_letter_across_space=true").retrieval.size_letter_across_space is True


# Registered sizes (key, size) as the index spells them; sizes with a letter are written '90B'.
SIZES = frozenset({("AB4.8", "120"), ("AB4.8", "220"), ("AB4.8", "90B"), ("AB4.8", "90"), ("CD5", "120"), ("CD5", "120E")})


def test_registered_size_with_a_spaced_letter_is_kept() -> None:
    for written in ("AB-4,8×90 B", "AB-4,8 x 90 b"):
        mentions = find_products(f"Länge von {written}?", ONLY_BASE, size_letter_across_space=False, registered_sizes=SIZES)
        assert keys_and_variants(mentions) == [("AB4.8", "90B")]
        assert mentions[0].surface == written


def test_unregistered_size_letter_is_dropped_with_registered_sizes() -> None:
    mentions = find_products(
        "Lunghezza di AB-4,8×120 e AB-4,8×220?", ONLY_BASE, size_letter_across_space=False, registered_sizes=SIZES
    )
    assert keys_and_variants(mentions) == [("AB4.8", "120"), ("AB4.8", "220")]
    assert mentions[0].surface == "AB-4,8×120"
    # Without the pairs the letter is never kept, even for a registered size.
    assert keys_and_variants(find_products("AB-4,8×90 B", ONLY_BASE, size_letter_across_space=False)) == [("AB4.8", "90")]


def test_word_after_a_size_that_is_also_registered_with_that_letter() -> None:
    # Accepted cost: both 120 and 120E are registered, so the word 'e' after 'CD-5×120' cannot be told
    # from the letter of the size 120E, and the letter is kept.
    mentions = find_products("Lunghezza di CD-5×120 e CD-5×80?", ONLY_BASE, size_letter_across_space=False, registered_sizes=SIZES)
    assert keys_and_variants(mentions) == [("CD5", "120E"), ("CD5", "80")]


def test_registered_sizes_are_ignored_with_the_setting_true() -> None:
    question = "Lunghezza di AB-4,8×120 e AB-4,8×90 B?"
    assert find_products(question, ONLY_BASE, registered_sizes=SIZES) == find_products(question, ONLY_BASE)
    assert keys_and_variants(find_products(question, ONLY_BASE, registered_sizes=SIZES)) == [
        ("AB4.8", "120E"),
        ("AB4.8", "90B"),
    ]
