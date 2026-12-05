"""HTTP API (PRD section 10) with a fake pipeline over the synthetic index: no network, no model."""

from __future__ import annotations

import base64
import dataclasses
import json
import logging
import re
import threading
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlsplit

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from sfs_assistant.answer.schema import AnswerResult, Citation, RetrievedPage
from sfs_assistant.answer.stream import RESET, delta, stage
from sfs_assistant.api import UI_STATUS, create_app, ui_index
from sfs_assistant.config import Settings, load_settings
from sfs_assistant.model_client import ModelServerUnavailableError
from sfs_assistant.pipeline import PipelineError, ServiceError
from sfs_assistant.store import Index
from tests.test_search import SyntheticIndex, build_synthetic_index, make_settings

PAGE_TEXT = "Product range | AB-6,1×300 | 300 | 2156413 |"
UI_PAGE = "<!doctype html><title>UI</title><script src=\"app.js\"></script>"
UI_SCRIPT = "console.log('ui');"
UI_KEYS = {"status", "answer", "sources", "response_time_ms", "llm_used", "result"}


class FakePipeline:
    """Stands in for Pipeline: returns a fixed result or raises the error it is given."""

    def __init__(self, index: Index, result: AnswerResult) -> None:
        self.index = index
        self.result = result
        self.fail: Exception | None = None
        self.questions: list[str] = []
        self.hints: list[str | None] = []

    def answer(self, question: str, *, language_hint: str | None = None) -> AnswerResult:
        self.questions.append(question)
        self.hints.append(language_hint)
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
        confidence="high", timings={"embed_query": 0.1, "generate": 1.2}, response_time_s=1.4, llm_calls=1,
        retrieved=[
            RetrievedPage(doc_id=sheet, title="Product Sheet AB-6,1", page=2, pool="broad", score=0.9, text="x, p. 2"),
            RetrievedPage(doc_id=sheet, title="Product Sheet AB-6,1", page=1, pool="broad", score=0.5, text="x, p. 1"),
        ],
    )  # fmt: skip


@pytest.fixture
def pipeline(synthetic: SyntheticIndex) -> FakePipeline:
    return FakePipeline(synthetic.index, make_result(synthetic))


@pytest.fixture
def ui_dir(tmp_path: Path) -> Path:
    """A small UI folder: an index.html and one script."""
    folder = tmp_path / "ui"
    folder.mkdir()
    (folder / "index.html").write_text(UI_PAGE, encoding="utf-8")
    (folder / "app.js").write_text(UI_SCRIPT, encoding="utf-8")
    return folder


def ui_settings(ui_dir: Path) -> Settings:
    return make_settings(f"serve.ui_dir={ui_dir}")


@pytest.fixture
def client(pipeline: FakePipeline, ui_dir: Path) -> TestClient:
    return TestClient(create_app(pipeline, ui_settings(ui_dir)))


# --------------------------------------------------------------------------- /ask


def test_ask_returns_the_ui_reply(client: TestClient, pipeline: FakePipeline, synthetic: SyntheticIndex) -> None:
    response = client.post("/ask", json={"question": "Pack size?", "language": "de"})
    assert response.status_code == 200
    reply = response.json()
    sheet = synthetic.doc("sheet_ab")
    assert set(reply) == UI_KEYS
    assert reply["status"] == "answer"
    assert reply["answer"] == "300 pieces. [1] [2]"
    assert reply["result"]["answer"] == "300 pieces."
    # One source per citation, in order; `url` is absolute and only there when the page has an image.
    assert reply["sources"] == [
        {"id": 1, "file": "Product Sheet AB-6,1 | EN | V3.01", "page": 2, "url": f"http://testserver/page-image/{sheet}/2"},
        {"id": 2, "file": "Product Sheet AB-6,1 | EN | V3.01", "page": 3},
    ]
    for source in reply["sources"]:
        assert "section" not in source and "snippet" not in source
    assert reply["response_time_ms"] == 1400
    assert reply["llm_used"] is True
    # The source URL serves the page image.
    image = client.get(reply["sources"][0]["url"])
    assert image.status_code == 200 and image.headers["content-type"] == "image/jpeg"


def test_ask_source_file_leaves_out_empty_parts(client: TestClient, pipeline: FakePipeline) -> None:
    citation = pipeline.result.citations[0].model_copy(update={"language": None, "version": ""})
    pipeline.result = pipeline.result.model_copy(update={"citations": [citation]})
    assert client.post("/ask", json={"question": "Pack size?"}).json()["sources"][0]["file"] == "Product Sheet AB-6,1"


def test_ask_result_holds_the_full_result_with_image_urls(
    client: TestClient, pipeline: FakePipeline, synthetic: SyntheticIndex
) -> None:
    response = client.post("/ask", json={"question": "  Pack size?  "})
    assert response.status_code == 200
    data = response.json()["result"]
    sheet = synthetic.doc("sheet_ab")
    assert [c["image_url"] for c in data["citations"]] == [f"/page-image/{sheet}/2", None]
    assert [p["image_url"] for p in data["retrieved"]] == [f"/page-image/{sheet}/2", None]
    # Every other field exactly as model_dump gives it.
    expected = pipeline.result.model_dump()
    for item in [*data["citations"], *data["retrieved"]]:
        del item["image_url"]
    assert data == expected
    assert pipeline.questions == ["  Pack size?  "]


@pytest.mark.parametrize(
    "status, ui_status",
    [("answer", "answer"), ("clarify", "clarify"), ("not_documented", "not_found"), ("out_of_scope", "not_found")],
)
def test_ask_maps_every_status(client: TestClient, pipeline: FakePipeline, status: str, ui_status: str) -> None:
    pipeline.result = pipeline.result.model_copy(update={"status": status})
    reply = client.post("/ask", json={"question": "Pack size?"}).json()
    assert reply["status"] == ui_status and reply["result"]["status"] == status
    # Source marks only for `answer`; the pipeline's text stays in `result.answer`.
    assert reply["answer"] == ("300 pieces. [1] [2]" if ui_status == "answer" else "300 pieces.")
    assert reply["result"]["answer"] == "300 pieces."


@pytest.mark.parametrize(
    "status, text, cited, expected",
    [
        ("answer", "Die Nummer ist 2156413.", 1, "Die Nummer ist 2156413. [1]"),
        ("answer", "Die Nummer ist 2156413.", 2, "Die Nummer ist 2156413. [1] [2]"),
        ("answer", "Nicht dokumentiert.", 0, "Nicht dokumentiert."),
        ("clarify", "Welche Länge meinen Sie?", 1, "Welche Länge meinen Sie?"),
        ("not_documented", "Siehe Kundendienst.", 1, "Siehe Kundendienst."),
        ("out_of_scope", "Siehe Kundendienst.", 1, "Siehe Kundendienst."),
        ("answer", "Die Nummer ist 2156413 [1].", 2, "Die Nummer ist 2156413 [1]."),
        ("answer", "Siehe Tabelle [3].", 2, "Siehe Tabelle [3]. [1] [2]"),
    ],
    ids=["one-source", "two-sources", "no-source", "clarify", "not-documented", "out-of-scope",
         "already-marked", "mark-not-a-source"],  # fmt: skip
)
def test_ask_appends_source_marks(
    client: TestClient, pipeline: FakePipeline, status: str, text: str, cited: int, expected: str
) -> None:
    pipeline.result = pipeline.result.model_copy(
        update={"status": status, "answer": text, "citations": pipeline.result.citations[:cited]}
    )
    reply = client.post("/ask", json={"question": "Pack size?"}).json()
    assert reply["answer"] == expected
    assert reply["result"]["answer"] == text
    assert [source["id"] for source in reply["sources"]] == list(range(1, cited + 1))


def test_source_marks_can_be_switched_off(pipeline: FakePipeline, ui_dir: Path) -> None:
    settings = make_settings(f"serve.ui_dir={ui_dir},serve.append_source_marks=false")
    reply = TestClient(create_app(pipeline, settings)).post("/ask", json={"question": "Pack size?"}).json()
    assert reply["answer"] == "300 pieces." == reply["result"]["answer"]
    assert len(reply["sources"]) == 2


def test_status_mapping_covers_every_pipeline_status() -> None:
    from typing import get_args

    from sfs_assistant.answer.schema import Status

    assert set(UI_STATUS) == set(get_args(Status))
    assert set(UI_STATUS.values()) == {"answer", "clarify", "not_found"}


def test_status_without_ui_status_is_500(client: TestClient, pipeline: FakePipeline) -> None:
    pipeline.result = pipeline.result.model_construct(**{**dict(pipeline.result), "status": "something_new"})
    response = client.post("/ask", json={"question": "Pack size?"})
    assert response.status_code == 500
    assert "something_new" in response.json()["detail"] and "300 pieces" not in response.text


def test_ask_response_time_and_llm_used(client: TestClient, pipeline: FakePipeline) -> None:
    pipeline.result = pipeline.result.model_copy(update={"response_time_s": 0.0024, "llm_calls": 0})
    reply = client.post("/ask", json={"question": "Pack size?"}).json()
    assert reply["response_time_ms"] == 2 and reply["llm_used"] is False


@pytest.mark.parametrize(
    "body, hint",
    [
        ({"question": "2156413", "language": "fr"}, "fr"),
        ({"question": "2156413", "language": " DE "}, "de"),
        ({"question": "2156413", "language": "es"}, None),
        ({"question": "2156413", "language": ""}, None),
        ({"question": "2156413", "language": None}, None),
        ({"question": "2156413"}, None),
    ],
    ids=["fr", "upper-case", "unknown", "empty", "null", "missing"],
)
def test_ask_passes_the_language_hint(client: TestClient, pipeline: FakePipeline, body: dict[str, Any], hint: str | None) -> None:
    assert client.post("/ask", json=body).status_code == 200
    assert pipeline.hints == [hint]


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


def test_access_log_has_paths_and_status_but_no_query_or_question(
    client: TestClient, synthetic: SyntheticIndex, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level("INFO", logger="sfs_assistant.api")
    marker = "Geheime Markierung 2156413"
    assert client.get("/", params={"q": marker, "lang": "de"}, follow_redirects=False).status_code == 307
    page = client.get("/", params={"q": marker, "lang": "de", "api": "http://testserver"})
    assert page.status_code == 200
    image = f"/page-image/{synthetic.doc('sheet_ab')}/2"
    assert client.get(image).status_code == 200
    assert client.post("/ask", json={"question": "Secret question about the AB-6,1?"}).status_code == 200
    lines = [record.getMessage() for record in caplog.records if record.name == "sfs_assistant.api"]
    assert any(line.startswith("GET / 307 ") for line in lines)
    assert any(line.startswith("GET / 200 ") for line in lines)
    assert any(line.startswith(f"GET {image} 200 ") for line in lines)
    assert any(line.startswith("POST /ask 200 ") for line in lines)
    text = caplog.text
    for secret in ["Geheime", "Markierung", "2156413", "q=", "lang=", "api=", "Secret question", "300 pieces"]:
        assert secret not in text, secret


# --------------------------------------------------------------------------- /ask/stream


DRAFT = ["300 ", "pie", "ces."]


class StreamFakePipeline(FakePipeline):
    """FakePipeline that reports stages and a draft through `on_event`, as Pipeline does.

    `fail_at` is the stage after which `fail` is raised ("search" by default: the stream has begun).
    """

    def __init__(self, index: Index, result: AnswerResult) -> None:
        super().__init__(index, result)
        self.fail_at = "search"
        self.release: threading.Event | None = None
        self.finished = threading.Event()

    def answer(self, question: str, *, language_hint: str | None = None, on_event: Any = None) -> AnswerResult:
        self.questions.append(question)
        self.hints.append(language_hint)
        try:
            if on_event is None:
                if self.fail is not None:
                    raise self.fail
                return self.result
            for name in ["search", "rank", "write"]:
                on_event(stage(name))
                if self.fail is not None and name == self.fail_at:
                    raise self.fail
            if self.release is not None:
                self.release.wait(5)
            on_event(delta("Draft that is void."))
            on_event(RESET)
            for piece in DRAFT:
                on_event(delta(piece))
            on_event(stage("check"))
            return self.result
        finally:
            self.finished.set()


@pytest.fixture
def stream_pipeline(synthetic: SyntheticIndex) -> StreamFakePipeline:
    return StreamFakePipeline(synthetic.index, make_result(synthetic))


@pytest.fixture
def stream_client(stream_pipeline: StreamFakePipeline, ui_dir: Path) -> TestClient:
    return TestClient(create_app(stream_pipeline, ui_settings(ui_dir)))


def stream_lines(response: Any) -> list[dict[str, Any]]:
    body = response.content.decode("utf-8")
    assert body.endswith("\n")
    return [json.loads(line) for line in body.split("\n")[:-1]]


def test_ask_stream_sends_stages_draft_and_the_ask_reply(
    stream_client: TestClient, stream_pipeline: StreamFakePipeline
) -> None:
    response = stream_client.post("/ask/stream", json={"question": "Pack size?", "language": "de"})
    assert response.status_code == 200
    assert response.headers["content-type"] == "application/x-ndjson; charset=utf-8"
    assert response.headers["cache-control"] == "no-store" and response.headers["x-accel-buffering"] == "no"
    lines = stream_lines(response)
    assert lines[:3] == [{"event": "stage", "stage": name} for name in ["search", "rank", "write"]]
    assert lines[3:9] == [{"event": "delta", "text": "Draft that is void."}, {"event": "reset"},
                          *({"event": "delta", "text": piece} for piece in DRAFT),
                          {"event": "stage", "stage": "check"}]  # fmt: skip
    assert len(lines) == 10 and lines[-1]["event"] == "final" and set(lines[-1]) == {"event", "reply"}
    assert stream_pipeline.questions == ["Pack size?"] and stream_pipeline.hints == ["de"]
    # The final reply is exactly the /ask body for the same pipeline.
    ask = stream_client.post("/ask", json={"question": "Pack size?", "language": "de"})
    assert lines[-1]["reply"] == ask.json()
    assert lines[-1]["reply"]["answer"] == "300 pieces. [1] [2]"


def test_ask_stream_lines_are_compact_utf8(stream_client: TestClient, stream_pipeline: StreamFakePipeline) -> None:
    stream_pipeline.result = stream_pipeline.result.model_copy(update={"answer": "Länge ×300"})
    body = stream_client.post("/ask/stream", json={"question": "Länge?"}).content
    assert "Länge ×300".encode() in body
    assert b'{"event":"stage","stage":"search"}\n' in body


@pytest.mark.parametrize(
    "error, status",
    [(ServiceError("generate", ModelServerUnavailableError("down", url="u", attempts=1, status_code=None)), 503),
     (PipelineError(PAGE_TEXT), 500), (RuntimeError(PAGE_TEXT), 500)],
    ids=["service", "pipeline", "other"],
)
def test_ask_stream_error_after_start_is_the_ask_error(
    stream_client: TestClient, stream_pipeline: StreamFakePipeline, error: Exception, status: int
) -> None:
    stream_pipeline.fail = error
    lines = stream_lines(stream_client.post("/ask/stream", json={"question": "Pack size?"}))
    assert lines[0] == {"event": "stage", "stage": "search"}
    ask = stream_client.post("/ask", json={"question": "Pack size?"})
    assert ask.status_code == status
    assert lines[-1] == {"event": "error", "status": status, "detail": ask.json()["detail"]}
    assert len(lines) == 2 and PAGE_TEXT not in json.dumps(lines)


def test_ask_stream_status_without_ui_status_is_an_error_line(
    stream_client: TestClient, stream_pipeline: StreamFakePipeline
) -> None:
    stream_pipeline.result = stream_pipeline.result.model_construct(**{**dict(stream_pipeline.result), "status": "new"})
    last = stream_lines(stream_client.post("/ask/stream", json={"question": "Pack size?"}))[-1]
    assert last["event"] == "error" and last["status"] == 500 and "'new'" in last["detail"]


def test_ask_stream_ends_with_an_error_line_when_the_reply_cannot_be_written(
    stream_client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A final reply that is not valid JSON (a NaN) must not leave the client waiting: the stream ends."""
    from sfs_assistant import api

    monkeypatch.setattr(api, "_ui_reply", lambda *args, **kwargs: {"answer": "x", "score": float("nan")})
    lines = stream_lines(stream_client.post("/ask/stream", json={"question": "Pack size?"}))
    assert lines[-1]["event"] == "error" and lines[-1]["status"] == 500
    assert "ValueError" in lines[-1]["detail"]
    assert all(line["event"] != "final" for line in lines)


@pytest.mark.parametrize("body", [{"question": ""}, {"question": "   "}, {}, {"question": None}, None,
                                  {"question": {"text": PAGE_TEXT}}])  # fmt: skip
def test_ask_stream_empty_question_is_422_before_the_stream(
    stream_client: TestClient, stream_pipeline: StreamFakePipeline, body: Any
) -> None:
    response = stream_client.post("/ask/stream", json=body) if body is not None else stream_client.post("/ask/stream")
    assert response.status_code == 422 and response.headers["content-type"] == "application/json"
    assert "question is empty" in response.json()["detail"]
    assert PAGE_TEXT not in response.text and stream_pipeline.questions == []


@pytest.mark.parametrize("with_ui", [True, False], ids=["ui", "api-only"])
def test_ask_stream_switched_off_is_404(stream_pipeline: StreamFakePipeline, ui_dir: Path, tmp_path: Path,
                                       with_ui: bool) -> None:  # fmt: skip
    folder = ui_dir if with_ui else tmp_path / "no_ui"
    client = TestClient(create_app(stream_pipeline, make_settings(f"serve.ui_dir={folder},serve.stream_answers=false")))
    assert client.post("/ask/stream", json={"question": "Pack size?"}).status_code == 404
    assert stream_pipeline.questions == []
    assert client.post("/ask", json={"question": "Pack size?"}).json()["answer"] == "300 pieces. [1] [2]"


def test_ask_stream_is_on_by_default() -> None:
    shipped = Path(__file__).resolve().parent.parent / "config" / "settings.yaml"
    assert load_settings(shipped, load_env_file=False).serve.stream_answers is True


def test_ask_stream_never_logs_question_answer_or_draft(
    stream_client: TestClient, stream_pipeline: StreamFakePipeline, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level("DEBUG")
    assert stream_client.post("/ask/stream", json={"question": "Secret question 2156413?"}).status_code == 200
    stream_pipeline.fail = RuntimeError(PAGE_TEXT)
    stream_client.post("/ask/stream", json={"question": "Secret question 2156413?"})
    lines = [record.getMessage() for record in caplog.records if record.name == "sfs_assistant.api"]
    assert any(line.startswith("POST /ask/stream 200 ") for line in lines)
    assert any(line.startswith("ask stream: 200 status=answer") for line in lines)
    assert any(line.startswith("ask stream: 500 RuntimeError") for line in lines)
    for secret in ["Secret question", "2156413", "300 pieces", "pie", "Draft that is void", PAGE_TEXT, "delta"]:
        assert secret not in caplog.text, secret


def test_ask_stream_client_going_away_stops_writing(
    stream_client: TestClient, stream_pipeline: StreamFakePipeline
) -> None:
    stream_pipeline.release = threading.Event()
    with stream_client.stream("POST", "/ask/stream", json={"question": "Pack size?"}) as response:
        first = next(response.iter_lines())
        assert json.loads(first) == {"event": "stage", "stage": "search"}
    # The client has gone; the worker finishes its question on its own, without an error.
    stream_pipeline.release.set()
    assert stream_pipeline.finished.wait(5)
    # The server still answers.
    assert stream_client.post("/ask", json={"question": "Pack size?"}).status_code == 200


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
        "documents": len(synthetic.index.docs), "pages": len(synthetic.index.pages), "ui": True,
    }  # fmt: skip


def test_health_reports_a_pipeline_that_cannot_load(fake_env: None) -> None:
    class Broken:
        @property
        def index(self) -> Index:
            raise RuntimeError("no index")

    response = TestClient(create_app(Broken(), make_settings())).get("/health")
    assert response.status_code == 503 and response.json()["pipeline_loaded"] is False
    assert isinstance(response.json()["ui"], bool)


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


# --------------------------------------------------------------------------- browser UI


@pytest.mark.parametrize("path", ["/", "/index.html"])
def test_ui_page_without_api_redirects_with_this_server_as_api(client: TestClient, path: str) -> None:
    response = client.get(path, params={"lang": "fr", "q": "Bis zu welcher Länge?"}, follow_redirects=False)
    assert response.status_code == 307
    location = urlsplit(response.headers["location"])
    assert (location.scheme, location.netloc, location.path) == ("http", "testserver", path)
    assert parse_qs(location.query) == {"lang": ["fr"], "q": ["Bis zu welcher Länge?"], "api": ["http://testserver"]}
    bare = urlsplit(client.get(path, follow_redirects=False).headers["location"])
    assert parse_qs(bare.query) == {"api": ["http://testserver"]}


@pytest.mark.parametrize("path", ["/", "/index.html"])
def test_ui_page_with_api_is_served(client: TestClient, path: str) -> None:
    response = client.get(path, params={"api": "http://127.0.0.1:8000", "lang": "de"}, follow_redirects=False)
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/html")
    assert response.text == UI_PAGE
    # Following the redirect from a bare address lands on the page.
    assert client.get(path).text == UI_PAGE


def test_ui_static_file_is_served(client: TestClient) -> None:
    response = client.get("/app.js")
    assert response.status_code == 200 and response.text == UI_SCRIPT
    assert "javascript" in response.headers["content-type"]
    assert client.get("/missing.js").status_code == 404


def test_shipped_ui_is_complete() -> None:
    """The UI that `sfs serve` serves by default is in the repository with every file its page names."""
    # the shipped settings file itself (tests otherwise work on a copy in a temporary folder), no .env
    shipped = Path(__file__).resolve().parent.parent / "config" / "settings.yaml"
    index_html = ui_index(load_settings(shipped, load_env_file=False))
    assert index_html is not None, "serve.ui_dir has no index.html"
    page = index_html.read_text(encoding="utf-8")
    assert '<div id="root">' in page
    named = re.findall(r'(?:src|href)="\./([^"]+)"', page)
    scripts = [name for name in named if name.endswith(".js")]
    assert scripts and any(name.endswith(".css") for name in named)
    for name in named:
        assert (index_html.parent / name).is_file(), f"{name} is named by index.html but missing"
    # the 3D welcome screen is a second script file that the first one loads on demand
    main_script = (index_html.parent / scripts[0]).read_text(encoding="utf-8")
    lazy = set(re.findall(r"import\([\"'`]\./(scene3d-[^\"'`]+\.js)[\"'`]\)", main_script))
    assert lazy, "the main script names no scene file"
    for name in lazy:
        assert (index_html.parent / "assets" / name).is_file(), f"{name} is missing"


def test_api_routes_win_over_ui_files(pipeline: FakePipeline, ui_dir: Path) -> None:
    (ui_dir / "health").write_text("not the API", encoding="utf-8")
    client = TestClient(create_app(pipeline, ui_settings(ui_dir)))
    assert client.get("/health").json()["status"] == "ok"
    assert client.post("/ask", json={"question": "Pack size?"}).json()["status"] == "answer"


def test_ui_cannot_leave_its_folder(client: TestClient, ui_dir: Path, tmp_path: Path) -> None:
    secret = (tmp_path / "secret.jpg").read_bytes()  # written by the `synthetic` fixture, next to the UI folder
    (ui_dir / "link.jpg").symlink_to(tmp_path / "secret.jpg")
    for address in ["/../secret.jpg", "/..%2Fsecret.jpg", "/%2E%2E/secret.jpg", "/%2e%2e%2fsecret.jpg",
                    "/ui/../../secret.jpg", "/..%5Csecret.jpg", "/link.jpg", "/%2Fetc%2Fpasswd"]:  # fmt: skip
        response = client.get(address)
        assert response.status_code == 404, address
        assert response.content != secret, address


@pytest.mark.parametrize("make_folder", [False, True], ids=["no-folder", "no-index-html"])
def test_missing_ui_folder_serves_the_api_only(pipeline: FakePipeline, tmp_path: Path, make_folder: bool) -> None:
    folder = tmp_path / "no_ui"
    if make_folder:
        folder.mkdir()
        (folder / "app.js").write_text(UI_SCRIPT, encoding="utf-8")
    client = TestClient(create_app(pipeline, ui_settings(folder)))
    assert client.post("/ask", json={"question": "Pack size?"}).json()["status"] == "answer"
    assert client.get("/", follow_redirects=False).status_code == 404
    assert client.get("/index.html", follow_redirects=False).status_code == 404
    assert client.get("/app.js").status_code == 404
    assert client.get("/health").json()["ui"] is False


# --------------------------------------------------------------------------- sfs serve


def test_serve_warms_up_and_listens_on_localhost_by_default(
    synthetic: SyntheticIndex, monkeypatch: pytest.MonkeyPatch, ui_dir: Path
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
    def fake_run(app: Any, host: str, port: int, **kwargs: Any) -> None:
        events.append((type(app).__name__, host, port))
        events.append(("access_log", kwargs.get("access_log")))

    monkeypatch.setattr(uvicorn, "run", fake_run)
    outcome = CliRunner().invoke(cli.app, ["serve", "--flags", f"context_pages=3,serve.ui_dir={ui_dir}"])
    assert outcome.exit_code == 0, outcome.output
    # uvicorn's own access log is off: it would print query strings (`/?q=<question>`).
    assert events == [("flags", 3), "warm_up", ("FastAPI", "127.0.0.1", 8000), ("access_log", False)]
    events.clear()
    assert "Browser UI: open http://127.0.0.1:8000/" in outcome.output
    flags = f"serve.ui_dir={ui_dir}"
    outcome = CliRunner().invoke(cli.app, ["serve", "--host", "0.0.0.0", "--port", "9123", "--flags", flags])
    assert outcome.exit_code == 0
    assert events[-2:] == [("FastAPI", "0.0.0.0", 9123), ("access_log", False)]
    assert "Browser UI: open http://127.0.0.1:9123/" in outcome.output


def test_serve_says_when_no_ui_folder_is_found(
    synthetic: SyntheticIndex, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    import uvicorn
    from typer.testing import CliRunner

    from sfs_assistant import cli
    from sfs_assistant import pipeline as pipeline_module

    class CliPipeline(FakePipeline):
        def __init__(self, settings: Any) -> None:
            super().__init__(synthetic.index, make_result(synthetic))

        def warm_up(self) -> None:
            pass

    monkeypatch.setattr(pipeline_module, "Pipeline", CliPipeline)
    monkeypatch.setattr(uvicorn, "run", lambda app, host, port, **kwargs: None)
    outcome = CliRunner().invoke(cli.app, ["serve", "--flags", f"serve.ui_dir={tmp_path / 'no_ui'}"])
    assert outcome.exit_code == 0, outcome.output
    assert "No UI folder found" in outcome.output and "Browser UI" not in outcome.output


# --------------------------------------------------------------------------- access gate (hosted demo)

GATE_PASSWORD = "correct horse battery staple"


def _basic(user: str, password: str) -> dict[str, str]:
    token = base64.b64encode(f"{user}:{password}".encode()).decode("ascii")
    return {"Authorization": f"Basic {token}"}


@pytest.fixture
def gated(stream_pipeline: StreamFakePipeline, ui_dir: Path, monkeypatch: pytest.MonkeyPatch) -> TestClient:
    """The app with the access gate on (password set, user left at its default)."""
    monkeypatch.setenv("SFS_ACCESS_PASSWORD", GATE_PASSWORD)
    monkeypatch.delenv("SFS_ACCESS_USER", raising=False)
    return TestClient(create_app(stream_pipeline, ui_settings(ui_dir)))


def _gated_requests(synthetic: SyntheticIndex) -> list[tuple[str, str, dict[str, Any] | None]]:
    image = f"/page-image/{synthetic.doc('sheet_ab')}/2"
    body = {"question": "Pack size?"}
    return [("GET", "/", None), ("GET", "/?api=x", None), ("GET", "/app.js", None), ("POST", "/ask", body),
            ("POST", "/ask/stream", body), ("GET", image, None)]  # fmt: skip


@pytest.mark.parametrize(
    "headers",
    [{}, _basic("sfs", "wrong"), _basic("other", GATE_PASSWORD), {"Authorization": "Bearer " + GATE_PASSWORD},
     {"Authorization": "Basic !!!not-base64"}, {"Authorization": "Basic " + base64.b64encode(b"nocolon").decode()}],
    ids=["none", "wrong-password", "wrong-user", "bearer", "bad-base64", "no-colon"],
)  # fmt: skip
def test_gate_refuses_without_the_right_credentials(
    gated: TestClient, synthetic: SyntheticIndex, stream_pipeline: StreamFakePipeline, headers: dict[str, str]
) -> None:
    for method, path, body in _gated_requests(synthetic):
        response = gated.request(method, path, json=body, headers=headers, follow_redirects=False)
        assert response.status_code == 401, (method, path)
        assert response.headers["www-authenticate"].startswith("Basic realm=")
        assert GATE_PASSWORD not in response.text
    assert stream_pipeline.questions == []  # nothing reached the pipeline


def test_gate_lets_the_right_credentials_through(gated: TestClient, synthetic: SyntheticIndex) -> None:
    auth = _basic("sfs", GATE_PASSWORD)
    redirect = gated.get("/", headers=auth, follow_redirects=False)
    assert redirect.status_code == 307
    page = gated.get("/?api=x", headers=auth)
    assert page.status_code == 200 and page.text == UI_PAGE
    assert gated.get("/app.js", headers=auth).text == UI_SCRIPT
    ask = gated.post("/ask", json={"question": "Pack size?"}, headers=auth)
    assert ask.status_code == 200 and ask.json()["status"] == "answer"
    stream = gated.post("/ask/stream", json={"question": "Pack size?"}, headers=auth)
    assert stream.status_code == 200
    assert json.loads(stream.text.strip().splitlines()[-1])["event"] == "final"
    image = gated.get(f"/page-image/{synthetic.doc('sheet_ab')}/2", headers=auth)
    assert image.status_code == 200 and image.headers["content-type"] == "image/jpeg"


def test_gate_leaves_health_open(gated: TestClient) -> None:
    response = gated.get("/health")
    assert response.status_code == 200 and response.json()["status"] == "ok"


def test_gate_user_comes_from_the_environment(
    pipeline: FakePipeline, ui_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("SFS_ACCESS_PASSWORD", GATE_PASSWORD)
    monkeypatch.setenv("SFS_ACCESS_USER", "jury")
    client = TestClient(create_app(pipeline, ui_settings(ui_dir)))
    assert client.get("/health").status_code == 200
    assert client.post("/ask", json={"question": "Q?"}, headers=_basic("sfs", GATE_PASSWORD)).status_code == 401
    assert client.post("/ask", json={"question": "Q?"}, headers=_basic("jury", GATE_PASSWORD)).status_code == 200


@pytest.mark.parametrize("value", [None, ""], ids=["unset", "empty"])
def test_gate_off_needs_no_credentials(
    pipeline: FakePipeline, ui_dir: Path, synthetic: SyntheticIndex, monkeypatch: pytest.MonkeyPatch, value: str | None
) -> None:
    if value is None:
        monkeypatch.delenv("SFS_ACCESS_PASSWORD", raising=False)
    else:
        monkeypatch.setenv("SFS_ACCESS_PASSWORD", value)
    client = TestClient(create_app(pipeline, ui_settings(ui_dir)))
    assert client.get("/?api=x").status_code == 200
    assert client.post("/ask", json={"question": "Pack size?"}).status_code == 200
    assert client.get(f"/page-image/{synthetic.doc('sheet_ab')}/2").status_code == 200
    assert "www-authenticate" not in client.get("/health").headers


def test_gate_does_not_log_the_password_or_the_header(
    gated: TestClient, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)
    gated.post("/ask", json={"question": "Q?"}, headers=_basic("sfs", "a-wrong-guess"))
    gated.post("/ask", json={"question": "Q?"}, headers=_basic("sfs", GATE_PASSWORD))
    token = _basic("sfs", GATE_PASSWORD)["Authorization"].split()[1]
    for text in (GATE_PASSWORD, "a-wrong-guess", token):
        assert text not in caplog.text
    assert "POST /ask 401" in caplog.text
