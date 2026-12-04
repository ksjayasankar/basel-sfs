"""HTTP API (PRD section 10) with a fake pipeline over the synthetic index: no network, no model."""

from __future__ import annotations

import dataclasses
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from sfs_assistant.answer.schema import AnswerResult, Citation, RetrievedPage
from sfs_assistant.api import create_app
from sfs_assistant.model_client import ModelServerUnavailableError
from sfs_assistant.pipeline import PipelineError, ServiceError
from sfs_assistant.store import Index
from tests.test_search import SyntheticIndex, build_synthetic_index, make_settings

PAGE_TEXT = "Product range | AB-6,1×300 | 300 | 2156413 |"


class FakePipeline:
    """Stands in for Pipeline: returns a fixed result or raises the error it is given."""

    def __init__(self, index: Index, result: AnswerResult) -> None:
        self.index = index
        self.result = result
        self.fail: Exception | None = None
        self.questions: list[str] = []

    def answer(self, question: str) -> AnswerResult:
        self.questions.append(question)
        if self.fail is not None:
            raise self.fail
        return self.result


@pytest.fixture
def synthetic(tmp_path: Path, fake_env: None) -> SyntheticIndex:
    synthetic = build_synthetic_index(tmp_path / "index", make_settings())
    index = synthetic.index
    assert index.work_dir is not None
    # A stored image for page 2 of the product sheet only; page 1's file is not on disk.
    image = index.work_dir / index.pages[synthetic.row("sheet_ab", 2)].image  # type: ignore[operator]
    image.parent.mkdir(parents=True)
    Image.new("RGB", (8, 8), "white").save(image, format="JPEG")
    # Page 3 has no image at all; page 3 of the catalogue points outside the work directory.
    secret = tmp_path / "secret.jpg"
    Image.new("RGB", (4, 4), "black").save(secret, format="JPEG")
    pages = list(index.pages)
    no_image, escape = synthetic.row("sheet_ab", 3), synthetic.row("catalogue", 3)
    pages[no_image] = dataclasses.replace(pages[no_image], image=None)
    pages[escape] = dataclasses.replace(pages[escape], image="../secret.jpg")
    index.pages = tuple(pages)
    return synthetic


def make_result(synthetic: SyntheticIndex) -> AnswerResult:
    sheet = synthetic.doc("sheet_ab")

    def citation(page: int) -> Citation:
        return Citation(doc_id=sheet, title="Product Sheet AB-6,1", language="en", version="V3.01", page=page,
                        text=f"Product Sheet AB-6,1 | EN | V3.01, p. {page}", image=f"page_images/sheet_ab/p{page:04d}.jpg")  # fmt: skip

    return AnswerResult(
        question="Pack size?", language="en", status="answer", answer="300 pieces.", citations=[citation(2), citation(3)],
        sources=["Product Sheet AB-6,1 | EN | V3.01, p. 2", "Product Sheet AB-6,1 | EN | V3.01, p. 3"],
        confidence="high", timings={"embed_query": 0.1, "generate": 1.2}, response_time_s=1.4,
        retrieved=[
            RetrievedPage(doc_id=sheet, title="Product Sheet AB-6,1", page=2, pool="broad", score=0.9, text="x, p. 2"),
            RetrievedPage(doc_id=sheet, title="Product Sheet AB-6,1", page=1, pool="broad", score=0.5, text="x, p. 1"),
        ],
    )  # fmt: skip


@pytest.fixture
def pipeline(synthetic: SyntheticIndex) -> FakePipeline:
    return FakePipeline(synthetic.index, make_result(synthetic))


@pytest.fixture
def client(pipeline: FakePipeline) -> TestClient:
    return TestClient(create_app(pipeline, make_settings()))


# --------------------------------------------------------------------------- /ask


def test_ask_returns_the_result_with_image_urls(client: TestClient, pipeline: FakePipeline, synthetic: SyntheticIndex) -> None:
    response = client.post("/ask", json={"question": "  Pack size?  "})
    assert response.status_code == 200
    data = response.json()
    sheet = synthetic.doc("sheet_ab")
    assert [c["image_url"] for c in data["citations"]] == [f"/page-image/{sheet}/2", None]
    assert [p["image_url"] for p in data["retrieved"]] == [f"/page-image/{sheet}/2", None]
    # Every other field exactly as model_dump gives it.
    expected = pipeline.result.model_dump()
    for item in [*data["citations"], *data["retrieved"]]:
        del item["image_url"]
    assert data == expected
    assert pipeline.questions == ["  Pack size?  "]


@pytest.mark.parametrize("body", [{"question": ""}, {"question": "   "}, {}, {"question": None}])
def test_empty_or_missing_question_is_422(client: TestClient, pipeline: FakePipeline, body: dict[str, Any]) -> None:
    response = client.post("/ask", json=body)
    assert response.status_code == 422
    assert "question is empty" in response.json()["detail"]
    assert pipeline.questions == []


def test_no_body_or_wrong_type_is_422_without_echo(client: TestClient) -> None:
    assert client.post("/ask").status_code == 422
    response = client.post("/ask", json={"question": {"text": PAGE_TEXT}})
    assert response.status_code == 422
    assert PAGE_TEXT not in response.text and "2156413" not in response.text


def test_service_error_is_503(client: TestClient, pipeline: FakePipeline) -> None:
    pipeline.fail = ServiceError("embed_query", ModelServerUnavailableError("down", url="u", attempts=1, status_code=None))
    response = client.post("/ask", json={"question": "Pack size?"})
    assert response.status_code == 503
    assert "embed_query" in response.json()["detail"] and "model server" in response.json()["detail"]


@pytest.mark.parametrize("error", [PipelineError(PAGE_TEXT), RuntimeError(PAGE_TEXT)])
def test_other_errors_are_500_without_page_text(client: TestClient, pipeline: FakePipeline, error: Exception) -> None:
    pipeline.fail = error
    response = client.post("/ask", json={"question": "Pack size?"})
    assert response.status_code == 500
    assert type(error).__name__ in response.json()["detail"]
    assert "2156413" not in response.text


def test_ask_never_logs_question_or_answer(
    client: TestClient, pipeline: FakePipeline, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level("DEBUG")
    assert client.post("/ask", json={"question": "Secret question 2156413?"}).status_code == 200
    pipeline.fail = RuntimeError(PAGE_TEXT)
    assert client.post("/ask", json={"question": "Secret question 2156413?"}).status_code == 500
    assert "Secret question" not in caplog.text and "300 pieces" not in caplog.text and PAGE_TEXT not in caplog.text
    assert "status=answer" in caplog.text


# --------------------------------------------------------------------------- /page-image


def test_page_image_is_served(client: TestClient, synthetic: SyntheticIndex) -> None:
    response = client.get(f"/page-image/{synthetic.doc('sheet_ab')}/2")
    assert response.status_code == 200
    assert response.headers["content-type"] == "image/jpeg"
    assert response.content[:3] == b"\xff\xd8\xff"


@pytest.mark.parametrize(
    "doc, page",
    [("sheet_ab", 1), ("sheet_ab", 3), ("sheet_ab", 99), (None, 1)],
    ids=["file-missing", "no-image", "unknown-page", "unknown-document"],
)
def test_page_image_404(client: TestClient, synthetic: SyntheticIndex, doc: str | None, page: int) -> None:
    doc_id = synthetic.doc(doc) if doc else 999
    assert client.get(f"/page-image/{doc_id}/{page}").status_code == 404


def test_page_image_cannot_leave_the_image_folder(client: TestClient, synthetic: SyntheticIndex) -> None:
    # A stored path pointing outside the work directory is refused.
    assert client.get(f"/page-image/{synthetic.doc('catalogue')}/3").status_code == 404
    # The address takes numbers only; a path in it never reaches a file.
    for address in [
        "/page-image/../secret.jpg",
        "/page-image/1/..%2F..%2Fsecret.jpg",
        "/page-image/..%2F..%2Fsecret.jpg/1",
        "/page-image/1/2/../../../secret.jpg",
    ]:
        response = client.get(address)
        assert response.status_code in (404, 422), address
        assert response.headers["content-type"] != "image/jpeg"


# --------------------------------------------------------------------------- /health and CORS


def test_health(client: TestClient, synthetic: SyntheticIndex) -> None:
    response = client.get("/health")
    assert response.status_code == 200
    assert response.json() == {
        "status": "ok", "pipeline_loaded": True,
        "documents": len(synthetic.index.docs), "pages": len(synthetic.index.pages),
    }  # fmt: skip


def test_health_reports_a_pipeline_that_cannot_load(fake_env: None) -> None:
    class Broken:
        @property
        def index(self) -> Index:
            raise RuntimeError("no index")

    response = TestClient(create_app(Broken(), make_settings())).get("/health")
    assert response.status_code == 503 and response.json()["pipeline_loaded"] is False


@pytest.mark.parametrize("origin", ["http://localhost:5173", "http://127.0.0.1:3000", "http://localhost"])
def test_cors_allows_local_origins(client: TestClient, origin: str) -> None:
    response = client.get("/health", headers={"Origin": origin})
    assert response.headers["access-control-allow-origin"] == origin
    preflight = client.options(
        "/ask", headers={"Origin": origin, "Access-Control-Request-Method": "POST", "Access-Control-Request-Headers": "content-type"}
    )
    assert preflight.status_code == 200 and preflight.headers["access-control-allow-origin"] == origin


@pytest.mark.parametrize("origin", ["http://example.com", "http://localhost.example.com", "http://127.0.0.1.evil:80"])
def test_cors_refuses_other_origins(client: TestClient, origin: str) -> None:
    response = client.get("/health", headers={"Origin": origin})
    assert "access-control-allow-origin" not in response.headers


def test_cors_pattern_comes_from_settings(pipeline: FakePipeline) -> None:
    settings = make_settings(r"serve.cors_origin_regex=^http://ui\.local:8080$")
    client = TestClient(create_app(pipeline, settings))
    assert client.get("/health", headers={"Origin": "http://ui.local:8080"}).headers["access-control-allow-origin"]
    assert "access-control-allow-origin" not in client.get("/health", headers={"Origin": "http://localhost:5173"}).headers


# --------------------------------------------------------------------------- sfs serve


def test_serve_warms_up_and_listens_on_localhost_by_default(
    synthetic: SyntheticIndex, monkeypatch: pytest.MonkeyPatch
) -> None:
    import uvicorn
    from typer.testing import CliRunner

    from sfs_assistant import cli
    from sfs_assistant import pipeline as pipeline_module

    events: list[Any] = []

    class CliPipeline(FakePipeline):
        def __init__(self, settings: Any) -> None:
            super().__init__(synthetic.index, make_result(synthetic))
            events.append(("flags", settings.features.context_pages))

        def warm_up(self) -> None:
            events.append("warm_up")

    monkeypatch.setattr(pipeline_module, "Pipeline", CliPipeline)
    monkeypatch.setattr(uvicorn, "run", lambda app, host, port, **kwargs: events.append((type(app).__name__, host, port)))
    outcome = CliRunner().invoke(cli.app, ["serve", "--flags", "context_pages=3"])
    assert outcome.exit_code == 0, outcome.output
    assert events == [("flags", 3), "warm_up", ("FastAPI", "127.0.0.1", 8000)]
    events.clear()
    assert CliRunner().invoke(cli.app, ["serve", "--host", "0.0.0.0", "--port", "9123"]).exit_code == 0
    assert events[-1] == ("FastAPI", "0.0.0.0", 9123)
