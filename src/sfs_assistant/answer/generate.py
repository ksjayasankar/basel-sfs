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

Repairs after the reply (harness wave 2, change 1), each behind a setting whose old value keeps the
old behaviour exactly (same calls, same result, `repairs` None):

- `answer.repair_short_ids: true`: an internal document id (D1, D2) standing alone in the final
  answer is replaced by its document's title, in code (`verify.repair_internal_ids`).
- `answer.clarify_codes`: for status `clarify`, product codes the question did not name.
  `strip` removes a bracketed group or "for example" clause holding them (`verify.strip_clarify_codes`);
  `retry` strips first and, only when such codes remain, makes the second call with
  `CLARIFY_CODES_NOTE`; what the second reply still has is stripped where possible and kept otherwise.
- `answer.unsupported_codes`: for status `answer`, product codes neither in the question nor on a
  cited page (`verify.unsupported_codes`). `flag` lowers the confidence and lists them in
  `unsupported_codes`; `retry` makes the second call with a note that names them, then flags.

At most ONE extra call per question: the citation retry, the ask-back retry and the code retry
share it, and the second reply is never followed by a third call. A reply has one status, so only
the citation and the code checks can fail together (both are for status `answer`); then the
citation note alone is sent, because without a cited page every code counts as unsupported and
naming them would push the model to drop codes that the right page may show. The second reply is
checked again in full and flagged or stripped as above.

The product codes come from the index's registry and aliases (`verify.ProductCodes.from_index`),
the same reading as `eval/invariants.py` uses, so the measure and the repair share one definition.
"""

from __future__ import annotations

import re
import time
from collections.abc import Mapping, Sequence
from typing import Any

from sfs_assistant.answer.cite import build_citations, transcribed_sources
from sfs_assistant.answer.evidence import Evidence, NamedProduct, RegistryEntry, build_evidence, registry_entries
from sfs_assistant.answer.prompt import ANSWER, STATUS, USED_PAGES, build_messages
from sfs_assistant.answer.schema import (
    AnswerRepairs,
    AnswerResult,
    Confidence,
    ContextDocument,
    ModelAnswer,
    RetryReason,
    Status,
)
from sfs_assistant.answer.stream import RESET, AnswerTextStream, EventCallback, delta, stage
from sfs_assistant.answer.verify import (
    CodeLookup,
    ProductCodes,
    repair_internal_ids,
    resolve_used_pages,
    strip_clarify_codes,
    unsupported_codes,
    unsupported_numbers,
)
from sfs_assistant.config import AnswerSettings, Handoff, Settings, load_domain_notes, load_handoffs
from sfs_assistant.llm import ApertusClient, InvalidJSONError, LLMResult, StreamCallback


# Statuses whose reply ends with a handoff pointer (PRD 9.4 rules 2 and 3).
POINTER_STATUSES: frozenset[str] = frozenset({"not_documented", "out_of_scope"})

# Notes for the one second call, in the style of `prompt.CITATION_REQUIRED_NOTE`: general wording,
# no product named except the codes the first reply itself wrote.
CLARIFY_CODES_NOTE = f"""\
Note: with "{STATUS}" "clarify", "{ANSWER}" is only the question back and names no product code or product name from the pages, not even as an example or in brackets. Ask in general words for the information that is missing."""


def unsupported_codes_note(codes: Sequence[str]) -> str:
    """The note for a second call after an answer named product codes that no cited page shows."""
    listed = ", ".join(f'"{code}"' for code in codes)
    return (
        f'Note: a reply with "{STATUS}" "answer" names a product code only when the question or a page cited in '
        f'"{USED_PAGES}" shows that code. A draft reply to this question named {listed} without such a page: '
        f'cite the page that shows each code, or leave the code out.'
    )


REPAIR_VALUES: dict[str, tuple[Any, ...]] = {
    "repair_short_ids": (False, True),
    "clarify_codes": ("keep", "strip", "retry"),
    "unsupported_codes": ("off", "flag", "retry"),
}
OLD_VALUES: dict[str, Any] = {"repair_short_ids": False, "clarify_codes": "keep", "unsupported_codes": "off"}


class RepairSettingError(ValueError):
    """A repair setting has a value that is not built, or needs the product registry and has none."""


def repairs_on(options: AnswerSettings) -> bool:
    """True when any repair setting is not at its old value. Unbuilt values raise `RepairSettingError`."""
    on = False
    for name, allowed in REPAIR_VALUES.items():
        value = getattr(options, name)
        if value not in allowed:
            raise RepairSettingError(
                f"answer.{name} is {value!r}; the values built are {', '.join(repr(v) for v in allowed)}."
            )
        on = on or value != OLD_VALUES[name]
    return on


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
    index: Any | None = None,
) -> Evidence:
    """Registry lines and table rows for the article numbers and sized product codes the question names.

    With `answer.unknown_code_note` and an `index`, the block also gets a line for each product code of
    the question that names no known product and stands on no page (answer/evidence.py docstring).
    """
    unknown: list[str] = []
    if settings.answer.unknown_code_note and index is not None:
        from sfs_assistant.answer.evidence import UNKNOWN_CODE_LIMIT
        from sfs_assistant.retrieval.search import unknown_product_codes

        unknown = [token.surface for token in unknown_product_codes(question, index, limit=UNKNOWN_CODE_LIMIT)]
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
        unknown_codes=unknown,
        sizes_apart_max=settings.answer.sizes_apart_max,
        strict_fill=settings.answer.evidence_fill_strict,
        conflict_rows=settings.answer.evidence_conflict_rows,
        single_size=settings.answer.single_size_as_sized,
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
    notes: Sequence[str] = (),
    evidence: Evidence | None = None,
    on_text: StreamCallback | None = None,
) -> tuple[ModelAnswer, dict[str, int], LLMResult]:
    """One answering call. Returns the model's reply, the short id map and the call's metrics.

    With no documents the call still happens: the rules then lead to `clarify`, `not_documented`
    or `out_of_scope`. With `on_text`, the call is streamed and the raw reply text goes to it piece
    by piece (`ApertusClient.chat_json`). `notes` (repair notes for a second call) are added at the
    end of the user message, after the citation note when that is on; none by default.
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
        options=settings.answer,
    )
    if notes:
        last = messages[-1]
        messages[-1] = {**last, "content": "\n\n".join([last["content"], *notes])}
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
    codes: CodeLookup | None = None,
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

    `codes` (the registry's product codes) is what the repairs read; when a repair setting is on
    and it is not given, it is read from `index`, and with neither a `RepairSettingError` is raised.
    See the module docstring for the repairs and how they share the one second call.
    """
    _check_features(settings)
    options = settings.answer
    repairing = repairs_on(options)
    if repairing and codes is None:
        if index is None:
            raise RepairSettingError(
                "answer.repair_short_ids, answer.clarify_codes or answer.unsupported_codes is on, which needs the "
                "product registry: pass `index` or `codes` to answer_question."
            )
        codes = ProductCodes.from_index(index)
    handoffs = handoffs if handoffs is not None else load_handoffs()
    domain_notes = domain_notes if domain_notes is not None else load_domain_notes()
    registry = registry_entries(index, settings.registry.article_number_doc_types) if index is not None else {}
    evidence = evidence_for(
        question, documents, settings, numbers=numbers, products=products, registry=registry, index=index
    )

    llm_calls = 0
    prompt_tokens: int | None = None
    completion_tokens: int | None = None

    def record(result: LLMResult) -> None:
        nonlocal llm_calls, prompt_tokens, completion_tokens
        llm_calls += result.attempts
        prompt_tokens = _add(prompt_tokens, result.prompt_tokens)
        completion_tokens = _add(completion_tokens, result.completion_tokens)

    def call(note: bool, notes: Sequence[str] = ()) -> ModelAnswer:
        streaming: dict[str, Any] = {} if on_event is None else {"on_text": _draft_writer(on_event)}
        extra: dict[str, Any] = {"notes": notes} if notes else {}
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
            **extra,
            **streaming,
        )
        record(result)
        return reply

    generate_s = 0.0
    verify_s = 0.0
    error: str | None = None
    repairs = AnswerRepairs() if repairing else None

    started = time.perf_counter()
    reply = call(False)
    generate_s += time.perf_counter() - started

    started = time.perf_counter()
    valid, _ = resolve_used_pages(reply.used_pages, documents)
    uncited = reply.status == "answer" and not valid
    # The one second call: the citation retry first (old behaviour), else a repair retry.
    retry: RetryReason | None = "citation" if uncited else None
    retry_notes: list[str] = []
    if retry is None and codes is not None:
        first_text = reply.answer.strip()
        if options.unsupported_codes == "retry" and reply.status == "answer":
            found = unsupported_codes(first_text, question=question, valid=valid, codes=codes)
            if found:
                retry, retry_notes = "unsupported_codes", [unsupported_codes_note(found)]
                assert repairs is not None
                repairs.retry_codes = found
        elif options.clarify_codes == "retry" and reply.status == "clarify":
            left = strip_clarify_codes(first_text, question, codes).left
            if left:
                retry, retry_notes = "clarify_codes", [CLARIFY_CODES_NOTE]
                assert repairs is not None
                repairs.retry_codes = left
    verify_s += time.perf_counter() - started

    if retry is not None:
        if repairs is not None:
            repairs.retry = retry
        started = time.perf_counter()
        if on_event is not None:
            on_event(RESET)  # the first reply's text is void; the retry's follows
        try:
            second = call(retry == "citation", retry_notes)
        except InvalidJSONError as exc:
            record(exc.result)
            if uncited:
                # The retry is only a second chance; an unusable reply ends as an uncited answer below.
                error = f"citation retry: {exc}"
            else:
                # A repair retry is a second chance too: the first (usable) reply is kept and
                # checked below; not an error of the question.
                assert repairs is not None
                repairs.retry_error = str(exc)
        else:
            reply = second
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
        if status == "clarify" and options.clarify_codes != "keep":
            assert codes is not None and repairs is not None
            strip = strip_clarify_codes(answer_text, question, codes)
            answer_text = strip.text
            repairs.clarify_stripped = strip.stripped
            repairs.clarify_codes_left = strip.left

    codes_found: list[str] = []
    if status == "answer" and options.unsupported_codes != "off":
        # On the model's own text, before ids are replaced: a title put in by the code is not a claim.
        assert codes is not None
        codes_found = unsupported_codes(answer_text, question=question, valid=valid, codes=codes)
        if codes_found:
            confidence = "low"
    if options.repair_short_ids and not uncited:
        assert codes is not None and repairs is not None
        repaired = repair_internal_ids(answer_text, documents, product_keys=codes.product_keys, language=language)
        answer_text = repaired.text
        repairs.short_ids = repaired.replaced
        repairs.short_ids_unknown = repaired.unknown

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
        unsupported_codes=codes_found,
        repairs=repairs,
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
    "CLARIFY_CODES_NOTE",
    "POINTER_STATUSES",
    "RepairSettingError",
    "VisionAtAnswerNotBuiltError",
    "answer_question",
    "generate",
    "repairs_on",
    "select_handoff",
    "unsupported_codes_note",
    "with_pointer",
]
