"""Fast tests for the model server. No model is downloaded: small test doubles stand in for them."""

from __future__ import annotations

import base64
import io
import threading
import time
from collections.abc import Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from types import SimpleNamespace
from typing import Any, Literal

import numpy as np
import pytest
import torch
from fastapi.testclient import TestClient
from PIL import Image

from model_server import app as server
from model_server.app import (
    RERANK_PREFIX,
    RERANK_SUFFIX,
    ConfigError,
    LoadedModels,
    QwenReranker,
    RerankOutcome,
    Settings,
    create_app,
    format_rerank_pair,
    is_authorized,
    pack_batches,
)

TOKEN = "test-token-123"
SECRET_TEXT = "CONFIDENTIAL-PAGE-TEXT-42"


# ---------------------------------------------------------------------------------------------
# Test doubles
# ---------------------------------------------------------------------------------------------


class CharTokenizer:
    """One token per character, with exact character offsets, like a fast tokenizer would give."""

    pad_token_id = 0
    eos_token_id = 0

    def encode(self, text: str, add_special_tokens: bool = False) -> list[int]:
        return [ord(c) for c in text]

    def convert_tokens_to_ids(self, token: str) -> int:
        return {"yes": 1, "no": 2}[token]

    def __call__(
        self,
        texts: str | Sequence[str],
        add_special_tokens: bool = True,
        return_offsets_mapping: bool = False,
    ) -> dict[str, Any]:
        items = [texts] if isinstance(texts, str) else list(texts)
        out: dict[str, Any] = {"input_ids": [[ord(c) for c in t] for t in items]}
        if return_offsets_mapping:
            out["offset_mapping"] = [[(i, i + 1) for i in range(len(t))] for t in items]
        return out


class LengthScoringModel:
    """Causal-LM double: the "yes" logit grows with the number of real tokens in the row."""

    def __init__(self) -> None:
        self.batch_shapes: list[tuple[int, int]] = []
        self.last_tokens: list[int] = []

    def __call__(
        self,
        input_ids: torch.Tensor,
        attention_mask: torch.Tensor,
        use_cache: bool,
        logits_to_keep: int,
    ) -> SimpleNamespace:
        self.batch_shapes.append((int(input_ids.shape[0]), int(input_ids.shape[1])))
        self.last_tokens.extend(input_ids[:, -1].tolist())
        real = attention_mask.sum(dim=1).float()
        logits = torch.zeros((input_ids.shape[0], 1, 3))
        logits[:, 0, 1] = real / 100.0  # "yes"
        return SimpleNamespace(logits=logits)


def make_reranker() -> tuple[QwenReranker, LengthScoringModel]:
    model = LengthScoringModel()
    return QwenReranker("fake/reranker", CharTokenizer(), model, "cpu", torch.float32), model


class FakeEmbedder:
    name = "fake/embed"
    dtype = torch.float32
    dim = 768
    image_input = True

    def __init__(self, delay: float = 0.0) -> None:
        self.delay = delay
        self.active = 0
        self.max_active = 0
        self.calls: list[tuple[str, int]] = []
        self._guard = threading.Lock()

    def _vectors(self, count: int, seed: int) -> np.ndarray:
        with self._guard:
            self.active += 1
            self.max_active = max(self.max_active, self.active)
        time.sleep(self.delay)
        with self._guard:
            self.active -= 1
        rng = np.random.default_rng(seed)
        return rng.normal(size=(count, self.dim)) * 3.0  # deliberately not unit length

    def embed_texts(self, texts: Sequence[str], kind: Literal["query", "document"]) -> np.ndarray:
        self.calls.append((kind, len(texts)))
        return self._vectors(len(texts), len(texts))

    def embed_images(self, images: Sequence[Image.Image]) -> np.ndarray:
        self.calls.append(("image", len(images)))
        return self._vectors(len(images), 99)


class FakeReranker:
    dtype = torch.float32

    def __init__(self, name: str, offset: float) -> None:
        self.name = name
        self.offset = offset
        self.calls: list[dict[str, Any]] = []

    def rerank(
        self,
        query: str,
        documents: Sequence[str],
        instruction: str,
        max_doc_tokens: int,
        max_seq_tokens: int,
        token_budget: int,
    ) -> RerankOutcome:
        self.calls.append({"instruction": instruction, "max_doc_tokens": max_doc_tokens})
        return RerankOutcome([self.offset + i for i in range(len(documents))], 10 * len(documents), 1)


def base_settings(**overrides: Any) -> Settings:
    settings = Settings(token=TOKEN, embed_model="fake/embed", rerank_models=("fake/rerank-a", "fake/rerank-b"))
    return replace(settings, **overrides)


def make_client(settings: Settings | None = None, embedder: FakeEmbedder | None = None) -> tuple[TestClient, LoadedModels]:
    settings = settings or base_settings()
    models = LoadedModels(
        device="cpu",
        embedder=embedder or FakeEmbedder(),
        rerankers={name: FakeReranker(name, float(i * 10)) for i, name in enumerate(settings.rerank_models)},
        token_budget=1000,
    )
    return TestClient(create_app(settings, loader=lambda _s: models)), models


AUTH = {"Authorization": f"Bearer {TOKEN}"}


def png_base64(color: str = "red") -> str:
    buffer = io.BytesIO()
    Image.new("RGB", (32, 32), color).save(buffer, format="PNG")
    return base64.b64encode(buffer.getvalue()).decode()


# ---------------------------------------------------------------------------------------------
# Token check
# ---------------------------------------------------------------------------------------------


def test_is_authorized_rules() -> None:
    expected = TOKEN.encode()
    assert is_authorized(None, b"Bearer " + expected, expected)
    assert is_authorized(None, b"bearer " + expected, expected)
    assert not is_authorized(None, None, expected)
    assert not is_authorized(None, b"Bearer wrong", expected)
    assert not is_authorized(None, expected, expected)  # scheme missing
    assert not is_authorized(None, b"Basic " + expected, expected)
    assert is_authorized(expected, b"Bearer hf_something_else", expected)
    assert not is_authorized(b"wrong", b"Bearer " + expected, expected)


def test_health_requires_token() -> None:
    client, _ = make_client()
    with client:
        assert client.get("/health").status_code == 401
        assert client.get("/health", headers={"Authorization": "Bearer nope"}).status_code == 401
        response = client.get("/health", headers=AUTH)
        assert response.status_code == 200
        body = response.json()
        assert body["embed_model"]["name"] == "fake/embed"
        assert [m["name"] for m in body["rerank_models"]] == ["fake/rerank-a", "fake/rerank-b"]
        assert body["default_rerank_model"] == "fake/rerank-a"
        assert body["device"] == "cpu"
        assert body["embed_model"]["image_input"] is True


def test_x_header_token_takes_precedence() -> None:
    client, _ = make_client()
    with client:
        ok = client.get("/health", headers={"X-Model-Server-Token": TOKEN, "Authorization": "Bearer hf_other"})
        assert ok.status_code == 200
        wrong_x = client.get("/health", headers={"X-Model-Server-Token": "wrong", **AUTH})
        assert wrong_x.status_code == 401
        assert client.get("/health", headers={}).status_code == 401


def test_post_without_token_is_rejected_before_validation() -> None:
    client, _ = make_client()
    with client:
        response = client.post("/embed", content=b"not json", headers={"Content-Type": "application/json"})
        assert response.status_code == 401


def test_server_refuses_to_start_without_token(monkeypatch: pytest.MonkeyPatch) -> None:
    with pytest.raises(ConfigError):
        Settings.from_env({})
    with pytest.raises(ConfigError):
        Settings.from_env({"MODEL_SERVER_TOKEN": "   "})
    monkeypatch.delenv("MODEL_SERVER_TOKEN", raising=False)
    with pytest.raises(SystemExit) as exit_info:
        server.main()
    assert exit_info.value.code == 2


def test_settings_parse_multiple_rerankers() -> None:
    settings = Settings.from_env(
        {"MODEL_SERVER_TOKEN": "secret-xyz", "RERANK_MODEL": "Qwen/Qwen3-Reranker-4B, Qwen/Qwen3-Reranker-0.6B"}
    )
    assert settings.rerank_models == ("Qwen/Qwen3-Reranker-4B", "Qwen/Qwen3-Reranker-0.6B")
    assert settings.default_rerank_model == "Qwen/Qwen3-Reranker-4B"
    assert settings.rerank_max_tokens == 1024
    assert settings.port == 7860
    assert "secret-xyz" not in repr(settings)


# ---------------------------------------------------------------------------------------------
# Request validation
# ---------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "payload",
    [
        {"texts": ["a"], "kind": "query", "images": [png_base64()]},  # both
        {},  # neither
        {"kind": "query"},  # neither, kind only
        {"texts": ["a"], "kind": "passage"},  # bad kind
        {"texts": ["a"]},  # kind missing
        {"texts": [], "kind": "query"},  # empty
        {"images": [png_base64()], "kind": "document"},  # kind with images
        {"texts": ["a"], "kind": "query", "extra": 1},  # unknown field
    ],
)
def test_embed_rejects_invalid_requests(payload: dict[str, Any]) -> None:
    client, _ = make_client()
    with client:
        assert client.post("/embed", json=payload, headers=AUTH).status_code == 422


def test_validation_errors_do_not_echo_input() -> None:
    client, _ = make_client()
    with client:
        response = client.post("/embed", json={"texts": [SECRET_TEXT], "kind": SECRET_TEXT}, headers=AUTH)
        assert response.status_code == 422
        assert SECRET_TEXT not in response.text


def test_embed_texts_returns_unit_float_vectors() -> None:
    client, models = make_client()
    with client:
        response = client.post("/embed", json={"texts": ["a", "b", "c"], "kind": "document"}, headers=AUTH)
        assert response.status_code == 200
        body = response.json()
        assert body["dim"] == 768 and body["normalized"] is True and body["model"] == "fake/embed"
        vectors = np.array(body["vectors"], dtype=np.float32)
        assert vectors.shape == (3, 768)
        assert np.allclose(np.linalg.norm(vectors, axis=1), 1.0, atol=1e-5)
        assert models.embedder.calls == [("document", 3)]  # type: ignore[attr-defined]


def test_embed_images_and_bad_images() -> None:
    client, _ = make_client()
    with client:
        ok = client.post("/embed", json={"images": [png_base64(), "data:image/png;base64," + png_base64("blue")]}, headers=AUTH)
        assert ok.status_code == 200
        assert np.array(ok.json()["vectors"]).shape == (2, 768)
        assert client.post("/embed", json={"images": ["%%%not base64"]}, headers=AUTH).status_code == 422
        not_image = base64.b64encode(b"plain bytes, not an image").decode()
        assert client.post("/embed", json={"images": [not_image]}, headers=AUTH).status_code == 422


def test_size_limits() -> None:
    client, _ = make_client(base_settings(embed_max_items=2, max_text_chars=10, max_request_bytes=2000))
    with client:
        too_many = client.post("/embed", json={"texts": ["a", "b", "c"], "kind": "query"}, headers=AUTH)
        assert too_many.status_code == 413
        too_long = client.post("/embed", json={"texts": ["x" * 11], "kind": "query"}, headers=AUTH)
        assert too_long.status_code == 413
        too_big = client.post("/embed", json={"texts": ["y" * 3000], "kind": "query"}, headers=AUTH)
        assert too_big.status_code == 413


def test_rerank_model_selection_and_unknown_model() -> None:
    client, models = make_client()
    with client:
        default = client.post("/rerank", json={"query": "q", "documents": ["a", "b"]}, headers=AUTH)
        assert default.status_code == 200
        assert default.json() == {"scores": [0.0, 1.0], "model": "fake/rerank-a"}
        second = client.post(
            "/rerank",
            json={"query": "q", "documents": ["a"], "model": "fake/rerank-b", "max_doc_tokens": 256},
            headers=AUTH,
        )
        assert second.json() == {"scores": [10.0], "model": "fake/rerank-b"}
        calls_b = models.rerankers["fake/rerank-b"].calls  # type: ignore[attr-defined]
        assert calls_b[-1]["max_doc_tokens"] == 256
        calls_a = models.rerankers["fake/rerank-a"].calls  # type: ignore[attr-defined]
        assert calls_a[-1]["max_doc_tokens"] == 1024
        assert calls_a[-1]["instruction"] == server.DEFAULT_RERANK_INSTRUCTION
        unknown = client.post("/rerank", json={"query": "q", "documents": ["a"], "model": "nope/x"}, headers=AUTH)
        assert unknown.status_code == 422
        empty = client.post("/rerank", json={"query": "q", "documents": []}, headers=AUTH)
        assert empty.status_code == 422
        too_high = client.post("/rerank", json={"query": "q", "documents": ["a"], "max_doc_tokens": 10**6}, headers=AUTH)
        assert too_high.status_code == 422


def test_concurrent_requests_queue_on_one_device() -> None:
    embedder = FakeEmbedder(delay=0.05)
    client, _ = make_client(embedder=embedder)
    with client:
        def call(_: int) -> int:
            return client.post("/embed", json={"texts": ["a"], "kind": "query"}, headers=AUTH).status_code

        with ThreadPoolExecutor(max_workers=4) as pool:
            statuses = list(pool.map(call, range(8)))
    assert statuses == [200] * 8
    assert embedder.max_active == 1


# ---------------------------------------------------------------------------------------------
# Token-budget batching
# ---------------------------------------------------------------------------------------------


def test_pack_batches_respects_budget_and_covers_every_index() -> None:
    rng = np.random.default_rng(0)
    lengths = [int(x) for x in rng.integers(5, 200, size=60)]
    budget = 600
    batches = pack_batches(lengths, budget)
    flat = sorted(i for batch in batches for i in batch)
    assert flat == list(range(len(lengths)))
    for batch in batches:
        longest = max(lengths[i] for i in batch)
        assert longest * len(batch) <= budget or len(batch) == 1


def test_pack_batches_oversized_item_runs_alone() -> None:
    batches = pack_batches([5, 100, 3, 4], token_budget=50)
    assert [1] in batches
    assert sorted(i for b in batches for i in b) == [0, 1, 2, 3]


def test_rerank_scores_follow_input_order_across_batches() -> None:
    reranker, model = make_reranker()
    documents = ["d" * n for n in (40, 5, 120, 17, 80, 1, 60)]
    budget = 2 * (len(reranker.prefix_ids) + len(reranker.suffix_ids) + 150)
    sequences = reranker.build_sequences("question?", documents, "inst", 1024, 8192)
    outcome = reranker.rerank("question?", documents, "inst", 1024, 8192, budget)
    expected = [float(torch.sigmoid(torch.tensor(len(s) / 100.0))) for s in sequences]
    assert outcome.scores == pytest.approx(expected, abs=1e-6)
    assert len(model.batch_shapes) > 1
    for rows, width in model.batch_shapes:
        assert rows * width <= budget or rows == 1
    # Left padding: every row ends with the card's suffix.
    assert set(model.last_tokens) == {ord(RERANK_SUFFIX[-1])}
    # Shuffling the documents shuffles the scores the same way.
    permutation = [3, 0, 6, 2, 5, 1, 4]
    shuffled = reranker.rerank("question?", [documents[i] for i in permutation], "inst", 1024, 8192, budget)
    assert shuffled.scores == pytest.approx([outcome.scores[i] for i in permutation], abs=1e-6)


def test_oversized_document_still_scored_alone() -> None:
    reranker, model = make_reranker()
    documents = ["short", "x" * 3000, "mid" * 20]
    outcome = reranker.rerank("q", documents, "inst", 4000, 8192, token_budget=500)
    assert len(outcome.scores) == 3
    assert outcome.scores[1] > outcome.scores[2] > outcome.scores[0]
    assert any(rows == 1 and width > 500 for rows, width in model.batch_shapes)


# ---------------------------------------------------------------------------------------------
# Truncation keeps the card's format and suffix
# ---------------------------------------------------------------------------------------------


def test_truncation_keeps_prefix_and_suffix() -> None:
    reranker, _ = make_reranker()
    document = "".join(chr(ord("a") + i % 26) for i in range(500))
    sequence = reranker.build_sequences("What?", [document], "Judge it", max_doc_tokens=10, max_seq_tokens=8192)[0]
    prefix, suffix = reranker.prefix_ids, reranker.suffix_ids
    assert sequence[: len(prefix)] == prefix
    assert sequence[-len(suffix) :] == suffix
    body = "".join(chr(t) for t in sequence[len(prefix) : -len(suffix)])
    assert body == format_rerank_pair("Judge it", "What?", document[:10])
    assert "".join(chr(t) for t in prefix) == RERANK_PREFIX


def test_short_documents_are_not_truncated() -> None:
    reranker, _ = make_reranker()
    sequence = reranker.build_sequences("q", ["tiny doc"], "i", max_doc_tokens=10, max_seq_tokens=8192)[0]
    body = "".join(chr(t) for t in sequence[len(reranker.prefix_ids) : -len(reranker.suffix_ids)])
    assert body.endswith("<Document>: tiny doc")


def test_sequence_cap_never_cuts_the_suffix() -> None:
    reranker, _ = make_reranker()
    cap = len(reranker.prefix_ids) + len(reranker.suffix_ids) + 20
    sequence = reranker.build_sequences("a long query " * 10, ["doc " * 100], "inst", 1024, cap)[0]
    assert len(sequence) == cap
    assert sequence[-len(reranker.suffix_ids) :] == reranker.suffix_ids


# ---------------------------------------------------------------------------------------------
# Embedder wrapper
# ---------------------------------------------------------------------------------------------


class FakeSentenceTransformer:
    """Just enough of a SentenceTransformer for GemmaEmbedder's constructor checks."""

    def __init__(self, vision_loaded: bool) -> None:
        config = SimpleNamespace(vision_config={"hidden_size": 8} if vision_loaded else None)
        self._first = SimpleNamespace(model=SimpleNamespace(config=config))
        self.prompts = {"SearchQuery": "task: search result | query: ", "Document": "title: none | text: "}

    def __getitem__(self, index: int) -> SimpleNamespace:
        return self._first

    def get_embedding_dimension(self) -> int:
        return 768

    def supports(self, modality: str) -> bool:
        return True  # like the real processor: claims image support even without the vision tower


def test_image_input_follows_loaded_vision_encoder() -> None:
    with_vision = server.GemmaEmbedder("m", FakeSentenceTransformer(True), torch.float32, 4)
    without_vision = server.GemmaEmbedder("m", FakeSentenceTransformer(False), torch.float32, 4)
    assert with_vision.image_input is True and with_vision.dim == 768
    assert without_vision.image_input is False


def test_image_request_rejected_when_vision_not_loaded() -> None:
    embedder = FakeEmbedder()
    embedder.image_input = False
    client, _ = make_client(embedder=embedder)
    with client:
        assert client.post("/embed", json={"images": [png_base64()]}, headers=AUTH).status_code == 501
