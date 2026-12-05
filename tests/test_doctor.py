"""`sfs doctor` and the ingest early-stop exit code, with fakes only (no network, no real index)."""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from typer.testing import CliRunner

from sfs_assistant import doctor as d

FULL_ENV = {name: "x" for name in d.REQUIRED_ENV}


def make_settings(tmp: Path) -> Any:
    paths = SimpleNamespace(raw=tmp / "raw", work=tmp / "work", index=tmp / "index", page_images=tmp / "work" / "img")
    return SimpleNamespace(paths=paths, serve=SimpleNamespace(ui_dir=tmp / "ui"), ingest=SimpleNamespace(min_free_disk_mb=1500))


def make_index(index_dir: Path, pages: int = 3) -> None:
    index_dir.mkdir(parents=True)
    (index_dir / d.INDEX_VECTORS).write_bytes(b"")
    with sqlite3.connect(index_dir / d.INDEX_DB) as conn:
        for table in ("documents", "pages", "products"):
            conn.execute(f"CREATE TABLE {table} (id INTEGER)")
        conn.executemany("INSERT INTO pages VALUES (?)", [(i,) for i in range(pages)])
        conn.execute("INSERT INTO documents VALUES (1)")


def status(checks: list[d.Check], name: str) -> str:
    return next(c.status for c in checks if c.name == name)


def ok_apertus() -> None:
    return None


def ok_health() -> dict[str, Any]:
    return {"device": "cpu", "embed_model": {"name": "e"}, "rerank_models": [{"name": "r"}]}


def run(tmp: Path, **kwargs: Any) -> list[d.Check]:
    defaults: dict[str, Any] = dict(
        root=tmp, settings=make_settings(tmp), settings_error=None, environ=FULL_ENV, offline=False,
        open_apertus=ok_apertus, model_health=ok_health, free_mb=lambda _p: 10_000.0,
    )
    defaults.update(kwargs)
    return d.run_checks(**defaults)


def test_python_version() -> None:
    assert d.check_python((3, 12, 1)).status == "OK"
    assert d.check_python((3, 10, 0)).status == "FAIL"


def test_env_missing_file(tmp_path: Path) -> None:
    check = d.check_env(tmp_path, FULL_ENV)
    assert check.status == "FAIL" and "cp .env.example .env" in check.detail


def test_env_missing_values_names_only(tmp_path: Path) -> None:
    (tmp_path / ".env").write_text("")
    env = dict(FULL_ENV, LLM_API_KEY="", MODEL_SERVER_TOKEN="secret-value")
    del env["LLM_NAME"]
    check = d.check_env(tmp_path, env)
    assert check.status == "FAIL"
    assert "LLM_NAME" in check.detail and "LLM_API_KEY" in check.detail
    assert "secret-value" not in check.detail and "MODEL_SERVER_TOKEN" not in check.detail


def test_env_ok(tmp_path: Path) -> None:
    (tmp_path / ".env").write_text("")
    assert d.check_env(tmp_path, FULL_ENV).status == "OK"


def test_apertus_failure_shows_type_not_message() -> None:
    def fail() -> None:
        raise ConnectionError("https://secret-host/v1 key=abc")

    check = d.check_apertus(fail)
    assert check.status == "FAIL" and "ConnectionError" in check.detail and "abc" not in check.detail
    assert d.check_apertus(ok_apertus).status == "OK"


def test_model_server_branches() -> None:
    def refused() -> dict[str, Any]:
        raise RuntimeError("GET /health returned 401")

    def down() -> dict[str, Any]:
        raise OSError("connection refused")

    assert "token" in d.check_model_server(refused).detail
    assert "model_server.app" in d.check_model_server(down).detail
    ok = d.check_model_server(ok_health)
    assert ok.status == "OK" and "re-rank r" in ok.detail


def test_documents_branches(tmp_path: Path) -> None:
    raw = tmp_path / "raw"
    assert d.check_documents(raw, has_index=False).status == "FAIL"
    assert d.check_documents(raw, has_index=True).status == "OK"
    (raw / "Folder").mkdir(parents=True)
    (raw / "Folder" / "a.pdf").write_bytes(b"%PDF")
    (raw / ".DS_Store").write_bytes(b"")
    check = d.check_documents(raw, has_index=False)
    assert check.status == "OK" and check.detail.startswith("1 files")


def test_index_branches(tmp_path: Path) -> None:
    index = tmp_path / "index"
    assert "sfs ingest" in d.check_index(index, d.index_counts(index)).detail
    index.mkdir()
    (index / d.INDEX_DB).write_text("not a database")
    assert d.index_counts(index) is None
    assert "incomplete" in d.check_index(index, None).detail
    empty = tmp_path / "empty"
    make_index(empty, pages=0)
    assert d.check_index(empty, d.index_counts(empty)).status == "FAIL"
    full = tmp_path / "full"
    make_index(full, pages=3)
    check = d.check_index(full, d.index_counts(full))
    assert check.status == "OK" and check.detail == "1 documents, 3 pages, 0 products"


def test_last_ingest_stopped_early(tmp_path: Path) -> None:
    assert d.check_last_ingest(tmp_path) is None
    (tmp_path / d.PARSE_REPORT).write_text(json.dumps({"stopped_early": None}))
    assert d.check_last_ingest(tmp_path) is None
    (tmp_path / d.PARSE_REPORT).write_text(json.dumps({"stopped_early": "stopped: only 900 MB free on the work disk"}))
    check = d.check_last_ingest(tmp_path)
    assert check is not None and check.status == "WARN" and "900 MB" in check.detail and "sfs ingest" in check.detail
    (tmp_path / d.PARSE_REPORT).write_text("{broken")
    assert d.check_last_ingest(tmp_path) is None


def test_optional_page_images_and_ui(tmp_path: Path) -> None:
    assert d.check_page_images(tmp_path / "img").status == "WARN"
    (tmp_path / "img").mkdir()
    (tmp_path / "img" / "p.png").write_bytes(b"")
    assert d.check_page_images(tmp_path / "img").status == "OK"
    assert d.check_ui(tmp_path / "ui").status == "WARN"
    (tmp_path / "ui").mkdir()
    (tmp_path / "ui" / "index.html").write_text("")
    assert d.check_ui(tmp_path / "ui").status == "OK"


def test_disk(tmp_path: Path) -> None:
    assert d.check_disk(tmp_path / "missing" / "work", 1500, lambda _p: 2000.0).status == "OK"
    low = d.check_disk(tmp_path, 1500, lambda _p: 900.0)
    assert low.status == "FAIL" and "1,500" in low.detail


def test_run_checks_ready(tmp_path: Path) -> None:
    (tmp_path / ".env").write_text("")
    make_index(tmp_path / "index")
    checks = run(tmp_path)
    assert [c.status for c in checks if c.status == "FAIL"] == []
    assert "Free disk" not in [c.name for c in checks]  # only checked before the first index


def test_run_checks_offline_skips_network(tmp_path: Path) -> None:
    (tmp_path / ".env").write_text("")
    make_index(tmp_path / "index")

    def boom() -> Any:
        raise AssertionError("network called")

    checks = run(tmp_path, offline=True, open_apertus=boom, model_health=boom)
    assert status(checks, "Apertus gateway") == "WARN" and status(checks, "Model server") == "WARN"


def test_run_checks_no_env_does_not_call_network(tmp_path: Path) -> None:
    def boom() -> Any:
        raise AssertionError("network called")

    checks = run(tmp_path, open_apertus=boom, model_health=boom)
    assert status(checks, ".env") == "FAIL" and status(checks, "Apertus gateway") == "FAIL"


def test_run_checks_no_index_checks_disk(tmp_path: Path) -> None:
    (tmp_path / ".env").write_text("")
    checks = run(tmp_path, free_mb=lambda _p: 100.0)
    assert status(checks, "Index") == "FAIL" and status(checks, "Free disk") == "FAIL"


def test_run_checks_bad_settings(tmp_path: Path) -> None:
    checks = run(tmp_path, settings=None, settings_error="bad key")
    assert checks[-1].name == "Settings" and checks[-1].status == "FAIL"


def test_cli_doctor_exit_code(monkeypatch: pytest.MonkeyPatch) -> None:
    from sfs_assistant.cli import app

    seen: dict[str, Any] = {}

    def fake(offline: bool, echo: Any) -> int:
        seen["offline"] = offline
        echo("FAIL  Index: no index")
        return 1

    monkeypatch.setattr(d, "doctor", fake)
    result = CliRunner().invoke(app, ["doctor", "--offline"])
    assert result.exit_code == 1 and seen["offline"] is True and "FAIL  Index" in result.output


@pytest.mark.parametrize(("stopped", "code"), [(None, 0), ("stopped: only 900 MB free on the work disk", 3)])
def test_cli_ingest_exit_code_when_parse_stopped_early(monkeypatch: pytest.MonkeyPatch, stopped: str | None, code: int) -> None:
    from sfs_assistant import cli
    from sfs_assistant.ingest import build_index

    report = build_index.IngestReport(index_dir=Path("idx"))
    report.step_details["parse"] = {"stopped_early": stopped}
    monkeypatch.setattr(build_index, "run_ingest", lambda *a, **k: report)
    monkeypatch.setattr(cli, "load_settings", lambda: SimpleNamespace(paths=SimpleNamespace(raw=Path("r"), index=Path("i"))))
    result = CliRunner().invoke(cli.app, ["ingest"])
    assert result.exit_code == code
    if stopped:
        assert "INCOMPLETE" in result.output and "900 MB" in result.output
