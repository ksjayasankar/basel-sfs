"""Batch runner: answer every question in a file and record honest response times (PRD section 10).

Input is an XLSX, CSV or JSONL file with a question column; an ID column is optional. The reader is
tolerant of what a person hands over: header rows below a title, spaces in headers, BOMs,
semicolon-separated CSV, the question column named in German or Italian, extra columns and empty
rows. Output is an XLSX and a JSONL file side by side.

The JSONL file is also the resume store: every finished question is appended and flushed at once, so
a crash or Ctrl-C loses at most the question in flight. A stored result belongs to an id plus the
exact question text, so an edited question is answered again. Rows that ended in an error are
answered again on the next run.
"""

from __future__ import annotations

import csv
import io
import json
import os
import re
import statistics
import time
from collections import Counter
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from datetime import date, datetime
from datetime import time as dt_time
from pathlib import Path
from typing import Any

from openpyxl import Workbook, load_workbook
from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE
from openpyxl.styles import Alignment, Font
from openpyxl.utils import get_column_letter

from sfs_assistant.answer.schema import AnswerResult
from sfs_assistant.config import BatchSettings
from sfs_assistant.eval.report import percentile

AnswerFn = Callable[[str], AnswerResult]
Echo = Callable[[str], None]

# Header names, compared after trimming and case folding. French uses the English word "question".
QUESTION_HEADERS = frozenset(
    {"question", "questions", "frage", "fragen", "fragestellung", "domanda", "domande", "query"}
)
ID_HEADERS = frozenset(
    {"id", "qid", "question id", "question_id", "frage id", "nr", "no", "#", "number", "nummer", "numero", "numéro", "n°"}
)

# Output columns in order. `error` is written only when a row has one.
OUTPUT_COLUMNS = ("id", "question", "answer", "sources", "status", "confidence", "response_time_s")
ERROR_COLUMN = "error"
ERROR_STATUS = "error"  # status of a row whose answering call raised

XLSX_SUFFIXES = (".xlsx", ".xlsm")
DELIMITED_SUFFIXES = (".csv", ".tsv", ".txt")
JSONL_SUFFIXES = (".jsonl", ".ndjson")
JSON_SUFFIXES = (".json",)
CSV_DELIMITERS = (",", ";", "\t", "|")

EXCEL_MAX_CELL_CHARS = 32_767  # hard limit of one Excel cell
EXCEL_TRUNCATION_NOTE = " [truncated: the full text is in the JSONL file]"
TIME_FORMAT = "0.00"  # Excel number format of response_time_s


class BatchInputError(Exception):
    """The input file cannot be read as a question list. The message says what to fix."""


# --------------------------------------------------------------------------- reading


@dataclass(frozen=True)
class InputQuestion:
    id: str
    question: str
    row_number: int  # spreadsheet row, CSV record or JSONL line, counted from 1
    extra: dict[str, Any] = field(default_factory=dict)  # carried-through columns, by output name

    @property
    def key(self) -> tuple[str, str]:
        return (self.id, self.question)


@dataclass
class QuestionTable:
    path: Path
    questions: list[InputQuestion]
    question_column: str
    id_column: str | None
    extra_columns: list[str]  # output names of the carried-through columns, in input order
    header_row: int  # 1-based; 0 for JSONL
    notes: list[str] = field(default_factory=list)  # things the operator should know (renames, duplicates)


def _norm_header(value: Any) -> str:
    text = "" if value is None else str(value)
    text = text.replace("﻿", "").strip().casefold()
    text = re.sub(r"\s+", " ", text)
    return text.rstrip(".:").strip()


def _header_words(normalised: str) -> set[str]:
    return set(re.findall(r"[^\W\d_]+", normalised))


def _display_header(value: Any) -> str:
    return "" if value is None else re.sub(r"\s+", " ", str(value).replace("﻿", "")).strip()


def _find_columns(
    header: Sequence[Any], question_column: str | None, id_column: str | None, *, exact: bool
) -> tuple[int | None, int | None, str | None]:
    """Question and ID column indexes in one header row, or (None, None, reason) when there is no question column.

    With `exact`, only whole header names count; otherwise a header that contains a question word
    ("Question text") counts. Two candidates are an error, because guessing the wrong column would
    answer the wrong text.
    """
    names = [_norm_header(cell) for cell in header]
    if question_column is not None:
        wanted = _norm_header(question_column)
        question_hits = [i for i, name in enumerate(names) if name == wanted]
    elif exact:
        question_hits = [i for i, name in enumerate(names) if name in QUESTION_HEADERS]
    else:
        question_hits = [
            i
            for i, name in enumerate(names)
            if _header_words(name) & QUESTION_HEADERS and not (_header_words(name) & ID_HEADERS)
        ]
    if not question_hits:
        return None, None, None
    if len(question_hits) > 1:
        found = ", ".join(repr(_display_header(header[i])) for i in question_hits)
        return None, None, f"several columns could be the question column ({found}); pass --question-column"

    q_index = question_hits[0]
    if id_column is not None:
        wanted_id = _norm_header(id_column)
        id_hits = [i for i, name in enumerate(names) if name == wanted_id and i != q_index]
        if not id_hits:
            return None, None, f"no column named {id_column!r}"
    else:
        id_hits = [i for i, name in enumerate(names) if name in ID_HEADERS and i != q_index]
    return q_index, (id_hits[0] if id_hits else None), None


def _cell_text(value: Any) -> str:
    """Text of a cell for ids and questions: integral floats lose their '.0', line breaks become '\\n'."""
    if value is None:
        return ""
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    if isinstance(value, (datetime, date, dt_time)):
        return value.isoformat()
    return str(value).replace("\r\n", "\n").replace("\r", "\n").strip()


def _json_value(value: Any) -> Any:
    """A carried-through value in a JSON-safe form; numbers and text stay as they are."""
    if isinstance(value, (datetime, date, dt_time)):
        return value.isoformat()
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    return str(value)


def _is_blank(value: Any) -> bool:
    return value is None or (isinstance(value, str) and not value.strip())


def _columns_found(rows: Sequence[Sequence[Any]]) -> list[str]:
    for row in rows:
        cells = [_display_header(cell) for cell in row if not _is_blank(cell)]
        if cells:
            return cells
    return []


@dataclass(frozen=True)
class _HeaderMatch:
    row_index: int
    question: int | None  # None together with a problem
    id: int | None
    exact: bool  # found by a whole header name, not by a word inside a longer header
    problem: str | None = None


def _locate_header(
    rows: Sequence[Sequence[Any]], scan_rows: int, question_column: str | None, id_column: str | None
) -> _HeaderMatch | None:
    """The header row: whole names in any scanned row win over word matches, so a title row such as
    "Final question list" above the real header is not taken for it. None when nothing matches."""
    passes = (True,) if question_column is not None else (True, False)
    for exact in passes:
        for index, row in enumerate(rows[:scan_rows]):
            q_index, id_index, problem = _find_columns(row, question_column, id_column, exact=exact)
            if problem:
                return _HeaderMatch(index, None, None, exact, problem)
            if q_index is not None:
                return _HeaderMatch(index, q_index, id_index, exact)
    return None


def _no_question_column(path: Path, rows: Sequence[Sequence[Any]], reason: str, question_column: str | None) -> BatchInputError:
    found = _columns_found(rows)
    listed = ", ".join(repr(name) for name in found) if found else "none (the file has no non-empty row)"
    if reason:
        what = reason
    elif question_column is not None:
        what = f"no column named {question_column!r}"
    else:
        what = "no question column (looked for 'Question', 'Frage', 'Domanda' and similar names)"
    return BatchInputError(
        f"Cannot read questions from {path.name}: {what}. Columns found: {listed}. "
        "Rename the question column to 'Question', or pass --question-column NAME."
    )


def _table_from_rows(
    path: Path,
    rows: Sequence[Sequence[Any]],
    *,
    settings: BatchSettings,
    question_column: str | None,
    id_column: str | None,
    row_numbers: Sequence[int] | None = None,
    header_is_keys: bool = False,
    located: _HeaderMatch | None = None,
) -> QuestionTable | None:
    """Build the question table; None when no header row with a question column is found."""
    if located is None:
        # For JSONL the keys are the only header row; data rows are never header candidates.
        located = _locate_header(rows, 1 if header_is_keys else settings.header_scan_rows, question_column, id_column)
    if located is None:
        return None
    if located.problem is not None or located.question is None:
        raise _no_question_column(path, rows, located.problem or "", question_column)
    header_index, q_index, id_index = located.row_index, located.question, located.id
    header = list(rows[header_index])
    data_rows = rows[header_index + 1 :]
    numbers = list(row_numbers[header_index + 1 :]) if row_numbers is not None else list(
        range(header_index + 2, header_index + 2 + len(data_rows))
    )

    # Carried-through columns: every column except question and id. A column without a header is kept
    # only if it has a value somewhere, under a name that says where it came from.
    width = max([len(header), *(len(row) for row in data_rows)], default=0)
    carried: list[tuple[int, str]] = []
    notes: list[str] = []
    used = {name.casefold() for name in (*OUTPUT_COLUMNS, ERROR_COLUMN)}
    for col in range(width):
        if col in (q_index, id_index):
            continue
        name = _display_header(header[col]) if col < len(header) else ""
        if not name:
            if not any(col < len(row) and not _is_blank(row[col]) for row in data_rows):
                continue
            name = f"column {get_column_letter(col + 1)}"
        original = name
        if name.casefold() in used:
            name = f"{original} (input)"
            suffix = 2
            while name.casefold() in used:
                name = f"{original} (input {suffix})"
                suffix += 1
            notes.append(f"Input column {original!r} is written as {name!r}, because the output has its own column of that name.")
        used.add(name.casefold())
        carried.append((col, name))

    questions: list[InputQuestion] = []
    seen_ids: Counter[str] = Counter()
    for row, number in zip(data_rows, numbers):
        cells = list(row)
        question = _cell_text(cells[q_index]) if q_index < len(cells) else ""
        if not question:
            # Empty rows are skipped silently; a row with content but no question is worth a note.
            if any(not _is_blank(cell) for cell in cells):
                notes.append(f"Row {number} has no question and is skipped.")
            continue
        raw_id = _cell_text(cells[id_index]) if id_index is not None and id_index < len(cells) else ""
        qid = raw_id or str(number)
        seen_ids[qid] += 1
        if seen_ids[qid] > 1:
            unique = f"{qid} (row {number})"
            notes.append(f"Id {qid!r} appears more than once; the question in row {number} gets the id {unique!r}.")
            qid = unique
        extra = {name: _json_value(cells[col]) if col < len(cells) else None for col, name in carried}
        questions.append(InputQuestion(id=qid, question=question, row_number=number, extra=extra))

    return QuestionTable(
        path=path,
        questions=questions,
        question_column=_display_header(header[q_index]),
        id_column=_display_header(header[id_index]) if id_index is not None else None,
        extra_columns=[name for _, name in carried],
        header_row=0 if header_is_keys else (numbers[0] - 1 if numbers else header_index + 1),
        notes=notes,
    )


def _decode(data: bytes, fallback_encoding: str) -> str:
    if data.startswith((b"\xff\xfe", b"\xfe\xff")):
        return data.decode("utf-16")
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError:
        return data.decode(fallback_encoding)


def _read_delimited(path: Path, settings: BatchSettings, question_column: str | None, id_column: str | None) -> QuestionTable:
    text = _decode(path.read_bytes(), settings.csv_fallback_encoding)
    # Try each delimiter. A whole-name header match beats a word match (a wrong delimiter leaves the
    # header as one cell like "id;question"), then the delimiter that splits the header into the most
    # columns wins. An ambiguous header on the winning delimiter is reported, not guessed.
    candidates: list[tuple[tuple[bool, int], list[list[str]], _HeaderMatch]] = []
    first_rows: list[list[str]] = []
    for delimiter in CSV_DELIMITERS:
        # Each csv record is one spreadsheet row, so record numbers match what a spreadsheet shows.
        rows = list(csv.reader(io.StringIO(text, newline=""), delimiter=delimiter))
        if delimiter == CSV_DELIMITERS[0]:
            first_rows = rows
        located = _locate_header(rows, settings.header_scan_rows, question_column, id_column)
        if located is not None:
            candidates.append(((located.exact, len(rows[located.row_index])), rows, located))
    if not candidates:
        raise _no_question_column(path, first_rows, "", question_column)
    _, rows, located = max(candidates, key=lambda candidate: candidate[0])
    table = _table_from_rows(
        path, rows, settings=settings, question_column=question_column, id_column=id_column, located=located
    )
    if table is None:
        raise _no_question_column(path, first_rows, "", question_column)
    return table


def _read_xlsx(path: Path, settings: BatchSettings, question_column: str | None, id_column: str | None) -> QuestionTable:
    # Not read-only: read-only sheets trust the stored dimensions, which some tools write wrongly,
    # and would shift row numbers. Question lists are small.
    try:
        workbook = load_workbook(path, data_only=True)
    except Exception as error:  # openpyxl raises several types for damaged or non-XLSX files
        raise BatchInputError(f"Cannot open {path.name} as an XLSX workbook: {error}") from None
    try:
        first_rows: list[list[Any]] = []
        for sheet in workbook.worksheets:
            # min_row=1 so that list position + 1 is the spreadsheet row even when the top rows are empty.
            rows = [list(row) for row in sheet.iter_rows(min_row=1, max_row=max(sheet.max_row, 1), values_only=True)]
            if not first_rows and _columns_found(rows):
                first_rows = rows
            table = _table_from_rows(path, rows, settings=settings, question_column=question_column, id_column=id_column)
            if table is not None:
                if len(workbook.worksheets) > 1:
                    table.notes.append(f"Questions read from sheet {sheet.title!r}.")
                return table
    finally:
        workbook.close()
    raise _no_question_column(path, first_rows, "", question_column)


def _read_jsonl(path: Path, settings: BatchSettings, question_column: str | None, id_column: str | None) -> QuestionTable:
    text = _decode(path.read_bytes(), settings.csv_fallback_encoding)
    records: list[tuple[int, dict[str, Any]]] = []
    if path.suffix.lower() in JSON_SUFFIXES:
        try:
            data = json.loads(text)
        except json.JSONDecodeError as error:
            raise BatchInputError(f"{path.name} is not valid JSON: {error}") from None
        if not isinstance(data, list) or not all(isinstance(item, dict) for item in data):
            raise BatchInputError(f"{path.name} must hold a list of objects, one per question.")
        records = list(enumerate(data, start=1))
    else:
        for line_number, line in enumerate(text.splitlines(), start=1):
            if not line.strip():
                continue
            try:
                value = json.loads(line)
            except json.JSONDecodeError as error:
                raise BatchInputError(f"{path.name} line {line_number} is not valid JSON: {error}") from None
            if not isinstance(value, dict):
                raise BatchInputError(f"{path.name} line {line_number} is not a JSON object.")
            records.append((line_number, value))

    keys: list[str] = []
    for _, record in records:
        keys.extend(key for key in record if key not in keys)
    rows: list[list[Any]] = [list(keys)] + [[record.get(key) for key in keys] for _, record in records]
    table = _table_from_rows(
        path,
        rows,
        settings=settings,
        question_column=question_column,
        id_column=id_column,
        row_numbers=[0] + [number for number, _ in records],
        header_is_keys=True,
    )
    if table is None:
        raise _no_question_column(path, rows, "", question_column)
    return table


def read_questions(
    path: Path,
    settings: BatchSettings,
    *,
    question_column: str | None = None,
    id_column: str | None = None,
) -> QuestionTable:
    """Read a question list from XLSX, CSV (any of , ; tab |) or JSONL. Raises BatchInputError with a fix."""
    if not path.is_file():
        raise BatchInputError(f"Input file not found: {path}")
    suffix = path.suffix.lower()
    if suffix in XLSX_SUFFIXES:
        return _read_xlsx(path, settings, question_column, id_column)
    if suffix in DELIMITED_SUFFIXES:
        return _read_delimited(path, settings, question_column, id_column)
    if suffix in JSONL_SUFFIXES + JSON_SUFFIXES:
        return _read_jsonl(path, settings, question_column, id_column)
    if suffix == ".xls":
        raise BatchInputError(f"{path.name} is an old Excel .xls file. Save it as .xlsx or .csv and run again.")
    supported = ", ".join(XLSX_SUFFIXES + DELIMITED_SUFFIXES + JSONL_SUFFIXES + JSON_SUFFIXES)
    raise BatchInputError(f"Unsupported input type {suffix or '(none)'} for {path.name}. Supported: {supported}.")


# --------------------------------------------------------------------------- output


def output_paths(out: Path) -> tuple[Path, Path]:
    """(xlsx path, jsonl path) for `--out`; either suffix may be given and the other is written beside it."""
    suffix = out.suffix.lower()
    if suffix == ".xlsx":
        return out, out.with_suffix(".jsonl")
    if suffix == ".jsonl":
        return out.with_suffix(".xlsx"), out
    raise BatchInputError(f"--out must end in .xlsx or .jsonl, got {out.name}.")


def default_output(input_path: Path) -> Path:
    return input_path.with_name(f"{input_path.stem}_answers.xlsx")


def load_stored(jsonl_path: Path) -> dict[tuple[str, str], dict[str, Any]]:
    """Stored results by (id, question). Rows with an error and unreadable lines (a crash mid-write) are left out."""
    stored: dict[tuple[str, str], dict[str, Any]] = {}
    if not jsonl_path.is_file():
        return stored
    for line in jsonl_path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        try:
            record = json.loads(line)
        except json.JSONDecodeError:
            continue
        if not isinstance(record, dict) or not isinstance(record.get("id"), str) or not isinstance(record.get("question"), str):
            continue
        key = (record["id"], record["question"])
        if record.get(ERROR_COLUMN):
            stored.pop(key, None)  # a later error replaces an earlier result; it is answered again
            continue
        stored[key] = record
    return stored


def _record(question: InputQuestion, result: AnswerResult | None, elapsed: float, error: str | None) -> dict[str, Any]:
    record: dict[str, Any] = {
        "id": question.id,
        "question": question.question,
        "answer": result.answer if result is not None else "",
        "sources": list(result.sources) if result is not None else [],
        "status": result.status if result is not None else ERROR_STATUS,
        "confidence": result.confidence if result is not None else "",
        "response_time_s": elapsed,
    }
    if error:
        record[ERROR_COLUMN] = error
    record.update(question.extra)
    return record


def answer_one(question: InputQuestion, answer_fn: AnswerFn) -> dict[str, Any]:
    """Answer one question; the wall time of this one call is the recorded response time.

    Any exception becomes an error row, so one failed question never stops the run.
    """
    started = time.perf_counter()
    try:
        result = answer_fn(question.question)
        elapsed = time.perf_counter() - started
        if not isinstance(result, AnswerResult):
            result = AnswerResult.model_validate(result)
    except Exception as error:  # noqa: BLE001 - every failure must be written to its row
        elapsed = time.perf_counter() - started
        return _record(question, None, elapsed, f"{type(error).__name__}: {error}")
    return _record(question, result, elapsed, result.error)


def _excel_text(value: str) -> str:
    text = ILLEGAL_CHARACTERS_RE.sub("", value)
    if len(text) > EXCEL_MAX_CELL_CHARS:
        text = text[: EXCEL_MAX_CELL_CHARS - len(EXCEL_TRUNCATION_NOTE)] + EXCEL_TRUNCATION_NOTE
    return text


def write_xlsx(records: Sequence[dict[str, Any]], path: Path, extra_columns: Sequence[str], settings: BatchSettings) -> None:
    """Write the answers sheet for a person: wrapped text, sized columns, frozen header, a filter."""
    columns = list(OUTPUT_COLUMNS)
    if any(record.get(ERROR_COLUMN) for record in records):
        columns.append(ERROR_COLUMN)
    columns.extend(extra_columns)

    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "Answers"
    wrap = Alignment(wrap_text=True, vertical="top")
    longest = {column: len(column) for column in columns}

    for col, column in enumerate(columns, start=1):
        cell = sheet.cell(row=1, column=col, value=column)
        cell.font = Font(bold=True)
        cell.alignment = wrap
    for row_index, record in enumerate(records, start=2):
        for col, column in enumerate(columns, start=1):
            value = record.get(column)
            if column == "sources":
                value = "\n".join(value or [])
            if isinstance(value, str):
                value = _excel_text(value)
            cell = sheet.cell(row=row_index, column=col, value=value)
            if isinstance(value, str) and value.startswith("="):
                cell.data_type = "s"  # text that starts with "=" must not become a formula
            cell.alignment = wrap
            if column == "response_time_s":
                cell.number_format = TIME_FORMAT
            if value is not None:
                lines = str(value).split("\n")
                longest[column] = max(longest[column], *(len(line) for line in lines))

    for col, column in enumerate(columns, start=1):
        width = longest[column] + settings.xlsx_column_padding
        sheet.column_dimensions[get_column_letter(col)].width = max(
            settings.xlsx_min_column_width, min(settings.xlsx_max_column_width, width)
        )
    sheet.freeze_panes = "A2"
    sheet.auto_filter.ref = sheet.dimensions

    tmp = path.with_name(f".{path.name}.tmp")
    workbook.save(tmp)
    os.replace(tmp, path)


def write_jsonl(records: Sequence[dict[str, Any]], path: Path) -> None:
    """Rewrite the JSONL file compactly (one line per input question, input order), atomically."""
    tmp = path.with_name(f".{path.name}.tmp")
    with tmp.open("w", encoding="utf-8") as handle:
        for record in records:
            handle.write(json.dumps(record, ensure_ascii=False) + "\n")
    os.replace(tmp, path)


# --------------------------------------------------------------------------- run


@dataclass
class BatchSummary:
    total: int  # questions in the input
    with_result: int  # rows written to the output
    answered_now: int
    reused: int  # stored results reused from an earlier run
    errors: int
    median_s: float | None
    percentile_s: float | None
    percentile: float
    timed: int  # rows the time statistics are based on (rows without error)
    status_counts: dict[str, int]
    warm_up_s: float | None
    interrupted: bool
    xlsx_path: Path
    jsonl_path: Path
    xlsx_error: str | None = None


def _summarise(
    records: Sequence[dict[str, Any]],
    *,
    total: int,
    answered_now: int,
    reused: int,
    percentile_q: float,
    warm_up_s: float | None,
    interrupted: bool,
    xlsx_path: Path,
    jsonl_path: Path,
    xlsx_error: str | None,
) -> BatchSummary:
    # Error rows are not timed: a call that failed fast would make the times look better than they are.
    times = [float(r["response_time_s"]) for r in records if not r.get(ERROR_COLUMN)]
    return BatchSummary(
        total=total,
        with_result=len(records),
        answered_now=answered_now,
        reused=reused,
        errors=sum(1 for r in records if r.get(ERROR_COLUMN)),
        median_s=statistics.median(times) if times else None,
        percentile_s=percentile(times, percentile_q),
        percentile=percentile_q,
        timed=len(times),
        status_counts=dict(Counter(str(r.get("status")) for r in records)),
        warm_up_s=warm_up_s,
        interrupted=interrupted,
        xlsx_path=xlsx_path,
        jsonl_path=jsonl_path,
        xlsx_error=xlsx_error,
    )


def _seconds(value: float | None) -> str:
    return "n/a" if value is None else f"{value:.2f} s"


def _first_line(text: str) -> str:
    return text.strip().splitlines()[0] if text.strip() else ""


def format_summary(summary: BatchSummary) -> str:
    pct = f"{summary.percentile:g}"
    lines = [
        f"Questions: {summary.total}. With a result: {summary.with_result} "
        f"({summary.answered_now} answered in this run, {summary.reused} stored from an earlier run). "
        f"Errors: {summary.errors}.",
        f"Response time over {summary.timed} rows without error: median {_seconds(summary.median_s)}, "
        f"p{pct} {_seconds(summary.percentile_s)}.",
        "Status: " + (", ".join(f"{s} {n}" for s, n in sorted(summary.status_counts.items())) or "none"),
    ]
    if summary.warm_up_s is not None:
        lines.append(f"Warm-up: {summary.warm_up_s:.2f} s (not counted in any question).")
    if summary.interrupted or summary.with_result < summary.total:
        lines.append(
            f"Not finished: {summary.total - summary.with_result} questions have no result. "
            "Run the same command again to answer only those."
        )
    written = f"Wrote {summary.jsonl_path}"
    if summary.xlsx_error is None:
        written += f" and {summary.xlsx_path}"
    lines.append(written + ".")
    if summary.xlsx_error is not None:
        lines.append(f"Could not write {summary.xlsx_path} ({summary.xlsx_error}). Is it open in Excel? Close it and run again.")
    return "\n".join(lines)


def run_batch(
    input_path: Path,
    out_path: Path,
    answer_fn: AnswerFn,
    *,
    settings: BatchSettings,
    percentile_q: float,
    force: bool = False,
    warm_up: Callable[[], None] | None = None,
    echo: Echo = print,
    question_column: str | None = None,
    id_column: str | None = None,
) -> BatchSummary:
    """Answer every question of `input_path`, one at a time, and write XLSX and JSONL outputs.

    Stored results are reused unless `force` is set. `warm_up` runs once before the first question
    that needs answering and its time is reported on its own. On Ctrl-C the outputs are written from
    what has finished and the KeyboardInterrupt is raised again.
    """
    table = read_questions(input_path, settings, question_column=question_column, id_column=id_column)
    xlsx_path, jsonl_path = output_paths(out_path)
    if input_path.resolve() in (xlsx_path.resolve(), jsonl_path.resolve()):
        raise BatchInputError(f"--out would overwrite the input file {input_path.name}. Choose another output name.")
    jsonl_path.parent.mkdir(parents=True, exist_ok=True)

    echo(
        f"{len(table.questions)} questions in {input_path.name} (question column {table.question_column!r}, "
        + (f"id column {table.id_column!r})." if table.id_column else "no id column: ids are row numbers).")
    )
    for note in table.notes:
        echo(f"Note: {note}")

    if force:
        stored: dict[tuple[str, str], dict[str, Any]] = {}
        jsonl_path.write_text("", encoding="utf-8")  # --force answers everything again; old results go
    else:
        stored = load_stored(jsonl_path)
    results: dict[tuple[str, str], dict[str, Any]] = {}
    todo: list[InputQuestion] = []
    for question in table.questions:
        if question.key in stored:
            # The stored row keeps its answer; carried-through columns come from the current input.
            old = stored[question.key]
            kept = {column: old.get(column) for column in OUTPUT_COLUMNS}
            results[question.key] = {**kept, **question.extra}
        else:
            todo.append(question)
    reused = len(results)
    if reused:
        echo(f"Skipping {reused} questions with a stored result in {jsonl_path.name} (use --force to answer them again).")

    warm_up_s: float | None = None
    answered_now = 0
    interrupted = False
    xlsx_error: str | None = None
    try:
        if todo and warm_up is not None:
            started = time.perf_counter()
            warm_up()
            warm_up_s = time.perf_counter() - started
            echo(f"Warm-up done in {warm_up_s:.2f} s (not counted in any question).")
        with jsonl_path.open("a", encoding="utf-8") as handle:
            for index, question in enumerate(todo, start=1):
                record = answer_one(question, answer_fn)
                handle.write(json.dumps(record, ensure_ascii=False) + "\n")
                handle.flush()
                os.fsync(handle.fileno())
                results[question.key] = record
                answered_now += 1
                line = f"[{index}/{len(todo)}] {question.id}  {record['status']}  {record['response_time_s']:.2f} s"
                if record.get(ERROR_COLUMN):
                    line += f"  error: {_first_line(record[ERROR_COLUMN])}"
                echo(line)
    except KeyboardInterrupt:
        interrupted = True
        echo("Interrupted. Writing the results that are finished.")
        raise
    finally:
        records = [results[q.key] for q in table.questions if q.key in results]
        write_jsonl(records, jsonl_path)
        try:
            write_xlsx(records, xlsx_path, table.extra_columns, settings)
        except OSError as error:
            xlsx_error = f"{type(error).__name__}: {error}"
        summary = _summarise(
            records,
            total=len(table.questions),
            answered_now=answered_now,
            reused=reused,
            percentile_q=percentile_q,
            warm_up_s=warm_up_s,
            interrupted=interrupted,
            xlsx_path=xlsx_path,
            jsonl_path=jsonl_path,
            xlsx_error=xlsx_error,
        )
        echo(format_summary(summary))
    return summary


__all__ = [
    "BatchInputError",
    "BatchSummary",
    "InputQuestion",
    "QuestionTable",
    "answer_one",
    "default_output",
    "format_summary",
    "load_stored",
    "output_paths",
    "read_questions",
    "run_batch",
    "write_jsonl",
    "write_xlsx",
]
