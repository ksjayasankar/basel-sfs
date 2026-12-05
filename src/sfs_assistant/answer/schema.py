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
    # "vision": `text` was transcribed from the page image by Apertus because the page has no usable
    # native text. A hand check found table values on such pages often misread, prose mostly right.
    text_source: Literal["native", "vision"] = "native"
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


# Names of the ModelAnswer fields in the JSON the model writes ("wire names"), in the order the
# model must write them. The Apertus gateway writes the keys of a `json_schema` reply in
# alphabetical order, whatever order the schema or the prompt gives (measured 4 December 2026:
# with the plain names the model wrote `answer` first and `reasoning` fourth, so the reasoning
# came after the answer and could not inform it). The letter prefix makes the alphabetical order
# the intended order; the rest of each name says what the field holds. In the `json_object` and
# `prompt` modes the model follows the declared order, which is the same. Letters, not digits:
# with "1_reasoning" or "step1_reasoning", Apertus in `prompt` mode opened a free-text thinking
# trace instead of JSON and ran to max_tokens (2 of 2 calls each); with "a_reasoning" it wrote
# the JSON object directly, like with the plain names (measured 4 December 2026).
WIRE_NAMES: dict[str, str] = {
    "reasoning": "a_reasoning",
    "status": "b_status",
    "handoff": "c_handoff",
    "answer": "d_answer",
    "used_pages": "e_used_pages",
    "confidence": "f_confidence",
}


class ModelAnswer(BaseModel):
    """The JSON the model writes, in the PRD 9.4 field order plus `handoff`.

    `reasoning` comes first so the model reads the pages before it commits to a status and an
    answer. `handoff` (added after the PRD) names the handoffs.yaml entry for a `not_documented`
    or `out_of_scope` reply; the code adds that entry's pointer after the answer. It sits before
    `answer` because Apertus picks the entry reliably there (measured 4 December 2026).

    On the wire the fields carry the names in `WIRE_NAMES` (pydantic aliases); the schema sent to
    the gateway and the prompt use those names. Python code reads the plain attribute names, and
    validation also accepts the plain names, so a reply that drops the letter prefix still parses.
    """

    model_config = ConfigDict(json_schema_extra=_all_properties_required, validate_by_name=True, validate_by_alias=True)

    reasoning: str = Field(
        alias=WIRE_NAMES["reasoning"],
        description="At most 40 words: what the question names, then the document, page and row the answer relies on.",
    )
    status: Status = Field(alias=WIRE_NAMES["status"])
    handoff: str = Field(
        default="",
        alias=WIRE_NAMES["handoff"],
        description="Handoff entry id for not_documented or out_of_scope, else empty.",
    )
    answer: str = Field(
        alias=WIRE_NAMES["answer"], description="The reply to the user, in the language of the question."
    )
    used_pages: list[UsedPage] = Field(
        alias=WIRE_NAMES["used_pages"], description="Only pages that directly support the answer."
    )
    confidence: Confidence = Field(alias=WIRE_NAMES["confidence"])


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


RetryReason = Literal["citation", "clarify_codes", "unsupported_codes"]


class AnswerRepairs(BaseModel):
    """What the checks after the model's reply changed or found (answer/generate.py, answer/verify.py).

    Set only when at least one of `answer.repair_short_ids`, `answer.clarify_codes` and
    `answer.unsupported_codes` is not at its old value; `None` otherwise, so results of the old
    behaviour stay as they were.
    """

    short_ids: dict[str, str] = {}  # internal document id -> the title that replaced it
    short_ids_unknown: list[str] = []  # standalone ids that name no context document; left in the text
    clarify_stripped: list[str] = []  # pieces removed from an ask-back (bracketed groups, "for example" clauses)
    clarify_codes_left: list[str] = []  # codes the question did not name, still in the final ask-back
    retry: RetryReason | None = None  # why the one second model call was made, if it was
    retry_codes: list[str] = []  # the codes that set off a `clarify_codes` or `unsupported_codes` retry
    retry_error: str | None = None  # the second reply was unusable; the first reply was kept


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
    # Products named in an `answer` that neither the question nor a cited page names (answer.unsupported_codes).
    unsupported_codes: list[str] = []
    repairs: AnswerRepairs | None = None  # see AnswerRepairs
    # Cited pages whose text is an image transcription, as citation texts: "check against the page image".
    transcribed_sources: list[str] = []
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
    "AnswerRepairs",
    "AnswerResult",
    "Citation",
    "Confidence",
    "ContextDocument",
    "ContextPage",
    "ModelAnswer",
    "RetrievedPage",
    "Status",
    "UsedPage",
    "WIRE_NAMES",
]
