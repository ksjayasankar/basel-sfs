"""Run a question list through the assistant and write the hand-in file of the final test.

Usage (from the repository root, model server and Apertus endpoint set in .env):

    uv run python scripts/final_test.py final_test/SFS_final_questions_25.xlsx --out results/answers.json

Every question is answered once, in the order of the file, by the same call the batch command
uses (`sfs_assistant.batch.answer_one`). Nothing is edited afterwards. On top of what
`sfs batch` writes, every answer gets the two timestamps the organisers ask for: `started_at`
(just before the question is sent) and `answered_at` (when the checked reply is complete).
One warm-up call runs before the first question and is not counted, as in `sfs batch`.

Output: the JSON file named by --out, an Excel file of the same name next to it, and a
`.progress.jsonl` file that is written after every answer, so a stopped run loses nothing.
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from datetime import datetime
from pathlib import Path
from typing import Any

REQUIRED = ("id", "question", "answer", "started_at", "answered_at")
COLUMNS = ("id", "language", "question", "answer", "sources", "status", "confidence", "started_at", "answered_at", "response_time_s", "error")


def now() -> str:
    """Local time with its UTC offset, to the millisecond."""
    return datetime.now().astimezone().isoformat(timespec="milliseconds")


def code_version(root: Path) -> str:
    try:
        return subprocess.run(["git", "-C", str(root), "rev-parse", "--short", "HEAD"], capture_output=True, text=True, check=True).stdout.strip()
    except (OSError, subprocess.CalledProcessError):
        return "unknown"


def plain(value: Any) -> Any:
    """A source entry as plain JSON: a string stays, a model becomes its fields."""
    if hasattr(value, "model_dump"):
        return value.model_dump(mode="json")
    return value


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("questions", type=Path, help="XLSX, CSV or JSONL file with id and question columns")
    parser.add_argument("--out", type=Path, required=True, help="Hand-in file (.json); an .xlsx is written next to it")
    parser.add_argument("--team", default="", help="Team name for the file's header")
    args = parser.parse_args(argv)

    from sfs_assistant.batch import ERROR_COLUMN, answer_one, read_questions
    from sfs_assistant.cli import _load_pipeline
    from sfs_assistant.config import load_settings

    settings = load_settings()
    table = read_questions(args.questions, settings.batch)
    print(f"{len(table.questions)} questions from {args.questions.name}; question column: {table.question_column}; id column: {table.id_column}")
    pipeline = _load_pipeline(settings)
    pipeline.warm_up()

    args.out.parent.mkdir(parents=True, exist_ok=True)
    progress = args.out.with_suffix(".progress.jsonl")
    progress.write_text("", encoding="utf-8")
    run_started = now()
    answers: list[dict[str, Any]] = []
    for index, question in enumerate(table.questions, 1):
        started_at = now()
        record = answer_one(question, pipeline.answer)
        answered_at = now()
        entry: dict[str, Any] = {
            "id": record["id"],
            "language": record.get("language", ""),
            "question": record["question"],
            "answer": record["answer"],
            "sources": [plain(source) for source in record["sources"]],
            "status": record["status"],
            "confidence": record["confidence"],
            "started_at": started_at,
            "answered_at": answered_at,
            "response_time_s": round(float(record["response_time_s"]), 3),
        }
        if record.get(ERROR_COLUMN):
            entry["error"] = record[ERROR_COLUMN]
        answers.append(entry)
        with progress.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(entry, ensure_ascii=False) + "\n")
        print(f"[{index}/{len(table.questions)}] {entry['id']}  {entry['status']}  {entry['response_time_s']:.2f} s  sources: {len(entry['sources'])}", flush=True)

    document = {
        "set": "SFS final test",
        "team": args.team,
        "assistant": "FixFinder: hybrid search, re-ranking, one Apertus v1.5 70B call per question, checks in code",
        "code_version": code_version(Path(__file__).resolve().parents[1]),
        "run_started_at": run_started,
        "run_finished_at": now(),
        "note": "Answers are unedited. started_at is taken just before a question is sent, answered_at when the checked "
        "reply is complete; response_time_s is the time of that one call. One warm-up call before the first question "
        "is not counted. Each source names the document and the page.",
        "count": len(answers),
        "answers": answers,
    }
    for entry in answers:
        missing = [name for name in REQUIRED if name not in entry]
        if missing:
            raise SystemExit(f"{entry.get('id')}: missing {missing}")
    args.out.write_text(json.dumps(document, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    from openpyxl import Workbook

    book = Workbook()
    sheet = book.active
    sheet.title = "answers"
    sheet.append(list(COLUMNS))
    for entry in answers:
        row = [entry.get(name, "") for name in COLUMNS]
        row[COLUMNS.index("sources")] = "\n".join(str(source) for source in entry["sources"])
        sheet.append(row)
    book.save(args.out.with_suffix(".xlsx"))

    times = sorted(entry["response_time_s"] for entry in answers if "error" not in entry)
    statuses: dict[str, int] = {}
    for entry in answers:
        statuses[entry["status"]] = statuses.get(entry["status"], 0) + 1
    median = times[len(times) // 2] if len(times) % 2 else (times[len(times) // 2 - 1] + times[len(times) // 2]) / 2 if times else float("nan")
    print(f"Done: {len(answers)} answers; errors: {sum('error' in entry for entry in answers)}; status: {statuses}")
    print(f"Response time: median {median:.2f} s, longest {times[-1]:.2f} s" if times else "No answer without error.")
    print(f"Wrote {args.out} and {args.out.with_suffix('.xlsx')}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
