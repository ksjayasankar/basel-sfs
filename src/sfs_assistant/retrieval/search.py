"""Read the question and search the index (PRD 9.1 and 9.2).

Reading the question needs no model call: language, product codes, article numbers and glossary
terms are found against the index and the config files. Search builds three kinds of candidate
pool, each ranked on its own:

- one pool per product named in the question: the pages linked to that product, by text vector
  similarity;
- one pool per article number named in the question: the pages that contain the exact number, by
  text vector similarity;
- one broad pool: text vectors, BM25 and (when switched on) page image vectors over the whole
  index, merged with reciprocal rank fusion.

Registry pages: the product registry knows the table page each article number was read from, with
the product and size of its row. A number pool carries the pages of that number's registry entries
(all of them, in registry order); a product pool carries, for each size the question names with the
product ('AB-6,1×300'), the pages of the registry entries of that product and size. context.py takes
these pages first for their pool, as guaranteed pages, whatever their rank in the pool.

Own documents: the registry links a document to a product when the product is named by the file name
or the label (`DocRow.products`, the `product_documents` table), as opposed to products only mentioned
on a page. With `retrieval.own_document_pages` above 0, a product pool also carries its own pages:
the pages of the product's own documents with the highest source priority among them, at most
`retrieval.own_pool_pages` by similarity; those not in the pool yet are added to it, so the re-ranker
scores them too. context.py takes the best of them first (after the registry pages).

Pools are never merged here; re-ranking (rerank.py) and page selection (context.py) keep them apart.
"""

from __future__ import annotations

import re
import threading
import weakref
from collections.abc import Mapping, Sequence
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Literal

import numpy as np

from sfs_assistant.config import Settings
from sfs_assistant.retrieval.entities import (
    CodeToken,
    code_keys_in_text,
    detect_language,
    expand_with_glossary,
    find_article_numbers,
    find_products,
    find_unknown_codes,
)
from sfs_assistant.retrieval.normalize import normalize_code

if TYPE_CHECKING:
    from sfs_assistant.llm import ApertusClient
    from sfs_assistant.store import Index

PoolKind = Literal["product", "number", "broad"]


class FeatureNotBuiltError(NotImplementedError):
    """A feature flag is switched on whose feature belongs to a later milestone or is missing from the index."""


class SearchError(Exception):
    """A search step returned something unusable."""


# --------------------------------------------------------------------------- 9.1 read the question


@dataclass(frozen=True)
class FoundProduct:
    """A product named in the question. `key` is the registry key, with aliases already resolved."""

    key: str
    variant: str | None
    surface: str


@dataclass(frozen=True)
class QuestionInfo:
    question: str  # as asked; this is what Apertus and the re-ranker see
    language: str  # answer language
    products: tuple[FoundProduct, ...]
    numbers: tuple[str, ...]
    search_text: str  # question plus glossary English terms (plus the translation, if on); search only
    glossary_terms: tuple[str, ...] = ()
    translation: str | None = None

    @property
    def product_keys(self) -> tuple[str, ...]:
        """Registry keys of the products, once each, in question order."""
        return tuple(dict.fromkeys(product.key for product in self.products))


def read_question(
    question: str,
    index: Index,
    settings: Settings,
    glossary: Mapping[str, Mapping[str, Sequence[str]]],
    *,
    default_language: str | None = None,
) -> QuestionInfo:
    """PRD 9.1: language, products (longest match, at most `max_products`), article numbers, glossary terms.

    `default_language` (for example the language chosen in the UI) is used only when the question's
    own language cannot be detected (short or code-only input). A value outside
    `settings.languages.keep` is ignored; without one the fallback is the first kept language.
    """
    keep = settings.languages.keep
    hint = default_language.strip().lower() if isinstance(default_language, str) else None
    fallback = hint if hint in keep else keep[0]
    language = detect_language(question, allowed=keep, default=fallback)

    products: list[FoundProduct] = []
    for mention in find_products(
        question,
        index.product_keys,
        max_products=settings.retrieval.max_products,
        size_letter_across_space=settings.retrieval.size_letter_across_space,
        registered_sizes=None if settings.retrieval.size_letter_across_space else registered_sizes(index),
    ):
        # `product_keys` holds alias keys too; the pools are keyed by the product they stand for.
        key = index.resolve_key(mention.key) or mention.key
        products.append(FoundProduct(key=key, variant=mention.variant, surface=mention.surface))

    low, high = settings.retrieval.article_number_min_digits, settings.retrieval.article_number_max_digits
    numbers = tuple(n for n in find_article_numbers(question, index.article_numbers) if low <= len(n) <= high)

    expanded = expand_with_glossary(question, glossary.get(language, {}))
    added = tuple(expanded[len(question) :].split()) if expanded != question else ()
    return QuestionInfo(
        question=question,
        language=language,
        products=tuple(products),
        numbers=numbers,
        search_text=expanded,
        glossary_terms=added,
    )


# Code-shaped keys that stand in the index (`present_code_keys`), built once per index on first use.
_PRESENT_KEYS: weakref.WeakKeyDictionary[Index, frozenset[str]] = weakref.WeakKeyDictionary()
_PRESENT_KEYS_LOCK = threading.Lock()


def present_code_keys(index: Index) -> frozenset[str]:
    """Every code-shaped key on a page of the index (identity line and text), with their stems
    (`entities.code_keys_in_text`).

    Built on the first call for an index and kept as long as the index lives; later calls are a
    dictionary lookup.
    """
    cached = _PRESENT_KEYS.get(index)
    if cached is not None:
        return cached
    with _PRESENT_KEYS_LOCK:
        cached = _PRESENT_KEYS.get(index)
        if cached is None:
            keys: set[str] = set()
            for page in index.pages:
                keys |= code_keys_in_text(page.full_text)
            cached = frozenset(keys)
            _PRESENT_KEYS[index] = cached
        return cached


# (key, size) pairs of the index's article number rows (`registered_sizes`), built once per index on first use.
_REGISTERED_SIZES: weakref.WeakKeyDictionary[Index, frozenset[tuple[str, str]]] = weakref.WeakKeyDictionary()
_REGISTERED_SIZES_LOCK = threading.Lock()


def registered_sizes(index: Index) -> frozenset[tuple[str, str]]:
    """Every (product key, size) of an article number row of the index, in the index's spelling ('90B'),
    also under each alias key of the product, for `entities.find_products` (`registered_sizes`).

    Built on the first call for an index and kept as long as the index lives.
    """
    cached = _REGISTERED_SIZES.get(index)
    if cached is not None:
        return cached
    with _REGISTERED_SIZES_LOCK:
        cached = _REGISTERED_SIZES.get(index)
        if cached is None:
            sizes: dict[str, set[str]] = {}
            for number in index.article_numbers:
                for item in index.number_info(number):
                    if item.variant:
                        sizes.setdefault(item.product_key, set()).add(item.variant)
            pairs: set[tuple[str, str]] = set()
            for key in index.product_keys:
                product = index.resolve_key(key) or key
                pairs.update((key, size) for size in sizes.get(product, ()))
            cached = frozenset(pairs)
            _REGISTERED_SIZES[index] = cached
        return cached


def unknown_product_codes(question: str, index: Index, *, limit: int) -> list[CodeToken]:
    """Product-code-shaped tokens of the question that name no registry product (or alias) and stand on
    no page of the index, at most `limit`, in question order (`entities.find_unknown_codes`)."""
    if limit <= 0:
        return []
    return find_unknown_codes(question, index.product_keys, present_code_keys(index), limit=limit)


TRANSLATE_SYSTEM_PROMPT = (
    "Translate the user's question into English. Keep product codes, article numbers, numbers, units and "
    "brand names exactly as written. Reply with the English question only, without any comment."
)


def translate_for_search(info: QuestionInfo, client: ApertusClient, settings: Settings) -> QuestionInfo:
    """`features.translate_query` (PRD section 11, open decision 4): one Apertus call that translates
    the question to English for search only.

    The translation is appended to the search text, after the question and its glossary terms, so
    codes and numbers stay as the user wrote them while English pages gain matching words. Apertus
    still answers the original question. An English question is not sent.
    """
    if info.language == "en":
        return info
    messages = [
        {"role": "system", "content": TRANSLATE_SYSTEM_PROMPT},
        {"role": "user", "content": info.question},
    ]
    result = client.chat(
        messages,
        max_tokens=settings.retrieval.translate_max_tokens,
        temperature=settings.llm.temperature,
        model=settings.answer_model(),
    )
    translation = " ".join(result.text.split())
    if not translation:
        raise SearchError("translate_query: the gateway returned an empty translation.")
    return QuestionInfo(
        question=info.question,
        language=info.language,
        products=info.products,
        numbers=info.numbers,
        search_text=f"{info.search_text}\n{translation}",
        glossary_terms=info.glossary_terms,
        translation=translation,
    )


# --------------------------------------------------------------------------- 9.2 pools


@dataclass
class Candidate:
    row: int
    search_rank: int  # 1-based position in the pool's search order
    search_score: float  # cosine similarity; the fused RRF score in the broad pool
    rerank_score: float | None = None
    bonus: float = 0.0

    @property
    def final_score(self) -> float | None:
        """Re-ranker score plus the document bonus; None when re-ranking is off."""
        return None if self.rerank_score is None else self.rerank_score + self.bonus


@dataclass
class Pool:
    kind: PoolKind
    key: str | None  # product key or article number; None for the broad pool
    guarantee: int  # top pages always kept (PRD 9.3)
    candidates: list[Candidate] = field(default_factory=list)  # search order, then re-ranked order
    registry_rows: list[int] = field(default_factory=list)  # registry pages, kept first (module docstring)
    own_rows: list[int] = field(default_factory=list)  # pages of the product's own documents (module docstring)

    @property
    def name(self) -> str:
        return f"{self.kind}:{self.key}" if self.key is not None else self.kind

    def rows(self) -> list[int]:
        return [candidate.row for candidate in self.candidates]


def check_search_features(settings: Settings, index: Index) -> None:
    """Fail early and clearly for a switched-on feature that cannot run with this index."""
    if settings.features.use_image_vectors and index.image_vecs is None:
        raise FeatureNotBuiltError(
            "features.use_image_vectors is on, but the index has no page image vectors (image_vecs.npy). "
            "Page image vectors are milestone M9 (docs/PRD.md section 12). Set features.use_image_vectors to false."
        )


def _ranked(rows: np.ndarray, scores: np.ndarray, k: int, tiebreak: np.ndarray | None = None) -> list[tuple[int, float]]:
    """The `k` best (row, score) pairs: score descending, then `tiebreak` descending, then row ascending."""
    if k <= 0 or rows.size == 0:
        return []
    secondary = tiebreak if tiebreak is not None else np.zeros(rows.size)
    # np.lexsort sorts by the last key first.
    order = np.lexsort((rows, -secondary, -scores))[:k]
    return [(int(rows[i]), float(scores[i])) for i in order]


def _top_rows(scores: np.ndarray, k: int) -> list[int]:
    """Rows of the `k` highest scores over the whole index, best first (ties: lower row first)."""
    count = scores.shape[0]
    if k <= 0 or count == 0:
        return []
    if k < count:
        # Partition first so the full sort runs on k items only; rows tied at the cut are rare and harmless.
        part = np.argpartition(-scores, k - 1)[:k]
    else:
        part = np.arange(count)
    return [int(r) for r in part[np.lexsort((part, -scores[part]))]]


def reciprocal_rank_fusion(ranked_lists: Sequence[Sequence[int]], k: int) -> list[tuple[int, float]]:
    """Merge ranked row lists: score(row) = sum over lists of 1 / (k + rank), rank from 1.

    Ties are broken by the best rank the row has in any list, then by row number.
    """
    scores: dict[int, float] = {}
    best_rank: dict[int, int] = {}
    for rows in ranked_lists:
        for rank, row in enumerate(rows, start=1):
            scores[row] = scores.get(row, 0.0) + 1.0 / (k + rank)
            best_rank[row] = min(best_rank.get(row, rank), rank)
    return sorted(scores.items(), key=lambda item: (-item[1], best_rank[item[0]], item[0]))


_NUMBER_TEMPLATE = r"(?<!\d){}(?!\d)"


def number_count(text: str, number: str) -> int:
    """How often the number occurs on the page as a whole digit run."""
    return len(re.findall(_NUMBER_TEMPLATE.format(re.escape(number)), text))


def number_registry_rows(index: Index, number: str) -> list[int]:
    """Pages the registry read the article number from, in registry order, once each."""
    return list(dict.fromkeys(entry.row for entry in index.number_info(number) if entry.row is not None))


def size_registry_rows(index: Index, key: str, sizes: Sequence[str]) -> list[int]:
    """Pages of the registry entries of the product with one of these sizes, in size order, then registry order."""
    wanted = [normalize_code(size) for size in sizes if size]
    if not wanted:
        return []
    by_size: dict[str, list[int]] = {}
    for number in sorted(index.article_numbers):
        for entry in index.number_info(number):
            if entry.product_key == key and entry.variant and entry.row is not None:
                by_size.setdefault(normalize_code(entry.variant), []).append(entry.row)
    return list(dict.fromkeys(row for size in wanted for row in by_size.get(size, [])))


def own_document_rows(index: Index, key: str) -> list[int]:
    """Rows of the product's own documents of the highest source priority among them (module docstring)."""
    own = [doc for doc in index.docs.values() if key in doc.products]
    if not own:
        return []
    top = max(doc.priority for doc in own)
    return [row for doc in sorted(own, key=lambda d: d.doc_id) if doc.priority == top for row in index.rows_for_doc(doc.doc_id)]


def _add_own_pages(pool: Pool, index: Index, sims: np.ndarray, settings: Settings) -> None:
    """Fill `pool.own_rows` and add those pages to the pool's candidates (after its own ranking)."""
    if settings.retrieval.own_document_pages <= 0 or pool.key is None:
        return
    rows = np.array(own_document_rows(index, pool.key), dtype=np.int64)
    ranked = _ranked(rows, sims[rows], settings.retrieval.own_pool_pages) if rows.size else []
    pool.own_rows = [row for row, _ in ranked]
    present = set(pool.rows())
    for row, score in ranked:
        if row not in present:
            pool.candidates.append(Candidate(row=row, search_rank=len(pool.candidates) + 1, search_score=score))


def search_pools(info: QuestionInfo, query_vec: np.ndarray, index: Index, settings: Settings) -> list[Pool]:
    """PRD 9.2. Returns the product pools (question order), the number pools, then the broad pool.

    All pools share one similarity vector (one matrix product over the text vectors). BM25 runs on a
    worker thread at the same time, since it is the only part that does not need the vector.
    """
    check_search_features(settings, index)
    retrieval = settings.retrieval
    features = settings.features

    with ThreadPoolExecutor(max_workers=1) as executor:
        bm25_future: Future[list[tuple[int, float]]] | None = None
        if features.use_bm25:
            tokens = index.tokenize(info.search_text, extra_keys=info.product_keys)
            bm25_future = executor.submit(index.bm25_search, tokens, retrieval.fusion_list_size)

        query = np.asarray(query_vec, dtype=np.float32).reshape(-1)
        sims = index.text_vecs @ query

        pools: list[Pool] = []
        for key in info.product_keys:
            rows = index.rows_for_product(key)
            ranked = _ranked(rows, sims[rows], retrieval.product_pool_size)
            pool = _pool("product", key, retrieval.product_guarantee, ranked)
            pool.registry_rows = size_registry_rows(index, key, [p.variant for p in info.products if p.key == key and p.variant])
            _add_own_pages(pool, index, sims, settings)
            pools.append(pool)

        for number in info.numbers:
            rows = index.rows_for_number(number)
            # Ranked by vector similarity like the product pools; pages that hold the number more often
            # win ties, since a range table lists it once per row it appears in.
            counts = np.array([number_count(index.pages[int(r)].text, number) for r in rows], dtype=np.float64)
            ranked = _ranked(rows, sims[rows], retrieval.number_pool_size, tiebreak=counts)
            pool = _pool("number", number, retrieval.number_guarantee, ranked)
            pool.registry_rows = number_registry_rows(index, number)
            pools.append(pool)

        lists: list[list[int]] = [_top_rows(sims, retrieval.fusion_list_size)]
        if features.use_image_vectors:
            assert index.image_vecs is not None  # checked above
            # EmbeddingGemma 2 puts page images and text queries in one space, so the same query vector serves.
            lists.append(_top_rows(index.image_vecs @ query, retrieval.fusion_list_size))
        if bm25_future is not None:
            lists.append([row for row, _ in bm25_future.result()])

    fused = reciprocal_rank_fusion(lists, retrieval.rrf_k)[: retrieval.broad_pool_size]
    pools.append(_pool("broad", None, 0, fused))
    return pools


def _pool(kind: PoolKind, key: str | None, guarantee: int, ranked: Sequence[tuple[int, float]]) -> Pool:
    candidates = [Candidate(row=row, search_rank=rank, search_score=score) for rank, (row, score) in enumerate(ranked, 1)]
    return Pool(kind=kind, key=key, guarantee=guarantee, candidates=candidates)


__all__ = [
    "Candidate",
    "FeatureNotBuiltError",
    "FoundProduct",
    "Pool",
    "PoolKind",
    "QuestionInfo",
    "SearchError",
    "check_search_features",
    "number_count",
    "number_registry_rows",
    "own_document_rows",
    "present_code_keys",
    "read_question",
    "reciprocal_rank_fusion",
    "search_pools",
    "size_registry_rows",
    "translate_for_search",
    "unknown_product_codes",
]
