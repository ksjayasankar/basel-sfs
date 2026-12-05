"""Eval reporting: summary numbers, console tables, summary.md, and comparing saved runs (PRD 11, M7).

A rate is always shown with its numerator and denominator. A value that cannot be computed is shown
as "n/a", never as a pass.
"""

from __future__ import annotations

import json
import math
import statistics
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from sfs_assistant.eval.run_eval import AnsweredQuestion, EvalItem

NA = "n/a"
PERCENT = 100  # rates are shown as percentages


# --------------------------------------------------------------------------- statistics


def percentile(values: Sequence[float], q: float) -> float | None:
    """The q-th percentile with linear interpolation between ranks (NumPy's default method).

    None for an empty list. q is in percent (95 for the 95th percentile).
    """
    data = sorted(values)
    if not data:
        return None
    rank = (len(data) - 1) * q / PERCENT
    low, high = math.floor(rank), math.ceil(rank)
    return data[low] + (data[high] - data[low]) * (rank - low)


def median(values: Sequence[float]) -> float | None:
    return statistics.median(values) if values else None


def rate(hit: int, of: int) -> dict[str, Any]:
    return {"hit": hit, "of": of, "rate": hit / of if of else None}


# --------------------------------------------------------------------------- summary


def _source_rates(rows: Sequence[dict[str, Any]], key: str) -> dict[str, Any]:
    sources = [row[key] for row in rows if row.get(key)]
    pages = [s for s in sources if s["kind"] == "pages"]
    no_source = [s for s in sources if s["kind"] in ("none", "optional")]
    return {
        "doc": rate(sum(1 for s in pages if s["doc_match"] is True), len(pages)),
        "page": rate(sum(1 for s in pages if s["page_match"] is True), len(pages)),
        "no_source_ok": rate(sum(1 for s in no_source if s["no_source_ok"] is True), len(no_source)),
        "not_parsed": [row["id"] for row in rows if row.get(key) and row[key]["kind"] == "not_parsed"],
    }


def _retrieval_rates(rows: Sequence[dict[str, Any]]) -> dict[str, Any]:
    """Retrieval hit over rows where it is available (an expected page and a non-empty `retrieved`)."""
    scores = [row["retrieval"] for row in rows if row.get("retrieval")]
    known = [r for r in scores if r["page_in_context"] is not None]
    return {
        "doc": rate(sum(1 for r in known if r["doc_in_context"]), len(known)),
        "page": rate(sum(1 for r in known if r["page_in_context"]), len(known)),
        "not_available": len(rows) - len(known),
    }


def summarize(rows: Sequence[dict[str, Any]], *, kind: str, percentile_q: float) -> dict[str, Any]:
    """Overall numbers of one run from its per-question metric rows."""
    clean = [row for row in rows if not row.get("error")]
    times = [float(row["response_time_s"]) for row in clean]
    stages: dict[str, list[float]] = {}
    for row in clean:
        for stage, seconds in (row.get("timings") or {}).items():
            stages.setdefault(stage, []).append(float(seconds))

    summary: dict[str, Any] = {
        "questions": len(rows),
        "errors": sum(1 for row in rows if row.get("error")),
        "error_ids": [row["id"] for row in rows if row.get("error")],
        "language": rate(
            sum(1 for row in rows if row.get("language_match") is True),
            sum(1 for row in rows if row.get("language_match") is not None),
        ),
        "question_language_disagreements": [row["id"] for row in rows if row.get("question_language_disagrees")],
        "retrieval": _retrieval_rates(rows),
        "time": {
            # Rows with an error are not timed: a call that failed fast would flatter the numbers.
            "n": len(times),
            "median_s": median(times),
            "percentile": percentile_q,
            "percentile_s": percentile(times, percentile_q),
            "stage_medians_s": {stage: median(values) for stage, values in stages.items()},
        },
    }
    if kind == "main":
        status_known = [row for row in rows if row.get("status_match") is not None]
        present = sum(row.get("must_have_present", 0) for row in rows)
        total = sum(row.get("must_have_total", 0) for row in rows)
        unjudged = sum(row.get("must_have_unjudged", 0) for row in rows)
        scored = [row["must_have_score"] for row in rows if row.get("must_have_score") is not None]
        not_scored = [row for row in rows if row.get("must_not_violations") is not None]
        summary.update(
            status_match=rate(sum(1 for row in status_known if row["status_match"]), len(status_known)),
            status_unknown_ids=[row["id"] for row in rows if row.get("status_match") is None],
            must_have={
                **rate(present, total - unjudged),
                "unjudged": unjudged,
                "total": total,
                "mean_question_score": statistics.fmean(scored) if scored else None,
                "questions_scored": len(scored),
                "optional": rate(
                    sum(row.get("optional_present", 0) for row in rows), sum(row.get("optional_total", 0) for row in rows)
                ),
            },
            must_not={
                "violations": sum(row["must_not_violations"] for row in not_scored),
                "questions_with_violation": sum(1 for row in not_scored if row["must_not_violations"] > 0),
                "questions_scored": len(not_scored),
                "items_unjudged": sum(row.get("must_not_unjudged", 0) for row in rows),
            },
            source=_source_rates(rows, "source"),
        )
    else:
        counts = {"agrees": 0, "partly": 0, "disagrees": 0, "not_available": 0}
        for row in rows:
            counts[row["agreement"] if row.get("agreement") in counts else "not_available"] += 1
        summary.update(
            agreement={**counts, "of": len(rows), "agrees_rate": counts["agrees"] / len(rows) if rows else None},
            reviewed_source=_source_rates(rows, "reviewed_source"),
        )
    return summary


# --------------------------------------------------------------------------- formatting


def _fmt_rate(value: dict[str, Any]) -> str:
    if not value or not value.get("of"):
        return NA
    return f"{value['hit']}/{value['of']} ({value['rate'] * PERCENT:.0f}%)"


def _fmt_s(value: float | None) -> str:
    return NA if value is None else f"{value:.2f} s"


def _yes_no(value: bool | None) -> str:
    return "-" if value is None else ("yes" if value else "NO")


def _pass_fail(value: bool | None) -> str:
    return "-" if value is None else ("pass" if value else "FAIL")


def _table(header: Sequence[str], body: Sequence[Sequence[str]]) -> str:
    widths = [max(len(str(cell)) for cell in column) for column in zip(header, *body)] if body else [len(h) for h in header]
    lines = ["  ".join(str(cell).ljust(width) for cell, width in zip(header, widths)).rstrip()]
    lines.append("  ".join("-" * width for width in widths))
    lines.extend("  ".join(str(cell).ljust(width) for cell, width in zip(row, widths)).rstrip() for row in body)
    return "\n".join(lines)


def metric_lines(summary: dict[str, Any]) -> list[tuple[str, str]]:
    """(metric, value) pairs for the metric table."""
    lines: list[tuple[str, str]] = []
    if "status_match" in summary:
        unknown = summary["status_unknown_ids"]
        lines.append(("Status match", _fmt_rate(summary["status_match"]) + (f"; not available: {', '.join(unknown)}" if unknown else "")))
        mh = summary["must_have"]
        mean = mh["mean_question_score"]
        lines.append(
            (
                "Must-have facts present",
                f"{_fmt_rate(mh)}; {mh['unjudged']} not judged; mean per question "
                f"{NA if mean is None else f'{mean:.2f}'} over {mh['questions_scored']} questions",
            )
        )
        if mh["optional"]["of"]:
            lines.append(("Optional facts present (not scored)", _fmt_rate(mh["optional"])))
        mn = summary["must_not"]
        lines.append(
            (
                "Must-not-say violations",
                f"{mn['violations']} in {mn['questions_with_violation']} of {mn['questions_scored']} scored questions"
                + (f"; {mn['items_unjudged']} items not judged" if mn["items_unjudged"] else ""),
            )
        )
        src = summary["source"]
        lines.append(("Source: expected document cited", _fmt_rate(src["doc"])))
        lines.append(("Source: expected document and page cited", _fmt_rate(src["page"])))
        lines.append(("No source expected: cited none (or only the named page)", _fmt_rate(src["no_source_ok"])))
        lines.append(("Source of truth not parsed", ", ".join(src["not_parsed"]) or "none"))
    if "agreement" in summary:
        ag = summary["agreement"]
        lines.append(
            (
                "Agreement with reviewed answer",
                f"agrees {ag['agrees']}, partly {ag['partly']}, disagrees {ag['disagrees']}, "
                f"not available {ag['not_available']} (of {ag['of']})",
            )
        )
        src = summary["reviewed_source"]
        lines.append(("Reviewed-answer source: document cited", _fmt_rate(src["doc"])))
        lines.append(("Reviewed-answer source: document and page cited", _fmt_rate(src["page"])))
        lines.append(("Reviewed-answer source not parsed", ", ".join(src["not_parsed"]) or "none"))
    if "retrieval" in summary:
        ret = summary["retrieval"]
        label = "reviewed-answer page" if "agreement" in summary else "expected page"
        lines.append((f"Retrieval hit: {label}'s document in context", _fmt_rate(ret["doc"])))
        lines.append(
            (
                f"Retrieval hit: {label} in context",
                f"{_fmt_rate(ret['page'])}; not available for {ret['not_available']} questions",
            )
        )
    lines.append(("Answer language = question language", _fmt_rate(summary["language"])))
    disagree = summary["question_language_disagreements"]
    lines.append(("Detected question language differs from column", ", ".join(disagree) or "none"))
    tm = summary["time"]
    lines.append(
        (
            "Response time",
            f"median {_fmt_s(tm['median_s'])}, p{tm['percentile']:g} {_fmt_s(tm['percentile_s'])} (n={tm['n']})",
        )
    )
    if tm["stage_medians_s"]:
        lines.append(("Stage medians", ", ".join(f"{k} {_fmt_s(v)}" for k, v in tm["stage_medians_s"].items())))
    if summary.get("warm_up_s") is not None:
        lines.append(("Warm-up (not counted)", _fmt_s(summary["warm_up_s"])))
    lines.append(("Errors", f"{summary['errors']}" + (f": {', '.join(summary['error_ids'])}" if summary["error_ids"] else "")))
    if summary.get("judge_failures"):
        lines.append(("Judge calls that failed (verdict n/a)", str(summary["judge_failures"])))
    return lines


def _source_cells(source: dict[str, Any] | None) -> tuple[str, str, str]:
    if not source:
        return "-", "-", "-"
    if source["kind"] == "not_parsed":
        return "n/p", "n/p", "-"
    if source["kind"] == "pages":
        return _yes_no(source["doc_match"]), f"{_yes_no(source['page_match'])} {source['pages_hit']}/{source['pages_expected']}", "-"
    return "-", "-", _yes_no(source["no_source_ok"])


def _retrieval_cell(retrieval: dict[str, Any] | None) -> str:
    """'page', 'doc' (document but not the page), 'no', or '-' when not available."""
    if not retrieval or retrieval.get("page_in_context") is None:
        return "-"
    if retrieval["page_in_context"]:
        return "page"
    return "doc" if retrieval["doc_in_context"] else "no"


def per_question_table(rows: Sequence[dict[str, Any]], *, test_run: bool) -> str:
    body: list[list[str]] = []
    if rows and "status_match" in rows[0]:
        if test_run:
            header = ["id", "status", "must-have", "must-not", "doc", "page", "no-src", "in-ctx", "lang", "seconds"]
        else:
            header = [
                "id", "expected", "actual", "status", "must-have", "must-not", "doc", "page", "no-src", "in-ctx", "lang", "seconds"
            ]
        for row in rows:
            must_have = (
                f"{row['must_have_present']}/{row['must_have_total']}" + ("?" if row["must_have_unjudged"] else "")
                if row["must_have_total"]
                else "-"
            )
            must_not = NA if row["must_not_violations"] is None else str(row["must_not_violations"])
            doc, page, no_src = _source_cells(row.get("source"))
            if test_run:
                doc, page, no_src = (
                    _pass_fail(row["source"]["doc_match"]) if row["source"]["kind"] == "pages" else "-",
                    _pass_fail(row["source"]["page_match"]) if row["source"]["kind"] == "pages" else "-",
                    _pass_fail(row["source"]["no_source_ok"]) if row["source"]["kind"] in ("none", "optional") else "-",
                )
                body.append(
                    [row["id"], _pass_fail(row["status_match"]), must_have, must_not, doc, page, no_src,
                     _retrieval_cell(row.get("retrieval")), _pass_fail(row["language_match"]), f"{row['response_time_s']:.2f}"]
                )
            else:
                body.append(
                    [row["id"], row["expected_result"] or "-", row["status"], _yes_no(row["status_match"]), must_have,
                     must_not, doc, page, no_src, _retrieval_cell(row.get("retrieval")), row["language_answer"] or "-",
                     f"{row['response_time_s']:.2f}"]
                )
    else:
        header = ["id", "actual", "agreement", "doc", "page", "in-ctx", "lang", "seconds"]
        for row in rows:
            doc, page, _ = _source_cells(row.get("reviewed_source"))
            agreement = row.get("agreement") or NA
            lang = _pass_fail(row["language_match"]) if test_run else (row["language_answer"] or "-")
            body.append(
                [row["id"], row["status"], agreement, doc, page, _retrieval_cell(row.get("retrieval")), lang,
                 f"{row['response_time_s']:.2f}"]
            )
    return _table(header, body)


def format_console(summary: dict[str, Any], rows: Sequence[dict[str, Any]], *, test_run: bool) -> str:
    metrics = _table(["metric", "result"], [list(pair) for pair in metric_lines(summary)])
    parts = ["", metrics, "", per_question_table(rows, test_run=test_run)]
    if test_run:
        parts.append("\nTEST set: reported only. Do not use this result to change prompts, code or settings.")
    return "\n".join(parts)


# --------------------------------------------------------------------------- summary.md


def _md_escape(text: str) -> str:
    return text.replace("|", "\\|").replace("\n", " ")


def _md_table(header: Sequence[str], body: Sequence[Sequence[str]]) -> str:
    lines = ["| " + " | ".join(header) + " |", "|" + "|".join("---" for _ in header) + "|"]
    lines.extend("| " + " | ".join(_md_escape(str(cell)) for cell in row) + " |" for row in body)
    return "\n".join(lines)


def _quote(text: str) -> str:
    return "\n".join(f"> {line}" if line else ">" for line in (text or "(empty)").splitlines())


def _verdict_lines(entries: Sequence[dict[str, Any]], *, true_word: str, false_word: str) -> list[str]:
    lines = []
    for entry in entries:
        value = entry["value"]
        mark = NA if value is None else (true_word if value else false_word)
        optional = " (optional)" if entry.get("optional") else ""
        reason = entry.get("reason") or entry.get("error") or ""
        lines.append(f"- [{mark}] {entry['item']}{optional}" + (f": {reason}" if reason else ""))
    return lines


def _retrieval_md(retrieval: dict[str, Any] | None) -> str:
    if not retrieval or retrieval.get("page_in_context") is None:
        count = retrieval.get("retrieved", 0) if retrieval else 0
        return f"**Expected page in the context:** not available ({count} pages retrieved)"
    return (
        f"**Expected page in the context:** {retrieval['pages_in_context']}/{retrieval['pages_expected']} expected pages, "
        f"document {'yes' if retrieval['doc_in_context'] else 'no'} ({retrieval['retrieved']} pages retrieved)"
    )


def write_summary_md(
    path: Path,
    summary: dict[str, Any],
    rows: Sequence[dict[str, Any]],
    items: Sequence[EvalItem],
    answered: Sequence[AnsweredQuestion],
    *,
    test_run: bool,
) -> None:
    """A page a person reads: metrics, the per-question table and, except for the test set, every answer."""
    git = summary.get("git") or {}
    lines = [f"# Eval run {summary.get('run', '')}", ""]
    if test_run:
        lines += [
            "**TEST SET RUN.** Reported only; never used for tuning (PRD hard rule 6). This page holds no question "
            "text, answer or expected answer.",
            "",
        ]
    lines += [
        f"- Set: {summary.get('set')} ({summary.get('questions')} questions)",
        f"- Flags: `{summary.get('flags') or '(defaults)'}`",
        f"- Git commit: {git.get('commit') or NA}" + (" (working tree had uncommitted changes)" if git.get("dirty") else ""),
        f"- Judge: {summary.get('judge_calls', 0)} calls, {summary.get('judge_s', 0):.1f} s",
        "",
        "## Metrics",
        "",
        _md_table(["metric", "result"], metric_lines(summary)),
        "",
        "## Per question",
        "",
        "```",
        per_question_table(rows, test_run=test_run),
        "```",
        "",
    ]
    if not test_run:
        lines += [
            "## Answers to read by hand",
            "",
            "PRD 11: look at five answers by hand after every larger change. Do not trust the judge alone.",
            "",
        ]
        for item, one, row in zip(items, answered, rows):
            result = one.result
            lines.append(f"### {item.id} ({row['status']}, {row['response_time_s']:.2f} s)")
            lines.append("")
            lines.append(f"**Question** ({item.language or '?'}):")
            lines.append(_quote(item.question))
            lines.append("")
            if one.error:
                lines.append(f"**Error:** {one.error}")
                lines.append("")
            lines.append("**Answer:**")
            lines.append(_quote(result.answer if result else ""))
            lines.append("")
            lines.append("**Sources cited:**")
            sources = result.sources if result is not None else []
            lines.extend(f"- {source}" for source in sources or ["none"])
            lines.append("")
            if "status_match" in row:
                lines.append(f"**Expected** ({item.expected_result}):")
                lines.append(_quote(item.expected_answer))
                lines.append("")
                lines.append("**Must-have facts:**")
                lines.extend(_verdict_lines(row["must_have"], true_word="present", false_word="MISSING"))
                lines.append("")
                lines.append("**Must not say:**")
                lines.extend(_verdict_lines(row["must_not"], true_word="VIOLATED", false_word="ok"))
                lines.append("")
                lines.append(f"**Source of truth:** {item.source_of_truth}")
                lines.append(f"**Parsed as:** {row['source']['parsed']}")
                lines.append(_retrieval_md(row.get("retrieval")))
            else:
                lines.append("**Reviewed answer:**")
                lines.append(_quote(item.reviewed_answer))
                lines.append("")
                lines.append(f"**Agreement:** {row.get('agreement') or NA}: {row.get('agreement_reason') or row.get('agreement_error') or ''}")
                lines.append(f"**Sources named in the reviewed answer, parsed as:** {row['reviewed_source']['parsed']}")
                lines.append(_retrieval_md(row.get("retrieval")))
            lines.append("")
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


# --------------------------------------------------------------------------- comparing runs


@dataclass
class RunInfo:
    name: str
    path: Path
    config: dict[str, Any]
    summary: dict[str, Any] | None  # None for a run that did not finish


def _read_json(path: Path) -> dict[str, Any] | None:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    return data if isinstance(data, dict) else None


def load_run(path: Path) -> RunInfo:
    config = _read_json(path / "config.json")
    if config is None:
        raise ValueError(f"{path} is not an eval run (no readable config.json).")
    return RunInfo(name=path.name, path=path, config=config, summary=_read_json(path / "summary.json"))


def list_runs(eval_root: Path) -> list[RunInfo]:
    """Saved runs under `eval_root`, oldest first (run names start with a timestamp)."""
    if not eval_root.is_dir():
        return []
    return [load_run(p) for p in sorted(eval_root.iterdir()) if p.is_dir() and (p / "config.json").is_file()]


def resolve_run(name: str, eval_root: Path) -> Path:
    """A run by directory path, exact name, or unique name prefix."""
    direct = Path(name)
    if direct.is_dir() and (direct / "config.json").is_file():
        return direct
    exact = eval_root / name
    if exact.is_dir():
        return exact
    matches = [run.path for run in list_runs(eval_root) if run.name.startswith(name)]
    if len(matches) == 1:
        return matches[0]
    if not matches:
        raise ValueError(f"No eval run named {name!r} under {eval_root}. See `sfs eval --list`.")
    raise ValueError(f"{name!r} matches several runs: {', '.join(p.name for p in matches)}.")


def _seed_note(config: dict[str, Any]) -> str:
    """" (seed N)" for a probe run made with another seed than the fixed one, else ""."""
    if config.get("set_kind") != "probes":
        return ""
    from sfs_assistant.eval.probes import SEED  # probes.py imports this module

    seed = (config.get("sample") or {}).get("seed")
    return f" (seed {seed})" if seed is not None and seed != SEED else ""


def _comparison_rows(run: RunInfo) -> dict[str, str]:
    s = run.summary
    git = run.config.get("git") or {}
    commit = (git.get("commit") or NA)[:8] + ("+dirty" if git.get("dirty") else "")
    base = {
        "set": run.config.get("set", NA) + (" (TEST)" if run.config.get("test_run") else "") + _seed_note(run.config),
        "flags": run.config.get("flags") or "(defaults)",
        "commit": commit,
    }
    if s is None:
        return {**base, "questions": "incomplete run"}
    if s.get("set_kind") == "lookup":
        from sfs_assistant.eval.lookup import comparison_rows  # lookup.py imports this module

        return {**base, **comparison_rows(s)}
    tm = s["time"]
    values = {
        **base,
        "questions": str(s["questions"]),
        "errors": str(s["errors"]),
        "status match": _fmt_rate(s.get("status_match", {})),
        "must-have facts": _fmt_rate(s.get("must_have", {})),
        "must-not violations": str(s["must_not"]["violations"]) if "must_not" in s else NA,
        "source document": _fmt_rate(s.get("source", {}).get("doc", {})),
        "source page": _fmt_rate(s.get("source", {}).get("page", {})),
        "no source ok": _fmt_rate(s.get("source", {}).get("no_source_ok", {})),
        "agreement (agrees)": f"{s['agreement']['agrees']}/{s['agreement']['of']}" if "agreement" in s else NA,
        "reviewed page": _fmt_rate(s.get("reviewed_source", {}).get("page", {})),
        "retrieval document": _fmt_rate(s.get("retrieval", {}).get("doc", {})),
        "retrieval page": _fmt_rate(s.get("retrieval", {}).get("page", {})),
        "language": _fmt_rate(s["language"]),
        "median time": _fmt_s(tm["median_s"]),
        f"p{tm['percentile']:g} time": _fmt_s(tm["percentile_s"]),
    }
    for stage, seconds in tm.get("stage_medians_s", {}).items():
        values[f"median {stage}"] = _fmt_s(seconds)
    return values


def compare_runs(paths: Sequence[Path]) -> str:
    """Runs side by side: one column per run, one row per metric."""
    runs = [load_run(path) for path in paths]
    columns = [_comparison_rows(run) for run in runs]
    metrics: list[str] = []
    for column in columns:
        metrics.extend(key for key in column if key not in metrics)
    body = [[metric, *(column.get(metric, NA) for column in columns)] for metric in metrics]
    table = _table(["metric", *(run.name for run in runs)], body)
    lookups = [run for run in runs if run.summary is not None and run.summary.get("set_kind") == "lookup"]
    if len(lookups) >= 2:
        from sfs_assistant.eval.lookup import format_paired

        table += "\n\n" + format_paired([run.name for run in lookups], [run.path for run in lookups])
    judged = [run for run in runs if run.summary is not None and run.summary.get("set_kind") in ("main", "extra")]
    for other in judged[1:]:
        if other.config.get("set") == judged[0].config.get("set"):
            table += "\n\n" + format_paired_judged(judged[0], other)
    return table


# --------------------------------------------------------------------------- paired view of judged runs

# Per question: (label, how to read it from a metrics row, True when a higher value is better).
# None means the field does not apply to the question; seconds are shown but never decide better or worse.
_AGREEMENT_RANK = {"disagrees": 0, "partly": 1, "agrees": 2}  # extra set: agreement with the reviewed answer

_PAIRED_FIELDS: list[tuple[str, Any, bool]] = [
    ("failed", lambda r: r.get("failed"), False),
    ("status", lambda r: r.get("status_match"), True),
    ("agreement", lambda r: _AGREEMENT_RANK.get(r.get("agreement")) if r.get("agreement") else None, True),
    ("must-have", lambda r: r.get("must_have_score"), True),
    ("must-not", lambda r: r.get("must_not_violations"), False),
    ("source page", lambda r: (r.get("source") or r.get("reviewed_source") or {}).get("page_match"), True),
    ("page in context", lambda r: (r.get("retrieval") or {}).get("page_in_context"), True),
]


def read_metrics(run_dir: Path) -> dict[str, dict[str, Any]]:
    """Question id to metrics row, from a saved run's metrics.jsonl."""
    path = run_dir / "metrics.jsonl"
    if not path.is_file():
        return {}
    rows = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
    return {row["id"]: row for row in rows}


def _show(value: Any) -> str:
    if value is None:
        return NA
    if isinstance(value, bool):
        return "yes" if value else "no"
    if isinstance(value, float):
        return f"{value:.2f}"
    return str(value)


def compare_question(a: dict[str, Any], b: dict[str, Any]) -> tuple[str, list[str]]:
    """'same', 'better A', 'better B' or 'mixed' over the quality fields, and the fields that differ ('status: yes→no')."""
    a_better = b_better = False
    changes: list[str] = []
    for label, read, higher_is_better in _PAIRED_FIELDS:
        va, vb = read(a), read(b)
        if va == vb:
            continue
        if label == "agreement":
            changes.append(f"{label}: {a.get('agreement') or NA}→{b.get('agreement') or NA}")
        else:
            changes.append(f"{label}: {_show(va)}→{_show(vb)}")
        if va is None or vb is None:
            continue
        if (va > vb) == higher_is_better:
            a_better = True
        else:
            b_better = True
    outcome = "mixed" if a_better and b_better else "better A" if a_better else "better B" if b_better else "same"
    return outcome, changes


def paired_judged(a_rows: dict[str, dict[str, Any]], b_rows: dict[str, dict[str, Any]]) -> dict[str, Any]:
    common = [key for key in a_rows if key in b_rows]
    outcomes: dict[str, int] = {"better A": 0, "better B": 0, "mixed": 0, "same": 0}
    differing: list[tuple[str, str, list[str]]] = []
    for key in common:
        outcome, changes = compare_question(a_rows[key], b_rows[key])
        outcomes[outcome] += 1
        if changes:
            differing.append((key, outcome, changes))
    return {"paired": len(common), "outcomes": outcomes, "differing": differing,
            "only_a": len(a_rows.keys() - b_rows.keys()), "only_b": len(b_rows.keys() - a_rows.keys())}  # fmt: skip


def format_paired_judged(a: RunInfo, b: RunInfo) -> str:
    """Questions of two runs of one set side by side: what differs, and which run did better on each."""
    a_rows, b_rows = read_metrics(a.path), read_metrics(b.path)
    result = paired_judged(a_rows, b_rows)
    o = result["outcomes"]
    head = (
        f"Paired questions, A={a.name}  B={b.name}: {result['paired']} paired; better in A {o['better A']}, "
        f"better in B {o['better B']}, mixed {o['mixed']}, same {o['same']}"
        f" (only in A {result['only_a']}, only in B {result['only_b']}). Seconds never decide better or worse."
    )
    if not result["differing"]:
        return head + "\nNo question differs in failure, status, agreement, facts, must-not, source page or page in context."
    body = [
        [key, outcome, "; ".join(changes),
         f"{_fmt_s(a_rows[key].get('response_time_s'))} / {_fmt_s(b_rows[key].get('response_time_s'))}"]
        for key, outcome, changes in result["differing"]
    ]  # fmt: skip
    return head + "\n" + _table(["id", "outcome", "A→B", "seconds A / B"], body)


def format_run_list(runs: Sequence[RunInfo]) -> str:
    """One line per saved run."""
    if not runs:
        return "No saved eval runs."
    body = []
    for run in runs:
        c = _comparison_rows(run)
        body.append(
            [run.name, c["set"], c["flags"], c["commit"], c.get("questions", NA), c.get("status match", NA),
             c.get("must-have facts", NA),
             # An extra-set run has no Source of truth: its page column is the reviewed-answer page match.
             c.get("reviewed page", NA) if c.get("source page", NA) == NA else c["source page"], c.get("language", NA),
             c.get("median time", NA), next((v for k, v in c.items() if k.startswith("p") and k.endswith(" time")), NA)]
        )
    return _table(["run", "set", "flags", "commit", "n", "status", "must-have", "page", "lang", "median", "p-time"], body)


__all__ = [
    "RunInfo",
    "compare_question",
    "compare_runs",
    "format_paired_judged",
    "paired_judged",
    "read_metrics",
    "format_console",
    "format_run_list",
    "list_runs",
    "load_run",
    "median",
    "metric_lines",
    "per_question_table",
    "percentile",
    "rate",
    "resolve_run",
    "summarize",
    "write_summary_md",
]
