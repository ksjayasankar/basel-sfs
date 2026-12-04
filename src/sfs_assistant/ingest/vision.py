"""Apertus reads image pages (PRD 7.2).

A kept PDF page goes to Apertus vision when its extracted text is shorter than
`ingest.vision_min_chars`, or when its file matches a `vision_always` pattern in `sources.yaml`.
Each page image is transcribed to Markdown once and cached under `data/work/vision/<image_sha256>.json`.

This module only transcribes and caches. The index builder merges the transcription into the page
record (`text`, `text_native`, `text_source`) and decides the language of transcribed pages.
"""

from __future__ import annotations

import fnmatch
import json
import logging
import os
import re
import statistics
import tempfile
import time
from collections.abc import Iterator, Sequence
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel

from sfs_assistant.config import Settings, SourcesConfig, load_sources
from sfs_assistant.ingest.parse import PARSED_DIR, ParsedFile, ParsedPage, load_manifest
from sfs_assistant.llm import ApertusClient, GatewayError, LLMResult, image_part, text_part

logger = logging.getLogger(__name__)

SCHEMA_VERSION = 1
VISION_DIR = "vision"
REPORT_FILE = "vision_report.json"

# Bump whenever the prompt or the way the reply is post-processed changes: cached results made with
# another prompt version are redone.
PROMPT_VERSION = "vision-v2"

# The model is asked to reply with exactly this when a page has no readable text, because models are
# unreliable at returning an empty reply. It is turned into an empty transcription.
EMPTY_PAGE_MARKER = "[no text on page]"

VISION_SYSTEM_PROMPT = f"""You transcribe one page of a technical document into Markdown.

Rules:
1. Write down only what is printed on the page. Add nothing: no explanations, no summaries, no guesses, no corrections, no text that is not visible.
2. Keep the reading order of the page. Use Markdown headings only for text that is a heading on the page.
3. Transcribe every table as a Markdown table. Keep every row and every column, in the order of the page, including the header rows. Keep empty cells empty. Copy numbers, units, symbols and codes exactly as printed, including the decimal separator. If a cell holds only a symbol such as a dot, tick or cross, write that symbol in the cell.
4. Keep footnotes and their markers (for example *, 1), a)) exactly as printed, with the table or text they belong to.
5. Do not draw or describe pictures. Never write Markdown image links or placeholders for images.
6. For each technical drawing or diagram, write its caption or the name printed above it, then a line "Drawing:" followed by a list of every label, dimension and unit printed on it, one per line, exactly as printed.
7. Ignore photos and decorative images that contain no text.
8. If the page has no readable text at all (for example a blank page or a page with only a photo), reply with exactly: {EMPTY_PAGE_MARKER}
9. Reply with the Markdown only, with no code fence and no comments of your own."""

VISION_USER_PROMPT = "Transcribe this page."


# --------------------------------------------------------------------------- parsed input


def kept_pages(file: ParsedFile) -> list[ParsedPage]:
    """Kept pages of a parsed file in citation order (page, then XLSX part)."""
    return sorted((page for page in file.pages if page.kept), key=lambda page: (page.page, page.part))


def iter_parsed_files(work_dir: Path) -> Iterator[ParsedFile]:
    """Yield every file the manifest lists as parsed, in manifest order.

    Unlike `parse.iter_parsed`, a record that cannot be read (for example while the parser is still
    writing) is skipped with a warning instead of ending the iteration; the next run picks it up.
    A missing manifest yields nothing.
    """
    try:
        entries = load_manifest(work_dir)
    except FileNotFoundError:
        return
    for entry in entries:
        if entry.status != "parsed":
            continue
        path = work_dir / PARSED_DIR / f"{entry.sha256}.json"
        try:
            yield ParsedFile.model_validate_json(path.read_bytes())
        except (OSError, ValueError) as error:
            logger.warning("skipping unreadable parsed file %s: %s", path.name, error)


def matches_any(rel_path: str, patterns: Sequence[str] | None) -> bool:
    """True if `patterns` is None or the relative path matches one of the glob patterns (case-insensitive)."""
    if patterns is None:
        return True
    path = rel_path.replace("\\", "/").lower()
    return any(fnmatch.fnmatchcase(path, pattern.replace("\\", "/").lower()) for pattern in patterns)


def is_vision_always(file: ParsedFile, sources: SourcesConfig) -> bool:
    return file.vision_always or sources.vision_always_for(file.rel_path)


def page_needs_vision(file: ParsedFile, page: ParsedPage, settings: Settings, sources: SourcesConfig) -> bool:
    """PRD 7.2 selection rule for one page.

    A page whose extracted text is garbled (broken font encoding) counts as a page without text.
    """
    if file.file_type.lower() != "pdf" or not page.kept or not page.image or not page.image_sha256:
        return False
    return page.n_chars < settings.ingest.vision_min_chars or page.garbled or is_vision_always(file, sources)


# --------------------------------------------------------------------------- records


class VisionRecord(BaseModel):
    """One cached transcription, stored as `data/work/vision/<image_sha256>.json`."""

    schema_version: int = SCHEMA_VERSION
    image_sha256: str
    source_sha256: str
    rel_path: str
    page: int
    model: str
    prompt_version: str
    text: str
    truncated: bool
    latency_s: float
    prompt_tokens: int
    completion_tokens: int


class VisionTask(BaseModel):
    """One page image to transcribe."""

    source_sha256: str
    rel_path: str
    page: int
    image: str  # relative to the work directory
    image_sha256: str
    reason: Literal["low_text", "garbled", "vision_always"]
    n_chars: int


class VisionFailure(BaseModel):
    rel_path: str
    page: int
    image_sha256: str
    error: str


class VisionReport(BaseModel):
    model: str
    prompt_version: str
    pages_selected: int
    cached: int
    transcribed: int
    failed: int
    truncated: int
    rate_limited: int
    retried_calls: int
    total_seconds: float
    median_seconds_per_page: float | None
    prompt_tokens: int
    completion_tokens: int
    total_tokens: int
    failures: list[VisionFailure]
    truncated_pages: list[str]


def vision_path(work_dir: Path, image_sha256: str) -> Path:
    return work_dir / VISION_DIR / f"{image_sha256}.json"


def load_vision(work_dir: Path, image_sha256: str) -> VisionRecord | None:
    """Return the cached transcription for an image, or None if there is none (or it is unreadable)."""
    path = vision_path(work_dir, image_sha256)
    if not path.is_file():
        return None
    try:
        return VisionRecord.model_validate_json(path.read_bytes())
    except (OSError, ValueError) as error:
        logger.warning("ignoring unreadable vision record %s: %s", path.name, error)
        return None


def write_json_atomic(path: Path, data: Any) -> None:
    """Write JSON through a temporary file and a rename, so a crash never leaves a half-written cache entry."""
    path.parent.mkdir(parents=True, exist_ok=True)
    handle, temp_name = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    try:
        with os.fdopen(handle, "w", encoding="utf-8") as stream:
            json.dump(data, stream, ensure_ascii=False, indent=1)
        os.replace(temp_name, path)
    except BaseException:
        Path(temp_name).unlink(missing_ok=True)
        raise


# --------------------------------------------------------------------------- selection


def select_vision_pages(
    work_dir: Path,
    settings: Settings,
    sources: SourcesConfig | None = None,
    *,
    only: Sequence[str] | None = None,
) -> list[VisionTask]:
    """Every page that needs a transcription, one task per distinct page image.

    Identical images (the same blank page in many files) are transcribed once, because the cache is
    keyed by image hash.
    """
    sources = sources if sources is not None else load_sources()
    tasks: dict[str, VisionTask] = {}
    for file in iter_parsed_files(work_dir):
        if not matches_any(file.rel_path, only):
            continue
        always = is_vision_always(file, sources)
        for page in kept_pages(file):
            if not page_needs_vision(file, page, settings, sources):
                continue
            assert page.image is not None and page.image_sha256 is not None  # checked by page_needs_vision
            if page.image_sha256 in tasks:
                continue
            tasks[page.image_sha256] = VisionTask(
                source_sha256=file.sha256,
                rel_path=file.rel_path,
                page=page.page,
                image=page.image,
                image_sha256=page.image_sha256,
                reason="vision_always" if always else ("garbled" if page.garbled else "low_text"),
                n_chars=page.n_chars,
            )
    return list(tasks.values())


# --------------------------------------------------------------------------- transcription


_IMAGE_LINK = re.compile(r"!\[[^\]]*\]\([^)]*\)")


def cut_repetition(text: str, min_chars: int) -> tuple[str, bool]:
    """Cut a transcription where the model starts repeating itself.

    Models sometimes loop and write a block of the page a second time. If a run of paragraphs of at
    least `min_chars` characters appears verbatim earlier in the text, everything from the start of
    the repeat is dropped. Returns (text, cut).
    """
    paragraphs = [block.strip() for block in re.split(r"\n\s*\n", text)]
    for later in range(1, len(paragraphs)):
        for earlier in range(later):
            length = 0
            run = 0
            while (
                later + run < len(paragraphs)
                and earlier + run < later
                and paragraphs[earlier + run] == paragraphs[later + run]
            ):
                length += len(paragraphs[later + run])
                run += 1
            if run and length >= min_chars:
                return "\n\n".join(paragraphs[:later]).strip(), True
    return text, False


def clean_transcription(reply: str, repeat_min_chars: int | None = None, char_run_max: int | None = None) -> str:
    """Strip a code fence and image links from the reply, cut a repetition loop, and map the empty-page marker to ''."""
    text = reply.strip()
    if text.startswith("```"):
        lines = text.splitlines()
        lines = lines[1:]
        if lines and lines[-1].strip().startswith("```"):
            lines = lines[:-1]
        text = "\n".join(lines).strip()
    # The model sometimes writes image links with invented targets despite the prompt; they carry no page content.
    text = _IMAGE_LINK.sub("", text)
    text = re.sub(r"\n{3,}", "\n\n", text).strip()
    if char_run_max is not None:
        # A looping model can draw a line of thousands of identical symbols; keep a short run of it.
        text = re.sub(rf"([^\w\s])\1{{{char_run_max},}}", lambda match: match.group(1) * 3, text)
    if repeat_min_chars is not None:
        text, _ = cut_repetition(text, repeat_min_chars)
    if text.replace(EMPTY_PAGE_MARKER, "").strip() == "":
        return ""
    return text


def _messages(image_file: Path) -> list[dict[str, Any]]:
    return [
        {"role": "system", "content": VISION_SYSTEM_PROMPT},
        {"role": "user", "content": [image_part(image_file), text_part(VISION_USER_PROMPT)]},
    ]


class _Outcome(BaseModel):
    record: VisionRecord
    calls: int
    retried: bool


def transcribe_task(task: VisionTask, work_dir: Path, settings: Settings, client: ApertusClient) -> _Outcome:
    """Transcribe one page image. If the reply is cut off, retry once with the higher output limit."""
    ingest = settings.ingest
    model = settings.vision_model()
    messages = _messages(work_dir / task.image)

    results: list[LLMResult] = []
    try:
        for max_tokens in (ingest.vision_max_tokens, ingest.vision_retry_max_tokens):
            result = client.chat(messages, max_tokens=max_tokens, model=model, timeout_s=ingest.vision_timeout_s)
            results.append(result)
            if result.finish_reason != "length":
                break
    except GatewayError as error:
        # A server error that persists through the client's retries has so far meant a page on which the
        # model loops until the gateway gives up. One more try with a low limit gives a truncated text.
        if error.status_code is None or error.status_code < 500:
            raise
        logger.info("vision server error for %s p.%d; trying the fallback output limit", task.rel_path, task.page)
        results.append(
            client.chat(messages, max_tokens=ingest.vision_fallback_max_tokens, model=model, timeout_s=ingest.vision_timeout_s)
        )
        # If the first, longer call had already returned (cut off) before the retry failed, keep the longer text.
        results.sort(key=lambda r: (r.finish_reason != "length", r.completion_tokens or 0))
    final = results[-1]
    record = VisionRecord(
        image_sha256=task.image_sha256,
        source_sha256=task.source_sha256,
        rel_path=task.rel_path,
        page=task.page,
        model=model,
        prompt_version=PROMPT_VERSION,
        text=clean_transcription(final.text, ingest.vision_repeat_min_chars, ingest.vision_char_run_max),
        truncated=final.finish_reason == "length",
        latency_s=round(sum(r.latency_s for r in results), 3),
        prompt_tokens=sum(r.prompt_tokens or 0 for r in results),
        completion_tokens=sum(r.completion_tokens or 0 for r in results),
    )
    return _Outcome(record=record, calls=len(results), retried=any(r.attempts > 1 for r in results))


def _cache_valid(record: VisionRecord | None, model: str) -> bool:
    return record is not None and record.model == model and record.prompt_version == PROMPT_VERSION


def run_vision(
    work_dir: Path,
    settings: Settings,
    client: ApertusClient | None = None,
    *,
    sources: SourcesConfig | None = None,
    only: Sequence[str] | None = None,
    force: bool = False,
) -> VisionReport:
    """Transcribe every selected page that has no valid cached result. Resumable; one failure never stops the run.

    `only` limits the run to files whose `rel_path` matches one of the glob patterns. `force` redoes
    cached pages. The report is also written to `<work_dir>/vision_report.json`.
    """
    started = time.perf_counter()
    sources = sources if sources is not None else load_sources()
    model = settings.vision_model()
    tasks = select_vision_pages(work_dir, settings, sources, only=only)

    todo: list[VisionTask] = []
    cached = 0
    for task in tasks:
        if not force and _cache_valid(load_vision(work_dir, task.image_sha256), model):
            cached += 1
        else:
            todo.append(task)

    records: list[VisionRecord] = []
    failures: list[VisionFailure] = []
    rate_limited = 0
    retried_calls = 0
    if todo:
        client = client if client is not None else ApertusClient(settings)
        with ThreadPoolExecutor(max_workers=settings.ingest.vision_workers) as pool:
            futures = {pool.submit(transcribe_task, task, work_dir, settings, client): task for task in todo}
            for done, future in enumerate(as_completed(futures), start=1):
                task = futures[future]
                try:
                    outcome = future.result()
                    write_json_atomic(vision_path(work_dir, task.image_sha256), outcome.record.model_dump(mode="json"))
                except Exception as error:  # one page must never stop the run
                    if isinstance(error, GatewayError) and error.status_code == 429:
                        rate_limited += 1
                    failures.append(
                        VisionFailure(
                            rel_path=task.rel_path,
                            page=task.page,
                            image_sha256=task.image_sha256,
                            error=f"{type(error).__name__}: {error}",
                        )
                    )
                    logger.warning("vision failed for %s p.%d: %s", task.rel_path, task.page, type(error).__name__)
                    continue
                records.append(outcome.record)
                retried_calls += int(outcome.retried)
                logger.info("vision %d/%d: %s p.%d (%.1fs)", done, len(todo), task.rel_path, task.page, outcome.record.latency_s)

    prompt_tokens = sum(r.prompt_tokens for r in records)
    completion_tokens = sum(r.completion_tokens for r in records)
    truncated = [r for r in records if r.truncated]
    report = VisionReport(
        model=model,
        prompt_version=PROMPT_VERSION,
        pages_selected=len(tasks),
        cached=cached,
        transcribed=len(records),
        failed=len(failures),
        truncated=len(truncated),
        rate_limited=rate_limited,
        retried_calls=retried_calls,
        total_seconds=round(time.perf_counter() - started, 2),
        median_seconds_per_page=round(statistics.median(r.latency_s for r in records), 2) if records else None,
        prompt_tokens=prompt_tokens,
        completion_tokens=completion_tokens,
        total_tokens=prompt_tokens + completion_tokens,
        failures=failures,
        truncated_pages=[f"{r.rel_path} p.{r.page}" for r in truncated],
    )
    write_json_atomic(work_dir / REPORT_FILE, report.model_dump(mode="json"))
    return report


__all__ = [
    "PROMPT_VERSION",
    "VisionRecord",
    "VisionReport",
    "VisionTask",
    "iter_parsed_files",
    "load_vision",
    "page_needs_vision",
    "run_vision",
    "select_vision_pages",
]
