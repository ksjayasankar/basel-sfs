"""Evaluation run (PRD section 11): answer a practice set, judge it, compute metrics, save the run.

Metrics per question: status match, must-have facts and must-not-say items (Apertus as judge), source
match (title and page parsed from `Source of truth`), answer language and response time. For the
extra set, which has a reviewed answer instead: an agreement verdict and page agreement with the
sources named in the reviewed answer text.

Honesty rules: a metric that cannot be computed for a row is "not available" (None), never a pass; a
`Source of truth` string the parser cannot read is counted as "not parsed" and listed; a question
whose answering call failed counts as a failure in every metric that needs its answer.
"""

from __future__ import annotations

import json
import re
import subprocess
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel

from sfs_assistant.answer.schema import AnswerResult, Citation
from sfs_assistant.config import Settings, base_dir, load_glossary
from sfs_assistant.eval.judge import PROMPT_VERSION, Judge, JudgeTask, Verdict
from sfs_assistant.eval.report import format_console, summarize, write_summary_md
from sfs_assistant.retrieval.entities import detect_language
from sfs_assistant.retrieval.normalize import normalize_code
from sfs_assistant.store import word_tokens

AnswerFn = Callable[[str], AnswerResult]
Echo = Callable[[str], None]
SetKind = Literal["main", "extra"]

TEST_SET_WARNING = (
    "WARNING: this is the TEST set. Its result is reported only and must never be used to change prompts, "
    "code or settings (PRD hard rule 6). Question texts and expected answers are not printed."
)

# --------------------------------------------------------------------------- loading


@dataclass
class EvalItem:
    id: str
    question: str
    language: str  # from the data's Language column, lower case; "" when missing
    expected_result: str = ""
    category: str = ""
    expected_answer: str = ""
    must_have: list[str] = field(default_factory=list)
    must_not: list[str] = field(default_factory=list)
    source_of_truth: str = ""
    reviewed_answer: str = ""


def split_items(text: str | None) -> list[str]:
    """Must-have facts and must-not-say items are separated by semicolons in the data."""
    if not text:
        return []
    return [part.strip() for part in str(text).split(";") if part.strip()]


# An item that starts with one of these is optional ("ggf. Mat.-Nr. ..."): it is judged and shown,
# but not counted in the must-have score, because an answer without it is not wrong.
_OPTIONAL_ITEM = re.compile(
    r"^\s*(?:ggf\.|gegebenenfalls|evtl\.|eventuell|optional(?:ly)?\b|if applicable\b|where applicable\b|"
    r"eventualmente\b|se applicabile\b|éventuellement\b|le cas échéant\b)",
    re.IGNORECASE,
)


def is_optional_item(item: str) -> bool:
    return _OPTIONAL_ITEM.match(item) is not None


def _field(record: dict[str, Any], *names: str) -> str:
    """Value of the first column whose name matches one of `names`, compared case-insensitively."""
    lowered = {str(key).strip().casefold(): value for key, value in record.items()}
    for name in names:
        value = lowered.get(name.casefold())
        if value is not None:
            return str(value).strip()
    return ""


def load_eval_items(path: Path) -> list[EvalItem]:
    """Read a practice set (JSONL, columns as in practice_set/). Raises ValueError on a bad file."""
    items: list[EvalItem] = []
    for line_number, line in enumerate(path.read_text(encoding="utf-8-sig").splitlines(), start=1):
        if not line.strip():
            continue
        record = json.loads(line)
        if not isinstance(record, dict):
            raise ValueError(f"{path.name} line {line_number} is not a JSON object")
        question = _field(record, "Question")
        if not question:
            raise ValueError(f"{path.name} line {line_number} has no Question")
        items.append(
            EvalItem(
                id=_field(record, "ID") or str(line_number),
                question=question,
                language=_field(record, "Language").lower(),
                expected_result=_field(record, "Expected result"),
                category=_field(record, "Category"),
                expected_answer=_field(record, "Expected answer"),
                must_have=split_items(_field(record, "Must-have facts")),
                must_not=split_items(_field(record, "Must not say")),
                source_of_truth=_field(record, "Source of truth"),
                reviewed_answer=_field(record, "Reviewed answer"),
            )
        )
    return items


def set_kind_of(items: Sequence[EvalItem]) -> SetKind:
    """`extra` when the rows carry a reviewed answer instead of an expected result."""
    if items and all(item.reviewed_answer and not item.expected_result for item in items):
        return "extra"
    return "main"


# --------------------------------------------------------------------------- status


_STATUS_MAP: dict[str, tuple[str, ...]] = {
    "answer": ("answer",),
    "no answer": ("not_documented", "out_of_scope"),
    "clarifying question": ("clarify",),
}


def expected_statuses(expected_result: str) -> tuple[str, ...] | None:
    """PRD 11: Answer -> answer; No answer -> not_documented or out_of_scope; Clarifying question -> clarify.

    Unknown text gives None, so the status metric for that row is not available.
    """
    key = re.sub(r"\s+", " ", expected_result.strip().casefold())
    return _STATUS_MAP.get(key)


# --------------------------------------------------------------------------- source of truth


class SourceRef(BaseModel):
    title: str
    pages: list[int]
    language: str | None = None
    version: str | None = None
    date: str | None = None

    def display(self) -> str:
        parts = [self.title]
        if self.language:
            parts.append(self.language.upper())
        if self.version:
            parts.append(self.version)
        if self.date:
            parts.append(self.date)
        pages = ", ".join(str(page) for page in self.pages)
        return " | ".join(parts) + f", p. {pages}"


SourceKind = Literal["pages", "none", "optional", "not_parsed"]


class ParsedSource(BaseModel):
    """`pages`: named pages; `none`: the row states there is no source; `optional`: no source for the
    answer itself, but a page is named for a side fact; `not_parsed`: the parser could not read it."""

    raw: str
    kind: SourceKind
    refs: list[SourceRef] = []
    problem: str | None = None

    def display(self) -> str:
        if self.kind == "not_parsed":
            return f"NOT PARSED ({self.problem})"
        if self.kind == "none":
            return "no source"
        refs = " + ".join(ref.display() for ref in self.refs)
        return f"no source for the answer; optional: {refs}" if self.kind == "optional" else refs


# Page markers: "S. 2", "p. 1", "pp. 2-3", "Seite 4", "page 5", "pag. 6". Several numbers may follow
# ("S. 2, 5" or "S. 2 und 5"), as long as the next number is not the start of another title.
_PAGE_MARKER = re.compile(
    r"(?:^|(?<=[\s,;(\[]))(?:S\.|Seiten?|pp?\.|pages?|pag\.|pagina|pagine)\s*"
    r"(?P<pages>\d+(?:\s*[-–]\s*\d+)?(?:\s*(?:,|/|&|und|and|et|e)\s*\d+(?:\s*[-–]\s*\d+)?(?![\w.,]*\s*\|))*)\b",
    re.IGNORECASE,
)

# Statements that there is no source, in the four languages of the data.
_NO_SOURCE = re.compile(
    r"^(?:keine|kein|none|no source|nessuna|nessuno|aucune|aucun|n/a)\b"
    r"|nicht im dokument|nicht in den dokument|nicht dokumentiert|au(?:ss|ß)erhalb de[rs] dokument"
    r"|not in the document|outside the document|not documented|no source"
    r"|non (?:è )?(?:presente )?nei documenti|non documentat|fuori dai documenti"
    r"|pas dans les documents|hors des documents|non documenté",
    re.IGNORECASE,
)

_LEADING_NOTE = re.compile(r"^\s*\([^)]*\)")
_LEADING_JOINER = re.compile(r"^\s*(?:e|and|und|et|sowie|&|\+|;|,)\s+", re.IGNORECASE)
_SENTENCE_BREAK = re.compile(r"\s[—–]\s|\.\s+|:\s+|;\s*")
_LEADING_PREPOSITION = re.compile(r"^(?:aus|from|see|siehe|vedi|voir|cf\.|in|im|da|dal|dalla|du|de|dans|of)\s+", re.IGNORECASE)
_LANGUAGE_PART = re.compile(r"[A-Za-z]{2}")
_VERSION_PART = re.compile(r"(?:v|version\s*)\d+(?:\.\d+)*[a-z]?", re.IGNORECASE)
_DATE_PART = re.compile(r"\d{1,2}\.\d{1,2}\.\d{2,4}|\d{4}-\d{2}(?:-\d{2})?|\d{1,2}/\d{4}|(?:19|20)\d{2}")
_HAS_LETTER = re.compile(r"[^\W\d_]")


def _pages_from(text: str) -> list[int]:
    pages: list[int] = []
    for chunk in re.split(r"\s*(?:,|/|&|und|and|et|e)\s*", text, flags=re.IGNORECASE):
        bounds = re.split(r"\s*[-–]\s*", chunk.strip())
        if len(bounds) == 2 and int(bounds[0]) <= int(bounds[1]):
            pages.extend(range(int(bounds[0]), int(bounds[1]) + 1))
        else:
            pages.append(int(bounds[0]))
    return list(dict.fromkeys(pages))


def _parse_reference(segment: str, pages: list[int]) -> SourceRef | str:
    """A reference from the text before a page marker, or a reason it cannot be read."""
    text = _LEADING_NOTE.sub("", segment)
    text = _LEADING_JOINER.sub("", text)
    # In a sentence ("... Preis im Webshop. Mat.-Nr. aus <title> | EN | V3.01, S. 2") the title is the
    # last clause, after a leading preposition.
    text = _SENTENCE_BREAK.split(text)[-1]
    text = _LEADING_PREPOSITION.sub("", text.strip())
    text = text.strip().rstrip(",;:").strip()
    if not text:
        return "no title before the page"
    if "|" in text:
        parts = [part.strip() for part in text.split("|")]
    else:
        parts = [part.strip() for part in re.split(r",\s+", text)]
    title, rest = parts[0], [part for part in parts[1:] if part]
    if not _HAS_LETTER.search(title):
        return f"title {title!r} has no letters"
    language = version = date = None
    for part in rest:
        if _LANGUAGE_PART.fullmatch(part):
            language = part.lower()
        elif _VERSION_PART.fullmatch(part):
            version = part
        elif _DATE_PART.fullmatch(part):
            date = part
        else:
            return f"cannot read {part!r} after the title {title!r}"
    return SourceRef(title=title, pages=pages, language=language, version=version, date=date)


def parse_source_of_truth(raw: str) -> ParsedSource:
    """Parse a `Source of truth` string into document titles and pages. Strict: unclear means not parsed."""
    text = " ".join(raw.split())
    if not text:
        return ParsedSource(raw=raw, kind="not_parsed", problem="empty")
    first_clause = _SENTENCE_BREAK.split(text)[0]
    no_source = _NO_SOURCE.search(first_clause) is not None

    refs: list[SourceRef] = []
    start = 0
    for match in _PAGE_MARKER.finditer(text):
        parsed = _parse_reference(text[start : match.start()], _pages_from(match.group("pages")))
        start = match.end()
        if isinstance(parsed, str):
            return ParsedSource(raw=raw, kind="not_parsed", problem=parsed)
        refs.append(parsed)
    # Text after the last page is a note ("(Product Range)", "— scope of the range") and is not used.

    if refs:
        return ParsedSource(raw=raw, kind="optional" if no_source else "pages", refs=refs)
    if no_source:
        return ParsedSource(raw=raw, kind="none")
    return ParsedSource(raw=raw, kind="not_parsed", problem="no page number and no statement that there is no source")


def parse_bracket_sources(text: str) -> ParsedSource:
    """Sources named in brackets inside an answer text, e.g. "(Flachdach-Katalog 2025, S. 203)"."""
    refs: list[SourceRef] = []
    problems: list[str] = []
    for group in re.findall(r"\(([^()]*)\)", text):
        if not _PAGE_MARKER.search(group):
            continue
        parsed = parse_source_of_truth(group)
        if parsed.kind == "pages":
            refs.extend(parsed.refs)
        else:
            problems.append(f"{group!r}: {parsed.problem or parsed.kind}")
    if problems:
        return ParsedSource(raw=text, kind="not_parsed", refs=refs, problem="; ".join(problems))
    if not refs:
        return ParsedSource(raw=text, kind="none")
    return ParsedSource(raw=text, kind="pages", refs=refs)


# --- document names ----------------------------------------------------------
#
# Expected sources name a document by its label title or by its file name, with the parts in any
# order ("Product Sheet BS-6,1" for the file "BS-6.1_Product Sheet_EN_V3.01.pdf"). A name is split
# into chunks at spaces, at "&" (read as "and") and at underscores that are not between digits
# (between digits an underscore is a decimal mark, "BS-6_1"). Each chunk is one of:
#   - a version ("V3.01", or a "-v2" ending of a code chunk, with any date after it): left out of the name;
#   - a code, when it holds a digit: compared whole, as its product-code match key
#     (`normalize.normalize_code`), so "BS-6,1" = "bs-6.1" = "BS-6_1" but never "BS-S-6,1" or "BS-6";
#   - words otherwise: lower-case word tokens (`store.word_tokens`), so case, hyphens and accents
#     inside words do not matter.
# A word chunk directly before a code chunk may also be read together with it ("XY 6,1" = "XY-6,1").
#
# Rule: the expected name matches a candidate name when every expected code is a code of the
# candidate and every expected word is a word of the candidate (or, through the glossary, all words
# of one of its English terms are). The candidate may have more words and codes. Words that name
# the kind of document ("product sheet", "declaration of performance") are words like any other,
# so "Product Sheet BS-6,1" matches neither the BS-6,1 declaration of performance nor its certificate.

_VERSION_CHUNK = re.compile(r"(?:v|version)\d+(?:\.\d+)*[a-z]?", re.IGNORECASE)
# A code chunk ending in a version, possibly followed by a date: "21/0042-v2", "21-0042-v2-2026-04-14".
_VERSION_SUFFIX = re.compile(r"(.*\d.*?)[-_](?:v|version)\d+(?:\.\d+)*[a-z]?(?:[-_.]\d+)*", re.IGNORECASE)
_EDGE_PUNCTUATION = re.compile(r"^[^\w]+|[^\w]+$")
_DIGIT = re.compile(r"\d")


def _name_chunks(name: str) -> list[str]:
    text = re.sub(r"(?<!\d)_|_(?!\d)", " ", name.replace("&", " and "))
    chunks: list[str] = []
    for raw in text.split():
        chunk = _EDGE_PUNCTUATION.sub("", raw)
        suffix = _VERSION_SUFFIX.fullmatch(chunk)
        if suffix is not None:
            chunk = suffix.group(1)
        if chunk and not _VERSION_CHUNK.fullmatch(chunk):
            chunks.append(chunk)
    return chunks


@dataclass(frozen=True)
class _NameParts:
    words: frozenset[str]
    codes: frozenset[str]  # single code chunks and word-plus-code pairs, as match keys

    @classmethod
    def of(cls, name: str) -> _NameParts:
        chunks = _name_chunks(name)
        words: set[str] = set()
        codes: set[str] = set()
        for position, chunk in enumerate(chunks):
            if not _DIGIT.search(chunk):
                words.update(word_tokens(chunk))
                continue
            codes.add(normalize_code(chunk))
            if position > 0 and not _DIGIT.search(chunks[position - 1]):
                codes.add(normalize_code(f"{chunks[position - 1]}-{chunk}"))
        codes.discard("")
        return cls(frozenset(words), frozenset(codes))


def _flat_glossary(glossary: Mapping[str, Mapping[str, Sequence[str]]] | None) -> dict[str, list[list[str]]]:
    """{single-word term: [word tokens of each English term]} over all languages of the glossary."""
    flat: dict[str, list[list[str]]] = {}
    for terms in (glossary or {}).values():
        for term, english in terms.items():
            tokens = word_tokens(term)
            if len(tokens) == 1:
                flat.setdefault(tokens[0], []).extend(word_tokens(e) for e in english)
    return flat


def names_match(expected: str, candidate: str, glossary: Mapping[str, Mapping[str, Sequence[str]]] | None = None) -> bool:
    """True when the expected document name matches the candidate name (rule in the comment above)."""
    chunks = _name_chunks(expected)
    have = _NameParts.of(candidate)
    if not chunks or (not have.words and not have.codes):
        return False
    joined: set[int] = set()  # word chunks read together with the code after them
    for position, chunk in enumerate(chunks):
        if not _DIGIT.search(chunk):
            continue
        if normalize_code(chunk) in have.codes:
            continue
        previous = chunks[position - 1] if position > 0 else ""
        if previous and not _DIGIT.search(previous) and normalize_code(f"{previous}-{chunk}") in have.codes:
            joined.add(position - 1)
            continue
        return False
    words = {w for position, chunk in enumerate(chunks) if not _DIGIT.search(chunk) and position not in joined
             for w in word_tokens(chunk)}  # fmt: skip
    missing = words - have.words
    if not missing:
        return True
    flat = _flat_glossary(glossary)
    return all(any(alt and set(alt) <= have.words for alt in flat.get(word, [])) for word in missing)


def titles_match(expected: str, cited: str) -> bool:
    """`names_match` without a glossary; kept for callers that compare two titles."""
    return names_match(expected, cited)


def _version_key(version: str | None) -> tuple[str, ...] | None:
    """The version number's parts without trailing zero parts: 'V1' = 'V1.0', 'V3.01' differs from 'V3.1'."""
    match = re.search(r"\d+(?:\.\d+)*", version or "")
    if match is None:
        return None
    parts = match.group(0).split(".")
    while len(parts) > 1 and int(parts[-1]) == 0:
        parts.pop()
    return tuple(parts)


@dataclass(frozen=True)
class CandidateDoc:
    """A cited or retrieved page with what the source match needs; saved in metrics.jsonl."""

    doc_id: int | None
    title: str
    file_name: str | None
    page: int | None
    language: str | None = None
    version: str | None = None

    def record(self) -> dict[str, Any]:
        return {"doc_id": self.doc_id, "title": self.title, "file_name": self.file_name, "page": self.page,
                "language": self.language, "version": self.version}  # fmt: skip


def reference_matches(
    ref: SourceRef, doc: CandidateDoc, glossary: Mapping[str, Mapping[str, Sequence[str]]] | None = None
) -> bool:
    """The expected document is this document: its name matches the label title or the file name
    (without extension), and a language or version that both sides state is the same."""
    stem = Path(doc.file_name).stem if doc.file_name else ""
    if not (names_match(ref.title, doc.title, glossary) or (stem and names_match(ref.title, stem, glossary))):
        return False
    if ref.language and doc.language and ref.language.lower() != doc.language.lower():
        return False
    want, have = _version_key(ref.version), _version_key(doc.version)
    return not (want and have and want != have)


FileNames = Mapping[int, str]


def _candidate(page: Any, file_names: FileNames | None) -> CandidateDoc:
    """CandidateDoc from a Citation, a RetrievedPage or a saved dict; the file name from `file_names` by doc_id."""
    get = page.get if isinstance(page, dict) else (lambda key, default=None: getattr(page, key, default))
    doc_id = get("doc_id")
    file_name = get("file_name") or (file_names.get(doc_id) if file_names is not None and doc_id is not None else None)
    return CandidateDoc(doc_id=doc_id, title=str(get("title") or ""), file_name=file_name, page=get("page"),
                        language=get("language"), version=get("version"))  # fmt: skip


class SourceScore(BaseModel):
    kind: SourceKind
    parsed: str  # display form of the parse
    doc_match: bool | None = None  # an expected document is cited
    page_match: bool | None = None  # an expected document is cited with an expected page
    pages_hit: int | None = None  # expected (document, page) pairs that are cited
    pages_expected: int | None = None
    no_source_ok: bool | None = None  # rows that expect no source: cited nothing (or only the optional pages)
    cited: list[str] = []
    cited_docs: list[dict[str, Any]] = []  # title, file name, page, language, version of each citation


def score_sources(
    parsed: ParsedSource,
    citations: Sequence[Citation],
    *,
    failed: bool,
    file_names: FileNames | None = None,
    glossary: Mapping[str, Mapping[str, Sequence[str]]] | None = None,
) -> SourceScore:
    """Compare the expected sources with the assistant's citations (`reference_matches`).

    `failed` is set when the answering call raised: every applicable source metric is then False.
    `file_names` maps doc_id to the document's file name, so a source named by its file matches.
    """
    cited = [citation.text for citation in citations]
    docs = [_candidate(citation, file_names) for citation in citations]
    score = SourceScore(kind=parsed.kind, parsed=parsed.display(), cited=cited, cited_docs=[d.record() for d in docs])
    if parsed.kind == "not_parsed":
        return score

    def doc_hit(ref: SourceRef) -> bool:
        return any(reference_matches(ref, doc, glossary) for doc in docs)

    def page_hit(ref: SourceRef, page: int) -> bool:
        return any(reference_matches(ref, doc, glossary) and doc.page == page for doc in docs)

    pairs = [(ref, page) for ref in parsed.refs for page in ref.pages]
    if parsed.kind == "pages":
        score.pages_expected = len(pairs)
        if failed:
            score.doc_match, score.page_match, score.pages_hit = False, False, 0
            return score
        score.doc_match = any(doc_hit(ref) for ref in parsed.refs)
        score.pages_hit = sum(1 for ref, page in pairs if page_hit(ref, page))
        score.page_match = score.pages_hit > 0
        return score

    if failed:
        score.no_source_ok = False
    elif parsed.kind == "none":
        score.no_source_ok = not citations
    else:  # optional: citing nothing is right, and so is citing only the named pages
        score.no_source_ok = all(
            any(reference_matches(ref, doc, glossary) and doc.page in ref.pages for ref in parsed.refs) for doc in docs
        )
    return score


class RetrievalScore(BaseModel):
    """Did an expected page reach Apertus? None (not available) when no page is expected or nothing was retrieved."""

    doc_in_context: bool | None = None
    page_in_context: bool | None = None
    pages_in_context: int | None = None
    pages_expected: int | None = None
    retrieved: int = 0  # pages given to Apertus
    docs: list[dict[str, Any]] = []  # title, file name, page, language, version of each page given to Apertus


def score_retrieval(
    parsed: ParsedSource,
    retrieved: Sequence[Any],
    *,
    file_names: FileNames | None = None,
    glossary: Mapping[str, Mapping[str, Sequence[str]]] | None = None,
) -> RetrievalScore:
    """Retrieval hit: the expected document and page among the pages given to Apertus (`AnswerResult.retrieved`).

    Same document and page rules as the source match. It separates "the right page never reached
    Apertus" from "Apertus had the page and answered wrongly".
    """
    pages = [_candidate(page, file_names) for page in retrieved]
    score = RetrievalScore(retrieved=len(pages), docs=[p.record() for p in pages])
    if parsed.kind != "pages" or not pages:
        return score
    pairs = [(ref, number) for ref in parsed.refs for number in ref.pages]
    score.pages_expected = len(pairs)
    score.doc_in_context = any(reference_matches(ref, p, glossary) for ref in parsed.refs for p in pages)
    score.pages_in_context = sum(
        1 for ref, number in pairs if any(reference_matches(ref, p, glossary) and p.page == number for p in pages)
    )
    score.page_in_context = score.pages_in_context > 0
    return score


# --------------------------------------------------------------------------- one question


class AnsweredQuestion(BaseModel):
    id: str
    response_time_s: float  # wall time of the answering call, measured here
    error: str | None = None  # set when the answering call raised
    result: AnswerResult | None = None


def answer_question(item: EvalItem, answer_fn: AnswerFn) -> AnsweredQuestion:
    started = time.perf_counter()
    try:
        result = answer_fn(item.question)
        elapsed = time.perf_counter() - started
        if not isinstance(result, AnswerResult):
            result = AnswerResult.model_validate(result)
    except Exception as error:  # noqa: BLE001 - one failed question never stops the run
        return AnsweredQuestion(
            id=item.id, response_time_s=time.perf_counter() - started, error=f"{type(error).__name__}: {error}"
        )
    return AnsweredQuestion(id=item.id, response_time_s=elapsed, error=result.error, result=result)


def judge_tasks(item: EvalItem, answered: AnsweredQuestion, kind: SetKind) -> list[JudgeTask]:
    """Judge calls for one question. A failed question gets none: its metrics are failures already."""
    if answered.result is None:
        return []
    answer = answered.result.answer
    tasks = [JudgeTask("must_have", item.question, answer, fact) for fact in item.must_have]
    tasks += [JudgeTask("must_not", item.question, answer, rule) for rule in item.must_not]
    if kind == "extra" and item.reviewed_answer:
        tasks.append(JudgeTask("agreement", item.question, answer, item.reviewed_answer))
    return tasks


def _verdict_for(verdicts: dict[tuple[str, str], Verdict], kind: str, item: str) -> Verdict | None:
    # Keyed by (kind, item text): an item repeated in one row gets the same verdict, which is right.
    return verdicts.get((kind, item))


def score_question(
    item: EvalItem,
    answered: AnsweredQuestion,
    verdicts: Sequence[Verdict],
    *,
    kind: SetKind,
    languages: Sequence[str],
    file_names: FileNames | None = None,
    glossary: Mapping[str, Mapping[str, Sequence[str]]] | None = None,
) -> dict[str, Any]:
    """One metric row. None means not available; a failed question is a failure, not a gap.

    `file_names` (doc_id to file name) lets a source named by its file match; the names are saved
    in the row, so a saved run can be read without the index.
    """
    match = {"file_names": file_names, "glossary": glossary}
    result = answered.result
    failed = result is None
    by_item = {(v.kind, v.item): v for v in verdicts}
    row: dict[str, Any] = {
        "id": item.id,
        "error": answered.error,
        "failed": failed,
        "status": result.status if result is not None else "error",
        "response_time_s": answered.response_time_s,
        "timings": dict(result.timings) if result is not None else {},
    }

    # Language
    answer_text = result.answer if result is not None else ""
    expected_language = item.language or None
    answer_language = detect_language(answer_text, languages) if answer_text.strip() else None
    question_language = detect_language(item.question, languages)
    row["language_expected"] = expected_language
    row["language_answer"] = answer_language
    row["language_match"] = (
        None
        if expected_language is None
        else False
        if failed or answer_language is None
        else answer_language == expected_language
    )
    row["language_question_detected"] = question_language
    row["question_language_disagrees"] = expected_language is not None and question_language != expected_language

    if kind == "main":
        statuses = expected_statuses(item.expected_result)
        row["expected_result"] = item.expected_result
        row["expected_statuses"] = list(statuses) if statuses else None
        row["status_match"] = None if statuses is None else (not failed and result.status in statuses)

        facts = []
        for fact in item.must_have:
            verdict = _verdict_for(by_item, "must_have", fact)
            facts.append(
                {
                    "item": fact,
                    "optional": is_optional_item(fact),
                    "value": False if failed else (verdict.value if verdict else None),
                    "reason": "question failed" if failed else (verdict.reason if verdict else ""),
                    "error": verdict.error if verdict else None,
                }
            )
        required = [f for f in facts if not f["optional"]]
        optional = [f for f in facts if f["optional"]]
        row["must_have"] = facts
        row["must_have_total"] = len(required)
        row["must_have_present"] = sum(1 for f in required if f["value"] is True)
        row["must_have_unjudged"] = sum(1 for f in required if f["value"] is None)
        row["must_have_score"] = (
            None
            if not required or row["must_have_unjudged"]
            else row["must_have_present"] / len(required)
        )
        row["optional_total"] = len(optional)
        row["optional_present"] = sum(1 for f in optional if f["value"] is True)

        rules = []
        for rule in item.must_not:
            verdict = _verdict_for(by_item, "must_not", rule)
            rules.append(
                {
                    "item": rule,
                    "value": None if failed else (verdict.value if verdict else None),
                    "reason": "question failed" if failed else (verdict.reason if verdict else ""),
                    "error": verdict.error if verdict else None,
                }
            )
        row["must_not"] = rules
        row["must_not_total"] = len(rules)
        row["must_not_unjudged"] = sum(1 for r in rules if r["value"] is None)
        # A failed question has no answer to violate anything: not available, never "0 violations".
        row["must_not_violations"] = (
            None if failed or row["must_not_unjudged"] else sum(1 for r in rules if r["value"] is True)
        )

        parsed = parse_source_of_truth(item.source_of_truth)
        row["source"] = score_sources(parsed, result.citations if result else [], failed=failed, **match).model_dump()
        row["retrieval"] = score_retrieval(parsed, getattr(result, "retrieved", None) or [], **match).model_dump()
    else:
        verdict = _verdict_for(by_item, "agreement", item.reviewed_answer)
        # A failed question has no verdict; the summary divides by all rows, so it still counts against the run.
        row["agreement"] = None if failed else (verdict.value if verdict else None)
        row["agreement_reason"] = "question failed" if failed else (verdict.reason if verdict else "")
        row["agreement_error"] = verdict.error if verdict else None
        parsed = parse_bracket_sources(item.reviewed_answer)
        row["reviewed_source"] = score_sources(
            parsed, result.citations if result else [], failed=failed, **match
        ).model_dump()
        row["retrieval"] = score_retrieval(parsed, getattr(result, "retrieved", None) or [], **match).model_dump()
    return row


# --------------------------------------------------------------------------- run


def git_state(root: Path) -> dict[str, Any]:
    """Commit hash and whether the working tree has uncommitted changes; None values when git is missing."""
    try:
        commit = subprocess.run(
            ["git", "rev-parse", "HEAD"], cwd=root, capture_output=True, text=True, check=True
        ).stdout.strip()
        status = subprocess.run(
            ["git", "status", "--porcelain"], cwd=root, capture_output=True, text=True, check=True
        ).stdout
    except (OSError, subprocess.CalledProcessError):
        return {"commit": None, "dirty": None}
    return {"commit": commit, "dirty": bool(status.strip())}


def make_run_dir(out_root: Path, set_name: str, now: datetime | None = None) -> Path:
    stamp = (now or datetime.now()).strftime("%Y%m%d-%H%M%S")
    base = f"{stamp}-{set_name}"
    candidate = out_root / base
    suffix = 2
    while candidate.exists():
        candidate = out_root / f"{base}-{suffix}"
        suffix += 1
    candidate.mkdir(parents=True)
    return candidate


def _write_json(path: Path, data: Any) -> None:
    path.write_text(json.dumps(data, indent=2, ensure_ascii=False, default=str), encoding="utf-8")


def _write_jsonl(path: Path, rows: Sequence[Any]) -> None:
    with path.open("w", encoding="utf-8") as handle:
        for row in rows:
            handle.write(json.dumps(row, ensure_ascii=False, default=str) + "\n")


@dataclass
class EvalRun:
    run_dir: Path
    summary: dict[str, Any]
    rows: list[dict[str, Any]]


def run_eval(
    *,
    set_name: str,
    items: Sequence[EvalItem],
    answer_fn: AnswerFn,
    judge: Judge,
    settings: Settings,
    flags: str | None,
    out_root: Path,
    set_path: Path | None = None,
    warm_up: Callable[[], None] | None = None,
    test_run: bool = False,
    echo: Echo = print,
    file_names: Callable[[], FileNames] | None = None,
    glossary: Mapping[str, Mapping[str, Sequence[str]]] | None = None,
) -> EvalRun:
    """Answer every item one at a time, judge in parallel, compute metrics and save the run.

    `file_names` returns doc_id to file name for the index the answers came from (called after the
    answers, when the index is loaded); `glossary` defaults to config/glossary.yaml.

    With `test_run`, nothing printed and nothing in summary.md contains question text, answers or
    expected answers: only ids, numbers and pass or fail marks.
    """
    if test_run:
        echo(TEST_SET_WARNING)
    kind = set_kind_of(items)
    run_dir = make_run_dir(out_root, set_name)
    config: dict[str, Any] = {
        "run": run_dir.name,
        "set": set_name,
        "set_kind": kind,
        "set_file": str(set_path) if set_path else None,
        "test_run": test_run,
        "flags": flags or "",
        "started_at": datetime.now().isoformat(timespec="seconds"),
        "git": git_state(base_dir()),
        "judge": {"model": judge.model, "prompt_version": PROMPT_VERSION},
        "settings": settings.effective_config(),
    }
    _write_json(run_dir / "config.json", config)
    echo(f"Run {run_dir.name}: {len(items)} questions from the {set_name} set, flags: {flags or '(defaults)'}.")

    warm_up_s: float | None = None
    if warm_up is not None:
        started = time.perf_counter()
        warm_up()
        warm_up_s = time.perf_counter() - started
        echo(f"Warm-up done in {warm_up_s:.2f} s (not counted in any question).")

    # Answering runs one question at a time so that each response time is honest.
    answered: list[AnsweredQuestion] = []
    with (run_dir / "answers.jsonl").open("w", encoding="utf-8") as handle:
        for index, item in enumerate(items, start=1):
            one = answer_question(item, answer_fn)
            answered.append(one)
            handle.write(one.model_dump_json() + "\n")
            handle.flush()
            status = one.result.status if one.result is not None else "ERROR"
            line = f"[{index}/{len(items)}] {item.id}  {status}  {one.response_time_s:.2f} s"
            if one.error and not test_run:
                line += f"  error: {one.error.splitlines()[0] if one.error.strip() else ''}"
            echo(line)

    tasks_per_item = [judge_tasks(item, one, kind) for item, one in zip(items, answered)]
    all_tasks = [task for tasks in tasks_per_item for task in tasks]
    cached = sum(1 for task in all_tasks if judge.is_cached(task))
    echo(f"Judging {len(all_tasks)} items ({cached} cached) with {judge.model}.")
    started = time.perf_counter()
    all_verdicts = judge.judge_all(all_tasks)
    judge_s = time.perf_counter() - started

    verdicts_per_item: list[list[Verdict]] = []
    position = 0
    for tasks in tasks_per_item:
        verdicts_per_item.append(all_verdicts[position : position + len(tasks)])
        position += len(tasks)

    names = file_names() if file_names is not None else None
    terms = glossary if glossary is not None else load_glossary()
    rows = [
        score_question(item, one, verdicts, kind=kind, languages=settings.languages.keep, file_names=names, glossary=terms)
        for item, one, verdicts in zip(items, answered, verdicts_per_item)
    ]
    _write_jsonl(
        run_dir / "judge.jsonl",
        [
            {"id": item.id, **verdict.model_dump()}
            for item, verdicts in zip(items, verdicts_per_item)
            for verdict in verdicts
        ],
    )
    _write_jsonl(run_dir / "metrics.jsonl", rows)

    summary = summarize(rows, kind=kind, percentile_q=settings.eval.time_percentile)
    summary.update(
        run=run_dir.name,
        set=set_name,
        set_kind=kind,
        test_run=test_run,
        flags=flags or "",
        git=config["git"],
        warm_up_s=warm_up_s,
        judge_s=judge_s,
        judge_calls=judge.calls,
        judge_failures=sum(1 for v in all_verdicts if v.value is None),
    )
    _write_json(run_dir / "summary.json", summary)
    config["finished_at"] = datetime.now().isoformat(timespec="seconds")
    _write_json(run_dir / "config.json", config)
    write_summary_md(run_dir / "summary.md", summary, rows, items, answered, test_run=test_run)

    echo(format_console(summary, rows, test_run=test_run))
    echo(f"Saved to {run_dir}")
    return EvalRun(run_dir=run_dir, summary=summary, rows=rows)


class RescoreError(Exception):
    """A saved run cannot be scored again (files missing, or the index no longer matches it)."""


RESCORE_BACKUP_SUFFIX = ".before-rescore"


def _read_jsonl(path: Path) -> list[dict[str, Any]]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def check_file_names(answered: Sequence[AnsweredQuestion], titles: Mapping[int, str]) -> None:
    """Every cited or retrieved doc_id must still carry the same title, or the index was rebuilt since the run."""
    for one in answered:
        if one.result is None:
            continue
        for page in [*one.result.citations, *one.result.retrieved]:
            if titles.get(page.doc_id) != page.title:
                raise RescoreError(
                    f"Question {one.id}: document {page.doc_id} is {titles.get(page.doc_id)!r} in the index but "
                    f"{page.title!r} in the run. The index was rebuilt since the run, so file names cannot be "
                    "looked up; run the set again instead."
                )


def rescore_run(
    run_dir: Path,
    *,
    settings: Settings,
    file_names: FileNames | None,
    glossary: Mapping[str, Mapping[str, Sequence[str]]] | None = None,
    echo: Echo = print,
) -> EvalRun:
    """Score a saved run again from its answers and judge verdicts, without calling Apertus.

    The first rescore keeps the original metrics.jsonl, summary.json and summary.md next to the new
    ones with the suffix `.before-rescore`.
    """
    config_path = run_dir / "config.json"
    for needed in (config_path, run_dir / "answers.jsonl", run_dir / "judge.jsonl", run_dir / "summary.json"):
        if not needed.is_file():
            raise RescoreError(f"{run_dir.name}: {needed.name} is missing; the run cannot be scored again.")
    config = json.loads(config_path.read_text(encoding="utf-8"))
    set_file = config.get("set_file")
    if not set_file or not Path(set_file).is_file():
        raise RescoreError(f"{run_dir.name}: the set file {set_file!r} named in config.json does not exist.")
    items = load_eval_items(Path(set_file))
    kind: SetKind = config.get("set_kind") or set_kind_of(items)
    test_run = bool(config.get("test_run"))

    answers = {row["id"]: AnsweredQuestion.model_validate(row) for row in _read_jsonl(run_dir / "answers.jsonl")}
    verdicts: dict[str, list[Verdict]] = {}
    for row in _read_jsonl(run_dir / "judge.jsonl"):
        question_id = row.pop("id")
        verdicts.setdefault(question_id, []).append(Verdict.model_validate(row))
    scored = [item for item in items if item.id in answers]
    if not scored:
        raise RescoreError(f"{run_dir.name}: no saved answer belongs to a question of {Path(set_file).name}.")
    answered = [answers[item.id] for item in scored]

    terms = glossary if glossary is not None else load_glossary()
    rows = [
        score_question(item, one, verdicts.get(item.id, []), kind=kind, languages=settings.languages.keep,
                       file_names=file_names, glossary=terms)  # fmt: skip
        for item, one in zip(scored, answered)
    ]
    for name in ("metrics.jsonl", "summary.json", "summary.md"):
        original = run_dir / name
        backup = run_dir / (name + RESCORE_BACKUP_SUFFIX)
        if original.is_file() and not backup.exists():
            backup.write_bytes(original.read_bytes())
    _write_jsonl(run_dir / "metrics.jsonl", rows)
    old = json.loads((run_dir / "summary.json").read_text(encoding="utf-8"))
    summary = {**old, **summarize(rows, kind=kind, percentile_q=settings.eval.time_percentile)}
    summary["rescored_at"] = datetime.now().isoformat(timespec="seconds")
    _write_json(run_dir / "summary.json", summary)
    write_summary_md(run_dir / "summary.md", summary, rows, scored, answered, test_run=test_run)
    echo(format_console(summary, rows, test_run=test_run))
    echo(f"Scored again: {run_dir} (originals kept with the suffix {RESCORE_BACKUP_SUFFIX})")
    return EvalRun(run_dir=run_dir, summary=summary, rows=rows)


__all__ = [
    "TEST_SET_WARNING",
    "AnsweredQuestion",
    "EvalItem",
    "EvalRun",
    "ParsedSource",
    "SourceRef",
    "SourceScore",
    "answer_question",
    "expected_statuses",
    "git_state",
    "is_optional_item",
    "judge_tasks",
    "load_eval_items",
    "make_run_dir",
    "parse_bracket_sources",
    "parse_source_of_truth",
    "run_eval",
    "RetrievalScore",
    "score_question",
    "score_retrieval",
    "score_sources",
    "set_kind_of",
    "split_items",
    "titles_match",
    "CandidateDoc",
    "RescoreError",
    "check_file_names",
    "names_match",
    "reference_matches",
    "rescore_run",
]
