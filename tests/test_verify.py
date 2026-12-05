"""Tests for the citation check and the number check (PRD 9.5)."""

from __future__ import annotations

import pytest

from sfs_assistant.answer.schema import ContextDocument, ContextPage, UsedPage
from sfs_assistant.answer.verify import (
    digit_count,
    extract_numbers,
    normalise_number,
    resolve_used_pages,
    unsupported_numbers,
)

MIN_DIGITS = 3


def make_doc(doc_id: int, pages: list[ContextPage], **kwargs: object) -> ContextDocument:
    return ContextDocument.model_validate(
        {"doc_id": doc_id, "title": "Sheet Q-7", "doc_type": "product_sheet", "pages": pages, **kwargs}
    )


# --------------------------------------------------------------------------- citations


def test_unknown_short_id_and_unknown_page_removed() -> None:
    d1 = make_doc(10, [ContextPage(page=2, text="a"), ContextPage(page=3, text="b")])
    d2 = make_doc(20, [ContextPage(page=7, text="c")])
    used = [
        UsedPage(doc="D1", page=2),
        UsedPage(doc="D3", page=2),  # no third document
        UsedPage(doc="D2", page=2),  # D2 did not contribute page 2
        UsedPage(doc=" d2 ", page=7),  # spacing and case are tolerated
        UsedPage(doc="10", page=2),  # real ids were never shown to the model
    ]
    valid, removed = resolve_used_pages(used, [d1, d2])
    assert [(doc.doc_id, page) for doc, page in valid] == [(10, 2), (20, 7)]
    assert [(u.doc, u.page) for u in removed] == [("D3", 2), ("D2", 2), ("10", 2)]


def test_no_documents_means_every_citation_removed() -> None:
    valid, removed = resolve_used_pages([UsedPage(doc="D1", page=1)], [])
    assert valid == [] and len(removed) == 1


# --------------------------------------------------------------------------- number tokens


@pytest.mark.parametrize(("token", "digits"), [("12,5", 3), ("6,1", 2), ("2156413", 7), ("1'000", 4)])
def test_digits_counted_without_separators(token: str, digits: int) -> None:
    assert digit_count(token) == digits


def test_range_is_two_numbers() -> None:
    assert extract_numbers("300–700 U/min") == ["300", "700"]
    assert extract_numbers("1000-3000 rpm") == ["1000", "3000"]


def test_numbers_glued_to_units_and_signs() -> None:
    assert extract_numbers("A-6,1×300, 300mm, x120") == ["6,1", "300", "300", "120"]


def test_decimal_comma_and_point_equal() -> None:
    assert normalise_number("12,5") == normalise_number("12.5") == "12.5"


def test_thousands_separators_dropped() -> None:
    assert extract_numbers("1'000 and 2 500") == ["1'000", "2 500"]
    assert normalise_number("1'000") == "1000"


# --------------------------------------------------------------------------- number check


def check(answer: str, page_text: str, *, question: str = "", native: str | None = None, **doc_kwargs: object) -> list[str]:
    document = make_doc(1, [ContextPage(page=2, text=page_text, text_native=native)], **doc_kwargs)
    return unsupported_numbers(
        answer, question=question, valid=[(document, 2)], documents=[document], min_digits=MIN_DIGITS
    )


def test_supported_numbers_pass() -> None:
    assert check("Länge 300 mm, Nummer 2156413.", "| 300 | 2156413 |") == []


def test_unsupported_number_reported_as_written() -> None:
    assert check("Länge 350 mm und 12,5 mm.", "| 300 | 12.5 |") == ["350"]


def test_two_digit_numbers_not_checked() -> None:
    assert check("Durchmesser 6,1 mm, 80 Stück", "nothing here") == []


def test_three_digit_decimal_is_checked_both_ways() -> None:
    assert check("12,5 mm", "12.5 mm") == []
    assert check("12.5 mm", "12,5 mm") == []
    assert check("12,5 mm", "12,6 mm") == ["12,5"]


def test_each_end_of_a_range_checked() -> None:
    assert check("300–700 U/min", "300 to 700 rpm") == []
    assert check("300–750 U/min", "300 to 700 rpm") == ["750"]


def test_glued_number_checked() -> None:
    assert check("A-6,1×300", "length 300") == []
    assert check("A-6,1×320", "length 300") == ["320"]


def test_whole_token_match_only() -> None:
    assert check("Nummer 215", "2156413") == ["215"]


def test_text_native_is_searched() -> None:
    assert check("Wert 1250", "vision transcription without it", native="1250") == []


def test_all_parts_of_a_cited_page_searched() -> None:
    document = make_doc(1, [ContextPage(page=2, part=1, text="111"), ContextPage(page=2, part=2, text="222")])
    missing = unsupported_numbers(
        "111 and 222", question="", valid=[(document, 2)], documents=[document], min_digits=MIN_DIGITS
    )
    assert missing == []


def test_uncited_page_does_not_support() -> None:
    document = make_doc(1, [ContextPage(page=2, text="nothing"), ContextPage(page=3, text="999")])
    missing = unsupported_numbers(
        "999", question="", valid=[(document, 2)], documents=[document], min_digits=MIN_DIGITS
    )
    assert missing == ["999"]


def test_number_from_question_exempt() -> None:
    assert check("Für 24 m Höhe gibt es keinen Wert für 1500 Pa.", "nothing", question="Wert bei 1500 Pa?") == []
    assert check("1500,0", "nothing", question="1500,0?") == []


def test_citation_like_numbers_exempt() -> None:
    # The cited page number, and numbers in the document title, version or date, are metadata.
    document = make_doc(
        1, [ContextPage(page=192, text="nothing")], title="Catalogue 2025", version="V3.01", date="2024-06"
    )
    missing = unsupported_numbers(
        "Laut Catalogue 2025, V3.01 (2024), S. 192.",
        question="",
        valid=[(document, 192)],
        documents=[document],
        min_digits=MIN_DIGITS,
    )
    assert missing == []


def test_uncited_page_number_not_exempt() -> None:
    document = make_doc(1, [ContextPage(page=2, text="nothing"), ContextPage(page=192, text="x")])
    missing = unsupported_numbers(
        "S. 192", question="", valid=[(document, 2)], documents=[document], min_digits=MIN_DIGITS
    )
    assert missing == ["192"]


def test_duplicates_reported_once_and_min_digits_respected() -> None:
    assert check("777 und 777", "nothing") == ["777"]
    document = make_doc(1, [ContextPage(page=2, text="nothing")])
    assert unsupported_numbers("777 1234", question="", valid=[], documents=[document], min_digits=4) == ["1234"]


# --------------------------------------------------------------------------- repairs (invented codes and titles)

from sfs_assistant.answer.verify import (  # noqa: E402
    ProductCodes,
    ask_back_codes,
    find_internal_ids,
    repair_internal_ids,
    strip_clarify_codes,
    unsupported_codes,
)

CODES = ProductCodes(
    product_keys=frozenset({"QX12", "QX20", "ZB4", "TRK", "KLM40", "QXD4", "BRANDO"}),
    aliases={"BRANDO": "QX12"},
    displays={"QX12": "QX-12", "QX20": "QX-20", "ZB4": "ZB-4", "TRK": "TRK", "KLM40": "KLM-40", "QXD4": "QX D4"},
)
VAGUE = "Which anchor fits my wall?"


def repair_docs() -> list[ContextDocument]:
    return [
        make_doc(11, [ContextPage(page=3, text="Zorblat table 245 mm")], title="Zorblat Sheet"),
        make_doc(12, [ContextPage(page=1, text="Mounting text")], title="Frob Manual"),
        make_doc(13, [ContextPage(page=4, text="More mounting text")], title="Frob Manual"),
        make_doc(14, [ContextPage(page=2, text="Dimension D4 is the head diameter.")], title="Klm Guide"),
        make_doc(15, [ContextPage(page=6, text="Data table")], title="Data Sheet ZX-7"),
    ]


@pytest.mark.parametrize(
    ("answer", "language", "expected"),
    [
        ("The length is 245 mm (D1).", "en", "The length is 245 mm (Zorblat Sheet)."),
        ("The length is 245 mm [D1].", "en", "The length is 245 mm [Zorblat Sheet]."),
        ("As D1, p. 3 shows, it is 245 mm.", "en", "As Zorblat Sheet, p. 3 shows, it is 245 mm."),
        ("Gemäß D1 S. 3 sind es 245 mm.", "de", "Gemäß Zorblat Sheet S. 3 sind es 245 mm."),
        ("Selon D1 à la page 3, 245 mm.", "fr", "Selon Zorblat Sheet à la page 3, 245 mm."),
        ("Secondo D1 (V2.0), 245 mm.", "it", "Secondo Zorblat Sheet (V2.0), 245 mm."),
        ("From D1 and D2 the value follows.", "en", "From Zorblat Sheet and Frob Manual the value follows."),
        ("Aus D1, D2 und D3.", "de", "Aus Zorblat Sheet und Frob Manual."),  # D2 and D3 share a title
        ("From D2 and D3 it follows.", "en", "From Frob Manual it follows."),
        ("D1/D2", "en", "Zorblat Sheet/Frob Manual"),
        ("Laut Dokument D1 gilt das.", "de", "Laut Dokument „Zorblat Sheet“ gilt das."),
        ("Le document D2 l'indique.", "fr", "Le document « Frob Manual » l'indique."),
        ("Il documento D1 lo indica.", "it", "Il documento «Zorblat Sheet» lo indica."),
        ("See document D1.", "en", "See document “Zorblat Sheet”."),
        ("The Zorblat Sheet (D1) shows it.", "en", "The Zorblat Sheet shows it."),
        ("The Zorblat Sheet (D1, p. 3) shows it.", "en", "The Zorblat Sheet (p. 3) shows it."),
        ("It is 245 mm (from D1, Zorblat Sheet V2.0).", "en", "It is 245 mm (from Zorblat Sheet V2.0)."),
        ("Selon D1 - Zorblat Sheet, 245 mm.", "fr", "Selon Zorblat Sheet, 245 mm."),
        ("Laut Zorblat Sheet, D1, sind es 245 mm.", "de", "Laut Zorblat Sheet, sind es 245 mm."),
        ("Secondo zorblat sheet D1 sono 245 mm.", "it", "Secondo zorblat sheet sono 245 mm."),
        # Words around the id that repeat the title's first words are written once.
        ("It is 7 mm (Data Sheet D5).", "en", "It is 7 mm (Data Sheet ZX-7)."),
        ("Sono 7 mm (secondo il Data Sheet D5 V3.01).", "it", "Sono 7 mm (secondo il Data Sheet ZX-7 V3.01)."),
        ("It is 7 mm (as per D5 Data Sheet V3.01).", "en", "It is 7 mm (as per Data Sheet ZX-7 V3.01)."),
        ("It is 7 mm (from D5, Data Sheet V3.01).", "en", "It is 7 mm (from Data Sheet ZX-7, V3.01)."),
        ("Es sind 7 mm (laut D5, data sheet).", "de", "Es sind 7 mm (laut Data Sheet ZX-7)."),
        ("It is 7 mm (Data D5).", "en", "It is 7 mm (Data Sheet ZX-7)."),
        ("It is 7 mm (Catalogue D2).", "en", "It is 7 mm (Catalogue Frob Manual)."),  # never translated
        ("It is 7 mm (Database D5).", "en", "It is 7 mm (Database Data Sheet ZX-7)."),  # whole words only
    ],
)
def test_internal_id_forms(answer: str, language: str, expected: str) -> None:
    repaired = repair_internal_ids(answer, repair_docs(), product_keys=CODES.product_keys, language=language)
    assert repaired.text == expected
    assert "D1" not in repaired.text and "D2" not in repaired.text and "D3" not in repaired.text


def test_internal_id_excuses_and_unknown_ids() -> None:
    # D4 stands on a context page (a dimension label); QX D4 is a product code; D9 names no document.
    answer = "Dimension D4 of the QX D4 is 8 mm, see D9 and D1."
    repaired = repair_internal_ids(answer, repair_docs(), product_keys=CODES.product_keys, language="en")
    assert repaired.text == "Dimension D4 of the QX D4 is 8 mm, see D9 and Zorblat Sheet."
    assert repaired.replaced == {"D1": "Zorblat Sheet"} and repaired.unknown == ["D9"]
    hits = find_internal_ids(answer, CODES.product_keys, ["Dimension D4 is the head diameter."])
    assert [(h.token, h.excused) for h in hits] == [("D4", True), ("D4", True), ("D9", False), ("D1", False)]


def test_internal_ids_glued_tokens_untouched() -> None:
    answer = "Use AB-D2, D2x, XD3 or D123."
    repaired = repair_internal_ids(answer, repair_docs(), product_keys=CODES.product_keys, language="en")
    assert repaired.text == answer and repaired.replaced == {}


@pytest.mark.parametrize(
    ("answer", "expected", "stripped"),
    [
        ("Which anchor do you mean (for example QX-12 or QX-20)?", "Which anchor do you mean?",
         ["(for example QX-12 or QX-20)"]),
        ("Which anchor do you mean, for example QX-12, QX-20 or ZB-4?", "Which anchor do you mean?",
         ["for example QX-12, QX-20 or ZB-4"]),
        ("Which one, e.g. QX-12 or QX-20, do you use?", "Which one do you use?", ["e.g. QX-12 or QX-20"]),
        ("Welchen Dübel meinen Sie, z. B. QX-12 oder ZB-4?", "Welchen Dübel meinen Sie?", ["z. B. QX-12 oder ZB-4"]),
        ("Welchen Dübel meinen Sie, zum Beispiel QX-12 usw.?", "Welchen Dübel meinen Sie?",
         ["zum Beispiel QX-12 usw."]),
        ("Quel produit utilisez-vous (par ex. QX-12) ?", "Quel produit utilisez-vous ?", ["(par ex. QX-12)"]),
        ("Quel produit, par exemple le QX-12 ou le ZB-4 ?", "Quel produit ?", ["par exemple le QX-12 ou le ZB-4"]),
        ("Quale prodotto intende, ad esempio il QX-12 o lo ZB-4?", "Quale prodotto intende?",
         ["ad esempio il QX-12 o lo ZB-4"]),
        ("Which product [QX-12, ZB-4] and which wall (concrete or brick)?",
         "Which product and which wall (concrete or brick)?", ["[QX-12, ZB-4]"]),
    ],
)
def test_ask_back_strip_forms(answer: str, expected: str, stripped: list[str]) -> None:
    result = strip_clarify_codes(answer, VAGUE, CODES)
    assert (result.text, result.stripped, result.left) == (expected, stripped, [])


@pytest.mark.parametrize(
    ("answer", "left"),
    [
        ("Do you mean the QX-12 anchor or another one?", ["QX-12"]),  # in the sentence itself
        ("Do you mean for example QX-12 anchors or ZB-4 screws?", ["QX-12", "ZB-4"]),  # not a pure list
        ("(QX-12)?", ["QX-12"]),  # removing it would leave no question
    ],
)
def test_ask_back_codes_left_where_the_sentence_needs_them(answer: str, left: list[str]) -> None:
    result = strip_clarify_codes(answer, VAGUE, CODES)
    assert result.text == answer and result.stripped == [] and result.left == left


def test_ask_back_partial_strip_keeps_the_rest_and_lists_it() -> None:
    result = strip_clarify_codes("Which QX-20 size, e.g. QX-12?", VAGUE, CODES)
    assert result.text == "Which QX-20 size?" and result.stripped == ["e.g. QX-12"] and result.left == ["QX-20"]


@pytest.mark.parametrize(
    "answer",
    [
        "Which system do you mean: TRK, ABX or Brandox?",  # registry entries without a digit are not codes
        "Which membrane is it (TRK, ABX etc.)?",
        "Welches System meinen Sie, z. B. TRK oder ABX?",
    ],
)
def test_entries_without_digits_are_not_codes(answer: str) -> None:
    codes = ProductCodes(product_keys=CODES.product_keys | {"ABX", "BRANDOX"},
                         displays={**CODES.displays, "ABX": "ABX", "BRANDOX": "Brandox"})  # fmt: skip
    assert ask_back_codes(answer, VAGUE, codes) == {}
    result = strip_clarify_codes(answer, VAGUE, codes)
    assert result.text == answer and result.stripped == [] and result.left == []


def test_ask_back_codes_named_in_the_question_stay() -> None:
    question = "Does the Brando fit?"  # alias of QX-12
    result = strip_clarify_codes("Which length of QX-12 (for example QX-20)?", question, CODES)
    assert result.text == "Which length of QX-12?" and result.left == []
    assert ask_back_codes("Which QX-12 length, TRK or ZB-4?", question, CODES) == {"ZB4": "ZB-4"}


def test_ask_back_without_codes_unchanged() -> None:
    result = strip_clarify_codes("Which substrate (concrete or brick)?", VAGUE, CODES)
    assert result.text == "Which substrate (concrete or brick)?" and result.stripped == [] and result.left == []


def test_unsupported_codes() -> None:
    sheet = make_doc(11, [ContextPage(page=3, text="Zorblat QX-12 table: 245 mm.", text_native="also KLM 40")],
                     title="Sheet ZB-4")
    valid = [(sheet, 3)]

    def check(answer: str, question: str = "How long is it?") -> list[str]:
        return unsupported_codes(answer, question=question, valid=valid, codes=CODES)

    assert check("The QX-12 is 245 mm.") == []  # on the cited page
    assert check("The KLM-40 is 245 mm.") == []  # on the page's native text
    assert check("The ZB-4 is 245 mm.") == []  # in the cited document's title
    assert check("The QX-20 is 245 mm.") == ["QX-20"]
    assert check("The QX-20 is 245 mm.", question="And the QX-20?") == []  # named in the question
    assert check("TRK is 245 mm.") == []  # an entry without a digit is not a code
    assert unsupported_codes("The QX-12.", question="", valid=[], codes=CODES) == ["QX-12"]  # no cited page
