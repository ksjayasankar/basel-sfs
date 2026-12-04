"""Tests for the answering data contract (PRD 9.4)."""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from sfs_assistant.answer.cite import format_citation
from sfs_assistant.answer.schema import AnswerResult, ContextDocument, ContextPage, ModelAnswer, RetrievedPage


FIELDS = ["reasoning", "status", "handoff", "answer", "used_pages", "confidence"]


def test_model_answer_field_order_is_prd_order_plus_handoff() -> None:
    assert list(ModelAnswer.model_fields) == FIELDS
    schema = ModelAnswer.model_json_schema()
    assert list(schema["properties"]) == FIELDS
    # Every field is required for the gateway, including `handoff`, which has a default in Python.
    assert schema["required"] == FIELDS
    assert ModelAnswer(reasoning="", status="answer", answer="", used_pages=[], confidence="high").handoff == ""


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
