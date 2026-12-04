"""Evidence rows: table rows on the context pages that hold what the question names, found in code.

Measured on 4 December 2026: with the right product table in the context, Apertus still named the
neighbouring row, gave the product code where the article number was asked, or wrote a wrong summary
of the table in its reasoning and followed it. Asking it to copy the row into its reasoning made it
worse. So the code finds the row and hands it over, before the context, in an <evidence> block.

A row is evidence when one of its cells is
- an article number the question names, as the whole cell, or
- the code of a product the question names with a size, after `normalize_code` (so 'BS-6,1×300',
  'BS-6.1x300' and 'BS-6,1×300*' are the same code).

Empty pack unit cells: in product tables an empty pack unit cell means the value of the nearest
filled cell above applies (a reading convention of the documents, stated in domain_notes.md). In an
evidence row such a cell is filled from above and marked, so the model does not have to walk up the
table. Only tables whose header names a product code column and an article number column
(`registry.product_table_code_headers` and `registry.product_table_number_headers`), and only columns
whose header names a pack unit (`answer.evidence_fill_headers`), are filled. Other empty cells stay
empty: an empty thread length cell, for example, is not a merged cell.

The page text stays the authority; the block only points at the rows.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass

from sfs_assistant.answer.schema import ContextDocument
from sfs_assistant.retrieval.normalize import normalize_code

# A product named in the question, as plain values: registry key, size (None when the question
# gives none) and the spelling used in the question.
NamedProduct = tuple[str, str | None, str]

# Marks a footnote after a cell value ('RP50×430n*'); ignored when a cell is compared.
_FOOTNOTE_MARKS = "*†‡"

# A registry key that ends in a digit and one generation letter ('RP50N'); its sized codes put the
# size before the letter ('RP50×430n' -> 'RP50X430N').
_GENERATION_KEY = re.compile(r"^(?P<base>.*\d)(?P<letter>[A-Z])$")

FILLED_MARK = "(from the row above)"


@dataclass(frozen=True)
class EvidenceRow:
    doc_index: int  # position of the document in the context (0 based)
    page: int
    header: tuple[str, ...]
    cells: tuple[str, ...]  # with filled cells already marked


def _cells(line: str) -> list[str]:
    inner = line.strip()
    if inner.startswith("|"):
        inner = inner[1:]
    if inner.endswith("|"):
        inner = inner[:-1]
    return [cell.strip() for cell in inner.split("|")]


def _is_separator(cells: Sequence[str]) -> bool:
    """The `|---|:--:|` line under a Markdown header."""
    filled = [cell.replace(" ", "") for cell in cells if cell.strip()]
    return bool(filled) and all(re.fullmatch(r":?-+:?", cell) for cell in filled)


def markdown_tables(text: str) -> list[tuple[list[str], list[list[str]]]]:
    """Markdown tables in a page text: (header cells, body rows), separator line left out."""
    tables: list[tuple[list[str], list[list[str]]]] = []
    block: list[list[str]] = []
    for line in [*text.splitlines(), ""]:
        if line.lstrip().startswith("|"):
            block.append(_cells(line))
            continue
        if block:
            header, body = block[0], [row for row in block[1:] if not _is_separator(row)]
            tables.append((header, body))
            block = []
    return tables


def _names_any(cell: str, phrases: Sequence[str]) -> bool:
    folded = cell.casefold()
    return any(phrase.casefold() in folded for phrase in phrases)


def is_product_table(header: Sequence[str], code_headers: Sequence[str], number_headers: Sequence[str]) -> bool:
    """A header whose first cell names a code column and another cell an article number column."""
    return bool(header) and _names_any(header[0], code_headers) and any(
        _names_any(cell, number_headers) for cell in header[1:]
    )


def _fill_columns(header: Sequence[str], fill_headers: Sequence[str]) -> set[int]:
    """Columns whose header contains one of `fill_headers` as a whole word ('PU', 'mm PU')."""
    wanted = {name.casefold() for name in fill_headers}
    return {i for i, cell in enumerate(header) if wanted & set(cell.casefold().split())}


def _bare(cell: str) -> str:
    return cell.strip().rstrip(_FOOTNOTE_MARKS).strip()


def code_keys(products: Sequence[NamedProduct]) -> set[str]:
    """Match keys of the sized product codes the question names."""
    keys: set[str] = set()
    for key, size, surface in products:
        if not size:
            continue  # a product without a size names a whole table, not one row
        keys.add(normalize_code(surface))
        keys.add(f"{key}X{size}")
        generation = _GENERATION_KEY.match(key)
        if generation:
            keys.add(f"{generation.group('base')}X{size}{generation.group('letter')}")
    keys.discard("")
    return keys


def find_evidence(
    documents: Sequence[ContextDocument],
    *,
    numbers: Sequence[str],
    products: Sequence[NamedProduct],
    code_headers: Sequence[str],
    number_headers: Sequence[str],
    fill_headers: Sequence[str],
    max_rows: int,
) -> list[EvidenceRow]:
    """Rows of the context tables that hold a named article number or sized product code, in context order."""
    wanted_numbers = {number.strip() for number in numbers if number.strip()}
    wanted_codes = code_keys(products)
    if max_rows <= 0 or (not wanted_numbers and not wanted_codes):
        return []
    found: list[EvidenceRow] = []
    seen: set[tuple[int, int, tuple[str, ...]]] = set()
    for doc_index, document in enumerate(documents):
        for page in document.pages:
            for header, body in markdown_tables(page.text):
                fill = (
                    _fill_columns(header, fill_headers)
                    if is_product_table(header, code_headers, number_headers)
                    else set()
                )
                last: dict[int, str] = {}  # nearest filled cell above, per fill column
                for row in body:
                    cells = list(row)
                    filled = list(cells)
                    for column in fill:
                        if column < len(cells):
                            if cells[column]:
                                last[column] = cells[column]
                            elif column in last:
                                filled[column] = f"{last[column]} {FILLED_MARK}"
                    bare = [_bare(cell) for cell in cells]
                    hit = any(cell in wanted_numbers for cell in bare) or any(
                        normalize_code(cell) in wanted_codes for cell in bare if cell
                    )
                    if not hit:
                        continue
                    key = (doc_index, page.page, tuple(cells))
                    if key in seen:
                        continue
                    seen.add(key)
                    found.append(EvidenceRow(doc_index, page.page, tuple(header), tuple(filled)))
                    if len(found) >= max_rows:
                        return found
    return found


def _row(cells: Sequence[str]) -> str:
    return "| " + " | ".join(cells) + " |"


def render_evidence(rows: Sequence[EvidenceRow], short_ids: Sequence[str]) -> str:
    """The <evidence> block for the user message; empty string when there are no rows."""
    if not rows:
        return ""
    lines = ["<evidence>"]
    for row in rows:
        lines.append(f'<row doc="{short_ids[row.doc_index]}" page="{row.page}">')
        lines.append(_row(row.header))
        lines.append(_row(row.cells))
        lines.append("</row>")
    lines.append("</evidence>")
    return "\n".join(lines)


__all__ = [
    "FILLED_MARK",
    "EvidenceRow",
    "NamedProduct",
    "code_keys",
    "find_evidence",
    "is_product_table",
    "markdown_tables",
    "render_evidence",
]
