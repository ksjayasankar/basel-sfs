"""Reading the question and the three search pools (PRD 9.1, 9.2), on a small synthetic index.

The synthetic index builder and the fake model server client defined here are shared with
test_rerank.py, test_context.py and test_pipeline.py.
"""

from __future__ import annotations

import json
import math
import re
import sqlite3
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np
import pytest

from sfs_assistant.config import Settings, load_settings
from sfs_assistant.ingest.build_index import write_bm25
from sfs_assistant.llm import LLMResult
from sfs_assistant.retrieval.entities import detect_language
from sfs_assistant.retrieval.search import (
    FeatureNotBuiltError,
    QuestionInfo,
    SearchError,
    number_count,
    present_code_keys,
    read_question,
    reciprocal_rank_fusion,
    search_pools,
    translate_for_search,
    unknown_product_codes,
)
from sfs_assistant.store import (
    DB_FILE,
    IMAGE_VECS_FILE,
    SCHEMA,
    SCHEMA_VERSION,
    TEXT_VECS_FILE,
    TOKENIZER_VERSION,
    BM25_DIR,
    Index,
    page_full_text,
    scan_codes,
    tokenize,
)

DIM = 8

# --------------------------------------------------------------------------- synthetic index


@dataclass
class PageSpec:
    page: int
    text: str
    sim: float  # cosine similarity to the fake query vector
    part: int = 1
    language: str = "en"
    image_sim: float = 0.0


@dataclass
class DocSpec:
    name: str  # short handle used by the tests
    title: str
    doc_type: str
    priority: int
    products: list[str]
    date: str | None
    pages: list[PageSpec]
    page_count: int | None = None
    version: str | None = None
    languages: list[str] = field(default_factory=lambda: ["en"])


PRODUCTS = {"AB6.1": "AB-6,1", "CD48": "CD-48", "QX9": "QX-9"}
ALIASES = {"ZETAFIX": ("Zetafix", "AB6.1")}
# number -> (product key, variant, display, (doc name, page))
ARTICLE_NUMBERS = {
    "2156413": ("AB6.1", "300", "AB-6,1×300", ("sheet_ab", 2)),
    "2154925": ("AB6.1", "35", "AB-6,1×35", ("sheet_ab", 2)),
}

QUERY = np.eye(DIM, dtype=np.float32)[0]


def standard_docs() -> list[DocSpec]:
    return [
        DocSpec("sheet_ab", "Product Sheet AB-6,1", "product_sheet", 100, ["AB6.1"], "2025-01-01", [
            PageSpec(1, "AB-6,1 fastener for steel decks. Overview.", 0.70),
            PageSpec(2, "Product range\n| AB-6,1×35 | 35 | 2154925 |\n| AB-6,1×300 | 300 | 2156413 |", 0.60),
            PageSpec(3, "Installation notes for the fastener.", 0.20),
        ], version="V3.01"),
        DocSpec("sheet_cd", "Product Sheet CD-48", "product_sheet", 100, ["CD48"], "2024", [
            PageSpec(1, "CD-48 sleeve range overview.", 0.50),
            PageSpec(2, "CD-48 approvals and tests.", 0.10),
        ]),
        DocSpec("catalogue", "Katalog 2025", "catalogue", 80, [], "2025", [
            PageSpec(1, "Katalog Dachbefestigung Seite eins", 0.66, language="de"),
            PageSpec(2, "Katalog Dachbefestigung Seite zwei", 0.65, language="de"),
            PageSpec(3, "AB-6,1 Materialnummer 2156413 und 2156413 im Katalog", 0.30, language="de"),
            PageSpec(4, "Katalog Seite vier", 0.64, language="de"),
            PageSpec(5, "Katalog Seite fuenf", 0.63, language="de"),
            PageSpec(6, "Katalog Seite sechs", 0.62, language="de"),
            PageSpec(7, "Katalog Seite sieben", 0.61, language="de"),
            PageSpec(8, "Windsog Berechnung Sonderfall", 0.01, language="de"),
        ], languages=["de"]),
        DocSpec("fr_old", "FR Info 2019 AB-6,1", "fr_info", 50, ["AB6.1"], "2019-05-01", [
            PageSpec(1, "Old statement about AB-6,1 and article 2156413.", 0.40),
        ]),
        DocSpec("fr_new", "FR Info 2023 AB-6,1", "fr_info", 50, ["AB6.1"], "2023-02-01", [
            PageSpec(1, "New statement about AB-6,1.", 0.45),
        ]),
        DocSpec("manual", "Tool Manual", "operating_instructions", 40, [], None, [
            PageSpec(n, f"Tool manual chapter {n}.", 0.58 - n * 0.01) for n in range(1, 11)
        ]),
        DocSpec("sheet_xl", "Range List", "other", 0, [], None, [
            PageSpec(1, "| code | length |\n| QX-9 | 10 |", 0.05, part=1),
            PageSpec(1, "| code | length |\n| QX-9 | 20 |", 0.04, part=2),
        ]),
    ]


@dataclass
class SyntheticIndex:
    index: Index
    rows: dict[tuple[str, int, int], int]  # (doc name, page, part) -> row
    doc_ids: dict[str, int]

    def row(self, name: str, page: int, part: int = 1) -> int:
        return self.rows[(name, page, part)]

    def doc(self, name: str) -> int:
        return self.doc_ids[name]


def unit_with_sim(sim: float, axis: int) -> np.ndarray:
    """A unit vector whose cosine with QUERY is exactly `sim` (the rest lies on another axis)."""
    vec = np.zeros(DIM, dtype=np.float32)
    vec[0] = sim
    vec[axis] = math.sqrt(max(0.0, 1.0 - sim * sim))
    return vec


def make_settings(overrides: str = "") -> Settings:
    base = load_settings(load_env_file=False).with_overrides(f"models.embedding_dim={DIM}")
    return base.with_overrides(overrides) if overrides else base


def build_synthetic_index(
    index_dir: Path,
    settings: Settings,
    docs: Sequence[DocSpec] | None = None,
    *,
    with_images: bool = False,
) -> SyntheticIndex:
    """Write sfs.db, text_vecs.npy and bm25/ in the layout of store.py, then open it with Index.open."""
    docs = list(docs) if docs is not None else standard_docs()
    index_dir.mkdir(parents=True, exist_ok=True)
    keys = set(PRODUCTS) | set(ALIASES)
    conn = sqlite3.connect(index_dir / DB_FILE)
    conn.executescript(SCHEMA)
    rows: dict[tuple[str, int, int], int] = {}
    doc_ids: dict[str, int] = {}
    vectors: list[np.ndarray] = []
    image_vectors: list[np.ndarray] = []
    corpus: list[list[str]] = []
    product_pages: dict[tuple[str, int], int] = {}
    number_pages: dict[tuple[str, int], int] = {}
    row = 0
    for doc_id, doc in enumerate(docs, start=1):
        doc_ids[doc.name] = doc_id
        page_count = doc.page_count if doc.page_count is not None else len({p.page for p in doc.pages})
        conn.execute(
            "INSERT INTO documents VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (doc_id, f"sha{doc_id}", f"{doc.name}.pdf", f"{doc.name}.pdf", "folder", "pdf", doc.title, doc.doc_type,
             doc.version, doc.date, json.dumps(doc.languages), "summary", json.dumps(doc.products), doc.priority,
             page_count, 0, "[]"),
        )  # fmt: skip
        for spec in doc.pages:
            identity = f"[Title: {doc.title}] [Page {spec.page} of {page_count}]"
            conn.execute(
                "INSERT INTO pages VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                (row, doc_id, spec.page, spec.part, spec.language, spec.text, None, "native", identity,
                 f"page_images/{doc.name}/p{spec.page:04d}.jpg", None, len(spec.text)),
            )  # fmt: skip
            rows[(doc.name, spec.page, spec.part)] = row
            vectors.append(unit_with_sim(spec.sim, 1 + row % (DIM - 1)))
            image_vectors.append(unit_with_sim(spec.image_sim, 1 + row % (DIM - 1)))
            full = page_full_text(identity, spec.text)
            mentions = scan_codes(full, keys)
            resolved = {}
            for (key, variant), count in mentions.items():
                key = ALIASES[key][1] if key in ALIASES else key
                resolved[(key, variant)] = resolved.get((key, variant), 0) + count
                product_pages[(key, row)] = product_pages.get((key, row), 0) + count
            for product in doc.products:
                product_pages.setdefault((product, row), 0)
            for number in ARTICLE_NUMBERS:
                count = number_count(spec.text, number)
                if count:
                    number_pages[(number, row)] = count
            corpus.append(tokenize(full, resolved))
            row += 1
    conn.executemany("INSERT INTO products VALUES (?,?,?,?)", [(k, d, "product", "filename") for k, d in PRODUCTS.items()])
    conn.executemany(
        "INSERT INTO product_aliases VALUES (?,?,?)", [(k, alias, product) for k, (alias, product) in ALIASES.items()]
    )
    conn.executemany(
        "INSERT INTO product_pages VALUES (?,?,?,?)",
        [(key, r, mentions, "mention" if mentions else "document") for (key, r), mentions in product_pages.items()],
    )
    conn.executemany(
        "INSERT INTO article_numbers VALUES (?,?,?,?,?,?,?,?)",
        [
            (number, key, variant, display, doc_ids[name], page, rows.get((name, page, 1)), "product_sheet")
            for number, (key, variant, display, (name, page)) in ARTICLE_NUMBERS.items()
            if name in doc_ids
        ],
    )
    conn.executemany("INSERT INTO number_pages VALUES (?,?,?)", [(n, r, c) for (n, r), c in number_pages.items()])
    meta = {
        "schema_version": SCHEMA_VERSION,
        "tokenizer_version": TOKENIZER_VERSION,
        "embedding_model": settings.models.embedding,
        "embedding_dim": settings.models.embedding_dim,
        "work_dir": str(index_dir.parent / "work"),
    }
    conn.executemany("INSERT INTO meta VALUES (?,?)", [(k, json.dumps(v)) for k, v in meta.items()])
    conn.commit()
    conn.close()
    np.save(index_dir / TEXT_VECS_FILE, np.stack(vectors).astype(np.float32))
    if with_images:
        np.save(index_dir / IMAGE_VECS_FILE, np.stack(image_vectors).astype(np.float32))
    write_bm25(index_dir / BM25_DIR, corpus, settings)
    return SyntheticIndex(Index.open(index_dir, settings), rows, doc_ids)


class FakeModelClient:
    """Stands in for ModelServerClient: a fixed query vector and scripted re-rank scores per row."""

    def __init__(self, index: Index | None = None, scores: Mapping[int, float] | None = None,
                 fail: Exception | None = None) -> None:  # fmt: skip
        self.index = index
        self.scores = dict(scores or {})
        self.fail = fail
        self.embed_calls: list[tuple[list[str], str]] = []
        self.rerank_calls: list[dict[str, Any]] = []

    def embed_texts(self, texts: Sequence[str], kind: str) -> np.ndarray:
        if self.fail is not None:
            raise self.fail
        self.embed_calls.append((list(texts), kind))
        return np.stack([QUERY for _ in texts])

    def rerank(self, query: str, documents: Sequence[str], **kwargs: Any) -> list[float]:
        if self.fail is not None:
            raise self.fail
        self.rerank_calls.append({"query": query, "documents": list(documents), **kwargs})
        if self.index is None:
            return [0.5 for _ in documents]
        by_text = {page.full_text: page.row for page in self.index.pages}
        # Texts that are no index page (the warm-up call) score 0.
        return [self.scores.get(by_text.get(doc, -1), 0.0) for doc in documents]


@pytest.fixture
def settings() -> Settings:
    return make_settings()


@pytest.fixture
def synthetic(tmp_path: Path, settings: Settings) -> SyntheticIndex:
    return build_synthetic_index(tmp_path / "index", settings)


def info_for(question: str, synthetic: SyntheticIndex, settings: Settings,
             glossary: Mapping[str, Mapping[str, Sequence[str]]] | None = None) -> QuestionInfo:  # fmt: skip
    return read_question(question, synthetic.index, settings, glossary or {})


def pool_by_name(pools: Sequence[Any], name: str) -> Any:
    return next(pool for pool in pools if pool.name == name)


# --------------------------------------------------------------------------- 9.1


def test_language_is_detected_and_passed_through(synthetic: SyntheticIndex, settings: Settings) -> None:
    assert info_for("Bis zu welcher Länge gibt es die AB-6,1?", synthetic, settings).language == "de"
    assert info_for("Up to which length is the AB-6,1 available?", synthetic, settings).language == "en"
    assert info_for("Quelle est la longueur maximale de la AB-6,1 ?", synthetic, settings).language == "fr"
    assert info_for("Qual è la lunghezza massima della AB-6,1?", synthetic, settings).language == "it"


def test_default_language_is_used_only_when_detection_falls_back(synthetic: SyntheticIndex, settings: Settings) -> None:
    index = synthetic.index
    # Code-only input: detection falls back, so the given default (the UI's language) is used.
    assert read_question("2156413", index, settings, {}, default_language="fr").language == "fr"
    assert read_question("AB-6,1×300", index, settings, {}, default_language=" IT ").language == "it"
    # A detectable question keeps its own language.
    question = "Bis zu welcher Länge gibt es die AB-6,1?"
    assert read_question(question, index, settings, {}, default_language="fr").language == "de"
    # A default outside languages.keep is ignored; the fixed default (first kept language) applies.
    assert read_question("2156413", index, settings, {}, default_language="es").language == settings.languages.keep[0]
    assert read_question("2156413", index, settings, {}, default_language="").language == settings.languages.keep[0]


@pytest.mark.parametrize("question", ["2156413", "AB-6,1×300", "Bis zu welcher Länge gibt es die AB-6,1?", "Pack size?"])
def test_no_default_language_is_unchanged(synthetic: SyntheticIndex, settings: Settings, question: str) -> None:
    without = read_question(question, synthetic.index, settings, {})
    assert read_question(question, synthetic.index, settings, {}, default_language=None) == without
    assert without.language == detect_language(question, allowed=settings.languages.keep, default=settings.languages.keep[0])


@pytest.mark.parametrize("spelling", ["AB-6,1", "AB-6.1", "AB-6_1", "ab6,1"])
def test_products_in_any_spelling(synthetic: SyntheticIndex, settings: Settings, spelling: str) -> None:
    info = info_for(f"How long is the {spelling}?", synthetic, settings)
    assert info.product_keys == ("AB6.1",)


def test_alias_resolves_to_its_product_and_variant_is_kept(synthetic: SyntheticIndex, settings: Settings) -> None:
    info = info_for("Does Zetafix fit the CD-48 and the AB-6,1×300?", synthetic, settings)
    assert info.product_keys == ("AB6.1", "CD48")
    assert [(p.key, p.variant) for p in info.products] == [("AB6.1", None), ("CD48", None), ("AB6.1", "300")]
    assert info.products[0].surface == "Zetafix"


def test_max_products_caps_the_mentions(synthetic: SyntheticIndex) -> None:
    settings = make_settings("retrieval.max_products=1")
    info = info_for("Compare CD-48 and AB-6,1.", synthetic, settings)
    assert info.product_keys == ("CD48",)


def test_article_numbers_must_exist_in_the_index(synthetic: SyntheticIndex, settings: Settings) -> None:
    info = info_for("What is 2156413, and what is 9999999?", synthetic, settings)
    assert info.numbers == ("2156413",)


def test_glossary_terms_are_added_for_search_only(synthetic: SyntheticIndex, settings: Settings) -> None:
    question = "Wie groß ist die Länge der AB-6,1?"
    info = info_for(question, synthetic, settings, {"de": {"länge": ["length"]}, "en": {"wie": ["nonsense"]}})
    assert info.question == question
    assert info.search_text == question + " length"
    assert info.glossary_terms == ("length",)


# --------------------------------------------------------------------------- 9.2 pools


def test_product_pool_holds_linked_pages_by_similarity(synthetic: SyntheticIndex, settings: Settings) -> None:
    info = info_for("How long is the AB-6,1?", synthetic, settings)
    pools = search_pools(info, QUERY, synthetic.index, settings)
    assert [pool.name for pool in pools] == ["product:AB6.1", "broad"]
    rows = pool_by_name(pools, "product:AB6.1").rows()
    expected = [synthetic.row("sheet_ab", 1), synthetic.row("sheet_ab", 2), synthetic.row("fr_new", 1),
                synthetic.row("fr_old", 1), synthetic.row("catalogue", 3), synthetic.row("sheet_ab", 3)]  # fmt: skip
    assert rows == expected
    first = pool_by_name(pools, "product:AB6.1").candidates[0]
    assert first.search_rank == 1 and first.search_score == pytest.approx(0.70)


def test_product_pool_size_setting(synthetic: SyntheticIndex) -> None:
    settings = make_settings("retrieval.product_pool_size=2,retrieval.own_document_pages=0")  # no own pages added
    pools = search_pools(info_for("AB-6,1?", synthetic, settings), QUERY, synthetic.index, settings)
    assert len(pool_by_name(pools, "product:AB6.1").candidates) == 2


def test_number_pool_holds_pages_with_the_number(synthetic: SyntheticIndex, settings: Settings) -> None:
    info = info_for("What is article 2156413?", synthetic, settings)
    pools = search_pools(info, QUERY, synthetic.index, settings)
    assert [pool.name for pool in pools] == ["number:2156413", "broad"]
    assert pool_by_name(pools, "number:2156413").rows() == [
        synthetic.row("sheet_ab", 2), synthetic.row("fr_old", 1), synthetic.row("catalogue", 3)
    ]


def test_number_pool_ties_go_to_the_page_with_more_occurrences(tmp_path: Path, settings: Settings) -> None:
    docs = [
        # "sheet_ab" page 2 is where ARTICLE_NUMBERS says the number was read.
        DocSpec("sheet_ab", "Doc A", "other", 1, [], None, [PageSpec(1, "x", 0.1), PageSpec(2, "2156413 once", 0.5)]),
        DocSpec("b", "Doc B", "other", 1, [], None, [PageSpec(1, "2156413 twice 2156413", 0.5)]),
    ]
    synthetic = build_synthetic_index(tmp_path / "index", settings, docs)
    pools = search_pools(info_for("2156413?", synthetic, settings), QUERY, synthetic.index, settings)
    assert pool_by_name(pools, "number:2156413").rows() == [synthetic.row("b", 1), synthetic.row("sheet_ab", 2)]


def test_number_count_needs_whole_digit_runs() -> None:
    assert number_count("2156413 and 21564130 and x2156413", "2156413") == 2


def test_broad_pool_without_bm25_is_the_vector_order(synthetic: SyntheticIndex) -> None:
    settings = make_settings("use_bm25=false,retrieval.broad_pool_size=5")
    pools = search_pools(info_for("Windsog", synthetic, settings), QUERY, synthetic.index, settings)
    broad = pool_by_name(pools, "broad")
    by_sim = sorted(synthetic.index.pages, key=lambda p: (-float(synthetic.index.text_vecs[p.row] @ QUERY), p.row))
    assert broad.rows() == [p.row for p in by_sim[:5]]


def test_bm25_brings_an_exact_word_match_into_the_broad_pool(synthetic: SyntheticIndex) -> None:
    settings = make_settings("retrieval.broad_pool_size=5")
    windsog = synthetic.row("catalogue", 8)  # lowest vector similarity of all pages
    with_bm25 = search_pools(info_for("Windsog", synthetic, settings), QUERY, synthetic.index, settings)
    assert windsog in pool_by_name(with_bm25, "broad").rows()
    off = settings.with_overrides("use_bm25=false")
    without = search_pools(info_for("Windsog", synthetic, off), QUERY, synthetic.index, off)
    assert windsog not in pool_by_name(without, "broad").rows()


def test_broad_pool_size(synthetic: SyntheticIndex) -> None:
    settings = make_settings("retrieval.broad_pool_size=7")
    pools = search_pools(info_for("Windsog", synthetic, settings), QUERY, synthetic.index, settings)
    assert len(pool_by_name(pools, "broad").candidates) == 7


def test_reciprocal_rank_fusion() -> None:
    fused = reciprocal_rank_fusion([[1, 2, 3], [3, 1]], k=60)
    scores = dict(fused)
    assert scores[1] == pytest.approx(1 / 61 + 1 / 62)
    assert scores[3] == pytest.approx(1 / 63 + 1 / 61)
    assert scores[2] == pytest.approx(1 / 62)
    assert [row for row, _ in fused] == [1, 3, 2]
    # Equal scores: the better best rank wins.
    assert [row for row, _ in reciprocal_rank_fusion([[5, 6], [6, 5]], k=60)] == [5, 6]


def test_image_vectors_without_index_vectors_fail_naming_m9(synthetic: SyntheticIndex) -> None:
    settings = make_settings("use_image_vectors=true")
    with pytest.raises(FeatureNotBuiltError, match="M9"):
        search_pools(info_for("AB-6,1?", synthetic, settings), QUERY, synthetic.index, settings)


def test_image_vectors_join_the_fusion_when_built(tmp_path: Path) -> None:
    settings = make_settings("use_image_vectors=true,use_bm25=false,retrieval.broad_pool_size=3")
    docs = standard_docs()
    for doc in docs:
        for spec in doc.pages:
            spec.image_sim = -spec.sim  # image order is the reverse of text order
    docs[-1].pages[0].image_sim = 0.99  # the range list image matches best; its text matches poorly
    synthetic = build_synthetic_index(tmp_path / "index", settings, docs, with_images=True)
    xl = synthetic.row("sheet_xl", 1, 1)
    pools = search_pools(info_for("lengths", synthetic, settings), QUERY, synthetic.index, settings)
    assert pool_by_name(pools, "broad").rows()[0] == xl
    text_only = settings.with_overrides("use_image_vectors=false")
    pools = search_pools(info_for("lengths", synthetic, text_only), QUERY, synthetic.index, text_only)
    assert xl not in pool_by_name(pools, "broad").rows()


# --------------------------------------------------------------------------- translate_query


class FakeChat:
    def __init__(self, text: str) -> None:
        self.text = text
        self.calls: list[dict[str, Any]] = []

    def chat(self, messages: list[dict[str, Any]], **kwargs: Any) -> LLMResult:
        self.calls.append({"messages": messages, **kwargs})
        return LLMResult(text=self.text, latency_s=0.1, prompt_tokens=10, completion_tokens=5, model="m",
                         attempts=1, finish_reason="stop")  # fmt: skip


def test_translate_query_appends_the_english_translation(synthetic: SyntheticIndex, fake_env: None) -> None:
    settings = make_settings("translate_query=true")
    info = info_for("Bis zu welcher Länge gibt es die AB-6,1?", synthetic, settings)
    chat = FakeChat("  Up to which length is the AB-6,1 available? ")
    translated = translate_for_search(info, chat, settings)  # type: ignore[arg-type]
    assert translated.question == info.question
    assert translated.search_text == info.search_text + "\nUp to which length is the AB-6,1 available?"
    assert translated.translation == "Up to which length is the AB-6,1 available?"
    assert chat.calls[0]["max_tokens"] == settings.retrieval.translate_max_tokens
    assert chat.calls[0]["messages"][-1]["content"] == info.question


def test_translate_query_skips_english_and_rejects_empty(synthetic: SyntheticIndex, fake_env: None) -> None:
    settings = make_settings("translate_query=true")
    chat = FakeChat("")
    english = info_for("Up to which length is the AB-6,1 available?", synthetic, settings)
    assert translate_for_search(english, chat, settings) is english  # type: ignore[arg-type]
    assert chat.calls == []
    german = info_for("Bis zu welcher Länge gibt es die AB-6,1?", synthetic, settings)
    with pytest.raises(SearchError, match="empty"):
        translate_for_search(german, chat, settings)  # type: ignore[arg-type]


def test_question_codes_become_code_tokens(synthetic: SyntheticIndex) -> None:
    # The question's codes become code tokens, so a code in any spelling matches through BM25.
    tokens = synthetic.index.tokenize("ab-6_1 length", extra_keys=["AB6.1"])
    assert "code:ab6.1" in tokens
    assert re.search(r"length", " ".join(tokens))


# --------------------------------------------------------------------------- codes that name no product


@dataclass
class _CodePage:
    full_text: str


class _CodeIndex:
    """The two parts of an index the unknown-code lookup reads: pages and registry keys. Invented codes."""

    def __init__(self, texts: Sequence[str], product_keys: frozenset[str]) -> None:
        self.pages = [_CodePage(text) for text in texts]
        self.product_keys = product_keys


def test_present_code_keys_cover_every_page_and_are_built_once() -> None:
    index = _CodeIndex(["Montage mit ZQ 12", "Sheet\nZubehör WV-3,5×20n"], frozenset({"QZ7.5"}))
    keys = present_code_keys(index)  # type: ignore[arg-type]
    assert {"ZQ12", "WV3.5", "WV3.5X20N", "WV3.5X20"} <= keys
    assert "QZ7.5" not in keys  # registry keys are checked by the question reader, not here
    assert present_code_keys(index) is keys  # type: ignore[arg-type]


def test_unknown_product_codes_use_registry_and_pages() -> None:
    index = _CodeIndex(["Montage mit ZQ 12"], frozenset({"QZ7.5"}))
    question = "Passt QZ-7,5, ZQ-12 oder XK-40?"
    assert [t.surface for t in unknown_product_codes(question, index, limit=3)] == ["XK-40"]  # type: ignore[arg-type]
    assert unknown_product_codes(question, index, limit=0) == []  # type: ignore[arg-type]


def test_size_letter_across_space_setting_reaches_the_question_reader(synthetic: SyntheticIndex, settings: Settings) -> None:
    question = "Lunghezza di AB-6,1×300 e AB-6,1×35?"
    old = info_for(question, synthetic, settings.with_overrides("retrieval.size_letter_across_space=true"))
    assert [(p.variant, p.surface) for p in old.products] == [("300E", "AB-6,1×300 e"), ("35", "AB-6,1×35")]
    off = info_for(question, synthetic, settings.with_overrides("retrieval.size_letter_across_space=false"))
    assert [(p.key, p.variant, p.surface) for p in off.products] == [("AB6.1", "300", "AB-6,1×300"), ("AB6.1", "35", "AB-6,1×35")]


def test_registered_sizes_are_built_once_per_index(synthetic: SyntheticIndex) -> None:
    from sfs_assistant.retrieval.search import registered_sizes

    pairs = registered_sizes(synthetic.index)
    assert {("AB6.1", "300"), ("AB6.1", "35")} <= pairs
    assert ("ZETAFIX", "300") in pairs  # an alias key gets the sizes of its product
    assert registered_sizes(synthetic.index) is pairs
