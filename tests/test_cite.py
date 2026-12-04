"""Tests for citation formatting and de-duplication (PRD 9.5)."""

from __future__ import annotations

import pytest

from sfs_assistant.answer.cite import (
    build_citations,
    citation_for,
    format_citation,
    format_document,
    transcribed_sources,
)
from sfs_assistant.answer.schema import ContextDocument, ContextPage


@pytest.mark.parametrize(
    ("title", "language", "version", "expected"),
    [
        ("Sheet A-1", "en", "V3.01", "Sheet A-1 | EN | V3.01, p. 2"),
        ("Sheet A-1", None, "V3.01", "Sheet A-1 | V3.01, p. 2"),
        ("Sheet A-1", "de", None, "Sheet A-1 | DE, p. 2"),
        ("Sheet A-1", None, None, "Sheet A-1, p. 2"),
        ("", "en", "V3.01", "EN | V3.01, p. 2"),
        ("", None, None, "p. 2"),
        ("Sheet A-1", "", "  ", "Sheet A-1, p. 2"),
    ],
)
def test_format_citation_null_parts(title: str, language: str | None, version: str | None, expected: str) -> None:
    assert format_citation(title, language, version, 2) == expected


@pytest.mark.parametrize(
    ("title", "language", "version", "expected"),
    [
        ("Sheet A-1", "en", "V3.01", "Sheet A-1 | EN | V3.01"),
        ("Sheet A-1", None, "V3.01", "Sheet A-1 | V3.01"),
        ("Sheet A-1", "de", None, "Sheet A-1 | DE"),
        ("Sheet A-1", None, None, "Sheet A-1"),
        ("", "en", "V3.01", "EN | V3.01"),
        (None, None, None, ""),
        (" Sheet A-1 ", "", "  ", "Sheet A-1"),
    ],
)
def test_format_document_null_parts(title: str | None, language: str | None, version: str | None, expected: str) -> None:
    assert format_document(title, language, version) == expected


@pytest.mark.parametrize(
    ("title", "language", "version"),
    [("Sheet A-1", "en", "V3.01"), ("Sheet A-1", None, None), ("", None, None), ("", "it", " V2 ")],
)
def test_citation_is_document_part_and_page(title: str, language: str | None, version: str | None) -> None:
    head = format_document(title, language, version)
    assert format_citation(title, language, version, 7) == (f"{head}, p. 7" if head else "p. 7")


def make_doc(doc_id: int = 1, *, title: str = "Sheet A-1", language: str | None = "en", **kwargs: object) -> ContextDocument:
    pages = kwargs.pop("pages", [ContextPage(page=2, text="t", image="page_images/x/p0002.jpg")])
    return ContextDocument.model_validate(
        {"doc_id": doc_id, "title": title, "doc_type": "product_sheet", "version": "V1", "language": language,
         "pages": pages, **kwargs}
    )


def test_page_language_wins_over_document_language() -> None:
    document = make_doc(language="de", pages=[ContextPage(page=4, language="fr", text="t")])
    citation = citation_for(document, 4)
    assert citation.text == "Sheet A-1 | FR | V1, p. 4"
    assert citation.language == "fr"


def test_document_language_is_fallback() -> None:
    document = make_doc(language="de", pages=[ContextPage(page=4, text="t")])
    assert citation_for(document, 4).text == "Sheet A-1 | DE | V1, p. 4"
    no_lang = make_doc(language=None, pages=[ContextPage(page=4, text="t")])
    assert citation_for(no_lang, 4).text == "Sheet A-1 | V1, p. 4"


def test_citation_carries_ids_and_image() -> None:
    citation = citation_for(make_doc(doc_id=42), 2)
    assert (citation.doc_id, citation.page, citation.image) == (42, 2, "page_images/x/p0002.jpg")


def test_duplicates_collapsed_in_order_of_first_use() -> None:
    a = make_doc(1, title="A", pages=[ContextPage(page=1, text="t"), ContextPage(page=2, text="t")])
    b = make_doc(2, title="B", pages=[ContextPage(page=5, text="t")])
    citations, sources = build_citations([(b, 5), (a, 2), (b, 5), (a, 1), (a, 2)])
    assert sources == ["B | EN | V1, p. 5", "A | EN | V1, p. 2", "A | EN | V1, p. 1"]
    assert [(c.doc_id, c.page) for c in citations] == [(2, 5), (1, 2), (1, 1)]


def test_same_text_from_two_copies_listed_once() -> None:
    a = make_doc(1, title="A")
    copy = make_doc(9, title="A")
    citations, sources = build_citations([(a, 2), (copy, 2)])
    assert sources == ["A | EN | V1, p. 2"] and len(citations) == 1


def test_transcribed_sources_lists_cited_image_transcriptions_once() -> None:
    document = ContextDocument(
        doc_id=4, title="Old Sheet", doc_type="product_sheet", version="V1", language="de",
        pages=[ContextPage(page=1, text="a"), ContextPage(page=3, text="b", text_source="vision")],
    )
    assert transcribed_sources([(document, 1), (document, 3), (document, 3)]) == ["Old Sheet | DE | V1, p. 3"]
    assert transcribed_sources([(document, 1)]) == []
