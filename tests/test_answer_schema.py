"""Tests for the answering data contract (PRD 9.4)."""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from sfs_assistant.answer.cite import format_citation
from sfs_assistant.answer.schema import (
    WIRE_NAMES,
    AnswerResult,
    ContextDocument,
    ContextPage,
    ModelAnswer,
    RetrievedPage,
)


# The order the model must write the fields in: PRD 9.4 order plus `handoff`.
FIELDS = ["reasoning", "status", "handoff", "answer", "used_pages", "confidence"]
WIRE = [WIRE_NAMES[name] for name in FIELDS]


def test_model_answer_field_order_is_prd_order_plus_handoff() -> None:
    assert list(ModelAnswer.model_fields) == FIELDS
    schema = ModelAnswer.model_json_schema()
    assert list(schema["properties"]) == WIRE
    # Every field is required for the gateway, including `handoff`, which has a default in Python.
    assert schema["required"] == WIRE
    assert ModelAnswer(reasoning="", status="answer", answer="", used_pages=[], confidence="high").handoff == ""


def test_wire_names_sort_in_the_intended_order() -> None:
    # The gateway writes json_schema keys in alphabetical order. If the sorted wire names ever differ
    # from the intended order, the model writes its reasoning after the answer again.
    assert sorted(WIRE) == WIRE
    assert sorted(ModelAnswer.model_json_schema()["properties"]) == WIRE
    assert set(WIRE_NAMES) == set(FIELDS)


def test_each_wire_name_still_names_its_field() -> None:
    for name in FIELDS:
        assert WIRE_NAMES[name].endswith(name)
        assert ModelAnswer.model_fields[name].alias == WIRE_NAMES[name]


def test_model_answer_reads_wire_names_and_plain_names() -> None:
    wire = ModelAnswer.model_validate_json(
        '{"a_reasoning": "r", "b_status": "clarify", "c_handoff": "", "d_answer": "Which one?",'
        ' "e_used_pages": [{"doc": "D1", "page": 2}], "f_confidence": "low"}'
    )
    assert (wire.reasoning, wire.status, wire.answer, wire.confidence) == ("r", "clarify", "Which one?", "low")
    assert wire.used_pages[0].doc == "D1"
    # A fallback-mode reply that drops the letter prefix still parses.
    plain = ModelAnswer.model_validate(
        {"reasoning": "r", "status": "answer", "answer": "a", "used_pages": [], "confidence": "high"}
    )
    assert plain.status == "answer"
    # Python code and stored results keep the plain attribute names.
    assert list(plain.model_dump()) == FIELDS


def test_model_answer_schema_has_no_free_floats() -> None:
    # A free float field made Apertus run on to max_tokens in json_schema mode (measured 4 Dec 2026).
    assert '"number"' not in str(ModelAnswer.model_json_schema()).replace("'", '"')


def test_model_answer_rejects_unknown_status() -> None:
    with pytest.raises(ValidationError):
        ModelAnswer.model_validate(
            {"reasoning": "", "status": "maybe", "answer": "", "used_pages": [], "confidence": "high"}
        )


def test_context_defaults_and_result_defaults() -> None:
    page = ContextPage(page=2, text="x")
    assert page.part == 1 and page.text_native is None and page.image is None
    document = ContextDocument(doc_id=7, title="T", doc_type="product_sheet", pages=[page])
    assert document.version is None
    result = AnswerResult(
        question="q", language="en", status="answer", answer="a", citations=[], sources=[], confidence="high"
    )
    assert result.unsupported_numbers == [] and result.timings == {} and result.llm_calls == 0
    assert result.response_time_s == 0.0 and result.error is None


def test_retrieved_pages_default_empty_and_round_trip() -> None:
    result = AnswerResult(
        question="q", language="en", status="answer", answer="a", citations=[], sources=[], confidence="high"
    )
    assert result.retrieved == []
    page = RetrievedPage(
        doc_id=3, title="Sheet A-1", page=2, language="en", version="V1", pool="product", score=0.91,
        guaranteed=True, text=format_citation("Sheet A-1", "en", "V1", 2),
    )
    assert page.part == 1 and page.text == "Sheet A-1 | EN | V1, p. 2"
    again = AnswerResult.model_validate_json(result.model_copy(update={"retrieved": [page]}).model_dump_json())
    assert again.retrieved == [page]
