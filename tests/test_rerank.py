"""Per-pool re-ranking and the document bonus (PRD 9.3), on the synthetic index of test_search.py."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path

import pytest

from sfs_assistant.config import Settings
from sfs_assistant.retrieval.rerank import date_key, document_bonus, newest_documents, rerank_pools
from sfs_assistant.retrieval.search import search_pools
from sfs_assistant.store import DocRow
from tests.test_search import (  # noqa: F401 - fixtures
    QUERY,
    FakeModelClient,
    SyntheticIndex,
    info_for,
    make_settings,
    pool_by_name,
    settings,
    synthetic,
)


def doc(doc_id: int, doc_type: str, priority: int, products: tuple[str, ...], date: str | None) -> DocRow:
    return DocRow(
        doc_id=doc_id, sha256=f"s{doc_id}", rel_path="x", file_name="x", folder="f", file_type="pdf", title=f"D{doc_id}",
        doc_type=doc_type, version=None, doc_date=date, languages=("en",), summary="", products=products,
        priority=priority, page_count=1,
    )  # fmt: skip


# --------------------------------------------------------------------------- re-ranking


def test_one_request_with_unique_pages_and_each_pool_ranked_on_its_own(
    synthetic: SyntheticIndex, settings: Settings
) -> None:
    question = "Up to which length is the AB-6,1 available?"
    info = info_for(question, synthetic, settings)
    pools = search_pools(info, QUERY, synthetic.index, settings)
    ab3 = synthetic.row("sheet_ab", 3)  # last of the product pool by search
    scores = {ab3: 0.95, synthetic.row("sheet_ab", 1): 0.30, synthetic.row("manual", 1): 0.90}
    client = FakeModelClient(synthetic.index, scores)
    rerank_pools(pools, question, synthetic.index, client, settings, bonus={})  # type: ignore[arg-type]

    assert len(client.rerank_calls) == 1
    call = client.rerank_calls[0]
    sent = call["documents"]
    assert len(sent) == len(set(sent)) == len({r for p in pools for r in p.rows()})
    assert call["query"] == question  # the original question, not the glossary-expanded search text
    assert call["instruction"] == settings.retrieval.rerank_instruction
    assert call["model"] == settings.features.reranker
    assert call["max_doc_tokens"] == settings.retrieval.rerank_max_tokens
    assert synthetic.index.pages[ab3].full_text in sent  # the re-ranker reads identity line plus text

    product = pool_by_name(pools, "product:AB6.1")
    broad = pool_by_name(pools, "broad")
    assert product.rows()[0] == ab3
    assert broad.rows()[0] == ab3
    assert broad.rows()[1] == synthetic.row("manual", 1)
    # The manual page scored high but is not linked to the product: it never enters the product pool.
    assert synthetic.row("manual", 1) not in product.rows()
    assert product.candidates[0].rerank_score == pytest.approx(0.95)
    assert product.candidates[0].search_rank == 6


def test_ties_keep_the_search_order(synthetic: SyntheticIndex, settings: Settings) -> None:
    info = info_for("AB-6,1?", synthetic, settings)
    pools = search_pools(info, QUERY, synthetic.index, settings)
    before = [pool.rows() for pool in pools]
    rerank_pools(pools, info.question, synthetic.index, FakeModelClient(synthetic.index, {}), settings, {})  # type: ignore[arg-type]
    assert [pool.rows() for pool in pools] == before


def test_rerank_off_keeps_search_order_and_calls_nothing(synthetic: SyntheticIndex) -> None:
    settings = make_settings("use_rerank=false")
    info = info_for("AB-6,1?", synthetic, settings)
    pools = search_pools(info, QUERY, synthetic.index, settings)
    before = [pool.rows() for pool in pools]
    client = FakeModelClient(synthetic.index, {synthetic.row("sheet_ab", 3): 1.0})
    rerank_pools(pools, info.question, synthetic.index, client, settings, {1: 0.5})  # type: ignore[arg-type]
    assert client.rerank_calls == []
    assert [pool.rows() for pool in pools] == before
    assert all(c.rerank_score is None and c.final_score is None for p in pools for c in p.candidates)


def test_reranker_model_comes_from_the_flag(synthetic: SyntheticIndex) -> None:
    settings = make_settings("reranker=Qwen/Qwen3-Reranker-0.6B")
    info = info_for("AB-6,1?", synthetic, settings)
    pools = search_pools(info, QUERY, synthetic.index, settings)
    client = FakeModelClient(synthetic.index, {})
    rerank_pools(pools, info.question, synthetic.index, client, settings, {})  # type: ignore[arg-type]
    assert client.rerank_calls[0]["model"] == "Qwen/Qwen3-Reranker-0.6B"


def test_bonus_is_added_after_reranking(synthetic: SyntheticIndex, settings: Settings) -> None:
    info = info_for("AB-6,1?", synthetic, settings)
    pools = search_pools(info, QUERY, synthetic.index, settings)
    old, new = synthetic.row("fr_old", 1), synthetic.row("fr_new", 1)
    client = FakeModelClient(synthetic.index, {old: 0.50, new: 0.49})
    bonus = document_bonus(synthetic.index.docs, settings)
    rerank_pools(pools, info.question, synthetic.index, client, settings, bonus)  # type: ignore[arg-type]
    product = pool_by_name(pools, "product:AB6.1")
    # The newer bulletin wins by its date bonus although the re-ranker put it 0.01 lower.
    assert product.rows().index(new) < product.rows().index(old)
    first = product.candidates[product.rows().index(new)]
    assert first.final_score == pytest.approx(0.49 + bonus[synthetic.doc("fr_new")])


# --------------------------------------------------------------------------- bonus formula


def test_date_key() -> None:
    assert date_key("2025-01-01") == (2025, 1, 1)
    assert date_key("2024") == (2024, 0, 0)
    assert date_key("2023-05") == (2023, 5, 0)
    assert date_key(None) is None
    assert date_key("unknown") is None


def test_newest_per_type_and_product() -> None:
    docs = {
        1: doc(1, "fr_info", 50, ("A",), "2019"),
        2: doc(2, "fr_info", 50, ("A",), "2023-02"),
        3: doc(3, "fr_info", 50, ("B",), "2015"),  # alone for B: replaces nothing, no bonus
        4: doc(4, "product_sheet", 100, ("A",), "2010"),  # other type, alone in its group: no bonus
        5: doc(5, "fr_info", 50, (), "2030"),  # no product: no comparison, no bonus
        6: doc(6, "fr_info", 50, ("A",), None),  # no date: no bonus
        7: doc(7, "fr_info", 50, ("A", "C"), "2020"),  # not newest for A; alone for C
        8: doc(8, "fr_info", 50, ("D",), "2021"),  # tied newest for D: both get it
        9: doc(9, "fr_info", 50, ("D",), "2021"),
    }
    assert newest_documents(docs) == {2, 8, 9}


def test_bonus_formula_scales_priority_by_the_highest_priority(settings: Settings) -> None:
    settings = settings.with_overrides("retrieval.doc_type_priority_weight=0.02,retrieval.newest_date_bonus=0.05")
    docs = {
        1: doc(1, "product_sheet", 100, ("A",), "2025"),
        2: doc(2, "fr_info", 50, ("A",), "2019"),
        3: doc(3, "fr_info", 50, ("A",), "2023"),
        4: doc(4, "other", 0, (), None),
        5: doc(5, "other", -10, (), None),
        6: doc(6, "product_sheet", 100, ("A",), "2020"),
    }
    bonus = document_bonus(docs, settings)
    assert bonus[1] == pytest.approx(0.02 + 0.05)
    assert bonus[6] == pytest.approx(0.02)
    assert bonus[2] == pytest.approx(0.01)
    assert bonus[3] == pytest.approx(0.01 + 0.05)
    assert bonus[4] == 0.0
    assert bonus[5] == 0.0
    assert max(bonus.values()) <= 0.02 + 0.05  # small against re-ranker scores between 0 and 1


def test_bonus_without_any_priority(settings: Settings) -> None:
    docs = {1: replace(doc(1, "other", 0, (), None))}
    assert document_bonus(docs, settings) == {1: 0.0}


def test_bonus_is_zero_with_zero_weights(tmp_path: Path) -> None:
    settings = make_settings("retrieval.doc_type_priority_weight=0,retrieval.newest_date_bonus=0")
    docs = {1: doc(1, "product_sheet", 100, ("A",), "2025")}
    assert document_bonus(docs, settings) == {1: 0.0}
