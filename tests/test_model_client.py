"""Model server client against a fake server (httpx.MockTransport); no network."""

from __future__ import annotations

import json
import logging
from collections.abc import Callable
from pathlib import Path

import httpx
import numpy as np
import pytest

from sfs_assistant.config import Settings, load_settings
from sfs_assistant.model_client import (
    ModelServerClient,
    ModelServerResponseError,
    ModelServerUnavailableError,
)

URL = "http://model-server.invalid"
TOKEN = "ms-test-token-123"
HF = "hf-test-token-456"
DIM = 768
MODEL = "google/embeddinggemma-2"


@pytest.fixture
def settings(monkeypatch: pytest.MonkeyPatch) -> Settings:
    monkeypatch.setenv("MODEL_SERVER_URL", URL)
    monkeypatch.setenv("MODEL_SERVER_TOKEN", TOKEN)
    monkeypatch.delenv("HF_TOKEN", raising=False)
    base = load_settings()
    return base.with_overrides(
        "model_server.retry_base_delay_s=0,model_server.retry_max_delay_s=0,"
        "model_server.embed_batch_size=4,model_server.rerank_batch_size=3,model_server.image_batch_size=2,"
        "model_server.retry_attempts=2"
    )


def vector_for(text: str) -> list[float]:
    """Deterministic vector whose first value encodes the input, so order can be checked."""
    vec = np.zeros(DIM, dtype=np.float32)
    vec[0] = float(len(text))
    vec[1] = 1.0
    return vec.tolist()


class FakeServer:
    def __init__(self, *, fail_first: int = 0, fail_status: int = 503, dim: int = DIM, model: str = MODEL,
                 drop_one: bool = False, raise_error: bool = False) -> None:  # fmt: skip
        self.requests: list[httpx.Request] = []
        self.fail_first = fail_first
        self.fail_status = fail_status
        self.dim = dim
        self.model = model
        self.drop_one = drop_one
        self.raise_error = raise_error

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if len(self.requests) <= self.fail_first:
            if self.raise_error:
                raise httpx.ConnectError("connection refused", request=request)
            return httpx.Response(self.fail_status, json={"detail": "waking up"})
        if request.url.path == "/health":
            return httpx.Response(200, json={"status": "ok", "device": "cpu"})
        body = json.loads(request.content)
        if request.url.path == "/embed":
            items = body.get("texts") or body.get("images")
            vectors = [vector_for(item)[: self.dim] + [0.0] * max(0, self.dim - DIM) for item in items]
            if self.drop_one:
                vectors = vectors[:-1]
            return httpx.Response(200, json={"vectors": vectors, "dim": self.dim, "model": self.model, "normalized": True})
        if request.url.path == "/rerank":
            scores = [float(len(doc)) for doc in body["documents"]]
            if self.drop_one:
                scores = scores[:-1]
            return httpx.Response(200, json={"scores": scores, "model": body.get("model") or "reranker"})
        return httpx.Response(404, json={"detail": "not found"})


def client_with(settings: Settings, server: Callable[[httpx.Request], httpx.Response]) -> ModelServerClient:
    return ModelServerClient(settings, http_client=httpx.Client(transport=httpx.MockTransport(server)))


def test_embed_batches_and_keeps_order(settings: Settings) -> None:
    server = FakeServer()
    client = client_with(settings, server)
    texts = ["x" * n for n in range(1, 11)]  # 10 texts, batch size 4 -> 3 requests
    vectors = client.embed_texts(texts, "document")
    assert vectors.shape == (10, DIM) and vectors.dtype == np.float32
    assert vectors[:, 0].tolist() == [float(n) for n in range(1, 11)]
    embeds = [r for r in server.requests if r.url.path == "/embed"]
    assert [len(json.loads(r.content)["texts"]) for r in embeds] == [4, 4, 2]
    assert all(json.loads(r.content)["kind"] == "document" for r in embeds)


def test_embed_images_sends_base64(settings: Settings, tmp_path: Path) -> None:
    server = FakeServer()
    client = client_with(settings, server)
    image_file = tmp_path / "page.jpg"
    image_file.write_bytes(b"\xff\xd8\xffimage-bytes")
    vectors = client.embed_images([b"abc", image_file, b"de"])
    assert vectors.shape == (3, DIM)
    first = json.loads(server.requests[0].content)
    assert set(first) == {"images"} and len(first["images"]) == 2  # image batch size 2


def test_rerank_batches_and_passes_options(settings: Settings) -> None:
    server = FakeServer()
    client = client_with(settings, server)
    docs = ["a", "bb", "ccc", "dddd", "eeeee"]
    scores = client.rerank("query", docs, instruction="judge", model="small", max_doc_tokens=512)
    assert scores == [1.0, 2.0, 3.0, 4.0, 5.0]
    bodies = [json.loads(r.content) for r in server.requests]
    assert [len(b["documents"]) for b in bodies] == [3, 2]
    assert bodies[0]["instruction"] == "judge" and bodies[0]["model"] == "small" and bodies[0]["max_doc_tokens"] == 512


def test_rerank_leaves_out_unset_options(settings: Settings) -> None:
    server = FakeServer()
    client_with(settings, server).rerank("q", ["a"])
    assert set(json.loads(server.requests[0].content)) == {"query", "documents"}


def test_headers_without_hf_token(settings: Settings) -> None:
    server = FakeServer()
    client_with(settings, server).health()
    headers = server.requests[0].headers
    assert headers["authorization"] == f"Bearer {TOKEN}"
    assert "x-model-server-token" not in headers


def test_headers_with_hf_token(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("MODEL_SERVER_URL", URL)
    monkeypatch.setenv("MODEL_SERVER_TOKEN", TOKEN)
    monkeypatch.setenv("HF_TOKEN", HF)
    server = FakeServer()
    client_with(load_settings(), server).health()
    headers = server.requests[0].headers
    assert headers["authorization"] == f"Bearer {HF}"
    assert headers["x-model-server-token"] == TOKEN


def test_retries_5xx_then_succeeds(settings: Settings, caplog: pytest.LogCaptureFixture) -> None:
    server = FakeServer(fail_first=2)
    client = client_with(settings, server)
    with caplog.at_level(logging.WARNING, logger="sfs_assistant.model_client"):
        vectors = client.embed_texts(["secret page text"], "query")
    assert vectors.shape == (1, DIM)
    assert len(server.requests) == 3
    waking = [r for r in caplog.records if "waking up" in r.getMessage()]
    assert len(waking) == 1 and URL in waking[0].getMessage()
    assert "secret page text" not in caplog.text  # request bodies are never logged


def test_retries_connection_errors(settings: Settings) -> None:
    server = FakeServer(fail_first=1, raise_error=True)
    assert client_with(settings, server).embed_texts(["a"], "query").shape == (1, DIM)


def test_gives_up_with_a_typed_error_naming_the_url(settings: Settings) -> None:
    server = FakeServer(fail_first=100)
    with pytest.raises(ModelServerUnavailableError) as info:
        client_with(settings, server).embed_texts(["a"], "document")
    assert URL in str(info.value) and info.value.attempts == 3 and info.value.status_code == 503
    assert len(server.requests) == 3


def test_4xx_is_not_retried(settings: Settings) -> None:
    server = FakeServer(fail_first=100, fail_status=401)
    with pytest.raises(ModelServerResponseError) as info:
        client_with(settings, server).health()
    assert info.value.status_code == 401 and len(server.requests) == 1


def test_dimension_mismatch_is_an_error(settings: Settings) -> None:
    server = FakeServer(dim=DIM + 4)
    with pytest.raises(ModelServerResponseError, match="dimension"):
        client_with(settings, server).embed_texts(["a"], "document")


def test_vector_count_mismatch_is_an_error(settings: Settings) -> None:
    with pytest.raises(ModelServerResponseError, match="vectors for 2 inputs"):
        client_with(settings, FakeServer(drop_one=True)).embed_texts(["a", "b"], "document")
    with pytest.raises(ModelServerResponseError, match="scores for 2 documents"):
        client_with(settings, FakeServer(drop_one=True)).rerank("q", ["a", "b"])


def test_other_embedding_model_is_an_error(settings: Settings) -> None:
    with pytest.raises(ModelServerResponseError, match="models.embedding"):
        client_with(settings, FakeServer(model="other/model")).embed_texts(["a"], "document")


def test_empty_inputs_make_no_request(settings: Settings) -> None:
    server = FakeServer()
    client = client_with(settings, server)
    assert client.embed_texts([], "query").shape == (0, DIM)
    assert client.rerank("q", []) == []
    assert server.requests == []


def test_missing_url_is_a_config_error(monkeypatch: pytest.MonkeyPatch) -> None:
    from sfs_assistant.config import ConfigError

    monkeypatch.delenv("MODEL_SERVER_URL", raising=False)
    monkeypatch.setenv("MODEL_SERVER_TOKEN", TOKEN)
    with pytest.raises(ConfigError, match="MODEL_SERVER_URL"):
        ModelServerClient(load_settings())
