"""Data contract of the answering stage (PRD 9.4 and 9.5).

`ContextDocument` and `ContextPage` are what retrieval hands to the answering step. `ModelAnswer` is
the JSON the model writes. `Citation` and `AnswerResult` are what the pipeline returns to the CLI,
the batch runner, the API and the eval harness.
"""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

Status = Literal["answer", "not_documented", "out_of_scope", "clarify"]
Confidence = Literal["high", "medium", "low"]

STATUSES: tuple[Status, ...] = ("answer", "not_documented", "out_of_scope", "clarify")
CONFIDENCES: tuple[Confidence, ...] = ("high", "medium", "low")


class ContextPage(BaseModel):
    """One page (or one chunk of an XLSX sheet) given to the model."""

    row: int | None = None  # index row, when the page comes from the index
    page: int  # citation page number
    part: int = 1  # chunk of an XLSX sheet; 1 otherwise
    language: str | None = None  # ISO 639-1, lower case
    text: str  # page text given to the model (without the identity line)
    text_native: str | None = None  # native text kept beside a vision transcription; used by the number check
    image: str | None = None  # page image path relative to data/work


class ContextDocument(BaseModel):
    """One source document with the pages selected for the context."""

    doc_id: int
    title: str
    doc_type: str
    version: str | None = None
    date: str | None = None  # as stored (YYYY, YYYY-MM or YYYY-MM-DD)
    language: str | None = None  # main language of the document
    pages: list[ContextPage]  # in page order


class UsedPage(BaseModel):
    """A page the model says supports its answer, by short document id ("D1") and page number."""

    doc: str
    page: int


def _all_properties_required(schema: dict[str, Any]) -> None:
    # Fields with defaults are optional for pydantic, but the gateway must always produce them.
    schema["required"] = list(schema.get("properties", {}))


class ModelAnswer(BaseModel):
    """The JSON the model writes, in the PRD 9.4 field order plus `handoff`.

    `reasoning` comes first so the model thinks before it commits to a status. `handoff` (added
    after the PRD) names the handoffs.yaml entry for a `not_documented` or `out_of_scope` reply;
    the code adds that entry's pointer after the answer. It sits before `answer` because Apertus
    picks the entry reliably there (measured 4 December 2026).
    """

    model_config = ConfigDict(json_schema_extra=_all_properties_required)

    reasoning: str = Field(description="At most 80 words: which pages hold the answer, or why none does.")
    status: Status
    handoff: str = Field(default="", description="Handoff entry id for not_documented or out_of_scope, else empty.")
    answer: str = Field(description="The reply to the user, in the language of the question.")
    used_pages: list[UsedPage] = Field(description="Only pages that directly support the answer.")
    confidence: Confidence


class Citation(BaseModel):
    """One cited page in the SFS format, for example `Product Sheet BS-6,1 | EN | V3.01, p. 2`."""

    doc_id: int
    title: str
    language: str | None
    version: str | None
    page: int
    text: str  # formatted: "{title} | {LANG} | {version}, p. {page}", null parts left out
    image: str | None = None


class RetrievedPage(BaseModel):
    """One page that was given to the model, as recorded by the pipeline (never sent to the gateway).

    Lets the eval tell a retrieval miss from an answering miss, and lets the UI show what was searched.
    `text` is the page in citation format, built with `cite.format_citation`.
    """

    doc_id: int
    title: str
    page: int
    part: int = 1
    language: str | None = None
    version: str | None = None
    pool: str = ""  # search pool the page came from
    score: float | None = None  # re-ranker score
    guaranteed: bool = False  # kept by a pool guarantee (PRD 9.3)
    text: str = ""


class AnswerResult(BaseModel):
    """Everything the pipeline returns for one question."""

    question: str
    language: str  # answer language = detected question language
    status: Status
    answer: str
    citations: list[Citation]
    sources: list[str]  # the formatted citation texts, in order, without duplicates
    confidence: Confidence
    unsupported_numbers: list[str] = []
    handoff: str | None = None  # handoffs.yaml id whose pointer was added to the answer
    reasoning: str = ""
    timings: dict[str, float] = {}  # seconds per stage; answering adds "generate" and "verify"
    response_time_s: float = 0.0  # end to end; set by the pipeline
    error: str | None = None
    llm_calls: int = 0
    prompt_tokens: int | None = None
    completion_tokens: int | None = None
    retrieved: list[RetrievedPage] = []  # pages given to the model; filled by the pipeline


__all__ = [
    "CONFIDENCES",
    "STATUSES",
    "AnswerResult",
    "Citation",
    "Confidence",
    "ContextDocument",
    "ContextPage",
    "ModelAnswer",
    "RetrievedPage",
    "Status",
    "UsedPage",
]
