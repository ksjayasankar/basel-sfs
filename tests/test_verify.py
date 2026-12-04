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
