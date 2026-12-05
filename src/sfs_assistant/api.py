"""HTTP API for the browser UI (PRD section 10). Started with `uv run sfs serve`.

Endpoints:

- `POST /ask` with `{"question": "...", "language": "de"}` (`language` optional): the reply the
  browser UI reads, `{status, answer, sources, response_time_ms, llm_used}`, plus `result`, the full
  `AnswerResult` as JSON. In `result`, every citation and every retrieved page also carries
  `image_url`, the address of its page image on this server, or null when the page has no stored
  image. `status` is the UI's (`answer`, `clarify`, `not_found`), mapped by `UI_STATUS`. Each source
  is `{id, file, page}` plus `url`, the absolute address of the page image, when there is one.
  With `serve.append_source_marks`, the top-level `answer` of an `answer` reply ends with the source
  marks `[1] [2] ...`; `result.answer` is the pipeline's text, unchanged.
  `language` is the UI's language; it is the answer language only when the question's own language
  cannot be detected.
- `POST /ask/stream` with the same body: the same answer, streamed as NDJSON (one JSON object per
  line) while it is made: `stage` lines (`search`, `rank`, `write`, `check`), `delta` lines with
  the draft answer text as the model writes it, `reset` when the draft is void because another
  model call follows, and one last line, `{"event": "final", "reply": <the /ask body>}` or
  `{"event": "error", "status": ..., "detail": ...}` with what `/ask` would have returned. The
  draft is not the answer: the final reply may differ (citation retry, refusal sentence, pointer,
  source marks). An empty question is a plain 422 before the stream starts. The pipeline runs in a
  worker thread; when the client goes away, nothing more is written and the worker finishes on its
  own. `serve.stream_answers: false` removes the route (404), so a client falls back to `/ask`.
- `GET /page-image/{doc_id}/{page}`: the JPEG image of one page. The file is looked up through the
  index by document id and page number; the caller never names a file, and a stored path that
  points outside the work directory is refused.
- `GET /health`: whether the pipeline is loaded, the document and page counts of the index, and
  whether the browser UI is served.
- `GET /` and `GET /index.html`: the browser UI from `serve.ui_dir` (the built React UI by default;
  the team's first UI in `src/ui` works the same way). Without an `api` query parameter they
  redirect to the same address with `api=<this server>` added, so the UI asks this server (the
  first UI would otherwise start in its mock mode). Every other file of the folder is a static file; the API
  routes are registered first and win. When the folder or its `index.html` is missing, only the API
  is served.

The pipeline is passed in, so tests use a fake. Endpoints are plain `def` functions: FastAPI runs
them in its thread pool, and `Pipeline.answer` is safe to share between threads.

Request bodies, questions and answers are never logged: they contain document text (PRD section 8).
Only the status, the stage timings and the response time are. Query strings are not logged either:
the UI's deep link `/?q=<question>` carries a question in it. One middleware writes the only access
line per request (method, path without the query string, status code, duration); `sfs serve` runs
uvicorn with its own access log off, because that log prints the full request line.

Access gate (for a hosted demo; off by default): when the environment variable `SFS_ACCESS_PASSWORD`
is set and not empty when the app is created, every route except `GET /health` needs HTTP Basic
authentication with the user `SFS_ACCESS_USER` (default `sfs`) and that password; otherwise the
reply is 401 with `WWW-Authenticate: Basic`, so the browser asks once and then sends the credentials
with every request to the same address (the UI's own `fetch` calls included). The check compares in
constant time and never logs the header or the password. Unset, the API behaves exactly as before.
"""

from __future__ import annotations

import asyncio
import base64
import binascii
import json
import logging
import os
import re
import secrets
import threading
import time
from collections.abc import AsyncIterator, Callable
from pathlib import Path
from typing import Any

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from sfs_assistant.answer.cite import format_document
from sfs_assistant.answer.stream import AnswerEvent
from sfs_assistant.config import Settings
from sfs_assistant.pipeline import EmptyQuestionError, PipelineError, ServiceError

logger = logging.getLogger(__name__)

IMAGE_ROUTE = "/page-image"
IMAGE_MEDIA_TYPE = "image/jpeg"
EMPTY_QUESTION_MESSAGE = 'The question is empty. Send JSON {"question": "..."} with a non-empty question.'
_MARK = re.compile(r"\[(\d+)\]")
UI_INDEX = "index.html"
STREAM_ROUTE = "/ask/stream"
STREAM_MEDIA_TYPE = "application/x-ndjson; charset=utf-8"
STREAM_HEADERS = {"Cache-Control": "no-store", "X-Accel-Buffering": "no"}
UI_API_PARAM = "api"
ACCESS_PASSWORD_ENV = "SFS_ACCESS_PASSWORD"
ACCESS_USER_ENV = "SFS_ACCESS_USER"
DEFAULT_ACCESS_USER = "sfs"
OPEN_PATHS = frozenset({"/health"})  # reachable without credentials when the gate is on
ACCESS_REALM = "Product documentation assistant"
# Pipeline status -> the status the browser UI knows. A status missing here is an error, never a default.
UI_STATUS: dict[str, str] = {
    "answer": "answer",
    "clarify": "clarify",
    "not_documented": "not_found",
    "out_of_scope": "not_found",
}


class AskRequest(BaseModel):
    question: str | None = None
    language: str | None = None  # the UI's language; a fallback for the answer language only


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


def ui_index(settings: Settings) -> Path | None:
    """The UI's `index.html` under `serve.ui_dir`, or None when the folder or the file is missing."""
    path = Path(settings.serve.ui_dir) / UI_INDEX
    return path if path.is_file() else None


def _language_hint(language: str | None, settings: Settings) -> str | None:
    """The UI's language as a kept language code, or None (unknown or missing languages are ignored)."""
    if language is None:
        return None
    code = language.strip().lower()
    return code if code in settings.languages.keep else None


def with_source_marks(answer: str, status: str, source_ids: list[int]) -> str:
    """`answer` plus one space and `[1] [2] ...` for all sources, for the UI's citation buttons.

    Only for the UI status `answer` with at least one source, and only when the text has no `[n]`
    yet whose n is a source id. The marks go at the end: the pipeline knows which pages the answer
    rests on, not which sentence rests on which page.
    """
    if status != "answer" or not source_ids:
        return answer
    if any(int(n) in source_ids for n in _MARK.findall(answer)):
        return answer
    return f"{answer} " + " ".join(f"[{n}]" for n in source_ids)


def _ui_reply(data: dict[str, Any], base_url: str, *, source_marks: bool = True) -> dict[str, Any]:
    """The reply the browser UI reads, around `data` (the result with image URLs), which goes under `result`.

    The caller has checked that `data["status"]` is in `UI_STATUS`. Sources follow the citations in
    order; `url` is set only when the page has a stored image. With `source_marks`, the top-level
    answer carries the source marks (`with_source_marks`); `result.answer` is never changed.
    """
    status = UI_STATUS[data["status"]]
    sources: list[dict[str, Any]] = []
    for number, citation in enumerate(data.get("citations", []), start=1):
        source: dict[str, Any] = {
            "id": number,
            "file": format_document(citation["title"], citation["language"], citation["version"]),
            "page": citation["page"],
        }
        if citation.get("image_url"):
            source["url"] = base_url + citation["image_url"]
        sources.append(source)
    answer = data["answer"]
    if source_marks:
        answer = with_source_marks(answer, status, [source["id"] for source in sources])
    return {
        "status": status,
        "answer": answer,
        "sources": sources,
        "response_time_ms": round(data["response_time_s"] * 1000),
        "llm_used": data["llm_calls"] > 0,
        "result": data,
    }


def _base_url(request: Request) -> str:
    """This server's address as the client reached it, without a trailing slash."""
    return str(request.base_url).rstrip("/")


def _error(status_code: int, message: str) -> JSONResponse:
    return JSONResponse(status_code=status_code, content={"detail": message})


def _ndjson_line(data: dict[str, Any]) -> bytes:
    """One line of the stream: compact JSON (UTF-8, as JSONResponse renders it) and a newline."""
    try:
        text = json.dumps(data, ensure_ascii=False, allow_nan=False, separators=(",", ":"))
        return (text + "\n").encode("utf-8")
    except UnicodeEncodeError:  # a lone surrogate from a broken escape: keep the line valid JSON
        return (json.dumps(data, ensure_ascii=True, allow_nan=False, separators=(",", ":")) + "\n").encode("utf-8")


def access_credentials() -> tuple[str, str] | None:
    """`(user, password)` for the access gate from the environment, or None when the gate is off."""
    password = os.environ.get(ACCESS_PASSWORD_ENV, "")
    if not password:
        return None
    user = os.environ.get(ACCESS_USER_ENV, "") or DEFAULT_ACCESS_USER
    return user, password


def basic_auth_ok(header: str | None, user: str, password: str) -> bool:
    """Whether an `Authorization` header carries Basic credentials equal to `user` and `password`.

    Both parts are always compared, in constant time, so the reply time does not tell which was wrong.
    """
    if not header:
        return False
    scheme, _, encoded = header.partition(" ")
    if scheme.lower() != "basic" or not encoded:
        return False
    try:
        decoded = base64.b64decode(encoded.strip(), validate=True).decode("utf-8")
    except (binascii.Error, UnicodeDecodeError, ValueError):
        return False
    given_user, colon, given_password = decoded.partition(":")
    if not colon:
        return False
    user_ok = secrets.compare_digest(given_user.encode("utf-8"), user.encode("utf-8"))
    password_ok = secrets.compare_digest(given_password.encode("utf-8"), password.encode("utf-8"))
    return user_ok and password_ok


def create_app(pipeline: Any, settings: Settings) -> FastAPI:
    """The API around one loaded pipeline (anything with `answer(question)` and `index`)."""
    app = FastAPI(title="Product documentation assistant API", docs_url=None, redoc_url=None, openapi_url=None)
    app.add_middleware(
        CORSMiddleware,
        allow_origin_regex=settings.serve.cors_origin_regex,
        allow_methods=["GET", "POST"],
        allow_headers=["Content-Type"],
    )

    credentials = access_credentials()
    if credentials is not None:
        gate_user, gate_password = credentials
        logger.info("access gate on: HTTP Basic authentication on every route except %s", ", ".join(sorted(OPEN_PATHS)))

        # Added before the access log, so it runs inside it: a refused request is logged too (status 401).
        @app.middleware("http")
        async def _access_gate(request: Request, call_next: Any) -> Any:
            if request.url.path in OPEN_PATHS or basic_auth_ok(
                request.headers.get("authorization"), gate_user, gate_password
            ):
                return await call_next(request)
            return Response(
                status_code=401,
                content="Authentication required.",
                media_type="text/plain",
                headers={"WWW-Authenticate": f'Basic realm="{ACCESS_REALM}", charset="UTF-8"'},
            )

    @app.middleware("http")
    async def _access_log(request: Request, call_next: Any) -> Any:
        # Method, path without the query string, status and duration; no query, headers or body.
        started = time.perf_counter()
        status = 500
        try:
            response = await call_next(request)
            status = response.status_code
            return response
        finally:
            logger.info("%s %s %d %.3f s", request.method, request.url.path, status, time.perf_counter() - started)

    @app.exception_handler(RequestValidationError)
    def _invalid_request(request: Request, error: RequestValidationError) -> JSONResponse:
        # FastAPI's default reply echoes the request body; this one does not.
        logger.info("%s %s: 422 invalid request", request.method, request.url.path)
        question_route = request.url.path in ("/ask", STREAM_ROUTE)
        return _error(422, EMPTY_QUESTION_MESSAGE if question_route else "Invalid request.")

    def answer_reply(name: str, produce: Callable[[], Any], base_url: str, started: float) -> tuple[int, dict[str, Any]]:
        """`(200, the UI reply)` or `(error status, {"detail": ...})`, logged; shared by /ask and /ask/stream.

        `produce` runs the pipeline and returns the result. `name` starts each log line.
        """
        try:
            result = produce()
            data = _with_image_urls(result, pipeline.index)
        except EmptyQuestionError:
            logger.info("%s: 422 empty question", name)
            return 422, {"detail": EMPTY_QUESTION_MESSAGE}
        except ServiceError as error:
            logger.warning("%s: 503 service failed at stage %s after %.2f s",
                           name, error.stage, time.perf_counter() - started)  # fmt: skip
            return 503, {"detail": str(error)}
        except PipelineError as error:
            logger.error("%s: 500 %s after %.2f s", name, type(error).__name__, time.perf_counter() - started)
            return 500, {"detail": f"The question could not be answered ({type(error).__name__})."}
        except Exception as error:  # noqa: BLE001 - any failure is a short 500, never page text
            logger.error("%s: 500 %s after %.2f s", name, type(error).__name__, time.perf_counter() - started)
            return 500, {"detail": f"Internal error while answering ({type(error).__name__})."}
        if result.status not in UI_STATUS:
            logger.error("%s: 500 status %s has no UI status after %.2f s",
                         name, result.status, time.perf_counter() - started)  # fmt: skip
            return 500, {"detail": f"The answer status '{result.status}' has no UI status."}
        timings = ", ".join(f"{stage} {seconds:.2f}" for stage, seconds in result.timings.items())
        logger.info(
            "%s: 200 status=%s confidence=%s sources=%d | %s | response %.2f s | request %.2f s",
            name, result.status, result.confidence, len(result.sources), timings, result.response_time_s,
            time.perf_counter() - started,
        )  # fmt: skip
        return 200, _ui_reply(data, base_url, source_marks=settings.serve.append_source_marks)

    @app.post("/ask")
    def ask(request: Request, body: AskRequest | None = None) -> Any:
        started = time.perf_counter()
        question = body.question if body is not None else None
        if question is None or not question.strip():
            logger.info("ask: 422 empty question")
            return _error(422, EMPTY_QUESTION_MESSAGE)
        hint = _language_hint(body.language if body is not None else None, settings)
        status, reply = answer_reply(
            "ask", lambda: pipeline.answer(question, language_hint=hint), _base_url(request), started
        )
        return reply if status == 200 else JSONResponse(status_code=status, content=reply)

    if settings.serve.stream_answers:

        @app.post(STREAM_ROUTE)
        async def ask_stream(request: Request, body: AskRequest | None = None) -> Any:
            started = time.perf_counter()
            question = body.question if body is not None else None
            if question is None or not question.strip():
                logger.info("ask stream: 422 empty question")
                return _error(422, EMPTY_QUESTION_MESSAGE)
            hint = _language_hint(body.language if body is not None else None, settings)
            base_url = _base_url(request)
            loop = asyncio.get_running_loop()
            lines: asyncio.Queue[bytes | None] = asyncio.Queue()  # None ends the stream
            gone = threading.Event()  # the client went away: the worker stops writing

            def put(line: bytes | None) -> None:
                if gone.is_set():
                    return
                try:
                    loop.call_soon_threadsafe(lines.put_nowait, line)
                except RuntimeError:  # the event loop is closed (server shutting down)
                    gone.set()

            def on_event(event: AnswerEvent) -> None:
                put(_ndjson_line(event.as_json()))

            def work() -> None:
                # The stream always ends with one last line, also when writing that line fails
                # (a reply that cannot be written as JSON): a client must never wait for nothing.
                try:
                    status, reply = answer_reply(
                        "ask stream",
                        lambda: pipeline.answer(question, language_hint=hint, on_event=on_event),
                        base_url,
                        started,
                    )
                    if status == 200:
                        last = _ndjson_line({"event": "final", "reply": reply})
                    else:
                        last = _ndjson_line({"event": "error", "status": status, "detail": reply["detail"]})
                except Exception as error:  # noqa: BLE001
                    logger.error("ask stream: 500 %s while writing the last line", type(error).__name__)
                    detail = f"Internal error while answering ({type(error).__name__})."
                    last = _ndjson_line({"event": "error", "status": 500, "detail": detail})
                put(last)
                put(None)

            threading.Thread(target=work, name="ask-stream", daemon=True).start()

            async def body_lines() -> AsyncIterator[bytes]:
                # When the client goes away, Starlette cancels this generator; `finally` then stops
                # the worker's writing, and the worker finishes its question on its own.
                try:
                    while (line := await lines.get()) is not None:
                        yield line
                finally:
                    gone.set()

            return StreamingResponse(body_lines(), media_type=STREAM_MEDIA_TYPE, headers=STREAM_HEADERS)

    else:

        @app.post(STREAM_ROUTE)
        def ask_stream_off() -> Any:
            # Without this, the UI's static files mounted at `/` would answer the POST with 405.
            return _error(404, "Not Found")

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

    index_html = ui_index(settings)

    @app.get("/health")
    def health() -> Any:
        ui = index_html is not None
        try:
            index = pipeline.index
        except Exception as error:  # noqa: BLE001 - report, do not raise
            logger.error("health: 503 %s", type(error).__name__)
            return JSONResponse(
                status_code=503,
                content={"status": "error", "pipeline_loaded": False, "error": type(error).__name__, "ui": ui},
            )
        return {
            "status": "ok", "pipeline_loaded": True, "documents": len(index.docs), "pages": len(index.pages), "ui": ui,
        }  # fmt: skip

    if index_html is not None:

        def ui_page(request: Request) -> Any:
            if UI_API_PARAM not in request.query_params:
                # Same address with this server as the UI's API, every other parameter kept.
                target = request.url.include_query_params(**{UI_API_PARAM: _base_url(request)})
                return RedirectResponse(target, status_code=307)
            return FileResponse(index_html, media_type="text/html")

        app.add_api_route("/", ui_page, methods=["GET"], include_in_schema=False)
        app.add_api_route("/" + UI_INDEX, ui_page, methods=["GET"], include_in_schema=False)
        # Registered last: the API routes above win. StaticFiles refuses paths that leave the folder.
        app.mount("/", StaticFiles(directory=index_html.parent), name="ui")

    return app


__all__ = ["ACCESS_PASSWORD_ENV", "ACCESS_USER_ENV", "STREAM_ROUTE", "access_credentials", "basic_auth_ok", "UI_STATUS", "AskRequest", "create_app", "find_page_image", "image_url", "ui_index", "with_source_marks"]
