"""Table lookup check (`sfs eval --set lookup`): can the assistant read one row of a product table?

Questions are made at run time from the article numbers in the index; nothing is stored in the
repository. They are scored in code by exact match, with no judge.

Which numbers are used. An article number is eligible when the registry holds exactly one entry for
it (one product, one size), the entry has a size and a page row, the page belongs to a document of a
type in `eval.lookup_doc_types`, and no other number has the same code with size. Numbers are drawn
in a seeded order (a hash of seed and number, so a number keeps its place when other numbers come or
go), at most `eval.lookup_max_per_product` per product, taking one number of each product per round.

Two question shapes, each in every language of `eval.lookup_questions`, in equal shares:

- product_of_number: "which product is article number N?", expected the code with its size as the
  registry displays it (e.g. 'AB-6,1×300');
- number_of_product: "what is the article number of CODE×SIZE?", expected the number.

The shape and language of a number come from the same hash, so a number keeps its question across
runs and two runs can be compared question by question.

Scoring (`score_answer`):

- A code counts as stated when a span of the answer, read as a product code (`normalize_code`),
  equals it and the span is a whole token: not glued to a further code part ('AB-6,1×300-B' does not
  state 'AB-6,1×300'). Spaces and the usual connectors inside the code are allowed ('AB-6.1 x 300').
- A number counts as stated when it appears as a whole 6 to 8 digit run (`find_article_numbers`);
  digit groups split by a space or an apostrophe ('2 156 413') are joined first.
- Neighbours: the other article numbers on the same page (the same table) and the other numbers of
  the same product, with their codes.
- correct: the expected value is stated and no neighbour value of the same kind is stated.
- correct_or_apart (product_of_number only; equal to correct for the other shape): correct, or the
  code and size stated apart: the base code is stated as a whole code ('TI-T25-6,3'), the size as a
  whole number ('200', also '200 mm'), and no neighbour code or neighbour number is stated. Sizes
  that are not a plain number ('35B', '70-90') have no apart form.
- wrong_row: a neighbour value is stated (whether or not the expected one is too).
- citation_hit: a citation names the registry's page for the number.

Questions run `eval.lookup_workers` at a time: this check measures accuracy, so its timings are not
response-time measurements.
"""

from __future__ import annotations

import hashlib
import json
import math
import re
import threading
import time
from collections import Counter
from collections.abc import Callable, Sequence
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any

from pydantic import BaseModel

from sfs_assistant.answer.schema import AnswerResult
from sfs_assistant.config import LookupShape, Settings, base_dir
from sfs_assistant.eval.report import NA, _fmt_rate, _fmt_s, _md_escape, _md_table, _table, median, percentile, rate
from sfs_assistant.eval.run_eval import (
    AnsweredQuestion,
    AnswerFn,
    Echo,
    EvalRun,
    _write_json,
    _write_jsonl,
    git_state,
    make_run_dir,
)
from sfs_assistant.retrieval.entities import find_article_numbers
from sfs_assistant.retrieval.normalize import normalize_code

if TYPE_CHECKING:
    from sfs_assistant.store import Index

LOOKUP_SET = "lookup"
SHAPES: tuple[LookupShape, ...] = ("product_of_number", "number_of_product")
TIMING_NOTE = "questions ran {workers} at a time: these timings are not response-time measurements"


# --------------------------------------------------------------------------- questions


@dataclass(frozen=True)
class LookupEntry:
    number: str
    product_key: str
    size: str | None
    display: str  # code with size as the registry displays it
    doc_id: int
    page: int


class LookupQuestion(BaseModel):
    id: str
    shape: LookupShape
    language: str  # language of the wording
    question: str
    expected: str  # the display (product_of_number) or the number (number_of_product)
    number: str
    display: str
    product_key: str
    size: str | None = None  # the registry's size (variant), e.g. '300'
    doc_id: int
    page: int
    title: str
    neighbour_numbers: list[str]
    neighbour_displays: list[str]


class LookupSample(BaseModel):
    seed: int
    requested: int
    eligible: int  # eligible article numbers
    eligible_products: int
    skipped: dict[str, int]  # article numbers left out, by reason
    questions: int


def _hash(seed: int, text: str) -> int:
    return int.from_bytes(hashlib.sha256(f"{seed}:{text}".encode()).digest()[:8], "big")


def _entries(index: Index) -> list[LookupEntry]:
    """Every registry entry with a page row: one per (number, product) pair."""
    entries: list[LookupEntry] = []
    for number in sorted(index.article_numbers):
        for info in index.number_info(number):
            if info.row is None:
                continue
            page = index.pages[info.row]
            entries.append(LookupEntry(number, info.product_key, info.variant, info.display, page.doc_id, page.page))
    return entries


def eligible_entries(index: Index, doc_types: Sequence[str]) -> tuple[list[LookupEntry], Counter[str]]:
    """The article numbers a question may be made from (module docstring), and why others were left out."""
    skipped: Counter[str] = Counter()
    entries = _entries(index)
    by_code = Counter(normalize_code(entry.display) for entry in entries)
    eligible: list[LookupEntry] = []
    for number in sorted(index.article_numbers):
        infos = index.number_info(number)
        if len(infos) != 1:
            skipped["several products"] += 1
            continue
        info = infos[0]
        if not info.variant:
            skipped["no size"] += 1
            continue
        if info.row is None:
            skipped["no page row"] += 1
            continue
        page = index.pages[info.row]
        if index.docs[page.doc_id].doc_type not in doc_types:
            skipped["document type"] += 1
            continue
        if by_code[normalize_code(info.display)] != 1:
            skipped["code with size not unique"] += 1
            continue
        if normalize_code(info.display) not in code_spans(info.display):
            skipped["code not readable as one token"] += 1
            continue
        eligible.append(LookupEntry(number, info.product_key, info.variant, info.display, page.doc_id, page.page))
    return eligible, skipped


def _neighbours(entry: LookupEntry, entries: Sequence[LookupEntry]) -> tuple[list[str], list[str]]:
    own_code = normalize_code(entry.display)
    numbers: list[str] = []
    displays: list[str] = []
    for other in entries:
        same_table = (other.doc_id, other.page) == (entry.doc_id, entry.page)
        if other.number == entry.number or not (same_table or other.product_key == entry.product_key):
            continue
        if other.number not in numbers:
            numbers.append(other.number)
        if normalize_code(other.display) != own_code and other.display not in displays:
            displays.append(other.display)
    return numbers, displays


def make_questions(index: Index, settings: Settings) -> tuple[list[LookupQuestion], LookupSample]:
    """Draw `eval.lookup_count` questions (module docstring); same seed and index give the same questions."""
    cfg = settings.eval
    eligible, skipped = eligible_entries(index, cfg.lookup_doc_types)
    languages = list(cfg.lookup_questions["product_of_number"])
    cells = [(shape, language) for shape in SHAPES for language in languages]
    quota = math.ceil(cfg.lookup_count / len(cells))

    by_product: dict[str, list[LookupEntry]] = {}
    for entry in sorted(eligible, key=lambda e: _hash(cfg.lookup_seed, e.number)):
        by_product.setdefault(entry.product_key, []).append(entry)
    products = sorted(by_product, key=lambda key: _hash(cfg.lookup_seed, key))

    chosen: list[tuple[LookupEntry, LookupShape, str]] = []
    filled: Counter[tuple[str, str]] = Counter()
    for round_ in range(cfg.lookup_max_per_product):
        for product in products:
            if len(chosen) >= cfg.lookup_count:
                break
            if round_ >= len(by_product[product]):
                continue
            entry = by_product[product][round_]
            start = _hash(cfg.lookup_seed, f"cell:{entry.number}") % len(cells)
            # The number's own cell, or the next one with room, so every cell gets its share.
            for step in range(len(cells)):
                shape, language = cells[(start + step) % len(cells)]
                if filled[(shape, language)] < quota:
                    filled[(shape, language)] += 1
                    chosen.append((entry, shape, language))
                    break

    entries = _entries(index)
    questions: list[LookupQuestion] = []
    for entry, shape, language in chosen:
        numbers, displays = _neighbours(entry, entries)
        wording = cfg.lookup_questions[shape][language]
        text = wording.format(number=entry.number, code=entry.display)
        questions.append(
            LookupQuestion(
                id=f"L-{entry.number}-{shape}-{language}",
                shape=shape,
                language=language,
                question=text,
                expected=entry.display if shape == "product_of_number" else entry.number,
                number=entry.number,
                display=entry.display,
                product_key=entry.product_key,
                size=entry.size,
                doc_id=entry.doc_id,
                page=entry.page,
                title=index.docs[entry.doc_id].title,
                neighbour_numbers=numbers,
                neighbour_displays=displays,
            )
        )
    sample = LookupSample(
        seed=cfg.lookup_seed,
        requested=cfg.lookup_count,
        eligible=len(eligible),
        eligible_products=len(by_product),
        skipped=dict(skipped),
        questions=len(questions),
    )
    return questions, sample


# --------------------------------------------------------------------------- reading answers

_ATOM = re.compile(r"[^\W_]+")
# Between two atoms of one code: up to three spaces or connectors, or a decimal separator between digits.
_CONNECTORS = re.compile(r"[ \t  /×*∗\-‐‑‒–—−]{1,3}")
_DECIMAL = re.compile(r"[,._]")
# Directly glued to a code (no space): a connector and a short or numeric atom continue the code.
_GLUED_AFTER = re.compile(r"[/×*∗\-‐‑‒–—−.,_]([^\W_]+)")
_GLUED_BEFORE = re.compile(r"([^\W_]+)[/×*∗\-‐‑‒–—−.,_]$")
_MAX_ATOMS = 10
_DIGIT_GROUP_GAP = re.compile(r"(?<=\d)[   '’](?=\d{3}(?!\d))")


def _continues(atom: str) -> bool:
    return len(atom) <= 3 or any(ch.isdigit() for ch in atom)


def code_spans(text: str) -> set[str]:
    """Match keys (`normalize_code`) of every whole-token code span in the text (module docstring)."""
    atoms = list(_ATOM.finditer(text))
    keys: set[str] = set()
    for i, first in enumerate(atoms):
        before = _GLUED_BEFORE.search(text[: first.start()])
        if before is not None and before.end() == first.start() and _continues(before.group(1)):
            continue
        for j in range(i, min(len(atoms), i + _MAX_ATOMS)):
            if j > i:
                gap = text[atoms[j - 1].end() : atoms[j].start()]
                joined = _CONNECTORS.fullmatch(gap) or (
                    _DECIMAL.fullmatch(gap) and atoms[j - 1].group()[-1].isdigit() and atoms[j].group()[0].isdigit()
                )
                if not joined:
                    break
            end = atoms[j].end()
            after = _GLUED_AFTER.match(text, end)
            if after is not None and _continues(after.group(1)):
                continue
            keys.add(normalize_code(text[first.start() : end]))
    keys.discard("")
    return keys


def numbers_in(text: str, known: Sequence[str] | frozenset[str]) -> list[str]:
    """Known article numbers stated in the text, also when written in digit groups ('2 156 413')."""
    found = find_article_numbers(text, known)
    for number in find_article_numbers(_DIGIT_GROUP_GAP.sub("", text), known):
        if number not in found:
            found.append(number)
    return found


_PLAIN_SIZE = re.compile(r"\d+(?:\.\d+)?")


def size_stated(size: str, text: str) -> bool:
    """The size as a whole number in the text; a decimal point may be written as a comma ('12,5')."""
    whole, _, decimals = size.partition(".")
    number = re.escape(whole) + (rf"[.,]{re.escape(decimals)}" if decimals else "")
    return re.search(rf"(?<![\d.,]){number}(?![\d]|[.,]\d)", text) is not None


def stated_apart(question: LookupQuestion, answer: str) -> bool:
    """Base code and size stated apart, and no neighbour code or number stated (module docstring)."""
    if question.shape != "product_of_number" or not question.size or not _PLAIN_SIZE.fullmatch(question.size):
        return False
    spans = code_spans(answer)
    if question.product_key not in spans or not size_stated(question.size, answer):
        return False
    if any(normalize_code(d) in spans for d in question.neighbour_displays):
        return False
    return not numbers_in(answer, frozenset(question.neighbour_numbers))


class LookupScore(BaseModel):
    expected_stated: bool
    neighbours_stated: list[str]
    correct: bool
    correct_or_apart: bool  # correct, or code and size stated apart (product_of_number only)
    wrong_row: bool


def score_answer(question: LookupQuestion, answer: str) -> LookupScore:
    if question.shape == "product_of_number":
        spans = code_spans(answer)
        stated = normalize_code(question.display) in spans
        others = [d for d in question.neighbour_displays if normalize_code(d) in spans]
    else:
        known = frozenset([question.number, *question.neighbour_numbers])
        found = numbers_in(answer, known)
        stated = question.number in found
        others = [n for n in found if n != question.number]
    correct = stated and not others
    return LookupScore(expected_stated=stated, neighbours_stated=others, correct=correct,
                       correct_or_apart=correct or stated_apart(question, answer), wrong_row=bool(others))  # fmt: skip


def score_question(question: LookupQuestion, answered: AnsweredQuestion) -> dict[str, Any]:
    """One metrics row. A failed call is wrong, never a gap."""
    result = answered.result
    failed = answered.error is not None or result is None
    score = score_answer(question, result.answer if result is not None else "")
    cited = [(c.doc_id, c.page) for c in result.citations] if result is not None else []
    in_context = [(p.doc_id, p.page) for p in result.retrieved] if result is not None else []
    target = (question.doc_id, question.page)
    return {
        "id": question.id,
        "shape": question.shape,
        "language": question.language,
        "answer_language": result.language if result is not None else None,
        "number": question.number,
        "display": question.display,
        "expected": question.expected,
        "status": result.status if result is not None else None,
        "error": answered.error,
        "correct": score.correct and not failed,
        "correct_or_apart": score.correct_or_apart and not failed,
        "expected_stated": score.expected_stated,
        "wrong_row": score.wrong_row,
        "neighbours_stated": score.neighbours_stated,
        "registry_page": {"doc_id": question.doc_id, "page": question.page, "title": question.title},
        "cited": [{"doc_id": d, "page": p} for d, p in cited],
        "citation_hit": target in cited,
        "page_in_context": target in in_context,
        "seconds": answered.response_time_s,
        "timings": dict(result.timings) if result is not None else {},
        "completion_tokens": result.completion_tokens if result is not None else None,
    }


# --------------------------------------------------------------------------- summary


def _share(rows: Sequence[dict[str, Any]], key: str) -> dict[str, Any]:
    return rate(sum(1 for row in rows if row[key]), len(rows))


def summarize_lookup(rows: Sequence[dict[str, Any]], *, percentile_q: float, workers: int) -> dict[str, Any]:
    timed = [row for row in rows if not row["error"]]
    times = [float(row["seconds"]) for row in timed]
    stages: dict[str, list[float]] = {}
    for row in timed:
        for stage, seconds in row["timings"].items():
            stages.setdefault(stage, []).append(float(seconds))
    tokens = [float(row["completion_tokens"]) for row in timed if row["completion_tokens"] is not None]
    languages = sorted({row["language"] for row in rows})
    return {
        "kind": LOOKUP_SET,
        "questions": len(rows),
        "errors": sum(1 for row in rows if row["error"]),
        "accuracy": _share(rows, "correct"),
        "by_shape": {shape: _share([r for r in rows if r["shape"] == shape], "correct") for shape in SHAPES},
        "by_language": {lang: _share([r for r in rows if r["language"] == lang], "correct") for lang in languages},
        "accuracy_or_apart": _share(rows, "correct_or_apart"),
        "by_shape_or_apart": {s: _share([r for r in rows if r["shape"] == s], "correct_or_apart") for s in SHAPES},
        "by_language_or_apart": {
            lang: _share([r for r in rows if r["language"] == lang], "correct_or_apart") for lang in languages
        },
        "wrong_row": _share(rows, "wrong_row"),
        "expected_stated": _share(rows, "expected_stated"),
        "citation_hit": _share(rows, "citation_hit"),
        "page_in_context": _share(rows, "page_in_context"),
        "statuses": dict(Counter(str(row["status"] or "ERROR") for row in rows)),
        "time": {
            "note": TIMING_NOTE.format(workers=workers),
            "n": len(times),
            "median_s": median(times),
            "percentile": percentile_q,
            "percentile_s": percentile(times, percentile_q),
            "stage_medians_s": {stage: median(values) for stage, values in stages.items()},
        },
        "completion_tokens_median": median(tokens),
    }


def metric_lines(summary: dict[str, Any]) -> list[tuple[str, str]]:
    tm = summary["time"]
    lines = [
        ("Questions", f"{summary['questions']} ({summary['errors']} errors)"),
        ("Correct (exact match, no neighbour row)", _fmt_rate(summary["accuracy"])),
    ]
    lines += [(f"  {shape}", _fmt_rate(value)) for shape, value in summary["by_shape"].items()]
    lines += [(f"  language {lang}", _fmt_rate(value)) for lang, value in summary["by_language"].items()]
    if "accuracy_or_apart" in summary:  # runs saved before this count have only the strict one
        lines.append(("Correct, or code and size stated apart", _fmt_rate(summary["accuracy_or_apart"])))
        lines += [(f"  {shape}", _fmt_rate(value)) for shape, value in summary["by_shape_or_apart"].items()]
        lines += [(f"  language {lang}", _fmt_rate(v)) for lang, v in summary["by_language_or_apart"].items()]
    lines += [
        ("Expected value stated", _fmt_rate(summary["expected_stated"])),
        ("Wrong row (a neighbouring row stated)", _fmt_rate(summary["wrong_row"])),
        ("Citation names the registry page", _fmt_rate(summary["citation_hit"])),
        ("Registry page in context", _fmt_rate(summary["page_in_context"])),
        ("Statuses", ", ".join(f"{k} {v}" for k, v in sorted(summary["statuses"].items()))),
        ("Seconds per question", f"median {_fmt_s(tm['median_s'])}, p{tm['percentile']:g} {_fmt_s(tm['percentile_s'])} ({tm['note']})"),
        ("Stage medians", ", ".join(f"{k} {_fmt_s(v)}" for k, v in tm["stage_medians_s"].items()) or NA),
        ("Completion tokens", f"median {summary['completion_tokens_median']:.0f}" if summary["completion_tokens_median"] is not None else NA),
    ]
    return lines


def format_lookup_console(summary: dict[str, Any], rows: Sequence[dict[str, Any]]) -> str:
    table = _table(["metric", "result"], [list(line) for line in metric_lines(summary)])
    body = [
        [row["id"], row["status"] or "ERROR", "yes" if row["correct"] else ("apart" if row.get("correct_or_apart") else "NO"),
         "yes" if row["wrong_row"] else "-",
         "yes" if row["citation_hit"] else "-", f"{row['seconds']:.1f}"]
        for row in rows
    ]  # fmt: skip
    return table + "\n\n" + _table(["id", "status", "correct", "wrong row", "cited page", "seconds"], body)


def write_lookup_md(path: Path, summary: dict[str, Any], rows: Sequence[dict[str, Any]], answers: dict[str, str]) -> None:
    parts = [f"# Lookup run {summary.get('run', '')}", "", _md_table(["metric", "result"], [list(m) for m in metric_lines(summary)]), ""]
    parts += ["## Questions", ""]
    body = [
        [row["id"], row["expected"], row["status"] or "ERROR", "yes" if row["correct"] else "NO",
         ", ".join(row["neighbours_stated"]) or "-", "yes" if row["citation_hit"] else "-",
         _md_escape((answers.get(row["id"]) or row["error"] or "").replace("\n", " ")[:300])]
        for row in rows
    ]  # fmt: skip
    parts.append(_md_table(["id", "expected", "status", "correct", "neighbours stated", "cited page", "answer"], body))
    path.write_text("\n".join(parts) + "\n", encoding="utf-8")


# --------------------------------------------------------------------------- run


def _answer(question: LookupQuestion, answer_fn: AnswerFn) -> AnsweredQuestion:
    started = time.perf_counter()
    try:
        result = answer_fn(question.question)
        elapsed = time.perf_counter() - started
        if not isinstance(result, AnswerResult):
            result = AnswerResult.model_validate(result)
    except Exception as error:  # noqa: BLE001 - one failed question never stops the run
        return AnsweredQuestion(
            id=question.id, response_time_s=time.perf_counter() - started, error=f"{type(error).__name__}: {error}"
        )
    return AnsweredQuestion(id=question.id, response_time_s=elapsed, error=result.error, result=result)


def index_state(index: Index) -> dict[str, Any]:
    """Which index the questions came from: path, size and the database's modification time."""
    db = Path(index.index_dir) / "sfs.db"
    modified = datetime.fromtimestamp(db.stat().st_mtime).isoformat(timespec="seconds") if db.is_file() else None
    return {"path": str(index.index_dir), "documents": len(index.docs), "pages": len(index.pages),
            "article_numbers": len(index.article_numbers), "db_modified": modified}  # fmt: skip


def run_lookup(
    *,
    index: Index,
    answer_fn: AnswerFn,
    settings: Settings,
    flags: str | None,
    out_root: Path,
    warm_up: Callable[[], None] | None = None,
    echo: Echo = print,
) -> EvalRun:
    """Make the questions, answer them `eval.lookup_workers` at a time, score and save the run."""
    workers = settings.eval.lookup_workers
    questions, sample = make_questions(index, settings)
    run_dir = make_run_dir(out_root, LOOKUP_SET)
    config: dict[str, Any] = {
        "run": run_dir.name,
        "set": LOOKUP_SET,
        "set_kind": LOOKUP_SET,
        "set_file": None,
        "test_run": False,
        "flags": flags or "",
        "started_at": datetime.now().isoformat(timespec="seconds"),
        "git": git_state(base_dir()),
        "index": index_state(index),
        "sample": sample.model_dump(),
        "workers": workers,
        "settings": settings.effective_config(),
    }
    _write_json(run_dir / "config.json", config)
    _write_jsonl(run_dir / "questions.jsonl", [q.model_dump() for q in questions])
    echo(
        f"Run {run_dir.name}: {len(questions)} lookup questions from {sample.eligible} eligible article numbers "
        f"of {sample.eligible_products} products (seed {sample.seed}), flags: {flags or '(defaults)'}."
    )
    echo(f"Note: {TIMING_NOTE.format(workers=workers)}.")
    if warm_up is not None:
        started = time.perf_counter()
        warm_up()
        echo(f"Warm-up done in {time.perf_counter() - started:.2f} s.")

    answered: dict[str, AnsweredQuestion] = {}
    lock = threading.Lock()
    with (run_dir / "answers.jsonl").open("w", encoding="utf-8") as handle, ThreadPoolExecutor(max_workers=workers) as pool:
        futures = {pool.submit(_answer, q, answer_fn): q for q in questions}
        for done, future in enumerate(as_completed(futures), start=1):
            one = future.result()
            with lock:
                answered[one.id] = one
                handle.write(one.model_dump_json() + "\n")
                handle.flush()
            status = one.result.status if one.result is not None else "ERROR"
            echo(f"[{done}/{len(questions)}] {one.id}  {status}  {one.response_time_s:.2f} s")

    rows = [score_question(q, answered[q.id]) for q in questions]
    _write_jsonl(run_dir / "metrics.jsonl", rows)
    summary = summarize_lookup(rows, percentile_q=settings.eval.time_percentile, workers=workers)
    summary.update(run=run_dir.name, set=LOOKUP_SET, set_kind=LOOKUP_SET, flags=flags or "", git=config["git"],
                   index=config["index"], sample=config["sample"])  # fmt: skip
    _write_json(run_dir / "summary.json", summary)
    config["finished_at"] = datetime.now().isoformat(timespec="seconds")
    _write_json(run_dir / "config.json", config)
    answers = {key: one.result.answer for key, one in answered.items() if one.result is not None}
    write_lookup_md(run_dir / "summary.md", summary, rows, answers)
    echo(format_lookup_console(summary, rows))
    echo(f"Saved to {run_dir}")
    return EvalRun(run_dir=run_dir, summary=summary, rows=rows)


# --------------------------------------------------------------------------- comparing


def read_correct(run_dir: Path) -> dict[str, bool]:
    """Question id to correct, from a saved lookup run's metrics.jsonl."""
    path = run_dir / "metrics.jsonl"
    if not path.is_file():
        return {}
    rows = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
    return {row["id"]: bool(row["correct"]) for row in rows}


def paired_counts(a: dict[str, bool], b: dict[str, bool]) -> dict[str, int]:
    common = a.keys() & b.keys()
    return {
        "paired": len(common),
        "right_a_wrong_b": sum(1 for k in common if a[k] and not b[k]),
        "wrong_a_right_b": sum(1 for k in common if not a[k] and b[k]),
        "both_right": sum(1 for k in common if a[k] and b[k]),
        "both_wrong": sum(1 for k in common if not a[k] and not b[k]),
        "only_a": len(a.keys() - b.keys()),
        "only_b": len(b.keys() - a.keys()),
    }


def comparison_rows(summary: dict[str, Any]) -> dict[str, str]:
    """Rows of `sfs eval --compare` for a lookup run."""
    tm = summary["time"]
    index = summary.get("index") or {}
    values = {
        "questions": str(summary["questions"]),
        "errors": str(summary["errors"]),
        "lookup correct": _fmt_rate(summary["accuracy"]),
        "lookup correct or apart": _fmt_rate(summary["accuracy_or_apart"]) if "accuracy_or_apart" in summary else NA,
    }
    values |= {f"lookup {shape}": _fmt_rate(v) for shape, v in summary["by_shape"].items()}
    values |= {f"lookup {lang}": _fmt_rate(v) for lang, v in summary["by_language"].items()}
    values |= {
        "lookup wrong row": _fmt_rate(summary["wrong_row"]),
        "lookup cited page": _fmt_rate(summary["citation_hit"]),
        "lookup page in context": _fmt_rate(summary["page_in_context"]),
        "median time (parallel)": _fmt_s(tm["median_s"]),
        "index": f"{index.get('documents', NA)} docs, {index.get('db_modified', NA)}",
    }
    return values


def format_paired(names: Sequence[str], dirs: Sequence[Path]) -> str:
    """Paired counts of each run against the first one, by question id."""
    first = read_correct(dirs[0])
    body = []
    for name, run_dir in zip(names[1:], dirs[1:]):
        c = paired_counts(first, read_correct(run_dir))
        body.append([f"A={names[0]}  B={name}", str(c["paired"]), str(c["right_a_wrong_b"]), str(c["wrong_a_right_b"]),
                     str(c["both_right"]), str(c["both_wrong"]), f"{c['only_a']}/{c['only_b']}"])  # fmt: skip
    return "Paired lookup questions (same question id in both runs):\n" + _table(
        ["runs", "paired", "right A, wrong B", "wrong A, right B", "both right", "both wrong", "only A/only B"], body
    )


__all__ = [
    "LOOKUP_SET",
    "SHAPES",
    "LookupQuestion",
    "LookupSample",
    "LookupScore",
    "code_spans",
    "comparison_rows",
    "eligible_entries",
    "format_lookup_console",
    "format_paired",
    "make_questions",
    "numbers_in",
    "paired_counts",
    "read_correct",
    "run_lookup",
    "score_answer",
    "score_question",
    "summarize_lookup",
]
