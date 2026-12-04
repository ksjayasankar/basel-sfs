"""Apertus labels each document (PRD 7.3).

One call per parsed document, with the file path, the text of the first kept page and the start of
the second kept page. Apertus returns title, document type, products, version, date, languages and a
one-sentence summary as JSON. Code then checks what the model cannot be trusted with:

- `doc_type` must come from the closed list in `sources.yaml` (enforced by the JSON schema).
- `doc_date` and `version` must be present in the file path or in the text that was sent; a date is
  kept only to the precision the source shows. Anything else becomes null and is counted.
- `products` must appear in the file path or the text that was sent.
- `languages` come from the parser's language detection when it has any.

Results are cached under `data/work/labels/<sha256>.json`, keyed by model, prompt version and a hash
of the input.
"""

from __future__ import annotations

import calendar
import hashlib
import json
import logging
import re
import time
from collections import Counter
from collections.abc import Sequence
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import date
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, Field, create_model

from sfs_assistant.config import Settings, SourcesConfig, load_sources
from sfs_assistant.ingest.parse import ParsedFile, ParsedPage
from sfs_assistant.ingest.vision import (
    iter_parsed_files,
    kept_pages,
    load_vision,
    matches_any,
    page_needs_vision,
    write_json_atomic,
)
from sfs_assistant.llm import ApertusClient, GatewayError

logger = logging.getLogger(__name__)

SCHEMA_VERSION = 1
LABELS_DIR = "labels"
REPORT_FILE = "label_report.json"

# Bump whenever the prompt, the schema or the checks change: cached labels with another version are redone.
PROMPT_VERSION = "label-v6"

LABEL_SYSTEM_PROMPT = """You label technical documents for a document search index. You get a document's file path, the text of its first page and the start of its second page. Reply with one JSON object.

Fields:
- title: the title printed on the document (title block, header or footer line), including the kind of document as printed there, for example "Product Sheet XY-1", "Declaration of Performance XY-1" or "Installation Manual Z". Keep the product or system name that the title contains. A bare product code is not a title: if the printed title is only a code, put the kind of document in front of it, taken from the header, footer or file name (for example "Product Sheet XY-1" for "XY-1_Product Sheet_EN.pdf"). A file name with underscores is not a title: use it only when the pages show no title. Give the title only: no language, no version, no date and no page number. Do not invent a title.
- doc_type: one value from the allowed list. Use the folder default unless the text clearly shows the document is of another listed type.
- products: the product codes (short designations such as \"AB-4,8\" or \"XY-82x40\") of the products this document is about, written exactly as in the document, without length or size variants (for example "AB-4,8", not "AB-4,8×60" and "AB-4,8×80"). Never put a description or a company name here. Do not list every code the text mentions, only the subject of the document. Use an empty list when the document is not about one or a few specific products.
- version: the document version exactly as written (for example "V2.10"), or null if none is shown.
- doc_date: the document's date in the form YYYY-MM-DD, YYYY-MM or YYYY, using only the precision shown in the file path or the text (never write 00 for an unknown month or day). Use null if neither shows a date. Never guess a date.
- languages: ISO 639-1 codes of the languages the text is written in, for example ["en"].
- summary: one sentence in English that says what the document is and what it covers."""


class DocLabel(BaseModel):
    """The seven label fields of PRD 7.3, after the checks in this module."""

    title: str
    doc_type: str
    products: list[str]
    version: str | None
    doc_date: str | None
    languages: list[str]
    summary: str


class LabelChecks(BaseModel):
    date_rejected: bool = False
    date_precision_reduced: bool = False
    version_rejected: bool = False
    products_dropped: list[str] = Field(default_factory=list)
    products_collapsed: bool = False
    languages_from_parser: bool = False
    # What the model said, kept for review when a value was rejected or changed.
    model_doc_date: str | None = None
    model_version: str | None = None


class LabelRecord(BaseModel):
    """One cached label, stored as `data/work/labels/<sha256>.json`."""

    schema_version: int = SCHEMA_VERSION
    sha256: str
    rel_path: str
    model: str
    prompt_version: str
    input_hash: str
    provisional: bool
    label: DocLabel
    checks: LabelChecks
    latency_s: float
    prompt_tokens: int = 0
    completion_tokens: int = 0


class LabelFailure(BaseModel):
    rel_path: str
    error: str


class LabelReport(BaseModel):
    model: str
    prompt_version: str
    documents: int
    cached: int
    labelled: int
    failed: int
    skipped_no_pages: int
    provisional: int
    dates_rejected: int
    dates_precision_reduced: int
    versions_rejected: int
    products_dropped: int
    rate_limited: int
    retried_calls: int
    doc_types: dict[str, int]
    seconds: float
    prompt_tokens: int
    completion_tokens: int
    failures: list[LabelFailure]


# --------------------------------------------------------------------------- schema


def label_schema(doc_types: Sequence[str]) -> type[BaseModel]:
    """Pydantic model for the model's reply, with `doc_type` restricted to the configured list.

    Built at run time because the list lives in `sources.yaml`. No float fields: a free float made
    the model run on to max_tokens on this gateway.
    """
    if not doc_types:
        raise ValueError("doc_types must not be empty")
    doc_type_literal: Any = Literal[tuple(doc_types)]  # type: ignore[valid-type]
    return create_model(
        "DocumentLabel",
        title=(str, ...),
        doc_type=(doc_type_literal, ...),
        products=(list[str], ...),
        version=(str | None, ...),
        doc_date=(str | None, ...),
        languages=(list[str], ...),
        summary=(str, ...),
    )


# --------------------------------------------------------------------------- input


class LabelInput(BaseModel):
    sha256: str
    rel_path: str
    path: str  # rel_path without the download folder: what the model sees and what the checks search
    doc_type_hint: str | None
    first_page: str
    second_page: str
    parser_languages: list[str]
    provisional: bool
    has_pages: bool


def _page_text(file: ParsedFile, page: ParsedPage, work_dir: Path, settings: Settings, sources: SourcesConfig) -> tuple[str, bool]:
    """Text to use for one page and whether it is still missing a needed transcription.

    A vision transcription wins over the native text when it has content.
    """
    native = "" if page.garbled else (page.text or "")  # garbled text is unreadable; never send it
    if not page_needs_vision(file, page, settings, sources):
        return native, False
    assert page.image_sha256 is not None  # checked by page_needs_vision
    record = load_vision(work_dir, page.image_sha256)
    if record is None:
        return native, True
    return (record.text if record.text.strip() else native), False


def document_path(rel_path: str, skip_components: int) -> str:
    """The relative path without its first `skip_components` folders; the file name is always kept."""
    parts = rel_path.replace("\\", "/").split("/")
    keep = max(1, len(parts) - skip_components)
    return "/".join(parts[-keep:])


def build_label_input(file: ParsedFile, work_dir: Path, settings: Settings, sources: SourcesConfig) -> LabelInput:
    """First kept page in full (up to a safety cap), and the start of the second kept page."""
    kept = kept_pages(file)
    first_text, second_text = "", ""
    missing = False
    if kept:
        first_text, missing_first = _page_text(file, kept[0], work_dir, settings, sources)
        first_text = first_text[: settings.ingest.label_first_page_chars]
        missing = missing_first
    if len(kept) > 1:
        second_text, missing_second = _page_text(file, kept[1], work_dir, settings, sources)
        second_text = second_text[: settings.ingest.label_second_page_chars]
        missing = missing or missing_second
    languages = Counter(page.language.lower() for page in kept if page.language)
    return LabelInput(
        sha256=file.sha256,
        rel_path=file.rel_path,
        path=document_path(file.rel_path, settings.ingest.label_path_skip_components),
        doc_type_hint=file.doc_type_hint,
        first_page=first_text,
        second_page=second_text,
        parser_languages=[code for code, _ in languages.most_common()],
        provisional=missing,
        has_pages=bool(kept),
    )


def input_hash(item: LabelInput, doc_types: Sequence[str]) -> str:
    """Hash of everything the model sees, so a cached label is redone when its input changes."""
    payload = {
        "path": item.path,
        "doc_type_hint": item.doc_type_hint,
        "first_page": item.first_page,
        "second_page": item.second_page,
        "parser_languages": item.parser_languages,
        "doc_types": list(doc_types),
    }
    return hashlib.sha256(json.dumps(payload, ensure_ascii=False, sort_keys=True).encode("utf-8")).hexdigest()


def label_messages(item: LabelInput, doc_types: Sequence[str]) -> list[dict[str, Any]]:
    default = item.doc_type_hint if item.doc_type_hint in doc_types else None
    user = "\n".join(
        [
            f"File path: {item.path}",
            f"Allowed doc_type values: {', '.join(doc_types)}",
            f"Folder default doc_type: {default or 'none, choose from the allowed values'}",
            "",
            "--- First page ---",
            item.first_page.strip() or "(no text)",
            "",
            "--- Start of second page ---",
            item.second_page.strip() or "(no second page)",
        ]
    )
    return [{"role": "system", "content": LABEL_SYSTEM_PROMPT}, {"role": "user", "content": user}]


# --------------------------------------------------------------------------- source checks

_MONTHS: dict[str, int] = {}
for _number, _names in {
    1: "january jan januar janvier janv janv. gennaio genn gen jänner jaenner",
    2: "february feb februar février fevrier févr fevr févr. febbraio",
    3: "march mar märz maerz mär mars marzo",
    4: "april apr avril avr avr. aprile",
    5: "may mai maggio mag",
    6: "june jun juni juin giugno giu",
    7: "july jul juli juillet juil juil. luglio lug",
    8: "august aug août aout agosto ago",
    9: "september sep sept september septembre settembre set",
    10: "october oct okt oktober octobre ottobre ott",
    11: "november nov novembre",
    12: "december dec dez dezember décembre decembre déc dicembre dic",
}.items():
    for _name in _names.split():
        _MONTHS[_name.rstrip(".")] = _number

_MONTH_ALT = "|".join(sorted((re.escape(name) for name in _MONTHS), key=len, reverse=True))
_SEP = r"[-_./ ]"
_NUMERIC_DATE_PATTERNS: list[tuple[re.Pattern[str], str]] = [
    (re.compile(rf"(?<!\d)(\d{{4}}){_SEP}(\d{{1,2}}){_SEP}(\d{{1,2}})(?![\d:])"), "ymd"),
    (re.compile(rf"(?<!\d)(\d{{1,2}}){_SEP}(\d{{1,2}}){_SEP}(\d{{4}})(?!\d)"), "dmy"),
    (re.compile(rf"(?<!\d)(\d{{4}}){_SEP}(\d{{1,2}})(?![\d:])"), "ym"),
    (re.compile(rf"(?<!\d)(\d{{1,2}}){_SEP}(\d{{4}})(?!\d)"), "my"),
]
_NAMED_DATE_PATTERNS: list[tuple[re.Pattern[str], str]] = [
    (re.compile(rf"(?<!\d)(\d{{1,2}})\.?\s*(?:de\s+)?({_MONTH_ALT})\.?\s*(\d{{4}})(?!\d)", re.IGNORECASE), "d_name_y"),
    (re.compile(rf"\b({_MONTH_ALT})\.?\s+(\d{{1,2}}),?\s+(\d{{4}})(?!\d)", re.IGNORECASE), "name_d_y"),
    (re.compile(rf"\b({_MONTH_ALT})\.?\s*,?\s*(\d{{4}})(?!\d)", re.IGNORECASE), "name_y"),
]
_YEAR_IN_PATH = re.compile(r"(?<![\d:])(?P<year>\d{4})(?![\d:-])")
_YEAR_IN_TEXT = re.compile(
    r"(?i)(?:©|\(c\)|copyright|edition|édition|edizione|ausgabe|auflage|stand|version|issued|issue|"
    r"date|datum|data|valid from|gültig ab)\D{0,15}?(?<!\d)(?P<year>\d{4})(?![\d:])"
)

DateParts = tuple[int, int | None, int | None]


def _valid(year: int, month: int | None, day: int | None) -> bool:
    if not 1900 <= year <= 2100:
        return False
    if month is None:
        return day is None
    if not 1 <= month <= 12:
        return False
    return day is None or 1 <= day <= calendar.monthrange(year, month)[1]


def _after_standard_code(text: str, start: int) -> bool:
    """True if a number at `start` follows a standard or approval prefix such as "EN " or "ISO "."""
    return re.search(r"\b[A-Z]{2,5}[ -]?$", text[max(0, start - 7) : start]) is not None


def find_dates(source: str, *, path: str = "") -> set[DateParts]:
    """Every (year, month, day) the path or text shows; month and day are None where not shown.

    Numeric `a.b.yyyy` dates are read day first, as in European documents; when that is impossible
    (a > 12 is not a month, b > 12 is not a day) the other reading is used. Numbers that belong to a
    standard ("EN 1995-1-1:2004") are not dates. A year on its own counts only in the path (a folder
    or file name such as "2016" or "manual_2016.pdf") or after a word that marks a document date in
    the text (copyright sign, edition, version, issued, date and their DE, FR, IT forms).
    """
    found: set[DateParts] = set()
    combined = f"{path}\n{source}"
    for pattern, kind in _NUMERIC_DATE_PATTERNS:
        for match in pattern.finditer(combined):
            if _after_standard_code(combined, match.start()):
                continue
            numbers = [int(group) for group in match.groups()]
            candidates: list[DateParts] = []
            if kind == "ymd":
                candidates = [(numbers[0], numbers[1], numbers[2])]
            elif kind == "dmy":
                candidates = [(numbers[2], numbers[1], numbers[0])]
                if not _valid(*candidates[0]):
                    candidates.append((numbers[2], numbers[0], numbers[1]))
            elif kind == "ym":
                candidates = [(numbers[0], numbers[1], None)]
            elif kind == "my":
                candidates = [(numbers[1], numbers[0], None)]
            for parts in candidates:
                if _valid(*parts):
                    found.add(parts)
                    break
    for pattern, kind in _NAMED_DATE_PATTERNS:
        for match in pattern.finditer(combined):
            groups = match.groups()
            if kind == "d_name_y":
                parts = (int(groups[2]), _MONTHS[groups[1].lower().rstrip(".")], int(groups[0]))
            elif kind == "name_d_y":
                parts = (int(groups[2]), _MONTHS[groups[0].lower().rstrip(".")], int(groups[1]))
            else:
                parts = (int(groups[1]), _MONTHS[groups[0].lower().rstrip(".")], None)
            if _valid(*parts):
                found.add(parts)
    for pattern, text in ((_YEAR_IN_PATH, path), (_YEAR_IN_TEXT, source)):
        for match in pattern.finditer(text):
            year = int(match.group("year"))
            if _valid(year, None, None):
                found.add((year, None, None))
    return found


_ISO = re.compile(r"^(\d{4})(?:-(\d{2})(?:-(\d{2}))?)?$")


def parse_model_date(value: str) -> DateParts | None:
    """Read the model's date. ISO forms first; otherwise one unambiguous date written another way."""
    value = value.strip()
    match = _ISO.match(value)
    if match:
        # The model sometimes writes an unknown month or day as 00 ("2016-11-00"); read that as absent.
        year, month, day = (int(group) if group and int(group) else None for group in match.groups())
        if year is None or (month is None and day is not None):
            return None
        return (year, month, day) if _valid(year, month, day) else None
    candidates = {parts for parts in find_dates(value) if parts[1] is not None} or find_dates(value)
    most_precise = [parts for parts in candidates if not any(_less_precise(parts, other) for other in candidates)]
    return most_precise[0] if len(most_precise) == 1 else None


def _less_precise(a: DateParts, b: DateParts) -> bool:
    """True if `b` is the same date as `a` with more components."""
    return a != b and a[0] == b[0] and (a[1] is None or a[1] == b[1]) and (a[2] is None or a[2] == b[2])


def _format(parts: DateParts) -> str:
    year, month, day = parts
    if month is None:
        return f"{year:04d}"
    if day is None:
        return f"{year:04d}-{month:02d}"
    return date(year, month, day).isoformat()


def check_date(value: str | None, source: str, *, path: str = "") -> tuple[str | None, bool, bool]:
    """Keep the model's date only as far as the source shows it.

    Returns (date or None, rejected, precision_reduced). A date whose year and month (or year alone)
    appear in the source, but not its day, is cut back to the precision the source shows.
    """
    if value is None or not value.strip():
        return None, False, False
    parts = parse_model_date(value)
    if parts is None:
        return None, True, False
    shown = find_dates(source, path=path)
    if any(s == parts or _less_precise(parts, s) for s in shown):
        return _format(parts), False, False
    # The source shows this date only with fewer components (for example "January 2026" for 2026-01-06).
    truncations = [s for s in shown if _less_precise(s, parts)]
    if not truncations:
        return None, True, False
    best = max(truncations, key=lambda s: (s[1] is not None, s[2] is not None))
    if best[1] is None and any(s[0] == parts[0] and s[1] is not None for s in shown):
        # Only the year matches, while the source shows a month for that year that the model did not pick.
        return None, True, False
    return _format(best), False, True


def _version_core(value: str) -> str:
    return re.sub(r"(?i)^(?:version|vers\.?|ver\.?|rev\.?|revision|v)\s*", "", value.strip())


def check_version(value: str | None, source: str) -> tuple[str | None, bool]:
    """Keep the version only if it is written in the source. Returns (version or None, rejected)."""
    if value is None or not value.strip():
        return None, False
    version = value.strip()
    # Boundaries are letters and digits only: "_" and "." separate a version in file names such as "x_EN_V3.01.pdf".
    exact = re.compile(rf"(?<![A-Za-z0-9.]){re.escape(version)}(?![A-Za-z0-9]|\.\d)", re.IGNORECASE)
    if exact.search(source):
        return version, False
    core = _version_core(version)
    if core and re.search(r"\d", core):
        prefixed = re.compile(
            rf"(?i)(?<![A-Za-z0-9])(?:version|vers\.?|ver\.?|rev\.?|revision|v)\s*{re.escape(core)}(?![0-9]|\.\d)"
        )
        if prefixed.search(source):
            return version, False
    return None, True


def _code_key(code: str) -> str:
    return re.sub(r"[^0-9A-Z]", "", code.upper().replace("×", "X"))


def check_products(products: Sequence[str], source: str) -> tuple[list[str], list[str]]:
    """Keep product codes that appear in the source, compared without separators and case.

    Returns (kept, dropped). Duplicates (same key) are removed, keeping the first spelling.
    """
    source_key = _code_key(source)
    kept: list[str] = []
    dropped: list[str] = []
    seen: set[str] = set()
    for product in products:
        name = product.strip()
        key = _code_key(name)
        if not key or key in seen:
            continue
        seen.add(key)
        (kept if key in source_key else dropped).append(name)
    return kept, dropped


# A code followed by a size ("AB-4,8×60", "RP48×20n", "CD-LN×40"); a trailing footnote star is ignored.
_SIZE_VARIANT = re.compile(r"^(?P<head>.*[A-Za-z0-9])\s*[×xX*]\s*\d+(?:[.,]\d+)?(?P<tail>[A-Za-z]*)\**$")


def collapse_variants(products: Sequence[str], source: str) -> tuple[list[str], bool]:
    """Replace a list of size variants of one product by the product code.

    The model sometimes lists every length of a product ("AB-4,8×60", "AB-4,8×80", ...) instead of
    the product. When two or more entries reduce to the same code once the size is removed, and that
    code is written in the source as a code of its own (not only as the start of a variant), the
    entries are replaced by it. A single entry such as a plate size "XY-82×40" is never touched.
    Returns (products, changed).
    """
    groups: dict[str, list[str]] = {}
    bases: dict[str, str] = {}
    for product in products:
        match = _SIZE_VARIANT.match(product)
        if match:
            base = match.group("head") + match.group("tail")
            bases[product] = base
            groups.setdefault(base, []).append(product)
    result: list[str] = []
    changed = False
    for product in products:
        base = bases.get(product)
        standalone = base is not None and re.search(
            rf"(?<![A-Za-z0-9]){re.escape(base)}(?![A-Za-z0-9×*]|[.,]\d|\s*[×xX*]\s*\d)", source, re.IGNORECASE
        )
        if base is not None and len(groups[base]) > 1 and standalone:
            changed = True
            if base not in result:
                result.append(base)
        elif product not in result:
            result.append(product)
    return result, changed


def _page_texts(item: LabelInput) -> str:
    return "\n".join([item.first_page, item.second_page])


def _source_text(item: LabelInput) -> str:
    return "\n".join([item.path, item.first_page, item.second_page])


def apply_checks(raw: BaseModel, item: LabelInput) -> tuple[DocLabel, LabelChecks]:
    """Turn the model's reply into a DocLabel, keeping only what the source supports."""
    data = raw.model_dump()
    source = _source_text(item)
    doc_date, date_rejected, date_reduced = check_date(data["doc_date"], _page_texts(item), path=item.path)
    version, version_rejected = check_version(data["version"], source)
    products, dropped = check_products(data["products"], source)
    products, collapsed = collapse_variants(products, source)
    model_languages = [code.strip().lower() for code in data["languages"] if code.strip()]
    languages = item.parser_languages or model_languages
    label = DocLabel(
        title=data["title"].strip(),
        doc_type=str(data["doc_type"]),
        products=products,
        version=version,
        doc_date=doc_date,
        languages=languages,
        summary=data["summary"].strip(),
    )
    checks = LabelChecks(
        date_rejected=date_rejected,
        date_precision_reduced=date_reduced,
        version_rejected=version_rejected,
        products_dropped=dropped,
        products_collapsed=collapsed,
        languages_from_parser=bool(item.parser_languages),
        model_doc_date=data["doc_date"],
        model_version=data["version"],
    )
    return label, checks


# --------------------------------------------------------------------------- cache and run


def label_path(work_dir: Path, sha256: str) -> Path:
    return work_dir / LABELS_DIR / f"{sha256}.json"


def load_label(work_dir: Path, sha256: str) -> LabelRecord | None:
    """Return the cached label for a document, or None if there is none (or it is unreadable)."""
    path = label_path(work_dir, sha256)
    if not path.is_file():
        return None
    try:
        return LabelRecord.model_validate_json(path.read_bytes())
    except (OSError, ValueError) as error:
        logger.warning("ignoring unreadable label record %s: %s", path.name, error)
        return None


def label_document(
    item: LabelInput, settings: Settings, client: ApertusClient, doc_types: Sequence[str], schema: type[BaseModel]
) -> tuple[LabelRecord, bool]:
    """Label one document. Returns the record and whether any call needed a retry."""
    model = settings.label_model()
    raw, result = client.chat_json(
        label_messages(item, doc_types),
        schema=schema,
        max_tokens=settings.ingest.label_max_tokens,
        model=model,
        json_mode=settings.ingest.label_json_mode,
    )
    label, checks = apply_checks(raw, item)
    record = LabelRecord(
        sha256=item.sha256,
        rel_path=item.rel_path,
        model=model,
        prompt_version=PROMPT_VERSION,
        input_hash=input_hash(item, doc_types),
        provisional=item.provisional,
        label=label,
        checks=checks,
        latency_s=round(result.latency_s, 3),
        prompt_tokens=result.prompt_tokens or 0,
        completion_tokens=result.completion_tokens or 0,
    )
    return record, result.attempts > 1


def run_labels(
    work_dir: Path,
    settings: Settings,
    client: ApertusClient | None = None,
    *,
    sources: SourcesConfig | None = None,
    only: Sequence[str] | None = None,
    force: bool = False,
) -> LabelReport:
    """Label every parsed document that has no valid cached label. Resumable; one failure never stops the run.

    Run vision first: pages that need a transcription and have none make the label `provisional`,
    and it is redone automatically once the transcription exists (the input hash changes).
    The report is also written to `<work_dir>/label_report.json`.
    """
    started = time.perf_counter()
    sources = sources if sources is not None else load_sources()
    doc_types = list(sources.doc_types)
    schema = label_schema(doc_types)
    model = settings.label_model()

    records: list[LabelRecord] = []  # every valid label in scope, cached or new
    todo: list[LabelInput] = []
    documents = 0
    cached = 0
    skipped = 0
    for file in iter_parsed_files(work_dir):
        if not matches_any(file.rel_path, only):
            continue
        documents += 1
        item = build_label_input(file, work_dir, settings, sources)
        if not item.has_pages:
            skipped += 1  # every page was dropped; nothing of this file reaches the index
            continue
        existing = load_label(work_dir, file.sha256)
        if (
            not force
            and existing is not None
            and existing.model == model
            and existing.prompt_version == PROMPT_VERSION
            and existing.input_hash == input_hash(item, doc_types)
        ):
            cached += 1
            records.append(existing)
        else:
            todo.append(item)

    failures: list[LabelFailure] = []
    new_records: list[LabelRecord] = []
    rate_limited = 0
    retried_calls = 0
    if todo:
        client = client if client is not None else ApertusClient(settings)
        with ThreadPoolExecutor(max_workers=settings.ingest.label_workers) as pool:
            futures = {pool.submit(label_document, item, settings, client, doc_types, schema): item for item in todo}
            for done, future in enumerate(as_completed(futures), start=1):
                item = futures[future]
                try:
                    record, retried = future.result()
                    write_json_atomic(label_path(work_dir, item.sha256), record.model_dump(mode="json"))
                except Exception as error:  # one document must never stop the run
                    if isinstance(error, GatewayError) and error.status_code == 429:
                        rate_limited += 1
                    failures.append(LabelFailure(rel_path=item.rel_path, error=f"{type(error).__name__}: {error}"))
                    logger.warning("labelling failed for %s: %s", item.rel_path, type(error).__name__)
                    continue
                new_records.append(record)
                retried_calls += int(retried)
                logger.info("label %d/%d: %s", done, len(todo), item.rel_path)
    records.extend(new_records)

    report = LabelReport(
        model=model,
        prompt_version=PROMPT_VERSION,
        documents=documents,
        cached=cached,
        labelled=len(new_records),
        failed=len(failures),
        skipped_no_pages=skipped,
        provisional=sum(r.provisional for r in records),
        dates_rejected=sum(r.checks.date_rejected for r in records),
        dates_precision_reduced=sum(r.checks.date_precision_reduced for r in records),
        versions_rejected=sum(r.checks.version_rejected for r in records),
        products_dropped=sum(len(r.checks.products_dropped) for r in records),
        rate_limited=rate_limited,
        retried_calls=retried_calls,
        doc_types=dict(sorted(Counter(r.label.doc_type for r in records).items())),
        seconds=round(time.perf_counter() - started, 2),
        prompt_tokens=sum(r.prompt_tokens for r in new_records),
        completion_tokens=sum(r.completion_tokens for r in new_records),
        failures=failures,
    )
    write_json_atomic(work_dir / REPORT_FILE, report.model_dump(mode="json"))
    return report


__all__ = [
    "DocLabel",
    "LabelRecord",
    "LabelReport",
    "build_label_input",
    "check_date",
    "check_products",
    "check_version",
    "label_schema",
    "load_label",
    "run_labels",
]
