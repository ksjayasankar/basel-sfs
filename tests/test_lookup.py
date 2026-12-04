"""Table lookup check (eval/lookup.py): question drawing, exact-match scoring, runs and paired comparison.

All data is synthetic: a small index built by tests/test_search.py with invented article numbers.
"""

from __future__ import annotations

import json
import sqlite3
import threading
from pathlib import Path

import pytest

from sfs_assistant.answer.schema import AnswerResult, Citation, RetrievedPage
from sfs_assistant.config import ConfigError, Settings, _validate_settings
from sfs_assistant.eval.lookup import (
    LookupQuestion,
    code_spans,
    eligible_entries,
    make_questions,
    numbers_in,
    paired_counts,
    run_lookup,
    score_answer,
)
from sfs_assistant.eval.report import compare_runs, format_run_list, list_runs
from sfs_assistant.retrieval.normalize import normalize_code
from sfs_assistant.store import DB_FILE, Index
from tests import test_search
from tests.test_search import SyntheticIndex, build_synthetic_index, make_settings

NUMBERS = {
    "2156413": ("AB6.1", "300", "AB-6,1×300", ("sheet_ab", 2)),
    "2154925": ("AB6.1", "35", "AB-6,1×35", ("sheet_ab", 2)),
    "2154926": ("AB6.1", "35B", "AB-6,1×35-B", ("sheet_ab", 2)),
    "3300001": ("CD48", "20", "CD-48×20", ("sheet_cd", 1)),  # also listed for a second product below
    "3300002": ("CD48", "30", "CD-48×30", ("sheet_cd", 1)),
    "3300009": ("CD48", "30", "CD-48 × 30", ("sheet_cd", 2)),  # same code with size as 3300002
    "3300003": ("CD48", None, "CD-48", ("sheet_cd", 1)),  # no size
    "3300004": ("CD48", "40", "CD-48×40", ("sheet_cd", 1)),
    "4400001": ("QX9", "10", "QX-9×10", ("catalogue", 3)),  # not a product sheet
}


def lookup_settings(overrides: str = "") -> Settings:
    base = "eval.lookup_count=8,eval.lookup_max_per_product=2,eval.lookup_workers=3"
    return make_settings(f"{base},{overrides}" if overrides else base)


@pytest.fixture
def lookup_index(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> SyntheticIndex:
    monkeypatch.setattr(test_search, "ARTICLE_NUMBERS", NUMBERS)
    settings = lookup_settings()
    built = build_synthetic_index(tmp_path / "index", settings)
    conn = sqlite3.connect(built.index.index_dir / DB_FILE)
    conn.execute(
        "INSERT INTO article_numbers VALUES (?,?,?,?,?,?,?,?)",
        ("3300001", "AB6.1", "20", "AB-6,1×20", built.doc_ids["sheet_ab"], 2, built.row("sheet_ab", 2), "product_sheet"),
    )
    conn.commit()
    conn.close()
    return SyntheticIndex(Index.open(built.index.index_dir, settings), built.rows, built.doc_ids)


# --------------------------------------------------------------------------- drawing questions


def test_eligible_numbers_and_reasons(lookup_index: SyntheticIndex) -> None:
    eligible, skipped = eligible_entries(lookup_index.index, ["product_sheet"])
    assert sorted(e.number for e in eligible) == ["2154925", "2154926", "2156413", "3300004"]
    assert skipped == {"several products": 1, "no size": 1, "code with size not unique": 2, "document type": 1}


def test_questions_are_seeded_capped_per_product_and_spread_over_cells(lookup_index: SyntheticIndex) -> None:
    settings = lookup_settings()
    questions, sample = make_questions(lookup_index.index, settings)
    again, _ = make_questions(lookup_index.index, settings)
    assert [q.id for q in questions] == [q.id for q in again]
    assert (sample.eligible, sample.eligible_products, sample.questions) == (4, 2, 3)
    per_product = {key: sum(1 for q in questions if q.product_key == key) for key in ("AB6.1", "CD48")}
    assert per_product == {"AB6.1": 2, "CD48": 1}  # cap of 2 per product
    assert len({(q.shape, q.language) for q in questions}) == 3  # one question per cell at most (quota 1)
    for q in questions:
        wording = settings.eval.lookup_questions[q.shape][q.language]
        assert q.question == wording.format(number=q.number, code=q.display)
        assert q.expected == (q.display if q.shape == "product_of_number" else q.number)
        assert q.id == f"L-{q.number}-{q.shape}-{q.language}"


def test_neighbours_are_the_same_table_and_the_same_product(lookup_index: SyntheticIndex) -> None:
    questions, _ = make_questions(lookup_index.index, lookup_settings("eval.lookup_max_per_product=3"))
    q = next(q for q in questions if q.number == "2156413")
    # Same page: the other AB rows and the second product's row for 3300001.
    assert sorted(q.neighbour_numbers) == ["2154925", "2154926", "3300001"]
    assert sorted(q.neighbour_displays) == ["AB-6,1×20", "AB-6,1×35", "AB-6,1×35-B"]


def test_another_seed_draws_another_order(lookup_index: SyntheticIndex) -> None:
    one = [q.id for q in make_questions(lookup_index.index, lookup_settings("eval.lookup_seed=1"))[0]]
    other = [q.id for q in make_questions(lookup_index.index, lookup_settings("eval.lookup_seed=2"))[0]]
    assert one != other


def test_wordings_need_their_placeholder() -> None:
    settings = make_settings()
    data = settings.model_dump(mode="json")
    data["eval"]["lookup_questions"] = {"product_of_number": {"en": "Which product?"}, "number_of_product": {"en": "{code}?"}}
    with pytest.raises(ConfigError, match="must contain"):
        _validate_settings(data, env=settings.env, source="test")


# --------------------------------------------------------------------------- scoring


def question(shape: str, expected_display: str = "AB-6,1×300", number: str = "2156413") -> LookupQuestion:
    return LookupQuestion(
        id="q", shape=shape, language="en", question="?", number=number, display=expected_display,  # type: ignore[arg-type]
        expected=expected_display if shape == "product_of_number" else number, product_key="AB6.1", size="300", doc_id=1, page=2,
        title="Sheet", neighbour_numbers=["2154925", "2154926"], neighbour_displays=["AB-6,1×35", "AB-6,1×35-B"],
    )  # fmt: skip


@pytest.mark.parametrize(
    "answer",
    [
        "Article number 2156413 is the AB-6,1×300.",
        "Es handelt sich um die AB-6.1 x 300 (Länge 300 mm).",
        "C'est le AB 6,1 × 300.",
        "ab-6,1×300",
    ],
)
def test_product_answers_that_state_the_expected_code(answer: str) -> None:
    score = score_answer(question("product_of_number"), answer)
    assert score.correct and not score.wrong_row


@pytest.mark.parametrize(
    "answer",
    [
        "It is the AB-6,1×300-B.",  # glued to a further code part: another code
        "It is the AB-6,1 in length 300 mm.",  # not the code with its size
        "It is the XAB-6,1×300.",
        "It is the AB-6,1×3000.",
    ],
)
def test_product_answers_that_do_not_state_it(answer: str) -> None:
    assert not score_answer(question("product_of_number"), answer).expected_stated


def test_a_neighbouring_row_makes_the_answer_wrong() -> None:
    score = score_answer(question("product_of_number"), "Either AB-6,1×300 or AB-6,1×35.")
    assert (score.expected_stated, score.correct, score.wrong_row, score.neighbours_stated) == (True, False, True, ["AB-6,1×35"])
    # 'AB-6,1×35-B' is a neighbour of its own; the size-35 code inside it is not stated.
    assert score_answer(question("product_of_number"), "AB-6,1×300; see also AB-6,1×35-B").neighbours_stated == ["AB-6,1×35-B"]


def test_number_answers() -> None:
    q = question("number_of_product")
    assert score_answer(q, "The article number is 2156413.").correct
    assert score_answer(q, "Artikelnummer: 2 156 413").correct
    assert score_answer(q, "Numéro d'article 2'156'413.").correct
    assert not score_answer(q, "The article number is 21564130.").expected_stated
    wrong = score_answer(q, "2154925 (or 2156413)")
    assert (wrong.correct, wrong.wrong_row, wrong.neighbours_stated) == (False, True, ["2154925"])


def test_code_spans_are_whole_tokens() -> None:
    spans = code_spans("Use AB-6,1×35-B, not AB-6,1×35. Length 4,8 mm.")
    assert normalize_code("AB-6,1×35-B") in spans and normalize_code("AB-6,1×35") in spans
    assert normalize_code("6,1×35") not in spans  # starts glued to 'AB-'
    assert numbers_in("Nr. 2 154 925 und 2156413", frozenset({"2154925", "2156413"})) == ["2156413", "2154925"]


# --------------------------------------------------------------------------- runs


def fake_answer_for(questions: list[LookupQuestion], *, wrong: set[str], fail: set[str], seen: set[int]):  # type: ignore[no-untyped-def]
    by_text = {q.question: q for q in questions}

    def answer(text: str) -> AnswerResult:
        seen.add(threading.get_ident())
        q = by_text[text]
        if q.id in fail:
            raise RuntimeError("gateway down")
        value = q.expected
        if q.id in wrong:
            value = q.neighbour_numbers[0] if q.shape == "number_of_product" else (q.neighbour_displays or ["?"])[0]
        cite = Citation(doc_id=q.doc_id, title=q.title, language="en", version=None, page=q.page, text=f"{q.title}, p. {q.page}")
        return AnswerResult(
            question=text, language=q.language, status="answer", answer=f"Answer: {value}.", citations=[cite],
            sources=[cite.text], confidence="high", timings={"rerank": 1.0, "generate": 2.0}, completion_tokens=40,
            retrieved=[RetrievedPage(doc_id=q.doc_id, title=q.title, page=q.page)],
        )  # fmt: skip

    return answer


def test_run_saves_scores_and_compares(lookup_index: SyntheticIndex, tmp_path: Path) -> None:
    settings = lookup_settings("eval.lookup_max_per_product=3")
    questions, _ = make_questions(lookup_index.index, settings)
    assert len(questions) == 4
    first, second, third = questions[0].id, questions[1].id, questions[2].id
    lines: list[str] = []
    seen: set[int] = set()
    run_a = run_lookup(index=lookup_index.index, settings=settings, flags=None, out_root=tmp_path / "eval", echo=lines.append,
                       answer_fn=fake_answer_for(questions, wrong={first}, fail={second}, seen=seen))  # fmt: skip
    s = run_a.summary
    assert s["accuracy"] == {"hit": 2, "of": 4, "rate": 0.5}
    assert s["wrong_row"]["hit"] == 1 and s["errors"] == 1
    assert s["citation_hit"] == {"hit": 3, "of": 4, "rate": 0.75}
    assert sum(v["of"] for v in s["by_language"].values()) == 4 and sum(v["of"] for v in s["by_shape"].values()) == 4
    assert s["time"]["stage_medians_s"] == {"rerank": 1.0, "generate": 2.0}
    assert "not response-time measurements" in "\n".join(lines)
    for name in ("config.json", "questions.jsonl", "answers.jsonl", "metrics.jsonl", "summary.json", "summary.md"):
        assert (run_a.run_dir / name).is_file()
    config = json.loads((run_a.run_dir / "config.json").read_text())
    assert config["set_kind"] == "lookup" and "commit" in config["git"] and config["index"]["documents"] == 7
    row = next(r for r in run_a.rows if r["id"] == first)
    assert row["wrong_row"] and not row["correct"] and row["completion_tokens"] == 40

    run_b = run_lookup(index=lookup_index.index, settings=settings, flags="use_bm25=false", out_root=tmp_path / "eval",
                       echo=lambda _: None, answer_fn=fake_answer_for(questions, wrong={third}, fail=set(), seen=seen))  # fmt: skip
    text = compare_runs([run_a.run_dir, run_b.run_dir])
    assert "lookup correct" in text and "2/4" in text
    # first: wrong in A, right in B; second: failed in A, right in B; third: right in A, wrong in B.
    assert "Paired lookup questions" in text
    counts = paired_counts({r["id"]: r["correct"] for r in run_a.rows}, {r["id"]: r["correct"] for r in run_b.rows})
    assert (counts["right_a_wrong_b"], counts["wrong_a_right_b"], counts["paired"]) == (1, 2, 4)
    listed = format_run_list(list_runs(tmp_path / "eval")).splitlines()[2:]
    assert len(listed) == 2 and all(line.split()[1] == "lookup" for line in listed)


# --------------------------------------------------------------------------- code and size stated apart


@pytest.mark.parametrize(
    "answer",
    [
        "Article number 2156413 is the AB-6,1 fastener with a length of 300 mm.",
        "Es ist die AB-6.1, Länge 300mm.",
        "AB 6,1 – 300 mm",
    ],
)
def test_code_and_size_apart_count_only_in_the_second_line(answer: str) -> None:
    score = score_answer(question("product_of_number"), answer)
    assert (score.correct, score.correct_or_apart) == (False, True)


@pytest.mark.parametrize(
    "answer",
    [
        "The AB-6,1 with a length of 3000 mm.",  # not the size as a whole number
        "The AB-6,1 with a length of 300,5 mm.",
        "The AB-6,1 with a length of 300 mm, or the AB-6,1×35.",  # a neighbour code
        "The AB-6,1 with a length of 300 mm (see also 2154925).",  # a neighbour number
        "The AB-6,1×35-B with a length of 300 mm.",  # no whole base code
        "Length 300 mm.",
    ],
)
def test_not_apart(answer: str) -> None:
    assert not score_answer(question("product_of_number"), answer).correct_or_apart


def test_apart_needs_a_plain_size_and_the_product_shape() -> None:
    q = question("product_of_number").model_copy(update={"size": "35B"})
    assert not score_answer(q, "The AB-6,1 in size 35B.").correct_or_apart
    number_q = question("number_of_product")
    assert not score_answer(number_q, "The AB-6,1 with a length of 300 mm.").correct_or_apart
    assert score_answer(number_q, "2156413").correct_or_apart  # equals the strict count for this shape
    decimal = question("product_of_number").model_copy(update={"size": "12.5"})
    assert score_answer(decimal, "AB-6,1, length 12,5 mm").correct_or_apart


def test_summary_shows_both_counts(lookup_index: SyntheticIndex, tmp_path: Path) -> None:
    settings = lookup_settings("eval.lookup_max_per_product=3")
    questions, _ = make_questions(lookup_index.index, settings)
    by_text = {q.question: q for q in questions}

    def answer(text: str) -> AnswerResult:
        q = by_text[text]
        base = lookup_index.index.product(q.product_key).display
        said = f"{base}, length {q.size} mm" if q.shape == "product_of_number" else q.number
        return AnswerResult(question=text, language="en", status="answer", answer=said, citations=[], sources=[],
                            confidence="high")  # fmt: skip

    lines: list[str] = []
    run = run_lookup(index=lookup_index.index, answer_fn=answer, settings=settings, flags=None,
                     out_root=tmp_path / "eval", echo=lines.append)  # fmt: skip
    product_questions = sum(1 for q in questions if q.shape == "product_of_number")
    assert product_questions >= 1
    assert run.summary["accuracy"]["hit"] == len(questions) - product_questions
    # A size with a letter ('35B') has no apart form; every other product question counts in the second line.
    lettered = sum(1 for q in questions if q.shape == "product_of_number" and not (q.size or "").isdigit())
    assert run.summary["accuracy_or_apart"]["hit"] == len(questions) - lettered
    assert "Correct, or code and size stated apart" in "\n".join(lines)
