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


# --------------------------------------------------------------------------- pinned documents


def test_no_pinned_pages_by_default(synthetic: SyntheticIndex) -> None:
    settings = make_settings()
    assert settings.retrieval.pinned_doc_types == []
    selection = select_pages([pool("broad", None, 0, [synthetic.row("manual", 1)])], synthetic.index, settings)
    assert all(item.reason != "pinned" for item in selection.pages)


def test_pinned_pages_come_first_outside_context_pages(synthetic: SyntheticIndex) -> None:
    s = synthetic
    settings = make_settings(f"context_pages=3,{NO_SMALL_DOCS},retrieval.pinned_doc_types=fr_info")
    product = pool("product", "AB6.1", 1, [s.row("fr_new", 1), s.row("sheet_ab", 2)])
    broad = pool("broad", None, 0, [s.row("manual", 1), s.row("manual", 2), s.row("manual", 3), s.row("manual", 4)])
    selection = select_pages([product, broad], s.index, settings)
    rows = [item.row for item in selection.pages]
    # Both one-page FR infos, in document order, then three pages as without pinning (the top product page
    # is pinned already, so the product guarantee adds nothing new and the fill brings three broad pages).
    assert rows == [s.row("fr_old", 1), s.row("fr_new", 1), s.row("manual", 1), s.row("manual", 2), s.row("manual", 3)]
    assert [item.pool for item in selection.pages[:2]] == ["pinned", "pinned"]
    assert all(item.pinned and not item.guaranteed for item in selection.pages[:2])
    records = retrieved_pages(selection, s.index)
    assert [r.pool for r in records[:2]] == ["pinned", "pinned"] and records[0].title == "FR Info 2019 AB-6,1"
    assert [d.title for d in build_documents(selection, s.index)][:2] == ["FR Info 2019 AB-6,1", "FR Info 2023 AB-6,1"]


def test_pinned_max_pages_and_several_types(synthetic: SyntheticIndex) -> None:
    s = synthetic
    settings = make_settings("retrieval.pinned_doc_types=[product_sheet;fr_info],retrieval.pinned_max_pages=2")
    selection = select_pages([pool("broad", None, 0, [])], s.index, settings)
    pinned_docs = {s.index.pages[item.row].doc_id for item in selection.pages if item.pinned}
    # sheet_ab has three pages, more than 2: not pinned.
    assert pinned_docs == {s.doc_ids["sheet_cd"], s.doc_ids["fr_old"], s.doc_ids["fr_new"]}


def test_token_cap_never_drops_pinned_pages(synthetic: SyntheticIndex) -> None:
    s = synthetic
    settings = make_settings(f"context_pages=4,{NO_SMALL_DOCS},retrieval.pinned_doc_types=fr_info,retrieval.context_max_tokens=1")
    product = pool("product", "AB6.1", 2, [s.row("sheet_ab", 2), s.row("sheet_ab", 1)])
    broad = pool("broad", None, 0, [s.row("manual", 1), s.row("manual", 2)])
    selection = select_pages([product, broad], s.index, settings)
    assert [item.row for item in selection.pages] == [s.row("fr_old", 1), s.row("fr_new", 1)]
    assert {item.reason for item in selection.dropped} == {"fill", "guarantee"}
    assert selection.estimated_tokens == sum(item.tokens for item in selection.pages)


def test_pinned_pages_in_the_trace(synthetic: SyntheticIndex) -> None:
    from sfs_assistant.pipeline import format_trace

    s = synthetic
    settings = make_settings("retrieval.pinned_doc_types=fr_info")
    info = info_for("AB-6,1?", s, settings)
    pools = search_pools(info, QUERY, s.index, settings)
    selection = select_pages(pools, s.index, settings)
    trace = build_trace(info, pools, selection, s.index)
    assert [(p.reason, p.pool) for p in trace.context[:2]] == [("pinned", "pinned"), ("pinned", "pinned")]
    assert "  P FR Info 2019 AB-6,1, p. 1  [pinned" in format_trace(trace)


# --------------------------------------------------------------------------- registry pages


def test_number_pool_carries_its_registry_page(synthetic: SyntheticIndex) -> None:
    s = synthetic
    settings = make_settings()
    pools = search_pools(info_for("Which product is 2156413?", s, settings), QUERY, s.index, settings)
    number = next(p for p in pools if p.name == "number:2156413")
    assert number.registry_rows == [s.row("sheet_ab", 2)]
    broad = next(p for p in pools if p.kind == "broad")
    assert broad.registry_rows == []


def test_registry_page_is_taken_first_even_when_ranked_low(synthetic: SyntheticIndex) -> None:
    s = synthetic
    settings = make_settings(f"context_pages=4,{NO_SMALL_DOCS},retrieval.number_guarantee=2")
    info = info_for("Which product is 2156413?", s, settings)
    pools = search_pools(info, QUERY, s.index, settings)
    # The re-ranker puts the registry page (the sheet's range table) last in the number pool.
    scores = {page.row: 0.5 for page in s.index.pages} | {s.row("sheet_ab", 2): 0.01}
    rerank_pools(pools, info.question, s.index, FakeModelClient(s.index, scores), settings, {})
    number = next(p for p in pools if p.name == "number:2156413")
    assert number.candidates[-1].row == s.row("sheet_ab", 2)
    selection = select_pages(pools, s.index, settings)
    first = selection.pages[0]
    assert (first.row, first.reason, first.pool, first.guaranteed) == (s.row("sheet_ab", 2), "registry", "number:2156413", True)
    # The pool's own two top pages are still guaranteed after it.
    assert [i.row for i in selection.pages[1:3]] == number.rows()[:2]
    assert all(i.reason == "guarantee" for i in selection.pages[1:3])
    trace = build_trace(info, pools, selection, s.index)
    assert trace.context[0].reason == "registry"
    assert retrieved_pages(selection, s.index)[0].guaranteed is True


def test_registry_pages_of_a_product_with_a_size(synthetic: SyntheticIndex) -> None:
    s = synthetic
    settings = make_settings(f"context_pages=3,{NO_SMALL_DOCS}")
    sized = search_pools(info_for("How is the AB-6,1×300 installed?", s, settings), QUERY, s.index, settings)
    assert next(p for p in sized if p.kind == "product").registry_rows == [s.row("sheet_ab", 2)]
    # Without a size, or with a size the registry does not know, there is no registry page.
    plain = search_pools(info_for("How is the AB-6,1 installed?", s, settings), QUERY, s.index, settings)
    assert next(p for p in plain if p.kind == "product").registry_rows == []
    unknown = search_pools(info_for("How is the AB-6,1×999 installed?", s, settings), QUERY, s.index, settings)
    assert next(p for p in unknown if p.kind == "product").registry_rows == []


def test_registry_page_round_robin_and_no_duplicates(synthetic: SyntheticIndex) -> None:
    s = synthetic
    settings = make_settings(f"context_pages=3,{NO_SMALL_DOCS}")
    product = pool("product", "AB6.1", 1, [s.row("fr_new", 1)])
    number = pool("number", "2156413", 1, [s.row("sheet_ab", 2), s.row("catalogue", 3)])
    number.registry_rows = [s.row("sheet_ab", 2)]
    selection = select_pages([product, number, pool("broad", None, 0, [])], s.index, settings)
    # Rank 1: product #1, then the number pool's registry page; rank 2: the number pool's #1 is that same page.
    assert [(i.row, i.reason) for i in selection.pages] == [(s.row("fr_new", 1), "guarantee"), (s.row("sheet_ab", 2), "registry")]


# --------------------------------------------------------------------------- own documents


def test_product_pool_carries_its_own_pages(synthetic: SyntheticIndex) -> None:
    s = synthetic
    settings = make_settings("retrieval.product_pool_size=1")
    pools = search_pools(info_for("How long is the AB-6,1?", s, settings), QUERY, s.index, settings)
    product = next(p for p in pools if p.kind == "product")
    # Own documents of AB6.1: the sheet (priority 100) and two FR infos (50); only the highest priority counts.
    assert product.own_rows == [s.row("sheet_ab", 1), s.row("sheet_ab", 2), s.row("sheet_ab", 3)]
    # The pool had room for one page; the other own pages are added after it, to be re-ranked as well.
    assert product.rows() == [s.row("sheet_ab", 1), s.row("sheet_ab", 2), s.row("sheet_ab", 3)]
    off = make_settings("retrieval.product_pool_size=1,retrieval.own_document_pages=0")
    plain = next(p for p in search_pools(info_for("How long is the AB-6,1?", s, off), QUERY, s.index, off) if p.kind == "product")
    assert plain.own_rows == [] and plain.rows() == [s.row("sheet_ab", 1)]


def test_best_own_page_first_even_when_the_reranker_puts_it_last(synthetic: SyntheticIndex) -> None:
    s = synthetic
    settings = make_settings("context_pages=4,retrieval.product_guarantee=2,retrieval.small_document_top_pages=1")
    info = info_for("How long is the AB-6,1?", s, settings)
    pools = search_pools(info, QUERY, s.index, settings)
    scores = {page.row: 0.5 for page in s.index.pages}
    scores |= {s.row("fr_new", 1): 0.9, s.row("fr_old", 1): 0.8, s.row("sheet_ab", 3): 0.2, s.row("sheet_ab", 1): 0.1, s.row("sheet_ab", 2): 0.05}
    rerank_pools(pools, info.question, s.index, FakeModelClient(s.index, scores), settings, {})
    selection = select_pages(pools, s.index, settings)
    rows = [(i.row, i.reason) for i in selection.pages]
    # Own page first (the sheet's best page after re-ranking), then its document whole (it is short),
    # then the pool's two guarantees.
    assert rows[:3] == [(s.row("sheet_ab", 3), "own"), (s.row("sheet_ab", 1), "small_document"), (s.row("sheet_ab", 2), "small_document")]
    assert [r for r, reason in rows if reason == "guarantee"] == [s.row("fr_new", 1), s.row("fr_old", 1)]
    trace = build_trace(info, pools, selection, s.index)
    assert trace.context[0].reason == "own" and trace.context[0].guaranteed


def test_own_page_counts_as_top_page_after_other_products(synthetic: SyntheticIndex) -> None:
    s = synthetic
    settings = make_settings("context_pages=4,retrieval.small_document_top_pages=1")
    a = pool("product", "CD48", 1, [s.row("fr_new", 1)])
    b = pool("product", "AB6.1", 1, [s.row("fr_old", 1), s.row("sheet_ab", 2)])
    b.own_rows = [s.row("sheet_ab", 2)]
    selection = select_pages([a, b, pool("broad", None, 0, [])], s.index, settings)
    rows = [(i.row, i.reason) for i in selection.pages]
    # Round 1: CD48 #1, then AB6.1's own page (third place, beyond the one top page) which still brings its sheet.
    assert rows[:2] == [(s.row("fr_new", 1), "guarantee"), (s.row("sheet_ab", 2), "own")]
    assert {r for r, reason in rows if reason == "small_document"} == {s.row("sheet_ab", 1), s.row("sheet_ab", 3)}


def test_a_product_without_own_documents_changes_nothing(synthetic: SyntheticIndex) -> None:
    s = synthetic
    on, off = make_settings("context_pages=5"), make_settings("context_pages=5,retrieval.own_document_pages=0")
    info = info_for("QX-9 length?", s, on)  # QX9 is named on a page but no document is linked to it
    pools_on, pools_off = search_pools(info, QUERY, s.index, on), search_pools(info, QUERY, s.index, off)
    assert [p.rows() for p in pools_on] == [p.rows() for p in pools_off]
    assert [i.row for i in select_pages(pools_on, s.index, on).pages] == [i.row for i in select_pages(pools_off, s.index, off).pages]


def test_an_own_page_does_not_take_a_top_place_from_the_guarantees(synthetic: SyntheticIndex) -> None:
    s = synthetic
    settings = make_settings("context_pages=4,retrieval.small_document_top_pages=1")
    b = pool("product", "AB6.1", 2, [s.row("sheet_cd", 1), s.row("sheet_ab", 2)])
    b.own_rows = [s.row("sheet_ab", 2)]
    selection = select_pages([b, pool("broad", None, 0, [])], s.index, settings)
    rows = [(i.row, i.reason) for i in selection.pages]
    # The own page comes first, yet the pool's rank-1 page keeps the one top place: its short document comes whole.
    assert rows[0] == (s.row("sheet_ab", 2), "own")
    assert (s.row("sheet_cd", 2), "small_document") in rows


def test_token_cap_drops_the_pages_an_own_page_brought_first(synthetic: SyntheticIndex) -> None:
    s = synthetic
    own_page, rest = s.row("sheet_ab", 2), [s.row("sheet_ab", 1), s.row("sheet_ab", 3)]
    fill = s.row("manual", 1)
    pools = [pool("product", "AB6.1", 0, [own_page]), pool("broad", None, 0, [fill])]
    pools[0].own_rows = [own_page]
    tokens = {row: estimate_tokens(s.index.pages[row].text, make_settings()) for row in [own_page, *rest, fill]}
    cap = tokens[own_page] + tokens[fill]  # room for the own page and the fill page only
    settings = make_settings(f"context_pages=2,retrieval.context_max_tokens={cap}")
    selection = select_pages(pools, s.index, settings)
    assert [i.row for i in selection.pages] == [own_page, fill]
    assert sorted(i.row for i in selection.dropped) == sorted(rest)


def test_an_own_page_does_not_take_the_place_of_a_fill(synthetic: SyntheticIndex) -> None:
    s = synthetic
    own_page, fills = s.row("sheet_ab", 2), [s.row("manual", 1), s.row("manual", 2)]
    pools = [pool("product", "AB6.1", 0, [own_page]), pool("broad", None, 0, fills)]
    pools[0].own_rows = [own_page]
    settings = make_settings("context_pages=2,retrieval.small_document_pages=0")
    selection = select_pages(pools, s.index, settings)
    assert [(i.row, i.reason) for i in selection.pages] == [(own_page, "own"), (fills[0], "fill"), (fills[1], "fill")]
