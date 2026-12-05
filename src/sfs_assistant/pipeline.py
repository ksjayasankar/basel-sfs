"""The question pipeline (PRD section 9): read the question, search, re-rank, pick pages, answer.

Entry points:

- `Pipeline(settings)`: builds its parts lazily and once (index, model server client, Apertus
  client, glossary, handoffs, domain notes). One instance is safe to share between threads.
- `Pipeline.answer(question) -> AnswerResult` and `Pipeline.answer_with_trace(question)`. With
  `on_event`, both report the stages (`search`, `rank`, `write`, then `check` from the answering
  step) and the draft answer text as it is written (`answer/stream.py`); the result is the same.
- module-level `answer(question)`: the PRD 9 entry point, on one lazily built default pipeline.

Timings, in seconds, under stable names: `read_question`, `translate_query` (only when on),
`embed_query`, `search`, `rerank`, `context`, then the answering step's `generate` and `verify`.
`response_time_s` is the wall time of the whole call.

Errors: an empty question raises `EmptyQuestionError`. When the model server or the Apertus
gateway cannot be reached or refuses a call, `ServiceError` names the stage and keeps the original
error as its cause. A feature flag whose feature is not built raises `FeatureNotBuiltError`. No
stage is skipped and no answer is invented.
"""

from __future__ import annotations

import logging
import threading
import time
from collections.abc import Mapping, Sequence
from typing import Any

from sfs_assistant.answer.generate import answer_question
from sfs_assistant.answer.schema import AnswerResult
from sfs_assistant.answer.stream import EventCallback, stage
from sfs_assistant.config import (
    DEFAULT_KEEPALIVE_S,
    Handoff,
    Settings,
    load_domain_notes,
    load_glossary,
    load_handoffs,
    load_settings,
)
from sfs_assistant.llm import ApertusClient, LLMError
from sfs_assistant.model_client import ModelServerClient, ModelServerError
from sfs_assistant.retrieval.context import (
    RetrievalTrace,
    build_documents,
    build_trace,
    retrieved_pages,
    select_pages,
)
from sfs_assistant.retrieval.entities import detect_language
from sfs_assistant.retrieval.rerank import document_bonus, rerank_pools
from sfs_assistant.retrieval.search import (
    FeatureNotBuiltError,
    SearchError,
    check_search_features,
    read_question,
    search_pools,
    translate_for_search,
)
from sfs_assistant.store import Index

logger = logging.getLogger(__name__)

WARM_UP_TEXT = "warm up"


class PipelineError(Exception):
    """Base class for errors raised by the question pipeline."""


class EmptyQuestionError(PipelineError, ValueError):
    """The question is empty or only whitespace."""


class ServiceError(PipelineError):
    """The model server or the Apertus gateway failed during a stage. The original error is `__cause__`."""

    def __init__(self, stage: str, error: Exception) -> None:
        service = "model server" if isinstance(error, ModelServerError) else "Apertus gateway"
        super().__init__(f"Stage {stage}: the {service} failed: {type(error).__name__}: {error}")
        self.stage = stage


def check_features(settings: Settings, index: Index) -> None:
    """Every switched-on feature flag must be runnable; fail before any work is done otherwise."""
    check_search_features(settings, index)
    if settings.features.vision_at_answer:
        raise FeatureNotBuiltError(
            "features.vision_at_answer is on, but sending page images at answer time is milestone M9 "
            "(docs/PRD.md section 12) and is not built. Set features.vision_at_answer to false."
        )


class Pipeline:
    """PRD section 9 as one object. Parts are built on first use; pass them in to replace them (tests)."""

    def __init__(
        self,
        settings: Settings | None = None,
        *,
        index: Index | None = None,
        model_client: ModelServerClient | None = None,
        llm_client: ApertusClient | None = None,
        glossary: Mapping[str, Mapping[str, Sequence[str]]] | None = None,
        handoffs: Sequence[Handoff] | None = None,
        domain_notes: str | None = None,
    ) -> None:
        self.settings = settings if settings is not None else load_settings()
        self._index = index
        self._model_client = model_client
        self._llm_client = llm_client
        self._glossary = glossary
        self._handoffs = list(handoffs) if handoffs is not None else None
        self._domain_notes = domain_notes
        self._bonus: dict[int, float] | None = None
        self._lock = threading.Lock()
        self._built = False

    # ------------------------------------------------------------------ parts

    def _build(self) -> None:
        if self._built:
            return
        with self._lock:
            if self._built:
                return
            settings = self.settings
            if self._index is None:
                self._index = Index.open(settings.paths.index, settings)
            check_features(settings, self._index)
            if self._glossary is None:
                self._glossary = load_glossary()
            if self._handoffs is None:
                self._handoffs = load_handoffs()
            if self._domain_notes is None:
                self._domain_notes = load_domain_notes()
            if self._model_client is None:
                self._model_client = ModelServerClient(settings)
            if self._llm_client is None:
                self._llm_client = ApertusClient(settings)
            self._bonus = document_bonus(self._index.docs, settings)
            self._built = True

    @property
    def index(self) -> Index:
        self._build()
        assert self._index is not None
        return self._index

    # ------------------------------------------------------------------ public

    def warm_up(self) -> None:
        """Load everything and touch each service once, so the first question pays no start-up cost."""
        self._build()
        settings = self.settings
        keep = settings.languages.keep
        detect_language(WARM_UP_TEXT, allowed=keep, default=keep[0])
        assert self._model_client is not None
        _stage("warm_up", lambda: self._model_client.embed_texts([WARM_UP_TEXT], "query"))  # type: ignore[union-attr]
        if settings.features.use_rerank:
            _stage(
                "warm_up",
                lambda: self._model_client.rerank(  # type: ignore[union-attr]
                    WARM_UP_TEXT,
                    [WARM_UP_TEXT],
                    instruction=settings.retrieval.rerank_instruction,
                    model=settings.features.reranker,
                    max_doc_tokens=settings.retrieval.rerank_max_tokens,
                ),
            )
        # With the default idle time the connection would close before the first question anyway.
        if settings.llm.keepalive_s > DEFAULT_KEEPALIVE_S:
            assert self._llm_client is not None
            try:
                self._llm_client.open_connection()
            except Exception as error:  # noqa: BLE001 - a warm-up nicety must never stop the pipeline
                logger.warning("Warm-up could not open a gateway connection (%s); the first question opens it.", type(error).__name__)

    def answer(
        self, question: str, *, language_hint: str | None = None, on_event: EventCallback | None = None
    ) -> AnswerResult:
        """PRD 9.1 to 9.5 for one question.

        `language_hint` (the UI's language) is the answer language only when the question's own
        language cannot be detected; see `read_question`. `on_event` receives the stages and the
        draft answer text (see `answer_with_trace`).
        """
        return self.answer_with_trace(question, language_hint=language_hint, on_event=on_event)[0]

    def answer_with_trace(
        self, question: str, *, language_hint: str | None = None, on_event: EventCallback | None = None
    ) -> tuple[AnswerResult, RetrievalTrace]:
        """The answer and a trace of the retrieval (pools, guarantees, small document pages, dropped pages).

        With `on_event`: stage `search` before the question is read, `rank` before the re-rank,
        `write` before the answering step, which then streams the model call (draft `delta` and
        `reset` events, then stage `check`). Everything before the returned result is a draft.
        """
        started = time.perf_counter()
        if not isinstance(question, str) or not question.strip():
            raise EmptyQuestionError("The question is empty.")
        question = question.strip()
        if on_event is not None:
            on_event(stage("search"))
        self._build()
        index, settings = self._index, self.settings
        model_client, llm_client = self._model_client, self._llm_client
        assert index is not None and model_client is not None and llm_client is not None
        assert self._glossary is not None and self._bonus is not None
        timings: dict[str, float] = {}

        def timed(name: str, step: Any) -> Any:
            begin = time.perf_counter()
            try:
                return _stage(name, step)
            finally:
                timings[name] = time.perf_counter() - begin

        info = timed(
            "read_question",
            lambda: read_question(question, index, settings, self._glossary, default_language=language_hint),
        )
        if settings.features.translate_query:
            info = timed("translate_query", lambda: translate_for_search(info, llm_client, settings))
        query_vec = timed("embed_query", lambda: model_client.embed_texts([info.search_text], "query")[0])
        pools = timed("search", lambda: search_pools(info, query_vec, index, settings))
        if on_event is not None:
            on_event(stage("rank"))
        timed("rerank", lambda: rerank_pools(pools, question, index, model_client, settings, self._bonus))
        selection = timed("context", lambda: select_pages(pools, index, settings))
        begin = time.perf_counter()
        documents = build_documents(selection, index)
        retrieved = retrieved_pages(selection, index)
        timings["context"] += time.perf_counter() - begin

        if on_event is not None:
            on_event(stage("write"))
        result = _stage(
            "generate",
            lambda: answer_question(
                question,
                info.language,
                documents,
                client=llm_client,
                settings=settings,
                handoffs=self._handoffs,
                domain_notes=self._domain_notes,
                numbers=info.numbers,
                products=[(product.key, product.variant, product.surface) for product in info.products],
                index=index,
                on_event=on_event,
            ),
        )
        trace = build_trace(info, pools, selection, index, timings)
        result = result.model_copy(
            update={
                "timings": {**timings, **result.timings},
                "response_time_s": time.perf_counter() - started,
                "retrieved": retrieved,
            }
        )
        return result, trace


def _stage(name: str, step: Any) -> Any:
    """Run one stage; service failures become a `ServiceError` that names the stage."""
    try:
        return step()
    except (ModelServerError, LLMError) as error:
        raise ServiceError(name, error) from error


# --------------------------------------------------------------------------- text output for `sfs ask`


def _score(value: float | None) -> str:
    return "-" if value is None else f"{value:.3f}"


def _where(title: str, page: int, part: int) -> str:
    return f"{title}, p. {page}" + (f" part {part}" if part > 1 else "")


def format_timings(timings: Mapping[str, float], total: float) -> str:
    stages = ", ".join(f"{name} {seconds:.2f}" for name, seconds in timings.items())
    return f"Timings (s): {stages} | total {total:.2f}"


def format_repairs(result: AnswerResult) -> list[str]:
    """One line per repair that acted (answer.repair_short_ids, clarify_codes, unsupported_codes)."""
    repairs = result.repairs
    if repairs is None:
        return []
    lines = []
    if repairs.retry:
        found = f" ({', '.join(repairs.retry_codes)})" if repairs.retry_codes else ""
        failed = f"; unusable, first reply kept: {repairs.retry_error}" if repairs.retry_error else ""
        lines.append(f"Second call: {repairs.retry}{found}{failed}")
    if repairs.short_ids:
        lines.append("Document ids replaced: " + "; ".join(f"{i} -> {t}" for i, t in repairs.short_ids.items()))
    if repairs.short_ids_unknown:
        lines.append("Document ids of no context document, left: " + ", ".join(repairs.short_ids_unknown))
    if repairs.clarify_stripped:
        lines.append("Removed from the question back: " + "; ".join(repairs.clarify_stripped))
    if repairs.clarify_codes_left:
        lines.append("Product codes left in the question back: " + ", ".join(repairs.clarify_codes_left))
    return lines


def format_result(result: AnswerResult) -> str:
    """Answer, sources (one per line), status, confidence and per-stage timings."""
    lines = [result.answer.strip(), "", "Sources:"]
    lines.extend(f"  {source}" for source in result.sources or ["(none)"])
    lines.append("")
    lines.append(f"Status: {result.status} | Confidence: {result.confidence} | Language: {result.language}")
    if result.unsupported_numbers:
        lines.append("Numbers not found on a cited page: " + ", ".join(result.unsupported_numbers))
    if result.unsupported_codes:
        lines.append("Product codes not in the question or on a cited page: " + ", ".join(result.unsupported_codes))
    lines.extend(format_repairs(result))
    if result.error:
        lines.append(f"Note: {result.error}")
    lines.append(format_timings(result.timings, result.response_time_s))
    return "\n".join(lines)


def format_trace(trace: RetrievalTrace) -> str:
    """Context pages and each pool's ranking: titles, pages and scores only, never page text."""
    found = ", ".join(f"{p.surface} -> {p.key}" + (f" (size {p.variant})" if p.variant else "") for p in trace.products)
    lines = [
        f"Language: {trace.language}",
        f"Products: {found or '(none)'}",
        f"Article numbers: {', '.join(trace.numbers) or '(none)'}",
    ]
    if trace.translation:
        lines.append(f"Translation for search: {trace.translation}")
    lines.append(f"Context ({len(trace.context)} pages, about {trace.estimated_tokens} tokens):")
    for item in trace.context:
        mark = {"pinned": "P", "registry": "R", "own": "O", "guarantee": "G", "small_document": "S"}.get(item.reason, " ")
        lines.append(f"  {mark} {_where(item.title, item.page, item.part)}  [{item.pool}, score {_score(item.score)}]")
    if trace.dropped:
        lines.append("Dropped by the token cap:")
        lines.extend(f"    {_where(item.title, item.page, item.part)}  [{item.pool}]" for item in trace.dropped)
    for pool in trace.pools:
        lines.append(f"Pool {pool.name} ({len(pool.candidates)} pages, guarantee {pool.guarantee}):")
        for position, c in enumerate(pool.candidates, start=1):
            lines.append(
                f"  {position:>2}. {_where(c.title, c.page, c.part)}  search #{c.search_rank} {c.search_score:.4f}"
                f"  rerank {_score(c.rerank_score)} + {c.bonus:.3f}"
            )
    return "\n".join(lines)


_default: Pipeline | None = None
_default_lock = threading.Lock()


def default_pipeline() -> Pipeline:
    """The pipeline behind the module-level `answer`, built on first use."""
    global _default
    if _default is None:
        with _default_lock:
            if _default is None:
                _default = Pipeline()
    return _default


def answer(question: str) -> AnswerResult:
    """PRD section 9 entry point, on one shared default pipeline."""
    return default_pipeline().answer(question)


__all__ = [
    "EmptyQuestionError",
    "FeatureNotBuiltError",
    "Pipeline",
    "PipelineError",
    "RetrievalTrace",
    "SearchError",
    "ServiceError",
    "answer",
    "check_features",
    "default_pipeline",
    "format_result",
    "format_timings",
    "format_trace",
]
