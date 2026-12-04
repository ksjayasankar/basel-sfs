"""Shared test fixtures.

Every test runs against a temporary copy of `config/`, with the gateway variables replaced by fake
values, so no test can read the real `.env` or reach the network.
"""

from __future__ import annotations

import os
import shutil
from pathlib import Path

import pytest

REPO_CONFIG = Path(__file__).resolve().parent.parent / "config"
ENV_NAMES = ("LLM_NAME", "LLM_BASE_URL", "LLM_API_KEY", "MODEL_SERVER_URL", "MODEL_SERVER_TOKEN")
FAKE_KEY = "sk-test-secret-value-1234"


@pytest.fixture(autouse=True)
def isolated_config(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Copy the shipped config files to a temp dir and point SFS_CONFIG_DIR at it."""
    # A private copy of the environment: the .env loader writes to os.environ directly.
    monkeypatch.setattr(os, "environ", os.environ.copy())
    config = tmp_path / "config"
    shutil.copytree(REPO_CONFIG, config)
    monkeypatch.setenv("SFS_CONFIG_DIR", str(config))
    for name in ENV_NAMES:
        monkeypatch.delenv(name, raising=False)
    return config


@pytest.fixture
def fake_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("LLM_NAME", "apertus-test")
    monkeypatch.setenv("LLM_BASE_URL", "http://gateway.invalid/v1")
    monkeypatch.setenv("LLM_API_KEY", FAKE_KEY)
