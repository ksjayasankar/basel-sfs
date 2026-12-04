"""Page selection, the small document rule, the token cap and context documents (PRD 9.3)."""

from __future__ import annotations

import math
from collections.abc import Sequence

import pytest

from sfs_assistant.config import Settings
from sfs_assistant.retrieval.context import (
    build_documents,
    build_trace,
    estimate_tokens,
    retrieved_pages,
    select_pages,
)
from sfs_assistant.retrieval.search import Candidate, Pool, search_pools
from sfs_assistant.retrieval.rerank import rerank_pools
from tests.test_search import (  # noqa: F401 - fixtures
    QUERY,
    FakeModelClient,
    SyntheticIndex,
    info_for,
    make_settings,
    settings,
    synthetic,
)


def pool(kind: str, key: str | None, guarantee: int, rows: Sequence[int], scores: Sequence[float] | None = None) -> Pool:
    candidates = [
        Candidate(row=row, search_rank=rank, search_score=0.0, rerank_score=None if scores is None else scores[rank - 1])
        for rank, row in enumerate(rows, start=1)
    ]
    return Pool(kind=kind, key=key, guarantee=guarantee, candidates=candidates)  # type: ignore[arg-type]


NO_SMALL_DOCS = "retrieval.small_document_pages=0"


def test_guarantees_then_fill_from_the_broad_pool(synthetic: SyntheticIndex) -> None:
    settings = make_settings(f"context_pages=6,{NO_SMALL_DOCS}")
    s = synthetic
    product = pool("product", "AB6.1", 3, [s.row("sheet_ab", 2), s.row("sheet_ab", 1), s.row("fr_new", 1), s.row("fr_old", 1)])
    number = pool("number", "2156413", 2, [s.row("catalogue", 3), s.row("sheet_ab", 2), s.row("fr_old", 1)])
    broad = pool("broad", None, 0, [s.row("manual", 1), s.row("sheet_ab", 1), s.row("manual", 2), s.row("manual", 3), s.row("manual", 4)])
    selection = select_pages([product, number, broad], s.index, settings)
    rows = [item.row for item in selection.pages]
    # Rank by rank across pools: product #1, number #1, product #2, (number #2 already taken), product #3.
    assert rows[:4] == [s.row("sheet_ab", 2), s.row("catalogue", 3), s.row("sheet_ab", 1), s.row("fr_new", 1)]
    assert all(item.guaranteed for item in selection.pages[:4])
    # Fill to six pages from the broad pool, skipping pages already taken.
    assert rows[4:] == [s.row("manual", 1), s.row("manual", 2)]
    assert [item.reason for item in selection.pages[4:]] == ["fill", "fill"]
    assert [item.pool for item in selection.pages] == [
        "product:AB6.1", "number:2156413", "product:AB6.1", "product:AB6.1", "broad", "broad"
    ]
    assert s.row("fr_old", 1) not in rows  # rank 4 of the product pool and rank 3 of the number pool


def test_guarantees_are_kept_beyond_context_pages(synthetic: SyntheticIndex) -> None:
    settings = make_settings(f"context_pages=2,{NO_SMALL_DOCS}")
    s = synthetic
    a = pool("product", "AB6.1", 3, [s.row("sheet_ab", 1), s.row("sheet_ab", 2), s.row("sheet_ab", 3)])
    c = pool("product", "CD48", 3, [s.row("sheet_cd", 1), s.row("sheet_cd", 2)])
    broad = pool("broad", None, 0, [s.row("manual", 1)])
    selection = select_pages([a, c, broad], s.index, settings)
    assert len(selection.pages) == 5
    assert all(item.guaranteed for item in selection.pages)


def test_a_page_low_in_the_broad_pool_but_top_of_a_product_pool_is_guaranteed(synthetic: SyntheticIndex) -> None:
    settings = make_settings(f"context_pages=3,{NO_SMALL_DOCS}")
    s = synthetic
    info = info_for("AB-6,1?", s, settings)
    pools = search_pools(info, QUERY, s.index, settings)
    target = s.row("sheet_ab", 3)
    others = {page.row: 0.9 for page in s.index.pages if page.row != target}
    # The broad pool is full of pages the re-ranker likes better; the product pool ranks the target first.
    scores = {**others, target: 0.5, s.row("sheet_ab", 1): 0.1, s.row("sheet_ab", 2): 0.1,
              s.row("fr_new", 1): 0.1, s.row("fr_old", 1): 0.1, s.row("catalogue", 3): 0.1}  # fmt: skip
    rerank_pools(pools, info.question, s.index, FakeModelClient(s.index, scores), settings, {})  # type: ignore[arg-type]
    selection = select_pages(pools, s.index, settings)
    first = selection.pages[0]
    assert first.row == target and first.guaranteed and first.pool == "product:AB6.1"
    assert first.score == pytest.approx(0.5)


def test_small_document_rule_adds_the_whole_short_document(synthetic: SyntheticIndex) -> None:
    settings = make_settings("context_pages=3,retrieval.small_document_pages=6,retrieval.small_document_top_pages=3")
    s = synthetic
    broad = pool("broad", None, 0, [s.row("sheet_ab", 2), s.row("manual", 1), s.row("catalogue", 1), s.row("sheet_cd", 1)])
    selection = select_pages([broad], s.index, settings)
    rows = [item.row for item in selection.pages]
    # sheet_ab (3 pages) is short: pages 1 and 3 follow its top page. The manual (10) and catalogue (8) are not.
    assert rows == [s.row("sheet_ab", 2), s.row("sheet_ab", 1), s.row("sheet_ab", 3), s.row("manual", 1), s.row("catalogue", 1)]
    assert [item.reason for item in selection.pages] == ["fill", "small_document", "small_document", "fill", "fill"]
    assert selection.pages[1].pool == "small_document"


def test_small_document_rule_only_looks_at_the_top_pages(synthetic: SyntheticIndex) -> None:
    settings = make_settings("context_pages=4,retrieval.small_document_top_pages=3")
    s = synthetic
    broad = pool("broad", None, 0, [s.row("manual", 1), s.row("manual", 2), s.row("manual", 3), s.row("sheet_cd", 1)])
    rows = [item.row for item in select_pages([broad], s.index, settings).pages]
    assert s.row("sheet_cd", 2) not in rows  # sheet_cd page 1 is fourth, not top 3


def test_xlsx_parts_stay_together_in_part_order(synthetic: SyntheticIndex) -> None:
    settings = make_settings("context_pages=2")
    s = synthetic
    broad = pool("broad", None, 0, [s.row("sheet_xl", 1, 2), s.row("manual", 1)])
    selection = select_pages([broad], s.index, settings)
    assert s.row("sheet_xl", 1, 1) in [item.row for item in selection.pages]  # one page: small document
    documents = build_documents(selection, s.index)
    assert [(p.page, p.part) for p in documents[0].pages] == [(1, 1), (1, 2)]


def test_token_estimate_uses_the_setting() -> None:
    settings = make_settings("retrieval.chars_per_token=4")
    assert estimate_tokens("x" * 10, settings) == 3
    assert estimate_tokens("", settings) == 0


def test_token_cap_drops_lowest_non_guaranteed_pages_first(synthetic: SyntheticIndex) -> None:
    s = synthetic
    rows = {
        "g1": s.row("sheet_ab", 2), "g2": s.row("sheet_ab", 1),
        "f1": s.row("manual", 1), "f2": s.row("manual", 2), "f3": s.row("manual", 3),
    }  # fmt: skip
    tokens = {key: estimate_tokens(s.index.pages[row].text, make_settings()) for key, row in rows.items()}
    # Room for both guaranteed pages and the first fill page only.
    cap = tokens["g1"] + tokens["g2"] + tokens["f1"]
    settings = make_settings(f"context_pages=5,{NO_SMALL_DOCS},retrieval.context_max_tokens={cap}")
    product = pool("product", "AB6.1", 2, [rows["g1"], rows["g2"]])
    broad = pool("broad", None, 0, [rows["f1"], rows["f2"], rows["f3"]])
    selection = select_pages([product, broad], s.index, settings)
    assert [item.row for item in selection.pages] == [rows["g1"], rows["g2"], rows["f1"]]
    assert [item.row for item in selection.dropped] == [rows["f3"], rows["f2"]]
    assert selection.estimated_tokens == cap


def test_token_cap_drops_guaranteed_pages_last(synthetic: SyntheticIndex) -> None:
    s = synthetic
    g1, g2, f1 = s.row("sheet_ab", 2), s.row("sheet_ab", 1), s.row("manual", 1)
    cap = estimate_tokens(s.index.pages[g1].text, make_settings())
    settings = make_settings(f"context_pages=3,{NO_SMALL_DOCS},retrieval.context_max_tokens={cap}")
    selection = select_pages([pool("product", "AB6.1", 2, [g1, g2]), pool("broad", None, 0, [f1])], s.index, settings)
    assert [item.row for item in selection.pages] == [g1]
    assert [item.row for item in selection.dropped] == [f1, g2]


def test_context_documents_grouped_and_ordered(synthetic: SyntheticIndex) -> None:
    settings = make_settings(f"context_pages=4,{NO_SMALL_DOCS}")
    s = synthetic
    broad = pool("broad", None, 0, [s.row("manual", 3), s.row("sheet_ab", 2), s.row("manual", 1), s.row("sheet_ab", 1)])
    documents = build_documents(select_pages([broad], s.index, settings), s.index)
    assert [d.title for d in documents] == ["Tool Manual", "Product Sheet AB-6,1"]  # by best page
    assert [p.page for p in documents[0].pages] == [1, 3]  # page order within a document
    assert [p.page for p in documents[1].pages] == [1, 2]
    sheet = documents[1]
    assert sheet.version == "V3.01" and sheet.doc_type == "product_sheet" and sheet.date == "2025-01-01"
    assert sheet.language == "en"
    page = sheet.pages[1]
    assert page.text == s.index.pages[s.row("sheet_ab", 2)].text  # without the identity line
    assert not page.text.startswith("[Title:")
    assert page.row == s.row("sheet_ab", 2) and page.language == "en" and page.image is not None


def test_retrieved_records_and_trace_hold_no_page_text(synthetic: SyntheticIndex) -> None:
    settings = make_settings(f"context_pages=2,{NO_SMALL_DOCS}")
    s = synthetic
    product = pool("product", "AB6.1", 1, [s.row("sheet_ab", 2)], scores=[0.8])
    broad = pool("broad", None, 0, [s.row("catalogue", 1)], scores=[0.4])
    selection = select_pages([product, broad], s.index, settings)
    records = retrieved_pages(selection, s.index)
    assert records[0].text == "Product Sheet AB-6,1 | EN | V3.01, p. 2"
    assert records[0].pool == "product:AB6.1" and records[0].guaranteed and records[0].score == pytest.approx(0.8)
    assert records[1].text == "Katalog 2025 | DE, p. 1" and not records[1].guaranteed

    info = info_for("AB-6,1?", s, settings)
    trace = build_trace(info, [product, broad], selection, s.index, {"search": 0.1})
    dumped = trace.model_dump_json()
    for page in s.index.pages:
        assert page.text not in dumped
    assert [c.row for c in trace.context] == [s.row("sheet_ab", 2), s.row("catalogue", 1)]
    assert trace.pools[0].candidates[0].title == "Product Sheet AB-6,1"


def test_nothing_retrieved_gives_no_documents(synthetic: SyntheticIndex, settings: Settings) -> None:
    selection = select_pages([pool("broad", None, 0, [])], synthetic.index, settings)
    assert selection.pages == [] and build_documents(selection, synthetic.index) == []
    assert math.isclose(selection.estimated_tokens, 0)
