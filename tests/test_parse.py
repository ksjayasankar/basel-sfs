"""Tests for the page reader (src/sfs_assistant/ingest/parse.py, PRD 7.1).

Everything here builds its own fixtures. The tests at the end that need the SFS download are
skipped when data/raw is missing; they check structure only and contain no document text.
"""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from sfs_assistant.config import Settings, SourcesConfig, load_settings, load_sources
from sfs_assistant.ingest import parse
from sfs_assistant.ingest.parse import (
    ExtractJob,
    ExtractOptions,
    LanguageDetector,
    LanguageRule,
    blocks_of_words,
    choose_kept_copy,
    content_chars,
    is_empty_transcript,
    iter_parsed,
    judge_page,
    load_manifest,
    match_rule,
    parse_all,
    run_extract_job,
    save_page_image,
    table_markdown,
    xlsx_sheet_parts,
)

REPO = Path(__file__).resolve().parent.parent
RAW_DIR = REPO / "data" / "raw"
needs_data = pytest.mark.skipif(
    not RAW_DIR.is_dir() or not any(RAW_DIR.rglob("*.pdf")), reason="SFS dataset not present in data/raw"
)


@pytest.fixture
def settings() -> Settings:
    return load_settings(load_env_file=False)


def _with_ingest(settings: Settings, **changes: object) -> Settings:
    return settings.model_copy(update={"ingest": settings.ingest.model_copy(update=changes)})


# --------------------------------------------------------------------------- rules and duplicates


@pytest.mark.parametrize("prefix", ["", "SFS_HackApertus_Basel_2026/", "some/other/wrapper/"])
def test_rules_match_with_and_without_wrapper_folder(prefix: str) -> None:
    sources = load_sources()
    cases = {
        "Product Sheets/02 Fasteners/X-1.2_Product Sheet_EN_V3.01.pdf": ("product_sheets", "Product Sheets"),
        "Product Sheets/01 System & Product Overview/Overview.pdf": ("system_overview", "Product Sheets"),
        "DoPs/Fasteners/X-1,2_Declaration of Performance.pdf": ("dops", "DoPs"),
        "FR Infos/2016/a/b/001.transcript.txt": ("fr_info_transcripts", "FR Infos"),
        "FR Infos/2016/a/deck.pptx": ("fr_infos", "FR Infos"),
        "Warranties/10 Years/Fasteners/w.pdf": ("warranties", "Warranties"),
        "DISCLAIMER_READ_FIRST.txt": ("disclaimer", parse.TOP_LEVEL_FOLDER),
    }
    for path, (rule_id, folder) in cases.items():
        match = match_rule(sources, prefix + path)
        assert match is not None, path
        assert (match.rule.id, match.folder) == (rule_id, folder)
    assert match_rule(sources, prefix + "Unknown Folder/x.pdf") is None


def test_every_dataset_folder_has_a_rule() -> None:
    sources = load_sources()
    folders = [
        "Catalogues", "DoPs", "EPDs", "ETA", "FM CoC documents", "FR Images", "FR Infos",
        "Hardboard recommendations", "International contact sheet", "Operating instructions",
        "Partial safety factors Ym", "Product Sheets", "Roof Calculator FM calculations", "Warranties",
        "isoweld Pull-through Values",
    ]
    for folder in folders:
        assert match_rule(sources, f"{folder}/file.pdf") is not None, folder
    assert match_rule(sources, "DISCLAIMER_READ_FIRST.txt").rule.parse_profile == "skip"  # type: ignore[union-attr]


def test_registry_patterns_capture_codes() -> None:
    patterns = load_sources().registry.compiled()
    sheet = patterns["product_sheet"][0]
    dop = patterns["dop"][0]
    assert sheet.search("AB-1.2_Product Sheet_EN_V3.01.pdf").group("code") == "AB-1.2"  # type: ignore[union-attr]
    assert sheet.search("Brand Tube XY-20_Product Sheet_EN_V3.01.pdf").group("code") == "XY-20"  # type: ignore[union-attr]
    assert sheet.search("Overview_FR fastening systems_EN_V4.01.pdf") is None
    assert dop.search("AB-1,2_Declaration of Performance.pdf").group("code") == "AB-1,2"  # type: ignore[union-attr]
    assert dop.search("Brand 6-10_Declaration of Performance.pdf").group("code") == "Brand 6-10"  # type: ignore[union-attr]


def test_duplicate_selection_prefers_priority_then_path_order() -> None:
    assert choose_kept_copy([("b/x.pdf", 10), ("a/x.pdf", 10)]) == "a/x.pdf"
    assert choose_kept_copy([("a/x.pdf", 10), ("z/x.pdf", 90)]) == "z/x.pdf"
    assert choose_kept_copy([("c.pdf", 5), ("b.pdf", 5), ("a.pdf", 1)]) == "b.pdf"


# --------------------------------------------------------------------------- text helpers


def test_transcript_blocks_and_empty_transcripts() -> None:
    text = "\n".join(" ".join(f"w{line}_{i}" for i in range(30)) for line in range(30))  # 900 words, 30 lines
    blocks = blocks_of_words(text, 400)
    assert [len(block.split()) for block in blocks] == [390, 390, 120]
    assert all("\n" in block for block in blocks)  # cut at line ends
    long_line = " ".join(f"w{i}" for i in range(1000))
    assert [len(block.split()) for block in blocks_of_words(long_line, 400)] == [400, 400, 200]
    markers = ["[No spoken narration in this video.]"]
    assert is_empty_transcript("[No spoken narration in this video.]\n\n", markers)
    assert is_empty_transcript("  [no spoken narration in this video.]", markers)
    assert not is_empty_transcript("[No spoken narration in this video.]\nHello there", markers)


def test_content_chars_ignores_markdown_syntax() -> None:
    assert content_chars("| a | b |\n|---|---|\n| 1 |  |") == 3
    assert content_chars("## Title\n\n- item") == len("Title-item")


def _table(cells: list[tuple[int, int, int, int, str, bool]], rows: int, cols: int):  # type: ignore[no-untyped-def]
    from docling_core.types.doc import TableCell, TableData

    return TableData(
        num_rows=rows,
        num_cols=cols,
        table_cells=[
            TableCell(start_row_offset_idx=r0, end_row_offset_idx=r1, start_col_offset_idx=c0,
                      end_col_offset_idx=c1, row_span=r1 - r0, col_span=c1 - c0, text=text, column_header=header)
            for r0, r1, c0, c1, text, header in cells
        ],
    )


def test_merged_cells_are_not_filled_in() -> None:
    data = _table(
        [
            (0, 1, 0, 1, "Code", True), (0, 1, 1, 2, "PU", True), (0, 1, 2, 3, "No.", True),
            (1, 2, 0, 1, "A-1", False), (1, 4, 1, 2, "100", False), (1, 2, 2, 3, "11", False),
            (2, 3, 0, 1, "A-2", False), (2, 3, 2, 3, "12", False),
            (3, 4, 0, 1, "A-3", False), (3, 4, 2, 3, "13", False),
        ],
        rows=4,
        cols=3,
    )
    assert table_markdown(data).splitlines() == [
        "| Code | PU | No. |",
        "|---|---|---|",
        "| A-1 | 100 | 11 |",
        "| A-2 |  | 12 |",
        "| A-3 |  | 13 |",
    ]


def test_header_spanning_columns_labels_each_column() -> None:
    data = _table(
        [
            (0, 2, 0, 1, "Code", True), (0, 1, 1, 3, "Length", True),
            (1, 2, 1, 2, "min.", True), (1, 2, 2, 3, "max.", True),
            (2, 3, 0, 1, "A", False), (2, 3, 1, 2, "1", False), (2, 3, 2, 3, "2", False),
        ],
        rows=3,
        cols=3,
    )
    assert table_markdown(data).splitlines()[0] == "| Code | Length min. | Length max. |"


# --------------------------------------------------------------------------- XLSX


def _workbook(path: Path, rows: int) -> None:
    from openpyxl import Workbook

    book = Workbook()
    sheet = book.active
    sheet.title = "Values"
    sheet.append(["Type", "Name", "Thickness"])
    sheet.append(["", "", "(mm)"])
    for index in range(rows):
        # Every third row leaves the name empty; it must stay empty.
        sheet.append([f"T{index}", "" if index % 3 == 0 else f"N{index}", 1 + index / 10])
    other = book.create_sheet("Notes")
    other.append(["Remark"])
    other.append(["see sheet one"])
    book.save(path)


def test_xlsx_sheets_split_with_repeated_headers(tmp_path: Path, settings: Settings) -> None:
    path = tmp_path / "book.xlsx"
    _workbook(path, rows=130)
    options = ExtractOptions.from_settings(settings)
    assert options.xlsx_rows_per_page == 60
    pages, page_count, _ = parse.extract_xlsx(path, options)
    assert page_count == 2
    first_sheet = [page for page in pages if page.page == 1]
    assert [page.part for page in first_sheet] == [1, 2, 3]
    assert all(page.sheet == "Values" for page in first_sheet)
    body_rows = 0
    for page in first_sheet:
        lines = page.text.splitlines()
        assert lines[0] == "## Sheet: Values"
        table = [line for line in lines if line.startswith("|")]
        # Two header rows (name row plus the unit row) are flattened into one Markdown header line.
        assert table[0] == "| Type | Name | Thickness (mm) |"
        assert table[1] == "|---|---|---|"
        body_rows += len(table) - 2
        assert len(table) - 2 <= 60
    assert body_rows == 130
    text = "\n".join(page.text for page in first_sheet)
    assert "| T0 |  |" in text and "| T1 | N1 |" in text
    second = [page for page in pages if page.page == 2]
    assert len(second) == 1 and second[0].sheet == "Notes" and "## Sheet: Notes" in second[0].text


def test_xlsx_parts_close_at_row_budget() -> None:
    from docling_core.types.doc import TableItem

    data = _table([(0, 1, 0, 1, "H", True)] + [(r, r + 1, 0, 1, str(r), False) for r in range(1, 6)], rows=6, cols=1)
    table = TableItem(self_ref="#/tables/0", data=data)
    parts = xlsx_sheet_parts([table], "S", rows_per_page=2)
    assert len(parts) == 3
    assert all(part.splitlines()[0] == "## Sheet: S" and "| H |" in part for part in parts)


# --------------------------------------------------------------------------- language rule


RULE = LanguageRule(keep=("en", "de", "fr", "it"), min_chars=60, drop_min_confidence=0.9,
                    drop_min_letters=200, drop_min_letter_ratio=0.5, drop_languages=("pl", "nl"),
                    max_unreadable_ratio=0.02)


def test_short_page_is_kept_without_language() -> None:
    verdict = judge_page("Seite 3", ("pl", 1.0), RULE)
    assert verdict.kept and verdict.language is None and not verdict.reliable


def test_numeric_table_page_is_kept() -> None:
    rows = "\n".join(f"| X-{i} | {i * 10} | {1000 + i} | {2154900 + i} |" for i in range(40))
    verdict = judge_page("| Code | L | PU | No. |\n|---|---|---|---|\n" + rows, ("pl", 0.95), RULE)
    assert verdict.kept


def test_confident_other_language_page_is_dropped_and_unsure_page_kept() -> None:
    text = "Deklaracja właściwości użytkowych zgodnie z rozporządzeniem. " * 10
    assert not judge_page(text, ("pl", 0.99), RULE).kept
    assert judge_page(text, ("pl", 0.6), RULE).kept
    assert judge_page(text, ("de", 0.6), RULE).language == "de"


def test_unlikely_language_and_garbled_pages_are_kept() -> None:
    text = "Combination table fastener length sleeve length calculation step one two. " * 10
    assert judge_page(text, ("st", 0.99), RULE).kept  # not a language this rule may drop
    garbled = text + "\ufffd" * 40
    verdict = judge_page(garbled, ("nl", 0.99), RULE)
    assert verdict.kept and verdict.garbled and verdict.language is None


def test_detector_recognises_languages_outside_the_kept_list() -> None:
    detector = LanguageDetector()
    polish = "Deklaracja właściwości użytkowych została sporządzona zgodnie z rozporządzeniem Parlamentu Europejskiego."
    english = "The performance of the product is in conformity with the declared performance in this document."
    (pl_code, pl_conf), (en_code, _) = detector.detect([polish, english])
    assert pl_code == "pl" and pl_conf > 0.5
    assert en_code == "en"


# --------------------------------------------------------------------------- images


def test_page_image_longest_side_is_capped(tmp_path: Path) -> None:
    from PIL import Image

    target = tmp_path / "p0001.jpg"
    digest = save_page_image(Image.new("RGB", (1190, 1684), "white"), target, max_side=1600, quality=80)
    with Image.open(target) as image:
        assert max(image.size) == 1600 and image.format == "JPEG"
    assert len(digest) == 64
    save_page_image(Image.new("RGB", (800, 600), "white"), target, max_side=1600, quality=80)
    with Image.open(target) as image:
        assert image.size == (800, 600)


# --------------------------------------------------------------------------- whole run on a tiny dataset


def _tiny_dataset(raw: Path) -> None:
    folder = raw / "Wrapper" / "Talks"
    folder.mkdir(parents=True)
    words = " ".join(f"word{i}" for i in range(50))
    (folder / "a.transcript.txt").write_text(f"{words}\n{words}\n", encoding="utf-8")
    (folder / "copy").mkdir()
    (folder / "copy" / "a.transcript.txt").write_text(f"{words}\n{words}\n", encoding="utf-8")
    (folder / "empty.transcript.txt").write_text("[No spoken narration in this video.]\n", encoding="utf-8")
    (folder / "a.transcript.srt").write_text("1\n00:00 --> 00:01\nhello\n", encoding="utf-8")
    (raw / "Wrapper" / "Photos").mkdir()
    (raw / "Wrapper" / "Photos" / "x.jpg").write_bytes(b"not really a jpeg")


def _tiny_sources() -> SourcesConfig:
    return SourcesConfig.model_validate(
        {
            "doc_types": ["transcript", "other"],
            "rules": [
                {"id": "talks", "pattern": "Talks", "doc_type": "transcript", "priority": 5, "parse_profile": "fast"},
            ],
        }
    )


def test_parse_all_outputs_duplicates_skips_and_cache(tmp_path: Path, settings: Settings) -> None:
    raw, work = tmp_path / "raw", tmp_path / "work"
    _tiny_dataset(raw)
    sources = _tiny_sources()
    small_blocks = _with_ingest(settings, transcript_words_per_block=40)

    report = parse_all(raw, work, small_blocks, sources=sources, workers=1)
    manifest = {entry.rel_path: entry for entry in load_manifest(work)}
    assert manifest["Wrapper/Talks/a.transcript.txt"].status == "parsed"
    assert manifest["Wrapper/Talks/a.transcript.txt"].folder == "Talks"
    assert manifest["Wrapper/Talks/copy/a.transcript.txt"].status == "duplicate"
    assert manifest["Wrapper/Talks/copy/a.transcript.txt"].duplicate_of == "Wrapper/Talks/a.transcript.txt"
    assert manifest["Wrapper/Talks/empty.transcript.txt"].status == "skipped"
    assert manifest["Wrapper/Talks/a.transcript.srt"].status == "skipped"
    assert manifest["Wrapper/Photos/x.jpg"].status == "skipped"  # no rule
    parsed = list(iter_parsed(work))
    assert len(parsed) == 1
    assert parsed[0].duplicate_paths == ["Wrapper/Talks/copy/a.transcript.txt"]
    assert [page.page for page in parsed[0].pages] == [1, 2, 3]  # 100 words in blocks of 40, cut at lines
    assert report.folders["Talks"].duplicates == 1 and report.folders["Talks"].skipped == 2
    assert json.loads((work / "parse_report.json").read_text())["totals"]["files"] == 5

    # A rerun with the same settings reuses the cached result.
    parsed_path = work / "parsed" / f"{parsed[0].sha256}.json"
    before = parsed_path.stat().st_mtime_ns
    os.utime(parsed_path, ns=(before, before))
    parse_all(raw, work, small_blocks, sources=sources, workers=1)
    assert parsed_path.stat().st_mtime_ns == before

    # A changed relevant setting invalidates it.
    parse_all(raw, work, _with_ingest(settings, transcript_words_per_block=400), sources=sources, workers=1)
    assert parsed_path.stat().st_mtime_ns != before
    assert [page.page for page in next(iter_parsed(work)).pages] == [1]


def test_failed_file_is_recorded_and_run_continues(tmp_path: Path, settings: Settings) -> None:
    job = ExtractJob(abs_path=str(tmp_path / "missing.pdf"), rel_path="missing.pdf", sha256="0" * 64,
                     file_type="pdf", profile="fast", work_dir=str(tmp_path), fingerprint="x",
                     options=ExtractOptions.from_settings(settings))
    outcome = run_extract_job(job)
    assert outcome.extraction is None and outcome.error


# --------------------------------------------------------------------------- with the SFS download


def _one_product_sheet() -> Path:
    found = sorted(RAW_DIR.rglob("BS-6.1_Product Sheet_EN_V3.01.pdf"))
    if not found:
        pytest.skip("product sheet not found in data/raw")
    return found[0]


@needs_data
def test_product_sheet_page_count_and_numbering(tmp_path: Path, settings: Settings) -> None:
    path = _one_product_sheet()
    job = ExtractJob(abs_path=str(path), rel_path=path.name, sha256="f" * 64, file_type="pdf", profile="fast",
                     work_dir=str(tmp_path), fingerprint="x", options=ExtractOptions.from_settings(settings))
    outcome = run_extract_job(job)
    assert outcome.error is None and outcome.extraction is not None
    extraction = outcome.extraction
    assert extraction.page_count == 5
    assert [page.page for page in extraction.pages] == [1, 2, 3, 4, 5]
    for page in extraction.pages:
        assert page.image is not None
        assert (tmp_path / page.image).is_file()
        assert page.image.endswith(f"p{page.page:04d}.jpg")
