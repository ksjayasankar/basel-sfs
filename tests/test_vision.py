"""Tests for PRD 7.2 (Apertus reads image pages), with a fake client in place of the gateway."""

from __future__ import annotations

import json
import threading
from pathlib import Path
from typing import Any

import pytest

from sfs_assistant.config import Settings, SourcesConfig, load_settings
from sfs_assistant.ingest import vision
from sfs_assistant.ingest.vision import (
    EMPTY_PAGE_MARKER,
    PROMPT_VERSION,
    clean_transcription,
    load_vision,
    run_vision,
    select_vision_pages,
)
from sfs_assistant.llm import GatewayError, LLMResult

JPEG_BYTES = b"\xff\xd8\xff\xe0" + b"\x00" * 32


# --------------------------------------------------------------------------- fixtures


@pytest.fixture
def settings(fake_env: None) -> Settings:
    return load_settings()


@pytest.fixture
def sources() -> SourcesConfig:
    return SourcesConfig(doc_types=["product_sheet", "eta", "other"], vision_always=["*overview*.pdf"])


def page(number: int, *, kept: bool = True, n_chars: int = 500, image: bool = True, sha: str = "") -> dict[str, Any]:
    image_sha = sha or f"img{number}"
    return {
        "page": number,
        "part": 1,
        "kept": kept,
        "language": "en",
        "n_chars": n_chars,
        "text": "x" * n_chars,
        "image": f"page_images/doc/p{number:04d}.jpg" if image else None,
        "image_sha256": image_sha if image else None,
        "sheet": None,
    }


def add_parsed(work: Path, record: dict[str, Any]) -> None:
    """Write a parsed file record (PRD 7.1 contract) and list it as parsed in the manifest."""
    full = {
        "schema_version": 1,
        "file_name": record["rel_path"].rsplit("/", 1)[-1],
        "file_type": "pdf",
        "folder": record["rel_path"].split("/")[1] if "/" in record["rel_path"] else "",
        "rule_id": "test",
        "doc_type_hint": "other",
        "priority": 1,
        "parse_profile": "fast",
        "duplicate_paths": [],
        "page_count": len(record["pages"]),
        "parser": {"library": "docling", "version": "test", "profile": "fast", "seconds": 0.1},
        **record,
    }
    parsed = work / "parsed"
    parsed.mkdir(parents=True, exist_ok=True)
    (parsed / f"{full['sha256']}.json").write_text(json.dumps(full), encoding="utf-8")
    manifest_path = work / "manifest.json"
    manifest = json.loads(manifest_path.read_text()) if manifest_path.is_file() else []
    manifest = [entry for entry in manifest if entry["sha256"] != full["sha256"]]
    manifest.append(
        {
            "rel_path": full["rel_path"],
            "sha256": full["sha256"],
            "file_type": full["file_type"],
            "folder": full["folder"],
            "rule_id": "test",
            "status": "parsed",
        }
    )
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")


def write_parsed(work: Path, sha: str, rel_path: str, pages: list[dict[str, Any]], file_type: str = "pdf") -> None:
    add_parsed(work, {"sha256": sha, "rel_path": rel_path, "file_type": file_type, "pages": pages})
    images = work / "page_images" / "doc"
    images.mkdir(parents=True, exist_ok=True)
    for entry in pages:
        if entry.get("image"):
            # Distinct bytes per page, so a fake client can tell the pages apart by their image.
            (work / entry["image"]).write_bytes(JPEG_BYTES + entry["image"].encode())


class FakeClient:
    """Answers vision calls from a function of the call number and max_tokens; thread-safe."""

    def __init__(self, reply: Any = None) -> None:
        self.reply = reply or (lambda call: ("| a | b |\n|---|---|\n| 1 | 2 |", "stop"))
        self.calls: list[dict[str, Any]] = []
        self._lock = threading.Lock()

    def chat(self, messages: list[dict[str, Any]], *, max_tokens: int, model: str | None = None, **kwargs: Any) -> LLMResult:
        with self._lock:
            call = {"messages": messages, "max_tokens": max_tokens, "model": model, **kwargs}
            self.calls.append(call)
        outcome = self.reply(call)
        if isinstance(outcome, Exception):
            raise outcome
        text, finish = outcome
        return LLMResult(
            text=text,
            latency_s=0.5,
            prompt_tokens=1000,
            completion_tokens=200,
            model=model or "m",
            attempts=1,
            finish_reason=finish,
        )


def image_of(call: dict[str, Any]) -> str:
    """The data URL of the image part in a vision call, to tell pages apart in the fake."""
    parts = call["messages"][1]["content"]
    return next(part["image_url"]["url"] for part in parts if part["type"] == "image_url")


# --------------------------------------------------------------------------- selection


def test_selection_threshold_vision_always_and_exclusions(tmp_path: Path, settings: Settings, sources: SourcesConfig) -> None:
    threshold = settings.ingest.vision_min_chars
    write_parsed(
        tmp_path,
        "a" * 64,
        "Root/Product Sheets/X_Product Sheet.pdf",
        [
            page(1, n_chars=threshold - 1, sha="low"),  # below the threshold: selected
            page(2, n_chars=threshold, sha="enough"),  # at the threshold: native text is enough
            page(3, n_chars=0, kept=False, sha="dropped"),  # dropped page: never selected
            page(4, n_chars=0, image=False),  # no image: nothing to send
        ],
    )
    write_parsed(
        tmp_path,
        "b" * 64,
        "Root/Product Sheets/System Overview_EN.pdf",
        [page(1, n_chars=5000, sha="overview1")],
    )
    write_parsed(tmp_path, "c" * 64, "Root/Others/table.xlsx", [page(1, n_chars=0, image=False)], file_type="xlsx")

    tasks = select_vision_pages(tmp_path, settings, sources)

    by_image = {task.image_sha256: task for task in tasks}
    assert set(by_image) == {"low", "overview1"}
    assert by_image["low"].reason == "low_text"
    assert by_image["overview1"].reason == "vision_always"
    assert by_image["low"].page == 1 and by_image["low"].source_sha256 == "a" * 64


def test_selection_follows_manifest_and_parser_vision_always_flag(
    tmp_path: Path, settings: Settings, sources: SourcesConfig
) -> None:
    add_parsed(tmp_path, {"sha256": "a" * 64, "rel_path": "Root/ETA/flagged.pdf", "vision_always": True, "pages": [page(1, sha="f1")]})
    write_parsed(tmp_path, "b" * 64, "Root/ETA/pending.pdf", [page(1, n_chars=0, sha="p1")])
    manifest = json.loads((tmp_path / "manifest.json").read_text())
    manifest[-1]["status"] = "pending"  # parsed file on disk, but not (yet) listed as parsed
    (tmp_path / "manifest.json").write_text(json.dumps(manifest))

    tasks = select_vision_pages(tmp_path, settings, sources)

    assert [(t.image_sha256, t.reason) for t in tasks] == [("f1", "vision_always")]


def test_garbled_page_is_selected_like_a_page_without_text(
    tmp_path: Path, settings: Settings, sources: SourcesConfig
) -> None:
    garbled = {**page(1, n_chars=900, sha="g1"), "garbled": True}
    write_parsed(tmp_path, "a" * 64, "Root/Catalogues/old.pdf", [garbled, page(2, n_chars=900, sha="ok2")])

    tasks = select_vision_pages(tmp_path, settings, sources)

    assert [(t.image_sha256, t.reason) for t in tasks] == [("g1", "garbled")]


def test_no_manifest_selects_nothing(tmp_path: Path, settings: Settings, sources: SourcesConfig) -> None:
    assert select_vision_pages(tmp_path, settings, sources) == []
    assert run_vision(tmp_path, settings, FakeClient(), sources=sources).pages_selected == 0  # type: ignore[arg-type]


def test_selection_deduplicates_identical_images_and_filters_by_only(
    tmp_path: Path, settings: Settings, sources: SourcesConfig
) -> None:
    write_parsed(tmp_path, "a" * 64, "Root/ETA/one.pdf", [page(1, n_chars=0, sha="blank")])
    write_parsed(tmp_path, "b" * 64, "Root/FR Infos/two.pdf", [page(1, n_chars=0, sha="blank"), page(2, n_chars=0, sha="b2")])

    assert {t.image_sha256 for t in select_vision_pages(tmp_path, settings, sources)} == {"blank", "b2"}
    only_eta = select_vision_pages(tmp_path, settings, sources, only=["*/eta/*"])
    assert [(t.rel_path, t.image_sha256) for t in only_eta] == [("Root/ETA/one.pdf", "blank")]


# --------------------------------------------------------------------------- transcription and cache


def test_run_writes_record_and_reuses_cache(tmp_path: Path, settings: Settings, sources: SourcesConfig) -> None:
    write_parsed(tmp_path, "a" * 64, "Root/ETA/eta.pdf", [page(1, n_chars=0, sha="i1"), page(2, n_chars=0, sha="i2")])
    client = FakeClient()

    report = run_vision(tmp_path, settings, client, sources=sources)  # type: ignore[arg-type]

    assert (report.pages_selected, report.transcribed, report.cached, report.failed) == (2, 2, 0, 0)
    assert report.total_tokens == 2 * 1200
    assert len(client.calls) == 2
    assert client.calls[0]["max_tokens"] == settings.ingest.vision_max_tokens
    assert client.calls[0]["timeout_s"] == settings.ingest.vision_timeout_s
    record = load_vision(tmp_path, "i1")
    assert record is not None
    assert record.text.startswith("| a | b |")
    assert (record.source_sha256, record.page, record.model, record.prompt_version) == ("a" * 64, 1, "apertus-test", PROMPT_VERSION)
    assert record.truncated is False
    assert json.loads((tmp_path / "vision_report.json").read_text())["transcribed"] == 2

    again = run_vision(tmp_path, settings, client, sources=sources)  # type: ignore[arg-type]
    assert (again.cached, again.transcribed) == (2, 0)
    assert len(client.calls) == 2  # no new calls

    forced = run_vision(tmp_path, settings, client, sources=sources, force=True)  # type: ignore[arg-type]
    assert forced.transcribed == 2 and len(client.calls) == 4


def test_cache_invalidated_by_model_and_prompt_version(
    tmp_path: Path, settings: Settings, sources: SourcesConfig, monkeypatch: pytest.MonkeyPatch
) -> None:
    write_parsed(tmp_path, "a" * 64, "Root/ETA/eta.pdf", [page(1, n_chars=0, sha="i1")])
    client = FakeClient()
    run_vision(tmp_path, settings, client, sources=sources)  # type: ignore[arg-type]
    assert len(client.calls) == 1

    other_model = settings.with_overrides("llm.vision_model=apertus-other")
    report = run_vision(tmp_path, other_model, client, sources=sources)  # type: ignore[arg-type]
    assert report.transcribed == 1 and len(client.calls) == 2
    assert client.calls[-1]["model"] == "apertus-other"
    assert load_vision(tmp_path, "i1").model == "apertus-other"  # type: ignore[union-attr]

    monkeypatch.setattr(vision, "PROMPT_VERSION", "vision-test-next")
    report = run_vision(tmp_path, other_model, client, sources=sources)  # type: ignore[arg-type]
    assert report.transcribed == 1 and len(client.calls) == 3
    assert load_vision(tmp_path, "i1").prompt_version == "vision-test-next"  # type: ignore[union-attr]


def test_only_the_cut_page_is_retried(tmp_path: Path, settings: Settings, sources: SourcesConfig) -> None:
    write_parsed(tmp_path, "a" * 64, "Root/ETA/eta.pdf", [page(1, n_chars=0, sha="fits"), page(2, n_chars=0, sha="long")])
    long_url = image_of({"messages": vision._messages(tmp_path / "page_images/doc/p0002.jpg")})
    retry_limit = settings.ingest.vision_retry_max_tokens

    def reply(call: dict[str, Any]) -> tuple[str, str]:
        if image_of(call) != long_url:
            return "short table", "stop"
        return ("full table", "stop") if call["max_tokens"] == retry_limit else ("cut", "length")

    client = FakeClient(reply)
    report = run_vision(tmp_path, settings, client, sources=sources)  # type: ignore[arg-type]

    assert len(client.calls) == 3  # one call for the short page, two for the long one
    assert sorted(call["max_tokens"] for call in client.calls if image_of(call) == long_url) == sorted(
        [settings.ingest.vision_max_tokens, retry_limit]
    )
    assert load_vision(tmp_path, "fits").text == "short table"  # type: ignore[union-attr]
    assert load_vision(tmp_path, "long").text == "full table"  # type: ignore[union-attr]
    assert (report.transcribed, report.truncated) == (2, 0)


def test_truncation_flag_when_retry_is_still_cut(tmp_path: Path, settings: Settings, sources: SourcesConfig) -> None:
    write_parsed(tmp_path, "a" * 64, "Root/ETA/eta.pdf", [page(1, n_chars=0, sha="i1")])
    client = FakeClient(lambda call: ("partial", "length"))

    report = run_vision(tmp_path, settings, client, sources=sources)  # type: ignore[arg-type]

    assert [call["max_tokens"] for call in client.calls] == [
        settings.ingest.vision_max_tokens,
        settings.ingest.vision_retry_max_tokens,
    ]
    record = load_vision(tmp_path, "i1")
    assert record is not None and record.truncated is True and record.text == "partial"
    assert record.completion_tokens == 400  # both calls counted
    assert report.truncated == 1 and report.truncated_pages == ["Root/ETA/eta.pdf p.1"]


def test_retry_after_length_then_stop_is_not_truncated(tmp_path: Path, settings: Settings, sources: SourcesConfig) -> None:
    write_parsed(tmp_path, "a" * 64, "Root/ETA/eta.pdf", [page(1, n_chars=0, sha="i1")])
    retry_limit = settings.ingest.vision_retry_max_tokens
    client = FakeClient(lambda call: ("whole page", "stop") if call["max_tokens"] == retry_limit else ("half", "length"))

    report = run_vision(tmp_path, settings, client, sources=sources)  # type: ignore[arg-type]

    record = load_vision(tmp_path, "i1")
    assert record is not None and record.text == "whole page" and record.truncated is False
    assert len(client.calls) == 2 and report.truncated == 0


def test_server_error_falls_back_to_a_low_output_limit(tmp_path: Path, settings: Settings, sources: SourcesConfig) -> None:
    write_parsed(tmp_path, "a" * 64, "Root/ETA/eta.pdf", [page(1, n_chars=0, sha="loop")])
    fallback = settings.ingest.vision_fallback_max_tokens

    def reply(call: dict[str, Any]) -> Any:
        if call["max_tokens"] == fallback:
            return "Title\n\n" + "─" * 5000, "length"
        return GatewayError("bad gateway", status_code=502, attempts=4)

    client = FakeClient(reply)
    report = run_vision(tmp_path, settings, client, sources=sources)  # type: ignore[arg-type]

    assert [call["max_tokens"] for call in client.calls] == [settings.ingest.vision_max_tokens, fallback]
    record = load_vision(tmp_path, "loop")
    assert record is not None and record.truncated is True
    assert record.text == "Title\n\n───"  # the looped line is shortened
    assert (report.transcribed, report.failed, report.truncated) == (1, 0, 1)


def test_client_error_is_not_retried_with_the_fallback(tmp_path: Path, settings: Settings, sources: SourcesConfig) -> None:
    write_parsed(tmp_path, "a" * 64, "Root/ETA/eta.pdf", [page(1, n_chars=0, sha="bad")])
    client = FakeClient(lambda call: GatewayError("bad request", status_code=400, attempts=1))
    report = run_vision(tmp_path, settings, client, sources=sources)  # type: ignore[arg-type]
    assert len(client.calls) == 1 and report.failed == 1


def test_one_failed_page_does_not_stop_the_run(tmp_path: Path, settings: Settings, sources: SourcesConfig) -> None:
    pages = [page(n, n_chars=0, sha=f"i{n}") for n in range(1, 5)]
    write_parsed(tmp_path, "a" * 64, "Root/ETA/eta.pdf", pages)
    calls = {"n": 0}
    lock = threading.Lock()

    def reply(call: dict[str, Any]) -> Any:
        with lock:
            calls["n"] += 1
            first = calls["n"] == 1
        return GatewayError("rate limited", status_code=429, attempts=4) if first else ("text", "stop")

    report = run_vision(tmp_path, settings, FakeClient(reply), sources=sources)  # type: ignore[arg-type]

    assert (report.transcribed, report.failed, report.rate_limited) == (3, 1, 1)
    assert len(report.failures) == 1 and "GatewayError" in report.failures[0].error
    failed = report.failures[0].image_sha256
    assert load_vision(tmp_path, failed) is None
    # The failed page is picked up by the next run; the others come from the cache.
    second = run_vision(tmp_path, settings, FakeClient(), sources=sources)  # type: ignore[arg-type]
    assert (second.cached, second.transcribed, second.failed) == (3, 1, 0)


def test_empty_page_marker_and_code_fence_are_cleaned() -> None:
    assert clean_transcription(EMPTY_PAGE_MARKER) == ""
    assert clean_transcription(f"  {EMPTY_PAGE_MARKER}\n") == ""
    assert clean_transcription("") == ""
    assert clean_transcription("```markdown\n# Title\n\n| a |\n```") == "# Title\n\n| a |"
    assert clean_transcription("# Title") == "# Title"
    assert clean_transcription("|" + "-" * 30 + "|", char_run_max=100) == "|" + "-" * 30 + "|"  # table rules stay
    assert clean_transcription("| A | B |\n|---|---|\n| ![A](image_url) | ![B](x.png) |\n\n\n\nfooter") == (
        "| A | B |\n|---|---|\n|  |  |\n\nfooter"
    )


def test_repetition_loop_is_cut() -> None:
    block = "\n\n".join(f"Paragraph {n}: " + " ".join(["words"] * 20) for n in range(4))
    looped = f"# Certificate\n\n{block}\n\n---\n\n{block}\n\n{block[:50]}"
    text, cut = vision.cut_repetition(looped, 300)
    assert cut is True
    assert text == f"# Certificate\n\n{block}\n\n---"
    # Short repeated lines (a footer, a repeated table header) are kept.
    table = "| A |\n|---|\n| 1 |\n\nNote\n\n| A |\n|---|\n| 2 |"
    assert vision.cut_repetition(table, 300) == (table, False)
    assert clean_transcription(looped, 300) == text


def test_prompt_is_general_and_sends_the_image(tmp_path: Path) -> None:
    image = tmp_path / "p.jpg"
    image.write_bytes(JPEG_BYTES)
    messages = vision._messages(image)
    assert messages[0]["role"] == "system"
    system = messages[0]["content"]
    for requirement in ("Markdown", "every row and every column", "footnotes", "Add nothing", "dimension"):
        assert requirement in system
    assert "SFS" not in system
    assert image_of({"messages": messages}).startswith("data:image/jpeg;base64,")
