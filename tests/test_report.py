"""Tests for eval reporting: percentiles, summaries, and listing and comparing saved runs."""

from __future__ import annotations

import json
import statistics
from pathlib import Path
from typing import Any

import numpy as np
import pytest

from sfs_assistant.eval.report import (
    compare_runs,
    format_run_list,
    list_runs,
    metric_lines,
    percentile,
    resolve_run,
    summarize,
)


@pytest.mark.parametrize(
    "values",
    [[1.0], [3.0, 1.0], [1.0, 2.0, 3.0, 4.0], [0.5, 9.0, 2.2, 7.1, 3.3, 4.4, 1.1, 8.8, 6.6, 5.5], list(range(1, 21))],
)
@pytest.mark.parametrize("q", [50, 90, 95, 99])
def test_percentile_matches_numpy_linear(values: list[float], q: float) -> None:
    assert percentile(values, q) == pytest.approx(float(np.percentile(values, q)))


def test_percentile_known_values_and_empty() -> None:
    assert percentile([], 95) is None
    assert percentile([1, 2, 3, 4], 95) == pytest.approx(3.85)  # rank 2.85: 3 + 0.85 * (4 - 3)
    assert percentile([5, 1, 3], 50) == statistics.median([5, 1, 3])


def _row(identifier: str, **values: Any) -> dict[str, Any]:
    row: dict[str, Any] = {
        "id": identifier,
        "error": None,
        "failed": False,
        "status": "answer",
        "response_time_s": 1.0,
        "timings": {},
        "language_match": True,
        "question_language_disagrees": False,
        "status_match": True,
        "must_have_total": 2,
        "must_have_present": 2,
        "must_have_unjudged": 0,
        "must_have_score": 1.0,
        "optional_total": 0,
        "optional_present": 0,
        "must_not_violations": 0,
        "must_not_unjudged": 0,
        "source": {"kind": "pages", "doc_match": True, "page_match": True, "no_source_ok": None},
    }
    row.update(values)
    return row


def test_summarize_main_set() -> None:
    rows = [
        _row("A", response_time_s=1.0, timings={"retrieve": 0.2, "generate": 0.6}),
        _row("B", response_time_s=3.0, timings={"retrieve": 0.4, "generate": 2.0}, status_match=False,
             must_have_present=1, must_have_score=0.5, must_not_violations=2,
             source={"kind": "pages", "doc_match": True, "page_match": False, "no_source_ok": None}),
        _row("C", response_time_s=0.01, error="RuntimeError: x", failed=True, status="error", status_match=False,
             must_have_present=0, must_have_score=0.0, must_not_violations=None, language_match=False,
             source={"kind": "none", "doc_match": None, "page_match": None, "no_source_ok": False}),
        _row("D", status_match=None, must_have_unjudged=1, must_have_present=1, must_have_score=None,
             question_language_disagrees=True, source={"kind": "not_parsed", "doc_match": None, "page_match": None, "no_source_ok": None}),
    ]
    summary = summarize(rows, kind="main", percentile_q=95)
    assert summary["status_match"] == {"hit": 1, "of": 3, "rate": pytest.approx(1 / 3)}
    assert summary["status_unknown_ids"] == ["D"]
    assert summary["must_have"]["hit"] == 4 and summary["must_have"]["of"] == 7 and summary["must_have"]["unjudged"] == 1
    assert summary["must_have"]["questions_scored"] == 3
    assert summary["must_not"] == {"violations": 2, "questions_with_violation": 1, "questions_scored": 3, "items_unjudged": 0}
    assert summary["source"]["doc"] == {"hit": 2, "of": 2, "rate": 1.0}
    assert summary["source"]["page"] == {"hit": 1, "of": 2, "rate": 0.5}
    assert summary["source"]["no_source_ok"] == {"hit": 0, "of": 1, "rate": 0.0}
    assert summary["source"]["not_parsed"] == ["D"]
    assert summary["errors"] == 1 and summary["error_ids"] == ["C"]
    # The failed question (0.01 s) is not timed.
    assert summary["time"]["n"] == 3 and summary["time"]["median_s"] == 1.0
    assert summary["time"]["percentile_s"] == pytest.approx(float(np.percentile([1.0, 3.0, 1.0], 95)))
    assert summary["time"]["stage_medians_s"] == {"retrieve": pytest.approx(0.3), "generate": pytest.approx(1.3)}
    assert summary["question_language_disagreements"] == ["D"]
    text = dict(metric_lines(summary))
    assert text["Status match"].startswith("1/3 (33%)")
    assert text["Source of truth not parsed"] == "D"


def test_summarize_rates_without_rows_are_not_available() -> None:
    summary = summarize([_row("A", source={"kind": "none", "doc_match": None, "page_match": None, "no_source_ok": True})], kind="main", percentile_q=95)
    assert summary["source"]["page"] == {"hit": 0, "of": 0, "rate": None}
    assert dict(metric_lines(summary))["Source: expected document and page cited"] == "n/a"


def _save_run(root: Path, name: str, *, flags: str, status_hit: int, median_s: float, test_run: bool = False, finished: bool = True) -> Path:
    run = root / name
    run.mkdir(parents=True)
    (run / "config.json").write_text(
        json.dumps({"set": "train", "flags": flags, "test_run": test_run, "git": {"commit": "abcdef1234567", "dirty": True}}),
        encoding="utf-8",
    )
    if finished:
        rows = [_row(str(i), status_match=i < status_hit, response_time_s=median_s) for i in range(4)]
        (run / "summary.json").write_text(json.dumps(summarize(rows, kind="main", percentile_q=95)), encoding="utf-8")
    return run


def test_list_resolve_and_compare_runs(tmp_path: Path) -> None:
    first = _save_run(tmp_path, "20261204-100000-train", flags="", status_hit=2, median_s=4.0)
    second = _save_run(tmp_path, "20261204-110000-train", flags="use_bm25=false", status_hit=3, median_s=3.0)
    _save_run(tmp_path, "20261204-120000-test", flags="", status_hit=1, median_s=2.0, test_run=True)
    _save_run(tmp_path, "20261204-130000-train", flags="", status_hit=0, median_s=1.0, finished=False)
    (tmp_path / "judge_cache.jsonl").write_text("", encoding="utf-8")

    runs = list_runs(tmp_path)
    assert [run.name for run in runs] == [
        "20261204-100000-train", "20261204-110000-train", "20261204-120000-test", "20261204-130000-train"
    ]
    listing = format_run_list(runs)
    assert "use_bm25=false" in listing and "(TEST)" in listing and "incomplete run" in listing

    assert resolve_run("20261204-11", tmp_path) == second
    assert resolve_run(str(first), tmp_path) == first
    with pytest.raises(ValueError, match="several runs"):
        resolve_run("20261204", tmp_path)
    with pytest.raises(ValueError, match="No eval run"):
        resolve_run("nope", tmp_path)

    table = compare_runs([first, second]).splitlines()
    assert table[0].split() == ["metric", "20261204-100000-train", "20261204-110000-train"]
    lines = {line.split("  ")[0]: line for line in table[2:]}
    assert "2/4 (50%)" in lines["status match"] and "3/4 (75%)" in lines["status match"]
    assert "4.00 s" in lines["median time"] and "3.00 s" in lines["median time"]
    assert "(defaults)" in lines["flags"] and "use_bm25=false" in lines["flags"]
    assert "abcdef12+dirty" in lines["commit"]
    # The synthetic rows have no retrieved pages: retrieval hit is not available, never a pass.
    assert lines["retrieval page"].split()[2:] == ["n/a", "n/a"]


def test_list_runs_of_missing_directory(tmp_path: Path) -> None:
    assert list_runs(tmp_path / "none") == []
    assert format_run_list([]) == "No saved eval runs."
