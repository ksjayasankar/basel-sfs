"""The final test runner (scripts/final_test.py): required fields, timestamps, order, error rows."""

from __future__ import annotations

import importlib.util
import json
import sys
import types
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from openpyxl import Workbook, load_workbook

from sfs_assistant.answer.schema import AnswerResult, Citation

ROOT = Path(__file__).resolve().parents[1]
CITATION = "Product Sheet XY-1 | EN | V1.0, p. 2"
# the index's documents by id: two documents share a title, their versions tell them apart
DOCS = {
    0: SimpleNamespace(file_name="XY-1_Product Sheet_EN_V1.0.pdf", title="Product Sheet XY-1", version="V1.0", languages=("en",)),
    7: SimpleNamespace(file_name="XY-1_Product Sheet_EN_V0.9.pdf", title="Product Sheet XY-1", version="V0.9", languages=("en",)),
}
SOURCE = {"document": "XY-1_Product Sheet_EN_V1.0.pdf", "page": 2, "citation": CITATION}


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
        index = SimpleNamespace(docs=DOCS)

        def __init__(self, settings: Any) -> None:
            events.append("init")

        def warm_up(self) -> None:
            events.append("warm_up")

        def answer(self, question: str) -> AnswerResult:
            events.append(question)
            if question == fail_on:
                raise RuntimeError("endpoint did not answer")
            return make_result(question, [CITATION])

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

    arguments = [str(question_file(tmp_path / "questions.xlsx")), "--out", str(out), "--team", "Team", "--repo", "https://example.org/team/repo"]
    assert load_script().main(arguments) == 0

    # one warm-up before the first question, then every question once, in the order of the file
    assert events == ["init", "warm_up", "Zweite Frage?", "First question?", "Troisième question ?"]
    document = json.loads(out.read_text(encoding="utf-8"))
    assert document["count"] == 3 and document["team"] == "Team" and document["repo"] == "https://example.org/team/repo"
    answers = document["answers"]
    assert [a["id"] for a in answers] == ["Q-002", "Q-001", "Q-007"]
    assert [a["language"] for a in answers] == ["de", "en", "fr"]
    previous_end = datetime.fromisoformat(document["run_started_at"])
    for entry in answers:
        for name in ("id", "question", "answer", "started_at", "answered_at"):
            assert entry[name], name
        assert entry["answer"] == f"Answer to: {entry['question']}"  # the reply as the assistant gave it
        assert entry["sources"] == [SOURCE]  # the organisers' template: document (file name) and page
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
    assert rows[1][rows[0].index("sources")] == "XY-1_Product Sheet_EN_V1.0.pdf, p. 2"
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


def earlier_run(path: Path, sources: list[Any]) -> Path:
    answers = [
        {"id": "Q-1", "language": "en", "question": "First?", "answer": "As given.", "sources": sources, "status": "answer",
         "confidence": "high", "started_at": "2026-12-05T15:00:00.000+01:00", "answered_at": "2026-12-05T15:00:05.250+01:00",
         "response_time_s": 5.25},
        {"id": "Q-2", "language": "de", "question": "Zweite?", "answer": "Nicht dokumentiert.", "sources": [], "status": "not_documented",
         "confidence": "low", "started_at": "2026-12-05T15:00:05.300+01:00", "answered_at": "2026-12-05T15:00:09.300+01:00",
         "response_time_s": 4.0},
    ]
    document = {"set": "SFS final test", "team": "Team", "code_version": "abc1234", "run_started_at": "2026-12-05T15:00:00.000+01:00",
                "run_finished_at": "2026-12-05T15:00:09.400+01:00", "count": 2, "answers": answers}
    path.write_text(json.dumps(document), encoding="utf-8")
    return path


def test_from_run_asks_nothing_and_keeps_answers_and_times(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    events: list[str] = []
    fake_pipeline(monkeypatch, events)
    script = load_script()
    monkeypatch.setattr(script, "load_docs", lambda settings: DOCS)
    source = earlier_run(tmp_path / "run.json", [CITATION])
    out = tmp_path / "results" / "hand_in.json"

    assert script.main(["--from-run", str(source), "--out", str(out), "--repo", "https://example.org/team/repo"]) == 0

    assert events == []  # no pipeline, no question
    before, after = json.loads(source.read_text(encoding="utf-8")), json.loads(out.read_text(encoding="utf-8"))
    assert (after["team"], after["repo"], after["code_version"]) == ("Team", "https://example.org/team/repo", "abc1234")
    assert (after["run_started_at"], after["run_finished_at"]) == (before["run_started_at"], before["run_finished_at"])
    assert "no question was asked again" in after["note"]
    assert after["answers"][0]["sources"] == [SOURCE] and after["answers"][1]["sources"] == []
    for old, new in zip(before["answers"], after["answers"], strict=True):
        assert {k: v for k, v in new.items() if k != "sources"} == {k: v for k, v in old.items() if k != "sources"}
    assert out.with_suffix(".xlsx").is_file()

    # a file that already has file name and page is taken over as it is
    again = tmp_path / "again.json"
    assert script.main(["--from-run", str(out), "--out", str(again)]) == 0
    assert json.loads(again.read_text(encoding="utf-8"))["answers"] == after["answers"]


def test_from_run_stops_at_a_source_it_cannot_resolve(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    script = load_script()
    monkeypatch.setattr(script, "load_docs", lambda settings: DOCS)
    out = tmp_path / "hand_in.json"

    with pytest.raises(SystemExit, match="matches 0 documents"):
        script.main(["--from-run", str(earlier_run(tmp_path / "a.json", ["Unknown Sheet | EN, p. 3"])), "--out", str(out)])
    with pytest.raises(SystemExit, match="without a page"):
        script.main(["--from-run", str(earlier_run(tmp_path / "b.json", ["Product Sheet XY-1"])), "--out", str(out)])
    assert not out.exists()


def test_question_file_and_from_run_exclude_each_other(tmp_path: Path) -> None:
    script = load_script()
    with pytest.raises(SystemExit):
        script.main(["--out", str(tmp_path / "x.json")])
    with pytest.raises(SystemExit):
        script.main([str(tmp_path / "q.xlsx"), "--from-run", str(tmp_path / "run.json"), "--out", str(tmp_path / "x.json")])
