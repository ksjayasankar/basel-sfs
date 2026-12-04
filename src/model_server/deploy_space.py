"""Deploy this folder as a private Hugging Face Docker Space on a GPU.

Usage, from the repository root:

    uv run python src/model_server/deploy_space.py [--name sfs-model-server] [--hardware a10g-small]

Reads two values from the repository's `.env` and prints neither:

- `HF_TOKEN`: a Hugging Face token with the Write role for the target account.
- `MODEL_SERVER_TOKEN`: the token callers of the model server must send. It becomes a Space secret.

The Space is created with its GPU, sleep time and secret in one call. Created on free hardware
first, a Docker Space is refused with HTTP 402 on an account without a PRO subscription.

The last two lines printed are the Space id and the value for `MODEL_SERVER_URL` in `.env`. The
first build downloads the model weights and takes several minutes; `check_server.py` then confirms
the server answers.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from huggingface_hub import HfApi

REPO_ROOT = Path(__file__).resolve().parents[2]
# Files in this folder that the Space does not need to run.
NOT_UPLOADED = ["__pycache__/*", "*.pyc", "deploy_space.py"]


def read_env(path: Path) -> dict[str, str]:
    """Key and value pairs of a `.env` file. Comment lines and blank lines are skipped."""
    values: dict[str, str] = {}
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        values[key.strip()] = value.strip().strip('"').strip("'")
    return values


def space_url(namespace: str, name: str) -> str:
    """Public host name of a Space: lower case, with `_` and `.` in the namespace turned into `-`."""
    host = f"{namespace}-{name}".lower().replace("_", "-").replace(".", "-")
    return f"https://{host}.hf.space"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--repo-root", type=Path, default=REPO_ROOT, help="Repository root that holds .env")
    parser.add_argument("--name", default="sfs-model-server", help="Name of the Space")
    parser.add_argument("--hardware", default="a10g-small", help="Space hardware, for example a10g-small or l4x1")
    parser.add_argument("--sleep-time", type=int, default=1800, help="Seconds of idle time before the Space sleeps")
    args = parser.parse_args()

    env_file = args.repo_root / ".env"
    if not env_file.is_file():
        print(f"No .env file at {env_file}")
        return 2
    env = read_env(env_file)
    hf_token = env.get("HF_TOKEN", "")
    server_token = env.get("MODEL_SERVER_TOKEN", "")
    if not hf_token:
        print("HF_TOKEN is missing in .env")
        return 2
    if not server_token:
        print("MODEL_SERVER_TOKEN is missing in .env")
        return 2

    api = HfApi(token=hf_token)
    who = api.whoami()
    namespace = who["name"]
    role = ((who.get("auth") or {}).get("accessToken") or {}).get("role")
    print(f"token role: {role}")
    repo = f"{namespace}/{args.name}"

    api.create_repo(
        repo,
        repo_type="space",
        space_sdk="docker",
        private=True,
        exist_ok=True,
        space_hardware=args.hardware,
        space_sleep_time=args.sleep_time,
        space_secrets=[{"key": "MODEL_SERVER_TOKEN", "value": server_token}],
    )
    print("space ready (private); hardware, sleep time and secret set at creation")

    api.upload_folder(
        repo_id=repo,
        repo_type="space",
        folder_path=str(Path(__file__).resolve().parent),
        ignore_patterns=NOT_UPLOADED,
        commit_message="Deploy model server",
    )
    print("code uploaded")

    # For a Space that already existed, creation changes nothing; this sets hardware and sleep time.
    runtime = api.request_space_hardware(repo, args.hardware, sleep_time=args.sleep_time)
    print(f"hardware requested: {args.hardware}; stage: {runtime.stage}; sleep after {args.sleep_time} s")
    print(f"SPACE_ID={repo}")
    print(f"MODEL_SERVER_URL={space_url(namespace, args.name)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
