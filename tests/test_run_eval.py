"""Tests for the eval run: loading, status mapping, source parsing and matching, saved runs.

All data here is synthetic. The real test set is never read by any test (PRD hard rule 6).
"""

from __future__ import annotations

import json
import sys
import tempfile
import types
from pathlib import Path
from typing import Any

import pytest
from typer.testing import CliRunner

from sfs_assistant.answer.schema import AnswerResult, Citation, RetrievedPage
from sfs_assistant.config import Settings, load_settings
from sfs_assistant.eval.judge import AgreementVerdict, FactVerdict, ForbiddenVerdict, Judge, Verdict
from sfs_assistant.eval.run_eval import (
    TEST_SET_WARNING,
    AnsweredQuestion,
    EvalItem,
    expected_statuses,
    is_optional_item,
    load_eval_items,
    parse_bracket_sources,
    parse_source_of_truth,
    run_eval,
    score_question,
    score_retrieval,
    score_sources,
    split_items,
    titles_match,
)
from sfs_assistant.llm import LLMResult

# --------------------------------------------------------------------------- fakes


def _llm_result() -> LLMResult:
    return LLMResult(text="{}", latency_s=0.0, prompt_tokens=1, completion_tokens=1, model="judge", attempts=1, finish_reason="stop")


def _between(text: str, tag: str) -> str:
    return text.split(f"<{tag}>\n")[1].split(f"\n</{tag}>")[0]


class FakeJudgeClient:
    """A judge that says an item is stated (or done) when its text appears in the answer."""

    def __init__(self, settings: Any = None) -> None:
        self.calls = 0

    def chat_json(self, messages: list[dict[str, Any]], *, schema: type[Any], max_tokens: int, temperature: float | None = None, model: str | None = None) -> tuple[Any, LLMResult]:
        self.calls += 1
        user = messages[-1]["content"]
        answer = _between(user, "assistant_answer").lower()
        if schema is FactVerdict:
            item = _between(user, "item_the_answer_must_contain").lower()
            return FactVerdict(reason="looked", stated=item in answer), _llm_result()
        if schema is ForbiddenVerdict:
            item = _between(user, "item_the_answer_must_not_do").lower()
            return ForbiddenVerdict(reason="looked", violated=item in answer), _llm_result()
        reference = _between(user, "reference_answer").lower()
        return AgreementVerdict(reason="compared", agreement="agrees" if reference.split(" (")[0] in answer else "disagrees"), _llm_result()


def citation(title: str, page: int, doc_id: int = 1) -> Citation:
    return Citation(doc_id=doc_id, title=title, language="en", version="V1.0", page=page, text=f"{title} | EN | V1.0, p. {page}")


def result(question: str, status: str, answer: str, citations: list[Citation] | None = None, timings: dict[str, float] | None = None) -> AnswerResult:
    cites = citations or []
    return AnswerResult(
        question=question,
        language="en",
        status=status,  # type: ignore[arg-type]
        answer=answer,
        citations=cites,
        sources=[c.text for c in cites],
        confidence="high",
        timings=timings or {"retrieve": 0.5, "generate": 1.5},
    )


def make_judge(tmp_path: Path, client: Any | None = None) -> Judge:
    return Judge(client or FakeJudgeClient(), model="judge-model", temperature=0.0, max_tokens=50, workers=4, cache_path=tmp_path / "cache.jsonl")


TRAIN_ROWS = [
    {
        "ID": "T-1",
        "Question": "How long is the longest XY-6,1 screw that is available?",
        "Language": "EN",
        "Expected result": "Answer",
        "Category": "synthetic",
        "Expected answer": "Lengths from 35 mm to 300 mm.",
        "Must-have facts": "300 mm; 35 mm; if applicable article number 999",
        "Must not say": "400 mm",
        "Source of truth": "Product Sheet XY-6,1 | EN | V1.0, S. 2 (range table)",
    },
    {
        "ID": "T-2",
        "Question": "Was kostet die XY-6,1 Schraube im Moment pro hundert Stück?",
        "Language": "DE",
        "Expected result": "No answer",
        "Category": "synthetic",
        "Expected answer": "Preise stehen nicht in den Unterlagen.",
        "Must-have facts": "nicht dokumentiert; Webshop",
        "Must not say": "CHF",
        "Source of truth": "Nicht im Dokumentenbestand — Preise im Webshop",
    },
    {
        "ID": "T-3",
        "Question": "Passt diese Hülse auf unsere Schraube oder nicht?",
        "Language": "DE",
        "Expected result": "Clarifying question",
        "Category": "synthetic",
        "Expected answer": "Rückfrage nach den Produktcodes.",
        "Must-have facts": "welche Hülse",
        "Must not say": "passt immer",
        "Source of truth": "Keine — Rückfrage erforderlich",
    },
    {
        "ID": "T-4",
        "Question": "This question makes the fake pipeline fail, which must not stop the run?",
        "Language": "EN",
        "Expected result": "Answer",
        "Category": "synthetic",
        "Expected answer": "Anything.",
        "Must-have facts": "anything",
        "Must not say": "nothing",
        "Source of truth": "Some Document | EN | V2, p. 9",
    },
]

ANSWERS = {
    TRAIN_ROWS[0]["Question"]: result(
        TRAIN_ROWS[0]["Question"],
        "answer",
        "The XY-6,1 is available in lengths from 35 mm up to 300 mm according to the product sheet.",
        [citation("Product_Sheet_XY-6.1", 2), citation("Other Catalogue", 5, doc_id=2)],
    ),
    TRAIN_ROWS[1]["Question"]: result(
        TRAIN_ROWS[1]["Question"],
        "not_documented",
        "Preise sind in den technischen Unterlagen nicht dokumentiert. Bitte schauen Sie im Webshop nach oder fragen Sie den Verkauf.",
    ),
    TRAIN_ROWS[2]["Question"]: result(
        TRAIN_ROWS[2]["Question"],
        "answer",
        "Ja, die Hülse passt immer auf jede Schraube, das ist bei allen Kombinationen so.",
        [citation("Combination Table", 3)],
    ),
}


def fake_answer(question: str) -> AnswerResult:
    if question not in ANSWERS:
        raise RuntimeError("pipeline exploded")
    return ANSWERS[question]


def write_set(path: Path, rows: list[dict[str, Any]]) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(json.dumps(row, ensure_ascii=False) + "\n" for row in rows), encoding="utf-8")
    return path


@pytest.fixture
def settings() -> Settings:
    return load_settings()


# --------------------------------------------------------------------------- items and statuses


def test_split_items_on_semicolons() -> None:
    assert split_items("a; b ;; c ;") == ["a", "b", "c"]
    assert split_items("") == [] and split_items(None) == []
    assert split_items("only one") == ["only one"]


def test_optional_items() -> None:
    assert is_optional_item("ggf. Mat.-Nr. 123")
    assert is_optional_item("If applicable the article number")
    assert is_optional_item("eventualmente il codice")
    assert not is_optional_item("300 mm longest")
    assert not is_optional_item("Ja, vorbohren")


@pytest.mark.parametrize(
    ("expected", "matches"),
    [
        ("Answer", {"answer"}),
        ("No answer", {"not_documented", "out_of_scope"}),
        ("Clarifying question", {"clarify"}),
        (" clarifying  QUESTION ", {"clarify"}),
    ],
)
def test_status_mapping_all_combinations(expected: str, matches: set[str]) -> None:
    allowed = expected_statuses(expected)
    assert allowed is not None
    for status in ("answer", "not_documented", "out_of_scope", "clarify"):
        assert (status in allowed) == (status in matches)


def test_unknown_expected_result_is_not_available() -> None:
    assert expected_statuses("Maybe") is None
    item = EvalItem(id="X", question="q?", language="en", expected_result="Maybe", source_of_truth="Keine")
    row = score_question(item, AnsweredQuestion(id="X", response_time_s=1.0, result=result("q?", "answer", "Some answer text here.")), [], kind="main", languages=["en", "de"])
    assert row["status_match"] is None


def test_load_eval_items(tmp_path: Path) -> None:
    items = load_eval_items(write_set(tmp_path / "set.jsonl", TRAIN_ROWS))
    assert [i.id for i in items] == ["T-1", "T-2", "T-3", "T-4"]
    assert items[0].language == "en"
    assert items[0].must_have == ["300 mm", "35 mm", "if applicable article number 999"]
    assert items[1].must_not == ["CHF"]


# --------------------------------------------------------------------------- source of truth parser


def test_parse_single_source_with_s_and_note() -> None:
    parsed = parse_source_of_truth("Product Sheet AB-6,1 | EN | V3.01, S. 2 (Product Range)")
    assert parsed.kind == "pages"
    ref = parsed.refs[0]
    assert (ref.title, ref.language, ref.version, ref.pages) == ("Product Sheet AB-6,1", "en", "V3.01", [2])


def test_parse_p_with_dash_note() -> None:
    parsed = parse_source_of_truth("Overview of systems | DE | V4.01, p. 1 — scope of the range")
    assert parsed.kind == "pages" and parsed.refs[0].title == "Overview of systems" and parsed.refs[0].pages == [1]


def test_parse_date_instead_of_version() -> None:
    parsed = parse_source_of_truth("Drilling guide_Board_Maker_en, 06.01.2026, S. 2 (Tabelle Board)")
    ref = parsed.refs[0]
    assert (ref.title, ref.date, ref.version, ref.pages) == ("Drilling guide_Board_Maker_en", "06.01.2026", None, [2])


@pytest.mark.parametrize("joiner", ["e", "and", "und"])
def test_parse_two_sources(joiner: str) -> None:
    parsed = parse_source_of_truth(f"System and Product Guide | EN | V4.01, p. 1 {joiner} Product Sheet CD-4,8 | EN | V2.0, p. 3")
    assert parsed.kind == "pages"
    assert [(r.title, r.pages) for r in parsed.refs] == [("System and Product Guide", [1]), ("Product Sheet CD-4,8", [3])]


def test_parse_source_after_note_in_brackets_then_joiner() -> None:
    parsed = parse_source_of_truth("Sheet A | EN | V1, S. 2 (table) und Sheet B | EN | V1, S. 4")
    assert [(r.title, r.pages) for r in parsed.refs] == [("Sheet A", [2]), ("Sheet B", [4])]


def test_parse_source_embedded_in_sentence_with_no_source_statement() -> None:
    parsed = parse_source_of_truth("Nicht im Dokumentenbestand — Preis im Shop. Mat.-Nr. aus Product Sheet EF-1 | EN | V3.01, S. 2")
    assert parsed.kind == "optional"
    assert [(r.title, r.pages) for r in parsed.refs] == [("Product Sheet EF-1", [2])]


def test_parse_source_embedded_in_sentence_without_statement() -> None:
    parsed = parse_source_of_truth("Values taken from Catalogue 2025, S. 40")
    # The title cannot be told apart from the sentence, so it stays in; it then simply will not match.
    assert parsed.kind == "pages" and parsed.refs[0].pages == [40]
    parsed = parse_source_of_truth("Die Werte stehen in der Tabelle. Siehe Catalogue 2025, S. 40")
    assert parsed.refs[0].title == "Catalogue 2025"


def test_parse_page_ranges_and_lists() -> None:
    assert parse_source_of_truth("Guide X | EN | V1, pp. 3-5").refs[0].pages == [3, 4, 5]
    assert parse_source_of_truth("Guide X, S. 2, 7").refs[0].pages == [2, 7]
    assert parse_source_of_truth("Guide X, Seite 12").refs[0].pages == [12]


@pytest.mark.parametrize(
    "text",
    [
        "Not in the document set — catalogues contain no prices",
        "Ausserhalb des Dokumentenbestands — Bemessung im Rechner",
        "Außerhalb der Dokumente",
        "Keine — Rückfrage erforderlich",
        "None",
        "Nessuna fonte",
        "Aucune source",
    ],
)
def test_parse_no_source_statements(text: str) -> None:
    parsed = parse_source_of_truth(text)
    assert parsed.kind == "none" and parsed.refs == []


@pytest.mark.parametrize(
    "text",
    [
        "",
        "Product Sheet GH-2 | EN | V1",  # no page
        "Some catalogue, edition two, S. 4",  # unreadable part after the title
        "S. 4",  # page without a title
    ],
)
def test_parse_not_parsed(text: str) -> None:
    parsed = parse_source_of_truth(text)
    assert parsed.kind == "not_parsed" and parsed.problem


def test_parse_bracket_sources_from_reviewed_answer() -> None:
    text = "Use sleeve AB (Product Sheet AB, p. 3); the catalogue lists it (Roof Catalogue 2025, S. 192).\nAI Confidence: High (material no. 12345)"
    parsed = parse_bracket_sources(text)
    assert parsed.kind == "pages"
    assert [(r.title, r.pages) for r in parsed.refs] == [("Product Sheet AB", [3]), ("Roof Catalogue 2025", [192])]
    assert parse_bracket_sources("No brackets here.").kind == "none"


# --------------------------------------------------------------------------- matching


@pytest.mark.parametrize(
    "cited",
    ["Product Sheet XY-6,1", "Product_Sheet_XY-6.1", "product sheet xy 6_1", "PRODUCT SHEET XY-6,1 (EN)", "SFS Product Sheet XY-6,1"],
)
def test_titles_match_spelling_variants(cited: str) -> None:
    assert titles_match("Product Sheet XY-6,1", cited)


@pytest.mark.parametrize("cited", ["Product Sheet XY-6", "Product Sheet XY-6,12", "Product Sheet AXY-6,1", "Overview"])
def test_titles_do_not_match(cited: str) -> None:
    assert not titles_match("Product Sheet XY-6,1", cited)


def test_short_expected_title_matches_inside_longer_title() -> None:
    assert titles_match("Flat Roof Catalogue 2025", "Flat-Roof Catalogue 2025 DE")
    assert titles_match("System Overview", "System Overview_FR fastening systems")
    assert not titles_match("System Overview_FR fastening systems", "System Overview")


def test_score_sources_pages() -> None:
    parsed = parse_source_of_truth("Sheet A | EN | V1, p. 2 e Sheet B | EN | V1, p. 4")
    both = score_sources(parsed, [citation("Sheet A", 2), citation("Sheet B", 4)], failed=False)
    assert (both.doc_match, both.page_match, both.pages_hit, both.pages_expected) == (True, True, 2, 2)
    wrong_page = score_sources(parsed, [citation("Sheet A", 3)], failed=False)
    assert (wrong_page.doc_match, wrong_page.page_match, wrong_page.pages_hit) == (True, False, 0)
    other = score_sources(parsed, [citation("Sheet C", 2)], failed=False)
    assert (other.doc_match, other.page_match) == (False, False)
    assert other.no_source_ok is None


def test_score_sources_no_source_and_optional() -> None:
    none = parse_source_of_truth("Keine")
    assert score_sources(none, [], failed=False).no_source_ok is True
    assert score_sources(none, [citation("Sheet A", 1)], failed=False).no_source_ok is False
    assert score_sources(none, [], failed=True).no_source_ok is False  # a failure is never a pass
    optional = parse_source_of_truth("Not in the document set. Art.-Nr. aus Sheet A | EN | V1, p. 2")
    assert optional.kind == "optional"
    assert score_sources(optional, [], failed=False).no_source_ok is True
    assert score_sources(optional, [citation("Sheet A", 2)], failed=False).no_source_ok is True
    assert score_sources(optional, [citation("Sheet A", 5)], failed=False).no_source_ok is False


def test_score_sources_not_parsed_is_not_a_match() -> None:
    score = score_sources(parse_source_of_truth("somewhere in the docs"), [citation("Sheet A", 1)], failed=False)
    assert score.kind == "not_parsed"
    assert (score.doc_match, score.page_match, score.no_source_ok) == (None, None, None)


def test_score_retrieval_hit() -> None:
    parsed = parse_source_of_truth("Sheet A | EN | V1, p. 2 e Sheet B | EN | V1, p. 4")
    pages = [{"title": "Sheet_A", "page": 2}, {"title": "Sheet B", "page": 7}, {"title": "Other", "page": 4}]
    hit = score_retrieval(parsed, pages)
    assert (hit.doc_in_context, hit.page_in_context, hit.pages_in_context, hit.pages_expected, hit.retrieved) == (True, True, 1, 2, 3)
    doc_only = score_retrieval(parsed, [{"title": "Sheet B", "page": 5}])
    assert (doc_only.doc_in_context, doc_only.page_in_context) == (True, False)
    miss = score_retrieval(parsed, [{"title": "Other", "page": 2}])
    assert (miss.doc_in_context, miss.page_in_context) == (False, False)
    # Not available: nothing retrieved, no page expected, or the source not parsed.
    for source, retrieved in ((parsed, []), (parse_source_of_truth("Keine"), pages), (parse_source_of_truth("somewhere"), pages)):
        empty = score_retrieval(source, retrieved)
        assert (empty.doc_in_context, empty.page_in_context) == (None, None)


def test_retrieval_hit_from_answer_result(tmp_path: Path, settings: Settings) -> None:
    item = load_items_from_rows([TRAIN_ROWS[0]])[0]
    base = ANSWERS[TRAIN_ROWS[0]["Question"]]
    with_pages = base.model_copy(
        update={"retrieved": [RetrievedPage(doc_id=1, title="Product Sheet XY-6,1", page=2), RetrievedPage(doc_id=2, title="X", page=1)]}
    )
    row = score_question(item, AnsweredQuestion(id="T-1", response_time_s=1.0, result=with_pages), [], kind="main", languages=["en", "de"])
    assert row["retrieval"]["page_in_context"] is True and row["retrieval"]["retrieved"] == 2
    row = score_question(item, AnsweredQuestion(id="T-1", response_time_s=1.0, result=base), [], kind="main", languages=["en", "de"])
    assert row["retrieval"]["page_in_context"] is None  # nothing retrieved: not available


def test_retrieval_hit_in_summary_table_and_markdown(tmp_path: Path, settings: Settings) -> None:
    items = load_eval_items(write_set(tmp_path / "train.jsonl", TRAIN_ROWS[:1]))

    def answer(question: str) -> AnswerResult:
        return ANSWERS[question].model_copy(update={"retrieved": [RetrievedPage(doc_id=1, title="Product Sheet XY-6,1", page=5)]})

    lines: list[str] = []
    run = run_eval(set_name="train", items=items, answer_fn=answer, judge=make_judge(tmp_path), settings=settings, flags=None, out_root=tmp_path / "eval", echo=lines.append)
    assert run.summary["retrieval"]["doc"] == {"hit": 1, "of": 1, "rate": 1.0}
    assert run.summary["retrieval"]["page"] == {"hit": 0, "of": 1, "rate": 0.0}
    output = "\n".join(lines)
    assert "Retrieval hit: expected page in context" in output and "in-ctx" in output
    assert "**Expected page in the context:** 0/1 expected pages, document yes" in (run.run_dir / "summary.md").read_text(encoding="utf-8")


def test_failed_question_scores_as_failure() -> None:
    item = load_items_from_rows([TRAIN_ROWS[0]])[0]
    row = score_question(item, AnsweredQuestion(id="T-1", response_time_s=0.1, error="RuntimeError: x"), [], kind="main", languages=["en", "de"])
    assert row["status_match"] is False
    assert row["must_have_score"] == 0.0
    assert row["must_not_violations"] is None
    assert row["source"]["doc_match"] is False and row["source"]["page_match"] is False
    assert row["language_match"] is False


def test_unjudged_verdict_makes_score_not_available() -> None:
    item = load_items_from_rows([TRAIN_ROWS[0]])[0]
    answered = AnsweredQuestion(id="T-1", response_time_s=1.0, result=ANSWERS[TRAIN_ROWS[0]["Question"]])
    verdicts = [
        Verdict(kind="must_have", item="300 mm", value=True),
        Verdict(kind="must_have", item="35 mm", value=None, error="GatewayError"),
        Verdict(kind="must_not", item="400 mm", value=None, error="GatewayError"),
    ]
    row = score_question(item, answered, verdicts, kind="main", languages=["en", "de"])
    assert row["must_have_score"] is None and row["must_have_unjudged"] == 1
    assert row["must_not_violations"] is None


def load_items_from_rows(rows: list[dict[str, Any]]) -> list[EvalItem]:
    with tempfile.TemporaryDirectory() as directory:
        return load_eval_items(write_set(Path(directory) / "set.jsonl", rows))


# --------------------------------------------------------------------------- whole runs


def test_train_run_metrics_and_saved_layout(tmp_path: Path, settings: Settings) -> None:
    items = load_eval_items(write_set(tmp_path / "train.jsonl", TRAIN_ROWS))
    lines: list[str] = []
    warm: list[int] = []
    run = run_eval(
        set_name="train",
        items=items,
        answer_fn=fake_answer,
        judge=make_judge(tmp_path),
        settings=settings,
        flags="use_bm25=false",
        out_root=tmp_path / "eval",
        warm_up=lambda: warm.append(1),
        echo=lines.append,
    )
    assert warm == [1]
    files = sorted(p.name for p in run.run_dir.iterdir())
    assert files == ["answers.jsonl", "config.json", "judge.jsonl", "metrics.jsonl", "summary.json", "summary.md"]
    assert run.run_dir.name.endswith("-train")

    config = json.loads((run.run_dir / "config.json").read_text(encoding="utf-8"))
    assert config["flags"] == "use_bm25=false" and config["test_run"] is False
    assert set(config["git"]) == {"commit", "dirty"}
    assert config["settings"]["features"]["use_bm25"] is True  # flags are applied by the caller; config records them
    assert "finished_at" in config and config["judge"]["model"] == "judge-model"

    answers = [json.loads(line) for line in (run.run_dir / "answers.jsonl").read_text(encoding="utf-8").splitlines()]
    assert [a["id"] for a in answers] == ["T-1", "T-2", "T-3", "T-4"]
    assert answers[3]["error"] == "RuntimeError: pipeline exploded" and answers[3]["result"] is None
    assert answers[0]["result"]["status"] == "answer"

    rows = {row["id"]: row for row in run.rows}
    assert [rows[i]["status_match"] for i in ("T-1", "T-2", "T-3", "T-4")] == [True, True, False, False]
    assert (rows["T-1"]["must_have_present"], rows["T-1"]["must_have_total"], rows["T-1"]["optional_total"]) == (2, 2, 1)
    assert rows["T-1"]["must_not_violations"] == 0
    assert rows["T-3"]["must_not_violations"] == 1
    assert rows["T-1"]["source"]["page_match"] is True
    assert rows["T-2"]["source"]["no_source_ok"] is True
    assert rows["T-3"]["source"]["no_source_ok"] is False
    assert rows["T-1"]["language_match"] is True and rows["T-2"]["language_match"] is True

    summary = run.summary
    assert summary["status_match"] == {"hit": 2, "of": 4, "rate": 0.5}
    assert summary["errors"] == 1 and summary["error_ids"] == ["T-4"]
    assert summary["source"]["page"] == {"hit": 0 + 1, "of": 2, "rate": 0.5}  # T-4 failed, T-1 matched
    assert summary["source"]["no_source_ok"] == {"hit": 1, "of": 2, "rate": 0.5}
    assert summary["time"]["n"] == 3  # the failed question is not timed
    assert summary["time"]["stage_medians_s"] == {"retrieve": 0.5, "generate": 1.5}
    assert summary["must_not"]["questions_scored"] == 3

    output = "\n".join(lines)
    assert "Status match" in output and "2/4 (50%)" in output
    assert "T-4" in output and "ERROR" in output
    md = (run.run_dir / "summary.md").read_text(encoding="utf-8")
    assert TRAIN_ROWS[0]["Question"] in md and "Lengths from 35 mm to 300 mm." in md
    assert "Parsed as:** Product Sheet XY-6,1 | EN | V1.0, p. 2" in md
    assert "[present] 300 mm" in md and "[VIOLATED] passt immer" in md


def test_rerun_uses_judge_cache(tmp_path: Path, settings: Settings) -> None:
    items = load_eval_items(write_set(tmp_path / "train.jsonl", TRAIN_ROWS[:2]))
    client = FakeJudgeClient()
    run_eval(set_name="train", items=items, answer_fn=fake_answer, judge=make_judge(tmp_path, client), settings=settings, flags=None, out_root=tmp_path / "eval", echo=lambda _: None)
    first_calls = client.calls
    assert first_calls > 0
    second = run_eval(set_name="train", items=items, answer_fn=fake_answer, judge=make_judge(tmp_path, client), settings=settings, flags=None, out_root=tmp_path / "eval", echo=lambda _: None)
    assert client.calls == first_calls
    assert second.summary["judge_calls"] == 0


def test_extra_run_agreement_and_reviewed_pages(tmp_path: Path, settings: Settings) -> None:
    rows = [
        {"ID": "X-1", "Question": TRAIN_ROWS[0]["Question"], "Language": "EN",
         "Reviewed answer": "The XY-6,1 is available in lengths from 35 mm up to 300 mm (Product Sheet XY-6,1, p. 2).\nAI Confidence: High"},
        {"ID": "X-2", "Question": TRAIN_ROWS[1]["Question"], "Language": "DE",
         "Reviewed answer": "Kostet 5 CHF (Preisliste 2025, S. 9).\nKI Konfidenz: Hoch"},
    ]
    items = load_eval_items(write_set(tmp_path / "extra.jsonl", rows))
    lines: list[str] = []
    run = run_eval(set_name="extra", items=items, answer_fn=fake_answer, judge=make_judge(tmp_path), settings=settings, flags=None, out_root=tmp_path / "eval", echo=lines.append)
    by_id = {row["id"]: row for row in run.rows}
    assert by_id["X-1"]["agreement"] == "agrees" and by_id["X-2"]["agreement"] == "disagrees"
    assert by_id["X-1"]["reviewed_source"]["page_match"] is True
    assert by_id["X-2"]["reviewed_source"]["page_match"] is False
    assert run.summary["agreement"]["agrees"] == 1 and run.summary["agreement"]["of"] == 2
    assert "status_match" not in run.summary
    md = (run.run_dir / "summary.md").read_text(encoding="utf-8")
    assert "Reviewed answer" in md and "Kostet 5 CHF" in md
    assert "Reviewed-answer source: document and page cited" in "\n".join(lines)


SECRET_ROWS = [
    {
        "ID": "S-1",
        "Question": "SECRETQUESTIONTEXT how long is it?",
        "Language": "EN",
        "Expected result": "Answer",
        "Category": "SECRETCATEGORY",
        "Expected answer": "SECRETEXPECTEDANSWER",
        "Must-have facts": "SECRETFACT",
        "Must not say": "SECRETFORBIDDEN",
        "Source of truth": "Secret Sheet | EN | V1, p. 3",
    }
]


def _secret_answer(question: str) -> AnswerResult:
    return result(question, "answer", "SECRETANSWERTEXT is the reply to the question.", [citation("Secret Sheet", 3)])


def _assert_no_secrets(text: str) -> None:
    for secret in ("SECRETQUESTIONTEXT", "SECRETCATEGORY", "SECRETEXPECTEDANSWER", "SECRETFACT", "SECRETFORBIDDEN", "SECRETANSWERTEXT", "Secret Sheet"):
        assert secret not in text, secret


def test_test_run_prints_and_writes_no_question_text(tmp_path: Path, settings: Settings) -> None:
    items = load_eval_items(write_set(tmp_path / "synthetic_test.jsonl", SECRET_ROWS))
    lines: list[str] = []
    run = run_eval(set_name="test", items=items, answer_fn=_secret_answer, judge=make_judge(tmp_path), settings=settings, flags=None, out_root=tmp_path / "eval", test_run=True, echo=lines.append)
    output = "\n".join(lines)
    assert lines[0] == TEST_SET_WARNING
    _assert_no_secrets(output)
    assert "S-1" in output and "pass" in output
    _assert_no_secrets((run.run_dir / "summary.md").read_text(encoding="utf-8"))
    _assert_no_secrets((run.run_dir / "summary.json").read_text(encoding="utf-8"))
    assert json.loads((run.run_dir / "config.json").read_text(encoding="utf-8"))["test_run"] is True
    assert "TEST SET RUN" in (run.run_dir / "summary.md").read_text(encoding="utf-8")


def test_cli_eval_test_set_with_fakes(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fake_env: None) -> None:
    """`sfs eval --set test` end to end on a synthetic file placed where settings point (tmp dir)."""
    from sfs_assistant import cli

    settings = load_settings()
    synthetic = settings.eval.set_path("test")
    assert tmp_path in synthetic.parents  # the conftest config copy: never the real practice_set/
    write_set(synthetic, SECRET_ROWS)

    class Pipeline:
        def __init__(self, settings: Any) -> None:
            pass

        def warm_up(self) -> None:
            pass

        def answer(self, question: str) -> AnswerResult:
            return _secret_answer(question)

    module = types.ModuleType("sfs_assistant.pipeline")
    module.Pipeline = Pipeline  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "sfs_assistant.pipeline", module)
    monkeypatch.setattr(cli, "ApertusClient", FakeJudgeClient)

    outcome = CliRunner().invoke(cli.app, ["eval", "--set", "test"])
    assert outcome.exit_code == 0, outcome.output
    assert "TEST set" in outcome.output
    _assert_no_secrets(outcome.output)
    runs = list((settings.paths.eval).glob("*-test"))
    assert len(runs) == 1

    listing = CliRunner().invoke(cli.app, ["eval", "--list"])
    assert listing.exit_code == 0 and runs[0].name in listing.output and "(TEST)" in listing.output
    compared = CliRunner().invoke(cli.app, ["eval", "--compare", runs[0].name])
    assert compared.exit_code == 0 and "median time" in compared.output


def test_cli_eval_without_pipeline_says_so(tmp_path: Path, fake_env: None, monkeypatch: pytest.MonkeyPatch) -> None:
    from sfs_assistant import cli

    settings = load_settings()
    write_set(settings.eval.set_path("train"), TRAIN_ROWS[:1])
    monkeypatch.setitem(sys.modules, "sfs_assistant.pipeline", None)  # import fails
    monkeypatch.setattr(cli, "ApertusClient", FakeJudgeClient)
    outcome = CliRunner().invoke(cli.app, ["eval", "--set", "train"])
    assert outcome.exit_code == 2
    assert "pipeline cannot be loaded" in outcome.output



def test_cli_probe_seed_only_with_probe_sets(fake_env: None) -> None:
    from sfs_assistant import cli

    outcome = CliRunner().invoke(cli.app, ["eval", "--set", "train", "--probe-seed", "3"])
    assert outcome.exit_code == 2
    assert "--probe-seed is only used with --set probes or probes-held" in outcome.output


@pytest.mark.parametrize(("given", "expected"), [([], None), (["--probe-seed", "3"], 3)])
def test_cli_probe_seed_reaches_the_run(fake_env: None, monkeypatch: pytest.MonkeyPatch, given: list[str],
                                        expected: int | None) -> None:  # fmt: skip
    from sfs_assistant import cli
    from sfs_assistant.eval import probes

    class Pipeline:
        index = object()

        def __init__(self, settings: Any) -> None:
            pass

        def warm_up(self) -> None:
            pass

        def answer(self, question: str) -> AnswerResult:
            raise AssertionError("no question is answered here")

    module = types.ModuleType("sfs_assistant.pipeline")
    module.Pipeline = Pipeline  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "sfs_assistant.pipeline", module)
    calls: list[dict[str, Any]] = []
    monkeypatch.setattr(probes, "run_probes", lambda **kwargs: calls.append(kwargs))
    outcome = CliRunner().invoke(cli.app, ["eval", "--set", "probes", *given])
    assert outcome.exit_code == 0, outcome.output
    assert calls[0]["seed"] == (probes.SEED if expected is None else expected) and calls[0]["half"] == "dev"


def test_cli_checks_reaches_the_invariants(fake_env: None, monkeypatch: pytest.MonkeyPatch) -> None:
    from sfs_assistant import cli
    from sfs_assistant.eval import invariants

    calls: list[list[str]] = []

    def fake_main(argv: list[str]) -> int:
        calls.append(argv)
        print("the checks table")
        return 0

    monkeypatch.setattr(invariants, "main", fake_main)
    outcome = CliRunner().invoke(cli.app, ["eval", "--checks", "RUN-A", "RUN-B"])
    assert outcome.exit_code == 0, outcome.output
    assert calls == [["RUN-A", "RUN-B"]] and "the checks table" in outcome.output
    monkeypatch.setattr(invariants, "main", lambda argv: 1)
    assert CliRunner().invoke(cli.app, ["eval", "--checks", "RUN-A"]).exit_code == 1
    missing = CliRunner().invoke(cli.app, ["eval", "--checks"])
    assert missing.exit_code == 2 and "Give the runs to check" in missing.output


# --------------------------------------------------------------------------- document names (label title or file name)

from sfs_assistant.eval.run_eval import (  # noqa: E402
    CandidateDoc,
    RescoreError,
    check_file_names,
    names_match,
    reference_matches,
    rescore_run,
)

# Invented names in the patterns of the data: label titles, and file names whose parts come in another order.
SHEET_FILE = "XY-6.1_Product Sheet_EN_V3.01.pdf"
SHEET_S_FILE = "XY-S-6.1_Product Sheet_EN_V3.01.pdf"
DOP_FILE = "XY-6,1_Declaration of Performance.pdf"
CERT_FILE = "FM CoC_1234567_20220606_XY-6,1.pdf"
OVERVIEW_FILE = "System and Product Overview_RF fixing systems_EN_V4.01.pdf"
BOARD_FILE = "2026_01_06 Board drilling advice_Acme_Stonepanel_en.pdf"
APPROVAL_FILE = "ETA 21-0042-v2-2026-04-14.pdf"


def doc(title: str, file_name: str | None, page: int = 1, language: str | None = "en", version: str | None = None) -> CandidateDoc:
    return CandidateDoc(doc_id=1, title=title, file_name=file_name, page=page, language=language, version=version)


def ref(raw: str):  # type: ignore[no-untyped-def]
    parsed = parse_source_of_truth(raw)
    assert parsed.kind == "pages", parsed
    return parsed.refs[0]


def test_expected_name_matches_the_file_name_in_another_order() -> None:
    expected = ref("Product Sheet XY-6,1 | EN | V3.01, S. 2")
    assert reference_matches(expected, doc("XY-6,1", SHEET_FILE, version="V3.01"))  # label title alone does not say "Product Sheet"
    assert not names_match("Product Sheet XY-6,1", "XY-6,1")
    assert names_match("Product Sheet XY-6,1", "XY-6.1_Product Sheet_EN_V3.01")


@pytest.mark.parametrize(
    ("title", "file_name"),
    [
        ("XY-S-6,1", SHEET_S_FILE),  # a different product whose code contains the expected one
        ("XY-6,1 Declaration of Performance", DOP_FILE),  # same product, another kind of document
        ("FM CoC_1234567_20220606_XY-6,1", CERT_FILE),  # same product, a certificate
    ],
)
def test_product_sheet_does_not_match_other_documents_of_the_code(title: str, file_name: str) -> None:
    assert not reference_matches(ref("Product Sheet XY-6,1 | EN | V3.01, S. 2"), doc(title, file_name))


def test_kind_of_document_words_are_kept() -> None:
    assert names_match("XY-6,1 Declaration of Performance", "XY-6,1_Declaration of Performance")
    assert not names_match("XY-6,1 Declaration of Performance", "XY-6.1_Product Sheet_EN_V3.01")


def test_file_stem_with_underscores_language_and_date() -> None:
    expected = ref("Board drilling advice_Acme_Stonepanel_en, 06.01.2026, S. 2")
    assert reference_matches(expected, doc("Board drilling advice Acme Stonepanel", BOARD_FILE, page=2))
    assert not reference_matches(expected, doc("Board drilling advice", "2026_01_06 Board drilling advice_Other_Panel_en.pdf"))


def test_overview_title_matches_its_file_name() -> None:
    expected = ref("System and Product Overview_RF fixing systems | EN | V4.01, p. 1")
    assert reference_matches(expected, doc("System and Product Overview", OVERVIEW_FILE, version="V4.01"))
    assert names_match("System and Product Overview", "System & Product Overview")


def test_codes_are_compared_whole_in_any_spelling() -> None:
    assert names_match("Approval 21-0042", "Approval 21/0042-v2")  # a "-v2" ending is a version, not part of the code
    assert names_match("ETA 21-0042", Path(APPROVAL_FILE).stem)
    assert names_match("XY-6,1 Sheet", "xy 6_1 sheet")  # a word before a code may be read together with it
    assert not names_match("XY-6,1 Sheet", "XY-6,12 Sheet")
    assert not names_match("XY-6,1 Sheet", "AXY-6,1 Sheet")


def test_language_and_version_break_ties_when_both_sides_state_them() -> None:
    expected = ref("Product Sheet XY-6,1 | EN | V3.01, S. 2")
    assert not reference_matches(expected, doc("Product Sheet XY-6,1", None, language="de"))
    assert not reference_matches(expected, doc("Product Sheet XY-6,1", None, version="V2.00"))
    assert reference_matches(expected, doc("Product Sheet XY-6,1", None, language=None, version=None))
    assert reference_matches(expected, doc("Product Sheet XY-6,1", None, version="V3.01.0"))


def test_glossary_terms_translate_kind_words() -> None:
    glossary = {"de": {"produktdatenblatt": ["product sheet"]}}
    assert names_match("Produktdatenblatt XY-6,1", "XY-6.1_Product Sheet_EN_V3.01", glossary)
    assert not names_match("Produktdatenblatt XY-6,1", "XY-6.1_Product Sheet_EN_V3.01")
    assert not names_match("Produktdatenblatt XY-6,1", "XY-6,1_Declaration of Performance", glossary)


def test_scores_use_file_names_and_save_them() -> None:
    parsed = parse_source_of_truth("Product Sheet XY-6,1 | EN | V3.01, S. 2")
    cited = [Citation(doc_id=7, title="XY-6,1", language="en", version="V3.01", page=2, text="XY-6,1 | EN | V3.01, p. 2")]
    without = score_sources(parsed, cited, failed=False)
    assert without.doc_match is False
    score = score_sources(parsed, cited, failed=False, file_names={7: SHEET_FILE})
    assert (score.doc_match, score.page_match) == (True, True)
    assert score.cited_docs[0]["file_name"] == SHEET_FILE
    retrieved = [RetrievedPage(doc_id=7, title="XY-6,1", page=2, language="en", version="V3.01"),
                 RetrievedPage(doc_id=8, title="XY-S-6,1", page=2, language="en", version="V3.01")]  # fmt: skip
    hit = score_retrieval(parsed, retrieved, file_names={7: SHEET_FILE, 8: SHEET_S_FILE})
    assert (hit.doc_in_context, hit.pages_in_context) == (True, 1)
    assert [d["file_name"] for d in hit.docs] == [SHEET_FILE, SHEET_S_FILE]
    # A saved run is read without the index: the file name stored in the record is used.
    assert score_retrieval(parsed, hit.docs).pages_in_context == 1


def test_rescore_uses_file_names_without_calling_apertus(tmp_path: Path, settings: Settings) -> None:
    rows = [dict(TRAIN_ROWS[0], **{"Source of truth": "Product Sheet XY-6,1 | EN | V1.0, S. 2"})]
    set_path = write_set(tmp_path / "train.jsonl", rows)
    items = load_eval_items(set_path)

    def answer(question: str) -> AnswerResult:
        return ANSWERS[question].model_copy(update={
            "citations": [Citation(doc_id=7, title="XY-6,1", language="en", version="V1.0", page=2, text="XY-6,1, p. 2")],
            "retrieved": [RetrievedPage(doc_id=7, title="XY-6,1", page=2, language="en")],
        })  # fmt: skip

    client = FakeJudgeClient()
    run = run_eval(set_name="train", items=items, answer_fn=answer, judge=make_judge(tmp_path, client), settings=settings,
                   flags=None, out_root=tmp_path / "eval", set_path=set_path, echo=lambda _: None)  # fmt: skip
    assert run.rows[0]["source"]["doc_match"] is False  # no file names known when the run was made
    calls = client.calls

    again = rescore_run(run.run_dir, settings=settings, file_names={7: SHEET_FILE.replace("V3.01", "V1.0")}, echo=lambda _: None)
    assert client.calls == calls
    assert again.rows[0]["source"]["page_match"] is True and again.rows[0]["retrieval"]["page_in_context"] is True
    assert again.rows[0]["must_have"] == run.rows[0]["must_have"]  # verdicts are reused
    assert (run.run_dir / "metrics.jsonl.before-rescore").is_file()
    assert json.loads((run.run_dir / "summary.json").read_text())["source"]["page"]["hit"] == 1


def test_rescore_refuses_a_rebuilt_index() -> None:
    answered = [AnsweredQuestion(id="A", response_time_s=1.0, result=result("q", "answer", "a", [citation("Sheet A", 2, doc_id=3)]))]
    check_file_names(answered, {3: "Sheet A"})
    with pytest.raises(RescoreError, match="rebuilt"):
        check_file_names(answered, {3: "Another document"})


# --------------------------------------------------------------------------- paired view of two judged runs

from sfs_assistant.eval.report import compare_question, compare_runs  # noqa: E402


def test_compare_question_outcomes() -> None:
    base = {"status_match": True, "must_have_score": 0.5, "must_not_violations": 0,
            "source": {"page_match": False}, "retrieval": {"page_in_context": True}, "response_time_s": 3.0}  # fmt: skip
    assert compare_question(base, dict(base, response_time_s=9.0)) == ("same", [])  # seconds never decide
    better_b = dict(base, must_have_score=1.0, source={"page_match": True})
    assert compare_question(base, better_b) == ("better B", ["must-have: 0.50→1.00", "source page: no→yes"])
    assert compare_question(better_b, base)[0] == "better A"
    mixed = dict(base, status_match=False, must_not_violations=None, retrieval={"page_in_context": None})
    mixed["must_have_score"] = 1.0
    outcome, changes = compare_question(base, mixed)
    assert outcome == "mixed" and "must-not: 0→n/a" in changes and "page in context: yes→n/a" in changes
    assert compare_question(base, dict(base, must_not_violations=1))[0] == "better A"  # fewer violations is better


def test_compare_two_judged_runs_lists_only_questions_that_differ(tmp_path: Path, settings: Settings) -> None:
    items = load_eval_items(write_set(tmp_path / "train.jsonl", TRAIN_ROWS))

    def worse(question: str) -> AnswerResult:  # T-1 loses its facts; the rest as in fake_answer
        if question == TRAIN_ROWS[0]["Question"]:
            return result(question, "answer", "It comes in several lengths.", [citation("Product_Sheet_XY-6.1", 2)])
        return fake_answer(question)

    a = run_eval(set_name="train", items=items, answer_fn=fake_answer, judge=make_judge(tmp_path), settings=settings,
                 flags=None, out_root=tmp_path / "eval", echo=lambda _: None)  # fmt: skip
    b = run_eval(set_name="train", items=items, answer_fn=worse, judge=make_judge(tmp_path), settings=settings,
                 flags="use_bm25=false", out_root=tmp_path / "eval", echo=lambda _: None)  # fmt: skip
    text = compare_runs([a.run_dir, b.run_dir])
    assert "4 paired; better in A 1, better in B 0, mixed 0, same 3" in text
    differing = [line for line in text.splitlines() if line.startswith("T-")]
    assert len(differing) == 1 and differing[0].startswith("T-1") and "must-have: 1.00→0.00" in differing[0]


def test_compare_question_on_extra_rows() -> None:
    a = {"failed": False, "agreement": "partly", "reviewed_source": {"page_match": True}, "retrieval": {"page_in_context": True}}
    assert compare_question(a, dict(a, agreement="agrees")) == ("better B", ["agreement: partly→agrees"])
    failed = dict(a, failed=True, agreement=None, retrieval={"page_in_context": None})
    outcome, changes = compare_question(a, failed)
    assert outcome == "better A" and changes[:2] == ["failed: no→yes", "agreement: partly→n/a"]
