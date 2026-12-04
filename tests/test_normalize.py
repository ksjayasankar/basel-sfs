"""Tests for product code normalisation (PRD sections 5 and 7.4)."""

from __future__ import annotations

import pytest

from sfs_assistant.retrieval.normalize import (
    display_variant,
    generation_base,
    normalize_code,
    split_infix_variant,
    split_size_after_letter,
    split_variant,
)

# --- examples from PRD section 5 ------------------------------------------------


@pytest.mark.parametrize("written", ["BS-6,1", "BS-6.1", "BS-6_1", "bs-6,1", "BS 6,1"])
def test_bs_spellings_share_one_key(written: str) -> None:
    assert normalize_code(written) == "BS6.1"


@pytest.mark.parametrize("written", ["ASTL50", "ASTL-50", "astl-50"])
def test_astl_spellings_share_one_key(written: str) -> None:
    assert normalize_code(written) == "ASTL50"


def test_if_ig_spellings_share_one_key() -> None:
    assert normalize_code("IF/IG-C-82×40") == "IFIGC82X40"
    assert normalize_code("IF-IG-C-82x40") == "IFIGC82X40"


def test_rp48_generations_stay_different_but_related() -> None:
    assert normalize_code("RP48") == "RP48"
    assert normalize_code("RP48n") == "RP48N"
    assert normalize_code("RP48") != normalize_code("RP48n")
    assert generation_base(normalize_code("RP48n")) == ("RP48", "N")
    assert generation_base(normalize_code("RP48")) is None


# --- multiplication signs ----------------------------------------------------------


@pytest.mark.parametrize("written", ["82×40", "82x40", "82X40", "82*40", "82∗40", "82 × 40", "82 x 40", "82 * 40"])
def test_multiplication_between_digits_becomes_x(written: str) -> None:
    assert normalize_code(written) == "82X40"


def test_multiplication_sign_not_between_digits_is_dropped() -> None:
    # '×' is not a letter, so outside a number it is removed like other punctuation.
    assert normalize_code("BS × ") == "BS"
    assert normalize_code("*RP48") == "RP48"


def test_lower_case_x_in_a_name_stays_a_letter() -> None:
    assert normalize_code("Flex-50") == "FLEX50"


@pytest.mark.parametrize(
    "written", ["R50-LN×100", "r50-ln×100", "R50LN*100", "R50-LN∗100", "R50-LN × 100", "R50-LN x 100"]
)
def test_multiplication_after_a_letter_before_a_digit_becomes_x(written: str) -> None:
    # Dropping the sign would glue the size onto the code ('R50LN100').
    assert normalize_code(written) == "R50LNX100"


def test_multiplication_after_a_letter_not_before_a_digit_is_dropped() -> None:
    assert normalize_code("R50-LN×") == "R50LN"
    assert normalize_code("R50-LN × mm") == "R50LNMM"


# --- Unicode ----------------------------------------------------------------------


@pytest.mark.parametrize(
    "written",
    [
        "BS 6,1",  # non-breaking space
        "BS 6,1",  # thin space
        "BS 6,1",  # narrow non-breaking space
        "BS‐6,1",  # hyphen
        "BS‑6,1",  # non-breaking hyphen
        "BS–6,1",  # en dash
        "BS—6,1",  # em dash
        "BS−6,1",  # minus sign
        "ＢＳ－６，１",  # full-width characters, folded by NFKC
    ],
)
def test_unicode_spaces_dashes_and_width_are_folded(written: str) -> None:
    assert normalize_code(written) == "BS6.1"


def test_trademark_signs_are_removed_not_expanded() -> None:
    # NFKC alone would turn '™' into 'TM'; it must disappear instead.
    assert normalize_code("isofast®") == "ISOFAST"
    assert normalize_code("Isotak™") == "ISOTAK"
    assert normalize_code("isoweld℠") == "ISOWELD"


def test_multiplication_sign_survives_nfkc() -> None:
    assert normalize_code("IF/IG-C-82×40") == "IFIGC82X40"
    assert normalize_code("BS-6,1×300") == "BS6.1X300"


# --- points -----------------------------------------------------------------------


@pytest.mark.parametrize("written", ["BS-6,1.", "BS-6,1,", "BS-6,1?", "(BS-6,1)", "BS-6,1.)", ".BS-6,1"])
def test_only_a_point_between_digits_survives(written: str) -> None:
    assert normalize_code(written) == "BS6.1"


def test_full_stop_after_a_letter_code_is_dropped() -> None:
    assert normalize_code("RP48N.") == "RP48N"


def test_decimal_size_keeps_its_point() -> None:
    assert normalize_code("DT-4,8×60") == "DT4.8X60"
    assert normalize_code("4,8×60") == "4.8X60"


# --- empty input and idempotence -----------------------------------------------------


@pytest.mark.parametrize("written", ["", "   ", "\t  ", "-/-", "®"])
def test_empty_or_punctuation_only_gives_empty_key(written: str) -> None:
    assert normalize_code(written) == ""


@pytest.mark.parametrize(
    "written",
    [
        "BS-6,1",
        "BS-6,1×300",
        "IF/IG-C-82×40",
        "isofast®",
        "Isotak™",
        "DT-4,8×60",
        "RP48n.",
        "FI-R-20×70n",
        "R50-LN×100",
        "R50LN*12,5",
        "ＢＳ－６，１",
        "Straße 4,5",
        "",
    ],
)
def test_normalize_is_idempotent(written: str) -> None:
    once = normalize_code(written)
    assert normalize_code(once) == once


# --- split_variant ----------------------------------------------------------------


@pytest.mark.parametrize(
    ("key", "expected"),
    [
        ("BS6.1X300", ("BS6.1", "300")),
        ("BS6.1X100", ("BS6.1", "100")),
        ("BS6.1", ("BS6.1", None)),
        ("ASTL50", ("ASTL50", None)),
        # A pure function always splits; entities.find_products checks the registry first.
        ("IFIGC82X40", ("IFIGC82", "40")),
        ("IFIGC82X40X100", ("IFIGC82X40", "100")),
        # Diameter times length after a prefix: only the last group is split.
        ("DT4.8X60", ("DT4.8", "60")),
        ("AB10X4.8X60", ("AB10X4.8", "60")),
        # A size with a decimal part is kept whole.
        ("BS6.1X12.5", ("BS6.1", "12.5")),
        ("4.8X60", ("4.8", "60")),
        # Nothing before the size, or 'X' after a letter: no split.
        ("X300", ("X300", None)),
        ("FIX50", ("FIX50", None)),
        ("300", ("300", None)),
        ("", ("", None)),
    ],
)
def test_split_variant(key: str, expected: tuple[str, str | None]) -> None:
    assert split_variant(key) == expected


def test_split_variant_after_normalize_of_written_size() -> None:
    assert split_variant(normalize_code("BS-6,1 x 300")) == ("BS6.1", "300")


# --- split_infix_variant ----------------------------------------------------------------


@pytest.mark.parametrize(
    ("key", "expected"),
    [
        ("FIR20X70N", ("FIR20", "70", "N")),
        ("RP50X210N", ("RP50", "210", "N")),
        ("FIR20X70.5N", ("FIR20", "70.5", "N")),  # size with a decimal part
        ("FIR20X70", None),  # no letter after the size: that is split_variant's shape
        ("FIR20X70NN", None),  # two letters after the size
        ("FIR20N", None),  # no size
        ("FIRX70N", None),  # 'X' after a letter
        ("X70N", None),  # nothing before the size
        ("20X70N", None),  # base without a letter
        ("", None),
    ],
)
def test_split_infix_variant(key: str, expected: tuple[str, str, str] | None) -> None:
    assert split_infix_variant(key) == expected


def test_split_infix_variant_after_normalize_of_written_code() -> None:
    assert normalize_code("FI-R-20×70n") == "FIR20X70N"
    assert split_infix_variant(normalize_code("FI-R-20×70n")) == ("FIR20", "70", "N")
    # The trailing-size rule does not apply to this shape.
    assert split_variant("FIR20X70N") == ("FIR20X70N", None)


# --- split_size_after_letter -------------------------------------------------------------


@pytest.mark.parametrize(
    ("key", "expected"),
    [
        ("R50LNX100", ("R50LN", "100")),
        ("R50LNX12.5", ("R50LN", "12.5")),  # size with a decimal part
        ("SP70DXX100", ("SP70DX", "100")),  # a code that ends in X keeps its X
        # Ambiguous shapes split too; entities.find_products checks the registry and the written sign.
        ("SX14", ("S", "14")),
        ("FIX50", ("FI", "50")),
        ("BS6.1X300", None),  # 'X' after a digit: that is split_variant's shape
        ("R50LN", None),  # no size
        ("R50LNX", None),  # no number after the X
        ("X100", None),  # nothing before the size
        ("R50LNX100N", None),  # letter after the size
        ("", None),
    ],
)
def test_split_size_after_letter(key: str, expected: tuple[str, str] | None) -> None:
    assert split_size_after_letter(key) == expected


def test_split_size_after_letter_after_normalize_of_written_code() -> None:
    assert split_size_after_letter(normalize_code("R50-LN×100")) == ("R50LN", "100")
    # split_variant needs a digit before the X, so it leaves this shape alone.
    assert split_variant(normalize_code("R50-LN×100")) == ("R50LNX100", None)


# --- generation_base ------------------------------------------------------------------


@pytest.mark.parametrize(
    ("key", "expected"),
    [
        ("RP48N", ("RP48", "N")),
        ("RP48", None),
        ("RP48NN", None),  # two letters after the digit: not a generation letter
        ("48N", None),  # base without a letter is not a product code
        ("BS6.1", None),
        ("ISOFAST", None),
        ("", None),
    ],
)
def test_generation_base(key: str, expected: tuple[str, str] | None) -> None:
    assert generation_base(key) == expected


# --- display_variant ------------------------------------------------------------------


@pytest.mark.parametrize(
    ("code", "variant", "expected"),
    [
        ("BS-6,1", "300", "BS-6,1×300"),
        ("BS-6,1", None, "BS-6,1"),
        (" ASTL-50 ", "100", "ASTL-50×100"),
        ("BS-6,1", "12.5", "BS-6,1×12,5"),  # decimal style follows the code
        ("BS-6.1", "12.5", "BS-6.1×12.5"),
        ("IF/IG-C-82×40", "100", "IF/IG-C-82×40×100"),
        ("FI-R-20", "70N", "FI-R-20×70N"),  # generation letter kept as given
        ("FI-R-20", "70n", "FI-R-20×70n"),
        ("R50-LN", "100", "R50-LN×100"),  # code that ends in a letter
        ("r50-ln", "12.5", "r50-ln×12.5"),
    ],
)
def test_display_variant(code: str, variant: str | None, expected: str) -> None:
    assert display_variant(code, variant) == expected
