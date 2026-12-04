"""HTTP API for the browser UI (PRD section 10). Started with `uv run sfs serve`.

Endpoints:

- `POST /ask` with `{"question": "..."}`: the `AnswerResult` as JSON. Every citation and every
  retrieved page also carries `image_url`, the address of its page image on this server, or null
  when the page has no stored image.
- `GET /page-image/{doc_id}/{page}`: the JPEG image of one page. The file is looked up through the
  index by document id and page number; the caller never names a file, and a stored path that
  points outside the work directory is refused.
- `GET /health`: whether the pipeline is loaded, and the document and page counts of the index.

The pipeline is passed in, so tests use a fake. Endpoints are plain `def` functions: FastAPI runs
them in its thread pool, and `Pipeline.answer` is safe to share between threads.

Request bodies, questions and answers are never logged: they contain document text (PRD section 8).
Only the status, the stage timings and the response time are.
"""

from __future__ import annotations

import logging
import time
from pathlib import Path
from typing import Any

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel

from sfs_assistant.config import Settings
from sfs_assistant.pipeline import EmptyQuestionError, PipelineError, ServiceError

logger = logging.getLogger(__name__)

IMAGE_ROUTE = "/page-image"
IMAGE_MEDIA_TYPE = "image/jpeg"
EMPTY_QUESTION_MESSAGE = 'The question is empty. Send JSON {"question": "..."} with a non-empty question.'


class AskRequest(BaseModel):
    question: str | None = None


def image_url(doc_id: int, page: int) -> str:
    """Address of a page image on this server."""
    return f"{IMAGE_ROUTE}/{doc_id}/{page}"


def find_page_image(index: Any, doc_id: int, page: int) -> Path | None:
    """The stored image of a page, by document id and page number, or None.

    The first part of the page that has an image file wins (an XLSX sheet split into parts has one
    page number for several parts). The path must stay inside the index's work directory.
    """
    work_dir = getattr(index, "work_dir", None)
    if work_dir is None:
        return None
    root = Path(work_dir).resolve()
    for row in index.rows_for_doc(doc_id):
        if index.pages[row].page != page:
            continue
        path = index.image_path(row)
        if path is None:
            continue
        resolved = Path(path).resolve()
        if resolved.is_relative_to(root) and resolved.is_file():
            return resolved
    return None


def _with_image_urls(result: Any, index: Any) -> dict[str, Any]:
    """`result.model_dump()` plus `image_url` on every citation and retrieved page."""
    data: dict[str, Any] = result.model_dump()
    cache: dict[tuple[int, int], str | None] = {}

    def url_for(doc_id: int, page: int) -> str | None:
        key = (doc_id, page)
        if key not in cache:
            cache[key] = image_url(doc_id, page) if find_page_image(index, doc_id, page) is not None else None
        return cache[key]

    for item in [*data.get("citations", []), *data.get("retrieved", [])]:
        item["image_url"] = url_for(item["doc_id"], item["page"])
    return data


def _error(status_code: int, message: str) -> JSONResponse:
    return JSONResponse(status_code=status_code, content={"detail": message})


def create_app(pipeline: Any, settings: Settings) -> FastAPI:
    """The API around one loaded pipeline (anything with `answer(question)` and `index`)."""
    app = FastAPI(title="Product documentation assistant API", docs_url=None, redoc_url=None, openapi_url=None)
    app.add_middleware(
        CORSMiddleware,
        allow_origin_regex=settings.serve.cors_origin_regex,
        allow_methods=["GET", "POST"],
        allow_headers=["Content-Type"],
    )

    @app.exception_handler(RequestValidationError)
    def _invalid_request(request: Request, error: RequestValidationError) -> JSONResponse:
        # FastAPI's default reply echoes the request body; this one does not.
        logger.info("%s %s: 422 invalid request", request.method, request.url.path)
        return _error(422, EMPTY_QUESTION_MESSAGE if request.url.path == "/ask" else "Invalid request.")

    @app.post("/ask")
    def ask(body: AskRequest | None = None) -> Any:
        started = time.perf_counter()
        question = body.question if body is not None else None
        if question is None or not question.strip():
            logger.info("ask: 422 empty question")
            return _error(422, EMPTY_QUESTION_MESSAGE)
        try:
            result = pipeline.answer(question)
            data = _with_image_urls(result, pipeline.index)
        except EmptyQuestionError:
            logger.info("ask: 422 empty question")
            return _error(422, EMPTY_QUESTION_MESSAGE)
        except ServiceError as error:
            logger.warning("ask: 503 service failed at stage %s after %.2f s", error.stage, time.perf_counter() - started)
            return _error(503, str(error))
        except PipelineError as error:
            logger.error("ask: 500 %s after %.2f s", type(error).__name__, time.perf_counter() - started)
            return _error(500, f"The question could not be answered ({type(error).__name__}).")
        except Exception as error:  # noqa: BLE001 - any failure is a short 500, never page text
            logger.error("ask: 500 %s after %.2f s", type(error).__name__, time.perf_counter() - started)
            return _error(500, f"Internal error while answering ({type(error).__name__}).")
        timings = ", ".join(f"{name} {seconds:.2f}" for name, seconds in result.timings.items())
        logger.info(
            "ask: 200 status=%s confidence=%s sources=%d | %s | response %.2f s | request %.2f s",
            result.status, result.confidence, len(result.sources), timings, result.response_time_s,
            time.perf_counter() - started,
        )  # fmt: skip
        return data

    @app.get(IMAGE_ROUTE + "/{doc_id}/{page}")
    def page_image(doc_id: int, page: int) -> Any:
        try:
            path = find_page_image(pipeline.index, doc_id, page)
        except Exception as error:  # noqa: BLE001 - the index could not be loaded
            logger.error("page image: 500 %s", type(error).__name__)
            return _error(500, f"The index is not available ({type(error).__name__}).")
        if path is None:
            return _error(404, f"No page image for document {doc_id}, page {page}.")
        return FileResponse(path, media_type=IMAGE_MEDIA_TYPE)

    @app.get("/health")
    def health() -> Any:
        try:
            index = pipeline.index
        except Exception as error:  # noqa: BLE001 - report, do not raise
            logger.error("health: 503 %s", type(error).__name__)
            return JSONResponse(
                status_code=503,
                content={"status": "error", "pipeline_loaded": False, "error": type(error).__name__},
            )
        return {"status": "ok", "pipeline_loaded": True, "documents": len(index.docs), "pages": len(index.pages)}

    return app


__all__ = ["AskRequest", "create_app", "find_page_image", "image_url"]
