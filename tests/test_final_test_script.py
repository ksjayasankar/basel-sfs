"""The final test runner (scripts/final_test.py): required fields, timestamps, order, error rows."""

from __future__ import annotations

import importlib.util
import json
import sys
import types
from datetime import datetime
from pathlib import Path
from typing import Any

import pytest
from openpyxl import Workbook, load_workbook

from sfs_assistant.answer.schema import AnswerResult, Citation

ROOT = Path(__file__).resolve().parents[1]


def load_script() -> Any:
    spec = importlib.util.spec_from_file_location("final_test_script", ROOT / "scripts" / "final_test.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def make_result(question: str, sources: list[str]) -> AnswerResult:
    citations = [Citation(doc_id=i, title=s.split(" | ")[0], language="en", version=None, page=2, text=s) for i, s in enumerate(sources)]
    return AnswerResult(
        question=question,
        language="en",
        status="answer",
        answer=f"Answer to: {question}",
        citations=citations,
        sources=sources,
        confidence="high",
    )


def fake_pipeline(monkeypatch: pytest.MonkeyPatch, events: list[str], fail_on: str | None = None) -> None:
    class Pipeline:
        def __init__(self, settings: Any) -> None:
            events.append("init")

        def warm_up(self) -> None:
            events.append("warm_up")

        def answer(self, question: str) -> AnswerResult:
            events.append(question)
            if question == fail_on:
                raise RuntimeError("endpoint did not answer")
            return make_result(question, ["Product Sheet XY-1 | EN | V1.0, p. 2"])

    module = types.ModuleType("sfs_assistant.pipeline")
    module.Pipeline = Pipeline  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "sfs_assistant.pipeline", module)


def question_file(path: Path) -> Path:
    """The organisers' layout: id, language, question and empty template columns."""
    book = Workbook()
    sheet = book.active
    sheet.append(["id", "language", "question", "answer", "sources", "response_time_s"])
    sheet.append(["Q-002", "de", "Zweite Frage?", None, None, None])
    sheet.append(["Q-001", "en", "First question?", None, None, None])
    sheet.append(["Q-007", "fr", "Troisième question ?", None, None, None])
    book.save(path)
    return path


def test_every_answer_has_the_required_fields_and_timestamps(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    events: list[str] = []
    fake_pipeline(monkeypatch, events)
    out = tmp_path / "results" / "answers.json"

    assert load_script().main([str(question_file(tmp_path / "questions.xlsx")), "--out", str(out), "--team", "Team"]) == 0

    # one warm-up before the first question, then every question once, in the order of the file
    assert events == ["init", "warm_up", "Zweite Frage?", "First question?", "Troisième question ?"]
    document = json.loads(out.read_text(encoding="utf-8"))
    assert document["count"] == 3 and document["team"] == "Team"
    answers = document["answers"]
    assert [a["id"] for a in answers] == ["Q-002", "Q-001", "Q-007"]
    assert [a["language"] for a in answers] == ["de", "en", "fr"]
    previous_end = datetime.fromisoformat(document["run_started_at"])
    for entry in answers:
        for name in ("id", "question", "answer", "started_at", "answered_at"):
            assert entry[name], name
        assert entry["answer"] == f"Answer to: {entry['question']}"  # the reply as the assistant gave it
        assert entry["sources"] == ["Product Sheet XY-1 | EN | V1.0, p. 2"]
        started, answered = datetime.fromisoformat(entry["started_at"]), datetime.fromisoformat(entry["answered_at"])
        assert started.tzinfo is not None and answered.tzinfo is not None
        assert previous_end <= started <= answered
        assert 0 <= entry["response_time_s"] <= (answered - started).total_seconds() + 0.001
        assert "error" not in entry
        previous_end = answered
    assert previous_end <= datetime.fromisoformat(document["run_finished_at"])

    rows = list(load_workbook(out.with_suffix(".xlsx")).active.iter_rows(values_only=True))
    assert rows[0][:4] == ("id", "language", "question", "answer") and {"started_at", "answered_at", "sources"} <= set(rows[0])
    assert [row[0] for row in rows[1:]] == ["Q-002", "Q-001", "Q-007"]
    progress = [json.loads(line) for line in out.with_suffix(".progress.jsonl").read_text(encoding="utf-8").splitlines()]
    assert progress == answers


def test_a_failed_question_is_written_as_an_error_and_the_run_goes_on(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    events: list[str] = []
    fake_pipeline(monkeypatch, events, fail_on="First question?")
    out = tmp_path / "answers.json"

    assert load_script().main([str(question_file(tmp_path / "questions.xlsx")), "--out", str(out)]) == 0

    answers = json.loads(out.read_text(encoding="utf-8"))["answers"]
    assert [a["status"] for a in answers] == ["answer", "error", "answer"]
    failed = answers[1]
    assert failed["answer"] == "" and failed["sources"] == [] and "endpoint did not answer" in failed["error"]
    assert failed["started_at"] and failed["answered_at"]
