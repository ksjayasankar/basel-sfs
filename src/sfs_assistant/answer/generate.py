"""The answering call (PRD 9.4) and the answer step as a whole: generate, check, cite (PRD 9.5).

One Apertus call per question. The only second call is the retry when a reply with status
`answer` cites no page from the context. If the retry still has no valid citation, the result is
`not_documented` with a fixed sentence from `answer.uncited_message` in settings, in the answer
language. The model's uncited text is dropped, because nothing ties it to a page. The retry call
itself also asks the model to switch to `not_documented` with its own wording when no page
supports the answer, so the fixed sentence is only the last resort.

Handoff pointers: for `not_documented` and `out_of_scope` the model names a handoffs.yaml entry in
`handoff`, and the code adds that entry's pointer after the answer, translated from
the entry's `translations` in handoffs.yaml (its English `pointer` when there is none). An unknown or
empty id falls back to the default entry. Measured on 4 December 2026: Apertus picks the right
entry reliably but leaves the pointer sentence out of its answer in about half the replies.
"""

from __future__ import annotations

import re
import time
from collections.abc import Mapping, Sequence
from typing import Any

from sfs_assistant.answer.cite import build_citations, transcribed_sources
from sfs_assistant.answer.evidence import Evidence, NamedProduct, RegistryEntry, build_evidence, registry_entries
from sfs_assistant.answer.prompt import build_messages
from sfs_assistant.answer.schema import AnswerResult, Confidence, ContextDocument, ModelAnswer, Status
from sfs_assistant.answer.stream import RESET, AnswerTextStream, EventCallback, delta, stage
from sfs_assistant.answer.verify import resolve_used_pages, unsupported_numbers
from sfs_assistant.config import Handoff, Settings, load_domain_notes, load_handoffs
from sfs_assistant.llm import ApertusClient, InvalidJSONError, LLMResult, StreamCallback


# Statuses whose reply ends with a handoff pointer (PRD 9.4 rules 2 and 3).
POINTER_STATUSES: frozenset[str] = frozenset({"not_documented", "out_of_scope"})


def select_handoff(handoff_id: str, handoffs: Sequence[Handoff]) -> Handoff:
    """The entry the model named, or the default entry if the id is empty or unknown."""
    wanted = handoff_id.strip().lower()
    for entry in handoffs:
        if entry.id.lower() == wanted:
            return entry
    return next(entry for entry in handoffs if entry.default)




def _words(text: str, min_chars: int) -> set[str]:
    return {word for word in re.findall(r"\w+", text.casefold()) if len(word) >= min_chars}


def with_pointer(answer: str, pointer: str, *, overlap_skip: float, word_min_chars: int) -> str:
    """Answer followed by the pointer, unless the model already gave it.

    The model is told not to write the pointer, but sometimes does, in its own words. The pointer is
    left out when at least `overlap_skip` of its words (of `word_min_chars` letters or more) already
    appear in the answer, so the reply does not say the same thing twice.
    """
    answer = answer.strip()
    pointer_words = _words(pointer, word_min_chars)
    if pointer in answer or (
        pointer_words and len(pointer_words & _words(answer, word_min_chars)) / len(pointer_words) >= overlap_skip
    ):
        return answer
    return f"{answer}\n\n{pointer}" if answer else pointer


class VisionAtAnswerNotBuiltError(NotImplementedError):
    """`features.vision_at_answer` is switched on, but vision at answer time (M9) is not built."""


def _check_features(settings: Settings) -> None:
    if settings.features.vision_at_answer:
        raise VisionAtAnswerNotBuiltError(
            "features.vision_at_answer is on, but sending page images at answer time is milestone M9 "
            "(priority P2) and is not built. Set features.vision_at_answer to false."
        )


def evidence_for(
    question: str,
    documents: Sequence[ContextDocument],
    settings: Settings,
    *,
    numbers: Sequence[str] = (),
    products: Sequence[NamedProduct] = (),
    registry: Mapping[tuple[str, str], RegistryEntry] | None = None,
) -> Evidence:
    """Registry lines and table rows for the article numbers and sized product codes the question names."""
    return build_evidence(
        documents,
        question=question,
        numbers=numbers,
        products=products,
        registry=registry or {},
        code_headers=settings.registry.product_table_code_headers,
        number_headers=settings.registry.product_table_number_headers,
        fill_headers=settings.answer.evidence_fill_headers,
        max_rows=settings.answer.evidence_max_rows,
    )


def generate(
    question: str,
    language: str,
    documents: Sequence[ContextDocument],
    *,
    client: ApertusClient,
    settings: Settings,
    handoffs: Sequence[Handoff] | None = None,
    domain_notes: str | None = None,
    citation_required_note: bool = False,
    evidence: Evidence | None = None,
    on_text: StreamCallback | None = None,
) -> tuple[ModelAnswer, dict[str, int], LLMResult]:
    """One answering call. Returns the model's reply, the short id map and the call's metrics.

    With no documents the call still happens: the rules then lead to `clarify`, `not_documented`
    or `out_of_scope`. With `on_text`, the call is streamed and the raw reply text goes to it piece
    by piece (`ApertusClient.chat_json`).
    """
    _check_features(settings)
    messages, id_map = build_messages(
        question,
        language,
        documents,
        handoffs=handoffs if handoffs is not None else load_handoffs(),
        domain_notes=domain_notes if domain_notes is not None else load_domain_notes(),
        collection_description=settings.answer.collection_description,
        citation_required_note=citation_required_note,
        evidence=evidence,
    )
    streaming: dict[str, Any] = {} if on_text is None else {"on_text": on_text}
    reply, result = client.chat_json(
        messages,
        schema=ModelAnswer,
        max_tokens=settings.llm.answer_max_tokens,
        retry_max_tokens=settings.llm.answer_retry_max_tokens,
        temperature=settings.llm.temperature,
        model=settings.answer_model(),
        **streaming,
    )
    return reply, id_map, result


def _draft_writer(on_event: EventCallback) -> StreamCallback:
    """Raw reply pieces in, draft events out: `delta` with the new answer characters, `reset` on None."""
    extractor = AnswerTextStream()

    def on_text(piece: str | None) -> None:
        nonlocal extractor
        if piece is None:
            extractor = AnswerTextStream()
            on_event(RESET)
            return
        new = extractor.feed(piece)
        if new:
            on_event(delta(new))

    return on_text


def _add(total: int | None, value: int | None) -> int | None:
    if value is None:
        return total
    return (total or 0) + value


def answer_question(
    question: str,
    language: str,
    documents: Sequence[ContextDocument],
    *,
    client: ApertusClient,
    settings: Settings,
    handoffs: Sequence[Handoff] | None = None,
    domain_notes: str | None = None,
    numbers: Sequence[str] = (),
    products: Sequence[NamedProduct] = (),
    index: Any | None = None,
    on_event: EventCallback | None = None,
) -> AnswerResult:
    """Generate, check citations and numbers, and build citations. Fills timings and token counts.

    `numbers` (article numbers as strings) and `products` (registry key, size, spelling in the
    question) are what the question names; they select the evidence rows (answer/evidence.py).
    `index` (the search index) supplies the product registry for the registry lines; without it the
    block has rows only.

    With `on_event`, the model calls are streamed and the draft answer text goes to `on_event` as
    `delta` events (`reset` when a further call follows, including the citation retry); a `check`
    stage event follows the last model call, before the checks. The result is the same as without.

    `timings["generate"]` covers the model calls (both, when the citation retry runs);
    `timings["verify"]` covers the checks and citation building. `llm_calls` counts gateway
    requests, including transient retries and the JSON correction retry inside the client.
    """
    _check_features(settings)
    handoffs = handoffs if handoffs is not None else load_handoffs()
    domain_notes = domain_notes if domain_notes is not None else load_domain_notes()
    registry = registry_entries(index, settings.registry.article_number_doc_types) if index is not None else {}
    evidence = evidence_for(question, documents, settings, numbers=numbers, products=products, registry=registry)

    llm_calls = 0
    prompt_tokens: int | None = None
    completion_tokens: int | None = None

    def record(result: LLMResult) -> None:
        nonlocal llm_calls, prompt_tokens, completion_tokens
        llm_calls += result.attempts
        prompt_tokens = _add(prompt_tokens, result.prompt_tokens)
        completion_tokens = _add(completion_tokens, result.completion_tokens)

    def call(note: bool) -> ModelAnswer:
        streaming: dict[str, Any] = {} if on_event is None else {"on_text": _draft_writer(on_event)}
        reply, _, result = generate(
            question,
            language,
            documents,
            client=client,
            settings=settings,
            handoffs=handoffs,
            domain_notes=domain_notes,
            citation_required_note=note,
            evidence=evidence,
            **streaming,
        )
        record(result)
        return reply

    generate_s = 0.0
    verify_s = 0.0
    error: str | None = None

    started = time.perf_counter()
    reply = call(False)
    generate_s += time.perf_counter() - started

    started = time.perf_counter()
    valid, _ = resolve_used_pages(reply.used_pages, documents)
    verify_s += time.perf_counter() - started

    uncited = reply.status == "answer" and not valid
    if uncited:
        started = time.perf_counter()
        if on_event is not None:
            on_event(RESET)  # the first reply's text is void; the retry's follows
        try:
            reply = call(True)
        except InvalidJSONError as exc:
            # The retry is only a second chance; an unusable reply ends as an uncited answer below.
            record(exc.result)
            error = f"citation retry: {exc}"
        else:
            uncited = False
        generate_s += time.perf_counter() - started

    if on_event is not None:
        on_event(stage("check"))
    started = time.perf_counter()
    if not uncited:
        valid, _ = resolve_used_pages(reply.used_pages, documents)
        uncited = reply.status == "answer" and not valid

    status: Status
    confidence: Confidence
    handoff: Handoff | None = None
    if uncited:
        status = "not_documented"
        answer_text = settings.answer.uncited_message_for(language)
        confidence = "low"
        valid = []
        handoff = select_handoff("", handoffs)
    else:
        status = reply.status
        answer_text = reply.answer.strip()
        confidence = reply.confidence
        if status in POINTER_STATUSES:
            handoff = select_handoff(reply.handoff, handoffs)

    citations, sources = build_citations(valid)
    missing = unsupported_numbers(
        answer_text,
        question=question,
        valid=valid,
        documents=documents,
        min_digits=settings.answer.number_check_min_digits,
    )
    if missing:
        confidence = "low"
    if handoff is not None:
        answer_text = with_pointer(
            answer_text,
            handoff.pointer_for(language),
            overlap_skip=settings.answer.pointer_overlap_skip,
            word_min_chars=settings.answer.pointer_word_min_chars,
        )
    verify_s += time.perf_counter() - started

    return AnswerResult(
        question=question,
        language=language,
        status=status,
        answer=answer_text,
        citations=citations,
        sources=sources,
        confidence=confidence,
        unsupported_numbers=missing,
        transcribed_sources=transcribed_sources(valid),
        handoff=handoff.id if handoff is not None else None,
        reasoning=reply.reasoning.strip(),
        timings={"generate": generate_s, "verify": verify_s},
        error=error,
        llm_calls=llm_calls,
        prompt_tokens=prompt_tokens,
        completion_tokens=completion_tokens,
    )


__all__ = [
    "POINTER_STATUSES",
    "VisionAtAnswerNotBuiltError",
    "answer_question",
    "generate",
    "select_handoff",
    "with_pointer",
]
