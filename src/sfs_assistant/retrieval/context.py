"""Pick the context pages from the ranked pools (PRD 9.3) and build the context documents.

Selection order, which is also the rank used when the token cap drops pages:

0. Pinned pages: every page of each document whose type is in `retrieval.pinned_doc_types` and
   that has at most `retrieval.pinned_max_pages` pages, in document and page order, for every
   question. They come first, do not count towards `features.context_pages` or the small document
   rule's top pages, and are never dropped by the token cap. An empty list switches this off.
1. Guaranteed pages: the top `product_guarantee` pages of each product pool and the top
   `number_guarantee` of each number pool, taken rank by rank across pools (rank 1 of every pool,
   then rank 2, ...), product pools before number pools, each pool in question order. A pool's
   registry pages (search.py: the table page of an article number, or of a product with the size
   the question names) come first in that pool's sequence, before its ranked pages and in addition
   to them, with the reason "registry". Then, in a product pool, the best `retrieval.own_document_pages`
   of its own pages (search.py: the product's own documents of the highest priority), in the pool's
   order, with the reason "own". Guarantees are always kept, also when there are more of
   them than `features.context_pages`.
2. Fill: pages of the broad pool in its order until `features.context_pages` pages are selected,
   the best own pages of step 1 not counted (they add to the context and take no fill's place).
3. Small document rule: for each of the first `small_document_top_pages` selected pages (best own
   pages of step 1 not counted), and for each best own page wherever it stands, whose document has at
   most `small_document_pages` pages, the document's other pages are inserted right after that page.
4. Token cap: while the estimated tokens exceed `context_max_tokens`, the lowest page in the order
   that is not guaranteed is dropped, starting with the pages a best own page brought by the small
   document rule (they add to the context; the own page itself is guaranteed); guaranteed pages go
   only when no other page is left; pinned pages never go.

Tokens are estimated as characters / `retrieval.chars_per_token`, because there is no local
tokeniser for Apertus; the setting is calibrated against the `prompt_tokens` the gateway reports.

Context documents: pages grouped by document, pages in page and part order (parts of one XLSX
sheet stay together), documents ordered by the position of their best page in the selection.
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING, Literal

from pydantic import BaseModel

from sfs_assistant.answer.cite import format_citation
from sfs_assistant.answer.schema import ContextDocument, ContextPage, RetrievedPage
from sfs_assistant.config import Settings
from sfs_assistant.retrieval.search import Pool, QuestionInfo

if TYPE_CHECKING:
    from sfs_assistant.store import Index

Reason = Literal["pinned", "registry", "own", "guarantee", "fill", "small_document"]

SMALL_DOCUMENT_POOL = "small_document"
PINNED_POOL = "pinned"


@dataclass(frozen=True)
class Selected:
    row: int
    pool: str  # pool that brought the page in; "small_document" or "pinned" for pages added by those rules
    reason: Reason
    score: float | None  # final score in that pool (re-ranker plus bonus); None without re-ranking
    tokens: int

    @property
    def guaranteed(self) -> bool:
        return self.reason in ("registry", "own", "guarantee")

    @property
    def pinned(self) -> bool:
        return self.reason == "pinned"


@dataclass(frozen=True)
class Selection:
    pages: list[Selected]  # kept pages, in selection order
    dropped: list[Selected]  # dropped by the token cap, in the order they were dropped
    estimated_tokens: int


def estimate_tokens(text: str, settings: Settings) -> int:
    """Token estimate for page text: characters / `retrieval.chars_per_token`, rounded up."""
    return math.ceil(len(text) / settings.retrieval.chars_per_token)


def pinned_rows(index: Index, settings: Settings) -> list[int]:
    """Rows of the pinned documents (step 0 of the module docstring), in document and page order."""
    types = set(settings.retrieval.pinned_doc_types)
    if not types:
        return []
    limit = settings.retrieval.pinned_max_pages
    return [
        row
        for doc_id in sorted(index.docs)
        if index.docs[doc_id].doc_type in types and index.docs[doc_id].page_count <= limit
        for row in index.rows_for_doc(doc_id)
    ]


def select_pages(pools: Sequence[Pool], index: Index, settings: Settings) -> Selection:
    """Steps 0 to 4 of the module docstring."""
    order: list[Selected] = []
    taken: set[int] = set()

    def take(row: int, pool: str, reason: Reason, score: float | None) -> Selected:
        item = Selected(row, pool, reason, score, estimate_tokens(index.pages[row].text, settings))
        taken.add(row)
        return item

    pinned = [take(row, PINNED_POOL, "pinned", None) for row in pinned_rows(index, settings)]

    guarantee_pools = [p for p in pools if p.kind == "product"] + [p for p in pools if p.kind == "number"]
    sequences: list[list[tuple[int, str, Reason, float | None]]] = []
    own_best: set[int] = set()  # count as top pages for the small document rule
    for pool in guarantee_pools:
        scores = {c.row: c.final_score for c in pool.candidates}
        sequence: list[tuple[int, str, Reason, float | None]] = [
            (row, pool.name, "registry", scores.get(row)) for row in pool.registry_rows
        ]
        own = set(pool.own_rows) - set(pool.registry_rows)
        best_own = [c for c in pool.candidates if c.row in own][: settings.retrieval.own_document_pages]
        sequence += [(c.row, pool.name, "own", c.final_score) for c in best_own]
        own_best.update(c.row for c in best_own)
        sequence += [(c.row, pool.name, "guarantee", c.final_score) for c in pool.candidates[: pool.guarantee]]
        sequences.append(sequence)
    for rank in range(max((len(seq) for seq in sequences), default=0)):
        for sequence in sequences:
            if rank < len(sequence):
                row, name, reason, score = sequence[rank]
                if row not in taken:
                    order.append(take(row, name, reason, score))

    for pool in (p for p in pools if p.kind == "broad"):
        for candidate in pool.candidates:
            # pinned pages are not in `order` yet; own pages, like them, take no place of a fill
            if len(order) - len(own_best) >= settings.features.context_pages:
                break
            if candidate.row not in taken:
                order.append(take(candidate.row, pool.name, "fill", candidate.final_score))

    top = settings.retrieval.small_document_top_pages
    limit = settings.retrieval.small_document_pages
    expanded: list[Selected] = []
    position = 0  # among pages that are not best own pages, so those do not take a top place from the others
    own_extra: set[int] = set()  # pages brought by a best own page: the first to go under the token cap
    for item in order:
        expanded.append(item)
        if item.row not in own_best:
            position += 1
            if position > top:
                continue
        doc_id = index.pages[item.row].doc_id
        if index.docs[doc_id].page_count > limit:
            continue
        for row in index.rows_for_doc(doc_id):
            if row not in taken:
                expanded.append(take(row, SMALL_DOCUMENT_POOL, "small_document", None))
                if item.row in own_best:
                    own_extra.add(row)

    expanded = pinned + expanded
    total = sum(item.tokens for item in expanded)
    dropped: list[Selected] = []
    cap = settings.retrieval.context_max_tokens
    if total > cap:
        ranked = [i for i in reversed(expanded) if not i.pinned]
        drop_order = (
            [i for i in ranked if i.row in own_extra]
            + [i for i in ranked if not i.guaranteed and i.row not in own_extra]
            + [i for i in ranked if i.guaranteed]
        )
        for item in drop_order:
            if total <= cap:
                break
            dropped.append(item)
            total -= item.tokens
        gone = {item.row for item in dropped}
        expanded = [item for item in expanded if item.row not in gone]
    return Selection(pages=expanded, dropped=dropped, estimated_tokens=total)


def _doc_language(languages: Sequence[str]) -> str | None:
    return languages[0].lower() if languages else None


def build_documents(selection: Selection, index: Index) -> list[ContextDocument]:
    """Context documents for the answering step (grouping and order in the module docstring)."""
    grouped: dict[int, list[int]] = {}
    for item in selection.pages:  # dict order = order of each document's best page
        grouped.setdefault(index.pages[item.row].doc_id, []).append(item.row)
    documents: list[ContextDocument] = []
    for doc_id, rows in grouped.items():
        doc = index.docs[doc_id]
        pages = sorted((index.pages[row] for row in rows), key=lambda p: (p.page, p.part))
        documents.append(
            ContextDocument(
                doc_id=doc_id,
                title=doc.title,
                doc_type=doc.doc_type,
                version=doc.version,
                date=doc.doc_date,
                language=_doc_language(doc.languages),
                pages=[
                    ContextPage(
                        row=p.row,
                        page=p.page,
                        part=p.part,
                        language=p.language,
                        text=p.text,
                        text_native=p.text_native,
                        text_source="vision" if p.text_source == "vision" else "native",
                        image=p.image,
                    )
                    for p in pages
                ],
            )
        )
    return documents


def retrieved_pages(selection: Selection, index: Index) -> list[RetrievedPage]:
    """`AnswerResult.retrieved`: one record per context page, in selection order, without page text."""
    records: list[RetrievedPage] = []
    for item in selection.pages:
        page = index.pages[item.row]
        doc = index.docs[page.doc_id]
        language = page.language or _doc_language(doc.languages)
        records.append(
            RetrievedPage(
                doc_id=doc.doc_id,
                title=doc.title,
                page=page.page,
                part=page.part,
                language=language,
                version=doc.version,
                pool=item.pool,
                score=item.score,
                guaranteed=item.guaranteed,
                text=format_citation(doc.title, language, doc.version, page.page),
            )
        )
    return records


# --------------------------------------------------------------------------- trace


class CandidateTrace(BaseModel):
    row: int
    doc_id: int
    title: str
    page: int
    part: int
    search_rank: int
    search_score: float
    rerank_score: float | None
    bonus: float
    final_score: float | None


class PoolTrace(BaseModel):
    name: str
    kind: str
    key: str | None
    guarantee: int
    candidates: list[CandidateTrace]  # final order


class PageTrace(BaseModel):
    row: int
    doc_id: int
    title: str
    page: int
    part: int
    pool: str
    reason: Reason
    guaranteed: bool
    score: float | None
    tokens: int


class ProductTrace(BaseModel):
    key: str
    variant: str | None
    surface: str


class RetrievalTrace(BaseModel):
    """What retrieval did for one question. Titles and page numbers only, never page text."""

    question: str
    language: str
    products: list[ProductTrace]
    numbers: list[str]
    search_text: str
    translation: str | None
    pools: list[PoolTrace]
    context: list[PageTrace]  # pages given to Apertus, in selection order
    dropped: list[PageTrace]  # removed by the token cap
    estimated_tokens: int
    timings: dict[str, float] = {}


def _page_trace(item: Selected, index: Index) -> PageTrace:
    page = index.pages[item.row]
    return PageTrace(
        row=item.row,
        doc_id=page.doc_id,
        title=index.docs[page.doc_id].title,
        page=page.page,
        part=page.part,
        pool=item.pool,
        reason=item.reason,
        guaranteed=item.guaranteed,
        score=item.score,
        tokens=item.tokens,
    )


def build_trace(
    info: QuestionInfo,
    pools: Sequence[Pool],
    selection: Selection,
    index: Index,
    timings: Mapping[str, float] | None = None,
) -> RetrievalTrace:
    pool_traces = []
    for pool in pools:
        candidates = []
        for c in pool.candidates:
            page = index.pages[c.row]
            candidates.append(
                CandidateTrace(
                    row=c.row,
                    doc_id=page.doc_id,
                    title=index.docs[page.doc_id].title,
                    page=page.page,
                    part=page.part,
                    search_rank=c.search_rank,
                    search_score=c.search_score,
                    rerank_score=c.rerank_score,
                    bonus=c.bonus,
                    final_score=c.final_score,
                )
            )
        pool_traces.append(PoolTrace(name=pool.name, kind=pool.kind, key=pool.key, guarantee=pool.guarantee, candidates=candidates))
    return RetrievalTrace(
        question=info.question,
        language=info.language,
        products=[ProductTrace(key=p.key, variant=p.variant, surface=p.surface) for p in info.products],
        numbers=list(info.numbers),
        search_text=info.search_text,
        translation=info.translation,
        pools=pool_traces,
        context=[_page_trace(item, index) for item in selection.pages],
        dropped=[_page_trace(item, index) for item in selection.dropped],
        estimated_tokens=selection.estimated_tokens,
        timings=dict(timings or {}),
    )


__all__ = [
    "PINNED_POOL",
    "SMALL_DOCUMENT_POOL",
    "CandidateTrace",
    "PageTrace",
    "PoolTrace",
    "RetrievalTrace",
    "Selected",
    "Selection",
    "build_documents",
    "build_trace",
    "estimate_tokens",
    "pinned_rows",
    "retrieved_pages",
    "select_pages",
]
