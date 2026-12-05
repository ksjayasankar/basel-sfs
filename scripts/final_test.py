"""Run a question list through the assistant and write the hand-in file of the final test.

Usage (from the repository root, model server and Apertus endpoint set in .env):

    uv run python scripts/final_test.py final_test/SFS_final_questions_25.xlsx \
        --out results/SFS_final_answers_TEAM.json --team TEAM --repo https://github.com/OWNER/REPO

Every question is answered once, in the order of the file, by the same call the batch command
uses (`sfs_assistant.batch.answer_one`). Nothing is edited afterwards. On top of what
`sfs batch` writes, every answer gets the two timestamps the organisers ask for: `started_at`
(just before the question is sent) and `answered_at` (when the checked reply is complete),
and every source is given as the document's file name and the page (the organisers' answer
template), next to the citation text the assistant showed.
One warm-up call runs before the first question and is not counted, as in `sfs batch`.

Output: the JSON file named by --out, an Excel file of the same name next to it, and a
`.progress.jsonl` file that is written after every answer, so a stopped run loses nothing.

    uv run python scripts/final_test.py --from-run EARLIER.json --out results/SFS_final_answers_TEAM.json

writes the same files from the answers of an earlier run of this script. No question is asked
again; answers, times and timestamps are taken over as they are. Sources that the earlier
run stored as citation texts are resolved to file name and page through the index.
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from collections.abc import Mapping
from datetime import datetime
from pathlib import Path
from typing import Any

REQUIRED = ("id", "question", "answer", "started_at", "answered_at")
COLUMNS = ("id", "language", "question", "answer", "sources", "response_time_s", "started_at", "answered_at", "status", "confidence", "error")
SOURCE_RE = re.compile(r"^(?P<head>.*), p\. (?P<page>\d+)$")
ASSISTANT = "FixFinder: hybrid search, re-ranking, one Apertus v1.5 70B call per question, checks in code"
NOTE = (
    "Answers are unedited. started_at is taken just before a question is sent, answered_at when the checked reply is "
    "complete; response_time_s is the time of that one call. One warm-up call before the first question is not counted. "
    "Each source gives the document's file name, the page and the citation text the assistant showed."
)
FROM_RUN_NOTE = " This file was written from the answers of the run named above; no question was asked again."


def now() -> str:
    """Local time with its UTC offset, to the millisecond."""
    return datetime.now().astimezone().isoformat(timespec="milliseconds")


def code_version(root: Path) -> str:
    try:
        return subprocess.run(["git", "-C", str(root), "rev-parse", "--short", "HEAD"], capture_output=True, text=True, check=True).stdout.strip()
    except (OSError, subprocess.CalledProcessError):
        return "unknown"


def load_docs(settings: Any) -> Mapping[int, Any]:
    """The documents of the index by id (file name, title, version, languages)."""
    from sfs_assistant.store import Index

    return Index.open(settings.paths.index, settings).docs


def resolve_source(text: str, docs: Mapping[int, Any]) -> dict[str, Any]:
    """File name and page for a citation text: the one document of the index whose citation for that page reads the same."""
    from sfs_assistant.answer.cite import format_citation

    match = SOURCE_RE.match(text)
    if match is None:
        raise SystemExit(f"Source without a page: {text!r}")
    page = int(match["page"])
    names = sorted(
        {
            doc.file_name
            for doc in docs.values()
            if any(format_citation(doc.title, language, doc.version, page) == text for language in (None, *doc.languages))
        }
    )
    if len(names) != 1:
        raise SystemExit(f"Source {text!r} matches {len(names)} documents of the index: {names}")
    return {"document": names[0], "page": page, "citation": text}


def sources_of(result: Any, docs: Mapping[int, Any]) -> list[dict[str, Any]]:
    """The sources of one answer in the order the assistant gave them: file name, page, citation text."""
    by_text = {citation.text: citation for citation in result.citations}
    sources: list[dict[str, Any]] = []
    for text in result.sources:
        citation = by_text.get(text)
        if citation is None:  # not expected: every source text comes from a citation
            match = SOURCE_RE.match(text)
            sources.append({"document": match["head"] if match else text, "page": int(match["page"]) if match else None, "citation": text})
            continue
        doc = docs.get(citation.doc_id)
        sources.append({"document": doc.file_name if doc is not None else citation.title, "page": citation.page, "citation": text})
    return sources


def source_line(source: Any) -> str:
    return f"{source['document']}, p. {source['page']}" if isinstance(source, dict) else str(source)


def write_outputs(document: dict[str, Any], out: Path) -> None:
    """The hand-in JSON and the same rows as an Excel file next to it."""
    for entry in document["answers"]:
        missing = [name for name in REQUIRED if name not in entry]
        if missing:
            raise SystemExit(f"{entry.get('id')}: missing {missing}")
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(document, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    from openpyxl import Workbook

    book = Workbook()
    sheet = book.active
    sheet.title = "answers"
    sheet.append(list(COLUMNS))
    for entry in document["answers"]:
        row = [entry.get(name, "") for name in COLUMNS]
        row[COLUMNS.index("sources")] = "\n".join(source_line(source) for source in entry["sources"])
        sheet.append(row)
    book.save(out.with_suffix(".xlsx"))


def summary(answers: list[dict[str, Any]]) -> str:
    times = sorted(entry["response_time_s"] for entry in answers if "error" not in entry)
    statuses: dict[str, int] = {}
    for entry in answers:
        statuses[entry["status"]] = statuses.get(entry["status"], 0) + 1
    lines = [f"{len(answers)} answers; errors: {sum('error' in entry for entry in answers)}; status: {statuses}"]
    if times:
        middle = len(times) // 2
        median = times[middle] if len(times) % 2 else (times[middle - 1] + times[middle]) / 2
        lines.append(f"Response time: median {median:.2f} s, longest {times[-1]:.2f} s")
    return "\n".join(lines)


def header(team: str, repo: str, answers: list[dict[str, Any]], **fields: Any) -> dict[str, Any]:
    return {"team": team, "repo": repo, "set": "SFS final test", "assistant": ASSISTANT, **fields, "count": len(answers), "answers": answers}


def run(args: argparse.Namespace) -> dict[str, Any]:
    """Answer every question of the file once."""
    from sfs_assistant.batch import ERROR_COLUMN, answer_one, read_questions
    from sfs_assistant.cli import _load_pipeline
    from sfs_assistant.config import load_settings

    settings = load_settings()
    table = read_questions(args.questions, settings.batch)
    print(f"{len(table.questions)} questions from {args.questions.name}; question column: {table.question_column}; id column: {table.id_column}")
    pipeline = _load_pipeline(settings)
    pipeline.warm_up()
    docs = pipeline.index.docs

    args.out.parent.mkdir(parents=True, exist_ok=True)
    progress = args.out.with_suffix(".progress.jsonl")
    progress.write_text("", encoding="utf-8")
    run_started = now()
    answers: list[dict[str, Any]] = []
    for index, question in enumerate(table.questions, 1):
        results: list[Any] = []

        def ask(text: str) -> Any:
            result = pipeline.answer(text)
            results.append(result)
            return result

        started_at = now()
        record = answer_one(question, ask)
        answered_at = now()
        entry: dict[str, Any] = {
            "id": record["id"],
            "language": record.get("language", ""),
            "question": record["question"],
            "answer": record["answer"],
            "sources": sources_of(results[0], docs) if results else [],
            "response_time_s": round(float(record["response_time_s"]), 3),
            "started_at": started_at,
            "answered_at": answered_at,
            "status": record["status"],
            "confidence": record["confidence"],
        }
        if record.get(ERROR_COLUMN):
            entry["error"] = record[ERROR_COLUMN]
        answers.append(entry)
        with progress.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(entry, ensure_ascii=False) + "\n")
        print(f"[{index}/{len(table.questions)}] {entry['id']}  {entry['status']}  {entry['response_time_s']:.2f} s  sources: {len(entry['sources'])}", flush=True)

    return header(
        args.team,
        args.repo,
        answers,
        code_version=code_version(Path(__file__).resolve().parents[1]),
        run_started_at=run_started,
        run_finished_at=now(),
        note=NOTE,
    )


def from_run(args: argparse.Namespace) -> dict[str, Any]:
    """The hand-in document from the answers of an earlier run; no question is asked."""
    from sfs_assistant.config import load_settings

    earlier = json.loads(args.from_run.read_text(encoding="utf-8"))
    docs: Mapping[int, Any] | None = None
    answers: list[dict[str, Any]] = []
    for old in earlier["answers"]:
        sources: list[dict[str, Any]] = []
        for source in old["sources"]:
            if isinstance(source, dict):
                sources.append(source)
                continue
            if docs is None:
                docs = load_docs(load_settings())
            sources.append(resolve_source(source, docs))
        entry = {name: old[name] for name in COLUMNS if name in old and name != "sources"}
        entry["sources"] = sources
        answers.append({name: entry[name] for name in COLUMNS if name in entry})
    print(f"{len(answers)} answers taken over from {args.from_run.name}; no question asked.")
    return header(
        args.team or earlier.get("team", ""),
        args.repo or earlier.get("repo", ""),
        answers,
        code_version=earlier.get("code_version", "unknown"),
        run_started_at=earlier.get("run_started_at", ""),
        run_finished_at=earlier.get("run_finished_at", ""),
        note=NOTE + FROM_RUN_NOTE,
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("questions", type=Path, nargs="?", help="XLSX, CSV or JSONL file with id and question columns")
    parser.add_argument("--from-run", type=Path, help="JSON file of an earlier run of this script: write the hand-in from it, ask nothing")
    parser.add_argument("--out", type=Path, required=True, help="Hand-in file (.json); an .xlsx is written next to it")
    parser.add_argument("--team", default="", help="Team name for the file's header")
    parser.add_argument("--repo", default="", help="Address of the team's repository for the file's header")
    args = parser.parse_args(argv)
    if (args.questions is None) == (args.from_run is None):
        parser.error("give either a question file or --from-run")
    if args.from_run is not None and args.from_run.resolve() == args.out.resolve():
        parser.error("--out must not be the file given to --from-run")

    document = from_run(args) if args.from_run is not None else run(args)
    write_outputs(document, args.out)
    print(summary(document["answers"]))
    print(f"Wrote {args.out} and {args.out.with_suffix('.xlsx')}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
