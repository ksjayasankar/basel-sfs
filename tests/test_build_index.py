"""Index build (PRD 7.5, 7.6) on synthetic parsed files, labels and transcriptions, with a fake model server."""

from __future__ import annotations

import hashlib
import json
import sqlite3
from collections import Counter
from collections.abc import Sequence
from pathlib import Path

import numpy as np
import pytest

from sfs_assistant.config import Settings, load_settings
from sfs_assistant.ingest import label as label_step
from sfs_assistant.ingest import parse as parse_step
from sfs_assistant.ingest import vision as vision_step
from sfs_assistant.ingest.build_index import (
    IngestError,
    PageText,
    identity_line,
    load_documents,
    merge_page_text,
    readable_doc_type,
    run_ingest,
)
from sfs_assistant.store import DB_FILE, IMAGE_VECS_FILE, Index

SOURCES_YAML = """
doc_types: [product_sheet, bulletin, other]
rules:
  - {id: sheets, pattern: "Sheets", doc_type: product_sheet, priority: 100, parse_profile: tables}
  - {id: bulletins, pattern: "Bulletins", doc_type: bulletin, priority: 50, parse_profile: fast}
registry:
  filename_patterns:
    product_sheet: ['^(?P<code>[A-Za-z][^ _]*)_Sheet_']
systems:
  - {name: zetafix, kind: system}
"""

RANGE = """## Product Range

| Product code | L mm | PU | Material no. |
|---|---|---|---|
| AB-6,1×35 | 35 | 1000 | 2154925 |
| AB-6,1×50 | 50 |  | 2154926 |
| AB-6,1×300 | 300 |  | 2156413 |
"""


class FakeModelClient:
    """Deterministic unit vectors from the text hash; counts what it embeds."""

    base_url = "http://fake-model-server.invalid"

    def __init__(self, dim: int, fail: bool = False) -> None:
        self.dim = dim
        self.fail = fail
        self.embedded: list[str] = []

    def embed_texts(self, texts: Sequence[str], kind: str) -> np.ndarray:
        assert kind == "document"
        if self.fail:
            raise RuntimeError("model server down")
        self.embedded.extend(texts)
        return np.stack([fake_vector(t, self.dim) for t in texts])


def fake_vector(text: str, dim: int) -> np.ndarray:
    seed = int(hashlib.sha256(text.encode()).hexdigest()[:8], 16)
    vec = np.random.default_rng(seed).standard_normal(dim).astype(np.float32)
    return vec / np.linalg.norm(vec)


def write_json(path: Path, data: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")


def page(number: int, text: str | None, *, kept: bool = True, language: str | None = "en",
         image_sha: str | None = None, garbled: bool = False) -> parse_step.ParsedPage:  # fmt: skip
    n_chars = parse_step.content_chars(text or "")
    return parse_step.ParsedPage(
        page=number, kept=kept, language=language, n_chars=n_chars, text=text if kept else None,
        image=f"page_images/x/p{number:04d}.jpg" if image_sha else None, image_sha256=image_sha,
        drop_reason=None if kept else "language", garbled=garbled,
    )  # fmt: skip


def add_file(work: Path, sha: str, rel_path: str, hint: str, pages: list[parse_step.ParsedPage],
             vision_always: bool = False) -> dict:  # fmt: skip
    parsed = parse_step.ParsedFile(
        sha256=sha, rel_path=rel_path, file_name=Path(rel_path).name, file_type="pdf", folder=rel_path.split("/")[0],
        rule_id=hint, doc_type_hint=hint, priority=100 if hint == "product_sheet" else 50, parse_profile="fast",
        page_count=len(pages), parser=parse_step.ParserInfo(library="test", version="0", profile="fast", seconds=0.0),
        pages=pages, vision_always=vision_always,
    )  # fmt: skip
    write_json(work / "parsed" / f"{sha}.json", parsed.model_dump(mode="json"))
    return {"rel_path": rel_path, "sha256": sha, "file_type": "pdf", "folder": parsed.folder, "rule_id": hint,
            "status": "parsed"}  # fmt: skip


def add_label(work: Path, sha: str, rel_path: str, **fields: object) -> None:
    label = {"title": "", "doc_type": "other", "products": [], "version": None, "doc_date": None,
             "languages": ["en"], "summary": "A document."} | fields  # fmt: skip
    record = label_step.LabelRecord(
        sha256=sha, rel_path=rel_path, model="m", prompt_version="p", input_hash="h", provisional=False,
        label=label_step.DocLabel.model_validate(label), checks=label_step.LabelChecks(), latency_s=0.0,
    )  # fmt: skip
    write_json(work / "labels" / f"{sha}.json", record.model_dump(mode="json"))


def add_vision(work: Path, image_sha: str, source_sha: str, page_number: int, text: str) -> None:
    record = vision_step.VisionRecord(
        image_sha256=image_sha, source_sha256=source_sha, rel_path="x", page=page_number, model="m",
        prompt_version="p", text=text, truncated=False, latency_s=0.0, prompt_tokens=0, completion_tokens=0,
    )  # fmt: skip
    write_json(work / "vision" / f"{image_sha}.json", record.model_dump(mode="json"))


@pytest.fixture
def setup(isolated_config: Path) -> tuple[Settings, Path]:
    (isolated_config / "sources.yaml").write_text(SOURCES_YAML, encoding="utf-8")
    (isolated_config / "aliases.yaml").write_text("aliases:\n  - {alias: \"Brandfast 61\", product: \"AB-6,1\"}\n", encoding="utf-8")
    settings = load_settings()
    work = Path(settings.paths.work)
    manifest = [
        add_file(work, "s1", "Sheets/AB-6.1_Sheet_EN_V3.pdf", "product_sheet", [
            page(1, "## AB-6,1\nSelf-drilling fastener for steel decks and purlins. Combine with zetafix®.", image_sha="img1"),
            page(2, RANGE),
            page(3, "AB", image_sha="img3"),
        ]),
        add_file(work, "b1", "Bulletins/Bulletin_2020.pdf", "bulletin", [
            page(1, "Neue Länge für die AB 6.1 Schraube.\nBestellnummer 2156413.\nBrandfast 61 bleibt.", language="de"),
            page(2, "Scan", image_sha="img5"),
            page(3, None, kept=False, language="pl"),
        ]),
        add_file(work, "u1", "Bulletins/Unlabelled.pdf", "bulletin", [page(1, "Quelle longueur pour l'écrou?", language="fr")]),
    ]  # fmt: skip
    write_json(work / "manifest.json", manifest)
    add_label(work, "s1", "Sheets/AB-6.1_Sheet_EN_V3.pdf", title="Product Sheet AB-6,1", doc_type="product_sheet",
              products=["AB-6,1"], version="V3.01", doc_date="2025-01-01")  # fmt: skip
    add_label(work, "b1", "Bulletins/Bulletin_2020.pdf", title="Bulletin 2020", doc_type="bulletin", doc_date="2020-05")
    add_vision(work, "img1", "s1", 1, "## AB-6,1\n| Code | No. |\n|---|---|\n| AB-6,1×999 | 7777777 |")
    add_vision(work, "img3", "s1", 3, "## Drawing\nDrawing:\n- Ø 6.1\n- L\n- AB-6,1 head detail")
    add_vision(work, "img5", "b1", 2, "Dokumentacja techniczna produktu. Instrukcja montażu łącznika w dachu płaskim. "
               "Przed rozpoczęciem prac należy sprawdzić podłoże oraz grubość izolacji termicznej. "
               "Łączniki należy montować zgodnie z zaleceniami producenta i obowiązującymi przepisami budowlanymi.")
    return settings, work


def build(settings: Settings, client: FakeModelClient, out: Path) -> object:
    return run_ingest(Path("unused-raw"), out, settings, skip_parse=True, client_factory=lambda: client)  # type: ignore[arg-type,return-value]


# --------------------------------------------------------------------------- pure helpers


def test_identity_line_with_product() -> None:
    line = identity_line(products=["BS-6,1"], title="Product Sheet BS-6,1", doc_type="product_sheet", version="V3.01",
                         doc_date="2025-01-01", language="en", page=2, page_count=5, doc_type_labels={})  # fmt: skip
    assert line == "[Product: BS-6,1] [Type: Product Sheet] [Version: V3.01] [Date: 2025] [Language: EN] [Page 2 of 5]"


def test_identity_line_with_title_and_nulls() -> None:
    line = identity_line(products=["A", "B"], title="Overview", doc_type="eta", version=None, doc_date=None,
                         language="de", page=1, page_count=40, doc_type_labels={"eta": "ETA"})  # fmt: skip
    assert line == "[Title: Overview] [Type: ETA] [Language: DE] [Page 1 of 40]"
    no_product = identity_line(products=[], title="Note", doc_type="other", version="V1", doc_date="2020-05",
                               language="", page=3, page_count=3, doc_type_labels={})  # fmt: skip
    assert no_product == "[Title: Note] [Type: Other] [Version: V1] [Date: 2020] [Page 3 of 3]"


def test_readable_doc_type() -> None:
    assert readable_doc_type("product_sheet", {}) == "Product Sheet"
    assert readable_doc_type("fm_certificate", {"fm_certificate": "FM Certificate"}) == "FM Certificate"


def test_merge_page_text() -> None:
    long_native = "n" * 100
    # Usable native text stays; the transcription is kept aside, never blended in.
    assert merge_page_text(long_native, 100, False, "## Table", 60) == PageText(long_native, None, "## Table", "native")
    assert merge_page_text(long_native, 100, False, None, 60) == PageText(long_native, None, None, "native")
    # Garbled or low native text: the transcription is the page text, the native text kept aside.
    assert merge_page_text(long_native, 100, True, "## Table", 60) == PageText("## Table", long_native, None, "vision")
    assert merge_page_text("x", 1, False, "## Table", 60) == PageText("## Table", "x", None, "vision")
    # An empty transcription is no transcription.
    assert merge_page_text("x", 1, False, "   ", 60) == PageText("x", None, None, "native")
    assert merge_page_text("native", 6, False, None, 60) == PageText("native", None, None, "native")


TABLE_NATIVE = "| Code | No. |\n|---|---|\n| AB-6,1×35 | 2154925 |\n| AB-6,1×50 | 2154926 |\nNative table text of the page."


def test_load_documents_chooses_one_text_per_page(setup: tuple[Settings, Path]) -> None:
    settings, work = setup
    manifest = json.loads((work / "manifest.json").read_text(encoding="utf-8"))
    manifest.append(add_file(work, "v1", "Sheets/Overview_Sheet_EN.pdf", "product_sheet", [
        page(1, TABLE_NATIVE, image_sha="v-native"),                     # usable native, vision_always file
        page(2, TABLE_NATIVE, image_sha="v-garbled", garbled=True),      # garbled native
        page(3, "Fig. 2", image_sha="v-low"),                            # low native text
        page(4, "", image_sha="v-empty"),                                # no native text, empty transcription
        page(5, "", image_sha="v-missing"),                              # no native text, no transcription yet
    ], vision_always=True))  # fmt: skip
    (work / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    invented = "| Code | No. |\n|---|---|\n| AB-6,1×40 | 1234567 |\nA transcription with invented rows."
    for image in ("v-native", "v-garbled", "v-low"):
        add_vision(work, image, "v1", 1, invented)
    add_vision(work, "v-empty", "v1", 4, "  ")

    stats: Counter[str] = Counter()
    not_used: Counter[str] = Counter()
    docs = {d.sha256: d for d in load_documents(work, settings, stats, not_used)}
    pages = {p.page: p for p in docs["v1"].pages}
    assert (pages[1].text, pages[1].text_source, pages[1].text_native, pages[1].text_vision) == (
        TABLE_NATIVE, "native", None, invented)
    assert (pages[2].text, pages[2].text_source, pages[2].text_native) == (invented, "vision", TABLE_NATIVE)
    assert (pages[3].text, pages[3].text_source, pages[3].text_native) == (invented, "vision", "Fig. 2")
    assert 4 not in pages and 5 not in pages  # nothing to index
    # s1 page 1 also has a transcription that its usable native text wins over.
    assert not_used == Counter({"Overview_Sheet_EN.pdf": 1, "AB-6.1_Sheet_EN_V3.pdf": 1})
    assert stats["vision_not_used"] == 2
    assert stats["vision_empty_no_native"] == 1
    assert stats["awaiting_vision"] == 1
    assert stats["text_source_vision"] == 3  # v1 pages 2 and 3 and s1 page 3; the dropped Polish scan does not count


# --------------------------------------------------------------------------- full build


def test_full_build_and_round_trip(setup: tuple[Settings, Path], tmp_path: Path) -> None:
    settings, work = setup
    out = tmp_path / "index"
    client = FakeModelClient(settings.models.embedding_dim)
    report = build(settings, client, out)
    index = Index.open(out, settings)

    # Rows align with vectors and with the database.
    assert len(index.pages) == index.text_vecs.shape[0] == 5
    for row, p in enumerate(index.pages):
        assert p.row == row
        assert np.allclose(index.text_vecs[row], fake_vector(p.full_text, settings.models.embedding_dim))
    assert index.image_vecs is None
    assert not (out / IMAGE_VECS_FILE).exists()

    docs = {d.sha256: d for d in index.docs.values()}
    sheet, bulletin, unlabelled = docs["s1"], docs["b1"], docs["u1"]
    sheet_rows = index.rows_for_doc(sheet.doc_id)
    assert [index.pages[r].page for r in sheet_rows] == [1, 2, 3]

    # Identity lines.
    assert index.pages[sheet_rows[1]].identity == (
        "[Product: AB-6,1] [Type: Product Sheet] [Version: V3.01] [Date: 2025] [Language: EN] [Page 2 of 3]"
    )
    bulletin_rows = index.rows_for_doc(bulletin.doc_id)
    assert index.pages[bulletin_rows[0]].identity == "[Title: Bulletin 2020] [Type: Bulletin] [Date: 2020] [Language: DE] [Page 1 of 3]"
    assert unlabelled.label_provisional and unlabelled.title == "Unlabelled"

    # Vision merge: the transcription replaces a near-empty page; the Polish transcription is dropped.
    p3 = index.pages[sheet_rows[2]]
    assert p3.text_source == "vision" and p3.text_native == "AB" and p3.text.startswith("## Drawing")
    assert [index.pages[r].page for r in bulletin_rows] == [1]
    # Usable native text wins over a transcription, which is stored aside for checking.
    p1 = index.pages[sheet_rows[0]]
    assert p1.text_source == "native" and p1.text.startswith("## AB-6,1\nSelf-drilling") and p1.text_native is None
    with sqlite3.connect(out / DB_FILE) as conn:
        stored = conn.execute("SELECT text FROM page_vision WHERE row = ?", (sheet_rows[0],)).fetchone()[0]
    assert stored.startswith("## AB-6,1\n| Code")
    assert "7777777" not in index.article_numbers  # the invented row of the transcription is not read
    assert report.vision_not_used == {"AB-6.1_Sheet_EN_V3.pdf": 1}

    # Registry lookups.
    product = index.product("AB 6.1")
    assert (product.key, product.display, product.source) == ("AB6.1", "AB-6,1", "filename")
    assert index.product("Brandfast 61").key == "AB6.1"
    assert {"AB6.1", "BRANDFAST61", "ZETAFIX"} <= index.product_keys
    product_rows = set(index.rows_for_product("AB-6,1").tolist())
    assert set(sheet_rows) <= product_rows and bulletin_rows[0] in product_rows
    assert index.rows_for_product("unknown").size == 0
    number_rows = index.rows_for_number("2156413").tolist()
    assert number_rows == sorted([sheet_rows[1], bulletin_rows[0]])
    info = index.number_info("2156413")
    assert [(i.product_key, i.variant, i.display, i.row) for i in info] == [("AB6.1", "300", "AB-6,1×300", sheet_rows[1])]
    assert "2156413" in index.article_numbers
    assert sheet.products == ("AB6.1",)

    # BM25 finds the code in three spellings, through the normalised code token.
    for spelling in ("AB-6,1", "ab 6.1", "AB-6_1"):
        hits = index.bm25_search(index.tokenize(f"Länge {spelling}"), k=3)
        assert hits and {row for row, _ in hits} & product_rows
        assert "code:ab6.1" in index.tokenize(spelling)
    hits = index.bm25_search(index.tokenize("2156413"), k=10)
    assert {row for row, _ in hits} == set(number_rows)
    assert index.bm25_search([], k=5) == [] and index.bm25_search(["zzzz"], k=5) == []

    assert index.meta["counts"]["pages"] == 5
    assert report.documents == 3 and report.pages == 5
    assert (work / "registry_report.json").is_file()


def test_failed_build_keeps_the_old_index(setup: tuple[Settings, Path], tmp_path: Path) -> None:
    settings, work = setup
    out = tmp_path / "index"
    build(settings, FakeModelClient(settings.models.embedding_dim), out)
    before = {p.name: p.read_bytes() for p in out.iterdir() if p.is_file()}

    add_label(work, "b1", "Bulletins/Bulletin_2020.pdf", title="Bulletin 2021", doc_type="bulletin")  # forces new vectors
    with pytest.raises(RuntimeError, match="model server down"):
        build(settings, FakeModelClient(settings.models.embedding_dim, fail=True), out)
    after = {p.name: p.read_bytes() for p in out.iterdir() if p.is_file()}
    assert before == after
    assert not [p for p in tmp_path.iterdir() if p.name.startswith(".index.")]
    Index.open(out, settings)


def test_embedding_cache_reuse(setup: tuple[Settings, Path], tmp_path: Path) -> None:
    settings, work = setup
    dim = settings.models.embedding_dim
    first = FakeModelClient(dim)
    build(settings, first, tmp_path / "index")
    assert len(first.embedded) == 5

    second = FakeModelClient(dim)
    report = build(settings, second, tmp_path / "index")
    assert second.embedded == [] and report.embedding == {"cached": 5, "embedded": 0}  # type: ignore[attr-defined]

    # A label change touches only that document's identity lines.
    add_label(work, "s1", "Sheets/AB-6.1_Sheet_EN_V3.pdf", title="Product Sheet AB-6,1", doc_type="product_sheet",
              products=["AB-6,1"], version="V3.02", doc_date="2025-01-01")  # fmt: skip
    third = FakeModelClient(dim)
    build(settings, third, tmp_path / "index")
    assert len(third.embedded) == 3 and all("[Version: V3.02]" in text for text in third.embedded)


def test_image_vectors_flag_names_its_milestone(setup: tuple[Settings, Path], tmp_path: Path) -> None:
    settings, _ = setup
    with pytest.raises(IngestError, match="M9"):
        build(settings.with_overrides("use_image_vectors=true"), FakeModelClient(settings.models.embedding_dim), tmp_path / "i")


def test_refuses_to_replace_a_foreign_directory(setup: tuple[Settings, Path], tmp_path: Path) -> None:
    settings, _ = setup
    out = tmp_path / "notes"
    out.mkdir()
    (out / "keep.txt").write_text("mine")
    with pytest.raises(IngestError, match="refusing"):
        build(settings, FakeModelClient(settings.models.embedding_dim), out)
    assert (out / "keep.txt").read_text() == "mine"


def test_nothing_parsed_is_a_clear_error(isolated_config: Path, tmp_path: Path) -> None:
    settings = load_settings()
    with pytest.raises(IngestError, match="Nothing parsed"):
        build(settings, FakeModelClient(settings.models.embedding_dim), tmp_path / "index")
