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

Registry lines: the product registry settles conflicting article numbers at build time (the
document type listed first in `registry.article_number_doc_types` wins, so a product sheet beats a
catalogue). For every code and size the block covers, a line states the registry's article number
and the page it was read from, and a second line names other documents in the context whose rows
show a different number for the same code and size (another edition). The rows of the registry's
own document come first. Measured 4 December 2026: with a 2017 catalogue page and the product sheet
both in the context, Apertus answered with the catalogue's number.

A size given apart from the product ("BS-6,1 ... die 300 mm") counts as that sized code, but only
when the number is a registered size of a product the question names, carries no unit other than mm,
and is the only such number for that product; this keeps a thickness or a quantity out.

Unknown codes (`answer.unknown_code_note`, off by default): a product-code-shaped token of the
question that the question reader resolves to no registry product or alias and whose match key stands
on no page of the index (`retrieval.search.unknown_product_codes`) gets one line at the top of the
block, at most `UNKNOWN_CODE_LIMIT` lines in question order. Search finds pages about similar real
products for such a code, and the model cannot tell from them that the code itself is in no document.
When the question also names known products, one more line names them as written, so the model does
not take the whole question for unknown.

Strict filling (`answer.evidence_fill_strict`, off by default): the parser sometimes merges narrow
table columns, so a header cell reads 'mm PU' and its cells hold a thread length and a pack unit side
by side, or the header slides one column against the values ('PU no.' over the article numbers).
Filling such a column from above copies a value of the wrong column. With the setting on, a column is
filled only when its header cell is exactly one of `answer.evidence_fill_headers`, no body cell of the
column holds more than one value and no body cell is an article number. A pack unit column that fails
this check is not filled, and the evidence row gets a "Table check" line that says why.

Other editions (`answer.evidence_conflict_rows`; the settings file holds `one_per_doc` since 5 December
2026, `all` is the behaviour before and this module's own default): with `one_per_doc`, a document
whose rows give a different article number for a code the registry settles shows at most one row
(a catalogue's combination tables repeat the same fastener row many times), and the line that names
the other numbers says they belong to another edition and that the registry's row is the one to read.

One size (`answer.single_size_as_sized`, off by default): a product named without a size whose
registry knows exactly one size is read as that sized product, so its row is shown.

The page text stays the authority; the block only points at the rows.
"""

from __future__ import annotations

import re
from collections import defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from sfs_assistant.answer.cite import format_citation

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

# At most this many unknown-code lines; further unknown codes of one question are left out.
UNKNOWN_CODE_LIMIT = 3


@dataclass(frozen=True)
class EvidenceRow:
    doc_index: int  # position of the document in the context (0 based)
    page: int
    header: tuple[str, ...]
    cells: tuple[str, ...]  # with filled cells already marked
    # Strict filling only: pack unit columns of a merged or shifted parsed table, as (header cell, reason):
    # "merged" or "numbers" (left unfilled), "slid" (the pack unit column under a slid header, filled).
    unfilled: tuple[tuple[str, str], ...] = ()


@dataclass(frozen=True)
class RegistryEntry:
    """The registry's article number for one product code and size, with the page it was read from."""

    key: str
    size: str
    number: str
    display: str  # the code as written in the registry's source table
    doc_id: int
    page: int
    citation: str  # the source page in citation format


@dataclass
class RegistryNote:
    entry: RegistryEntry
    doc_index: int | None  # the registry's page in the context, as a document position; None if absent
    conflicts: list[tuple[str, int]] = field(default_factory=list)  # (other number, document position)
    edition_wording: bool = False  # answer.evidence_conflict_rows=one_per_doc: say the others are another edition


@dataclass(frozen=True)
class UnknownCodes:
    """Product codes of the question that name no known product and stand in no document (module docstring)."""

    codes: tuple[str, ...]  # as written in the question
    known: tuple[str, ...] = ()  # the known products the question also names, as written


@dataclass
class Evidence:
    notes: list[RegistryNote | UnknownCodes]
    rows: list[EvidenceRow]


def registry_entries(index: Any, doc_type_order: Sequence[str]) -> dict[tuple[str, str], RegistryEntry]:
    """The registry's article number per (product key, size), from an index (`article_numbers`, `number_info`).

    Several numbers can be registered for one code and size (a product sheet and catalogues). The entry
    from the document type listed first in `doc_type_order` is the registry's; when that type itself
    gives several numbers the code has no entry, because the registry does not settle it.
    """
    rank = {doc_type: position for position, doc_type in enumerate(doc_type_order)}
    candidates: dict[tuple[str, str], list[tuple[int, RegistryEntry]]] = defaultdict(list)
    for number in index.article_numbers:
        for item in index.number_info(number):
            if not item.variant or item.row is None:
                continue
            page = index.pages[item.row]
            doc = index.docs[page.doc_id]
            language = page.language or (doc.languages[0] if doc.languages else None)
            entry = RegistryEntry(
                key=item.product_key,
                size=item.variant,
                number=number,
                display=item.display,
                doc_id=page.doc_id,
                page=page.page,
                citation=format_citation(doc.title, language, doc.version, page.page),
            )
            candidates[(item.product_key, item.variant)].append((rank.get(doc.doc_type, len(rank)), entry))
    result: dict[tuple[str, str], RegistryEntry] = {}
    for code, found in candidates.items():
        best = min(position for position, _ in found)
        top = [entry for position, entry in found if position == best]
        if len({entry.number for entry in top}) == 1:
            result[code] = min(top, key=lambda entry: (entry.doc_id, entry.page))
    return result


# A number in the question with the word right after it ("300 mm", "100 Stück", "80 or").
_QUESTION_NUMBER = re.compile(r"(?<![\w.,])(\d+(?:[.,]\d+)?)\s*([^\W\d_]*)")

# Units that make a number something other than a length in mm: a count, a force, a weight, a share.
_OTHER_UNITS = frozenset(
    "cm m km n kn kg g t st stk stück pcs pieces pc pz pezzi pièces pieces pa kpa mpa bar v w ah h min".split()
)


def sizes_apart(
    question: str,
    products: Sequence[NamedProduct],
    registry: Mapping[tuple[str, str], RegistryEntry],
    *,
    max_sizes: int = 1,
) -> list[NamedProduct]:
    """Products named without a size whose size the question gives apart, as sized products.

    A number counts only when it is a registered size of that product and carries no unit other than mm.
    Numbers inside the product names themselves are ignored. When the question holds between one and
    `max_sizes` different such sizes for a product, each becomes a sized product, in the order the sizes
    stand in the question; more than `max_sizes` are ambiguous and none is used. With the default 1, two
    candidates already count as ambiguous (setting `answer.sizes_apart_max`).
    """
    if max_sizes < 1:
        raise ValueError("max_sizes must be at least 1")
    text = question
    for _, _, surface in products:
        if surface:
            text = text.replace(surface, " ")
    values = [
        match.group(1).replace(",", ".")
        for match in _QUESTION_NUMBER.finditer(text)
        if match.group(2).casefold() not in _OTHER_UNITS
    ]
    found: list[NamedProduct] = []
    for key, size, surface in products:
        if size:
            continue
        sizes = list(dict.fromkeys(value for value in values if (key, value) in registry))
        if 1 <= len(sizes) <= max_sizes:
            # No spelling: the question's spelling names the product without the size, so it would
            # match every row of the product.
            found.extend((key, value, "") for value in sizes)
    return found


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


def _has_number_column(body: Sequence[Sequence[str]]) -> bool:
    """Some column whose filled body cells are all article-number-shaped (at least one filled)."""
    width = max((len(row) for row in body), default=0)
    for column in range(1, width):
        cells = [_bare(row[column]) for row in body if column < len(row) and row[column].strip()]
        if cells and all(_NUMBER_CELL.match(cell) for cell in cells):
            return True
    return False


def strict_fill_columns(
    header: Sequence[str], body: Sequence[Sequence[str]], fill_headers: Sequence[str]
) -> tuple[set[int], dict[int, str]]:
    """Columns safe to fill from above, and the pack unit columns that are not, with the reason.

    A column is safe when its header cell is exactly a fill header, no body cell holds more than one
    value ("merged") and no body cell is an article number ("numbers"). A column whose header names a
    fill header among other words fails as "merged" unless its cells are article numbers. When a
    "numbers" column's left neighbour holds plain small numbers only, the header slid one column: that
    neighbour is the pack unit column, filled and reported as "slid".
    """
    wanted = {name.casefold() for name in fill_headers}
    safe: set[int] = set()
    unsafe: dict[int, str] = {}
    for column in _fill_columns(header, fill_headers):
        cells = [_bare(row[column]) for row in body if column < len(row) and row[column].strip()]
        if any(_NUMBER_CELL.match(cell) for cell in cells):
            unsafe[column] = "numbers"
        elif header[column].strip().casefold() not in wanted or any(len(cell.split()) > 1 for cell in cells):
            unsafe[column] = "merged"
        else:
            safe.add(column)
    # Header slid one column: the pack unit word stands over the article numbers. Its left neighbour is
    # read as the pack unit column ("slid") when that column is no fill column itself and every filled
    # cell is one plain number that is not an article number.
    for column in [c for c, reason in unsafe.items() if reason == "numbers"]:
        left = column - 1
        if left < 1 or left in unsafe or left in safe:
            continue
        cells = [_bare(row[left]) for row in body if left < len(row) and row[left].strip()]
        if cells and all(cell.isdigit() and not _NUMBER_CELL.match(cell) for cell in cells):
            unsafe[left] = "slid"
            safe.add(left)
    return safe, unsafe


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
    strict_fill: bool = False,
) -> list[EvidenceRow]:
    """Rows of the context tables that hold a named article number or sized product code, in context order.

    `strict_fill` (setting `answer.evidence_fill_strict`) fills only columns `strict_fill_columns` finds safe.
    """
    wanted_numbers = {number.strip() for number in numbers if number.strip()}
    wanted_codes = code_keys(products)
    if max_rows <= 0 or (not wanted_numbers and not wanted_codes):
        return []
    found: list[EvidenceRow] = []
    seen: set[tuple[int, int, tuple[str, ...]]] = set()
    for doc_index, document in enumerate(documents):
        for page in document.pages:
            for header, body in markdown_tables(page.text):
                unsafe: dict[int, str] = {}
                product_table = is_product_table(header, code_headers, number_headers)
                if strict_fill and not product_table:
                    # A shifted header can lose the article number column's name ('PU no.'); the table
                    # still counts when its first header names a code column and a column holds numbers.
                    product_table = bool(header) and _names_any(header[0], code_headers) and _has_number_column(body)
                if not product_table:
                    fill: set[int] = set()
                elif strict_fill:
                    fill, unsafe = strict_fill_columns(header, body, fill_headers)
                else:
                    fill = _fill_columns(header, fill_headers)
                unfilled = tuple((header[column], reason) for column, reason in sorted(unsafe.items()))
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
                    found.append(EvidenceRow(doc_index, page.page, tuple(header), tuple(filled), unfilled))
                    if len(found) >= max_rows:
                        return found
    return found


# A cell that may hold an article number: digits only, at least this many.
_NUMBER_CELL = re.compile(r"^\d{5,}$")


def build_evidence(
    documents: Sequence[ContextDocument],
    *,
    question: str,
    numbers: Sequence[str],
    products: Sequence[NamedProduct],
    registry: Mapping[tuple[str, str], RegistryEntry],
    code_headers: Sequence[str],
    number_headers: Sequence[str],
    fill_headers: Sequence[str],
    max_rows: int,
    unknown_codes: Sequence[str] = (),
    sizes_apart_max: int = 1,
    strict_fill: bool = False,
    conflict_rows: str = "all",
    single_size: bool = False,
) -> Evidence:
    """Evidence rows plus registry lines for what the question names (module docstring).

    `unknown_codes` (as written in the question) give the unknown-code lines, first in the block, at
    most `UNKNOWN_CODE_LIMIT`; they do not depend on `max_rows`. `sizes_apart_max` is how many sizes given
    apart from one product name are read as sized products (`sizes_apart`). `strict_fill`,
    `conflict_rows` ("all" or "one_per_doc") and `single_size` are the settings
    `answer.evidence_fill_strict`, `answer.evidence_conflict_rows` and `answer.single_size_as_sized`
    (module docstring); their defaults keep the behaviour before they existed.
    """
    if conflict_rows not in ("all", "one_per_doc"):
        raise ValueError("conflict_rows must be 'all' or 'one_per_doc'")
    unknown: list[RegistryNote | UnknownCodes] = []
    codes = tuple(dict.fromkeys(code.strip() for code in unknown_codes if code.strip()))[:UNKNOWN_CODE_LIMIT]
    if codes:
        known = tuple(dict.fromkeys(surface.strip() for _, _, surface in products if surface.strip()))
        unknown.append(UnknownCodes(codes, known))
    if max_rows <= 0:
        return Evidence(unknown, [])
    sized = [*products, *sizes_apart(question, products, registry, max_sizes=sizes_apart_max)]
    if single_size:
        sized_keys = {key for key, size, _ in sized if size}
        for key, size, _ in products:
            if size or key in sized_keys:
                continue
            sizes = {registered for registered_key, registered in registry if registered_key == key}
            if len(sizes) == 1:
                sized.append((key, next(iter(sizes)), ""))
                sized_keys.add(key)
    by_number = {entry.number: entry for entry in registry.values()}
    covered: list[RegistryEntry] = []
    for key, size, _ in sized:
        entry = registry.get((key, size)) if size else None
        if entry is not None and entry not in covered:
            covered.append(entry)
    for number in numbers:
        entry = by_number.get(number.strip())
        if entry is not None and entry not in covered:
            covered.append(entry)
    # Rows with the covered codes are searched in every document, so a different edition shows up.
    wanted = [*sized, *((entry.key, entry.size, entry.display) for entry in covered)]
    rows = find_evidence(
        documents,
        numbers=numbers,
        products=wanted,
        code_headers=code_headers,
        number_headers=number_headers,
        fill_headers=fill_headers,
        max_rows=10**6,
        strict_fill=strict_fill,
    )
    notes: list[RegistryNote | UnknownCodes] = list(unknown)
    for entry in covered:
        position = next(
            (
                i
                for i, document in enumerate(documents)
                if document.doc_id == entry.doc_id and any(page.page == entry.page for page in document.pages)
            ),
            None,
        )
        note = RegistryNote(entry, position, edition_wording=conflict_rows == "one_per_doc")
        keys = code_keys([(entry.key, entry.size, entry.display)])
        for row in rows:
            bare = [_bare(cell) for cell in row.cells]
            at = next((i for i, cell in enumerate(bare) if cell and normalize_code(cell) in keys), None)
            if at is None:
                continue
            # The code's own number is the first number cell after its code cell; a later one belongs to
            # another code in the same row (catalogue rows list a carbon and a stainless code side by side).
            number = next((cell for cell in bare[at + 1 :] if _NUMBER_CELL.match(cell)), None)
            if number and number != entry.number and (number, row.doc_index) not in note.conflicts:
                note.conflicts.append((number, row.doc_index))
        notes.append(note)
    first = {entry.doc_id for entry in covered}
    if conflict_rows == "one_per_doc":
        # A document that gives another number for a settled code shows one row only (module docstring).
        other = {
            index
            for note in notes
            if isinstance(note, RegistryNote)
            for _, index in note.conflicts
            if documents[index].doc_id not in first
        }
        shown: set[int] = set()
        kept: list[EvidenceRow] = []
        for row in rows:
            if row.doc_index in other:
                if row.doc_index in shown:
                    continue
                shown.add(row.doc_index)
            kept.append(row)
        rows = kept
    rows.sort(key=lambda row: 0 if documents[row.doc_index].doc_id in first else 1)  # stable: context order kept
    return Evidence(notes, rows[:max_rows])


def _row(cells: Sequence[str]) -> str:
    return "| " + " | ".join(cells) + " |"


def unknown_code_lines(note: UnknownCodes) -> list[str]:
    """One line per unknown code, then one line naming the known products of the question, if any."""
    lines = [
        f"Code check: {code} from the question is not a product code in the registry and appears on no page "
        "of the documents."
        for code in note.codes
    ]
    if note.codes and note.known:
        lines.append(f"Code check: the question also names {', '.join(note.known)}, which the registry knows.")
    return lines


_UNFILLED_REASONS = {
    "merged": "a cell of this column holds more than one value, so the parsed table merged it with a neighbouring column",
    "numbers": "this column holds article numbers, so the parsed header is shifted against the values",
}


def shown_header(row: EvidenceRow) -> tuple[str, ...]:
    """The row's header; a pack unit header cell over article numbers is renamed to say what it holds."""
    shifted = {name for name, reason in row.unfilled if reason == "numbers"}
    slid = {name for name, reason in row.unfilled if reason == "slid"}
    return tuple(
        f"article number (parsed header: '{cell}')"
        if cell in shifted
        else f"pack unit (parsed header: '{cell}')"
        if cell in slid
        else cell
        for cell in row.header
    )


def table_check_lines(row: EvidenceRow) -> list[str]:
    """One line per pack unit column of the row's table that strict filling left unfilled."""
    lines = []
    for name, reason in row.unfilled:
        if reason == "slid":
            lines.append(
                f"Table check: column '{name}': the parsed header slid one column, so the pack unit label stands "
                "over the article numbers to its right; this column's values are the pack unit, empty cells "
                "filled from above."
            )
        else:
            lines.append(
                f"Table check: column '{name}': {_UNFILLED_REASONS[reason]}. Its empty cells are not filled "
                "here; read this value from the page text with care."
            )
    return lines


def render_evidence(
    rows: Sequence[EvidenceRow],
    short_ids: Sequence[str],
    notes: Sequence[RegistryNote | UnknownCodes] = (),
    titles: Sequence[str] = (),
) -> str:
    """The <evidence> block for the user message; empty string when there are no rows and no notes."""
    if not rows and not notes:
        return ""
    lines = ["<evidence>"]
    for note in notes:
        if isinstance(note, UnknownCodes):
            lines.extend(unknown_code_lines(note))
            continue
        entry = note.entry
        where = (
            f"{short_ids[note.doc_index]}, page {entry.page}"
            if note.doc_index is not None
            else f"{entry.citation}, not in the context"
        )
        lines.append(f"Registry: {entry.display} has the article number {entry.number} ({where}).")
        if note.conflicts:
            others = ", ".join(
                f"{number} in {short_ids[index]}" + (f" ({titles[index]})" if index < len(titles) else "")
                for number, index in note.conflicts
            )
            if note.edition_wording:
                own = f"{short_ids[note.doc_index]}, page {entry.page}" if note.doc_index is not None else entry.citation
                lines.append(
                    f"Different article number for {entry.display} in other documents: {others}. These rows "
                    f"belong to another edition; the registry's number and the other values of its row ({own}) "
                    "are the ones to give."
                )
            else:
                lines.append(f"Different article number for {entry.display} in other documents: {others}.")
    for row in rows:
        lines.append(f'<row doc="{short_ids[row.doc_index]}" page="{row.page}">')
        lines.append(_row(shown_header(row)))
        lines.append(_row(row.cells))
        lines.append("</row>")
        lines.extend(table_check_lines(row))
    lines.append("</evidence>")
    return "\n".join(lines)


__all__ = [
    "FILLED_MARK",
    "Evidence",
    "EvidenceRow",
    "RegistryEntry",
    "RegistryNote",
    "UNKNOWN_CODE_LIMIT",
    "UnknownCodes",
    "unknown_code_lines",
    "strict_fill_columns",
    "table_check_lines",
    "shown_header",
    "build_evidence",
    "registry_entries",
    "sizes_apart",
    "NamedProduct",
    "code_keys",
    "find_evidence",
    "is_product_table",
    "markdown_tables",
    "render_evidence",
]
