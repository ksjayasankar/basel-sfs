#!/usr/bin/env bash
# One command from a fresh clone to the browser UI, everything on this machine (macOS and Linux).
#
#   scripts/run_local.sh [--yes] [--no-serve] [--port N]
#
#   --yes       build the index without asking when none exists (takes long, about 1,300 Apertus calls)
#   --no-serve  stop after the checks (and the index build); do not start the browser UI
#   --port N    port of the browser UI (default: serve.port in config/settings.yaml, 8000)
#
# Steps: check uv; create .env from .env.example when missing; uv sync --extra server; start the
# helper model server in the background when MODEL_SERVER_URL points to this machine and nothing
# answers there yet (log: data/work/model_server.log); wait until it is ready; uv run sfs doctor;
# build the index when there is none; uv run sfs serve. On exit the script stops the model server
# it started itself, and only that one. Safe to run twice: a server that already answers is reused
# and left running.
set -euo pipefail

YES=0
SERVE=1
UI_PORT_OPT=""
while [ $# -gt 0 ]; do
  case "$1" in
    --yes|-y) YES=1 ;;
    --no-serve) SERVE=0 ;;
    --port) shift; UI_PORT_OPT="${1:-}"; [ -n "$UI_PORT_OPT" ] || { echo "--port needs a number" >&2; exit 2; } ;;
    --port=*) UI_PORT_OPT="${1#--port=}" ;;
    -h|--help) sed -n '2,15p' "$0"; exit 0 ;;
    *) echo "Unknown option: $1 (see --help)" >&2; exit 2 ;;
  esac
  shift
done

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"
READY_TIMEOUT_S="${MODEL_SERVER_READY_TIMEOUT_S:-1800}"

say() { printf '\n==> %s\n' "$*"; }

# 1. uv
if ! command -v uv >/dev/null 2>&1; then
  echo "uv is not installed. Install it (https://docs.astral.sh/uv/getting-started/installation/):" >&2
  echo "  curl -LsSf https://astral.sh/uv/install.sh | sh" >&2
  echo "then open a new terminal and run this script again." >&2
  exit 1
fi

# 2. .env
if [ ! -f .env ]; then
  cp .env.example .env
  echo "Created .env from .env.example. Fill in these values in .env, then run this script again:" >&2
  echo "  LLM_NAME, LLM_BASE_URL, LLM_API_KEY   (the Apertus endpoint from the event)" >&2
  echo "  MODEL_SERVER_TOKEN                    (any long random text, for example the output of: openssl rand -hex 32)" >&2
  exit 1
fi

# 3. Packages
say "Installing packages (uv sync --extra server; the first time downloads about 1.5 GB)"
uv sync --extra server

# Reads one value from .env without printing any other (python-dotenv is a dependency).
env_value() {
  uv run --no-sync python -c 'import sys; from dotenv import dotenv_values; print((dotenv_values(".env").get(sys.argv[1]) or "").strip())' "$1"
}

missing=""
for name in LLM_NAME LLM_BASE_URL LLM_API_KEY MODEL_SERVER_URL MODEL_SERVER_TOKEN; do
  [ -n "$(env_value "$name")" ] || missing="$missing $name"
done
if [ -n "$missing" ]; then
  echo "These values are empty in .env:$missing" >&2
  echo "Fill them in, then run this script again." >&2
  exit 1
fi

# 4. Model server
MS_URL="$(env_value MODEL_SERVER_URL)"
MS_URL="${MS_URL%/}"
MS_PID=""
UI_PID=""
cleanup() {
  if [ -n "$UI_PID" ] && kill -0 "$UI_PID" 2>/dev/null; then
    kill "$UI_PID" 2>/dev/null || true
    wait "$UI_PID" 2>/dev/null || true
  fi
  if [ -n "$MS_PID" ] && kill -0 "$MS_PID" 2>/dev/null; then
    echo "Stopping the model server this script started (process $MS_PID)."
    # $MS_PID is `uv run`; its child is the Python server. A server still loading its models does
    # not react to TERM, so after 10 s both get KILL. Only these two processes are touched.
    children="$(pgrep -P "$MS_PID" 2>/dev/null || true)"
    kill "$MS_PID" $children 2>/dev/null || true
    for _ in 1 2 3 4 5 6 7 8 9 10; do
      kill -0 "$MS_PID" 2>/dev/null || break
      sleep 1
    done
    kill -KILL "$MS_PID" $children 2>/dev/null || true
    wait "$MS_PID" 2>/dev/null || true
  fi
}
trap cleanup EXIT
trap 'exit 130' INT TERM

# Any HTTP answer from /health (401 without a token) means a server is listening; it only listens
# once both models are loaded.
answers() { [ "$(curl -s -o /dev/null -m 5 -w '%{http_code}' "$MS_URL/health" || true)" != "000" ]; }

case "$MS_URL" in
  http://127.0.0.1:*|http://localhost:*)
    if answers; then
      say "A model server already answers at $MS_URL; using it (this script will not stop it)"
    else
      MS_PORT="${MS_URL##*:}"
      MS_PORT="${MS_PORT%%/*}"
      mkdir -p data/work
      LOG="$ROOT/data/work/model_server.log"
      say "Starting the model server on port $MS_PORT (log: $LOG)"
      echo "The first start downloads the two helper models (about 2.5 GB) from Hugging Face."
      # Without RERANK_MODEL the server loads the 4B re-ranker (about 8 GB, GPU only); on this
      # machine the small one is the pipeline's default.
      RERANK="$(env_value RERANK_MODEL)"
      if [ -z "$RERANK" ]; then
        RERANK="Qwen/Qwen3-Reranker-0.6B"
        echo "RERANK_MODEL is empty in .env; using $RERANK (the default for a laptop)."
      fi
      RERANK_MODEL="$RERANK" PORT="$MS_PORT" uv run --no-sync --env-file .env python -m model_server.app >"$LOG" 2>&1 &
      MS_PID=$!
      waited=0
      until answers; do
        if ! kill -0 "$MS_PID" 2>/dev/null; then
          MS_PID=""
          echo "The model server stopped during start-up. Last lines of $LOG:" >&2
          tail -n 20 "$LOG" >&2
          exit 1
        fi
        if [ "$waited" -ge "$READY_TIMEOUT_S" ]; then
          echo "The model server was not ready after $READY_TIMEOUT_S s (see $LOG)." >&2
          echo "A slow first download can take longer: set MODEL_SERVER_READY_TIMEOUT_S=3600 and run again." >&2
          exit 1
        fi
        sleep 5
        waited=$((waited + 5))
        [ $((waited % 60)) -eq 0 ] && echo "  still loading after ${waited} s (downloads on first start; see $LOG)"
      done
      echo "Model server ready after about ${waited} s."
    fi
    ;;
  *)
    say "MODEL_SERVER_URL points to another machine ($MS_URL); no local model server is started"
    ;;
esac

# 5. Preflight
say "Checking the setup (uv run sfs doctor)"
doctor_ok=1
uv run --no-sync sfs doctor || doctor_ok=0

# 6. Index
if [ ! -f data/index/sfs.db ] || [ ! -f data/index/text_vecs.npy ]; then
  files=$(find data/raw -type f ! -name '.*' 2>/dev/null | wc -l | tr -d ' ')
  if [ "$files" = "0" ]; then
    echo "No index and no documents. Unpack the SFS document set into data/raw/ (folders as delivered), then run this script again." >&2
    exit 1
  fi
  say "No index yet. Building it reads $files files and calls Apertus about 1,300 times for the full set."
  echo "On a laptop this takes well over half an hour (see README, 'What takes how long')."
  if [ "$YES" -ne 1 ]; then
    if [ ! -t 0 ]; then
      echo "Not asking without a terminal: run again with --yes to build the index." >&2
      exit 1
    fi
    read -r -p "Build the index now? [y/N] " reply
    case "$reply" in y|Y|yes|YES) ;; *) echo "Not built. Run 'uv run sfs ingest' or this script with --yes later."; exit 1 ;; esac
  fi
  ingest_code=0
  uv run --no-sync sfs ingest || ingest_code=$?
  if [ "$ingest_code" -eq 3 ]; then
    echo "The index was built but is INCOMPLETE (ingest stopped early, see the message above)." >&2
  elif [ "$ingest_code" -ne 0 ]; then
    echo "The index build failed (exit code $ingest_code). Fix the error above and run this script again." >&2
    exit 1
  fi
  say "Checking the setup again"
  doctor_ok=1
  uv run --no-sync sfs doctor || doctor_ok=0
fi

if [ "$doctor_ok" -ne 1 ]; then
  echo "sfs doctor reports a problem (FAIL lines above). Fix it and run this script again." >&2
  exit 1
fi

if [ "$SERVE" -ne 1 ]; then
  say "Ready. Ask from the command line with: uv run sfs ask \"your question\""
  if [ -n "$MS_PID" ]; then
    echo "(The model server started here stops now; 'uv run sfs ask' needs one running: start it with"
    echo " 'uv run --env-file .env python -m model_server.app' in another terminal.)"
  fi
  exit 0
fi

# 7. Browser UI
UI_PORT="${UI_PORT_OPT:-$(uv run --no-sync python -c 'from sfs_assistant.config import load_settings; print(load_settings().serve.port)')}"
say "Starting the browser UI: open http://127.0.0.1:$UI_PORT   (Ctrl+C stops it and the model server)"
# In the background so that Ctrl+C or a TERM to this script reaches the trap, which stops both servers.
uv run --no-sync sfs serve --port "$UI_PORT" &
UI_PID=$!
wait "$UI_PID"
