"""`sfs doctor`: a preflight check of everything needed to answer a question.

Each check gives one line: OK, WARN (optional, answering still works) or FAIL with the command or
step that fixes it. The exit code is 0 only when no check failed. Secret values are never printed;
only the names of variables are.

The network checks are `GET /models` on the Apertus gateway (no question sent) and `GET /health` on
the model server with the token, both through the project's own clients. `--offline` skips them.
"""

from __future__ import annotations

import json
import os
import shutil
import sqlite3
import sys
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

REQUIRED_ENV = ("LLM_NAME", "LLM_BASE_URL", "LLM_API_KEY", "MODEL_SERVER_URL", "MODEL_SERVER_TOKEN")
MIN_PYTHON = (3, 11)
INDEX_DB = "sfs.db"
INDEX_VECTORS = "text_vecs.npy"
PARSE_REPORT = "parse_report.json"
INGEST_FIX = "run `uv run sfs ingest`"
MODEL_SERVER_FIX = "start it with `uv run --env-file .env python -m model_server.app` (or `scripts/run_local.sh`)"


@dataclass
class Check:
    name: str
    status: str  # "OK", "WARN" or "FAIL"
    detail: str

    def line(self) -> str:
        return f"{self.status:<4}  {self.name}: {self.detail}"


def check_python(version: tuple[int, ...] = tuple(sys.version_info[:3])) -> Check:
    shown = ".".join(str(part) for part in version)
    if tuple(version[:2]) >= MIN_PYTHON:
        return Check("Python", "OK", shown)
    return Check("Python", "FAIL", f"{shown} is too old; run the commands through `uv run`, which uses Python 3.12")


def check_env(root: Path, environ: dict[str, str]) -> Check:
    env_file = root / ".env"
    if not env_file.is_file():
        return Check(".env", "FAIL", f"missing; run `cp .env.example .env` and fill in {', '.join(REQUIRED_ENV)}")
    missing = [name for name in REQUIRED_ENV if not environ.get(name, "").strip()]
    if missing:
        return Check(".env", "FAIL", f"set these values in .env: {', '.join(missing)}")
    return Check(".env", "OK", "all required values set (" + ", ".join(REQUIRED_ENV) + ")")


def check_apertus(open_connection: Callable[[], None]) -> Check:
    try:
        open_connection()
    except Exception as error:  # noqa: BLE001 - any failure is reported, with its type only
        return Check(
            "Apertus gateway",
            "FAIL",
            f"GET /models failed ({type(error).__name__}); check LLM_BASE_URL and LLM_API_KEY in .env and the network",
        )
    return Check("Apertus gateway", "OK", "GET /models answered with the key")


def check_model_server(health: Callable[[], dict[str, Any]]) -> Check:
    try:
        info = health()
    except Exception as error:  # noqa: BLE001
        message = str(error)
        if "401" in message or "403" in message:
            fix = "the server refused the token; MODEL_SERVER_TOKEN in .env must be the one the server started with"
        else:
            fix = MODEL_SERVER_FIX
        return Check("Model server", "FAIL", f"/health failed ({type(error).__name__}); {fix}")
    embed = (info.get("embed_model") or {}).get("name", "?")
    rerank = ", ".join(m.get("name", "?") for m in info.get("rerank_models") or []) or "none"
    return Check("Model server", "OK", f"answers and accepts the token (device {info.get('device', '?')}, "
                                       f"embed {embed}, re-rank {rerank})")


def count_files(raw: Path) -> int:
    if not raw.is_dir():
        return 0
    return sum(1 for p in raw.rglob("*") if p.is_file() and not p.name.startswith("."))


def index_counts(index_dir: Path) -> dict[str, int] | None:
    """Documents, pages and products in the index, or None when it is missing or unreadable."""
    db = index_dir / INDEX_DB
    if not db.is_file() or not (index_dir / INDEX_VECTORS).is_file():
        return None
    try:
        with sqlite3.connect(f"file:{db}?mode=ro", uri=True) as conn:
            return {table: conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]  # noqa: S608 - fixed names
                    for table in ("documents", "pages", "products")}
    except sqlite3.Error:
        return None


def check_documents(raw: Path, has_index: bool) -> Check:
    files = count_files(raw)
    if files:
        return Check("Documents", "OK", f"{files} files under {raw}")
    if has_index:
        return Check("Documents", "OK", f"none under {raw}, but an index is present")
    return Check("Documents", "FAIL", f"none under {raw}; unpack the SFS document set there, folders as delivered")


def check_index(index_dir: Path, counts: dict[str, int] | None) -> Check:
    if counts is None:
        if (index_dir / INDEX_DB).exists():
            return Check("Index", "FAIL", f"{index_dir} is incomplete or unreadable; {INGEST_FIX}")
        return Check("Index", "FAIL", f"no index in {index_dir}; {INGEST_FIX}")
    if counts["pages"] == 0:
        return Check("Index", "FAIL", f"{index_dir} holds no pages; {INGEST_FIX}")
    return Check("Index", "OK", f"{counts['documents']} documents, {counts['pages']} pages, {counts['products']} products")


def check_last_ingest(work_dir: Path) -> Check | None:
    """A WARN line when the last parse stopped early (disk guard); None when there is nothing to say."""
    report = work_dir / PARSE_REPORT
    if not report.is_file():
        return None
    try:
        stopped = json.loads(report.read_text(encoding="utf-8")).get("stopped_early")
    except (OSError, ValueError, AttributeError):
        return None
    if not stopped:
        return None
    return Check("Last ingest", "WARN", f"parsing {stopped}; the index misses documents. "
                                        f"Free disk space, then {INGEST_FIX} again (it continues where it stopped)")


def check_page_images(page_images: Path) -> Check:
    if page_images.is_dir() and any(page_images.iterdir()):
        return Check("Page images", "OK", f"present in {page_images}")
    return Check("Page images", "WARN", f"none in {page_images} (optional: only the UI's page previews need them; "
                                        "`uv run sfs ingest` makes them)")


def check_ui(ui_dir: Path) -> Check:
    if (ui_dir / "index.html").is_file():
        return Check("Browser UI", "OK", f"built UI in {ui_dir}")
    return Check("Browser UI", "WARN", f"no index.html in {ui_dir} (optional for `sfs ask`; needed by `sfs serve`)")


def check_disk(work_dir: Path, min_free_mb: int, free_mb: Callable[[Path], float] | None = None) -> Check:
    probe = work_dir
    while not probe.exists() and probe != probe.parent:
        probe = probe.parent
    free = free_mb(probe) if free_mb else shutil.disk_usage(probe).free / 1e6
    if free >= min_free_mb:
        return Check("Free disk", "OK", f"{free:,.0f} MB free (ingest needs at least {min_free_mb:,} MB)")
    return Check("Free disk", "FAIL", f"only {free:,.0f} MB free on {probe}; ingest stops below {min_free_mb:,} MB. "
                                      "Free some space first")


def run_checks(
    *,
    root: Path,
    settings: Any | None,
    settings_error: str | None,
    environ: dict[str, str],
    offline: bool,
    open_apertus: Callable[[], None] | None = None,
    model_health: Callable[[], dict[str, Any]] | None = None,
    free_mb: Callable[[Path], float] | None = None,
) -> list[Check]:
    """Every check, in order. `settings` is None when settings.yaml could not be loaded."""
    checks = [check_python(), check_env(root, environ)]
    if settings is None:
        checks.append(Check("Settings", "FAIL", f"config/settings.yaml could not be loaded: {settings_error}"))
        return checks
    env_ok = checks[-1].status == "OK"
    if offline:
        checks.append(Check("Apertus gateway", "WARN", "skipped (--offline)"))
        checks.append(Check("Model server", "WARN", "skipped (--offline)"))
    elif not env_ok:
        checks.append(Check("Apertus gateway", "FAIL", "not checked: fill in .env first"))
        checks.append(Check("Model server", "FAIL", "not checked: fill in .env first"))
    else:
        assert open_apertus is not None and model_health is not None
        checks.append(check_apertus(open_apertus))
        checks.append(check_model_server(model_health))

    paths = settings.paths
    counts = index_counts(Path(paths.index))
    checks.append(check_documents(Path(paths.raw), counts is not None))
    checks.append(check_index(Path(paths.index), counts))
    last = check_last_ingest(Path(paths.work))
    if last is not None:
        checks.append(last)
    checks.append(check_page_images(Path(paths.page_images)))
    checks.append(check_ui(Path(settings.serve.ui_dir)))
    if counts is None:
        checks.append(check_disk(Path(paths.work), settings.ingest.min_free_disk_mb, free_mb))
    return checks


def doctor(offline: bool, echo: Callable[[str], None]) -> int:
    """Run the checks against the real settings and services; print one line each; return the exit code."""
    from sfs_assistant.config import ConfigError, load_settings, repo_root

    settings = None
    error = None
    try:
        root = repo_root()
    except ConfigError as err:
        echo(f"FAIL  Repository: {err}")
        return 1
    try:
        settings = load_settings()
    except ConfigError as err:
        error = str(err)

    def open_apertus() -> None:
        from sfs_assistant.llm import ApertusClient

        ApertusClient(settings).open_connection()

    def model_health() -> dict[str, Any]:
        from sfs_assistant.model_client import ModelServerClient

        return ModelServerClient(settings).health()

    checks = run_checks(root=root, settings=settings, settings_error=error, environ=dict(os.environ),
                        offline=offline, open_apertus=open_apertus, model_health=model_health)
    for check in checks:
        echo(check.line())
    failed = [c.name for c in checks if c.status == "FAIL"]
    echo("")
    echo("Ready to answer questions." if not failed else f"Not ready: {', '.join(failed)}.")
    return 1 if failed else 0
