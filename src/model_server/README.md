---
title: SFS Model Server
sdk: docker
app_port: 7860
suggested_hardware: a10g-small
startup_duration_timeout: 1h
pinned: false
license: apache-2.0
short_description: Embeddings and re-ranking for the SFS assistant
---

# SFS model server

Small FastAPI service for the SFS Product Knowledge Assistant (PRD section 8). It serves:

| Endpoint | Input | Output |
|---|---|---|
| `POST /embed` | `{"texts": [...], "kind": "query" or "document"}` or `{"images": [base64, ...]}` | `{"vectors": [[...]], "dim": 768, "model": "...", "normalized": true}` |
| `POST /rerank` | `{"query": "...", "documents": [...], "instruction": "...", "model": "...", "max_doc_tokens": 1024}` | `{"scores": [...], "model": "..."}` |
| `GET /health` | none | model names, device, dtype per model, image input loaded, limits, library versions |

- Embeddings: `google/embeddinggemma-2` through sentence-transformers, text and image encoders
  only (`config_kwargs={"audio_config": None}`). Queries use the prompt `SearchQuery`
  (`task: search result | query: `), documents use `Document` (`title: none | text: `). Images are
  passed as `{"image": ...}` with no prompt. Vectors are L2-normalised float32, 768 dimensions.
  Send exactly one of `texts` or `images`; `kind` is required with `texts` and not allowed with
  `images`. Base64 images may be plain or data URLs.
- Re-ranking: Qwen3-Reranker exactly as on its model card (system prefix, `<Instruct>/<Query>/<Document>`
  format, suffix with the empty think block); the score is P("yes") from the "yes" and "no" logits
  at the last position. Each document is cut to `max_doc_tokens` tokens (default
  `RERANK_MAX_TOKENS`, 1,024) before formatting; the suffix is never cut. Documents are sorted by
  length and packed into batches under `RERANK_TOKEN_BUDGET` padded tokens; scores come back in
  the original order. Without `instruction` (or with an empty one) the default is
  "Given a question, judge whether the document page contains the information that answers the question".
  `model` picks one of the loaded re-rankers (422 for an unknown name); the default is the first
  name in `RERANK_MODEL`.
- One accelerator serves all requests: model calls queue behind a single lock and run in a worker
  thread, so concurrent callers wait instead of running out of memory, and the event loop stays free.
- Nothing from request bodies is logged, including on validation errors. The log shows method,
  path, status, item and token counts and durations.

## Authentication

Every request, including `/health`, needs the token from `MODEL_SERVER_TOKEN`, in one of two forms:

1. `Authorization: Bearer <MODEL_SERVER_TOKEN>` (on-premise and laptop, PRD section 8).
2. `X-Model-Server-Token: <MODEL_SERVER_TOKEN>` (private Hugging Face Space). The Hugging Face edge
   requires `Authorization: Bearer <HF token>` on every request to a private Space, so our token
   travels in this header instead. When `X-Model-Server-Token` is present it alone decides, and
   `Authorization` is ignored (never validated, stored or logged).

Both comparisons run in constant time. Anything else gets 401. The server refuses to start if
`MODEL_SERVER_TOKEN` is unset or empty.

## Configuration (environment variables)

| Variable | Default | Meaning |
|---|---|---|
| `MODEL_SERVER_TOKEN` | required | Shared token (set as a Space secret) |
| `EMBED_MODEL` | `google/embeddinggemma-2` | Embedding model |
| `RERANK_MODEL` | `Qwen/Qwen3-Reranker-4B` (image: `Qwen/Qwen3-Reranker-0.6B`, the pipeline's default since 5 December 2026) | One name, or several separated by commas; the first is the default |
| `HOST` / `PORT` | `127.0.0.1` / `7860` (image: `0.0.0.0`) | Listen address |
| `RERANK_MAX_TOKENS` | `1024` | Default per-document token cap |
| `RERANK_MAX_SEQ_TOKENS` | `8192` | Cap for a whole re-ranker input (and the highest allowed `max_doc_tokens`) |
| `RERANK_TOKEN_BUDGET` | `32768` on CUDA, `8192` otherwise | Padded tokens per re-ranker batch |
| `EMBED_BATCH_SIZE` | `16` | Encode batch size |
| `MAX_REQUEST_BYTES` | `67108864` | Larger bodies get 413; POST without Content-Length gets 411 |
| `EMBED_MAX_ITEMS` / `EMBED_MAX_IMAGES` | `256` / `32` | Items per `/embed` request (413 above) |
| `RERANK_MAX_DOCUMENTS` | `256` | Documents per `/rerank` request (413 above) |
| `MAX_TEXT_CHARS` | `200000` | Characters per text, query, document or instruction (413 above) |
| `MAX_IMAGE_BYTES` / `MAX_IMAGE_PIXELS` | `20971520` / `50000000` | Per decoded image (413 above) |
| `LOG_LEVEL` | `INFO` | Log level |

Device: CUDA if available, else MPS, else CPU. dtype: bfloat16 on CUDA for every model, float32 on
MPS and CPU. float16 is never used (EmbeddingGemma 2 overflows in float16).

## Run on a laptop

```bash
export MODEL_SERVER_TOKEN=$(python -c "import secrets; print(secrets.token_urlsafe(32))")
EMBED_MODEL=google/embeddinggemma-2 RERANK_MODEL=Qwen/Qwen3-Reranker-0.6B \
  PYTHONPATH=src python -m model_server.app          # or: uv run python -m model_server.app
python src/model_server/check_server.py --url http://127.0.0.1:7860 \
  --expect-rerank-models Qwen/Qwen3-Reranker-0.6B
```

`check_server.py` checks auth (401 for a wrong or missing token), the model names, that a German
question ranks the matching English passage first by embedding cosine and by re-rank score,
vector shape and unit length, the image path, that re-rank scores follow a shuffled input order,
and prints timings. It reads `MODEL_SERVER_TOKEN`; if the variable named by `--hf-token-env`
(default `HF_TOKEN`) is set it uses the private-Space header form. Exit code 0 means all passed.

## Deploy as a Hugging Face Docker Space

This folder is the Space repository as it is: the YAML block above is the Space configuration
and the `Dockerfile` builds from this folder only. The image downloads the model weights at build
time (about 2.5 GB for EmbeddingGemma 2 and Qwen3-Reranker-0.6B; about 10.7 GB when the Space variable
`RERANK_MODEL` also names Qwen3-Reranker-4B) and runs with
`HF_HUB_OFFLINE=1`, so a wake from sleep only loads from local disk.

```bash
# .env holds HF_TOKEN (Write role) and MODEL_SERVER_TOKEN
uv run python src/model_server/deploy_space.py --name sfs-model-server --hardware a10g-small
```

`deploy_space.py` creates the private Space with its GPU, the sleep time and the
`MODEL_SERVER_TOKEN` secret in one call, uploads this folder and prints the Space id and the
value for `MODEL_SERVER_URL`. The GPU must be requested at creation: on an account without a PRO
subscription, a Docker Space created on free hardware is refused with HTTP 402. The first build
took about 3 minutes and the first start about 7 minutes (4 December 2026, `a10g-small`). Then:

```bash
export MODEL_SERVER_TOKEN=... HF_TOKEN=...
uv run python src/model_server/check_server.py --url https://<namespace>-sfs-model-server.hf.space
```

- Hardware: `a10g-small` (A10G, 24 GB) or `l4x1` (L4, 24 GB).
- Secret: `MODEL_SERVER_TOKEN`. Optional variables: `EMBED_MODEL`, `RERANK_MODEL` (Spaces pass
  variables to the build as build arguments too, so the image downloads what they name), plus
  any limit from the table above.
- Sleep time: 30 minutes (PRD section 8), set above or in Settings > Sleep time.
- URL: `https://<namespace>-sfs-model-server.hf.space`. Callers of a private Space send
  `Authorization: Bearer <HF token>` and `X-Model-Server-Token: <MODEL_SERVER_TOKEN>`.
