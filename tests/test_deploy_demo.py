"""deploy/demo/deploy_demo.py: the dry run changes nothing, and the Space gets code only. No network."""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "deploy" / "demo" / "deploy_demo.py"


def load_script() -> Any:
    spec = importlib.util.spec_from_file_location("deploy_demo", SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules["deploy_demo"] = module
    spec.loader.exec_module(module)
    return module


class RecordingApi:
    """Stands in for HfApi: answers whoami, records every other call."""

    def __init__(self) -> None:
        self.calls: list[str] = []

    def whoami(self) -> dict[str, str]:
        return {"name": "someone"}

    def __getattr__(self, name: str) -> Any:
        def record(*args: Any, **kwargs: Any) -> None:
            self.calls.append(name)

        return record


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    """A fake repository root: a .env with dummy values and a small index."""
    (tmp_path / ".env").write_text("HF_TOKEN=t\nLLM_NAME=n\nLLM_BASE_URL=http://x\nLLM_API_KEY=k\n", encoding="utf-8")
    index = tmp_path / "data" / "index"
    (index / "bm25").mkdir(parents=True)
    (index / "sfs.db").write_bytes(b"db")
    (index / "bm25" / "params.index.json").write_text("{}", encoding="utf-8")
    (index / ".cache").mkdir()
    (index / ".cache" / "junk").write_text("x", encoding="utf-8")
    return tmp_path


def test_dry_run_creates_nothing(repo: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    deploy = load_script()
    monkeypatch.setattr(deploy, "space_uploads", lambda root, title: [])
    monkeypatch.delenv("SFS_ACCESS_PASSWORD", raising=False)
    api = RecordingApi()
    assert deploy.main(["--repo-root", str(repo)], api=api) == 0
    assert api.calls == []
    out = capsys.readouterr().out
    assert "DRY RUN" in out and "someone/sfs-demo-index  (private)" in out and "someone/sfs-demo  (private" in out
    assert "sfs.db" in out and "bm25/params.index.json" in out and ".cache" not in out
    for value in ("http://x", "=t", "=k"):
        assert value not in out


def test_delete_is_dry_without_its_flag(repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    deploy = load_script()
    api = RecordingApi()
    assert deploy.main(["--repo-root", str(repo), "--delete"], api=api) == 0
    assert api.calls == []
    assert "would delete space someone/sfs-demo" in capsys.readouterr().out
    assert deploy.main(["--repo-root", str(repo), "--delete", "--yes-delete"], api=api) == 0
    assert api.calls == ["delete_repo", "delete_repo"]


def test_space_gets_code_only() -> None:
    deploy = load_script()
    uploads = deploy.space_uploads(ROOT, "sfs-demo")
    paths = [u.path_in_repo for u in uploads]
    assert paths[:2] == ["Dockerfile", "README.md"]
    assert "deploy/demo/start.sh" in paths and "src/ui-react/dist/index.html" in paths and "src/sfs_assistant/api.py" in paths
    for path in paths:
        assert not path.startswith(("data/", "practice_set/", "tests/", ".env")), path
        assert ".env" not in Path(path).name
    assert "src/model_server/deploy_space.py" not in paths


@pytest.mark.parametrize("path", ["data/index/sfs.db", ".env", "practice_set/x.jsonl", "config/.env"])
def test_forbidden_paths_are_refused(path: str) -> None:
    deploy = load_script()
    with pytest.raises(SystemExit):
        deploy.check_space_path(path)
