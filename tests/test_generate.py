"""Tests for the answering call and the answer step, with a fake client (no network)."""

from __future__ import annotations

from typing import Any

import pytest

from sfs_assistant.answer.generate import VisionAtAnswerNotBuiltError, answer_question, generate, with_pointer
from sfs_assistant.answer.prompt import CITATION_REQUIRED_NOTE
from sfs_assistant.answer.schema import ContextDocument, ContextPage, ModelAnswer, UsedPage
from sfs_assistant.config import Handoff, Settings, load_settings
from sfs_assistant.llm import InvalidJSONError, LLMResult

HANDOFFS = [
    Handoff(id="shop", applies_when="Prices.", pointer="Use the shop."),
    Handoff(id="support", applies_when="Anything.", pointer="Call support.", default=True),
]
NOTES = "Synthetic reading note."


def reply(status: str = "answer", answer: str = "Up to 300 mm.", used: list[tuple[str, int]] | None = None,
          confidence: str = "high", reasoning: str = "Page 2 has the table.", handoff: str = "") -> ModelAnswer:
    return ModelAnswer.model_validate(
        {
            "reasoning": reasoning,
            "status": status,
            "handoff": handoff,
            "answer": answer,
            "used_pages": [{"doc": d, "page": p} for d, p in (used if used is not None else [("D1", 2)])],
            "confidence": confidence,
        }
    )


def metrics(prompt_tokens: int = 1000, completion_tokens: int = 80, attempts: int = 1) -> LLMResult:
    return LLMResult(
        text="{}", latency_s=0.5, prompt_tokens=prompt_tokens, completion_tokens=completion_tokens,
        model="apertus-test", attempts=attempts, finish_reason="stop",
    )


class FakeClient:
    """Stands in for ApertusClient.chat_json: returns scripted replies and records each call."""

    def __init__(self, script: list[Any]) -> None:
        self.script = list(script)
        self.calls: list[dict[str, Any]] = []

    def chat_json(self, messages: list[dict[str, Any]], **kwargs: Any) -> tuple[ModelAnswer, LLMResult]:
        self.calls.append({"messages": messages, **kwargs})
        item = self.script.pop(0)
        if isinstance(item, Exception):
            raise item
        return item


@pytest.fixture
def settings(fake_env: None) -> Settings:
    return load_settings(load_env_file=False)


@pytest.fixture
def documents() -> list[ContextDocument]:
    return [
        ContextDocument(
            doc_id=31, title="Sheet A-1", doc_type="product_sheet", version="V2.0", language="en",
            pages=[ContextPage(page=2, text="| 35 | 300 | 2100007 |", image="page_images/a/p0002.jpg"),
                   ContextPage(page=3, text="other")],
        )
    ]


def run(client: FakeClient, settings: Settings, documents: list[ContextDocument], question: str = "How long?",
        language: str = "en") -> Any:
    # The shipped defaults (since 5 December 2026) repair the reply with the registry's codes, so every
    # call of the answer step gets them here too. CODES is defined with the repair tests further down.
    return answer_question(question, language, documents, client=client, settings=settings,  # type: ignore[arg-type]
                           handoffs=HANDOFFS, domain_notes=NOTES, codes=CODES)


def test_generate_call_parameters(settings: Settings, documents: list[ContextDocument]) -> None:
    client = FakeClient([(reply(), metrics())])
    answer, id_map, result = generate("How long?", "en", documents, client=client, settings=settings,  # type: ignore[arg-type]
                                      handoffs=HANDOFFS, domain_notes=NOTES)
    call = client.calls[0]
    assert call["schema"] is ModelAnswer
    assert call["max_tokens"] == settings.llm.answer_max_tokens
    assert call["retry_max_tokens"] == settings.llm.answer_retry_max_tokens > settings.llm.answer_max_tokens
    assert call["temperature"] == settings.llm.temperature
    assert call["model"] == "apertus-test"
    assert id_map == {"D1": 31} and answer.status == "answer" and result.prompt_tokens == 1000


def test_generate_with_no_context_still_calls(settings: Settings) -> None:
    client = FakeClient([(reply("clarify", "Which product?", []), metrics())])
    answer, id_map, _ = generate("Does it fit?", "en", [], client=client, settings=settings,  # type: ignore[arg-type]
                                 handoffs=HANDOFFS, domain_notes=NOTES)
    assert len(client.calls) == 1 and id_map == {} and answer.status == "clarify"


def test_answer_with_valid_citation(settings: Settings, documents: list[ContextDocument]) -> None:
    client = FakeClient([(reply(answer="Up to 300 mm, no. 2100007.", used=[("D1", 2), ("D1", 2)]), metrics())])
    result = run(client, settings, documents)
    assert len(client.calls) == 1
    assert result.status == "answer" and result.confidence == "high"
    assert result.sources == ["Sheet A-1 | EN | V2.0, p. 2"]
    assert result.citations[0].doc_id == 31 and result.citations[0].image == "page_images/a/p0002.jpg"
    assert result.unsupported_numbers == []
    assert result.reasoning == "Page 2 has the table."


def test_timings_and_tokens_filled(settings: Settings, documents: list[ContextDocument]) -> None:
    client = FakeClient([(reply(), metrics(prompt_tokens=1200, completion_tokens=90, attempts=2))])
    result = run(client, settings, documents)
    assert set(result.timings) == {"generate", "verify"}
    assert all(value >= 0 for value in result.timings.values())
    assert (result.prompt_tokens, result.completion_tokens, result.llm_calls) == (1200, 90, 2)
    assert result.response_time_s == 0.0  # set by the pipeline


def test_invalid_citations_removed(settings: Settings, documents: list[ContextDocument]) -> None:
    client = FakeClient([(reply(used=[("D2", 2), ("D1", 9), ("D1", 2)]), metrics())])
    result = run(client, settings, documents)
    assert len(client.calls) == 1
    assert [(c.doc_id, c.page) for c in result.citations] == [(31, 2)]


def test_retry_when_answer_has_no_valid_citation(settings: Settings, documents: list[ContextDocument]) -> None:
    client = FakeClient([
        (reply(used=[("D5", 2)]), metrics(prompt_tokens=1000, completion_tokens=50)),
        (reply(used=[("D1", 2)]), metrics(prompt_tokens=1100, completion_tokens=60)),
    ])
    result = run(client, settings, documents)
    assert len(client.calls) == 2
    assert CITATION_REQUIRED_NOTE not in client.calls[0]["messages"][1]["content"]
    assert CITATION_REQUIRED_NOTE in client.calls[1]["messages"][1]["content"]
    assert result.status == "answer" and result.sources == ["Sheet A-1 | EN | V2.0, p. 2"]
    assert (result.prompt_tokens, result.completion_tokens, result.llm_calls) == (2100, 110, 2)


def test_retry_may_switch_to_not_documented(settings: Settings, documents: list[ContextDocument]) -> None:
    client = FakeClient([
        (reply(used=[]), metrics()),
        (reply("not_documented", "Not in the pages.", [], handoff="support"), metrics()),
    ])
    result = run(client, settings, documents)
    assert result.status == "not_documented" and result.answer == "Not in the pages.\n\nCall support."


def test_both_replies_uncited_end_as_not_documented(settings: Settings, documents: list[ContextDocument]) -> None:
    client = FakeClient([(reply(used=[]), metrics()), (reply(used=[("D1", 99)]), metrics())])
    result = run(client, settings, documents, language="de")
    assert len(client.calls) == 2
    assert result.status == "not_documented"
    # The fixed sentence, then the default handoff pointer (no German translation for this test entry).
    assert result.answer == settings.answer.uncited_message["de"] + "\n\nCall support."
    assert result.handoff == "support"
    assert result.citations == [] and result.sources == [] and result.confidence == "low"


def test_uncited_message_falls_back_to_english(settings: Settings, documents: list[ContextDocument]) -> None:
    client = FakeClient([(reply(used=[]), metrics()), (reply(used=[]), metrics())])
    result = run(client, settings, documents, language="xx")
    assert result.answer.startswith(settings.answer.uncited_message["en"])


def test_retry_with_invalid_json_ends_as_not_documented(settings: Settings, documents: list[ContextDocument]) -> None:
    failure = InvalidJSONError("bad", raw_text="", result=metrics(prompt_tokens=10, completion_tokens=5, attempts=2))
    client = FakeClient([(reply(used=[]), metrics()), failure])
    result = run(client, settings, documents)
    assert result.status == "not_documented" and result.error and "citation retry" in result.error
    assert result.llm_calls == 3


def test_non_answer_statuses_do_not_retry(settings: Settings, documents: list[ContextDocument]) -> None:
    for status in ("not_documented", "out_of_scope", "clarify"):
        client = FakeClient([(reply(status, "Which one?", []), metrics())])
        result = run(client, settings, documents)
        assert len(client.calls) == 1 and result.status == status and result.citations == []
        assert result.answer.startswith("Which one?")


def test_not_documented_may_cite_a_fact(settings: Settings, documents: list[ContextDocument]) -> None:
    client = FakeClient([(reply("not_documented", "No price. Article 2100007.", [("D1", 2)], handoff="shop"), metrics())])
    result = run(client, settings, documents)
    assert result.status == "not_documented" and result.sources == ["Sheet A-1 | EN | V2.0, p. 2"]
    assert result.answer == "No price. Article 2100007.\n\nUse the shop." and result.handoff == "shop"
    assert result.unsupported_numbers == [] and result.confidence == "high"


def test_unsupported_number_lowers_confidence(settings: Settings, documents: list[ContextDocument]) -> None:
    client = FakeClient([(reply(answer="Up to 400 mm."), metrics())])
    result = run(client, settings, documents)
    assert result.status == "answer" and result.confidence == "low" and result.unsupported_numbers == ["400"]


def test_vision_at_answer_fails_clearly(settings: Settings, documents: list[ContextDocument]) -> None:
    switched = settings.with_overrides("vision_at_answer=true")
    client = FakeClient([])
    with pytest.raises(VisionAtAnswerNotBuiltError, match="M9"):
        run(client, switched, documents)
    with pytest.raises(NotImplementedError, match="vision_at_answer"):
        generate("q", "en", documents, client=client, settings=switched,  # type: ignore[arg-type]
                 handoffs=HANDOFFS, domain_notes=NOTES)
    assert client.calls == []


def test_used_page_model_round_trip() -> None:
    assert UsedPage(doc="D1", page=2).model_dump() == {"doc": "D1", "page": 2}


# --------------------------------------------------------------------------- handoff pointers


@pytest.mark.parametrize(("status", "handoff", "expected_id"), [
    ("not_documented", "shop", "shop"),
    ("out_of_scope", " SHOP ", "shop"),
    ("not_documented", "", "support"),  # empty id: the default entry
    ("out_of_scope", "invented", "support"),  # unknown id: the default entry
])
def test_pointer_added_for_refusals(settings: Settings, documents: list[ContextDocument], status: str,
                                    handoff: str, expected_id: str) -> None:
    client = FakeClient([(reply(status, "Not covered.", [], handoff=handoff), metrics())])
    result = run(client, settings, documents)
    pointer = {"shop": "Use the shop.", "support": "Call support."}[expected_id]
    assert result.answer == f"Not covered.\n\n{pointer}" and result.handoff == expected_id


@pytest.mark.parametrize("status", ["answer", "clarify"])
def test_no_pointer_for_answers_and_questions_back(settings: Settings, documents: list[ContextDocument],
                                                   status: str) -> None:
    used = [("D1", 2)] if status == "answer" else []
    client = FakeClient([(reply(status, "Text.", used, handoff="shop"), metrics())])
    result = run(client, settings, documents)
    assert result.answer == "Text." and result.handoff is None


def test_pointer_translated_from_handoff_entry(settings: Settings, documents: list[ContextDocument]) -> None:
    handoffs = [
        Handoff(id="shop", applies_when="Prices.", pointer="Use the shop.", translations={"de": "Bitte den Shop nutzen."}),
        HANDOFFS[1],
    ]
    client = FakeClient([(reply("not_documented", "Kein Preis.", [], handoff="shop"), metrics())])
    result = answer_question("Preis?", "de", documents, client=client, settings=settings,  # type: ignore[arg-type]
                             handoffs=handoffs, domain_notes=NOTES, codes=CODES)
    assert result.answer == "Kein Preis.\n\nBitte den Shop nutzen."
    client = FakeClient([(reply("not_documented", "No price.", [], handoff="shop"), metrics())])
    result = answer_question("Prezzo?", "it", documents, client=client, settings=settings,  # type: ignore[arg-type]
                             handoffs=handoffs, domain_notes=NOTES, codes=CODES)
    assert result.answer == "No price.\n\nUse the shop."  # no Italian translation: English pointer


def test_pointer_not_doubled(settings: Settings, documents: list[ContextDocument]) -> None:
    client = FakeClient([(reply("not_documented", "No price. Use the shop.", [], handoff="shop"), metrics())])
    assert run(client, settings, documents).answer == "No price. Use the shop."


def test_pointer_in_own_words_not_doubled() -> None:
    pointer = "For wind load design, please use the Roof Calculator or the calculation service."
    own_words = "No values here. Please use the Roof Calculator or the wind calculation service for the design."
    assert with_pointer(own_words, pointer, overlap_skip=0.6, word_min_chars=4) == own_words
    unrelated = "The sheet lists lengths only."
    assert with_pointer(unrelated, pointer, overlap_skip=0.6, word_min_chars=4) == f"{unrelated}\n\n{pointer}"
    assert with_pointer("", pointer, overlap_skip=0.6, word_min_chars=4) == pointer


EVIDENCE_PAGE = "| Product code | PU | Material no. |\n|---|---|---|\n| QX-3×10 | 50 | 2100011 |\n| QX-3×20 |  | 2100012 |\n"


def test_evidence_rows_go_before_the_context_in_every_call(settings: Settings) -> None:
    documents = [ContextDocument(doc_id=5, title="Sheet Q", doc_type="product_sheet", pages=[ContextPage(page=2, text=EVIDENCE_PAGE)])]
    client = FakeClient([(reply(used=[]), metrics()), (reply(used=[("D1", 2)]), metrics())])
    answer_question("QX-3×20?", "en", documents, client=client, settings=settings,  # type: ignore[arg-type]
                    handoffs=HANDOFFS, domain_notes=NOTES, products=[("QX3", "20", "QX-3×20")], codes=CODES)
    # The citation retry sees the same evidence as the first call.
    for call in client.calls:
        user = call["messages"][1]["content"]
        assert user.index("<evidence>") < user.index("<context>")
        assert '<row doc="D1" page="2">' in user and "| QX-3×20 | 50 (from the row above) | 2100012 |" in user


def test_no_evidence_block_without_a_match(settings: Settings) -> None:
    documents = [ContextDocument(doc_id=5, title="Sheet Q", doc_type="product_sheet", pages=[ContextPage(page=2, text=EVIDENCE_PAGE)])]
    client = FakeClient([(reply(used=[("D1", 2)]), metrics())])
    answer_question("2109999?", "en", documents, client=client, settings=settings,  # type: ignore[arg-type]
                    handoffs=HANDOFFS, domain_notes=NOTES, numbers=["2109999"], codes=CODES)
    assert "<evidence>" not in client.calls[0]["messages"][1]["content"]


def test_evidence_can_be_switched_off(settings: Settings) -> None:
    documents = [ContextDocument(doc_id=5, title="Sheet Q", doc_type="product_sheet", pages=[ContextPage(page=2, text=EVIDENCE_PAGE)])]
    client = FakeClient([(reply(used=[("D1", 2)]), metrics())])
    off = settings.with_overrides("answer.evidence_max_rows=0")
    answer_question("2100012?", "en", documents, client=client, settings=off,  # type: ignore[arg-type]
                    handoffs=HANDOFFS, domain_notes=NOTES, numbers=["2100012"], codes=CODES)
    assert "<evidence>" not in client.calls[0]["messages"][1]["content"]


def test_result_lists_cited_pages_that_are_image_transcriptions(settings: Settings) -> None:
    documents = [ContextDocument(doc_id=8, title="Scan", doc_type="fr_info", version="V1", language="en",
                                 pages=[ContextPage(page=1, text="a"), ContextPage(page=2, text="b", text_source="vision")])]
    client = FakeClient([(reply(answer="See the table.", used=[("D1", 1), ("D1", 2)]), metrics())])
    result = run(client, settings, documents)
    assert result.transcribed_sources == ["Scan | EN | V1, p. 2"]
    assert 'source="image transcription"' in client.calls[0]["messages"][1]["content"]


def test_index_supplies_registry_line(settings: Settings) -> None:
    from types import SimpleNamespace as NS

    class Index:
        pages = [NS(doc_id=5, page=2, language="en")]
        docs = {5: NS(title="Sheet Q", languages=("en",), version=None, doc_type="product_sheet")}
        article_numbers = frozenset({"2100012"})

        def number_info(self, number: str) -> list:
            return [NS(product_key="QX3", variant="20", display="QX-3×20", row=0)] if number == "2100012" else []

    documents = [ContextDocument(doc_id=5, title="Sheet Q", doc_type="product_sheet", pages=[ContextPage(page=2, text=EVIDENCE_PAGE)])]
    client = FakeClient([(reply(used=[("D1", 2)]), metrics())])
    answer_question("QX-3 20 mm?", "en", documents, client=client, settings=settings,  # type: ignore[arg-type]
                    handoffs=HANDOFFS, domain_notes=NOTES, products=[("QX3", None, "QX-3")], index=Index(), codes=CODES)
    user = client.calls[0]["messages"][1]["content"]
    assert "Registry: QX-3×20 has the article number 2100012 (D1, page 2)." in user
    assert "| QX-3×20 | 50 (from the row above) | 2100012 |" in user


# --------------------------------------------------------------------------- streamed answering


class StreamingFakeClient(FakeClient):
    """FakeClient that, when given `on_text`, hands out each reply as the gateway would: the JSON with
    the wire names, a few characters at a time."""

    def chat_json(self, messages: list[dict[str, Any]], **kwargs: Any) -> tuple[ModelAnswer, LLMResult]:
        on_text = kwargs.get("on_text")
        item = self.script[0]
        if on_text is not None and not isinstance(item, Exception):
            text = item[0].model_dump_json(by_alias=True)
            for start in range(0, len(text), 4):
                on_text(text[start : start + 4])
        return super().chat_json(messages, **kwargs)


def run_streamed(script: list[Any], settings: Settings, documents: list[ContextDocument],
                 language: str = "en") -> tuple[Any, list[Any], StreamingFakeClient]:  # fmt: skip
    events: list[Any] = []
    client = StreamingFakeClient(script)
    result = answer_question("How long?", language, documents, client=client, settings=settings,  # type: ignore[arg-type]
                             handoffs=HANDOFFS, domain_notes=NOTES, on_event=events.append, codes=CODES)
    return result, events, client


def drafts(events: list[Any]) -> list[str]:
    """The draft texts between resets."""
    texts = [""]
    for event in events:
        if event.kind == "reset":
            texts.append("")
        elif event.kind == "delta":
            texts[-1] += event.text
    return texts


def without_timings(result: Any) -> dict[str, Any]:
    return result.model_dump(exclude={"timings"})


def test_streamed_answer_sends_deltas_then_check(settings: Settings, documents: list[ContextDocument]) -> None:
    script = [(reply(answer="  Up to 300 mm, \"no.\" 2100007 ×.", used=[("D1", 2)]), metrics())]
    result, events, client = run_streamed(script, settings, documents)
    assert [e.kind for e in events[:-1]] == ["delta"] * (len(events) - 1)
    assert events[-1].kind == "stage" and events[-1].stage == "check"
    assert drafts(events) == ['Up to 300 mm, "no." 2100007 ×.'] == [result.answer]
    assert "on_text" in client.calls[0]
    plain = run(FakeClient(script), settings, documents)
    assert without_timings(result) == without_timings(plain)


def test_streamed_citation_retry_resets_the_draft(settings: Settings, documents: list[ContextDocument]) -> None:
    script = [(reply(answer="First draft.", used=[("D5", 2)]), metrics()),
              (reply(answer="Second answer.", used=[("D1", 2)]), metrics())]  # fmt: skip
    result, events, _ = run_streamed(script, settings, documents)
    kinds = [e.kind for e in events]
    assert kinds.count("reset") == 1 and kinds[-1] == "stage" and kinds.count("stage") == 1
    assert kinds.index("reset") < kinds.index("stage")
    assert drafts(events) == ["First draft.", "Second answer."]
    assert without_timings(result) == without_timings(run(FakeClient(script), settings, documents))


def test_streamed_refusal_draft_differs_from_the_final_answer(settings: Settings, documents: list[ContextDocument]) -> None:
    script = [(reply(used=[]), metrics()), (reply(answer="Still uncited.", used=[]), metrics())]
    result, events, _ = run_streamed(script, settings, documents, language="de")
    assert drafts(events) == ["Up to 300 mm.", "Still uncited."]
    assert result.status == "not_documented" and result.answer.startswith(settings.answer.uncited_message["de"])
    assert without_timings(result) == without_timings(run(FakeClient(script), settings, documents, language="de"))


def test_streamed_retry_with_invalid_json_still_ends_with_check(settings: Settings, documents: list[ContextDocument]) -> None:
    failure = InvalidJSONError("bad", raw_text="", result=metrics(attempts=2))
    result, events, _ = run_streamed([(reply(used=[]), metrics()), failure], settings, documents)
    assert [e.kind for e in events][-2:] == ["reset", "stage"] and result.status == "not_documented"


def test_without_callback_nothing_is_streamed(settings: Settings, documents: list[ContextDocument]) -> None:
    client = StreamingFakeClient([(reply(), metrics())])
    run(client, settings, documents)  # type: ignore[arg-type]
    assert "on_text" not in client.calls[0]


def test_streamed_through_the_real_client(fake_env: None, documents: list[ContextDocument]) -> None:
    from sfs_assistant.llm import ApertusClient
    from tests.test_llm import FakeStreamSDK, chunks

    settings = load_settings(load_env_file=False)
    text = reply(answer="Bis 300 mm, Größe ×.", used=[("D1", 2)]).model_dump_json(by_alias=True)
    events: list[Any] = []
    client = ApertusClient(settings, sdk_client=FakeStreamSDK([chunks(text, size=2)]), sleep=lambda _: None)
    result = answer_question("Wie lang?", "de", documents, client=client, settings=settings,
                             handoffs=HANDOFFS, domain_notes=NOTES, on_event=events.append, codes=CODES)
    assert drafts(events) == ["Bis 300 mm, Größe ×."] == [result.answer]
    assert events[-1].stage == "check" and result.prompt_tokens == 10


# --------------------------------------------------------------------------- repairs after the reply (invented codes)

from sfs_assistant.answer.generate import (  # noqa: E402
    CLARIFY_CODES_NOTE,
    RepairSettingError,
    unsupported_codes_note,
)
from sfs_assistant.answer.prompt import build_messages  # noqa: E402
from sfs_assistant.answer.verify import ProductCodes  # noqa: E402
from sfs_assistant.pipeline import format_result  # noqa: E402

CODES = ProductCodes(
    product_keys=frozenset({"QX12", "QX20", "ZB4"}),
    displays={"QX12": "QX-12", "QX20": "QX-20", "ZB4": "ZB-4"},
)
OLD_FIELDS = {
    "question", "language", "status", "answer", "citations", "sources", "confidence", "unsupported_numbers",
    "transcribed_sources", "handoff", "reasoning", "timings", "response_time_s", "error", "llm_calls",
    "prompt_tokens", "completion_tokens", "retrieved",
}


def run_codes(client: FakeClient, settings: Settings, documents: list[ContextDocument], flags: str = "",
              question: str = "How long?", **kwargs: Any) -> Any:
    return answer_question(question, "en", documents, client=client,  # type: ignore[arg-type]
                           settings=settings.with_overrides(flags), handoffs=HANDOFFS, domain_notes=NOTES,
                           codes=CODES, **kwargs)


def last_user(client: FakeClient, call: int) -> str:
    return str(client.calls[call]["messages"][-1]["content"])


def test_old_values_keep_calls_and_result_exactly(settings: Settings, documents: list[ContextDocument]) -> None:
    # Each case would make a repair act if a setting were on: an id, a code no page shows, an
    # ask-back with codes, an uncited answer. With the old values, nothing of it changes.
    # The old values are named here: since 5 December 2026 the settings file turns two repairs on.
    old = settings.with_overrides("answer.repair_short_ids=false,answer.clarify_codes=keep,answer.unsupported_codes=off")
    expected_messages = build_messages("How long?", "en", documents, handoffs=HANDOFFS, domain_notes=NOTES,
                                       collection_description=old.answer.collection_description,
                                       options=old.answer)[0]  # fmt: skip
    cases = [
        ([(reply(answer="The QX-20 is up to 300 mm (D1)."), metrics())], "answer",
         "The QX-20 is up to 300 mm (D1).", "high"),
        ([(reply("clarify", "Which one (for example QX-12 or ZB-4)?", []), metrics())], "clarify",
         "Which one (for example QX-12 or ZB-4)?", "high"),
        ([(reply(answer="QX-20, see D1.", used=[]), metrics()), (reply(answer="QX-20, see D1."), metrics())],
         "answer", "QX-20, see D1.", "high"),
    ]
    for script, status, answer, confidence in cases:
        for codes in (None, CODES):  # no registry is needed while the settings are at the old values
            client = FakeClient(list(script))
            result = answer_question("How long?", "en", documents, client=client,  # type: ignore[arg-type]
                                     settings=old, handoffs=HANDOFFS, domain_notes=NOTES, codes=codes)
            assert len(client.calls) == len(script)
            assert client.calls[0]["messages"] == expected_messages
            if len(script) == 2:
                assert last_user(client, 1) == str(expected_messages[-1]["content"]) + "\n\n" + CITATION_REQUIRED_NOTE
            assert (result.status, result.answer, result.confidence) == (status, answer, confidence)
            assert result.repairs is None and result.unsupported_codes == [] and result.error is None
            assert set(result.model_dump()) == OLD_FIELDS | {"unsupported_codes", "repairs"}


def test_shipped_defaults_repair_with_the_registry(settings: Settings, documents: list[ContextDocument]) -> None:
    # Defaults since 5 December 2026 (docs/decisions.md): the id repair and the strip of codes from a
    # question back are on, the code check is off. So the answer step needs the registry, and both
    # repairs act without a second call.
    options = settings.answer
    assert (options.repair_short_ids, options.clarify_codes, options.unsupported_codes) == (True, "strip", "off")
    assert options.synthesis_rule is True
    with pytest.raises(RepairSettingError, match="product registry"):
        answer_question("How long?", "en", documents, client=FakeClient([]),  # type: ignore[arg-type]
                        settings=settings, handoffs=HANDOFFS, domain_notes=NOTES)
    client = FakeClient([(reply(answer="Up to 300 mm according to D1, p. 2."), metrics())])
    result = run_codes(client, settings, documents)
    assert len(client.calls) == 1 and result.answer == "Up to 300 mm according to Sheet A-1, p. 2."
    client = FakeClient([(reply("clarify", "Which anchor do you mean (for example QX-12 or ZB-4)?", []), metrics())])
    result = run_codes(client, settings, documents)
    assert len(client.calls) == 1 and result.answer == "Which anchor do you mean?"


def test_setting_without_registry_fails_clearly(settings: Settings, documents: list[ContextDocument]) -> None:
    for flags in ("answer.repair_short_ids=true", "answer.clarify_codes=strip", "answer.unsupported_codes=flag"):
        with pytest.raises(RepairSettingError, match="product registry"):
            answer_question("How long?", "en", documents, client=FakeClient([]),  # type: ignore[arg-type]
                            settings=settings.with_overrides(flags), handoffs=HANDOFFS, domain_notes=NOTES)


def test_unbuilt_value_fails_clearly(settings: Settings, documents: list[ContextDocument]) -> None:
    broken = settings.model_copy(update={"answer": settings.answer.model_copy(update={"clarify_codes": "ask"})})
    with pytest.raises(RepairSettingError, match="clarify_codes is 'ask'"):
        run_codes(FakeClient([]), broken, documents)


def test_repair_short_ids_replaces_the_id_without_a_call(settings: Settings, documents: list[ContextDocument]) -> None:
    client = FakeClient([(reply(answer="Up to 300 mm according to D1, p. 2."), metrics())])
    result = run_codes(client, settings, documents, "answer.repair_short_ids=true")
    assert len(client.calls) == 1
    assert result.answer == "Up to 300 mm according to Sheet A-1, p. 2."
    assert result.repairs.short_ids == {"D1": "Sheet A-1"} and result.repairs.retry is None
    assert "Document ids replaced: D1 -> Sheet A-1" in format_result(result)


def test_repair_short_ids_reads_the_registry_from_the_index(settings: Settings, documents: list[ContextDocument]) -> None:
    class Row:
        display = "QX-12"

    class FakeIndex:
        product_keys = frozenset({"QX12"})
        article_numbers: frozenset[str] = frozenset()

        def products(self) -> dict[str, Any]:
            return {"QX12": Row()}

        def resolve_key(self, key: str) -> str | None:
            return key if key == "QX12" else None

    client = FakeClient([(reply(answer="Up to 300 mm (D1)."), metrics())])
    result = answer_question("How long?", "en", documents, client=client,  # type: ignore[arg-type]
                             settings=settings.with_overrides("answer.repair_short_ids=true"),
                             handoffs=HANDOFFS, domain_notes=NOTES, index=FakeIndex())
    assert result.answer == "Up to 300 mm (Sheet A-1)."


def test_clarify_strip(settings: Settings, documents: list[ContextDocument]) -> None:
    client = FakeClient([(reply("clarify", "Which anchor do you mean (for example QX-12 or ZB-4)?", []), metrics())])
    result = run_codes(client, settings, documents, "answer.clarify_codes=strip")
    assert len(client.calls) == 1 and result.answer == "Which anchor do you mean?"
    assert result.repairs.clarify_stripped == ["(for example QX-12 or ZB-4)"] and result.repairs.clarify_codes_left == []
    assert "Removed from the question back: (for example QX-12 or ZB-4)" in format_result(result)


def test_clarify_strip_leaves_codes_inside_the_sentence(settings: Settings, documents: list[ContextDocument]) -> None:
    client = FakeClient([(reply("clarify", "Do you mean the QX-12 anchor?", []), metrics())])
    result = run_codes(client, settings, documents, "answer.clarify_codes=strip")
    assert len(client.calls) == 1 and result.answer == "Do you mean the QX-12 anchor?"
    assert result.repairs.clarify_codes_left == ["QX-12"]
    assert "Product codes left in the question back: QX-12" in format_result(result)


def test_clarify_retry_only_when_strip_cannot(settings: Settings, documents: list[ContextDocument]) -> None:
    client = FakeClient([(reply("clarify", "Which one, e.g. QX-12?", []), metrics())])
    result = run_codes(client, settings, documents, "answer.clarify_codes=retry")
    assert len(client.calls) == 1 and result.answer == "Which one?" and result.repairs.retry is None

    client = FakeClient([(reply("clarify", "Do you mean the QX-12 anchor?", []), metrics()),
                         (reply("clarify", "Which anchor, e.g. ZB-4?", []), metrics())])  # fmt: skip
    result = run_codes(client, settings, documents, "answer.clarify_codes=retry")
    assert len(client.calls) == 2 and last_user(client, 1).endswith(CLARIFY_CODES_NOTE)
    assert CITATION_REQUIRED_NOTE not in last_user(client, 1)
    assert result.answer == "Which anchor?" and result.repairs.retry == "clarify_codes"
    assert result.repairs.retry_codes == ["QX-12"] and result.llm_calls == 2


def test_clarify_retry_never_a_third_call(settings: Settings, documents: list[ContextDocument]) -> None:
    client = FakeClient([(reply("clarify", "Do you mean the QX-12 anchor?", []), metrics()),
                         (reply("clarify", "Is it the ZB-4 anchor (or QX-20)?", []), metrics())])  # fmt: skip
    result = run_codes(client, settings, documents, "answer.clarify_codes=retry")
    assert len(client.calls) == 2
    assert result.answer == "Is it the ZB-4 anchor?" and result.repairs.clarify_codes_left == ["ZB-4"]


def test_clarify_retry_that_turns_into_an_uncited_answer_is_refused(settings: Settings,
                                                                      documents: list[ContextDocument]) -> None:
    client = FakeClient([(reply("clarify", "Do you mean the QX-12 anchor?", []), metrics()),
                         (reply(answer="It is 300 mm.", used=[]), metrics())])  # fmt: skip
    result = run_codes(client, settings, documents, "answer.clarify_codes=retry")
    assert len(client.calls) == 2 and result.status == "not_documented"


def test_unsupported_codes_flag(settings: Settings, documents: list[ContextDocument]) -> None:
    client = FakeClient([(reply(answer="The QX-20 is up to 300 mm."), metrics())])
    result = run_codes(client, settings, documents, "answer.unsupported_codes=flag")
    assert len(client.calls) == 1 and result.confidence == "low" and result.unsupported_codes == ["QX-20"]
    assert result.answer == "The QX-20 is up to 300 mm."
    assert "Product codes not in the question or on a cited page: QX-20" in format_result(result)
    # Named in the question: not flagged.
    client = FakeClient([(reply(answer="The QX-20 is up to 300 mm."), metrics())])
    result = run_codes(client, settings, documents, "answer.unsupported_codes=flag", question="QX-20 length?")
    assert result.confidence == "high" and result.unsupported_codes == []


def test_unsupported_codes_retry(settings: Settings, documents: list[ContextDocument]) -> None:
    client = FakeClient([(reply(answer="The QX-20 is up to 300 mm."), metrics()),
                         (reply(answer="Up to 300 mm."), metrics())])  # fmt: skip
    result = run_codes(client, settings, documents, "answer.unsupported_codes=retry")
    assert len(client.calls) == 2 and last_user(client, 1).endswith(unsupported_codes_note(["QX-20"]))
    assert '"QX-20"' in unsupported_codes_note(["QX-20"])
    assert result.answer == "Up to 300 mm." and result.confidence == "high" and result.unsupported_codes == []
    assert result.repairs.retry == "unsupported_codes" and result.repairs.retry_codes == ["QX-20"]
    assert "Second call: unsupported_codes (QX-20)" in format_result(result)


def test_unsupported_codes_retry_then_flag(settings: Settings, documents: list[ContextDocument]) -> None:
    client = FakeClient([(reply(answer="The QX-20 is up to 300 mm."), metrics()),
                         (reply(answer="The ZB-4 is up to 300 mm."), metrics())])  # fmt: skip
    result = run_codes(client, settings, documents, "answer.unsupported_codes=retry")
    assert len(client.calls) == 2 and result.confidence == "low" and result.unsupported_codes == ["ZB-4"]


def test_unsupported_codes_retry_with_invalid_json_keeps_the_first_reply(settings: Settings,
                                                                          documents: list[ContextDocument]) -> None:
    failure = InvalidJSONError("bad", raw_text="", result=metrics(attempts=2))
    client = FakeClient([(reply(answer="The QX-20 is up to 300 mm."), metrics()), failure])
    result = run_codes(client, settings, documents, "answer.unsupported_codes=retry")
    assert result.status == "answer" and result.answer == "The QX-20 is up to 300 mm."
    assert result.error is None and result.repairs.retry_error and result.unsupported_codes == ["QX-20"]
    assert result.confidence == "low" and result.llm_calls == 3


def test_citation_and_code_failure_share_one_call(settings: Settings, documents: list[ContextDocument]) -> None:
    # Uncited and an unsupported code: the citation note alone goes out; the second reply is
    # checked again and flagged, with no third call.
    client = FakeClient([(reply(answer="The QX-20 is up to 300 mm.", used=[]), metrics()),
                         (reply(answer="The QX-20 is up to 300 mm."), metrics())])  # fmt: skip
    result = run_codes(client, settings, documents,
                       "answer.unsupported_codes=retry,answer.clarify_codes=retry,answer.repair_short_ids=true")
    assert len(client.calls) == 2
    assert last_user(client, 1).endswith(CITATION_REQUIRED_NOTE) and "QX-20" not in last_user(client, 1)[-400:]
    assert result.repairs.retry == "citation" and result.unsupported_codes == ["QX-20"] and result.confidence == "low"


def test_streamed_repair_retry_resets_then_checks(settings: Settings, documents: list[ContextDocument]) -> None:
    events: list[Any] = []
    client = StreamingFakeClient([(reply(answer="The QX-20 is 300 mm."), metrics()),
                                  (reply(answer="It is 300 mm."), metrics())])  # fmt: skip
    result = run_codes(client, settings, documents, "answer.unsupported_codes=retry", on_event=events.append)
    kinds = [e.kind for e in events]
    assert kinds.count("reset") == 1 and kinds[-1] == "stage" and events[-1].stage == "check"
    assert drafts(events) == ["The QX-20 is 300 mm.", "It is 300 mm."] and result.answer == "It is 300 mm."
