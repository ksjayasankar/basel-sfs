"""Model server: text and image embeddings (EmbeddingGemma 2) and re-ranking (Qwen3-Reranker).

Endpoints (PRD section 8):

- ``POST /embed``   ``{"texts": [...], "kind": "query" | "document"}`` or ``{"images": [base64, ...]}``
- ``POST /rerank``  ``{"query": "...", "documents": [...], "instruction": "...", "model": "...",
  "max_doc_tokens": 1024}`` (``instruction``, ``model`` and ``max_doc_tokens`` are optional)
- ``GET /health``   model names, device, dtypes, library versions

Every request needs the shared token from ``MODEL_SERVER_TOKEN``, either as
``Authorization: Bearer <token>`` or as ``X-Model-Server-Token: <token>`` (the second form is for
private Hugging Face Spaces, whose edge takes the ``Authorization`` header for the Hugging Face
token). Request bodies contain confidential SFS text, so nothing from a body is ever logged.

Start with ``python -m model_server.app``. Configuration comes from environment variables; see
``Settings.from_env`` and the README in this folder.
"""

from __future__ import annotations

import os

# These must be set before torch is imported. The MPS fallback lets the rare operator that Apple
# GPUs lack run on the CPU instead of failing; tokenizer threads would otherwise fight with the
# worker threads that run the models.
os.environ.setdefault("PYTORCH_ENABLE_MPS_FALLBACK", "1")
os.environ.setdefault("TOKENIZERS_PARALLELISM", "false")

import asyncio
import base64
import binascii
import gc
import hmac
import io
import json
import logging
import platform
import sys
import time
from collections.abc import Callable, Mapping, Sequence
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from importlib import metadata
from typing import Any, Literal, Protocol, TypeVar

import numpy as np
import torch
from fastapi import FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from PIL import Image
from pydantic import BaseModel, ConfigDict, Field, model_validator
from starlette.concurrency import run_in_threadpool
from starlette.types import ASGIApp, Message, Receive, Scope, Send

logger = logging.getLogger("model_server")

T = TypeVar("T")

# Prompt names defined in EmbeddingGemma 2's config_sentence_transformers.json and model card.
QUERY_PROMPT_NAME = "SearchQuery"
DOCUMENT_PROMPT_NAME = "Document"
# EmbeddingGemma 2's context window (model card).
EMBED_MAX_SEQ_TOKENS = 8192

# Qwen3-Reranker input format, copied from the "Using Transformers" section of its model card.
RERANK_PREFIX = (
    "<|im_start|>system\nJudge whether the Document meets the requirements based on the Query and "
    'the Instruct provided. Note that the answer can only be "yes" or "no".<|im_end|>\n'
    "<|im_start|>user\n"
)
RERANK_SUFFIX = "<|im_end|>\n<|im_start|>assistant\n<think>\n\n</think>\n\n"
DEFAULT_RERANK_INSTRUCTION = (
    "Given a question, judge whether the document page contains the information that answers "
    "the question"
)


def format_rerank_pair(instruction: str, query: str, document: str) -> str:
    """Return the card's ``format_instruction`` text for one query-document pair."""
    return f"<Instruct>: {instruction}\n<Query>: {query}\n<Document>: {document}"


# ---------------------------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------------------------


class ConfigError(Exception):
    """Raised when the environment does not describe a valid server configuration."""


def _env_int(env: Mapping[str, str], name: str, default: int, minimum: int = 1) -> int:
    raw = env.get(name, "").strip()
    if not raw:
        return default
    try:
        value = int(raw)
    except ValueError as exc:
        raise ConfigError(f"{name} must be an integer, got {raw!r}") from exc
    if value < minimum:
        raise ConfigError(f"{name} must be at least {minimum}, got {value}")
    return value


@dataclass(frozen=True)
class Settings:
    """Server configuration read from environment variables."""

    token: str = field(repr=False)
    embed_model: str = "google/embeddinggemma-2"
    rerank_models: tuple[str, ...] = ("Qwen/Qwen3-Reranker-4B",)
    host: str = "127.0.0.1"
    port: int = 7860
    log_level: str = "INFO"
    # Default per-document token cap for re-ranking (PRD: rerank_max_tokens).
    rerank_max_tokens: int = 1024
    # Hard cap on one re-ranker input sequence (the card's max_length).
    rerank_max_seq_tokens: int = 8192
    # Padded tokens per re-ranker batch; None picks a value for the device at startup.
    rerank_token_budget: int | None = None
    embed_batch_size: int = 16
    max_request_bytes: int = 64 * 1024 * 1024
    embed_max_items: int = 256
    embed_max_images: int = 32
    rerank_max_documents: int = 256
    max_text_chars: int = 200_000
    max_image_bytes: int = 20 * 1024 * 1024
    max_image_pixels: int = 50_000_000

    @property
    def default_rerank_model(self) -> str:
        return self.rerank_models[0]

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> Settings:
        """Build settings from the environment. Raises ConfigError on a missing token or bad values."""
        env = os.environ if env is None else env
        token = env.get("MODEL_SERVER_TOKEN", "").strip()
        if not token:
            raise ConfigError(
                "MODEL_SERVER_TOKEN is unset or empty. The model server refuses to run without a token."
            )
        embed_model = env.get("EMBED_MODEL", "").strip() or cls.embed_model
        rerank_raw = env.get("RERANK_MODEL", "").strip()
        rerank_models = tuple(n.strip() for n in rerank_raw.split(",") if n.strip()) or cls.rerank_models
        if len(set(rerank_models)) != len(rerank_models):
            raise ConfigError("RERANK_MODEL lists the same model twice")
        budget_raw = env.get("RERANK_TOKEN_BUDGET", "").strip()
        budget = _env_int(env, "RERANK_TOKEN_BUDGET", 0) if budget_raw else None
        settings = cls(
            token=token,
            embed_model=embed_model,
            rerank_models=rerank_models,
            host=env.get("HOST", "").strip() or cls.host,
            port=_env_int(env, "PORT", cls.port),
            log_level=(env.get("LOG_LEVEL", "").strip() or cls.log_level).upper(),
            rerank_max_tokens=_env_int(env, "RERANK_MAX_TOKENS", cls.rerank_max_tokens),
            rerank_max_seq_tokens=_env_int(env, "RERANK_MAX_SEQ_TOKENS", cls.rerank_max_seq_tokens, 256),
            rerank_token_budget=budget,
            embed_batch_size=_env_int(env, "EMBED_BATCH_SIZE", cls.embed_batch_size),
            max_request_bytes=_env_int(env, "MAX_REQUEST_BYTES", cls.max_request_bytes),
            embed_max_items=_env_int(env, "EMBED_MAX_ITEMS", cls.embed_max_items),
            embed_max_images=_env_int(env, "EMBED_MAX_IMAGES", cls.embed_max_images),
            rerank_max_documents=_env_int(env, "RERANK_MAX_DOCUMENTS", cls.rerank_max_documents),
            max_text_chars=_env_int(env, "MAX_TEXT_CHARS", cls.max_text_chars),
            max_image_bytes=_env_int(env, "MAX_IMAGE_BYTES", cls.max_image_bytes),
            max_image_pixels=_env_int(env, "MAX_IMAGE_PIXELS", cls.max_image_pixels),
        )
        if settings.rerank_max_tokens > settings.rerank_max_seq_tokens:
            raise ConfigError("RERANK_MAX_TOKENS must not exceed RERANK_MAX_SEQ_TOKENS")
        return settings


# ---------------------------------------------------------------------------------------------
# Device and dtype
# ---------------------------------------------------------------------------------------------


def select_device() -> str:
    """CUDA if available, else Apple MPS, else CPU."""
    if torch.cuda.is_available():
        return "cuda"
    if torch.backends.mps.is_available():
        return "mps"
    return "cpu"


def select_dtype(device: str) -> torch.dtype:
    """bfloat16 on CUDA, float32 elsewhere. Never float16: EmbeddingGemma 2 overflows in it."""
    return torch.bfloat16 if device == "cuda" else torch.float32


def dtype_name(dtype: torch.dtype) -> str:
    return str(dtype).removeprefix("torch.")


def default_token_budget(device: str) -> int:
    """Padded tokens per re-ranker batch when RERANK_TOKEN_BUDGET is not set."""
    return 32_768 if device == "cuda" else 8_192


# ---------------------------------------------------------------------------------------------
# Authentication
# ---------------------------------------------------------------------------------------------


def is_authorized(x_token: bytes | None, authorization: bytes | None, expected: bytes) -> bool:
    """Check the shared token in constant time.

    When ``X-Model-Server-Token`` is present it alone decides, and ``Authorization`` is ignored
    (on a private Hugging Face Space it carries the Hugging Face token). Otherwise the token must
    arrive as ``Authorization: Bearer <token>``.
    """
    if x_token is not None:
        return hmac.compare_digest(x_token.strip(), expected)
    if authorization is None:
        return False
    scheme, _, credentials = authorization.strip().partition(b" ")
    if scheme.lower() != b"bearer":
        return False
    return hmac.compare_digest(credentials.strip(), expected)


class GuardMiddleware:
    """Outermost layer: token check, body size limit and a body-free access log.

    Runs before FastAPI parses anything, so unauthenticated callers never reach validation.
    """

    def __init__(self, app: ASGIApp, token: str, max_request_bytes: int) -> None:
        self.app = app
        self._expected = token.encode("utf-8")
        self._max_bytes = max_request_bytes

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        started = time.perf_counter()
        status_holder: dict[str, int] = {"status": 0}

        async def send_with_status(message: Message) -> None:
            if message["type"] == "http.response.start":
                status_holder["status"] = int(message["status"])
            await send(message)

        try:
            headers: dict[bytes, bytes] = {}
            for key, value in scope["headers"]:
                headers.setdefault(key.lower(), value)  # first occurrence wins
            if not is_authorized(
                headers.get(b"x-model-server-token"), headers.get(b"authorization"), self._expected
            ):
                await _send_json(
                    send_with_status,
                    401,
                    {"detail": "Missing or invalid token."},
                    extra_headers=[(b"www-authenticate", b"Bearer")],
                )
                return
            if scope["method"] in ("POST", "PUT", "PATCH"):
                length_raw = headers.get(b"content-length")
                if length_raw is None or not length_raw.isdigit():
                    await _send_json(
                        send_with_status, 411, {"detail": "A Content-Length header is required."}
                    )
                    return
                if int(length_raw) > self._max_bytes:
                    await _send_json(
                        send_with_status,
                        413,
                        {"detail": f"Request body exceeds MAX_REQUEST_BYTES ({self._max_bytes} bytes)."},
                    )
                    return
            await self.app(scope, receive, send_with_status)
        finally:
            logger.info(
                "%s %s -> %d in %.1f ms",
                scope["method"],
                scope["path"],
                status_holder["status"],
                (time.perf_counter() - started) * 1000,
            )


async def _send_json(
    send: Send,
    status: int,
    body: dict[str, Any],
    extra_headers: list[tuple[bytes, bytes]] | None = None,
) -> None:
    payload = json.dumps(body).encode("utf-8")
    headers = [(b"content-type", b"application/json"), (b"content-length", str(len(payload)).encode())]
    await send({"type": "http.response.start", "status": status, "headers": headers + (extra_headers or [])})
    await send({"type": "http.response.body", "body": payload})


# ---------------------------------------------------------------------------------------------
# Re-ranker helpers (pure functions, unit tested)
# ---------------------------------------------------------------------------------------------


def pack_batches(lengths: Sequence[int], token_budget: int) -> list[list[int]]:
    """Group sequence indices into batches whose padded size stays within ``token_budget``.

    Sequences are sorted longest first so each batch pads to its first member, and the largest
    batch runs first (an out-of-memory error shows up at once). A batch costs
    ``longest length x batch size`` tokens. A single sequence longer than the budget forms a
    batch of its own rather than being dropped.
    """
    order = sorted(range(len(lengths)), key=lambda i: lengths[i], reverse=True)
    batches: list[list[int]] = []
    current: list[int] = []
    current_max = 0
    for index in order:
        length = lengths[index]
        if current and max(current_max, length) * (len(current) + 1) > token_budget:
            batches.append(current)
            current, current_max = [], 0
        current.append(index)
        current_max = max(current_max, length)
    if current:
        batches.append(current)
    return batches


def left_pad(sequences: Sequence[Sequence[int]], pad_id: int) -> tuple[torch.Tensor, torch.Tensor]:
    """Left-pad token sequences so the last position of every row is its real last token."""
    width = max(len(s) for s in sequences)
    input_ids = torch.full((len(sequences), width), pad_id, dtype=torch.long)
    attention_mask = torch.zeros((len(sequences), width), dtype=torch.long)
    for row, seq in enumerate(sequences):
        if seq:
            input_ids[row, width - len(seq) :] = torch.tensor(list(seq), dtype=torch.long)
            attention_mask[row, width - len(seq) :] = 1
    return input_ids, attention_mask


@dataclass
class RerankOutcome:
    scores: list[float]
    total_tokens: int
    batches: int


class QwenReranker:
    """Qwen3-Reranker scored exactly as on its model card: P("yes") from the yes/no logits."""

    def __init__(self, name: str, tokenizer: Any, model: Any, device: str, dtype: torch.dtype) -> None:
        self.name = name
        self.tokenizer = tokenizer
        self.model = model
        self.device = device
        self.dtype = dtype
        self.prefix_ids: list[int] = list(tokenizer.encode(RERANK_PREFIX, add_special_tokens=False))
        self.suffix_ids: list[int] = list(tokenizer.encode(RERANK_SUFFIX, add_special_tokens=False))
        self.yes_id: int = int(tokenizer.convert_tokens_to_ids("yes"))
        self.no_id: int = int(tokenizer.convert_tokens_to_ids("no"))
        pad_id = getattr(tokenizer, "pad_token_id", None)
        if pad_id is None:
            pad_id = tokenizer.eos_token_id
        self.pad_id: int = int(pad_id)

    @classmethod
    def load(cls, name: str, device: str, dtype: torch.dtype) -> QwenReranker:
        from transformers import AutoModelForCausalLM, AutoTokenizer

        tokenizer = AutoTokenizer.from_pretrained(name, padding_side="left")
        model = AutoModelForCausalLM.from_pretrained(name, dtype=dtype).to(device).eval()
        return cls(name, tokenizer, model, device, dtype)

    def truncate_documents(self, documents: Sequence[str], max_doc_tokens: int) -> list[str]:
        """Cut each document after its first ``max_doc_tokens`` tokens, at a token boundary."""
        encoded = self.tokenizer(
            list(documents), add_special_tokens=False, return_offsets_mapping=True
        )
        truncated: list[str] = []
        for doc, ids, offsets in zip(documents, encoded["input_ids"], encoded["offset_mapping"], strict=True):
            if len(ids) <= max_doc_tokens:
                truncated.append(doc)
            else:
                truncated.append(doc[: offsets[max_doc_tokens - 1][1]])
        return truncated

    def build_sequences(
        self,
        query: str,
        documents: Sequence[str],
        instruction: str,
        max_doc_tokens: int,
        max_seq_tokens: int,
    ) -> list[list[int]]:
        """Token ids per document: card prefix + formatted pair + card suffix.

        The document is truncated first; the whole body is then capped so that prefix, body and
        suffix fit in ``max_seq_tokens``. The suffix is always kept whole, because the score is
        read at its last position.
        """
        docs = self.truncate_documents(documents, max_doc_tokens)
        bodies = [format_rerank_pair(instruction, query, doc) for doc in docs]
        body_ids = self.tokenizer(bodies)["input_ids"]
        body_max = max(1, max_seq_tokens - len(self.prefix_ids) - len(self.suffix_ids))
        return [self.prefix_ids + list(ids[:body_max]) + self.suffix_ids for ids in body_ids]

    def score_sequences(self, sequences: Sequence[Sequence[int]], token_budget: int) -> list[float]:
        """Score token sequences in budget-sized batches and return scores in input order."""
        scores: list[float | None] = [None] * len(sequences)
        for batch in pack_batches([len(s) for s in sequences], token_budget):
            input_ids, attention_mask = left_pad([sequences[i] for i in batch], self.pad_id)
            with torch.inference_mode():
                output = self.model(
                    input_ids=input_ids.to(self.device),
                    attention_mask=attention_mask.to(self.device),
                    use_cache=False,
                    logits_to_keep=1,  # only the last position is needed; saves vocab x length memory
                )
                last = output.logits[:, -1, :]
                pair = torch.stack([last[:, self.no_id], last[:, self.yes_id]], dim=1).float()
                probs = torch.nn.functional.log_softmax(pair, dim=1)[:, 1].exp().cpu().tolist()
            for index, prob in zip(batch, probs, strict=True):
                scores[index] = float(prob)
        if any(s is None for s in scores):
            raise RuntimeError("internal error: a document was not scored")
        return [float(s) for s in scores if s is not None]

    def rerank(
        self,
        query: str,
        documents: Sequence[str],
        instruction: str,
        max_doc_tokens: int,
        max_seq_tokens: int,
        token_budget: int,
    ) -> RerankOutcome:
        sequences = self.build_sequences(query, documents, instruction, max_doc_tokens, max_seq_tokens)
        scores = self.score_sequences(sequences, token_budget)
        return RerankOutcome(
            scores=scores,
            total_tokens=sum(len(s) for s in sequences),
            batches=len(pack_batches([len(s) for s in sequences], token_budget)),
        )


# ---------------------------------------------------------------------------------------------
# Embedder
# ---------------------------------------------------------------------------------------------


def l2_normalize(vectors: np.ndarray) -> np.ndarray:
    """Return float32 rows of unit length (rows of all zeros stay zero)."""
    array = np.asarray(vectors, dtype=np.float32)
    if array.ndim == 1:
        array = array[None, :]
    norms = np.linalg.norm(array, axis=1, keepdims=True)
    return (array / np.maximum(norms, 1e-12)).astype(np.float32)


class Embedder(Protocol):
    name: str
    dtype: torch.dtype
    dim: int
    image_input: bool

    def embed_texts(self, texts: Sequence[str], kind: Literal["query", "document"]) -> np.ndarray: ...

    def embed_images(self, images: Sequence[Image.Image]) -> np.ndarray: ...


class Reranker(Protocol):
    name: str
    dtype: torch.dtype

    def rerank(
        self,
        query: str,
        documents: Sequence[str],
        instruction: str,
        max_doc_tokens: int,
        max_seq_tokens: int,
        token_budget: int,
    ) -> RerankOutcome: ...


class GemmaEmbedder:
    """EmbeddingGemma 2 through sentence-transformers, text and image encoders only."""

    def __init__(self, name: str, model: Any, dtype: torch.dtype, batch_size: int) -> None:
        self.name = name
        self.model = model
        self.dtype = dtype
        self.batch_size = batch_size
        dim = model.get_embedding_dimension()
        if dim is None:
            raise RuntimeError(f"{name} does not report an embedding dimension")
        self.dim = int(dim)
        # model.supports("image") reflects the processor and stays True even when the vision
        # encoder was not loaded, so look at the loaded model's config instead.
        hf_model = getattr(model[0], "model", None)
        vision_config = getattr(getattr(hf_model, "config", None), "vision_config", None)
        self.image_input = bool(model.supports("image")) and vision_config is not None
        missing = {QUERY_PROMPT_NAME, DOCUMENT_PROMPT_NAME} - set(model.prompts)
        if missing:
            raise RuntimeError(f"{name} lacks the prompt names {sorted(missing)}")

    @classmethod
    def load(cls, name: str, device: str, dtype: torch.dtype, batch_size: int) -> GemmaEmbedder:
        from sentence_transformers import SentenceTransformer

        model = SentenceTransformer(
            name,
            device=device,
            model_kwargs={"dtype": dtype},
            # Text and image only; skipping the audio encoder saves about 300M parameters.
            config_kwargs={"audio_config": None},
        )
        model.eval()
        # The checkpoint reports no usable limit (about 1e30); the card's context window is 8,192
        # tokens, so cap there and let sentence-transformers truncate longer pages.
        if model.max_seq_length is None or model.max_seq_length > EMBED_MAX_SEQ_TOKENS:
            model.max_seq_length = EMBED_MAX_SEQ_TOKENS
        return cls(name, model, dtype, batch_size)

    def embed_texts(self, texts: Sequence[str], kind: Literal["query", "document"]) -> np.ndarray:
        prompt_name = QUERY_PROMPT_NAME if kind == "query" else DOCUMENT_PROMPT_NAME
        with torch.inference_mode():
            vectors = self.model.encode(
                list(texts),
                prompt_name=prompt_name,
                batch_size=self.batch_size,
                convert_to_numpy=True,
                normalize_embeddings=True,
                show_progress_bar=False,
            )
        return l2_normalize(vectors)

    def embed_images(self, images: Sequence[Image.Image]) -> np.ndarray:
        # Images go in as {"image": ...} with no prompt, as the model card prescribes.
        with torch.inference_mode():
            vectors = self.model.encode(
                [{"image": image} for image in images],
                batch_size=self.batch_size,
                convert_to_numpy=True,
                normalize_embeddings=True,
                show_progress_bar=False,
            )
        return l2_normalize(vectors)


# ---------------------------------------------------------------------------------------------
# Loading
# ---------------------------------------------------------------------------------------------


@dataclass
class LoadedModels:
    device: str
    embedder: Embedder
    rerankers: dict[str, Reranker]  # insertion order = RERANK_MODEL order; first is the default
    token_budget: int


ModelLoader = Callable[[Settings], LoadedModels]


def load_models(settings: Settings) -> LoadedModels:
    """Load every configured model onto the best device and warm each one up."""
    device = select_device()
    dtype = select_dtype(device)
    logger.info("Device %s, dtype %s", device, dtype_name(dtype))

    started = time.perf_counter()
    embedder = GemmaEmbedder.load(settings.embed_model, device, dtype, settings.embed_batch_size)
    logger.info(
        "Loaded %s in %.1f s (dim %d, image input %s, max_seq_length %s)",
        settings.embed_model,
        time.perf_counter() - started,
        embedder.dim,
        embedder.image_input,
        getattr(embedder.model, "max_seq_length", None),
    )

    rerankers: dict[str, Reranker] = {}
    for name in settings.rerank_models:
        started = time.perf_counter()
        rerankers[name] = QwenReranker.load(name, device, dtype)
        logger.info("Loaded %s in %.1f s", name, time.perf_counter() - started)

    token_budget = settings.rerank_token_budget or default_token_budget(device)
    models = LoadedModels(device=device, embedder=embedder, rerankers=rerankers, token_budget=token_budget)
    warm_up(models, settings)
    return models


def warm_up(models: LoadedModels, settings: Settings) -> None:
    """One tiny call per model so that the first real request does not pay for lazy setup."""
    started = time.perf_counter()
    models.embedder.embed_texts(["warm-up"], "query")
    models.embedder.embed_texts(["warm-up"], "document")
    if models.embedder.image_input:
        models.embedder.embed_images([Image.new("RGB", (64, 64), "white")])
    for reranker in models.rerankers.values():
        reranker.rerank(
            "warm-up",
            ["warm-up"],
            DEFAULT_RERANK_INSTRUCTION,
            16,
            settings.rerank_max_seq_tokens,
            models.token_budget,
        )
    logger.info("Warm-up finished in %.1f s", time.perf_counter() - started)


# ---------------------------------------------------------------------------------------------
# Request and response schemas
# ---------------------------------------------------------------------------------------------


class EmbedRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    texts: list[str] | None = None
    kind: Literal["query", "document"] | None = None
    images: list[str] | None = None

    @model_validator(mode="after")
    def _exactly_one_input(self) -> EmbedRequest:
        if (self.texts is None) == (self.images is None):
            raise ValueError("Send exactly one of 'texts' or 'images'.")
        if self.texts is not None:
            if not self.texts:
                raise ValueError("'texts' must not be empty.")
            if self.kind is None:
                raise ValueError("'kind' ('query' or 'document') is required with 'texts'.")
        if self.images is not None:
            if not self.images:
                raise ValueError("'images' must not be empty.")
            if self.kind is not None:
                raise ValueError("'kind' is only allowed with 'texts'; images take no prompt.")
        return self


class RerankRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    query: str = Field(min_length=1)
    documents: list[str] = Field(min_length=1)
    instruction: str | None = None
    model: str | None = None
    max_doc_tokens: int | None = Field(default=None, ge=1)


# ---------------------------------------------------------------------------------------------
# Application
# ---------------------------------------------------------------------------------------------


@dataclass
class ServerState:
    settings: Settings
    models: LoadedModels
    # One accelerator serves everyone: model calls queue here instead of running side by side.
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)

    async def run_exclusive(self, fn: Callable[[], T]) -> T:
        async with self.lock:
            return await run_in_threadpool(fn)


def _library_versions() -> dict[str, str]:
    versions = {"python": platform.python_version()}
    for package in ("torch", "transformers", "sentence-transformers", "fastapi", "uvicorn", "pillow"):
        try:
            versions[package] = metadata.version(package)
        except metadata.PackageNotFoundError:
            versions[package] = "not installed"
    return versions


def decode_images(encoded: Sequence[str], settings: Settings) -> list[Image.Image]:
    """Decode base64 images (optionally as data URLs) into RGB PIL images, enforcing limits."""
    images: list[Image.Image] = []
    for index, item in enumerate(encoded):
        payload = item.split(",", 1)[1] if item.startswith("data:") and "," in item else item
        try:
            raw = base64.b64decode(payload, validate=True)
        except (binascii.Error, ValueError):
            raise HTTPException(422, f"images[{index}] is not valid base64.") from None
        if len(raw) > settings.max_image_bytes:
            raise HTTPException(
                413, f"images[{index}] exceeds MAX_IMAGE_BYTES ({settings.max_image_bytes} bytes)."
            )
        try:
            with Image.open(io.BytesIO(raw)) as opened:
                width, height = opened.size
                if width * height > settings.max_image_pixels:
                    raise HTTPException(
                        413,
                        f"images[{index}] has {width * height} pixels; MAX_IMAGE_PIXELS is "
                        f"{settings.max_image_pixels}.",
                    )
                opened.load()
                images.append(opened.convert("RGB"))
        except HTTPException:
            raise
        except Image.DecompressionBombError:
            raise HTTPException(413, f"images[{index}] is too large to decode safely.") from None
        except Exception:  # noqa: BLE001 - any decoder failure means the input is not an image
            raise HTTPException(422, f"images[{index}] is not a decodable image.") from None
    return images


def _check_texts(texts: Sequence[str], label: str, settings: Settings) -> None:
    for index, text in enumerate(texts):
        if len(text) > settings.max_text_chars:
            raise HTTPException(
                413, f"{label}[{index}] exceeds MAX_TEXT_CHARS ({settings.max_text_chars} characters)."
            )


async def _guarded_model_call(state: ServerState, fn: Callable[[], T], what: str) -> T:
    """Run a model call under the lock and turn failures into errors that carry no input text."""
    try:
        return await state.run_exclusive(fn)
    except torch.OutOfMemoryError:
        logger.error("%s ran out of accelerator memory", what)
        await run_in_threadpool(_free_accelerator_memory)
        raise HTTPException(503, "The model ran out of memory. Retry with fewer or shorter inputs.") from None
    except HTTPException:
        raise
    except Exception as exc:  # noqa: BLE001 - message may contain input text, so log only the type
        logger.error("%s failed with %s", what, type(exc).__name__)
        raise HTTPException(500, f"{what} failed ({type(exc).__name__}).") from None


def _free_accelerator_memory() -> None:
    gc.collect()
    if torch.cuda.is_available():
        torch.cuda.empty_cache()
    elif torch.backends.mps.is_available():
        torch.mps.empty_cache()


def create_app(settings: Settings, loader: ModelLoader = load_models) -> FastAPI:
    """Build the FastAPI app. ``loader`` loads the models at startup (replaceable in tests)."""

    @asynccontextmanager
    async def lifespan(app: FastAPI):  # type: ignore[no-untyped-def]
        started = time.perf_counter()
        models = await run_in_threadpool(loader, settings)
        app.state.server = ServerState(settings=settings, models=models)
        logger.info("Model server ready in %.1f s", time.perf_counter() - started)
        yield
        del app.state.server
        _free_accelerator_memory()

    app = FastAPI(
        title="SFS model server",
        lifespan=lifespan,
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
    )
    app.add_middleware(GuardMiddleware, token=settings.token, max_request_bytes=settings.max_request_bytes)

    @app.exception_handler(RequestValidationError)
    async def _validation_error(_: Request, exc: RequestValidationError) -> JSONResponse:
        # FastAPI's default response echoes the offending input; ours keeps only where and why.
        errors = [
            {"loc": list(err.get("loc", ())), "msg": str(err.get("msg", "")), "type": str(err.get("type", ""))}
            for err in exc.errors()
        ]
        return JSONResponse(status_code=422, content={"detail": errors})

    def state_of(request: Request) -> ServerState:
        return request.app.state.server  # type: ignore[no-any-return]

    @app.get("/health")
    async def health(request: Request) -> dict[str, Any]:
        state = state_of(request)
        models = state.models
        return {
            "status": "ok",
            "device": models.device,
            "embed_model": {
                "name": models.embedder.name,
                "dtype": dtype_name(models.embedder.dtype),
                "dim": models.embedder.dim,
                "image_input": models.embedder.image_input,
                "prompt_names": {"query": QUERY_PROMPT_NAME, "document": DOCUMENT_PROMPT_NAME},
            },
            "rerank_models": [
                {"name": name, "dtype": dtype_name(r.dtype), "default": name == settings.default_rerank_model}
                for name, r in models.rerankers.items()
            ],
            "default_rerank_model": settings.default_rerank_model,
            "rerank": {
                "max_doc_tokens_default": settings.rerank_max_tokens,
                "max_seq_tokens": settings.rerank_max_seq_tokens,
                "token_budget": models.token_budget,
            },
            "limits": {
                "max_request_bytes": settings.max_request_bytes,
                "embed_max_items": settings.embed_max_items,
                "embed_max_images": settings.embed_max_images,
                "rerank_max_documents": settings.rerank_max_documents,
                "max_text_chars": settings.max_text_chars,
                "max_image_bytes": settings.max_image_bytes,
                "max_image_pixels": settings.max_image_pixels,
            },
            "versions": _library_versions(),
        }

    @app.post("/embed")
    async def embed(body: EmbedRequest, request: Request) -> JSONResponse:
        state = state_of(request)
        embedder = state.models.embedder
        started = time.perf_counter()
        if body.texts is not None:
            texts, kind = body.texts, body.kind
            assert kind is not None  # guaranteed by EmbedRequest validation
            if len(texts) > settings.embed_max_items:
                raise HTTPException(413, f"Too many texts: {len(texts)} > EMBED_MAX_ITEMS ({settings.embed_max_items}).")
            _check_texts(texts, "texts", settings)
            vectors = await _guarded_model_call(state, lambda: embedder.embed_texts(texts, kind), "embed")
            logger.info("embed texts kind=%s items=%d in %.1f ms", kind, len(texts), (time.perf_counter() - started) * 1000)
        else:
            encoded = body.images or []
            if not embedder.image_input:
                raise HTTPException(501, "The image encoder of the embedding model is not loaded.")
            if len(encoded) > settings.embed_max_images:
                raise HTTPException(
                    413, f"Too many images: {len(encoded)} > EMBED_MAX_IMAGES ({settings.embed_max_images})."
                )
            images = await run_in_threadpool(decode_images, encoded, settings)
            vectors = await _guarded_model_call(state, lambda: embedder.embed_images(images), "embed")
            logger.info("embed images items=%d in %.1f ms", len(images), (time.perf_counter() - started) * 1000)
        vectors = l2_normalize(vectors)
        return JSONResponse(
            {"vectors": vectors.tolist(), "dim": int(vectors.shape[1]), "model": embedder.name, "normalized": True}
        )

    @app.post("/rerank")
    async def rerank(body: RerankRequest, request: Request) -> JSONResponse:
        state = state_of(request)
        rerankers = state.models.rerankers
        name = body.model or settings.default_rerank_model
        if name not in rerankers:
            raise HTTPException(422, f"Unknown re-ranker {name!r}. Loaded: {list(rerankers)}.")
        if len(body.documents) > settings.rerank_max_documents:
            raise HTTPException(
                413,
                f"Too many documents: {len(body.documents)} > RERANK_MAX_DOCUMENTS ({settings.rerank_max_documents}).",
            )
        max_doc_tokens = body.max_doc_tokens or settings.rerank_max_tokens
        if max_doc_tokens > settings.rerank_max_seq_tokens:
            raise HTTPException(
                422, f"max_doc_tokens must be at most RERANK_MAX_SEQ_TOKENS ({settings.rerank_max_seq_tokens})."
            )
        _check_texts([body.query], "query", settings)
        _check_texts(body.documents, "documents", settings)
        instruction = (body.instruction or "").strip() or DEFAULT_RERANK_INSTRUCTION
        _check_texts([instruction], "instruction", settings)
        reranker = rerankers[name]
        started = time.perf_counter()
        outcome = await _guarded_model_call(
            state,
            lambda: reranker.rerank(
                body.query,
                body.documents,
                instruction,
                max_doc_tokens,
                settings.rerank_max_seq_tokens,
                state.models.token_budget,
            ),
            "rerank",
        )
        logger.info(
            "rerank model=%s documents=%d tokens=%d batches=%d in %.1f ms",
            name,
            len(body.documents),
            outcome.total_tokens,
            outcome.batches,
            (time.perf_counter() - started) * 1000,
        )
        return JSONResponse({"scores": outcome.scores, "model": name})

    return app


# ---------------------------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------------------------


def main() -> None:
    """Start the server with uvicorn: ``python -m model_server.app``."""
    import uvicorn

    try:
        settings = Settings.from_env()
    except ConfigError as exc:
        logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
        logger.error("%s", exc)
        sys.exit(2)
    logging.basicConfig(level=settings.log_level, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    logger.info(
        "Starting model server on %s:%d (embed %s, rerank %s)",
        settings.host,
        settings.port,
        settings.embed_model,
        ", ".join(settings.rerank_models),
    )
    uvicorn.run(
        create_app(settings),
        host=settings.host,
        port=settings.port,
        log_level=settings.log_level.lower(),
        access_log=False,  # GuardMiddleware logs method, path, status and duration instead
    )


if __name__ == "__main__":
    main()
