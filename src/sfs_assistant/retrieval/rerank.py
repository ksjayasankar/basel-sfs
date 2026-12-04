"""Re-rank each pool on its own (PRD 9.3) and add the small document bonus.

The re-ranker scores every (question, page) pair independently of the other pages, so the unique
pages of all pools go to the model server in one request; each pool is then ordered by its own
members' scores. That gives exactly the result of one call per pool, in less time. Pools are never
merged: each keeps its own ranking and its own guarantee.

What the re-ranker reads:

- the page: `PageRow.full_text` (identity line plus text), cut by the server to
  `retrieval.rerank_max_tokens`;
- the query: the original question only. Qwen3-Reranker is multilingual and is trained on
  cross-language pairs, so a German question scores English pages directly. The glossary terms
  are a bag of English words that would turn the question into ungrammatical text; they already
  did their job by widening the candidate search.

Bonus (added to the re-ranker score, which lies between 0 and 1):

    bonus(document) = doc_type_priority_weight * priority / max_priority
                    + newest_date_bonus * newest

- `priority` is the document's source priority from sources.yaml and `max_priority` the highest
  priority of any document in the index, so the first term lies between 0 and the weight
  (0.02 by default). Negative priorities count as 0.
- `newest` is 1 when, for one of the document's products, at least two documents of its type
  that share that product have a date and none is later than this one (ties are all newest);
  otherwise 0. Documents without a product or a date, and documents alone in their group, get no
  date bonus: there is no older edition they replace.

With the default weights the bonus is at most 0.07: it reorders pages the re-ranker finds about
equally relevant and never lifts an irrelevant page over a relevant one. With re-ranking off there
is no score to add to, so each pool keeps its search order and no bonus is applied.
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from typing import TYPE_CHECKING

from sfs_assistant.config import Settings
from sfs_assistant.retrieval.search import Pool

if TYPE_CHECKING:
    from sfs_assistant.model_client import ModelServerClient
    from sfs_assistant.store import DocRow, Index

_DATE = re.compile(r"^\s*(\d{4})(?:-(\d{1,2}))?(?:-(\d{1,2}))?")


def date_key(doc_date: str | None) -> tuple[int, int, int] | None:
    """(year, month, day) of a stored date (YYYY, YYYY-MM or YYYY-MM-DD); missing parts count as 0."""
    if not doc_date:
        return None
    match = _DATE.match(doc_date)
    if match is None:
        return None
    year, month, day = match.groups()
    return int(year), int(month or 0), int(day or 0)


def newest_documents(docs: Mapping[int, DocRow]) -> set[int]:
    """Documents with the newest date among at least two dated documents of the same type that share a product.

    A document alone in its group replaces nothing, so it gets no bonus; otherwise every dated
    singleton would rank above documents whose label has no date.
    """
    latest: dict[tuple[str, str], tuple[int, int, int]] = {}
    dated: dict[tuple[str, str], int] = {}
    for doc in docs.values():
        key = date_key(doc.doc_date)
        if key is None:
            continue
        for product in doc.products:
            group = (doc.doc_type, product)
            dated[group] = dated.get(group, 0) + 1
            if group not in latest or key > latest[group]:
                latest[group] = key
    newest: set[int] = set()
    for doc in docs.values():
        key = date_key(doc.doc_date)
        if key is not None and any(
            dated[(doc.doc_type, product)] >= 2 and latest[(doc.doc_type, product)] == key for product in doc.products
        ):
            newest.add(doc.doc_id)
    return newest


def document_bonus(docs: Mapping[int, DocRow], settings: Settings) -> dict[int, float]:
    """The bonus of every document (formula in the module docstring). Computed once per index."""
    weight = settings.retrieval.doc_type_priority_weight
    date_bonus = settings.retrieval.newest_date_bonus
    max_priority = max((max(doc.priority, 0) for doc in docs.values()), default=0)
    newest = newest_documents(docs)
    bonus: dict[int, float] = {}
    for doc_id, doc in docs.items():
        priority_part = weight * max(doc.priority, 0) / max_priority if max_priority > 0 else 0.0
        bonus[doc_id] = priority_part + (date_bonus if doc_id in newest else 0.0)
    return bonus


def rerank_pools(
    pools: Sequence[Pool],
    question: str,
    index: Index,
    client: ModelServerClient,
    settings: Settings,
    bonus: Mapping[int, float],
) -> None:
    """Score every candidate and reorder each pool by re-ranker score plus bonus (in place).

    Ties keep the search order. With `features.use_rerank` off nothing changes.
    """
    if not settings.features.use_rerank:
        return
    rows = list(dict.fromkeys(row for pool in pools for row in pool.rows()))
    if not rows:
        return
    scores = client.rerank(
        question,
        [index.pages[row].full_text for row in rows],
        instruction=settings.retrieval.rerank_instruction,
        model=settings.features.reranker,
        max_doc_tokens=settings.retrieval.rerank_max_tokens,
    )
    score_of = dict(zip(rows, scores, strict=True))
    for pool in pools:
        for candidate in pool.candidates:
            candidate.rerank_score = score_of[candidate.row]
            candidate.bonus = bonus.get(index.pages[candidate.row].doc_id, 0.0)
        pool.candidates.sort(key=lambda c: (-(c.final_score or 0.0), c.search_rank))


__all__ = ["date_key", "document_bonus", "newest_documents", "rerank_pools"]
