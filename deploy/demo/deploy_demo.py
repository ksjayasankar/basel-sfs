"""Put the hosted demo on Hugging Face, or take it down. A dry run unless a --yes flag is given.

Usage, from the repository root:

    python deploy/demo/deploy_demo.py                      # dry run: prints the plan, changes nothing
    python deploy/demo/deploy_demo.py --yes-create         # creates the dataset and the Space, uploads
    python deploy/demo/deploy_demo.py --delete             # dry run of the removal
    python deploy/demo/deploy_demo.py --delete --yes-delete

What a real run does (see docs/hosting.md):

1. Creates a PRIVATE dataset repository `<account>/<name>-index` and uploads the files of `data/index`
   (page text, vectors, BM25; no page images, no documents).
2. Creates the Docker Space `<account>/<name>` (private unless --public-space) with its GPU, sleep
   time and secrets in the creation call (an account without PRO cannot create a Docker Space on
   free hardware: HTTP 402), then uploads the code the container needs and nothing else.
3. Prints the address and, once, the access password.

Values read from the repository's `.env`, never printed: `HF_TOKEN` (Write role, creates the
repositories), `LLM_NAME`, `LLM_BASE_URL`, `LLM_API_KEY`, and `HF_INDEX_TOKEN` when present (a
read-only token the Space uses to download the index; without it the Space gets `HF_TOKEN`). The
access password comes from the shell variable `SFS_ACCESS_PASSWORD` when set, else it is generated.
Account and repository names come from the token's account at run time or from the flags.
"""

from __future__ import annotations

import argparse
import secrets
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "src"))
from model_server.deploy_space import read_env, space_url  # noqa: E402

DEFAULT_NAME = "sfs-demo"
DEFAULT_HARDWARE = "a10g-small"  # the model server's default (src/model_server/deploy_space.py)
DEFAULT_SLEEP_S = 1800
# Tracked files under these paths go to the Space, at the same place; nothing else does.
SPACE_PATHS = [
    "pyproject.toml",
    "config",
    "src/model_server",
    "src/sfs_assistant",
    "src/ui-react/dist",
    "deploy/demo/requirements.txt",
    "deploy/demo/start.sh",
]
SPACE_SKIP = {"src/model_server/deploy_space.py"}
# Never uploaded to the Space, whatever SPACE_PATHS says.
FORBIDDEN_PREFIXES = ("data/", "practice_set/", ".env", "slides/", "tests/")
SECRET_NAMES = ["SFS_ACCESS_PASSWORD", "LLM_NAME", "LLM_BASE_URL", "LLM_API_KEY", "HF_TOKEN", "INDEX_REPO"]
INDEX_SKIP_PARTS = {".cache", "__pycache__", ".DS_Store"}


@dataclass(frozen=True)
class Upload:
    path_in_repo: str
    local: Path | None  # None: `content` is uploaded
    size: int
    content: bytes | None = None


def space_readme(title: str) -> bytes:
    """The Space's README: the front matter Hugging Face reads (Docker SDK, port 7860)."""
    text = (
        "---\n"
        f"title: {title}\n"
        "sdk: docker\n"
        "app_port: 7860\n"
        f"suggested_hardware: {DEFAULT_HARDWARE}\n"
        "pinned: false\n"
        "---\n\n"
        "Hosted demo of a product documentation assistant. Password protected. Built from\n"
        "`Dockerfile` (see `deploy/demo/` and `docs/hosting.md` in the project's repository).\n"
    )
    return text.encode("utf-8")


def tracked_files(repo_root: Path, paths: list[str]) -> list[str]:
    """Files tracked by git under `paths`, relative to the repository root."""
    out = subprocess.run(
        ["git", "-C", str(repo_root), "ls-files", "-z", "--", *paths], check=True, capture_output=True
    ).stdout.decode("utf-8")
    return sorted(name for name in out.split("\0") if name)


def check_space_path(path: str) -> None:
    """Refuse any path that could carry SFS data or secrets."""
    if path.startswith(FORBIDDEN_PREFIXES) or "/.env" in path or path.endswith(".env"):
        raise SystemExit(f"Refusing to upload {path} to the Space: data, secrets and tests stay off it.")


def space_uploads(repo_root: Path, title: str) -> list[Upload]:
    """The Space's files: the Dockerfile and a README at its root, and the code at its own paths."""
    dockerfile = repo_root / "deploy" / "demo" / "Dockerfile"
    readme = space_readme(title)
    uploads = [
        Upload("Dockerfile", dockerfile, dockerfile.stat().st_size),
        Upload("README.md", None, len(readme), readme),
    ]
    for name in tracked_files(repo_root, SPACE_PATHS):
        if name in SPACE_SKIP:
            continue
        check_space_path(name)
        local = repo_root / name
        if local.is_file():  # a file deleted but not yet committed is skipped
            uploads.append(Upload(name, local, local.stat().st_size))
    return uploads


def index_uploads(index_dir: Path) -> list[Upload]:
    """The index's files (page text, vectors, BM25), relative to the index folder."""
    root = index_dir.resolve()
    if not (root / "sfs.db").is_file():
        raise SystemExit(f"No index at {index_dir} (sfs.db is missing). Build it with `sfs build` first.")
    uploads = []
    for path in sorted(root.rglob("*")):
        if path.is_file() and not INDEX_SKIP_PARTS.intersection(path.relative_to(root).parts):
            uploads.append(Upload(path.relative_to(root).as_posix(), path, path.stat().st_size))
    return uploads


def human(size: int) -> str:
    for unit in ("B", "KB", "MB", "GB"):
        if size < 1024 or unit == "GB":
            return f"{size:.0f} {unit}" if unit == "B" else f"{size:.1f} {unit}"
        size /= 1024  # type: ignore[assignment]
    return f"{size} B"


def print_files(title: str, uploads: list[Upload]) -> None:
    total = sum(u.size for u in uploads)
    print(f"{title}: {len(uploads)} files, {human(total)}")
    for u in uploads:
        print(f"  {human(u.size):>9}  {u.path_in_repo}")


def plan(args: argparse.Namespace, namespace: str) -> tuple[str, str]:
    space = f"{namespace}/{args.name}"
    dataset = f"{namespace}/{args.dataset_name or args.name + '-index'}"
    return space, dataset


def create(api: Any, args: argparse.Namespace, env: dict[str, str], space: str, dataset: str,
           index: list[Upload], code: list[Upload], namespace: str) -> None:  # fmt: skip
    from huggingface_hub import CommitOperationAdd

    open_access = bool(getattr(args, "open_access", False))
    password = None if open_access else (env.get("SFS_ACCESS_PASSWORD_SHELL") or secrets.token_urlsafe(12))
    index_token = env.get("HF_INDEX_TOKEN") or env["HF_TOKEN"]

    api.create_repo(dataset, repo_type="dataset", private=True, exist_ok=True)
    info = api.repo_info(dataset, repo_type="dataset")
    if not info.private:
        raise SystemExit(f"{dataset} exists and is not private: stopping before any upload.")
    api.create_commit(
        repo_id=dataset, repo_type="dataset", commit_message="Index for the hosted demo",
        operations=[CommitOperationAdd(path_in_repo=u.path_in_repo, path_or_fileobj=str(u.local)) for u in index],
    )  # fmt: skip
    print(f"dataset uploaded (private): {dataset}")

    values = {
        "SFS_ACCESS_PASSWORD": password, "SFS_OPEN_ACCESS": "1", "LLM_NAME": env["LLM_NAME"],
        "LLM_BASE_URL": env["LLM_BASE_URL"], "LLM_API_KEY": env["LLM_API_KEY"], "HF_TOKEN": index_token,
        "INDEX_REPO": dataset,
    }  # fmt: skip
    secrets_list = [{"key": key, "value": values[key]} for key in secret_names(open_access)]
    api.create_repo(
        space, repo_type="space", space_sdk="docker", private=not args.public_space, exist_ok=True,
        space_hardware=args.hardware, space_sleep_time=args.sleep_time, space_secrets=secrets_list,
    )  # fmt: skip
    for item in secrets_list:  # a Space that already existed keeps its old secrets otherwise
        api.add_space_secret(space, item["key"], item["value"])
    if open_access:  # a Space that had the gate keeps its password secret otherwise, and the gate with it
        try:
            api.delete_space_secret(space, "SFS_ACCESS_PASSWORD")
        except Exception as error:  # noqa: BLE001 - a Space that never had the secret answers with an error
            print(f"no password secret removed ({type(error).__name__})")
    api.create_commit(
        repo_id=space, repo_type="space", commit_message="Deploy the hosted demo",
        operations=[
            CommitOperationAdd(path_in_repo=u.path_in_repo, path_or_fileobj=u.content if u.local is None else str(u.local))
            for u in code
        ],
    )  # fmt: skip
    runtime = api.request_space_hardware(space, args.hardware, sleep_time=args.sleep_time)
    print(f"space uploaded ({'public' if args.public_space else 'private'}): {space}; stage {runtime.stage}")
    print(f"address: {space_url(namespace, args.name)}  (the first build takes several minutes)")
    if password is None:
        print("access: OPEN, no login. Everyone who has the address can ask questions.")
    elif env.get("SFS_ACCESS_PASSWORD_SHELL"):
        print("user: sfs   password: the value of the shell variable SFS_ACCESS_PASSWORD (not printed)")
    else:
        print(f"user: sfs   password (shown once, not stored anywhere by this script): {password}")


def secret_names(open_access: bool) -> list[str]:
    """Names of the secrets the Space gets: the password, or the open-access switch in its place."""
    if not open_access:
        return list(SECRET_NAMES)
    return ["SFS_OPEN_ACCESS"] + [name for name in SECRET_NAMES if name != "SFS_ACCESS_PASSWORD"]


def delete(api: Any, space: str, dataset: str, really: bool) -> None:
    for repo_id, repo_type in ((space, "space"), (dataset, "dataset")):
        if not really:
            print(f"would delete {repo_type} {repo_id}")
            continue
        api.delete_repo(repo_id, repo_type=repo_type, missing_ok=True)
        print(f"deleted {repo_type} {repo_id}")
    if not really:
        print("Dry run: nothing deleted. Add --yes-delete to delete both.")


def main(argv: list[str] | None = None, api: Any = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--repo-root", type=Path, default=REPO_ROOT, help="Repository root that holds .env and data/index")
    parser.add_argument("--name", default=DEFAULT_NAME, help="Name of the Space")
    parser.add_argument("--dataset-name", default=None, help="Name of the private dataset (default: <name>-index)")
    parser.add_argument("--hardware", default=DEFAULT_HARDWARE, help="Space hardware, for example a10g-small or l4x1")
    parser.add_argument("--sleep-time", type=int, default=DEFAULT_SLEEP_S, help="Idle seconds before the Space sleeps")
    visibility = parser.add_mutually_exclusive_group()
    visibility.add_argument("--private-space", dest="public_space", action="store_false", help="Private Space (default)")
    visibility.add_argument("--public-space", dest="public_space", action="store_true",
                            help="Public Space: anyone can open its page and read its code; the app still asks for the password")  # fmt: skip
    parser.add_argument("--open-access", action="store_true",
                        help="No login: everyone who has the address can ask questions (uses your Apertus key). "
                             "Sets SFS_OPEN_ACCESS=1 and removes the password secret")  # fmt: skip
    parser.add_argument("--yes-create", action="store_true", help="Really create and upload (default: dry run)")
    parser.add_argument("--delete", action="store_true", help="Remove the Space and the dataset (dry run without --yes-delete)")
    parser.add_argument("--yes-delete", action="store_true", help="With --delete: really delete")
    parser.set_defaults(public_space=False)
    args = parser.parse_args(argv)

    env_file = args.repo_root / ".env"
    if not env_file.is_file():
        print(f"No .env file at {env_file}")
        return 2
    env = read_env(env_file)
    needed = ["HF_TOKEN"] if args.delete else ["HF_TOKEN", "LLM_NAME", "LLM_BASE_URL", "LLM_API_KEY"]
    missing = [name for name in needed if not env.get(name)]
    if missing:
        print(f"Missing in .env: {', '.join(missing)}")
        return 2
    import os

    if os.environ.get("SFS_ACCESS_PASSWORD"):
        env["SFS_ACCESS_PASSWORD_SHELL"] = os.environ["SFS_ACCESS_PASSWORD"]

    if api is None:
        from huggingface_hub import HfApi

        api = HfApi(token=env["HF_TOKEN"])
    namespace = api.whoami()["name"]  # read only
    space, dataset = plan(args, namespace)

    if args.delete:
        delete(api, space, dataset, args.yes_delete)
        return 0

    index = index_uploads(args.repo_root / "data" / "index")
    code = space_uploads(args.repo_root, args.name)
    print("DRY RUN: nothing is created or uploaded." if not args.yes_create else "REAL RUN")
    print(f"dataset repository: {dataset}  (private)")
    print(f"space repository:   {space}  ({'PUBLIC' if args.public_space else 'private'}, Docker SDK)")
    print(f"hardware: {args.hardware}; sleep after {args.sleep_time} s idle")
    print(f"address after the build: {space_url(namespace, args.name)}")
    print(f"secrets set on the Space (names only): {', '.join(secret_names(args.open_access))}")
    print("  HF_TOKEN in the Space: " + ("HF_INDEX_TOKEN from .env" if env.get("HF_INDEX_TOKEN")
          else "HF_TOKEN from .env (Write role; a read-only HF_INDEX_TOKEN in .env would be used instead)"))  # fmt: skip
    if args.open_access:
        print("  access: OPEN, no login (--open-access); a password secret already on the Space is removed")
    else:
        print("  SFS_ACCESS_PASSWORD: " + ("from the shell variable" if env.get("SFS_ACCESS_PASSWORD_SHELL")
              else "generated at the real run and printed once"))  # fmt: skip
    print_files("dataset files (from data/index)", index)
    print_files("space files (code only)", code)
    if not args.yes_create:
        print("Dry run done. Add --yes-create to create and upload.")
        return 0
    create(api, args, env, space, dataset, index, code, namespace)
    return 0


if __name__ == "__main__":
    sys.exit(main())
