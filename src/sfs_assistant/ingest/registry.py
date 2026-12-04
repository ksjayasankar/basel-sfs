"""Product list (registry), built from the data (PRD 7.4).

Steps, in this order:

1. Seed codes from file names with the patterns in `sources.yaml` (source `filename`). Fastening
   system names from `sources.yaml` become entries of kind `system` (source `system`). Products
   named in a document label link that document to them; a label product that is not known yet
   is added (source `label`).
2. Read article numbers from table rows and text lines of the doc types in
   `registry.article_number_doc_types`: a row with a product code and a 6 to 8 digit number. A
   code cell that names no known product becomes a product of its own (source `table`) in doc
   types listed in `registry.new_product_doc_types`.
3. Aliases from `aliases.yaml` (an alias key resolves to its product).
4. Scan every page for known codes and exact article numbers.

`RP48` and `RP48N` stay two products and are recorded as related generations.

Everything here is a pure function of the parsed pages and the config objects; the database is
written by `build_index.py`. No product or folder name appears in this module (PRD goal G8).
"""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Literal, NamedTuple

from sfs_assistant.config import Alias, RegistryBuildSettings, SourcesConfig
from sfs_assistant.retrieval.entities import ProductMention, find_products
from sfs_assistant.retrieval.normalize import generation_base, normalize_code
from sfs_assistant.store import scan_codes

ProductSource = Literal["filename", "system", "label", "table"]


class PageRef(NamedTuple):
    sha256: str
    page: int
    part: int


@dataclass(frozen=True)
class RegistryPage:
    ref: PageRef
    text: str


@dataclass(frozen=True)
class RegistryDoc:
    sha256: str
    file_name: str
    doc_type: str
    label_products: tuple[str, ...]
    pages: tuple[RegistryPage, ...]


@dataclass
class ProductEntry:
    key: str
    display: str
    kind: Literal["product", "system"]
    source: ProductSource


@dataclass(frozen=True)
class ArticleEntry:
    number: str
    product_key: str
    variant: str | None
    display: str  # the code as written in the row, e.g. 'BS-6,1×300'
    ref: PageRef
    doc_type: str


@dataclass(frozen=True)
class UnresolvedRow:
    ref: PageRef
    doc_type: str
    text: str
    reason: str


@dataclass(frozen=True)
class PageLink:
    mentions: int  # lines on the page that name the product
    via: Literal["mention", "document", "both"]


@dataclass
class Registry:
    products: dict[str, ProductEntry] = field(default_factory=dict)
    aliases: dict[str, tuple[str, str]] = field(default_factory=dict)  # alias key -> (alias as written, product key)
    relations: set[tuple[str, str]] = field(default_factory=set)  # sorted key pairs
    doc_products: dict[str, dict[str, str]] = field(default_factory=dict)  # sha256 -> {product key: source}
    article_numbers: dict[str, list[ArticleEntry]] = field(default_factory=dict)
    product_pages: dict[str, dict[PageRef, PageLink]] = field(default_factory=dict)
    number_pages: dict[str, dict[PageRef, int]] = field(default_factory=dict)
    page_mentions: dict[PageRef, Counter[tuple[str, str | None]]] = field(default_factory=dict)  # aliases resolved
    counts: dict[str, int] = field(default_factory=dict)
    unresolved: list[UnresolvedRow] = field(default_factory=list)
    conflicts: list[dict[str, Any]] = field(default_factory=list)
    alias_errors: list[str] = field(default_factory=list)

    def known_keys(self) -> frozenset[str]:
        """Every key that `entities.find_products` should know: products, systems and aliases."""
        return frozenset(self.products) | frozenset(self.aliases)

    def resolve(self, key: str) -> str:
        """Product key for a registry key or alias key."""
        alias = self.aliases.get(key)
        return alias[1] if alias is not None else key

    def report(self) -> dict[str, Any]:
        """Counts and problem lists for `data/work/registry_report.json` (holds document text; never commit)."""
        by_source = Counter(entry.source for entry in self.products.values())
        return {
            "products": len(self.products),
            "products_by_source": dict(sorted(by_source.items())),
            "aliases": len(self.aliases),
            "relations": len(self.relations),
            "article_numbers": len(self.article_numbers),
            "article_number_entries": sum(len(v) for v in self.article_numbers.values()),
            "product_page_links": sum(len(v) for v in self.product_pages.values()),
            "number_page_links": sum(len(v) for v in self.number_pages.values()),
            "steps": dict(self.counts),
            "unresolved_rows": len(self.unresolved),
            "conflicts": self.conflicts,
            "alias_errors": self.alias_errors,
            "unresolved": [
                {"sha256": u.ref.sha256, "page": u.ref.page, "part": u.ref.part, "doc_type": u.doc_type,
                 "reason": u.reason, "text": u.text}
                for u in self.unresolved
            ],  # fmt: skip
        }


# --------------------------------------------------------------------------- step 1: seeds


def _add_product(registry: Registry, key: str, display: str, source: ProductSource, kind: str = "product") -> bool:
    if not key or key in registry.products:
        return False
    registry.products[key] = ProductEntry(key=key, display=display.strip(), kind=kind, source=source)  # type: ignore[arg-type]
    return True


def _link_doc(registry: Registry, sha256: str, key: str, source: str) -> None:
    links = registry.doc_products.setdefault(sha256, {})
    links.setdefault(key, source)


def seed_from_filenames(registry: Registry, docs: Sequence[RegistryDoc], sources: SourcesConfig) -> int:
    """Step 1: one product per file name that matches a pattern of its doc type. Returns products added."""
    patterns = sources.registry.compiled()
    added = 0
    for doc in docs:
        for pattern in patterns.get(doc.doc_type, ()):
            match = pattern.search(doc.file_name)
            if match is None:
                continue
            code = match.group("code").strip()
            key = normalize_code(code)
            if not key:
                continue
            added += _add_product(registry, key, code, "filename")
            _link_doc(registry, doc.sha256, key, "filename")
            break
    return added


def add_systems(registry: Registry, sources: SourcesConfig) -> int:
    """Step 1: fastening system names as entries of kind `system`."""
    return sum(_add_product(registry, normalize_code(s.name), s.name, "system", kind="system") for s in sources.systems)


def _resolve_whole(text: str, keys: frozenset[str]) -> list[ProductMention] | None:
    """Mentions that together cover the whole text, joined only by whitespace; None otherwise.

    A cell that holds a description with a code inside it is not a code cell, so a partial
    match does not count.
    """
    stripped = text.strip()
    if not stripped:
        return None
    mentions = find_products(stripped, keys, max_products=len(stripped))
    if not mentions:
        return None
    # What is left outside the mentions may be spaces and punctuation, but no letter or digit.
    position = 0
    leftover = []
    for mention in mentions:
        leftover.append(stripped[position : mention.start])
        position = mention.end
    leftover.append(stripped[position:])
    if any(ch.isalnum() for gap in leftover for ch in gap):
        return None
    return mentions


def add_label_products(registry: Registry, docs: Sequence[RegistryDoc]) -> int:
    """Step 1: link documents to the products their label names; add unknown ones (source `label`)."""
    added = 0
    for doc in docs:
        for written in doc.label_products:
            written = written.strip()
            key = normalize_code(written)
            if not key:
                continue
            keys = registry.known_keys()
            if key in keys:
                resolved = [registry.resolve(key)]
                entry = registry.products.get(key)
                # The document's own spelling ('BS-6,1') reads better than its file name's ('BS-6.1').
                seeded_here = registry.doc_products.get(doc.sha256, {}).get(key) == "filename"
                if entry is not None and entry.source == "filename" and seeded_here:
                    entry.display = written
            else:
                # 'Brand AB-6,1' names the known product AB-6,1; only a label entry with no known
                # code in it is a new product.
                mentions = find_products(written, keys, max_products=len(written))
                if mentions:
                    resolved = [registry.resolve(m.key) for m in mentions]
                else:
                    added += _add_product(registry, key, written, "label")
                    resolved = [key]
            for product_key in resolved:
                _link_doc(registry, doc.sha256, product_key, "label")
    return added


# --------------------------------------------------------------------------- step 2: article numbers


_SEPARATOR_ROW = re.compile(r"^\s*\|?\s*:?-{3,}:?\s*(\|\s*:?-{3,}:?\s*)*\|?\s*$")
_UNESCAPED_PIPE = re.compile(r"(?<!\\)\|")
_ESCAPE = re.compile(r"\\(.)")
_EMPHASIS = re.compile(r"\*\*|__")


def _number_pattern(min_digits: int, max_digits: int) -> re.Pattern[str]:
    """A standalone run of min to max digits: not part of a longer number, a decimal or a code with letters."""
    return re.compile(
        r"(?<![\d])(?<!\d[.,])(?<![^\W\d_])"
        rf"(\d{{{min_digits},{max_digits}}})"
        r"(?![\d])(?![.,]\d)(?![^\W\d_])"
    )


def _clean_cell(cell: str) -> str:
    return _EMPHASIS.sub("", _ESCAPE.sub(r"\1", cell)).strip()


def iter_blocks(text: str) -> Iterator[tuple[Literal["table", "line"], Any]]:
    """Split Markdown page text into tables (lists of rows of cells) and other non-empty lines."""
    table: list[list[str]] = []
    for line in text.splitlines():
        stripped = line.strip()
        if stripped.startswith("|"):
            if _SEPARATOR_ROW.match(stripped):
                continue
            inner = stripped[1:-1] if stripped.endswith("|") and len(stripped) > 1 else stripped[1:]
            table.append([_clean_cell(cell) for cell in _UNESCAPED_PIPE.split(inner)])
            continue
        if table:
            yield "table", table
            table = []
        if stripped:
            yield "line", stripped
    if table:
        yield "table", table


class _NumberRules:
    def __init__(self, settings: RegistryBuildSettings, min_digits: int, max_digits: int) -> None:
        self.settings = settings
        self.min_digits = min_digits
        self.max_digits = max_digits
        self.pattern = _number_pattern(min_digits, max_digits)

    def cell_numbers(self, cell: str) -> list[str] | None:
        """Article numbers of a cell that holds only digit groups; None for any other cell."""
        if not cell or not re.fullmatch(r"[\d\s]+", cell):
            return None
        numbers = [token for token in cell.split() if self.min_digits <= len(token) <= self.max_digits]
        return numbers or None

    def code_shaped(self, cell: str) -> bool:
        """A short cell that looks like a product code: letters plus digits or a hyphen ('ZD15', 'FI-H')."""
        if not cell or len(cell) > self.settings.code_cell_max_chars:
            return False
        if len(cell.split()) > self.settings.code_cell_max_words:
            return False
        key = normalize_code(cell)
        return any(ch.isalpha() for ch in key) and (any(ch.isdigit() for ch in key) or "-" in cell)

    def name_shaped(self, cell: str) -> bool:
        """A short item name of several words ('Battery charger AB 18V'): not a sentence, list or unit."""
        words = cell.split()
        if len(words) < 2 or len(words) > self.settings.code_cell_max_words:
            return False
        if len(cell) > self.settings.code_cell_max_chars or not cell[0].isalnum():
            return False
        if cell[-1] in _SENTENCE_END or ", " in cell:
            return False
        return any(sum(ch.isalpha() for ch in word) >= self.settings.name_min_letters for word in words)

    def plausible_number(self, number: str) -> bool:
        """False for a number that is more likely a phone number or a date than an article number."""
        if number.startswith("0"):  # a trunk prefix; article numbers are counted from 1
            return False
        first, last = self.settings.date_years
        for pattern in _COMPACT_DATES:
            try:
                day = datetime.strptime(number, pattern)
            except ValueError:
                continue
            # strptime also accepts one-digit months and days; only an exact compact date counts.
            if day.strftime(pattern) == number and first <= day.year <= last:
                return False
        return True


_SENTENCE_END = frozenset(".:;!?")
_COMPACT_DATES = ("%Y%m%d", "%d%m%Y")


def _names_any(cell: str, phrases: Sequence[str]) -> bool:
    folded = cell.casefold()
    return any(phrase.casefold() in folded for phrase in phrases)


def _product_number_columns(rows: Sequence[Sequence[str]], rules: _NumberRules) -> frozenset[int]:
    """Columns of article numbers when the table is a product table, else an empty set.

    A product table has, above its first row with an article number, a header row whose first
    cell names a code column and whose other cells name the article number column.
    """
    settings = rules.settings
    columns: set[int] = set()
    for row in rows:
        if any(rules.cell_numbers(cell) for cell in row):
            break
        if row and _names_any(row[0], settings.product_table_code_headers):
            columns.update(i for i, cell in enumerate(row) if _names_any(cell, settings.product_table_number_headers))
    return frozenset(columns)


class _NumberCollector:
    """Holds the state of step 2 while rows are read."""

    def __init__(self, registry: Registry, precedence: Mapping[str, int]) -> None:
        self.registry = registry
        self.precedence = precedence

    def add(self, number: str, product_key: str, variant: str | None, display: str, ref: PageRef, doc_type: str) -> None:
        self.add_group(number, [(product_key, variant)], display, ref, doc_type)

    def add_group(
        self,
        number: str,
        components: Sequence[tuple[str, str | None]],
        display: str,
        ref: PageRef,
        doc_type: str,
    ) -> None:
        """One article number for one product, or for a combination of several (one entry per component)."""
        entries = [ArticleEntry(number, key, variant, display.strip(), ref, doc_type) for key, variant in components]
        existing = self.registry.article_numbers.get(number)
        if not existing:
            self.registry.article_numbers[number] = entries
            return
        known = {(e.product_key, e.variant) for e in existing}
        if all((key, variant) in known for key, variant in components):
            return
        rank = self.precedence[doc_type]
        best = min(self.precedence[e.doc_type] for e in existing)
        self.registry.conflicts.append(
            {"number": number,
             "kept": [(e.product_key, e.variant, e.doc_type, e.display, e.ref.sha256, e.ref.page) for e in existing],
             "other": [(key, variant, doc_type, display.strip(), ref.sha256, ref.page) for key, variant in components]}
        )  # fmt: skip
        if rank < best:
            self.registry.article_numbers[number] = entries  # the earlier listed doc type wins
        elif rank == best:
            # Same kind of source disagrees: keep both, the conflict is reported.
            existing.extend(e for e in entries if (e.product_key, e.variant) not in known)


def _code_parts(cell: str, numbers: int, rules: _NumberRules) -> list[str] | None:
    """The codes in a code cell: one code, or one per number ('A-300 A-750' next to two numbers)."""
    parts = cell.split()
    if not parts or len(parts) not in (1, numbers) or not all(rules.code_shaped(part) for part in parts):
        return None
    return parts


def _code_column(rows: Sequence[Sequence[str]], rules: _NumberRules, keys: frozenset[str]) -> int | None:
    """Column holding the codes of a table, or None.

    Among rows with an article number, the column with the most distinct code-like values wins;
    distinct, because a column such as a drive type repeats a few short codes while every item has
    its own code. Leftmost on ties.
    """
    values: dict[int, set[str]] = {}
    for row in rows:
        numbers = sum(len(rules.cell_numbers(cell) or ()) for cell in row)
        if not numbers:
            continue
        for index, cell in enumerate(row):
            if rules.cell_numbers(cell) is not None:
                continue
            if _code_parts(cell, numbers, rules) is not None or _resolve_cell(cell, keys) is not None:
                values.setdefault(index, set()).add(cell)
    if not values:
        return None
    best = max(len(v) for v in values.values())
    return min(index for index, v in values.items() if len(v) == best)


def _is_named_item(
    row: Sequence[str],
    numbers: Sequence[str],
    number_cells: set[int],
    number_columns: frozenset[int],
    rules: _NumberRules,
) -> bool:
    """A row of a product table whose first cell names one item and whose number is its article number."""
    if len(numbers) != 1 or len(number_cells) != 1 or not row or 0 in number_cells:
        return False
    if not number_cells <= number_columns:
        return False  # the number is not under an article number header (a date, a phone, a size)
    name = row[0]
    if _names_any(name, rules.settings.product_table_code_headers):
        return False  # a repeated header row
    return rules.name_shaped(name) and rules.plausible_number(numbers[0])


def _read_table(
    rows: Sequence[Sequence[str]],
    ref: PageRef,
    doc_type: str,
    rules: _NumberRules,
    collector: _NumberCollector,
    allow_new: bool,
) -> int:
    """Article numbers from one Markdown table. Returns the number of products added (source `table`)."""
    registry = collector.registry
    keys = registry.known_keys()
    code_column = _code_column(rows, rules, keys) if allow_new else None
    number_columns = _product_number_columns(rows, rules) if allow_new else frozenset()
    pending: list[tuple[list[str], list[str]]] = []  # (codes, numbers) of rows that name new products
    number_rows = []
    for row in rows:
        number_cells = {i for i, cell in enumerate(row) if rules.cell_numbers(cell) is not None}
        if number_cells:
            number_rows.append((row, number_cells, _side_by_side(row, number_cells, keys, rules)))
    layout = _side_layout(pairs for _row, _cells, pairs in number_rows)
    for row, number_cells, pairs in number_rows:
        numbers = [n for i in sorted(number_cells) for n in (rules.cell_numbers(row[i]) or ())]
        code_cells = [
            (index, cell, found) for index, cell in enumerate(row)
            if index not in number_cells and (found := _resolve_cell(cell, keys)) is not None
        ]  # fmt: skip
        code_index, resolved_cell, resolved = code_cells[0] if code_cells else (-1, "", None)
        row_text = " | ".join(row)
        if pairs is not None:
            # Several items side by side, each code cell followed by its own number ('sleeve | PU |
            # number | fastener | PU | number').
            for pair in pairs:
                key, variant, surface = pair.code
                collector.add(pair.number, registry.resolve(key), variant, surface, ref, doc_type)
            continue
        if len(code_cells) > 1:
            # Codes in several cells that do not each have their own number: which number belongs
            # to which code cannot be told.
            registry.unresolved.append(UnresolvedRow(ref, doc_type, row_text, "codes and numbers do not pair up"))
            continue
        if code_index in layout and number_cells != {layout[code_index]}:
            # In a side-by-side table this code's number belongs in another column; a number found
            # elsewhere is another item's, shifted into this row when the table was read.
            registry.unresolved.append(UnresolvedRow(ref, doc_type, row_text, "number not in the code's column"))
            continue
        if resolved is not None:
            if len(resolved) == len(numbers):
                for (key, variant, surface), number in zip(resolved, numbers, strict=True):
                    collector.add(number, registry.resolve(key), variant, surface, ref, doc_type)
            elif allow_new and len(numbers) == 1 and rules.code_shaped(resolved_cell):
                # Several known codes joined in one code with one number ('PLATE-40/SCREW-5×25'):
                # a pre-assembled combination, which is an item of its own.
                pending.append(([resolved_cell], numbers))
            elif len(numbers) == 1 and _joined_by_slash(resolved_cell, resolved):
                # The same combination where no new product may be made: the number belongs to
                # each known component, with the combination as written for its display.
                components = [(registry.resolve(key), variant) for key, variant, _surface in resolved]
                collector.add_group(numbers[0], components, resolved_cell, ref, doc_type)
            else:
                registry.unresolved.append(UnresolvedRow(ref, doc_type, row_text, "codes and numbers do not pair up"))
            continue

        if code_column is not None and code_column < len(row) and code_column not in number_cells:
            parts = _code_parts(row[code_column], len(numbers), rules)
            # One code per number: 'A-300 A-750' next to '1379406 1379407' pairs in order.
            if parts is not None and len(parts) == len(numbers):
                pending.append((parts, numbers))
                continue
        if _is_named_item(row, numbers, number_cells, number_columns, rules):
            # An item named in words ('Battery charger 18V'), such as an accessory without a code.
            pending.append(([row[0]], numbers))
            continue
        registry.unresolved.append(UnresolvedRow(ref, doc_type, row_text, "no product code in the row"))
    return _add_new_products(pending, ref, doc_type, rules, collector)


_Code = tuple[str, str | None, str]  # (key, variant, surface)


class _SidePair(NamedTuple):
    code_column: int
    number_column: int
    code: _Code
    number: str


def _side_by_side(
    row: Sequence[str],
    number_cells: set[int],
    keys: frozenset[str],
    rules: _NumberRules,
) -> list[_SidePair] | None:
    """(code, number) pairs of a row that lists two or more items side by side, else None.

    Each cell of known codes opens a segment that runs to the next one; every segment must hold
    exactly one code and exactly one article number, and no number may stand before the first code.
    """
    pairs: list[_SidePair] = []
    code: tuple[int, _Code] | None = None
    numbers: list[tuple[int, str]] = []
    for index, cell in enumerate(row):
        if index in number_cells:
            if code is None:
                return None
            numbers.extend((index, n) for n in rules.cell_numbers(cell) or ())
            continue
        resolved = _resolve_cell(cell, keys)
        if resolved is None:
            continue
        if len(resolved) != 1:
            return None
        if code is not None:
            if len(numbers) != 1:
                return None
            pairs.append(_SidePair(code[0], numbers[0][0], code[1], numbers[0][1]))
        code, numbers = (index, resolved[0]), []
    if code is None or len(numbers) != 1:
        return None
    pairs.append(_SidePair(code[0], numbers[0][0], code[1], numbers[0][1]))
    return pairs if len(pairs) >= 2 else None


def _side_layout(side_rows: Iterable[list[_SidePair] | None]) -> dict[int, int | None]:
    """Code column -> its number column, as the side-by-side rows of a table show it (None if they disagree)."""
    layout: dict[int, int | None] = {}
    for pairs in side_rows:
        for pair in pairs or ():
            if layout.setdefault(pair.code_column, pair.number_column) != pair.number_column:
                layout[pair.code_column] = None
    return layout


def _joined_by_slash(cell: str, resolved: Sequence[tuple[str, str | None, str]]) -> bool:
    """True when the cell is two or more codes, each joined to the next by a slash ('A×60/B-4,8×70')."""
    if len(resolved) < 2:
        return False
    stripped = cell.strip()
    position = 0
    gaps: list[str] = []
    for _key, _variant, surface in resolved:
        start = stripped.find(surface, position)
        if start < 0:
            return False
        gaps.append(stripped[position:start])
        position = start + len(surface)
    # The first gap is before the first code; every gap between two codes must hold a slash.
    return all("/" in gap for gap in gaps[1:])


# A known code followed by a range after a slash ('AB50/130-170'), which the general code rules
# do not read as a size.
_KNOWN_PLUS_SIZE = re.compile(r"^(?P<base>.+?)\s*/\s*(?P<size>\d[\d.,/\-]*[A-Za-z]?)$")


def _resolve_cell(cell: str, keys: frozenset[str]) -> list[tuple[str, str | None, str]] | None:
    """(key, variant, surface) for every code in a code cell, or None when the cell is not made of known codes."""
    mentions = _resolve_whole(cell, keys)
    if mentions is not None:
        return [(m.key, m.variant, m.surface) for m in mentions]
    match = _KNOWN_PLUS_SIZE.match(cell.strip())
    if match is None:
        return None
    base = _resolve_whole(match.group("base"), keys)
    if base is None or len(base) != 1 or base[0].variant is not None:
        return None
    size = re.sub(r"(?<=\d),(?=\d)", ".", match.group("size"))
    return [(base[0].key, size.upper(), cell.strip())]


# A size written at the end of a code: '×100', 'x 12,5', or '×70n' before a generation letter.
# After a digit the sign may be a letter x; after a letter only a real sign counts, so that a code
# such as 'BOX100' is never cut into 'BO' and size 100.
_WRITTEN_SIZE = re.compile(
    r"^(?P<base>.*?)(?:(?<=\d)\s*[×xX*∗]|(?<=[^\W\d_])\s*[×*∗])\s*(?P<size>\d+(?:[.,]\d+)?)(?P<letter>[A-Za-z])?$"
)


def _sized(code: str) -> tuple[str, str, str] | None:
    """('IR2-M-4,8×100') -> ('IR2-M-4,8', key 'IR2M4.8', variant '100'); ('FI-X-9×70n') -> ('FI-X-9n', 'FIX9N', '70')."""
    match = _WRITTEN_SIZE.match(code.strip())
    if match is None:
        return None
    base = match.group("base") + (match.group("letter") or "")
    key = normalize_code(base)
    if not any(ch.isalpha() for ch in key):
        return None
    return base, key, normalize_code(match.group("size"))


def _add_new_products(
    pending: Sequence[tuple[list[str], list[str]]],
    ref: PageRef,
    doc_type: str,
    rules: _NumberRules,
    collector: _NumberCollector,
) -> int:
    """Create products for code cells that named no known product.

    When several codes of one table share a base and differ only in a trailing size, as the
    rows of a product range do, the base becomes the product and the size its variant. Otherwise
    each code is a product of its own.
    """
    registry = collector.registry
    bases = Counter(sized[1] for parts, _ in pending for part in parts if (sized := _sized(part)) is not None)
    added = 0
    for parts, numbers in pending:
        for part, number in zip(parts, numbers, strict=True):
            sized = _sized(part)
            if sized is not None and bases[sized[1]] >= rules.settings.new_product_min_sizes:
                base_display, key, variant = sized
                added += _add_product(registry, key, base_display, "table")
                collector.add(number, key, variant, part, ref, doc_type)
            else:
                key = normalize_code(part)
                added += _add_product(registry, key, part, "table")
                collector.add(number, key, None, part, ref, doc_type)
    return added


def _read_line(line: str, ref: PageRef, doc_type: str, rules: _NumberRules, collector: _NumberCollector) -> None:
    """Article number from a text line with exactly one resolvable code and one number."""
    numbers = rules.pattern.findall(line)
    if not numbers:
        return
    registry = collector.registry
    keys = registry.known_keys()
    mentions = find_products(line, keys, max_products=len(line))
    if not mentions:
        return
    if len(mentions) == 1 and len(numbers) == 1:
        mention = mentions[0]
        collector.add(numbers[0], registry.resolve(mention.key), mention.variant, mention.surface, ref, doc_type)
        return
    registry.unresolved.append(UnresolvedRow(ref, doc_type, line, "line with several codes or numbers"))


def extract_article_numbers(
    registry: Registry,
    docs: Sequence[RegistryDoc],
    settings: RegistryBuildSettings,
    *,
    min_digits: int,
    max_digits: int,
) -> int:
    """Step 2. Reads the doc types of `settings.article_number_doc_types` in that order.

    Returns the number of products added from code cells (source `table`).
    """
    precedence = {doc_type: rank for rank, doc_type in enumerate(settings.article_number_doc_types)}
    rules = _NumberRules(settings, min_digits, max_digits)
    collector = _NumberCollector(registry, precedence)
    new_types = set(settings.new_product_doc_types)
    added = 0
    ordered = sorted((d for d in docs if d.doc_type in precedence), key=lambda d: precedence[d.doc_type])
    for doc in ordered:
        for page in doc.pages:
            for kind, block in iter_blocks(page.text):
                if kind == "table":
                    added += _read_table(block, page.ref, doc.doc_type, rules, collector, doc.doc_type in new_types)
                else:
                    _read_line(block, page.ref, doc.doc_type, rules, collector)
    return added


# --------------------------------------------------------------------------- step 3: aliases


def add_aliases(registry: Registry, aliases: Iterable[Alias]) -> int:
    """Manual aliases from aliases.yaml. An alias whose product is unknown is reported, not added."""
    added = 0
    for alias in aliases:
        alias_key = normalize_code(alias.alias)
        target = normalize_code(alias.product)
        target = registry.resolve(target)
        if target not in registry.products:
            registry.alias_errors.append(f"alias {alias.alias!r}: product {alias.product!r} is not in the registry")
            continue
        if not alias_key or alias_key in registry.products:
            registry.alias_errors.append(f"alias {alias.alias!r} is itself a product code; ignored")
            continue
        if alias_key not in registry.aliases:
            registry.aliases[alias_key] = (alias.alias.strip(), target)
            added += 1
    return added


# --------------------------------------------------------------------------- step 4: page scan


def scan_pages(registry: Registry, docs: Sequence[RegistryDoc], *, min_digits: int, max_digits: int) -> None:
    """Record which pages name which product (lines per page) and which hold each known article number."""
    keys = registry.known_keys()
    numbers_pattern = _number_pattern(min_digits, max_digits)
    for doc in docs:
        for page in doc.pages:
            mentions: Counter[tuple[str, str | None]] = Counter()
            for (key, variant), count in scan_codes(page.text, keys).items():
                mentions[(registry.resolve(key), variant)] += count
            registry.page_mentions[page.ref] = mentions
            per_product: Counter[str] = Counter()
            for (key, _variant), count in mentions.items():
                per_product[key] += count
            for key, count in per_product.items():
                registry.product_pages.setdefault(key, {})[page.ref] = PageLink(count, "mention")
            found = Counter(n for n in numbers_pattern.findall(page.text) if n in registry.article_numbers)
            for number, count in found.items():
                registry.number_pages.setdefault(number, {})[page.ref] = count


def link_documents(registry: Registry, docs: Sequence[RegistryDoc], max_products: int) -> int:
    """Link every page of a document to the products its file name or label names, if it names few.

    A document about at most `max_products` products is about each of them on every page (a
    product sheet's later pages may not repeat the code). Returns the links added.
    """
    added = 0
    for doc in docs:
        products = registry.doc_products.get(doc.sha256, {})
        if not products or len(products) > max_products:
            continue
        for key in products:
            links = registry.product_pages.setdefault(key, {})
            for page in doc.pages:
                link = links.get(page.ref)
                if link is None:
                    links[page.ref] = PageLink(0, "document")
                    added += 1
                elif link.via == "mention":
                    links[page.ref] = PageLink(link.mentions, "both")
    return added


def relate_generations(registry: Registry) -> int:
    """Record `RP48N`-style products as related to `RP48`, and generations of one base to each other."""
    by_base: dict[str, list[str]] = {}
    for key, entry in registry.products.items():
        if entry.kind != "product":
            continue
        split = generation_base(key)
        if split is None:
            continue
        base = split[0]
        by_base.setdefault(base, []).append(key)
        if base in registry.products:
            registry.relations.add(tuple(sorted((key, base))))  # type: ignore[arg-type]
    for keys in by_base.values():
        for i, first in enumerate(sorted(keys)):
            for second in sorted(keys)[i + 1 :]:
                registry.relations.add((first, second))
    return len(registry.relations)


# --------------------------------------------------------------------------- all steps


def build_registry(
    docs: Sequence[RegistryDoc],
    sources: SourcesConfig,
    aliases: Sequence[Alias],
    settings: RegistryBuildSettings,
    *,
    min_digits: int,
    max_digits: int,
) -> Registry:
    """Run every step and return the registry with per-step counts."""
    registry = Registry()
    registry.counts["filename"] = seed_from_filenames(registry, docs, sources)
    registry.counts["system"] = add_systems(registry, sources)
    registry.counts["label"] = add_label_products(registry, docs)
    registry.counts["table"] = extract_article_numbers(
        registry, docs, settings, min_digits=min_digits, max_digits=max_digits
    )
    registry.counts["article_numbers"] = len(registry.article_numbers)
    registry.counts["alias"] = add_aliases(registry, aliases)
    scan_pages(registry, docs, min_digits=min_digits, max_digits=max_digits)
    registry.counts["page_links_by_mention"] = sum(len(v) for v in registry.product_pages.values())
    registry.counts["page_links_by_document"] = link_documents(registry, docs, settings.doc_link_max_products)
    registry.counts["number_page_links"] = sum(len(v) for v in registry.number_pages.values())
    registry.counts["relations"] = relate_generations(registry)
    registry.counts["unresolved_rows"] = len(registry.unresolved)
    return registry
