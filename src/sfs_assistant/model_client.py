"""HTTP client for the model server (PRD section 8): embeddings and re-ranking.

Used by indexing (document vectors) and by search (query vectors, re-ranking). The client:

- sends large inputs in batches that stay within the server's limits, and keeps the input order;
- reuses one connection pool and is safe to share between threads;
- retries connection errors, timeouts and 5xx answers with bounded backoff, because a sleeping
  Hugging Face Space takes minutes to wake up;
- checks that the server returns one vector of the configured dimension (or one score) per input.

Request bodies hold SFS text, so they are never logged. Only the path, batch size and status are.
"""

from __future__ import annotations

import base64
import logging
import random
import threading
import time
from collections.abc import Sequence
from pathlib import Path
from typing import Any, Literal

import httpx
import numpy as np

from sfs_assistant.config import Settings, load_settings

logger = logging.getLogger(__name__)

EmbedKind = Literal["query", "document"]


class ModelServerError(Exception):
    """Base class for model server client errors."""


class ModelServerUnavailableError(ModelServerError):
    """The server did not answer (connection error, timeout or 5xx) after every retry."""

    def __init__(self, message: str, *, url: str, attempts: int, status_code: int | None) -> None:
        super().__init__(message)
        self.url = url
        self.attempts = attempts
        self.status_code = status_code


class ModelServerResponseError(ModelServerError):
    """The server refused the request (4xx) or returned an answer with the wrong shape."""

    def __init__(self, message: str, *, url: str, status_code: int | None = None) -> None:
        super().__init__(message)
        self.url = url
        self.status_code = status_code


def _batches(count: int, size: int) -> list[range]:
    return [range(start, min(start + size, count)) for start in range(0, count, size)]


def _error_detail(response: httpx.Response) -> str:
    """The server's `detail` message. The server never echoes inputs in it (see model_server.app)."""
    try:
        detail = response.json().get("detail")
    except ValueError:
        return response.reason_phrase
    return str(detail) if detail is not None else response.reason_phrase


class ModelServerClient:
    """Client for `/embed`, `/rerank` and `/health`. Thread-safe; share one instance."""

    def __init__(self, settings: Settings | None = None, *, http_client: httpx.Client | None = None) -> None:
        self._settings = settings if settings is not None else load_settings()
        env = self._settings.env
        self._base_url = env.require("MODEL_SERVER_URL").rstrip("/")
        token = env.require("MODEL_SERVER_TOKEN")
        # On a private Hugging Face Space the edge consumes `Authorization` for the Hugging Face
        # token, so our own token travels in the header the server reads first.
        if env.hf_token is not None:
            self._headers = {
                "Authorization": f"Bearer {env.hf_token.get_secret_value()}",
                "X-Model-Server-Token": token,
            }
        else:
            self._headers = {"Authorization": f"Bearer {token}"}
        cfg = self._settings.model_server
        self._cfg = cfg
        self._dim = self._settings.models.embedding_dim
        self._embedding_model = self._settings.models.embedding
        if http_client is None:
            # An idle connection the server has already closed is noticed before reuse and replaced;
            # one closed while a request is on the way raises a TransportError, which `_request` retries.
            http_client = httpx.Client(
                timeout=httpx.Timeout(cfg.timeout_s, connect=cfg.connect_timeout_s),
                limits=httpx.Limits(
                    max_connections=cfg.max_connections,
                    max_keepalive_connections=cfg.max_connections,
                    keepalive_expiry=cfg.keepalive_s,
                ),
            )
        self._http = http_client
        # One "waking up" line per outage, not one per retry and thread.
        self._wake_lock = threading.Lock()
        self._wake_logged = False

    @property
    def base_url(self) -> str:
        return self._base_url

    def close(self) -> None:
        self._http.close()

    def __enter__(self) -> ModelServerClient:
        return self

    def __exit__(self, *_: object) -> None:
        self.close()

    # ------------------------------------------------------------------ transport

    def _delay(self, attempt: int) -> float:
        base = self._cfg.retry_base_delay_s * (2 ** (attempt - 1))
        capped = min(base, self._cfg.retry_max_delay_s)
        # Jitter in the upper half keeps parallel batches from retrying in lockstep.
        return capped * (0.5 + random.random() / 2)

    def _note_waking(self, url: str, reason: str) -> None:
        with self._wake_lock:
            if self._wake_logged:
                return
            self._wake_logged = True
        logger.warning(
            "Model server at %s is not answering (%s); it may be waking up. Retrying for up to %d attempts.",
            url,
            reason,
            self._cfg.retry_attempts,
        )

    def _note_answered(self) -> None:
        if self._wake_logged:
            with self._wake_lock:
                if self._wake_logged:
                    self._wake_logged = False
                    logger.warning("Model server at %s is answering again.", self._base_url)

    def _request(self, method: str, path: str, payload: dict[str, Any] | None = None) -> dict[str, Any]:
        url = f"{self._base_url}{path}"
        attempts_allowed = self._cfg.retry_attempts + 1
        last_status: int | None = None
        last_reason = ""
        for attempt in range(1, attempts_allowed + 1):
            try:
                response = self._http.request(method, url, json=payload, headers=self._headers)
            except (httpx.TransportError, httpx.TimeoutException) as error:
                last_status, last_reason = None, type(error).__name__
            else:
                if response.status_code >= 500:
                    last_status, last_reason = response.status_code, f"HTTP {response.status_code}"
                elif response.status_code >= 400:
                    raise ModelServerResponseError(
                        f"Model server at {url} refused the request: HTTP {response.status_code}: {_error_detail(response)}",
                        url=url,
                        status_code=response.status_code,
                    )
                else:
                    self._note_answered()
                    try:
                        data = response.json()
                    except ValueError:
                        raise ModelServerResponseError(
                            f"Model server at {url} returned a body that is not JSON.", url=url, status_code=response.status_code
                        ) from None
                    if not isinstance(data, dict):
                        raise ModelServerResponseError(f"Model server at {url} returned JSON that is not an object.", url=url)
                    return data
            if attempt < attempts_allowed:
                self._note_waking(url, last_reason)
                delay = self._delay(attempt)
                logger.debug("Retry %d of %s %s in %.1f s after %s", attempt, method, path, delay, last_reason)
                time.sleep(delay)
        raise ModelServerUnavailableError(
            f"Model server at {url} did not answer after {attempts_allowed} attempts (last: {last_reason}). "
            "Check MODEL_SERVER_URL and that the server is running.",
            url=url,
            attempts=attempts_allowed,
            status_code=last_status,
        )

    # ------------------------------------------------------------------ endpoints

    def health(self) -> dict[str, Any]:
        """The server's `/health` answer: model names, device, limits."""
        return self._request("GET", "/health")

    def _vectors(self, data: dict[str, Any], expected: int, url_path: str) -> np.ndarray:
        url = f"{self._base_url}{url_path}"
        model = data.get("model")
        if model != self._embedding_model:
            raise ModelServerResponseError(
                f"Model server at {url} embeds with {model!r}, but settings models.embedding is "
                f"{self._embedding_model!r}. Vectors from different models cannot be compared.",
                url=url,
            )
        try:
            vectors = np.asarray(data["vectors"], dtype=np.float32)
        except (KeyError, TypeError, ValueError):
            raise ModelServerResponseError(f"Model server at {url} returned no usable 'vectors'.", url=url) from None
        if vectors.ndim != 2 or vectors.shape[0] != expected:
            raise ModelServerResponseError(
                f"Model server at {url} returned {vectors.shape[0] if vectors.ndim else 0} vectors for {expected} inputs.",
                url=url,
            )
        if vectors.shape[1] != self._dim:
            raise ModelServerResponseError(
                f"Model server at {url} returned vectors of dimension {vectors.shape[1]}, "
                f"but settings models.embedding_dim is {self._dim}.",
                url=url,
            )
        return vectors

    def embed_texts(self, texts: Sequence[str], kind: EmbedKind) -> np.ndarray:
        """L2-normalised float32 vectors, shape (len(texts), embedding_dim), in input order."""
        if kind not in ("query", "document"):
            raise ValueError(f"kind must be 'query' or 'document', not {kind!r}")
        if not texts:
            return np.zeros((0, self._dim), dtype=np.float32)
        parts = []
        for batch in _batches(len(texts), self._cfg.embed_batch_size):
            chunk = [texts[i] for i in batch]
            data = self._request("POST", "/embed", {"texts": chunk, "kind": kind})
            parts.append(self._vectors(data, len(chunk), "/embed"))
        return np.concatenate(parts, axis=0)

    def embed_images(self, images: Sequence[bytes | Path]) -> np.ndarray:
        """Vectors for page images (raw bytes or file paths), shape (len(images), embedding_dim)."""
        if not images:
            return np.zeros((0, self._dim), dtype=np.float32)
        parts = []
        for batch in _batches(len(images), self._cfg.image_batch_size):
            encoded = []
            for i in batch:
                item = images[i]
                raw = item.read_bytes() if isinstance(item, Path) else item
                encoded.append(base64.b64encode(raw).decode("ascii"))
            data = self._request("POST", "/embed", {"images": encoded})
            parts.append(self._vectors(data, len(encoded), "/embed"))
        return np.concatenate(parts, axis=0)

    def rerank(
        self,
        query: str,
        documents: Sequence[str],
        *,
        instruction: str | None = None,
        model: str | None = None,
        max_doc_tokens: int | None = None,
    ) -> list[float]:
        """One relevance score per document, in input order."""
        if not documents:
            return []
        url = f"{self._base_url}/rerank"
        scores: list[float] = []
        for batch in _batches(len(documents), self._cfg.rerank_batch_size):
            payload: dict[str, Any] = {"query": query, "documents": [documents[i] for i in batch]}
            if instruction is not None:
                payload["instruction"] = instruction
            if model is not None:
                payload["model"] = model
            if max_doc_tokens is not None:
                payload["max_doc_tokens"] = max_doc_tokens
            data = self._request("POST", "/rerank", payload)
            got = data.get("scores")
            if not isinstance(got, list) or len(got) != len(batch):
                count = len(got) if isinstance(got, list) else 0
                raise ModelServerResponseError(
                    f"Model server at {url} returned {count} scores for {len(batch)} documents.", url=url
                )
            try:
                scores.extend(float(score) for score in got)
            except (TypeError, ValueError):
                raise ModelServerResponseError(f"Model server at {url} returned a score that is not a number.", url=url) from None
        return scores
