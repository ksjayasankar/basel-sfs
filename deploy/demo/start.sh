#!/usr/bin/env bash
# Start the hosted demo: fetch the index, start the helper-model server on 127.0.0.1, wait for it,
# then start the assistant's API and browser UI with the access gate on. Exits when either process
# stops, so the platform restarts the container.
#
# Environment (secrets on the hosting platform; nothing is read from a file):
#   SFS_ACCESS_PASSWORD   the password the browser asks for (user: SFS_ACCESS_USER, default sfs);
#                         required unless SFS_OPEN_ACCESS=1
#   SFS_OPEN_ACCESS       optional; 1 = start without a login when no password is set (a deliberate choice:
#                         everyone who has the address can ask questions)
#   LLM_NAME, LLM_BASE_URL, LLM_API_KEY   required; the Apertus endpoint
#   INDEX_REPO            required unless data/index already holds the index: private dataset repository id
#   HF_TOKEN              token that can read INDEX_REPO (only used for that download)
#   INDEX_REVISION        optional revision of INDEX_REPO (default: main)
#   APP_DIR               optional; default: the folder above this script's folder's parent (the image's app folder)
#   PORT                  optional; public port of the API (default 7860)
#   MODEL_SERVER_PORT     optional; internal port of the model server (default 7861)
#   MODEL_WAIT_S          optional; seconds to wait for the model server (default 900)
# MODEL_SERVER_TOKEN is generated here at every start and only shared between the two processes.
# No value of any variable is printed.
set -euo pipefail

APP_DIR="${APP_DIR:-$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)}"
PORT="${PORT:-7860}"
MODEL_SERVER_PORT="${MODEL_SERVER_PORT:-7861}"
MODEL_WAIT_S="${MODEL_WAIT_S:-900}"
PYTHON="${PYTHON:-python}"
INDEX_DIR="$APP_DIR/data/index"

say() { echo "[start] $*" >&2; }

if [ -z "${SFS_ACCESS_PASSWORD:-}" ]; then
  if [ "${SFS_OPEN_ACCESS:-}" = "1" ]; then
    say "SFS_OPEN_ACCESS=1 and no password: API and UI are open to everyone who has the address."
  else
    say "SFS_ACCESS_PASSWORD is empty: refusing to start a public API without the access gate."
    say "To run without a login on purpose, set SFS_OPEN_ACCESS=1."
    exit 2
  fi
fi
for name in LLM_NAME LLM_BASE_URL LLM_API_KEY; do
  if [ -z "${!name:-}" ]; then
    say "$name is not set."
    exit 2
  fi
done

# 1. The index: downloaded from the private dataset repository unless it is already there.
if [ ! -f "$INDEX_DIR/sfs.db" ]; then
  if [ -z "${INDEX_REPO:-}" ]; then
    say "No index at $INDEX_DIR and INDEX_REPO is not set."
    exit 2
  fi
  say "downloading the index from the private dataset repository"
  INDEX_DIR="$INDEX_DIR" "$PYTHON" - <<'PY'
import os
from huggingface_hub import snapshot_download

# HF_HUB_OFFLINE=1 (set in the image for the model weights) would forbid this one download.
path = snapshot_download(
    repo_id=os.environ["INDEX_REPO"],
    repo_type="dataset",
    revision=os.environ.get("INDEX_REVISION") or None,
    token=os.environ.get("HF_TOKEN") or None,
    local_dir=os.environ["INDEX_DIR"],
)
print("[start] index ready", flush=True)
PY
fi
if [ ! -f "$INDEX_DIR/sfs.db" ]; then
  say "The index has no sfs.db after the download."
  exit 2
fi

# 2. A fresh internal token shared by the model server and the assistant only.
MODEL_SERVER_TOKEN="$("$PYTHON" -c 'import secrets; print(secrets.token_urlsafe(32))')"
export MODEL_SERVER_TOKEN
export MODEL_SERVER_URL="http://127.0.0.1:$MODEL_SERVER_PORT"

children=()
cleanup() {
  for pid in ${children[@]+"${children[@]}"}; do kill "$pid" 2>/dev/null || true; done
  wait 2>/dev/null || true
}
trap cleanup EXIT
trap 'exit 143' TERM INT

# 3. The model server, on this machine only.
say "starting the model server on 127.0.0.1:$MODEL_SERVER_PORT"
(cd "$APP_DIR/src" && HOST=127.0.0.1 PORT="$MODEL_SERVER_PORT" HF_HUB_OFFLINE="${HF_HUB_OFFLINE:-1}" \
  exec "$PYTHON" -m model_server.app) &
model_pid=$!
children+=("$model_pid")

waited=0
until "$PYTHON" - <<'PY' 2>/dev/null
import os
import sys
import urllib.request

url = os.environ["MODEL_SERVER_URL"] + "/health"
request = urllib.request.Request(url, headers={"Authorization": "Bearer " + os.environ["MODEL_SERVER_TOKEN"]})
try:
    with urllib.request.urlopen(request, timeout=5) as response:
        sys.exit(0 if response.status == 200 else 1)
except Exception:
    sys.exit(1)
PY
do
  if ! kill -0 "$model_pid" 2>/dev/null; then
    say "the model server stopped while starting"
    exit 1
  fi
  if [ "$waited" -ge "$MODEL_WAIT_S" ]; then
    say "the model server did not answer within $MODEL_WAIT_S s"
    exit 1
  fi
  sleep 2
  waited=$((waited + 2))
done
say "model server ready after about $waited s"

# 4. The assistant: API and browser UI on all interfaces; the gate is on when SFS_ACCESS_PASSWORD is set.
# FORWARDED_ALLOW_IPS: the platform's proxy ends HTTPS, so trust its X-Forwarded-Proto; otherwise
# the UI would be sent an http:// API address from an https:// page.
say "starting the assistant on 0.0.0.0:$PORT"
(cd "$APP_DIR" && FORWARDED_ALLOW_IPS="${FORWARDED_ALLOW_IPS:-*}" PYTHONPATH="$APP_DIR/src" \
  exec "$PYTHON" -m sfs_assistant.cli serve --host 0.0.0.0 --port "$PORT") &
api_pid=$!
children+=("$api_pid")

# 5. Stop when either process stops; the EXIT trap stops the other one. (A polling loop, not
# `wait -n`, so the script also runs under the bash 3.2 of macOS for a local test.)
while kill -0 "$model_pid" 2>/dev/null && kill -0 "$api_pid" 2>/dev/null; do
  sleep 2
done
if kill -0 "$model_pid" 2>/dev/null; then stopped="assistant"; dead_pid=$api_pid; else stopped="model server"; dead_pid=$model_pid; fi
status=0
wait "$dead_pid" || status=$?
say "the $stopped stopped (exit status $status); stopping the container"
[ "$status" -eq 0 ] && status=1
exit "$status"
