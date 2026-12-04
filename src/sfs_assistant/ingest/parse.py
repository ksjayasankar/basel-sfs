"""Read every page of the raw dataset (PRD 7.1).

Each raw file is matched to a folder rule from `config/sources.yaml`, hashed, de-duplicated and,
if it is readable, turned into one record per page:

* PDF: Docling, with the folder's profile. `tables` runs the standard pipeline (layout model and
  TableFormer, OCR off); `fast` runs the native pipeline (text cells only, no models). Page numbers
  come from the Docling document, and a JPEG of every kept page is saved.
* XLSX: Docling. One sheet is one page, written as Markdown tables under the sheet name, split
  every `xlsx_rows_per_page` rows with the header rows repeated.
* DOCX: Docling, the whole file is page 1.  PPTX: Docling, one slide is one page.
* TXT: plain text in blocks of about `transcript_words_per_block` words.
* SRT and JPG are skipped.

The page language is detected with lingua in the main process (one detector for the whole run)
and pages in languages outside `languages.keep` are dropped when the detector is sure.

Outputs under the work directory:

* `manifest.json`: one entry per raw file (`ManifestEntry`).
* `parsed/<sha256>.json`: one `ParsedFile` per parsed file.
* `parse_report.json`: counts and timings per folder and per profile (`ParseReport`).
* `extract/<sha256>.json`: cache of the raw extraction (all pages, before the language rule).
* `page_images/<sha256>/p0001.jpg`: page images of kept PDF pages.

The run is resumable: a file is only parsed again when its cached extraction was made with a
different profile, parser version or relevant setting.
"""

from __future__ import annotations

import concurrent.futures as cf
import fnmatch
import hashlib
import io
import json
import logging
import multiprocessing
import os
import re
import shutil
import time
import traceback
import unicodedata
from collections import Counter
from collections.abc import Iterator, Sequence
from concurrent.futures.process import BrokenProcessPool
from dataclasses import dataclass, field
from datetime import datetime, timezone
from importlib import metadata
from pathlib import Path, PurePosixPath
from typing import TYPE_CHECKING, Any, Literal

from pydantic import BaseModel, Field

from sfs_assistant.config import Settings, SourceRule, SourcesConfig, load_sources

if TYPE_CHECKING:
    from docling.document_converter import DocumentConverter
    from docling_core.types.doc import DoclingDocument, TableItem
    from docling_core.types.doc.document import TableData

logger = logging.getLogger(__name__)

SCHEMA_VERSION = 1
# Bump when a code change alters what the extraction produces, so cached extractions are redone.
EXTRACTOR_REVISION = 1

MANIFEST_FILE = "manifest.json"
REPORT_FILE = "parse_report.json"
PARSED_DIR = "parsed"
EXTRACT_DIR = "extract"
IMAGES_DIR = "page_images"
TOP_LEVEL_FOLDER = "(top level)"

FileType = Literal["pdf", "xlsx", "docx", "pptx", "txt", "srt", "jpg", "other"]
Status = Literal["parsed", "duplicate", "skipped", "failed", "pending"]

_SUFFIX_TYPES: dict[str, FileType] = {
    ".pdf": "pdf",
    ".xlsx": "xlsx",
    ".docx": "docx",
    ".pptx": "pptx",
    ".txt": "txt",
    ".srt": "srt",
    ".jpg": "jpg",
    ".jpeg": "jpg",
}
# File types that are read. SRT duplicates the TXT transcripts and JPG photos carry no text (PRD 7.1).
READABLE_TYPES: frozenset[str] = frozenset({"pdf", "xlsx", "docx", "pptx", "txt"})


class PageNumberError(RuntimeError):
    """The page numbers produced for a file are not exactly the pages of the file."""


# --------------------------------------------------------------------------- output models


class ParsedPage(BaseModel):
    """One page (or one part of an XLSX sheet) of a parsed file."""

    page: int  # the number a citation uses: PDF page, sheet, slide, transcript block, 1 for DOCX
    part: int = 1  # 1, except for an XLSX sheet split into several chunks
    kept: bool
    language: str | None = None
    # "detected": lingua on this page; "document": the document's majority kept language, used
    # when the page itself has no reliable language (short, mostly numbers, unsure detector).
    language_source: Literal["detected", "document"] | None = None
    n_chars: int  # non-space characters of the page text, Markdown table syntax not counted
    text: str | None = None  # Markdown; omitted for dropped pages
    image: str | None = None  # relative to the work directory; PDF pages only
    image_sha256: str | None = None
    sheet: str | None = None  # XLSX sheet name
    drop_reason: str | None = None  # "language" or "parse_error"
    # True when much of the native text is unreadable (broken font encoding): the text cannot be
    # trusted and the page image is the better source.
    garbled: bool = False


class ParserInfo(BaseModel):
    library: str
    version: str
    profile: str
    seconds: float
    # tables profile: how many tables were taken from each TableFormer mode
    table_modes: dict[str, int] | None = None


class ParsedFile(BaseModel):
    schema_version: int = SCHEMA_VERSION
    sha256: str
    rel_path: str
    file_name: str
    file_type: str
    folder: str
    rule_id: str
    doc_type_hint: str
    priority: int
    parse_profile: str
    vision_always: bool = False
    duplicate_paths: list[str] = Field(default_factory=list)
    page_count: int
    language: str | None = None  # majority language of the kept pages
    parser: ParserInfo
    warnings: list[str] = Field(default_factory=list)
    fingerprint: str = ""
    pages: list[ParsedPage]


class ManifestEntry(BaseModel):
    rel_path: str  # POSIX, relative to the raw directory
    sha256: str
    file_type: str
    folder: str  # top-level dataset folder
    rule_id: str | None
    status: Status
    duplicate_of: str | None = None
    skip_reason: str | None = None
    error: str | None = None
    size_bytes: int = 0


class FolderStats(BaseModel):
    files: int = 0
    parsed: int = 0
    duplicates: int = 0
    skipped: int = 0
    failed: int = 0
    pending: int = 0
    pages: int = 0  # distinct pages (an XLSX sheet counts once even when split into parts)
    pdf_pages: int = 0
    page_records: int = 0
    kept_pages: int = 0
    dropped_language: int = 0
    dropped_other: int = 0
    kept_pages_under_min_chars: int = 0
    pdf_pages_under_min_chars: int = 0  # all PDF pages, kept or not (comparable to PRD section 5)
    seconds: float = 0.0


class ProfileStats(BaseModel):
    files: int = 0
    pages: int = 0
    seconds: float = 0.0
    seconds_per_page: float | None = None


class FailureInfo(BaseModel):
    rel_path: str
    error: str


class ParseReport(BaseModel):
    generated_at: str
    raw_dir: str
    work_dir: str
    docling_version: str
    wall_seconds: float
    stopped_early: str | None = None
    exact_duplicate_files_all_types: int = 0
    folders: dict[str, FolderStats]
    totals: FolderStats
    profiles: dict[str, ProfileStats]
    kept_languages: dict[str, int]
    failures: list[FailureInfo]


# --------------------------------------------------------------------------- rules and planning


@dataclass(frozen=True)
class RuleMatch:
    rule: SourceRule
    dataset_path: str  # the path relative to the dataset root, as the rule saw it
    folder: str  # top-level dataset folder, or TOP_LEVEL_FOLDER


def match_rule(sources: SourcesConfig, rel_path: str) -> RuleMatch | None:
    """Find the rule for a path relative to the raw directory.

    The raw directory may or may not contain a wrapper folder around the dataset folders (a judge
    may unzip differently), so the path is tried as it is and then with leading folders removed,
    one at a time. The first (shortest-trim) match wins.
    """
    parts = PurePosixPath(rel_path).parts
    for drop in range(len(parts)):
        candidate = "/".join(parts[drop:])
        rule = sources.rule_for(candidate)
        if rule is not None:
            remaining = parts[drop:]
            folder = remaining[0] if len(remaining) > 1 else TOP_LEVEL_FOLDER
            return RuleMatch(rule=rule, dataset_path=candidate, folder=folder)
    return None


def file_type_of(path: str) -> FileType:
    return _SUFFIX_TYPES.get(PurePosixPath(path).suffix.lower(), "other")


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def discover_files(raw_dir: Path) -> list[str]:
    """All regular files under the raw directory as sorted POSIX relative paths (hidden files skipped)."""
    found: list[str] = []
    for path in raw_dir.rglob("*"):
        rel = path.relative_to(raw_dir)
        if any(part.startswith(".") for part in rel.parts) or not path.is_file():
            continue
        found.append(rel.as_posix())
    return sorted(found)


def choose_kept_copy(candidates: Sequence[tuple[str, int]]) -> str:
    """Pick the copy of a duplicated file to read: highest rule priority, then path order."""
    return min(candidates, key=lambda item: (-item[1], item[0]))[0]


def is_empty_transcript(text: str, markers: Sequence[str]) -> bool:
    """True if the text holds nothing but the configured "no content" marker lines."""
    wanted = {marker.strip().lower() for marker in markers}
    lines = [line.strip().lower() for line in text.splitlines() if line.strip()]
    return all(line in wanted for line in lines)


def read_text_file(path: Path) -> str:
    raw = path.read_bytes()
    for encoding in ("utf-8-sig", "cp1252"):
        try:
            return raw.decode(encoding)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="replace")


# --------------------------------------------------------------------------- text helpers

_TABLE_SEPARATOR_ROW = re.compile(r"^\s*\|?\s*:?-{3,}:?\s*(\|\s*:?-{3,}:?\s*)*\|?\s*$")


def plain_text(markdown: str) -> str:
    """Page text without Markdown table syntax and heading marks, for counting and language detection."""
    lines = []
    for line in markdown.splitlines():
        if _TABLE_SEPARATOR_ROW.match(line):
            continue
        line = re.sub(r"^\s*#+\s+", "", line)
        lines.append(line.replace("|", " "))
    return "\n".join(lines)


def unreadable_ratio(text: str) -> float:
    """Share of non-space characters that cannot be read: U+FFFD, private use, control, unassigned."""
    chars = [ch for ch in text if not ch.isspace()]
    if not chars:
        return 0.0
    bad = sum(1 for ch in chars if ch == "\ufffd" or unicodedata.category(ch) in ("Co", "Cn", "Cc", "Cs"))
    return bad / len(chars)


def content_chars(markdown: str) -> int:
    """Non-space characters of the page text, not counting Markdown syntax."""
    return len(re.sub(r"\s+", "", plain_text(markdown)))


def blocks_of_words(text: str, words_per_block: int) -> list[str]:
    """Split text into blocks of about `words_per_block` words.

    A block is cut at the last line end in its second half, so lines stay whole where possible;
    without a line end there (one long line), it is cut after exactly `words_per_block` words.
    """
    tokens: list[tuple[str, bool]] = []  # (word, word ends a line)
    for line in text.splitlines():
        words = line.split()
        tokens.extend((word, index == len(words) - 1) for index, word in enumerate(words))
    blocks: list[str] = []
    start = 0
    while start < len(tokens):
        end = min(start + words_per_block, len(tokens))
        if end < len(tokens):
            earliest = start + words_per_block // 2
            cut = next((i + 1 for i in range(end - 1, earliest - 1, -1) if tokens[i][1]), None)
            end = cut if cut is not None else end
        pieces: list[str] = []
        for word, ends_line in tokens[start:end]:
            pieces.append(word)
            pieces.append("\n" if ends_line else " ")
        blocks.append("".join(pieces).strip())
        start = end
    return blocks


def _cell_text(text: str) -> str:
    return " ".join(text.split()).replace("|", "\\|")


_NUMBER = re.compile(r"^[+-]?(\d+([.,'’ ]\d{3})*([.,]\d+)?|\d*[.,]\d+)\s*%?$")


def _is_number(text: str) -> bool:
    return bool(_NUMBER.match(text.strip()))


def table_rows(data: TableData) -> tuple[list[list[str]], list[list[bool]]]:
    """Grid of cell texts with each cell's text only in its first row (empty cells stay empty).

    Docling's own grid repeats a merged cell's text in every row and column it covers, which would
    fill in empty cells (an empty pack size cell in a product range table must stay empty). Column
    header cells are the exception: their label applies to every column they cover, so it is
    repeated across those columns (but not down into the rows below).
    Returns the grid and, per cell position, whether a column header covers it.
    """
    rows = [["" for _ in range(data.num_cols)] for _ in range(data.num_rows)]
    header = [[False for _ in range(data.num_cols)] for _ in range(data.num_rows)]
    for cell in data.table_cells:
        r0, c0 = cell.start_row_offset_idx, cell.start_col_offset_idx
        r1 = max(cell.end_row_offset_idx, r0 + 1)
        c1 = max(cell.end_col_offset_idx, c0 + 1)
        if r0 >= data.num_rows or c0 >= data.num_cols:
            continue
        text = _cell_text(cell.text or "")
        columns = range(c0, min(c1, data.num_cols)) if cell.column_header else range(c0, c0 + 1)
        for col in columns:
            rows[r0][col] = text
        if cell.column_header:
            for row in range(r0, min(r1, data.num_rows)):
                for col in range(c0, min(c1, data.num_cols)):
                    header[row][col] = True
    return rows, header


def leading_header_rows(data: TableData) -> int:
    """Number of leading rows that Docling marks (directly or through a merged cell) as column header."""
    _, header = table_rows(data)
    count = 0
    while count < data.num_rows and any(header[count]):
        count += 1
    return count


def xlsx_header_rows(data: TableData) -> int:
    """Header rows of a table block on an XLSX sheet.

    Rule: the first row of the block, every further row covered by a merged cell that starts in a
    header row, and then one unit or sub-header row if it holds no number while the row after it
    does (for example "(mm)" under "Membrane thickness"). Docling already splits a sheet into
    separate blocks at empty rows and columns, so a table whose header starts further down the
    sheet (after a title block) gets its own block and the rule applies to it unchanged.
    """
    rows, _ = table_rows(data)
    if not rows:
        return 0
    count = 1
    changed = True
    while changed:
        changed = False
        for cell in data.table_cells:
            if cell.start_row_offset_idx < count < cell.end_row_offset_idx:
                count = min(cell.end_row_offset_idx, data.num_rows)
                changed = True
    if count + 1 < len(rows):
        candidate, following = rows[count], rows[count + 1]
        has_text = any(candidate)
        if has_text and not any(_is_number(c) for c in candidate if c) and any(_is_number(c) for c in following if c):
            count += 1
    return min(count, len(rows))


def _flatten_header(header_rows: list[list[str]], num_cols: int) -> list[str]:
    flat = []
    for col in range(num_cols):
        parts: list[str] = []
        for row in header_rows:
            value = row[col]
            if value and (not parts or parts[-1] != value):
                parts.append(value)
        flat.append(" ".join(parts))
    return flat


def table_markdown_parts(data: TableData, header_count: int) -> tuple[list[str], list[str]]:
    """Return (header lines, body lines) of a Markdown table. Columns empty from top to bottom are dropped."""
    rows, _ = table_rows(data)
    if not rows:
        return [], []
    keep = [col for col in range(data.num_cols) if any(row[col] for row in rows)]
    if not keep:
        return [], []
    rows = [[row[col] for col in keep] for row in rows]
    header_count = max(1, min(header_count, len(rows)))  # a Markdown table needs a header line
    header = _flatten_header(rows[:header_count], len(keep))
    header_lines = ["| " + " | ".join(header) + " |", "|" + "|".join("---" for _ in keep) + "|"]
    body_lines = ["| " + " | ".join(row) + " |" for row in rows[header_count:]]
    return header_lines, body_lines


def table_markdown(data: TableData) -> str:
    header, body = table_markdown_parts(data, leading_header_rows(data))
    return "\n".join(header + body)


def table_conflicts(table: TableItem, overlap_ratio: float) -> int:
    """Count structure conflicts in a recognised table.

    A conflict is a pair of non-empty cells placed in different grid columns that overlap
    horizontally on the page by more than `overlap_ratio` of the narrower one, or in different
    grid rows that overlap vertically in the same way. A correct grid has none; a TableFormer
    result that shifted values into the wrong column or row has many.
    """
    boxes = []
    for cell in table.data.table_cells:
        if cell.bbox is None or not (cell.text or "").strip():
            continue
        box = cell.bbox
        top, bottom = sorted((box.t, box.b))
        boxes.append((cell, box.l, box.r, top, bottom))
    conflicts = 0
    for index, (a, al, ar, at, ab) in enumerate(boxes):
        for b, bl, br, bt, bb in boxes[index + 1 :]:
            cols_apart = a.end_col_offset_idx <= b.start_col_offset_idx or b.end_col_offset_idx <= a.start_col_offset_idx
            rows_apart = a.end_row_offset_idx <= b.start_row_offset_idx or b.end_row_offset_idx <= a.start_row_offset_idx
            if cols_apart:
                width = min(ar - al, br - bl)
                if width > 0 and (min(ar, br) - max(al, bl)) / width > overlap_ratio:
                    conflicts += 1
            if rows_apart:
                height = min(ab - at, bb - bt)
                if height > 0 and (min(ab, bb) - max(at, bt)) / height > overlap_ratio:
                    conflicts += 1
    return conflicts


# --------------------------------------------------------------------------- Docling serialisation


def _markdown_serializer(doc: DoclingDocument, page_no: int | None) -> Any:
    """Docling's Markdown serializer, with tables written by `table_markdown` (empty cells stay empty).

    Page headers and footers are included (they carry the document title and version), as is the
    text inside pictures (labels of drawings).
    """
    from docling_core.transforms.serializer.base import SerializationResult
    from docling_core.transforms.serializer.common import create_ser_result
    from docling_core.transforms.serializer.markdown import (
        MarkdownDocSerializer,
        MarkdownParams,
        MarkdownTableSerializer,
    )
    from docling_core.types.doc import DocItemLabel
    from docling_core.types.doc.document import ContentLayer

    class SpanAwareTableSerializer(MarkdownTableSerializer):
        def serialize(self, *, item: Any, doc_serializer: Any, doc: Any, **kwargs: Any) -> SerializationResult:
            parts: list[str] = []
            captions = doc_serializer.serialize_captions(item=item, **kwargs)
            if captions.text:
                parts.append(captions.text)
            if item.self_ref not in doc_serializer.get_excluded_refs(**kwargs):
                table_text = table_markdown(item.data)
                if table_text:
                    parts.append(table_text)
            footnotes = doc_serializer.serialize_footnotes(item=item, **kwargs)
            if footnotes.text:
                parts.append(footnotes.text)
            return create_ser_result(text="\n\n".join(parts), span_source=item)

    params = MarkdownParams(
        labels=set(DocItemLabel),
        layers={ContentLayer.BODY, ContentLayer.FURNITURE},
        pages={page_no} if page_no is not None else None,
        image_placeholder="",
        escape_html=False,
        escape_underscores=False,
        compact_tables=True,
        traverse_pictures=True,
    )
    return MarkdownDocSerializer(doc=doc, params=params, table_serializer=SpanAwareTableSerializer())


def docling_markdown(doc: DoclingDocument, page_no: int | None = None) -> str:
    text = _markdown_serializer(doc, page_no).serialize().text
    return re.sub(r"\n{3,}", "\n\n", text).strip()


def native_page_text(doc: DoclingDocument, page_no: int, same_line_ratio: float, gap_ratio: float) -> str:
    """Text of a page from the native pipeline, as lines and paragraphs.

    The native pipeline emits one text item per text cell (a line or a piece of a line) in the
    parser's order, which already follows columns. Consecutive cells on the same baseline are joined
    into one line; a vertical gap larger than `gap_ratio` line heights, or a jump back up the page
    (next column), starts a new paragraph.
    """
    from docling_core.types.doc import TextItem
    from docling_core.types.doc.document import ContentLayer

    page_height = doc.pages[page_no].size.height
    cells: list[tuple[str, float, float, float, float]] = []  # text, left, right, top, bottom (top-left origin)
    for item, _ in doc.iterate_items(
        page_no=page_no, included_content_layers=set(ContentLayer), traverse_pictures=True
    ):
        if not isinstance(item, TextItem) or not item.text.strip():
            continue
        prov = next((p for p in item.prov if p.page_no == page_no), None)
        if prov is None:
            continue
        box = prov.bbox.to_top_left_origin(page_height)
        cells.append((" ".join(item.text.split()), box.l, box.r, min(box.t, box.b), max(box.t, box.b)))

    paragraphs: list[list[str]] = [[]]
    line: list[str] = []
    line_top = line_bottom = line_right = 0.0
    for text, left, right, top, bottom in cells:
        height = max(bottom - top, 1e-6)
        if line:
            line_height = max(line_bottom - line_top, 1e-6)
            same_line = (
                abs((top + bottom) / 2 - (line_top + line_bottom) / 2) < same_line_ratio * min(height, line_height)
                and left >= line_right - same_line_ratio * line_height
            )
            if same_line:
                line.append(text)
                line_top, line_bottom = min(line_top, top), max(line_bottom, bottom)
                line_right = max(line_right, right)
                continue
            paragraphs[-1].append(" ".join(line))
            gap = top - line_bottom
            if gap > gap_ratio * line_height or top < line_top - line_height:
                paragraphs.append([])
        line = [text]
        line_top, line_bottom, line_right = top, bottom, right
    if line:
        paragraphs[-1].append(" ".join(line))
    return "\n\n".join("\n".join(lines) for lines in paragraphs if lines)


# --------------------------------------------------------------------------- extraction (worker side)


class ExtractedPage(BaseModel):
    page: int
    part: int = 1
    text: str = ""
    sheet: str | None = None
    image: str | None = None
    image_sha256: str | None = None
    error: str | None = None


class Extraction(BaseModel):
    fingerprint: str
    sha256: str
    file_type: str
    profile: str
    page_count: int
    seconds: float
    docling_version: str
    table_modes: dict[str, int] | None = None
    warnings: list[str] = Field(default_factory=list)
    pages: list[ExtractedPage]


@dataclass(frozen=True)
class ExtractOptions:
    """The settings a worker needs, as a small picklable object."""

    image_scale: float
    image_max_side_px: int
    image_jpeg_quality: int
    pdf_pages_per_chunk: int
    docling_threads: int
    table_cell_overlap_ratio: float
    native_same_line_ratio: float
    native_paragraph_gap_ratio: float
    xlsx_rows_per_page: int
    transcript_words_per_block: int

    @classmethod
    def from_settings(cls, settings: Settings) -> ExtractOptions:
        ingest = settings.ingest
        return cls(
            image_scale=ingest.image_scale,
            image_max_side_px=ingest.image_max_side_px,
            image_jpeg_quality=ingest.image_jpeg_quality,
            pdf_pages_per_chunk=ingest.pdf_pages_per_chunk,
            docling_threads=ingest.docling_threads,
            table_cell_overlap_ratio=ingest.table_cell_overlap_ratio,
            native_same_line_ratio=ingest.native_same_line_ratio,
            native_paragraph_gap_ratio=ingest.native_paragraph_gap_ratio,
            xlsx_rows_per_page=ingest.xlsx_rows_per_page,
            transcript_words_per_block=ingest.transcript_words_per_block,
        )


def docling_version() -> str:
    try:
        return metadata.version("docling")
    except metadata.PackageNotFoundError:
        return "unknown"


def extraction_fingerprint(file_type: str, profile: str, options: ExtractOptions, version: str) -> str:
    """Hash of everything that changes the extraction of a file of this type and profile."""
    relevant: dict[str, Any] = {
        "revision": EXTRACTOR_REVISION,
        "file_type": file_type,
        "docling": version if file_type != "txt" else None,
    }
    if file_type == "pdf":
        relevant.update(
            profile=profile,
            image_scale=options.image_scale,
            image_max_side_px=options.image_max_side_px,
            image_jpeg_quality=options.image_jpeg_quality,
            pdf_pages_per_chunk=options.pdf_pages_per_chunk,
        )
        if profile == "tables":
            relevant["table_cell_overlap_ratio"] = options.table_cell_overlap_ratio
        else:
            relevant["native_same_line_ratio"] = options.native_same_line_ratio
            relevant["native_paragraph_gap_ratio"] = options.native_paragraph_gap_ratio
    elif file_type == "xlsx":
        relevant["xlsx_rows_per_page"] = options.xlsx_rows_per_page
    elif file_type == "txt":
        relevant["transcript_words_per_block"] = options.transcript_words_per_block
    return hashlib.sha256(json.dumps(relevant, sort_keys=True).encode()).hexdigest()[:16]


def save_page_image(image: Any, target: Path, max_side: int, quality: int) -> str:
    """Save a PIL image as JPEG with its longest side capped; return the SHA-256 of the file."""
    from PIL import Image

    picture = image.convert("RGB")
    longest = max(picture.size)
    if longest > max_side:
        scale = max_side / longest
        picture = picture.resize(
            (max(1, round(picture.width * scale)), max(1, round(picture.height * scale))), Image.Resampling.LANCZOS
        )
    buffer = io.BytesIO()
    picture.save(buffer, format="JPEG", quality=quality, optimize=True)
    data = buffer.getvalue()
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_suffix(".tmp")
    tmp.write_bytes(data)
    os.replace(tmp, target)
    return hashlib.sha256(data).hexdigest()


def image_rel_path(sha256: str, page: int) -> str:
    return f"{IMAGES_DIR}/{sha256}/p{page:04d}.jpg"


_CONVERTERS: dict[str, DocumentConverter] = {}


def _converter(kind: str, options: ExtractOptions) -> DocumentConverter:
    """Docling converters, built once per worker process and reused."""
    if kind in _CONVERTERS:
        return _CONVERTERS[kind]
    from docling.datamodel.accelerator_options import AcceleratorDevice, AcceleratorOptions
    from docling.datamodel.base_models import InputFormat
    from docling.datamodel.pipeline_options import NativePdfPipelineOptions, PdfPipelineOptions, TableFormerMode
    from docling.document_converter import DocumentConverter, NativePdfFormatOption, PdfFormatOption

    accelerator = AcceleratorOptions(num_threads=options.docling_threads, device=AcceleratorDevice.CPU)
    if kind in ("tables_accurate", "tables_fast"):
        accurate = kind == "tables_accurate"
        pipeline = PdfPipelineOptions(
            do_ocr=False,
            do_table_structure=True,
            # Page images come from the first (ACCURATE) pass only.
            generate_page_images=accurate,
            images_scale=options.image_scale,
            accelerator_options=accelerator,
        )
        pipeline.table_structure_options.mode = TableFormerMode.ACCURATE if accurate else TableFormerMode.FAST
        pipeline.table_structure_options.do_cell_matching = True
        converter = DocumentConverter(format_options={InputFormat.PDF: PdfFormatOption(pipeline_options=pipeline)})
    elif kind == "native":
        native = NativePdfPipelineOptions(
            generate_page_images=True,
            images_scale=options.image_scale,
            parser_threads=options.docling_threads,
        )
        converter = DocumentConverter(
            format_options={InputFormat.PDF: NativePdfFormatOption(pipeline_options=native)}
        )
    elif kind == "office":
        converter = DocumentConverter(allowed_formats=[InputFormat.XLSX, InputFormat.DOCX, InputFormat.PPTX])
    else:
        raise ValueError(f"unknown converter kind {kind}")
    _CONVERTERS[kind] = converter
    return converter


def _check_result(result: Any, path: Path) -> list[str]:
    from docling.datamodel.base_models import ConversionStatus

    errors = [str(getattr(error, "error_message", error)) for error in (result.errors or [])]
    if result.status == ConversionStatus.SUCCESS:
        return []
    if result.status == ConversionStatus.PARTIAL_SUCCESS:
        return [f"Docling partial success: {'; '.join(errors) or 'no detail'}"]
    raise RuntimeError(f"Docling could not convert {path.name}: {result.status.value}; {'; '.join(errors)}")


def _choose_tables(doc: DoclingDocument, path: Path, page_range: tuple[int, int], options: ExtractOptions,
                   modes: Counter[str]) -> None:
    """Replace each table that TableFormer ACCURATE got wrong with the FAST result, if FAST is cleaner.

    Both modes run on the same layout, so the tables on a page pair up by order. FAST only replaces
    a table when it has strictly fewer structure conflicts (`table_conflicts`); ties keep ACCURATE.
    A FAST table with rich cells is never moved: their references point into the FAST document and
    would break the tree of this one.
    """
    from docling_core.types.doc import RichTableCell

    scores = {id(table): table_conflicts(table, options.table_cell_overlap_ratio) for table in doc.tables}
    if not any(scores.values()):
        modes["accurate"] += len(doc.tables)
        return
    fast_result = _converter("tables_fast", options).convert(path, page_range=page_range, raises_on_error=False)
    _check_result(fast_result, path)
    fast_doc = fast_result.document

    def by_page(document: DoclingDocument) -> dict[int, list[Any]]:
        grouped: dict[int, list[Any]] = {}
        for table in document.tables:
            if table.prov:
                grouped.setdefault(table.prov[0].page_no, []).append(table)
        return grouped

    fast_pages = by_page(fast_doc)
    for page_no, tables in by_page(doc).items():
        fast_tables = fast_pages.get(page_no, [])
        paired = len(fast_tables) == len(tables)
        for index, table in enumerate(tables):
            if paired and scores[id(table)] > 0:
                fast_table = fast_tables[index]
                movable = not any(isinstance(cell, RichTableCell) for cell in fast_table.data.table_cells)
                if movable and table_conflicts(fast_table, options.table_cell_overlap_ratio) < scores[id(table)]:
                    table.data = fast_table.data
                    modes["fast"] += 1
                    continue
            modes["accurate"] += 1
    unpaired = sum(1 for table in doc.tables if not table.prov)
    modes["accurate"] += unpaired
    del fast_result, fast_doc


def extract_pdf(path: Path, sha256: str, profile: str, work_dir: Path, options: ExtractOptions) -> tuple[
        list[ExtractedPage], int, list[str], dict[str, int] | None]:
    """Convert a PDF in page chunks; return pages, page count, warnings and table mode counts."""
    pages: list[ExtractedPage] = []
    warnings: list[str] = []
    modes: Counter[str] = Counter()
    kind = "tables_accurate" if profile == "tables" else "native"
    converter = _converter(kind, options)
    page_count: int | None = None
    start = 1
    while page_count is None or start <= page_count:
        end = start + options.pdf_pages_per_chunk - 1
        if page_count is not None:
            end = min(end, page_count)
        result = converter.convert(path, page_range=(start, end), raises_on_error=False)
        warnings.extend(_check_result(result, path))
        if page_count is None:
            page_count = int(result.input.page_count)
            if page_count < 1:
                raise RuntimeError(f"{path.name} has no pages")
            end = min(end, page_count)
        doc = result.document
        if profile == "tables":
            _choose_tables(doc, path, (start, end), options, modes)
        for page_no in range(start, end + 1):
            page = doc.pages.get(page_no)
            if page is None:
                pages.append(ExtractedPage(page=page_no, error="Docling returned no page"))
                continue
            if profile == "tables":
                text = docling_markdown(doc, page_no)
            else:
                text = native_page_text(doc, page_no, options.native_same_line_ratio, options.native_paragraph_gap_ratio)
            record = ExtractedPage(page=page_no, text=text)
            if page.image is not None and page.image.pil_image is not None:
                rel = image_rel_path(sha256, page_no)
                record.image_sha256 = save_page_image(
                    page.image.pil_image, work_dir / rel, options.image_max_side_px, options.image_jpeg_quality
                )
                record.image = rel
            else:
                warnings.append(f"page {page_no}: no page image")
            pages.append(record)
        del result, doc
        start = end + 1
    assert page_count is not None
    emitted = [page.page for page in pages]
    if emitted != list(range(1, page_count + 1)):
        raise PageNumberError(f"{path.name}: emitted pages {emitted[:5]}... do not match 1..{page_count}")
    return pages, page_count, warnings, (dict(modes) if profile == "tables" else None)


def _sheet_names(doc: DoclingDocument) -> dict[int, str]:
    """Map XLSX page numbers to sheet names, from Docling's sheet groups."""
    from docling_core.types.doc import GroupLabel

    names: dict[int, str] = {}
    for group in doc.groups:
        if group.label != GroupLabel.SHEET:
            continue
        for child_ref in group.children:
            child = child_ref.resolve(doc)
            prov = getattr(child, "prov", None)
            if prov:
                names.setdefault(prov[0].page_no, group.name)
                break
    return names


def xlsx_sheet_parts(items: Sequence[Any], sheet_name: str, rows_per_page: int) -> list[str]:
    """Write one sheet as Markdown parts of at most `rows_per_page` rows each.

    `items` are the sheet's Docling items in order (tables and text). Every part starts with the
    sheet name. A table that does not fit is continued in the next part, with its header rows
    repeated; a text item counts as one row.
    """
    from docling_core.types.doc import TableItem, TextItem

    title = f"## Sheet: {sheet_name}"
    parts: list[list[str]] = []
    current: list[str] = []
    used = 0

    def close() -> None:
        nonlocal current, used
        if current:
            parts.append(current)
        current, used = [], 0

    for item in items:
        if isinstance(item, TableItem):
            header, body = table_markdown_parts(item.data, xlsx_header_rows(item.data))
            if not header:
                continue
            index = 0
            while True:
                if used >= rows_per_page:
                    close()
                room = rows_per_page - used
                chunk = body[index : index + room]
                current.append("\n".join(header + chunk))
                used += max(len(chunk), 1)
                index += len(chunk)
                if index >= len(body):
                    break
                close()
        elif isinstance(item, TextItem) and item.text.strip():
            if used >= rows_per_page:
                close()
            current.append(item.text.strip())
            used += 1
    close()
    if not parts:
        return [title]
    return [title + "\n\n" + "\n\n".join(blocks) for blocks in parts]


def extract_xlsx(path: Path, options: ExtractOptions) -> tuple[list[ExtractedPage], int, list[str]]:
    result = _converter("office", options).convert(path, raises_on_error=False)
    warnings = _check_result(result, path)
    doc = result.document
    names = _sheet_names(doc)
    page_numbers = sorted(doc.pages.keys())
    pages: list[ExtractedPage] = []
    for page_no in page_numbers:
        items = [item for item, _ in doc.iterate_items(page_no=page_no)]
        sheet = names.get(page_no, f"Sheet {page_no}")
        for part, text in enumerate(xlsx_sheet_parts(items, sheet, options.xlsx_rows_per_page), start=1):
            pages.append(ExtractedPage(page=page_no, part=part, text=text, sheet=sheet))
    if sorted({page.page for page in pages}) != list(range(1, len(page_numbers) + 1)):
        raise PageNumberError(f"{path.name}: sheet numbers {page_numbers} are not 1..{len(page_numbers)}")
    return pages, len(page_numbers), warnings


def extract_pptx(path: Path, options: ExtractOptions) -> tuple[list[ExtractedPage], int, list[str]]:
    result = _converter("office", options).convert(path, raises_on_error=False)
    warnings = _check_result(result, path)
    doc = result.document
    slides = sorted(doc.pages.keys())
    if slides != list(range(1, len(slides) + 1)):
        raise PageNumberError(f"{path.name}: slide numbers {slides} are not 1..{len(slides)}")
    pages = [ExtractedPage(page=slide, text=docling_markdown(doc, slide)) for slide in slides]
    return pages, len(slides), warnings


def extract_docx(path: Path, options: ExtractOptions) -> tuple[list[ExtractedPage], int, list[str]]:
    result = _converter("office", options).convert(path, raises_on_error=False)
    warnings = _check_result(result, path)
    return [ExtractedPage(page=1, text=docling_markdown(result.document))], 1, warnings


def extract_txt(path: Path, options: ExtractOptions) -> tuple[list[ExtractedPage], int, list[str]]:
    blocks = blocks_of_words(read_text_file(path), options.transcript_words_per_block)
    pages = [ExtractedPage(page=index, text=block) for index, block in enumerate(blocks, start=1)]
    return pages, len(pages), []


@dataclass(frozen=True)
class ExtractJob:
    abs_path: str
    rel_path: str
    sha256: str
    file_type: str
    profile: str
    work_dir: str
    fingerprint: str
    options: ExtractOptions


@dataclass
class ExtractOutcome:
    job: ExtractJob
    extraction: Extraction | None = None
    error: str | None = None


def run_extract_job(job: ExtractJob) -> ExtractOutcome:
    """Worker entry point: extract one file. Errors are returned, never raised."""
    started = time.perf_counter()
    path = Path(job.abs_path)
    work_dir = Path(job.work_dir)
    table_modes: dict[str, int] | None = None
    try:
        if job.file_type == "pdf":
            pages, page_count, warnings, table_modes = extract_pdf(path, job.sha256, job.profile, work_dir, job.options)
        elif job.file_type == "xlsx":
            pages, page_count, warnings = extract_xlsx(path, job.options)
        elif job.file_type == "pptx":
            pages, page_count, warnings = extract_pptx(path, job.options)
        elif job.file_type == "docx":
            pages, page_count, warnings = extract_docx(path, job.options)
        elif job.file_type == "txt":
            pages, page_count, warnings = extract_txt(path, job.options)
        else:
            raise ValueError(f"file type {job.file_type} is not read")
    except Exception as error:  # one bad file must not stop the run
        detail = traceback.format_exception_only(type(error), error)[-1].strip()
        frames = traceback.extract_tb(error.__traceback__)
        if frames:  # where it failed, so the report is enough to find the bug
            detail += f" (at {Path(frames[-1].filename).name}:{frames[-1].lineno} in {frames[-1].name})"
        return ExtractOutcome(job=job, error=detail)
    extraction = Extraction(
        fingerprint=job.fingerprint,
        sha256=job.sha256,
        file_type=job.file_type,
        profile=job.profile,
        page_count=page_count,
        seconds=round(time.perf_counter() - started, 3),
        docling_version=docling_version(),
        table_modes=table_modes,
        warnings=warnings,
        pages=pages,
    )
    return ExtractOutcome(job=job, extraction=extraction)


def _init_worker(threads: int) -> None:
    # Keep each worker's math libraries to its share of the cores.
    for name in ("OMP_NUM_THREADS", "MKL_NUM_THREADS", "OPENBLAS_NUM_THREADS"):
        os.environ[name] = str(threads)
    logging.getLogger("docling").setLevel(logging.WARNING)


# --------------------------------------------------------------------------- language rule (main process)


@dataclass(frozen=True)
class LanguageRule:
    keep: tuple[str, ...]
    min_chars: int
    drop_min_confidence: float
    drop_min_letters: int
    drop_min_letter_ratio: float
    drop_languages: tuple[str, ...]
    max_unreadable_ratio: float

    @classmethod
    def from_settings(cls, settings: Settings) -> LanguageRule:
        lang = settings.languages
        return cls(
            keep=tuple(lang.keep),
            min_chars=settings.ingest.vision_min_chars,
            drop_min_confidence=lang.drop_min_confidence,
            drop_min_letters=lang.drop_min_letters,
            drop_min_letter_ratio=lang.drop_min_letter_ratio,
            drop_languages=tuple(code.lower() for code in lang.drop_languages),
            max_unreadable_ratio=lang.max_unreadable_ratio,
        )


@dataclass(frozen=True)
class PageVerdict:
    kept: bool
    language: str | None  # detected language, or None when the page has no reliable language
    reliable: bool  # True when `language` came from a confident detection on this page
    garbled: bool = False


Detection = tuple[str | None, float]  # (ISO 639-1 code of the top language, its confidence)


def judge_page(text: str, detection: Detection | None, rule: LanguageRule) -> PageVerdict:
    """Keep or drop a page by language.

    * Fewer than `min_chars` characters: no reliable language; kept (it goes to vision).
    * More than `max_unreadable_ratio` unreadable characters (broken font encoding): kept, marked
      garbled, no reliable language.
    * Too few letters, or mostly digits and symbols (a numeric table): kept, no reliable language.
    * Top language in the kept list: kept with that language.
    * Top language in `drop_languages` with confidence at least `drop_min_confidence`: dropped.
    * Otherwise the detector is unsure: kept, no reliable language.
    """
    chars = content_chars(text)
    if chars < rule.min_chars:
        return PageVerdict(kept=True, language=None, reliable=False)
    if unreadable_ratio(text) > rule.max_unreadable_ratio:
        return PageVerdict(kept=True, language=None, reliable=False, garbled=True)
    letters = sum(1 for ch in plain_text(text) if ch.isalpha())
    if letters < rule.drop_min_letters or letters / max(chars, 1) < rule.drop_min_letter_ratio:
        kept_language = detection[0] if detection and detection[0] in rule.keep else None
        return PageVerdict(kept=True, language=kept_language, reliable=kept_language is not None)
    if detection is None or detection[0] is None:
        return PageVerdict(kept=True, language=None, reliable=False)
    language, confidence = detection
    if language in rule.keep:
        return PageVerdict(kept=True, language=language, reliable=True)
    if language in rule.drop_languages and confidence >= rule.drop_min_confidence:
        return PageVerdict(kept=False, language=language, reliable=True)
    return PageVerdict(kept=True, language=None, reliable=False)


class LanguageDetector:
    """One lingua detector for the whole run, built on first use.

    It knows all languages lingua supports: a page in Polish must be recognised as Polish to be
    dropped, not forced into the nearest kept language.
    """

    def __init__(self) -> None:
        self._detector: Any = None

    def detect(self, texts: Sequence[str]) -> list[Detection]:
        if not texts:
            return []
        if self._detector is None:
            from lingua import LanguageDetectorBuilder

            self._detector = LanguageDetectorBuilder.from_all_languages().build()
        results: list[Detection] = []
        for values in self._detector.compute_language_confidence_values_in_parallel(list(texts)):
            if not values:
                results.append((None, 0.0))
                continue
            top = values[0]
            results.append((top.language.iso_code_639_1.name.lower(), float(top.value)))
        return results


def apply_language_rule(
    extraction: Extraction, rule: LanguageRule, detector: LanguageDetector
) -> tuple[list[ParsedPage], str | None]:
    """Turn extracted pages into page records with the language rule applied.

    Returns the pages and the document's majority kept language. Pages without a reliable
    language of their own get that majority language (`language_source="document"`).
    """
    texts = [page.text for page in extraction.pages]
    to_detect = [index for index, text in enumerate(texts) if content_chars(text) >= rule.min_chars]
    detections: dict[int, Detection] = dict(
        zip(to_detect, detector.detect([plain_text(texts[i]) for i in to_detect]), strict=True)
    )
    verdicts = [
        judge_page(page.text, detections.get(index), rule) if page.error is None else None
        for index, page in enumerate(extraction.pages)
    ]
    counts = Counter(v.language for v in verdicts if v is not None and v.kept and v.reliable and v.language)
    majority = None
    if counts:
        best = max(counts.values())
        majority = next(code for code in rule.keep if counts.get(code) == best)

    records: list[ParsedPage] = []
    for page, verdict in zip(extraction.pages, verdicts, strict=True):
        n_chars = content_chars(page.text)
        if verdict is None:
            records.append(ParsedPage(page=page.page, part=page.part, kept=False, n_chars=0,
                                      sheet=page.sheet, drop_reason="parse_error"))
            continue
        if not verdict.kept:
            records.append(ParsedPage(page=page.page, part=page.part, kept=False, language=verdict.language,
                                      language_source="detected", n_chars=n_chars, sheet=page.sheet,
                                      drop_reason="language"))
            continue
        language = verdict.language if verdict.reliable else majority
        source: Literal["detected", "document"] | None = (
            "detected" if verdict.reliable else ("document" if majority else None)
        )
        records.append(ParsedPage(page=page.page, part=page.part, kept=True, language=language,
                                  language_source=source, n_chars=n_chars, text=page.text, image=page.image,
                                  image_sha256=page.image_sha256, sheet=page.sheet, garbled=verdict.garbled))
    return records, majority


# --------------------------------------------------------------------------- run


@dataclass
class _FilePlan:
    rel_path: str
    abs_path: Path
    sha256: str
    size: int
    file_type: FileType
    match: RuleMatch | None
    status: Status = "pending"
    duplicate_of: str | None = None
    duplicate_paths: list[str] = field(default_factory=list)
    skip_reason: str | None = None
    error: str | None = None

    @property
    def folder(self) -> str:
        if self.match is not None:
            return self.match.folder
        parts = PurePosixPath(self.rel_path).parts
        return parts[0] if len(parts) > 1 else TOP_LEVEL_FOLDER

    @property
    def profile(self) -> str:
        assert self.match is not None
        return self.match.rule.parse_profile if self.file_type == "pdf" else self.file_type


def _write_json(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(tmp, path)


def _read_model(path: Path, model: type[BaseModel]) -> Any:
    if not path.is_file():
        return None
    try:
        return model.model_validate_json(path.read_text(encoding="utf-8"))
    except Exception:  # a corrupt or outdated cache file is simply redone
        return None


def _final_fingerprint(plan: _FilePlan, extraction_fp: str, rule: LanguageRule, vision_always: bool) -> str:
    assert plan.match is not None
    relevant = {
        "schema": SCHEMA_VERSION,
        "extraction": extraction_fp,
        "language": [rule.keep, rule.min_chars, rule.drop_min_confidence, rule.drop_min_letters,
                     rule.drop_min_letter_ratio, rule.drop_languages, rule.max_unreadable_ratio],
        "rel_path": plan.rel_path,
        "rule": plan.match.rule.model_dump(),
        "folder": plan.folder,
        "duplicates": plan.duplicate_paths,
        "vision_always": vision_always,
    }
    return hashlib.sha256(json.dumps(relevant, sort_keys=True).encode()).hexdigest()[:16]


def _remove_dropped_images(work_dir: Path, sha256: str, extraction: Extraction, pages: list[ParsedPage]) -> None:
    kept_images = {page.image for page in pages if page.kept and page.image}
    for page in extraction.pages:
        if page.image and page.image not in kept_images:
            (work_dir / page.image).unlink(missing_ok=True)
    folder = work_dir / IMAGES_DIR / sha256
    if folder.is_dir() and not any(folder.iterdir()):
        folder.rmdir()


def _build_parsed_file(plan: _FilePlan, extraction: Extraction, pages: list[ParsedPage], majority: str | None,
                       fingerprint: str, vision_always: bool) -> ParsedFile:
    assert plan.match is not None
    rule = plan.match.rule
    return ParsedFile(
        sha256=plan.sha256,
        rel_path=plan.rel_path,
        file_name=PurePosixPath(plan.rel_path).name,
        file_type=plan.file_type,
        folder=plan.folder,
        rule_id=rule.id,
        doc_type_hint=rule.doc_type,
        priority=rule.priority,
        parse_profile=rule.parse_profile,
        vision_always=vision_always,
        duplicate_paths=plan.duplicate_paths,
        page_count=extraction.page_count,
        language=majority,
        parser=ParserInfo(
            library="docling" if plan.file_type != "txt" else "plain-text",
            version=extraction.docling_version if plan.file_type != "txt" else "n/a",
            profile=plan.profile,
            seconds=extraction.seconds,
            table_modes=extraction.table_modes,
        ),
        warnings=extraction.warnings,
        fingerprint=fingerprint,
        pages=pages,
    )


def _plan_files(raw_dir: Path, sources: SourcesConfig, settings: Settings) -> tuple[list[_FilePlan], int]:
    """Hash, match and classify every raw file. Returns the plans and the count of exact duplicate files."""
    plans: list[_FilePlan] = []
    for rel in discover_files(raw_dir):
        abs_path = raw_dir / rel
        plans.append(_FilePlan(rel_path=rel, abs_path=abs_path, sha256=sha256_file(abs_path),
                               size=abs_path.stat().st_size, file_type=file_type_of(rel),
                               match=match_rule(sources, rel)))
    all_hashes = Counter(plan.sha256 for plan in plans)
    duplicate_files_all = sum(count - 1 for count in all_hashes.values() if count > 1)

    readable: list[_FilePlan] = []
    for plan in plans:
        if plan.match is None:
            plan.status, plan.skip_reason = "skipped", "no rule in sources.yaml matches this path"
        elif plan.match.rule.parse_profile == "skip":
            plan.status, plan.skip_reason = "skipped", f"rule {plan.match.rule.id} has parse_profile skip"
        elif plan.file_type not in READABLE_TYPES:
            plan.status, plan.skip_reason = "skipped", f"file type {plan.file_type} is not read"
        elif plan.file_type == "txt" and is_empty_transcript(
            read_text_file(plan.abs_path), settings.ingest.transcript_empty_markers
        ):
            plan.status, plan.skip_reason = "skipped", "transcript has no spoken narration"
        else:
            readable.append(plan)

    groups: dict[str, list[_FilePlan]] = {}
    for plan in readable:
        groups.setdefault(plan.sha256, []).append(plan)
    for members in groups.values():
        if len(members) == 1:
            continue
        kept_path = choose_kept_copy([(m.rel_path, m.match.rule.priority if m.match else 0) for m in members])
        for member in members:
            if member.rel_path == kept_path:
                member.duplicate_paths = sorted(m.rel_path for m in members if m.rel_path != kept_path)
            else:
                member.status, member.duplicate_of = "duplicate", kept_path
    return plans, duplicate_files_all


def _selected(rel_path: str, only: Sequence[str] | None) -> bool:
    if not only:
        return True
    lowered = rel_path.lower()
    return any(fnmatch.fnmatchcase(lowered, pattern.lower()) for pattern in only)


def _manifest_entry(plan: _FilePlan) -> ManifestEntry:
    return ManifestEntry(
        rel_path=plan.rel_path,
        sha256=plan.sha256,
        file_type=plan.file_type,
        folder=plan.folder,
        rule_id=plan.match.rule.id if plan.match else None,
        status=plan.status,
        duplicate_of=plan.duplicate_of,
        skip_reason=plan.skip_reason,
        error=plan.error,
        size_bytes=plan.size,
    )


def _write_manifest(work_dir: Path, plans: list[_FilePlan]) -> None:
    _write_json(work_dir / MANIFEST_FILE, [_manifest_entry(plan).model_dump() for plan in plans])


def _free_disk_mb(path: Path) -> float:
    return shutil.disk_usage(path).free / 1e6


def parse_all(
    raw_dir: Path,
    work_dir: Path,
    settings: Settings,
    *,
    only: Sequence[str] | None = None,
    workers: int | None = None,
    force: bool = False,
    sources: SourcesConfig | None = None,
) -> ParseReport:
    """Parse every raw file (or those whose `rel_path` matches one of the `only` globs).

    `workers` overrides `ingest.parse_workers` (light workers: `fast` PDFs and other file types);
    `tables` PDFs use `ingest.tables_workers` heavy workers. `force` ignores all caches.
    The manifest and report always cover the whole raw directory.
    """
    started = time.perf_counter()
    raw_dir, work_dir = Path(raw_dir).resolve(), Path(work_dir).resolve()
    if not raw_dir.is_dir():
        raise FileNotFoundError(f"raw directory not found: {raw_dir}")
    work_dir.mkdir(parents=True, exist_ok=True)
    sources = sources if sources is not None else load_sources()
    options = ExtractOptions.from_settings(settings)
    rule = LanguageRule.from_settings(settings)
    detector = LanguageDetector()
    version = docling_version()

    plans, duplicate_files_all = _plan_files(raw_dir, sources, settings)
    logger.info("planned %d files", len(plans))

    jobs: list[tuple[_FilePlan, ExtractJob]] = []
    for plan in plans:
        if plan.status != "pending":
            continue
        vision_always = sources.vision_always_for(plan.rel_path)
        ext_fp = extraction_fingerprint(plan.file_type, plan.profile, options, version)
        if not force:
            parsed = _read_model(work_dir / PARSED_DIR / f"{plan.sha256}.json", ParsedFile)
            final_fp = _final_fingerprint(plan, ext_fp, rule, vision_always)
            if parsed is not None and parsed.fingerprint == final_fp and all(
                (work_dir / page.image).is_file() for page in parsed.pages if page.kept and page.image
            ):
                plan.status = "parsed"
                continue
        if not _selected(plan.rel_path, only):
            continue  # stays pending
        if not force:
            extraction = _read_model(work_dir / EXTRACT_DIR / f"{plan.sha256}.json", Extraction)
            if extraction is not None and extraction.fingerprint == ext_fp:
                if _finish_file(plan, extraction, work_dir, rule, detector, sources):
                    continue
        jobs.append((plan, ExtractJob(abs_path=str(plan.abs_path), rel_path=plan.rel_path, sha256=plan.sha256,
                                      file_type=plan.file_type, profile=plan.profile, work_dir=str(work_dir),
                                      fingerprint=ext_fp, options=options)))
    _write_manifest(work_dir, plans)

    stopped_early = None
    if jobs:
        heavy = [item for item in jobs if item[1].file_type == "pdf" and item[1].profile == "tables"]
        light = [item for item in jobs if not (item[1].file_type == "pdf" and item[1].profile == "tables")]
        stopped_early = _run_jobs(
            heavy, light, work_dir, plans, rule, detector, sources, settings,
            light_workers=workers if workers is not None else settings.ingest.parse_workers,
        )

    report = build_report(raw_dir, work_dir, settings, plans, duplicate_files_all,
                          wall_seconds=time.perf_counter() - started, version=version, stopped_early=stopped_early)
    _write_manifest(work_dir, plans)
    _write_json(work_dir / REPORT_FILE, report.model_dump())
    return report


def _finish_file(plan: _FilePlan, extraction: Extraction, work_dir: Path, rule: LanguageRule,
                 detector: LanguageDetector, sources: SourcesConfig) -> bool:
    """Apply the language rule and write the parsed file. False if a kept page's image is missing
    (it was deleted under an earlier language rule), in which case the file must be extracted again."""
    pages, majority = apply_language_rule(extraction, rule, detector)
    if any(page.kept and page.image and not (work_dir / page.image).is_file() for page in pages):
        return False
    vision_always = sources.vision_always_for(plan.rel_path)
    fingerprint = _final_fingerprint(plan, extraction.fingerprint, rule, vision_always)
    parsed = _build_parsed_file(plan, extraction, pages, majority, fingerprint, vision_always)
    _write_json(work_dir / PARSED_DIR / f"{plan.sha256}.json", parsed.model_dump(exclude_none=False))
    _remove_dropped_images(work_dir, plan.sha256, extraction, pages)
    plan.status, plan.error = "parsed", None
    return True


def _run_jobs(heavy: list[tuple[_FilePlan, ExtractJob]], light: list[tuple[_FilePlan, ExtractJob]],
              work_dir: Path, plans: list[_FilePlan], rule: LanguageRule, detector: LanguageDetector,
              sources: SourcesConfig, settings: Settings, *, light_workers: int) -> str | None:
    """Run extraction jobs in two process pools and finish each file as it arrives.

    A worker that crashes (for example out of memory) breaks its pool; the pool is rebuilt and the
    files that were in flight are tried once more, then recorded as failed.
    """
    context = multiprocessing.get_context("spawn")
    threads = settings.ingest.docling_threads
    lanes = [
        {"name": "tables", "queue": sorted(heavy, key=lambda j: -j[0].size), "workers": settings.ingest.tables_workers},
        {"name": "light", "queue": sorted(light, key=lambda j: -j[0].size), "workers": max(1, light_workers)},
    ]
    attempts: Counter[str] = Counter()
    total = len(heavy) + len(light)
    done = 0
    stopped: str | None = None
    for lane in lanes:
        lane["pool"] = None
        lane["inflight"] = {}

    def new_pool(lane: dict[str, Any]) -> cf.ProcessPoolExecutor:
        return cf.ProcessPoolExecutor(max_workers=lane["workers"], mp_context=context,
                                      initializer=_init_worker, initargs=(threads,))

    try:
        while True:
            # Refill each lane up to its worker count, unless the disk is nearly full.
            for lane in lanes:
                while lane["queue"] and len(lane["inflight"]) < lane["workers"] and stopped is None:
                    free = _free_disk_mb(work_dir)
                    if free < settings.ingest.min_free_disk_mb:
                        stopped = f"stopped: only {free:.0f} MB free on the work disk"
                        logger.error(stopped)
                        break
                    if lane["pool"] is None:
                        lane["pool"] = new_pool(lane)
                    plan, job = lane["queue"].pop(0)
                    attempts[job.rel_path] += 1
                    lane["inflight"][lane["pool"].submit(run_extract_job, job)] = (plan, job)
            futures = [f for lane in lanes for f in lane["inflight"]]
            if not futures:
                break
            finished, _ = cf.wait(futures, return_when=cf.FIRST_COMPLETED)
            for lane in lanes:
                broken = False
                for future in [f for f in lane["inflight"] if f in finished]:
                    plan, job = lane["inflight"].pop(future)
                    try:
                        outcome = future.result()
                    except BrokenProcessPool:
                        broken = True
                        if attempts[job.rel_path] < 2:
                            lane["queue"].insert(0, (plan, job))
                        else:
                            plan.status, plan.error = "failed", "worker process crashed (twice)"
                            done += 1
                        continue
                    done += 1
                    if outcome.error is not None or outcome.extraction is None:
                        plan.status, plan.error = "failed", outcome.error or "no result"
                        logger.warning("[%d/%d] FAILED %s: %s", done, total, plan.rel_path, plan.error)
                        continue
                    extraction = outcome.extraction
                    _write_json(work_dir / EXTRACT_DIR / f"{plan.sha256}.json", extraction.model_dump())
                    try:
                        if not _finish_file(plan, extraction, work_dir, rule, detector, sources):
                            raise RuntimeError("page image missing right after extraction")
                    except Exception as error:
                        plan.status, plan.error = "failed", f"finishing failed: {error}"
                        logger.warning("[%d/%d] FAILED %s: %s", done, total, plan.rel_path, plan.error)
                        continue
                    logger.info("[%d/%d] %s: %d pages in %.1f s", done, total, plan.rel_path,
                                extraction.page_count, extraction.seconds)
                if broken:
                    # Every other job in flight in this pool is lost too; requeue them.
                    for future, (plan, job) in list(lane["inflight"].items()):
                        lane["inflight"].pop(future)
                        if attempts[job.rel_path] < 2:
                            lane["queue"].insert(0, (plan, job))
                        else:
                            plan.status, plan.error = "failed", "worker process crashed (twice)"
                            done += 1
                    lane["pool"].shutdown(wait=False, cancel_futures=True)
                    lane["pool"] = None
            if done and done % 25 == 0:
                _write_manifest(work_dir, plans)
    finally:
        for lane in lanes:
            if lane["pool"] is not None:
                lane["pool"].shutdown(wait=True, cancel_futures=True)
    return stopped


# --------------------------------------------------------------------------- report and readers


def build_report(raw_dir: Path, work_dir: Path, settings: Settings, plans: list[_FilePlan],
                 duplicate_files_all: int, *, wall_seconds: float, version: str,
                 stopped_early: str | None) -> ParseReport:
    folders: dict[str, FolderStats] = {}
    profiles: dict[str, ProfileStats] = {}
    languages: Counter[str] = Counter()
    failures: list[FailureInfo] = []
    min_chars = settings.ingest.vision_min_chars
    for plan in plans:
        stats = folders.setdefault(plan.folder, FolderStats())
        stats.files += 1
        if plan.status == "duplicate":
            stats.duplicates += 1
        elif plan.status == "skipped":
            stats.skipped += 1
        elif plan.status == "failed":
            stats.failed += 1
            failures.append(FailureInfo(rel_path=plan.rel_path, error=plan.error or ""))
        elif plan.status == "pending":
            stats.pending += 1
        elif plan.status == "parsed":
            stats.parsed += 1
            parsed = _read_model(work_dir / PARSED_DIR / f"{plan.sha256}.json", ParsedFile)
            if parsed is None:
                continue
            distinct = len({page.page for page in parsed.pages})
            stats.pages += distinct
            stats.page_records += len(parsed.pages)
            stats.seconds += parsed.parser.seconds
            if parsed.file_type == "pdf":
                stats.pdf_pages += distinct
            for page in parsed.pages:
                if page.kept:
                    stats.kept_pages += 1
                    if page.language:
                        languages[page.language] += 1
                    if page.n_chars < min_chars:
                        stats.kept_pages_under_min_chars += 1
                elif page.drop_reason == "language":
                    stats.dropped_language += 1
                else:
                    stats.dropped_other += 1
                if parsed.file_type == "pdf" and page.n_chars < min_chars and page.drop_reason != "parse_error":
                    stats.pdf_pages_under_min_chars += 1
            profile = profiles.setdefault(parsed.parser.profile, ProfileStats())
            profile.files += 1
            profile.pages += distinct
            profile.seconds += parsed.parser.seconds
    totals = FolderStats()
    for stats in folders.values():
        stats.seconds = round(stats.seconds, 1)
        for name in FolderStats.model_fields:
            setattr(totals, name, getattr(totals, name) + getattr(stats, name))
    totals.seconds = round(totals.seconds, 1)
    for profile in profiles.values():
        profile.seconds = round(profile.seconds, 1)
        profile.seconds_per_page = round(profile.seconds / profile.pages, 3) if profile.pages else None
    return ParseReport(
        generated_at=datetime.now(timezone.utc).isoformat(timespec="seconds"),
        raw_dir=str(raw_dir),
        work_dir=str(work_dir),
        docling_version=version,
        wall_seconds=round(wall_seconds, 1),
        stopped_early=stopped_early,
        exact_duplicate_files_all_types=duplicate_files_all,
        folders=dict(sorted(folders.items())),
        totals=totals,
        profiles=dict(sorted(profiles.items())),
        kept_languages=dict(languages.most_common()),
        failures=failures,
    )


def load_manifest(work_dir: Path) -> list[ManifestEntry]:
    path = Path(work_dir) / MANIFEST_FILE
    if not path.is_file():
        raise FileNotFoundError(f"no parse manifest at {path}; run the parse step first")
    return [ManifestEntry.model_validate(entry) for entry in json.loads(path.read_text(encoding="utf-8"))]


def iter_parsed(work_dir: Path) -> Iterator[ParsedFile]:
    """Yield the parsed files listed as `parsed` in the manifest, in manifest (path) order."""
    work_dir = Path(work_dir)
    for entry in load_manifest(work_dir):
        if entry.status != "parsed":
            continue
        path = work_dir / PARSED_DIR / f"{entry.sha256}.json"
        yield ParsedFile.model_validate_json(path.read_text(encoding="utf-8"))
