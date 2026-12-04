"""Tests for PRD 7.3 (Apertus labels each document), with a fake client in place of the gateway."""

from __future__ import annotations

import json
import threading
import typing
from pathlib import Path
from typing import Any

import pytest
from pydantic import BaseModel, ValidationError

from sfs_assistant.config import Settings, SourcesConfig, load_settings
from sfs_assistant.ingest import label as label_module
from sfs_assistant.ingest.label import (
    build_label_input,
    check_date,
    check_products,
    check_version,
    label_messages,
    label_schema,
    load_label,
    run_labels,
)
from sfs_assistant.ingest.vision import VisionRecord, iter_parsed_files, vision_path, write_json_atomic
from sfs_assistant.llm import GatewayError, LLMResult
from tests.test_vision import add_parsed

DOC_TYPES = ["product_sheet", "system_overview", "eta", "fr_info", "other"]


@pytest.fixture
def settings(fake_env: None) -> Settings:
    return load_settings()


@pytest.fixture
def sources() -> SourcesConfig:
    return SourcesConfig(doc_types=DOC_TYPES, vision_always=["*overview*.pdf"])


def page(number: int, text: str, *, kept: bool = True, language: str | None = "en", image_sha: str | None = None) -> dict[str, Any]:
    return {
        "page": number,
        "part": 1,
        "kept": kept,
        "language": language,
        "n_chars": len(text),
        "text": text,
        "image": f"page_images/doc/p{number:04d}.jpg" if image_sha else None,
        "image_sha256": image_sha,
    }


def write_parsed(
    work: Path, sha: str, rel_path: str, pages: list[dict[str, Any]], *, hint: str = "product_sheet"
) -> None:
    add_parsed(work, {"sha256": sha, "rel_path": rel_path, "folder": "Product Sheets", "doc_type_hint": hint, "pages": pages})


def write_vision(work: Path, image_sha: str, text: str) -> None:
    record = VisionRecord(
        image_sha256=image_sha,
        source_sha256="s",
        rel_path="r",
        page=1,
        model="m",
        prompt_version="p",
        text=text,
        truncated=False,
        latency_s=1.0,
        prompt_tokens=1,
        completion_tokens=1,
    )
    write_json_atomic(vision_path(work, image_sha), record.model_dump(mode="json"))


def only_file(work: Path) -> Any:
    files = list(iter_parsed_files(work))
    assert len(files) == 1
    return files[0]


class FakeClient:
    """Returns a fixed label (or a function of the user message) for each chat_json call."""

    def __init__(self, reply: Any) -> None:
        self.reply = reply
        self.calls: list[dict[str, Any]] = []
        self._lock = threading.Lock()

    def chat_json(
        self, messages: list[dict[str, Any]], *, schema: type[BaseModel], max_tokens: int, model: str | None = None, **kwargs: Any
    ) -> tuple[BaseModel, LLMResult]:
        with self._lock:
            self.calls.append({"messages": messages, "schema": schema, "max_tokens": max_tokens, "model": model, **kwargs})
        payload = self.reply(messages[1]["content"]) if callable(self.reply) else self.reply
        if isinstance(payload, Exception):
            raise payload
        result = LLMResult(
            text=json.dumps(payload), latency_s=0.3, prompt_tokens=800, completion_tokens=90, model=model or "m", attempts=1, finish_reason="stop"
        )
        return schema.model_validate(payload), result


def reply(**overrides: Any) -> dict[str, Any]:
    payload = {
        "title": "Product Sheet BS-6,1",
        "doc_type": "product_sheet",
        "products": ["BS-6,1"],
        "version": "V3.01",
        "doc_date": None,
        "languages": ["en"],
        "summary": "Product sheet for a fastener.",
    }
    payload.update(overrides)
    return payload


SHEET = "Root/Product Sheets/02 Fasteners/BS-6.1_Product Sheet_EN_V3.01.pdf"


# --------------------------------------------------------------------------- input building


def test_input_uses_first_and_start_of_second_kept_page(tmp_path: Path, settings: Settings, sources: SourcesConfig) -> None:
    limit = settings.ingest.label_second_page_chars
    write_parsed(
        tmp_path,
        "a" * 64,
        SHEET,
        [
            page(1, "dropped page in another language", kept=False, language="pl"),
            page(2, "First kept page text"),
            page(3, "S" * (limit + 500), language="de"),
            page(4, "fourth page, never sent"),
        ],
    )
    item = build_label_input(only_file(tmp_path), tmp_path, settings, sources)

    assert item.first_page == "First kept page text"
    assert item.second_page == "S" * limit
    assert item.parser_languages == ["en", "de"]  # most frequent first, dropped page ignored
    assert item.provisional is False
    user = label_messages(item, DOC_TYPES)[1]["content"]
    # The download folder (first path component) is not shown: it is not part of the document.
    assert item.path == SHEET.split("/", 1)[1]
    assert f"File path: {item.path}" in user and "Root/" not in user
    assert "First kept page text" in user and "fourth page" not in user
    assert "Folder default doc_type: product_sheet" in user


def test_transcription_is_preferred_and_missing_one_makes_label_provisional(
    tmp_path: Path, settings: Settings, sources: SourcesConfig
) -> None:
    write_parsed(tmp_path, "a" * 64, "Root/ETA/eta.pdf", [page(1, "", image_sha="cover"), page(2, "Native text of page two long enough to keep " * 3)], hint="eta")
    item = build_label_input(only_file(tmp_path), tmp_path, settings, sources)
    assert item.provisional is True  # the first page needs vision and has no transcription yet
    assert item.first_page == ""

    write_vision(tmp_path, "cover", "# European Technical Assessment")
    item = build_label_input(only_file(tmp_path), tmp_path, settings, sources)
    assert item.provisional is False
    assert item.first_page == "# European Technical Assessment"


def test_garbled_text_is_never_sent_and_waits_for_vision(tmp_path: Path, settings: Settings, sources: SourcesConfig) -> None:
    garbled = {**page(1, "\x02\x05 unreadable glyph soup " * 5, image_sha="g1"), "garbled": True}
    write_parsed(tmp_path, "a" * 64, "Root/Catalogues/old.pdf", [garbled], hint="product_sheet")
    item = build_label_input(only_file(tmp_path), tmp_path, settings, sources)
    assert (item.first_page, item.provisional) == ("", True)
    write_vision(tmp_path, "g1", "# Catalogue 2017")
    assert build_label_input(only_file(tmp_path), tmp_path, settings, sources).first_page == "# Catalogue 2017"


def test_vision_always_page_uses_transcription_over_native_text(tmp_path: Path, settings: Settings, sources: SourcesConfig) -> None:
    rel = "Root/Product Sheets/01 Overview/System Overview_EN_V4.01.pdf"
    write_parsed(tmp_path, "a" * 64, rel, [page(1, "native row labels without columns " * 5, image_sha="grid")], hint="system_overview")
    assert build_label_input(only_file(tmp_path), tmp_path, settings, sources).provisional is True
    write_vision(tmp_path, "grid", "| Substrate | A | B |\n|---|---|---|\n| Steel | ● | |")
    item = build_label_input(only_file(tmp_path), tmp_path, settings, sources)
    assert item.first_page.startswith("| Substrate |")


# --------------------------------------------------------------------------- schema


def test_doc_type_enum_is_built_from_sources() -> None:
    schema = label_schema(DOC_TYPES)
    json_schema = schema.model_json_schema()
    assert json_schema["properties"]["doc_type"]["enum"] == DOC_TYPES
    assert set(json_schema["required"]) == {"title", "doc_type", "products", "version", "doc_date", "languages", "summary"}
    assert schema.model_validate(reply(doc_type="eta")).doc_type == "eta"  # type: ignore[attr-defined]
    with pytest.raises(ValidationError):
        schema.model_validate(reply(doc_type="invoice"))
    # No float fields: a free float made the model run on to max_tokens on this gateway.
    assert "number" not in json.dumps(json_schema)


# --------------------------------------------------------------------------- date, version and product checks


@pytest.mark.parametrize(
    ("value", "source", "expected"),
    [
        ("2026-01-06", "FR Infos/Info_2026_01_06.pdf", "2026-01-06"),
        ("2026-01-06", "Issued 06.01.2026 in Altstätten", "2026-01-06"),
        ("2022-04", "Valid from 04-2022", "2022-04"),
        ("2024-03-14", "FR Infos/2024_03_14 bulletin.pdf", "2024-03-14"),
        ("2025-03-12", "Heerbrugg, 12. März 2025", "2025-03-12"),
        ("2025-03", "Édition mars 2025", "2025-03"),
        ("2025-03-12", "12 marzo 2025", "2025-03-12"),
        ("2025-10", "October 2025", "2025-10"),
        ("2024", "© 2024", "2024"),
        ("06.01.2026", "dated 06.01.2026", "2026-01-06"),
    ],
)
def test_dates_present_in_the_source_are_accepted(value: str, source: str, expected: str) -> None:
    assert check_date(value, source) == (expected, False, False)


@pytest.mark.parametrize(
    ("value", "source"),
    [
        ("2025-01-01", "Root/Product Sheets/BS-6.1_Product Sheet_EN_V3.01.pdf"),  # plausible, but no date shown
        ("2026-03-06", "Issued 06.01.2026"),  # month contradicts the source
        ("2023", "Issued 06.01.2026"),
        ("soon", "Issued 06.01.2026"),
    ],
)
def test_dates_absent_from_the_source_are_rejected(value: str, source: str) -> None:
    assert check_date(value, source) == (None, True, False)


def test_date_is_cut_back_to_the_precision_the_source_shows() -> None:
    assert check_date("2026-01-06", "Edition January 2026") == ("2026-01", False, True)
    assert check_date("2022-04-01", "Stand 04-2022") == ("2022-04", False, True)


def test_zero_month_or_day_from_the_model_means_absent() -> None:
    assert check_date("2016-11-00", "© 11/2016 news") == ("2016-11", False, False)
    assert check_date("2026-00-00", "Edition 2026") == ("2026", False, False)
    assert check_date("2026-00-05", "Edition 2026") == (None, True, False)


def test_size_variants_collapse_to_the_product_code() -> None:
    source = "Sleeve RP48n. Range: RP48×20n 123456, RP48×40n 123457. Screw BS-6,1 lengths BS-6,1×35, BS-6,1×50."
    assert label_module.collapse_variants(["RP48×20n", "RP48×40n"], source) == (["RP48n"], True)
    assert label_module.collapse_variants(["BS-6,1×35", "BS-6,1×50", "RP48n"], source) == (["BS-6,1", "RP48n"], True)
    assert label_module.collapse_variants(["RP48n", "RP48×380n*", "RP48×430n*"], source) == (["RP48n"], True)
    assert label_module.collapse_variants(["CD-LN×40", "CD-LN×60"], "CD-LN_sheet: CD-LN×40, CD-LN×60") == (["CD-LN"], True)
    # A plate size is part of the code: a single entry, or a base never written on its own, stays.
    assert label_module.collapse_variants(["IF-82×40"], "Plate IF-82×40") == (["IF-82×40"], False)
    assert label_module.collapse_variants(["XY-82×40", "XY-82×60"], "XY-82×40 and XY-82×60") == (["XY-82×40", "XY-82×60"], False)


def test_year_evidence_rules() -> None:
    # A year in a folder or file name counts.
    assert check_date("2016", "", path="FR Infos/2016/manual.pdf") == ("2016", False, False)
    # A year in the download folder name does not: that folder is cut off before the check.
    assert label_module.document_path("Dataset_2026/Product Sheets/AB_Sheet.pdf", 1) == "Product Sheets/AB_Sheet.pdf"
    assert check_date("2026", "Product sheet text", path="Product Sheets/AB_Sheet.pdf") == (None, True, False)
    # In the text a lone year needs a date word in front of it.
    assert check_date("2024", "© 2024 Example AG") == ("2024", False, False)
    assert check_date("2021", "Ausgabe 2021") == ("2021", False, False)
    assert check_date("2004", "Design to EN 1995-1-1:2004 and 2004 kN") == (None, True, False)
    assert check_date("1995-01", "Design to EN 1995-1-1:2004") == (None, True, False)
    # A model typo in the year is rejected, not accepted through another year in the path.
    assert check_date("2026-06-29", "", path="FR Infos/2016/2016_06_29_values.pdf") == (None, True, False)


def test_null_date_is_not_a_rejection() -> None:
    assert check_date(None, "anything 2024") == (None, False, False)


@pytest.mark.parametrize(
    ("value", "source"),
    [
        ("V3.01", "BS-6.1_Product Sheet_EN_V3.01.pdf"),
        ("3.01", "x_EN_V3.01.pdf"),
        ("V2.05", "Tools_and_Accessories_V2.05.pdf"),
        ("v2", "ETA 23-0859-v2-2026-04-14.pdf"),
        ("Version 4", "Document version 4, page 1"),
    ],
)
def test_versions_present_in_the_source_are_kept(value: str, source: str) -> None:
    assert check_version(value, source) == (value, False)


@pytest.mark.parametrize(("value", "source"), [("V3.0", "x_EN_V3.01.pdf"), ("V4.00", "Overview_V4.01.pdf"), ("V1.0", "no version here")])
def test_versions_absent_from_the_source_are_rejected(value: str, source: str) -> None:
    assert check_version(value, source) == (None, True)


def test_products_must_appear_in_the_source() -> None:
    kept, dropped = check_products(["BS-6,1", "BS-6.1", "IF-IG-C-82×40", "XYZ-99"], "BS-6.1 sheet; IF-IG-C-82x40 plate")
    assert kept == ["BS-6,1", "IF-IG-C-82×40"]  # BS-6.1 is the same code as BS-6,1
    assert dropped == ["XYZ-99"]


# --------------------------------------------------------------------------- run, cache, failures


def test_run_applies_checks_and_writes_record(tmp_path: Path, settings: Settings, sources: SourcesConfig) -> None:
    write_parsed(tmp_path, "a" * 64, SHEET, [page(1, "BS-6,1 fastener. Lengths and article numbers.", language="en")])
    client = FakeClient(reply(doc_date="2025-01-01", languages=["de"], products=["BS-6,1", "BS-8"]))

    report = run_labels(tmp_path, settings, client, sources=sources)  # type: ignore[arg-type]

    assert (report.documents, report.labelled, report.failed, report.dates_rejected) == (1, 1, 0, 1)
    assert report.doc_types == {"product_sheet": 1}
    record = load_label(tmp_path, "a" * 64)
    assert record is not None
    assert record.label.doc_date is None and record.checks.date_rejected is True
    assert record.label.version == "V3.01" and record.checks.version_rejected is False
    assert record.label.languages == ["en"] and record.checks.languages_from_parser is True
    assert record.label.products == ["BS-6,1"] and record.checks.products_dropped == ["BS-8"]
    assert record.checks.model_doc_date == "2025-01-01"  # kept for review
    assert client.calls[0]["max_tokens"] == settings.ingest.label_max_tokens
    assert client.calls[0]["model"] == settings.label_model()
    assert client.calls[0]["json_mode"] == settings.ingest.label_json_mode
    assert json.loads((tmp_path / "label_report.json").read_text())["labelled"] == 1


def test_model_languages_used_only_when_parser_has_none(tmp_path: Path, settings: Settings, sources: SourcesConfig) -> None:
    write_parsed(tmp_path, "a" * 64, SHEET, [page(1, "BS-6,1 text", language=None)])
    run_labels(tmp_path, settings, FakeClient(reply(languages=["EN", "de"])), sources=sources)  # type: ignore[arg-type]
    record = load_label(tmp_path, "a" * 64)
    assert record is not None and record.label.languages == ["en", "de"] and record.checks.languages_from_parser is False


def test_cache_keys_model_prompt_version_and_input(
    tmp_path: Path, settings: Settings, sources: SourcesConfig, monkeypatch: pytest.MonkeyPatch
) -> None:
    write_parsed(tmp_path, "a" * 64, SHEET, [page(1, "BS-6,1 text")])
    client = FakeClient(reply())
    run_labels(tmp_path, settings, client, sources=sources)  # type: ignore[arg-type]
    assert run_labels(tmp_path, settings, client, sources=sources).cached == 1  # type: ignore[arg-type]
    assert len(client.calls) == 1

    # Changed page text: new input hash.
    write_parsed(tmp_path, "a" * 64, SHEET, [page(1, "BS-6,1 text, corrected")])
    assert run_labels(tmp_path, settings, client, sources=sources).labelled == 1  # type: ignore[arg-type]
    # Other label model.
    other = settings.with_overrides("llm.label_model=apertus-small")
    assert run_labels(tmp_path, other, client, sources=sources).labelled == 1  # type: ignore[arg-type]
    assert client.calls[-1]["model"] == "apertus-small"
    # Other prompt version.
    monkeypatch.setattr(label_module, "PROMPT_VERSION", "label-test-next")
    assert run_labels(tmp_path, other, client, sources=sources).labelled == 1  # type: ignore[arg-type]
    assert len(client.calls) == 4
    assert run_labels(tmp_path, other, client, sources=sources, force=True).labelled == 1  # type: ignore[arg-type]


def test_provisional_label_is_redone_after_vision(tmp_path: Path, settings: Settings, sources: SourcesConfig) -> None:
    write_parsed(tmp_path, "a" * 64, "Root/ETA/ETA 23-0859-v2-2026-04-14.pdf", [page(1, "", image_sha="cover")], hint="eta")
    client = FakeClient(reply(title="ETA 23-0859", doc_type="eta", products=[], version="v2", doc_date="2026-04-14"))

    first = run_labels(tmp_path, settings, client, sources=sources)  # type: ignore[arg-type]
    assert first.provisional == 1
    assert load_label(tmp_path, "a" * 64).provisional is True  # type: ignore[union-attr]
    # Unchanged input: the provisional label is reused, not redone in a loop.
    assert run_labels(tmp_path, settings, client, sources=sources).cached == 1  # type: ignore[arg-type]

    write_vision(tmp_path, "cover", "European Technical Assessment ETA-23/0859 of 14.04.2026")
    second = run_labels(tmp_path, settings, client, sources=sources)  # type: ignore[arg-type]
    assert (second.labelled, second.provisional) == (1, 0)
    record = load_label(tmp_path, "a" * 64)
    assert record is not None and record.provisional is False
    assert record.label.doc_date == "2026-04-14" and record.label.version == "v2"
    assert "European Technical Assessment" in client.calls[-1]["messages"][1]["content"]


def test_one_failed_document_does_not_stop_the_run(tmp_path: Path, settings: Settings, sources: SourcesConfig) -> None:
    for index, code in enumerate(["BS-4.8", "BS-6.1", "DT-4.8"]):
        write_parsed(tmp_path, str(index) * 64, f"Root/Product Sheets/{code}_Product Sheet_EN_V3.01.pdf", [page(1, f"{code} sheet")])

    def answer(user: str) -> Any:
        if "DT-4.8" in user:
            return GatewayError("rate limited", status_code=429, attempts=4)
        code = "BS-4.8" if "BS-4.8" in user else "BS-6.1"
        return reply(title=f"Product Sheet {code}", products=[code])

    report = run_labels(tmp_path, settings, FakeClient(answer), sources=sources)  # type: ignore[arg-type]

    assert (report.documents, report.labelled, report.failed, report.rate_limited) == (3, 2, 1, 1)
    assert report.failures[0].rel_path.endswith("DT-4.8_Product Sheet_EN_V3.01.pdf")
    assert load_label(tmp_path, "2" * 64) is None
    assert load_label(tmp_path, "0" * 64).label.products == ["BS-4.8"]  # type: ignore[union-attr]


def test_document_without_kept_pages_is_skipped(tmp_path: Path, settings: Settings, sources: SourcesConfig) -> None:
    write_parsed(tmp_path, "a" * 64, SHEET, [page(1, "tekst", kept=False, language="pl")])
    client = FakeClient(reply())
    report = run_labels(tmp_path, settings, client, sources=sources)  # type: ignore[arg-type]
    assert (report.documents, report.skipped_no_pages, report.labelled) == (1, 1, 0)
    assert client.calls == []


def test_doc_label_fields_match_the_prd() -> None:
    assert list(typing.get_type_hints(label_module.DocLabel)) == [
        "title",
        "doc_type",
        "products",
        "version",
        "doc_date",
        "languages",
        "summary",
    ]
