"""Tests for the batch runner (PRD section 10), with a fake answering function (no pipeline, no network)."""

from __future__ import annotations

import csv
import json
import sys
import time
import types
from pathlib import Path
from typing import Any

import pytest
from openpyxl import Workbook, load_workbook
from typer.testing import CliRunner

from sfs_assistant.answer.schema import AnswerResult, Citation
from sfs_assistant.batch import (
    BatchInputError,
    load_stored,
    output_paths,
    read_questions,
    run_batch,
)
from sfs_assistant.config import BatchSettings, load_settings


@pytest.fixture
def batch_settings() -> BatchSettings:
    return load_settings().batch


def make_result(question: str, *, status: str = "answer", sources: list[str] | None = None) -> AnswerResult:
    sources = ["Product Sheet XY-1 | EN | V1.0, p. 2", "Catalogue 2025 | DE, p. 7"] if sources is None else sources
    citations = [
        Citation(doc_id=i, title=s.split(" | ")[0], language="en", version=None, page=2, text=s) for i, s in enumerate(sources)
    ]
    return AnswerResult(
        question=question,
        language="en",
        status=status,  # type: ignore[arg-type]
        answer=f"Answer to: {question}",
        citations=citations,
        sources=sources,
        confidence="high",
    )


class FakeAnswer:
    """Records calls; can sleep, fail on chosen questions, or raise KeyboardInterrupt."""

    def __init__(self, *, sleep_s: float = 0.0, fail_on: set[str] | None = None, interrupt_on: str | None = None) -> None:
        self.calls: list[str] = []
        self.sleep_s = sleep_s
        self.fail_on = fail_on or set()
        self.interrupt_on = interrupt_on

    def __call__(self, question: str) -> AnswerResult:
        self.calls.append(question)
        if self.sleep_s:
            time.sleep(self.sleep_s)
        if question == self.interrupt_on:
            raise KeyboardInterrupt
        if question in self.fail_on:
            raise RuntimeError(f"boom for {question}")
        return make_result(question)


def write_xlsx(path: Path, rows: list[list[Any]]) -> Path:
    workbook = Workbook()
    sheet = workbook.active
    for row in rows:
        sheet.append(row)
    workbook.save(path)
    return path


def write_csv(path: Path, rows: list[list[Any]], *, delimiter: str = ",", encoding: str = "utf-8") -> Path:
    with path.open("w", encoding=encoding, newline="") as handle:
        csv.writer(handle, delimiter=delimiter).writerows(rows)
    return path


def read_jsonl(path: Path) -> list[dict[str, Any]]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def run(input_path: Path, out: Path, answer: FakeAnswer, settings: BatchSettings, **kwargs: Any) -> Any:
    lines: list[str] = []
    summary = run_batch(input_path, out, answer, settings=settings, percentile_q=95, echo=lines.append, **kwargs)
    return summary, lines


# --------------------------------------------------------------------------- reading


def test_xlsx_header_below_title_spaces_empty_rows_line_breaks(tmp_path: Path, batch_settings: BatchSettings) -> None:
    path = write_xlsx(
        tmp_path / "q.xlsx",
        [
            ["Final question list"],
            [],
            ["  ID ", " Question  ", "Notes", None],
            ["Q1", "First question?", "note one", None],
            [None, None, None, None],
            ["Q2", "Second\nquestion\r\nwith breaks?", None, None],
            [3, "Third?", "n3", None],
        ],
    )
    table = read_questions(path, batch_settings)
    assert table.question_column == "Question"
    assert table.id_column == "ID"
    assert table.header_row == 3
    assert [q.id for q in table.questions] == ["Q1", "Q2", "3"]
    assert table.questions[1].question == "Second\nquestion\nwith breaks?"
    assert [q.row_number for q in table.questions] == [4, 6, 7]
    assert table.extra_columns == ["Notes"]  # the header-less, empty column is not carried
    assert table.questions[0].extra == {"Notes": "note one"}


def test_xlsx_without_id_uses_row_numbers(tmp_path: Path, batch_settings: BatchSettings) -> None:
    path = write_xlsx(tmp_path / "q.xlsx", [["question"], ["A?"], [None], ["B?"]])
    table = read_questions(path, batch_settings)
    assert table.id_column is None
    assert [(q.id, q.question) for q in table.questions] == [("2", "A?"), ("4", "B?")]


@pytest.mark.parametrize(
    ("delimiter", "encoding"),
    [(",", "utf-8"), (",", "utf-8-sig"), (";", "utf-8-sig"), (";", "cp1252"), ("\t", "utf-8")],
)
def test_csv_delimiters_and_encodings(tmp_path: Path, batch_settings: BatchSettings, delimiter: str, encoding: str) -> None:
    rows = [["Id", "Frage", "Kommentar"], ["1", "Welche Länge hat die Schraube; und warum?", "x, y"], ["2", "Zweite Frage?", ""]]
    path = write_csv(tmp_path / "q.csv", rows, delimiter=delimiter, encoding=encoding)
    table = read_questions(path, batch_settings)
    assert table.question_column == "Frage"
    assert [q.question for q in table.questions] == ["Welche Länge hat die Schraube; und warum?", "Zweite Frage?"]
    assert [q.id for q in table.questions] == ["1", "2"]
    assert table.questions[0].extra == {"Kommentar": "x, y"}


def test_csv_with_bom_and_italian_header_and_multiline_question(tmp_path: Path, batch_settings: BatchSettings) -> None:
    path = tmp_path / "q.csv"
    path.write_bytes('﻿Domanda;Lingua\n"Prima riga\nseconda riga";IT\n\n"Altra domanda";IT\n'.encode())
    table = read_questions(path, batch_settings)
    assert table.question_column == "Domanda"
    assert [q.question for q in table.questions] == ["Prima riga\nseconda riga", "Altra domanda"]
    # No id column: ids are the spreadsheet row numbers (the header is row 1, the blank line row 3).
    assert [q.id for q in table.questions] == ["2", "4"]


def test_jsonl_lowercase_keys_bom_and_line_number_ids(tmp_path: Path, batch_settings: BatchSettings) -> None:
    path = tmp_path / "q.jsonl"
    path.write_text('﻿{"question": "A?", "Category": "x"}\n\n{"question": "B?", "Category": "y"}\n', encoding="utf-8")
    table = read_questions(path, batch_settings)
    assert [(q.id, q.question, q.extra) for q in table.questions] == [("1", "A?", {"Category": "x"}), ("3", "B?", {"Category": "y"})]


def test_jsonl_with_id_column(tmp_path: Path, batch_settings: BatchSettings) -> None:
    path = tmp_path / "q.jsonl"
    path.write_text(json.dumps({"ID": "X-1", "Question": "A?"}) + "\n", encoding="utf-8")
    table = read_questions(path, batch_settings)
    assert table.questions[0].id == "X-1"


def test_missing_question_column_lists_columns(tmp_path: Path, batch_settings: BatchSettings) -> None:
    path = write_csv(tmp_path / "q.csv", [["Nr", "Text", "Lang"], ["1", "Hello?", "en"]])
    with pytest.raises(BatchInputError) as error:
        read_questions(path, batch_settings)
    message = str(error.value)
    assert "'Nr', 'Text', 'Lang'" in message
    assert "--question-column" in message


def test_ambiguous_question_column_and_explicit_choice(tmp_path: Path, batch_settings: BatchSettings) -> None:
    path = write_csv(tmp_path / "q.csv", [["Question", "Frage"], ["English?", "Deutsch?"]])
    with pytest.raises(BatchInputError, match="several columns"):
        read_questions(path, batch_settings)
    table = read_questions(path, batch_settings, question_column="frage")
    assert table.questions[0].question == "Deutsch?"
    # The other column is carried through, renamed because the output has its own `question` column.
    assert table.questions[0].extra == {"Question (input)": "English?"}


def test_input_column_named_like_an_output_column_is_renamed(tmp_path: Path, batch_settings: BatchSettings) -> None:
    path = write_csv(tmp_path / "q.csv", [["ID", "Question", "Answer"], ["1", "A?", "to fill in"]])
    table = read_questions(path, batch_settings)
    assert table.extra_columns == ["Answer (input)"]
    assert table.questions[0].extra == {"Answer (input)": "to fill in"}
    assert any("Answer (input)" in note for note in table.notes)


def test_duplicate_ids_are_made_unique(tmp_path: Path, batch_settings: BatchSettings) -> None:
    path = write_csv(tmp_path / "q.csv", [["ID", "Question"], ["1", "A?"], ["1", "B?"]])
    table = read_questions(path, batch_settings)
    assert [q.id for q in table.questions] == ["1", "1 (row 3)"]


def test_unsupported_and_missing_files(tmp_path: Path, batch_settings: BatchSettings) -> None:
    with pytest.raises(BatchInputError, match="not found"):
        read_questions(tmp_path / "nope.xlsx", batch_settings)
    (tmp_path / "old.xls").write_bytes(b"x")
    with pytest.raises(BatchInputError, match=r"\.xls"):
        read_questions(tmp_path / "old.xls", batch_settings)


def test_output_paths() -> None:
    assert output_paths(Path("a/answers.xlsx")) == (Path("a/answers.xlsx"), Path("a/answers.jsonl"))
    assert output_paths(Path("a/answers.jsonl")) == (Path("a/answers.xlsx"), Path("a/answers.jsonl"))
    with pytest.raises(BatchInputError):
        output_paths(Path("answers.csv"))


# --------------------------------------------------------------------------- running


def test_outputs_have_columns_formats_and_layout(tmp_path: Path, batch_settings: BatchSettings) -> None:
    # CSV input, because a question typed as "=..." in an XLSX input would be a formula there.
    source = write_csv(tmp_path / "q.csv", [["ID", "Question", "Owner"], ["A", "First?", "Ann"], ["B", "=SUM(1,2)", "Bob"]])
    summary, lines = run(source, tmp_path / "out" / "answers.xlsx", FakeAnswer(), batch_settings)

    records = read_jsonl(tmp_path / "out" / "answers.jsonl")
    assert [r["id"] for r in records] == ["A", "B"]
    assert list(records[0]) == ["id", "question", "answer", "sources", "status", "confidence", "response_time_s", "Owner"]
    assert records[0]["sources"] == ["Product Sheet XY-1 | EN | V1.0, p. 2", "Catalogue 2025 | DE, p. 7"]
    assert records[0]["Owner"] == "Ann"

    sheet = load_workbook(tmp_path / "out" / "answers.xlsx").active
    header = [cell.value for cell in sheet[1]]
    assert header == ["id", "question", "answer", "sources", "status", "confidence", "response_time_s", "Owner"]
    assert sheet["D2"].value == "Product Sheet XY-1 | EN | V1.0, p. 2\nCatalogue 2025 | DE, p. 7"
    assert sheet["B3"].value == "=SUM(1,2)" and sheet["B3"].data_type == "s"  # text, not a formula
    assert sheet.freeze_panes == "A2"
    assert sheet["C2"].alignment.wrap_text
    for letter in "ABCDEFGH":
        width = sheet.column_dimensions[letter].width
        assert batch_settings.xlsx_min_column_width <= width <= batch_settings.xlsx_max_column_width
    assert summary.with_result == 2 and summary.errors == 0
    assert summary.status_counts == {"answer": 2}
    assert any(line.startswith("[1/2] A  answer") for line in lines)


def test_failed_question_is_written_and_run_continues(tmp_path: Path, batch_settings: BatchSettings) -> None:
    source = write_csv(tmp_path / "q.csv", [["ID", "Question"], ["1", "ok?"], ["2", "bad?"], ["3", "fine?"]])
    answer = FakeAnswer(fail_on={"bad?"})
    summary, lines = run(source, tmp_path / "a.xlsx", answer, batch_settings)
    assert answer.calls == ["ok?", "bad?", "fine?"]
    records = read_jsonl(tmp_path / "a.jsonl")
    assert records[1]["status"] == "error"
    assert records[1]["error"] == "RuntimeError: boom for bad?"
    assert "error" not in records[0]
    header = [cell.value for cell in load_workbook(tmp_path / "a.xlsx").active[1]]
    assert "error" in header
    assert summary.errors == 1 and summary.timed == 2
    assert any("error: RuntimeError: boom for bad?" in line for line in lines)


def test_pipeline_reported_error_is_kept(tmp_path: Path, batch_settings: BatchSettings) -> None:
    source = write_csv(tmp_path / "q.csv", [["Question"], ["x?"]])

    def answer(question: str) -> AnswerResult:
        return make_result(question).model_copy(update={"error": "gateway timeout", "status": "not_documented"})

    summary, _ = run(source, tmp_path / "a.xlsx", answer, batch_settings)  # type: ignore[arg-type]
    record = read_jsonl(tmp_path / "a.jsonl")[0]
    assert record["error"] == "gateway timeout" and record["status"] == "not_documented"
    assert summary.errors == 1


def test_resume_force_and_edited_question(tmp_path: Path, batch_settings: BatchSettings) -> None:
    source = write_csv(tmp_path / "q.csv", [["ID", "Question"], ["1", "A?"], ["2", "B?"], ["3", "C?"]])
    out = tmp_path / "a.xlsx"
    first = FakeAnswer(fail_on={"C?"})
    run(source, out, first, batch_settings)
    assert first.calls == ["A?", "B?", "C?"]

    # Resume: stored results are skipped; the row that failed is answered again.
    second = FakeAnswer()
    summary, lines = run(source, out, second, batch_settings)
    assert second.calls == ["C?"]
    assert summary.reused == 2 and summary.answered_now == 1 and summary.errors == 0
    assert any("Skipping 2 questions" in line for line in lines)

    # An edited question is answered again; the unchanged ones are not.
    write_csv(source, [["ID", "Question"], ["1", "A?"], ["2", "B edited?"], ["3", "C?"]])
    third = FakeAnswer()
    run(source, out, third, batch_settings)
    assert third.calls == ["B edited?"]
    assert [r["question"] for r in read_jsonl(tmp_path / "a.jsonl")] == ["A?", "B edited?", "C?"]

    # --force answers everything again.
    fourth = FakeAnswer()
    run(source, out, fourth, batch_settings, force=True)
    assert fourth.calls == ["A?", "B edited?", "C?"]
    assert len(read_jsonl(tmp_path / "a.jsonl")) == 3


def test_interruption_keeps_finished_rows_and_resumes(tmp_path: Path, batch_settings: BatchSettings) -> None:
    source = write_csv(tmp_path / "q.csv", [["ID", "Question"], ["1", "A?"], ["2", "B?"], ["3", "C?"], ["4", "D?"]])
    out = tmp_path / "a.xlsx"
    with pytest.raises(KeyboardInterrupt):
        run(source, out, FakeAnswer(interrupt_on="C?"), batch_settings)
    assert [r["id"] for r in read_jsonl(tmp_path / "a.jsonl")] == ["1", "2"]
    sheet = load_workbook(out).active
    assert [row[0] for row in sheet.iter_rows(min_row=2, values_only=True)] == ["1", "2"]

    resumed = FakeAnswer()
    run(source, out, resumed, batch_settings)
    assert resumed.calls == ["C?", "D?"]
    assert [r["id"] for r in read_jsonl(tmp_path / "a.jsonl")] == ["1", "2", "3", "4"]


def test_results_are_appended_as_each_question_finishes(tmp_path: Path, batch_settings: BatchSettings) -> None:
    source = write_csv(tmp_path / "q.csv", [["ID", "Question"], ["1", "A?"], ["2", "B?"]])
    jsonl = tmp_path / "a.jsonl"
    seen_before_second: list[int] = []

    def answer(question: str) -> AnswerResult:
        if question == "B?":
            seen_before_second.append(len(read_jsonl(jsonl)))
        return make_result(question)

    run(source, tmp_path / "a.xlsx", answer, batch_settings)  # type: ignore[arg-type]
    assert seen_before_second == [1]


def test_load_stored_ignores_broken_last_line(tmp_path: Path) -> None:
    path = tmp_path / "a.jsonl"
    path.write_text(json.dumps({"id": "1", "question": "A?", "answer": "x"}) + '\n{"id": "2", "quest', encoding="utf-8")
    assert list(load_stored(path)) == [("1", "A?")]


def test_honest_timing_and_separate_warm_up(tmp_path: Path, batch_settings: BatchSettings) -> None:
    source = write_csv(tmp_path / "q.csv", [["Question"], ["A?"], ["B?"]])
    warm_calls: list[int] = []

    def warm_up() -> None:
        warm_calls.append(1)
        time.sleep(0.3)

    summary, lines = run(source, tmp_path / "a.xlsx", FakeAnswer(sleep_s=0.05), batch_settings, warm_up=warm_up)
    times = [r["response_time_s"] for r in read_jsonl(tmp_path / "a.jsonl")]
    assert all(0.05 <= t < 0.3 for t in times)  # the call's own time, without the warm-up
    assert warm_calls == [1]
    assert summary.warm_up_s is not None and summary.warm_up_s >= 0.3
    assert summary.median_s is not None and summary.median_s >= 0.05

    # Nothing left to answer: no warm-up.
    summary, _ = run(source, tmp_path / "a.xlsx", FakeAnswer(), batch_settings, warm_up=warm_up)
    assert warm_calls == [1] and summary.warm_up_s is None


def test_out_must_not_overwrite_input(tmp_path: Path, batch_settings: BatchSettings) -> None:
    source = tmp_path / "q.jsonl"
    source.write_text(json.dumps({"question": "A?"}) + "\n", encoding="utf-8")
    with pytest.raises(BatchInputError, match="overwrite"):
        run(source, tmp_path / "q.xlsx", FakeAnswer(), batch_settings)


# --------------------------------------------------------------------------- command line


def test_cli_batch_with_fake_pipeline(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from sfs_assistant.cli import app

    events: list[str] = []

    class Pipeline:
        def __init__(self, settings: Any) -> None:
            events.append("init")

        def warm_up(self) -> None:
            events.append("warm_up")

        def answer(self, question: str) -> AnswerResult:
            events.append("answer")
            return make_result(question, status="clarify", sources=[])

    module = types.ModuleType("sfs_assistant.pipeline")
    module.Pipeline = Pipeline  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "sfs_assistant.pipeline", module)

    source = write_csv(tmp_path / "questions.csv", [["ID", "Question"], ["1", "A?"], ["2", "B?"]], delimiter=";")
    result = CliRunner().invoke(app, ["batch", str(source)])
    assert result.exit_code == 0, result.output
    assert events == ["init", "warm_up", "answer", "answer"]
    assert (tmp_path / "questions_answers.xlsx").is_file()
    assert [r["status"] for r in read_jsonl(tmp_path / "questions_answers.jsonl")] == ["clarify", "clarify"]
    assert "clarify 2" in result.output


def test_cli_batch_reports_missing_question_column_before_loading_pipeline(tmp_path: Path) -> None:
    from sfs_assistant.cli import app

    source = write_csv(tmp_path / "q.csv", [["Nr", "Text"], ["1", "x"]])
    result = CliRunner().invoke(app, ["batch", str(source)])
    assert result.exit_code == 1
    assert "Columns found: 'Nr', 'Text'" in result.output
