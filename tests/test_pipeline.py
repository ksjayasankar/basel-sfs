"""The question pipeline (PRD section 9) and `sfs ask`, with a synthetic index and fake services."""

from __future__ import annotations

import json
import threading
from pathlib import Path
from typing import Any

import pytest
from typer.testing import CliRunner

from sfs_assistant import pipeline as pipeline_module
from sfs_assistant.answer.schema import AnswerResult, ModelAnswer
from sfs_assistant.config import Handoff, Settings
from sfs_assistant.llm import GatewayError, LLMResult
from sfs_assistant.model_client import ModelServerUnavailableError
from sfs_assistant.pipeline import (
    EmptyQuestionError,
    FeatureNotBuiltError,
    Pipeline,
    RetrievalTrace,
    ServiceError,
)
from sfs_assistant.store import Index
from tests.test_search import FakeModelClient, SyntheticIndex, build_synthetic_index, make_settings

STAGES = ["read_question", "embed_query", "search", "rerank", "context", "generate", "verify"]
HANDOFFS = [Handoff(id="support", applies_when="Anything else.", pointer="Contact support.", default=True)]


def llm_result() -> LLMResult:
    return LLMResult(text="{}", latency_s=0.1, prompt_tokens=900, completion_tokens=50, model="apertus-test",
                     attempts=1, finish_reason="stop")  # fmt: skip


class FakeApertus:
    """Stands in for ApertusClient: records the context it was given and answers from the first page."""

    def __init__(self, fail: Exception | None = None, translation: str = "How long is it?") -> None:
        self.fail = fail
        self.translation = translation
        self.json_calls: list[list[dict[str, Any]]] = []
        self.chat_calls: list[list[dict[str, Any]]] = []

    def chat(self, messages: list[dict[str, Any]], **kwargs: Any) -> LLMResult:
        self.chat_calls.append(messages)
        return llm_result().model_copy(update={"text": self.translation})

    def chat_json(self, messages: list[dict[str, Any]], **kwargs: Any) -> tuple[ModelAnswer, LLMResult]:
        if self.fail is not None:
            raise self.fail
        self.json_calls.append(messages)
        has_pages = '<page num="' in messages[-1]["content"]
        reply = ModelAnswer(
            reasoning="r",
            status="answer" if has_pages else "not_documented",
            answer="It is documented." if has_pages else "Not documented.",
            used_pages=[{"doc": "D1", "page": 1}] if has_pages else [],
            confidence="high",
        )
        return reply, llm_result()


@pytest.fixture
def env(fake_env: None, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("MODEL_SERVER_URL", "http://model-server.invalid")
    monkeypatch.setenv("MODEL_SERVER_TOKEN", "token-for-tests")


@pytest.fixture
def synthetic(tmp_path: Path, env: None) -> SyntheticIndex:
    return build_synthetic_index(tmp_path / "index", make_settings())


def make_pipeline(synthetic: SyntheticIndex, overrides: str = "", *, model: FakeModelClient | None = None,
                  llm: FakeApertus | None = None) -> Pipeline:  # fmt: skip
    return Pipeline(
        make_settings(overrides),
        index=synthetic.index,
        model_client=model or FakeModelClient(synthetic.index, {}),  # type: ignore[arg-type]
        llm_client=llm or FakeApertus(),  # type: ignore[arg-type]
        glossary={"de": {"länge": ["length"]}},
        handoffs=HANDOFFS,
        domain_notes="Notes.",
    )


def test_answer_runs_every_stage_and_records_timings(synthetic: SyntheticIndex) -> None:
    model = FakeModelClient(synthetic.index, {synthetic.row("sheet_ab", 2): 0.9})
    llm = FakeApertus()
    pipeline = make_pipeline(synthetic, model=model, llm=llm)
    result = pipeline.answer("  Bis zu welcher Länge gibt es die AB-6,1?  ")
    assert isinstance(result, AnswerResult)
    assert list(result.timings) == STAGES
    assert all(value >= 0 for value in result.timings.values())
    assert result.response_time_s >= sum(result.timings.values()) - 1e-6
    assert result.language == "de" and result.status == "answer"
    # One query embedding, of the glossary-expanded question; the re-ranker and Apertus get the question.
    assert model.embed_calls == [(["Bis zu welcher Länge gibt es die AB-6,1? length"], "query")]
    assert model.rerank_calls[0]["query"] == "Bis zu welcher Länge gibt es die AB-6,1?"
    user = llm.json_calls[0][-1]["content"]
    assert "Question: Bis zu welcher Länge gibt es die AB-6,1?" in user
    assert "length" not in user.split("Question:")[1]
    # The re-ranked product sheet page is first in the context and cited.
    assert result.retrieved[0].text == "Product Sheet AB-6,1 | EN | V3.01, p. 2"
    assert result.retrieved[0].guaranteed and result.retrieved[0].pool == "product:AB6.1"
    assert result.sources == ["Product Sheet AB-6,1 | EN | V3.01, p. 1"]
    assert '<document id="D1" title="Product Sheet AB-6,1"' in user


class StreamingFakeApertus(FakeApertus):
    """FakeApertus that hands out its reply's JSON piece by piece when given `on_text`."""

    def chat_json(self, messages: list[dict[str, Any]], **kwargs: Any) -> tuple[ModelAnswer, LLMResult]:
        reply, result = super().chat_json(messages, **kwargs)
        on_text = kwargs.get("on_text")
        if on_text is not None:
            text = reply.model_dump_json(by_alias=True)
            for start in range(0, len(text), 5):
                on_text(text[start : start + 5])
        return reply, result


def test_answer_reports_stages_and_draft_in_order(synthetic: SyntheticIndex) -> None:
    model = FakeModelClient(synthetic.index, {synthetic.row("sheet_ab", 2): 0.9})
    llm = StreamingFakeApertus()
    events: list[Any] = []
    pipeline = make_pipeline(synthetic, model=model, llm=llm)
    result = pipeline.answer("Bis zu welcher Länge gibt es die AB-6,1?", on_event=events.append)
    stages = [event.stage for event in events if event.kind == "stage"]
    assert stages == ["search", "rank", "write", "check"]
    kinds = [event.kind for event in events]
    first_delta = kinds.index("delta")
    assert kinds[:first_delta] == ["stage"] * 3 and kinds[-1] == "stage"
    assert set(kinds[first_delta:-1]) == {"delta"}
    assert "".join(event.text for event in events if event.kind == "delta") == result.answer == "It is documented."
    # The same result as without a callback, apart from the time measurements.
    plain = make_pipeline(synthetic, model=FakeModelClient(synthetic.index, {synthetic.row("sheet_ab", 2): 0.9})).answer(
        "Bis zu welcher Länge gibt es die AB-6,1?"
    )
    assert result.model_dump(exclude={"timings", "response_time_s"}) == plain.model_dump(exclude={"timings", "response_time_s"})


def test_empty_question_fails_before_any_event(synthetic: SyntheticIndex) -> None:
    events: list[Any] = []
    with pytest.raises(EmptyQuestionError):
        make_pipeline(synthetic).answer("   ", on_event=events.append)
    assert events == []


def test_answer_with_trace(synthetic: SyntheticIndex) -> None:
    result, trace = make_pipeline(synthetic).answer_with_trace("What is article 2156413?")
    assert isinstance(trace, RetrievalTrace)
    assert trace.numbers == ["2156413"]
    assert [pool.name for pool in trace.pools] == ["number:2156413", "broad"]
    assert len(trace.context) == len(result.retrieved)
    assert set(trace.timings) == set(STAGES[:5])


def test_language_hint_is_the_fallback_answer_language(synthetic: SyntheticIndex) -> None:
    pipeline = make_pipeline(synthetic)
    keep = pipeline.settings.languages.keep
    # Code-only question: detection falls back, the hint decides; an unknown hint is ignored.
    assert pipeline.answer("2156413", language_hint="fr").language == "fr"
    assert pipeline.answer("2156413", language_hint="xx").language == keep[0]
    assert pipeline.answer("2156413").language == keep[0]
    # A question whose language is detected keeps it.
    assert pipeline.answer("Bis zu welcher Länge gibt es die AB-6,1?", language_hint="fr").language == "de"
    result, trace = pipeline.answer_with_trace("2156413", language_hint="it")
    assert result.language == "it" and trace.language == "it"


def test_translate_query_is_its_own_stage(synthetic: SyntheticIndex) -> None:
    llm = FakeApertus(translation="Up to which length is the AB-6,1 available?")
    model = FakeModelClient(synthetic.index, {})
    pipeline = make_pipeline(synthetic, "translate_query=true", model=model, llm=llm)
    result, trace = pipeline.answer_with_trace("Bis zu welcher Länge gibt es die AB-6,1?")
    assert "translate_query" in result.timings
    assert list(result.timings)[:2] == ["read_question", "translate_query"]
    assert len(llm.chat_calls) == 1
    assert model.embed_calls[0][0][0].endswith("\nUp to which length is the AB-6,1 available?")
    assert trace.translation == "Up to which length is the AB-6,1 available?"
    assert "Up to which length" not in llm.json_calls[0][-1]["content"]


def test_rerank_off_still_times_the_stage(synthetic: SyntheticIndex) -> None:
    model = FakeModelClient(synthetic.index, {})
    result = make_pipeline(synthetic, "use_rerank=false", model=model).answer("AB-6,1?")
    assert model.rerank_calls == []
    assert "rerank" in result.timings
    assert all(page.score is None for page in result.retrieved)


def test_bm25_off_and_context_pages_flags(synthetic: SyntheticIndex) -> None:
    result = make_pipeline(synthetic, "use_bm25=false,context_pages=1,retrieval.small_document_pages=0").answer(
        "Which tool manual chapter?"
    )
    assert len(result.retrieved) == 1


def test_nothing_retrieved_still_calls_apertus_with_an_empty_context(synthetic: SyntheticIndex) -> None:
    llm = FakeApertus()
    result = make_pipeline(synthetic, "retrieval.broad_pool_size=0", llm=llm).answer("What does it cost?")
    assert len(llm.json_calls) == 1
    assert "No pages were found" in llm.json_calls[0][-1]["content"]
    assert result.status == "not_documented" and result.retrieved == []


@pytest.mark.parametrize("question", ["", "   ", "\n\t"])
def test_empty_question_fails(synthetic: SyntheticIndex, question: str) -> None:
    with pytest.raises(EmptyQuestionError, match="empty"):
        make_pipeline(synthetic).answer(question)


def test_model_server_failure_names_the_stage(synthetic: SyntheticIndex) -> None:
    down = ModelServerUnavailableError("Model server did not answer", url="http://x", attempts=3, status_code=None)
    with pytest.raises(ServiceError, match="embed_query.*model server") as caught:
        make_pipeline(synthetic, model=FakeModelClient(synthetic.index, fail=down)).answer("AB-6,1?")
    assert caught.value.stage == "embed_query" and caught.value.__cause__ is down


def test_gateway_failure_names_the_stage(synthetic: SyntheticIndex) -> None:
    error = GatewayError("Gateway call failed after 4 attempts", status_code=503, attempts=4)
    with pytest.raises(ServiceError, match="generate.*Apertus gateway"):
        make_pipeline(synthetic, llm=FakeApertus(fail=error)).answer("AB-6,1?")


def test_features_not_built_fail_before_any_work(synthetic: SyntheticIndex) -> None:
    model = FakeModelClient(synthetic.index, {})
    with pytest.raises(FeatureNotBuiltError, match="M9"):
        make_pipeline(synthetic, "use_image_vectors=true", model=model).answer("AB-6,1?")
    with pytest.raises(FeatureNotBuiltError, match="M9"):
        make_pipeline(synthetic, "vision_at_answer=true", model=model).answer("AB-6,1?")
    assert model.embed_calls == []


def test_warm_up_touches_each_service_once(synthetic: SyntheticIndex) -> None:
    model = FakeModelClient(synthetic.index, {})
    make_pipeline(synthetic, model=model).warm_up()
    assert len(model.embed_calls) == 1 and len(model.rerank_calls) == 1
    model = FakeModelClient(synthetic.index, {})
    make_pipeline(synthetic, "use_rerank=false", model=model).warm_up()
    assert len(model.embed_calls) == 1 and model.rerank_calls == []


def test_parts_are_built_lazily_once_across_threads(synthetic: SyntheticIndex, monkeypatch: pytest.MonkeyPatch) -> None:
    opened: list[Path] = []

    def fake_open(index_dir: Path, settings: Settings) -> Index:
        opened.append(index_dir)
        return synthetic.index

    monkeypatch.setattr(pipeline_module.Index, "open", staticmethod(fake_open))
    model = FakeModelClient(synthetic.index, {})
    pipeline = Pipeline(make_settings(), model_client=model, llm_client=FakeApertus(),  # type: ignore[arg-type]
                        handoffs=HANDOFFS, domain_notes="Notes.")  # fmt: skip
    assert opened == []  # nothing is loaded at construction
    results: list[AnswerResult] = []
    threads = [threading.Thread(target=lambda: results.append(pipeline.answer("AB-6,1?"))) for _ in range(6)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert len(opened) == 1 and len(results) == 6


def test_module_level_answer_uses_one_default_pipeline(monkeypatch: pytest.MonkeyPatch) -> None:
    built: list[object] = []

    class Stub:
        def __init__(self) -> None:
            built.append(self)

        def answer(self, question: str) -> str:
            return f"answer to {question}"

    monkeypatch.setattr(pipeline_module, "Pipeline", Stub)
    monkeypatch.setattr(pipeline_module, "_default", None)
    assert pipeline_module.answer("q1") == "answer to q1"
    assert pipeline_module.answer("q2") == "answer to q2"
    assert len(built) == 1


# --------------------------------------------------------------------------- sfs ask


def fake_result() -> AnswerResult:
    return AnswerResult(
        question="Q?", language="de", status="clarify", answer="Welches Produkt meinen Sie?", citations=[],
        sources=["Product Sheet AB-6,1 | EN | V3.01, p. 2", "Katalog 2025 | DE, p. 7"], confidence="medium",
        timings={"read_question": 0.01, "embed_query": 0.02, "generate": 1.5}, response_time_s=1.6,
    )  # fmt: skip


def fake_trace() -> RetrievalTrace:
    return RetrievalTrace(
        question="Q?", language="de", products=[], numbers=[], search_text="Q?", translation=None, pools=[
            {"name": "broad", "kind": "broad", "key": None, "guarantee": 0, "candidates": [
                {"row": 3, "doc_id": 1, "title": "Product Sheet AB-6,1", "page": 2, "part": 1, "search_rank": 1,
                 "search_score": 0.03, "rerank_score": 0.9, "bonus": 0.07, "final_score": 0.97}]}],
        context=[{"row": 3, "doc_id": 1, "title": "Product Sheet AB-6,1", "page": 2, "part": 1, "pool": "broad",
                  "reason": "fill", "guaranteed": False, "score": 0.97, "tokens": 500}],
        dropped=[], estimated_tokens=500,
    )  # type: ignore[arg-type]  # fmt: skip


class FakeCliPipeline:
    flags: list[str] = []
    fail: Exception | None = None

    def __init__(self, settings: Settings) -> None:
        FakeCliPipeline.flags.append(settings.features.reranker)

    def warm_up(self) -> None:
        pass

    def answer(self, question: str) -> AnswerResult:
        if FakeCliPipeline.fail is not None:
            raise FakeCliPipeline.fail
        return fake_result()

    def answer_with_trace(self, question: str) -> tuple[AnswerResult, RetrievalTrace]:
        return self.answer(question), fake_trace()


@pytest.fixture
def cli_app(monkeypatch: pytest.MonkeyPatch, env: None) -> Any:
    from sfs_assistant import cli

    FakeCliPipeline.flags = []
    FakeCliPipeline.fail = None
    monkeypatch.setattr(pipeline_module, "Pipeline", FakeCliPipeline)
    return cli.app


def test_ask_prints_answer_sources_status_and_timings(cli_app: Any) -> None:
    outcome = CliRunner().invoke(cli_app, ["ask", "Q?", "--flags", "reranker=Qwen/Qwen3-Reranker-0.6B"])
    assert outcome.exit_code == 0, outcome.output
    out = outcome.stdout
    assert "Welches Produkt meinen Sie?" in out
    assert "  Product Sheet AB-6,1 | EN | V3.01, p. 2\n  Katalog 2025 | DE, p. 7" in out
    assert "Status: clarify | Confidence: medium" in out
    assert "read_question 0.01" in out and "generate 1.50" in out and "total 1.60" in out
    assert FakeCliPipeline.flags == ["Qwen/Qwen3-Reranker-0.6B"]


def test_ask_json(cli_app: Any) -> None:
    outcome = CliRunner().invoke(cli_app, ["ask", "Q?", "--json"])
    assert outcome.exit_code == 0
    data = json.loads(outcome.stdout)
    assert data["status"] == "clarify" and data["sources"][0].startswith("Product Sheet")


def test_ask_trace_shows_titles_and_pages(cli_app: Any) -> None:
    outcome = CliRunner().invoke(cli_app, ["ask", "Q?", "--trace"])
    assert outcome.exit_code == 0
    assert "Context (1 pages" in outcome.stdout
    assert "Product Sheet AB-6,1, p. 2  [broad, score 0.970]" in outcome.stdout
    assert "Pool broad (1 pages, guarantee 0)" in outcome.stdout


def test_ask_json_with_trace_keeps_stdout_json(cli_app: Any) -> None:
    outcome = CliRunner().invoke(cli_app, ["ask", "Q?", "--json", "--trace"])
    assert outcome.exit_code == 0
    assert json.loads(outcome.stdout)["status"] == "clarify"
    assert "Pool broad" in outcome.stderr


def test_ask_error_exits_non_zero(cli_app: Any) -> None:
    FakeCliPipeline.fail = ServiceError("embed_query", ModelServerUnavailableError("down", url="u", attempts=1, status_code=None))
    outcome = CliRunner().invoke(cli_app, ["ask", "Q?"])
    assert outcome.exit_code == 1
    assert "ServiceError" in outcome.stderr and "embed_query" in outcome.stderr


def test_ask_bad_flag_exits_non_zero(cli_app: Any) -> None:
    outcome = CliRunner().invoke(cli_app, ["ask", "Q?", "--flags", "no_such_flag=1"])
    assert outcome.exit_code == 1
    assert "Unknown setting" in outcome.stderr
