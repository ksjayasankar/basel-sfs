"""Citations in the SFS format (PRD 9.5), for example `Product Sheet BS-6,1 | EN | V3.01, p. 2`."""

from __future__ import annotations

from collections.abc import Sequence

from sfs_assistant.answer.schema import Citation, ContextDocument, ContextPage

PART_SEPARATOR = " | "


def format_document(title: str | None, language: str | None, version: str | None) -> str:
    """`{title} | {LANG} | {version}`, the document part of a citation, with null or empty parts left out."""
    parts = [part.strip() for part in (title or "", (language or "").upper(), version or "") if part and part.strip()]
    return PART_SEPARATOR.join(parts)


def format_citation(title: str, language: str | None, version: str | None, page: int) -> str:
    """`{title} | {LANG} | {version}, p. {page}`, with null or empty parts left out (no stray separators)."""
    head = format_document(title, language, version)
    return f"{head}, p. {page}" if head else f"p. {page}"


def citation_for(document: ContextDocument, page: int) -> Citation:
    """Citation for one page of a context document.

    The language is the page's own (several parts of a page share it), falling back to the document's.
    The image is the first part's image that exists.
    """
    parts: list[ContextPage] = sorted((p for p in document.pages if p.page == page), key=lambda p: p.part)
    page_language = next((p.language for p in parts if p.language), None)
    language = page_language or document.language
    image = next((p.image for p in parts if p.image), None)
    return Citation(
        doc_id=document.doc_id,
        title=document.title,
        language=language.lower() if language else None,
        version=document.version,
        page=page,
        text=format_citation(document.title, language, document.version, page),
        image=image,
    )


def build_citations(used: Sequence[tuple[ContextDocument, int]]) -> tuple[list[Citation], list[str]]:
    """Citations and source strings for validated (document, page) pairs, in order of first use.

    A page cited twice appears once. Two citations that format to the same text (the same page of
    two copies of one document) also appear once in `sources`.
    """
    citations: list[Citation] = []
    sources: list[str] = []
    seen_pages: set[tuple[int, int]] = set()
    for document, page in used:
        key = (document.doc_id, page)
        if key in seen_pages:
            continue
        seen_pages.add(key)
        citation = citation_for(document, page)
        if citation.text in sources:
            continue
        citations.append(citation)
        sources.append(citation.text)
    return citations, sources


def transcribed_sources(used: Sequence[tuple[ContextDocument, int]]) -> list[str]:
    """Citation texts of the cited pages whose text was transcribed from the page image, once each."""
    sources: list[str] = []
    for document, page in used:
        if any(part.page == page and part.text_source == "vision" for part in document.pages):
            text = citation_for(document, page).text
            if text not in sources:
                sources.append(text)
    return sources


__all__ = ["build_citations", "citation_for", "format_citation", "format_document", "transcribed_sources"]
