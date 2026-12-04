"""Checks on the model's reply, without a model call (PRD 9.5).

1. Citation check: a cited page counts only if that short document id and page number were in the
   context. Everything else is dropped.
2. Number check: every number with at least `answer.number_check_min_digits` digits in the answer
   must appear on a cited page. The rules, each covered by a test:
   - Digits are counted without separators: `12,5` has three digits; `6,1` has two and is not checked.
   - Decimal comma and decimal point are equal, on both sides: `12,5` matches `12.5`.
   - Apostrophes and thin or no-break spaces between groups of three digits are thousands
     separators and are dropped: `1'000` matches `1000`. A plain space and a dot are not dropped,
     because `35 300` is usually two values and `1.000` may be a decimal.
   - A range such as `300–700` or `300-700` is two numbers.
   - A number glued to a unit or a multiplication sign (`×300`, `300mm`) still counts.
   - Numbers are compared as whole tokens, so `215` is not supported by `2156413`.
   - Both `text` and `text_native` of every part of a cited page are searched.
   - A number that also appears in the question is exempt: the model repeats it, it does not invent it.
   - Citation-like numbers are exempt: a number equal to the page number of a cited page, and a
     number that appears in the title, version or date of a document in the context (for example
     an edition year or `V3.01`). These are metadata the model was shown, not values it computed.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Sequence

from sfs_assistant.answer.prompt import short_id
from sfs_assistant.answer.schema import ContextDocument, UsedPage

# Digits, optionally followed by decimal parts (`.5`, `,5`) or thousands groups (`'000`, thin space 000).
_NUMBER = re.compile(r"\d+(?:[.,]\d+|['’   ]\d{3}(?!\d))*")
_THOUSANDS = re.compile(r"['’   ]")


# --------------------------------------------------------------------------- citations


def documents_by_short_id(documents: Sequence[ContextDocument]) -> dict[str, ContextDocument]:
    """Short id (D1, D2, ...) to document, in the same order the context was rendered."""
    return {short_id(index): document for index, document in enumerate(documents)}


def resolve_used_pages(
    used_pages: Sequence[UsedPage], documents: Sequence[ContextDocument]
) -> tuple[list[tuple[ContextDocument, int]], list[UsedPage]]:
    """Split the model's cited pages into valid (document, page) pairs and removed entries.

    Valid means the short id names a context document and that document contributed that page
    number. The short id is matched without surrounding spaces and case-insensitively.
    """
    by_id = documents_by_short_id(documents)
    valid: list[tuple[ContextDocument, int]] = []
    removed: list[UsedPage] = []
    for used in used_pages:
        document = by_id.get(used.doc.strip().upper())
        if document is not None and any(page.page == used.page for page in document.pages):
            valid.append((document, used.page))
        else:
            removed.append(used)
    return valid, removed


# --------------------------------------------------------------------------- numbers


def digit_count(token: str) -> int:
    return sum(char.isdigit() for char in token)


def normalise_number(token: str) -> str:
    """Thousands separators dropped, decimal comma turned into a decimal point."""
    return _THOUSANDS.sub("", token).replace(",", ".")


def extract_numbers(text: str) -> list[str]:
    """Number tokens in the text, as written."""
    return _NUMBER.findall(text)


def number_set(texts: Iterable[str | None]) -> set[str]:
    """Normalised number tokens of all texts, of any length."""
    found: set[str] = set()
    for text in texts:
        if text:
            found.update(normalise_number(token) for token in extract_numbers(text))
    return found


def cited_page_texts(valid: Sequence[tuple[ContextDocument, int]]) -> list[str]:
    """`text` and `text_native` of every part of every cited page."""
    texts: list[str] = []
    for document, page_number in valid:
        for page in document.pages:
            if page.page == page_number:
                texts.append(page.text)
                if page.text_native:
                    texts.append(page.text_native)
    return texts


def metadata_texts(documents: Sequence[ContextDocument]) -> list[str]:
    """Title, version and date of every context document."""
    texts: list[str] = []
    for document in documents:
        texts.extend(value for value in (document.title, document.version, document.date) if value)
    return texts


def unsupported_numbers(
    answer: str,
    *,
    question: str,
    valid: Sequence[tuple[ContextDocument, int]],
    documents: Sequence[ContextDocument],
    min_digits: int,
) -> list[str]:
    """Numbers in the answer (as written, unique, in order) that no cited page supports."""
    supported = number_set(cited_page_texts(valid))
    exempt = number_set([question, *metadata_texts(documents)])
    exempt.update(str(page) for _, page in valid)
    missing: list[str] = []
    for token in extract_numbers(answer):
        if digit_count(token) < min_digits:
            continue
        normalised = normalise_number(token)
        if normalised in supported or normalised in exempt or token in missing:
            continue
        missing.append(token)
    return missing


__all__ = [
    "cited_page_texts",
    "digit_count",
    "documents_by_short_id",
    "extract_numbers",
    "metadata_texts",
    "normalise_number",
    "number_set",
    "resolve_used_pages",
    "unsupported_numbers",
]
