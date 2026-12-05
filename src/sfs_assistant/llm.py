"""Apertus client: the one way every stage talks to the OpenAI-compatible Apertus gateway.

Used for answering, document labelling, reading image pages and judging. The client is thread-safe,
retries transient gateway failures with bounded exponential backoff, caps parallel calls across the
whole process, and turns JSON output into validated pydantic objects (PRD 9.4).

Prompts and responses contain SFS text, so they are never logged. Only the model id, token counts,
latency and attempt count are logged, at DEBUG level.
"""

from __future__ import annotations

import base64
import dataclasses
import json
import logging
import mimetypes
import random
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any, TypeVar

import openai
from openai._constants import DEFAULT_CONNECTION_LIMITS as SDK_CONNECTION_LIMITS
from pydantic import BaseModel, ValidationError

from sfs_assistant.config import ConfigError, JsonMode, Settings, load_settings

logger = logging.getLogger(__name__)

SchemaT = TypeVar("SchemaT", bound=BaseModel)

# Receives the reply text of a streamed call piece by piece; `None` means the text so far is void,
# because the call is made again (a transient failure, or a retry of `chat_json`).
StreamCallback = Callable[[str | None], None]

# Response headers worth recording: they tell us how close we are to the gateway's limits.
_RATE_LIMIT_HEADER_MARKERS = ("ratelimit", "rate-limit", "retry-after")
# `open_connection` only opens a connection; a gateway that does not list its models within this
# time is not worth waiting for at start-up.
_OPEN_CONNECTION_TIMEOUT_S = 10.0


class LLMError(Exception):
    """Base class for Apertus client errors."""


class GatewayError(LLMError):
    """The gateway refused the call, or a transient failure persisted after all retries."""

    def __init__(self, message: str, *, status_code: int | None, attempts: int) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.attempts = attempts


class InvalidJSONError(LLMError):
    """The model's output did not validate against the schema, even after one corrective retry."""

    def __init__(self, message: str, *, raw_text: str, result: LLMResult) -> None:
        super().__init__(message)
        self.raw_text = raw_text
        self.result = result


class LLMResult(BaseModel):
    text: str
    latency_s: float
    prompt_tokens: int | None
    completion_tokens: int | None
    model: str
    attempts: int
    finish_reason: str | None
    rate_limit_headers: dict[str, str] = {}


# --------------------------------------------------------------------------- message parts


def text_part(text: str) -> dict[str, Any]:
    """Content part with plain text, for multi-part (vision) messages."""
    return {"type": "text", "text": text}


def _sniff_image_mime(data: bytes) -> str | None:
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if data.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if data.startswith((b"GIF87a", b"GIF89a")):
        return "image/gif"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    return None


def image_part(image: bytes | str | Path, *, mime: str | None = None) -> dict[str, Any]:
    """Content part with an image, for a vision message.

    `image` may be raw bytes, a file path, or a string that is already a `data:` or `http(s)` URL.
    Bytes and files are sent inline as a base64 data URL.
    """
    if isinstance(image, str) and image.startswith(("data:", "http://", "https://")):
        return {"type": "image_url", "image_url": {"url": image}}
    if isinstance(image, (str, Path)):
        path = Path(image)
        data = path.read_bytes()
        mime = mime or _sniff_image_mime(data) or mimetypes.guess_type(path.name)[0]
    else:
        data = image
        mime = mime or _sniff_image_mime(data)
    if not mime:
        raise ValueError("Cannot tell the image type. Pass mime=, for example 'image/png'.")
    encoded = base64.b64encode(data).decode("ascii")
    return {"type": "image_url", "image_url": {"url": f"data:{mime};base64,{encoded}"}}


# --------------------------------------------------------------------------- JSON helpers


def extract_json(text: str) -> Any:
    """Return the first JSON object in a model reply.

    Accepts a bare object, an object inside a Markdown code fence, or an object surrounded by prose.
    Raises ValueError if no JSON object can be decoded.
    """
    stripped = text.strip()
    try:
        return json.loads(stripped)
    except json.JSONDecodeError:
        pass
    decoder = json.JSONDecoder()
    start = stripped.find("{")
    while start != -1:
        try:
            value, _ = decoder.raw_decode(stripped, start)
        except json.JSONDecodeError:
            start = stripped.find("{", start + 1)
            continue
        if isinstance(value, dict):
            return value
        start = stripped.find("{", start + 1)
    raise ValueError("no JSON object found in the reply")


def _parse_into(schema: type[SchemaT], text: str) -> SchemaT:
    """Extract and validate. Raises ValueError with a short, model-readable reason on failure."""
    data = extract_json(text)
    try:
        return schema.model_validate(data)
    except ValidationError as error:
        problems = "; ".join(
            f"{'.'.join(str(p) for p in item['loc']) or '(root)'}: {item['msg']}" for item in error.errors()
        )
        raise ValueError(f"the JSON does not match the schema: {problems}") from None


def _without_titles(node: Any) -> Any:
    """JSON schema without pydantic's `title` entries, which models tend to copy into the reply."""
    if isinstance(node, dict):
        return {key: _without_titles(value) for key, value in node.items() if key != "title"}
    if isinstance(node, list):
        return [_without_titles(item) for item in node]
    return node


def _schema_instruction(schema: type[BaseModel]) -> str:
    # Measured on 4 December 2026: with only "match this schema", Apertus echoed the schema itself or
    # wrapped the object in the schema's name. Naming the top-level keys prevents both.
    # The keys come from the JSON schema, not from the Python field names, so a model with field
    # aliases is described by the names the reply must use.
    keys = ", ".join(schema.model_json_schema().get("properties", {}))
    return (
        "Reply with one JSON object only, with no other text and no code fence. "
        f"Its top-level keys are exactly: {keys}. "
        "The JSON schema below describes that object. Do not repeat the schema and do not wrap the object "
        "in another key.\n" + json.dumps(_without_titles(schema.model_json_schema()), ensure_ascii=False)
    )


def _with_instruction(messages: list[dict[str, Any]], instruction: str) -> list[dict[str, Any]]:
    """Copy of the messages with the instruction added to the system message (created if absent)."""
    result = [dict(message) for message in messages]
    if result and result[0].get("role") == "system" and isinstance(result[0].get("content"), str):
        result[0]["content"] = f"{result[0]['content']}\n\n{instruction}"
    else:
        result.insert(0, {"role": "system", "content": instruction})
    return result


def _response_format(mode: JsonMode, schema: type[BaseModel]) -> dict[str, Any] | None:
    if mode == "json_schema":
        return {"type": "json_schema", "json_schema": {"name": schema.__name__, "schema": schema.model_json_schema()}}
    if mode == "json_object":
        return {"type": "json_object"}
    return None


# --------------------------------------------------------------------------- parallel limit


class _ParallelGate:
    """Process-wide cap on concurrent gateway calls, shared by every client.

    The limit is resizable: each new client sets it from its settings, which in one process are the
    same, so labelling and vision thread pools cannot flood the gateway between them.
    """

    def __init__(self) -> None:
        self._condition = threading.Condition()
        self._limit = 1
        self._active = 0

    def set_limit(self, limit: int) -> None:
        with self._condition:
            self._limit = max(1, limit)
            self._condition.notify_all()

    def __enter__(self) -> None:
        with self._condition:
            self._condition.wait_for(lambda: self._active < self._limit)
            self._active += 1

    def __exit__(self, *exc: object) -> None:
        with self._condition:
            self._active -= 1
            self._condition.notify()


_GATE = _ParallelGate()


# --------------------------------------------------------------------------- client


def _is_retryable(error: Exception) -> bool:
    if isinstance(error, openai.APIConnectionError):  # includes APITimeoutError
        return True
    if isinstance(error, openai.APIStatusError):
        # 403 is retried too: on 5 Dec 2026 the event's gateway answered "403 - invalid API key" for
        # about two minutes with a key that worked before, during (other calls passed) and after.
        # With a key that is really wrong this costs the backoff delays before the same error.
        return error.status_code in (403, 429) or error.status_code >= 500
    return False


def _retry_after_s(error: Exception) -> float | None:
    response = getattr(error, "response", None)
    value = response.headers.get("retry-after") if response is not None else None
    try:
        return float(value) if value is not None else None
    except ValueError:
        return None


def _rate_limit_headers(headers: Any) -> dict[str, str]:
    if headers is None:
        return {}
    return {
        name.lower(): value
        for name, value in headers.items()
        if any(marker in name.lower() for marker in _RATE_LIMIT_HEADER_MARKERS)
    }


def sdk_http_client(*, base_url: str, timeout_s: float, keepalive_s: float) -> Any:
    """The HTTP client the SDK would build itself, except for the idle time of pooled connections.

    Without `http_client`, `openai.OpenAI` builds `DefaultHttpxClient(base_url=..., timeout=...)`, which
    sets the SDK's connection limits and follows redirects; this is the same call with only
    `keepalive_expiry` changed. The SDK still sends its timeout with every request. An idle
    connection the gateway has already closed is noticed before reuse and replaced; one closed while
    a request is on the way raises `openai.APIConnectionError`, which `_is_retryable` retries.
    """
    limits = dataclasses.replace(SDK_CONNECTION_LIMITS, keepalive_expiry=keepalive_s)
    return openai.DefaultHttpxClient(base_url=base_url, timeout=timeout_s, limits=limits)


class ApertusClient:
    """Thread-safe client for the Apertus gateway.

    `sdk_client` and `sleep` exist so tests can inject a fake transport and skip real waiting.
    """

    def __init__(
        self,
        settings: Settings | None = None,
        *,
        sdk_client: Any | None = None,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self.settings = settings if settings is not None else load_settings()
        self._sleep = sleep
        self._default_model = self.settings.answer_model()
        if sdk_client is None:
            # The SDK's own retries are off: ours are bounded, logged and counted in `attempts`.
            base_url = self.settings.env.require("LLM_BASE_URL")
            timeout_s = self.settings.llm.timeout_s
            sdk_client = openai.OpenAI(
                base_url=base_url,
                api_key=self.settings.env.require("LLM_API_KEY"),
                timeout=timeout_s,
                max_retries=0,
                http_client=sdk_http_client(
                    base_url=base_url, timeout_s=timeout_s, keepalive_s=self.settings.llm.keepalive_s
                ),
            )
        self._sdk = sdk_client
        _GATE.set_limit(self.settings.llm.max_parallel_calls)

    def __repr__(self) -> str:
        return f"ApertusClient(model={self._default_model!r})"

    def open_connection(self) -> None:
        """Open a pooled connection to the gateway with `GET /models`; no model is called.

        One attempt, no retry, at most `_OPEN_CONNECTION_TIMEOUT_S`. Raises the SDK's error on failure.
        """
        self._sdk.models.list(timeout=min(self.settings.llm.timeout_s, _OPEN_CONNECTION_TIMEOUT_S))

    # ---- plain chat

    def chat(
        self,
        messages: list[dict[str, Any]],
        *,
        max_tokens: int,
        temperature: float | None = None,
        model: str | None = None,
        timeout_s: float | None = None,
    ) -> LLMResult:
        """One chat completion, with retries on transient failures."""
        return self._complete(
            messages, max_tokens=max_tokens, temperature=temperature, model=model, timeout_s=timeout_s
        )

    def _complete(
        self,
        messages: list[dict[str, Any]],
        *,
        max_tokens: int,
        temperature: float | None,
        model: str | None,
        timeout_s: float | None,
        response_format: dict[str, Any] | None = None,
    ) -> LLMResult:
        llm = self.settings.llm
        model_id = model or self._default_model
        request: dict[str, Any] = {
            "model": model_id,
            "messages": messages,
            "max_tokens": max_tokens,
            "temperature": llm.temperature if temperature is None else temperature,
            "timeout": llm.timeout_s if timeout_s is None else timeout_s,
        }
        if response_format is not None:
            request["response_format"] = response_format

        started = time.perf_counter()
        max_attempts = llm.retry_attempts + 1
        attempt = 0
        while True:
            attempt += 1
            try:
                with _GATE:
                    raw = self._sdk.chat.completions.with_raw_response.create(**request)
                completion = raw.parse()
            except openai.OpenAIError as error:
                status = getattr(error, "status_code", None)
                if not _is_retryable(error):
                    raise GatewayError(
                        f"Gateway refused the call (HTTP {status}): {self._scrub(str(error))}",
                        status_code=status,
                        attempts=attempt,
                    ) from None
                if attempt == max_attempts:
                    raise GatewayError(
                        f"Gateway call failed after {attempt} attempts: {type(error).__name__} (HTTP {status})",
                        status_code=status,
                        attempts=attempt,
                    ) from None
                delay = min(llm.retry_max_delay_s, llm.retry_base_delay_s * 2 ** (attempt - 1))
                delay *= random.uniform(0.5, 1.0)  # jitter, so parallel workers do not retry in lockstep
                retry_after = _retry_after_s(error)
                if retry_after is not None:
                    delay = min(llm.retry_max_delay_s, max(delay, retry_after))
                logger.debug("gateway %s on attempt %d, retrying in %.1fs", status or type(error).__name__, attempt, delay)
                self._sleep(delay)
                continue

            choice = completion.choices[0] if completion.choices else None
            usage = getattr(completion, "usage", None)
            result = LLMResult(
                text=(choice.message.content or "") if choice is not None else "",
                latency_s=time.perf_counter() - started,
                prompt_tokens=getattr(usage, "prompt_tokens", None),
                completion_tokens=getattr(usage, "completion_tokens", None),
                model=getattr(completion, "model", None) or model_id,
                attempts=attempt,
                finish_reason=choice.finish_reason if choice is not None else None,
                rate_limit_headers=_rate_limit_headers(getattr(raw, "headers", None)),
            )
            logger.debug(
                "llm call model=%s prompt_tokens=%s completion_tokens=%s latency=%.2fs attempts=%d",
                result.model,
                result.prompt_tokens,
                result.completion_tokens,
                result.latency_s,
                result.attempts,
            )
            return result

    def _complete_stream(
        self,
        messages: list[dict[str, Any]],
        *,
        max_tokens: int,
        temperature: float | None,
        model: str | None,
        timeout_s: float | None,
        on_text: StreamCallback,
        response_format: dict[str, Any] | None = None,
    ) -> LLMResult:
        """`_complete`, streamed: each piece of the reply text goes to `on_text` as it arrives.

        The same retries, parallel limit (held for the whole stream), errors and scrubbing as
        `_complete`, and the same `LLMResult`; token counts come from the usage chunk at the end
        (`stream_options.include_usage`). When a failure comes after text was handed out and the
        call is retried, `on_text(None)` says first that the text so far is void.
        """
        llm = self.settings.llm
        model_id = model or self._default_model
        request: dict[str, Any] = {
            "model": model_id,
            "messages": messages,
            "max_tokens": max_tokens,
            "temperature": llm.temperature if temperature is None else temperature,
            "timeout": llm.timeout_s if timeout_s is None else timeout_s,
            "stream": True,
            "stream_options": {"include_usage": True},
        }
        if response_format is not None:
            request["response_format"] = response_format

        started = time.perf_counter()
        max_attempts = llm.retry_attempts + 1
        attempt = 0
        while True:
            attempt += 1
            pieces: list[str] = []
            try:
                with _GATE:
                    raw = self._sdk.chat.completions.with_raw_response.create(**request)
                    stream = raw.parse()
                    try:
                        reply_model, usage, finish_reason = self._read_stream(stream, pieces, on_text)
                    finally:
                        stream.close()
            except openai.OpenAIError as error:
                status = getattr(error, "status_code", None)
                if not _is_retryable(error):
                    raise GatewayError(
                        f"Gateway refused the call (HTTP {status}): {self._scrub(str(error))}",
                        status_code=status,
                        attempts=attempt,
                    ) from None
                if attempt == max_attempts:
                    raise GatewayError(
                        f"Gateway call failed after {attempt} attempts: {type(error).__name__} (HTTP {status})",
                        status_code=status,
                        attempts=attempt,
                    ) from None
                if pieces:
                    on_text(None)  # the text handed out so far belongs to the failed attempt
                delay = min(llm.retry_max_delay_s, llm.retry_base_delay_s * 2 ** (attempt - 1))
                delay *= random.uniform(0.5, 1.0)
                retry_after = _retry_after_s(error)
                if retry_after is not None:
                    delay = min(llm.retry_max_delay_s, max(delay, retry_after))
                logger.debug("gateway %s on attempt %d, retrying in %.1fs", status or type(error).__name__, attempt, delay)
                self._sleep(delay)
                continue

            result = LLMResult(
                text="".join(pieces),
                latency_s=time.perf_counter() - started,
                prompt_tokens=getattr(usage, "prompt_tokens", None),
                completion_tokens=getattr(usage, "completion_tokens", None),
                model=reply_model or model_id,
                attempts=attempt,
                finish_reason=finish_reason,
                rate_limit_headers=_rate_limit_headers(getattr(raw, "headers", None)),
            )
            logger.debug(
                "llm stream model=%s prompt_tokens=%s completion_tokens=%s latency=%.2fs attempts=%d",
                result.model,
                result.prompt_tokens,
                result.completion_tokens,
                result.latency_s,
                result.attempts,
            )
            return result

    @staticmethod
    def _read_stream(stream: Any, pieces: list[str], on_text: StreamCallback) -> tuple[str | None, Any, str | None]:
        """Read every chunk: collect and hand out the content; return the model, usage and finish reason."""
        reply_model: str | None = None
        usage: Any = None
        finish_reason: str | None = None
        for chunk in stream:
            reply_model = getattr(chunk, "model", None) or reply_model
            usage = getattr(chunk, "usage", None) or usage
            choices = getattr(chunk, "choices", None) or []
            if not choices:
                continue  # the usage chunk at the end has no choices
            choice = choices[0]
            delta = getattr(choice, "delta", None)
            content = getattr(delta, "content", None) if delta is not None else None
            if content:
                pieces.append(content)
                on_text(content)
            if getattr(choice, "finish_reason", None):
                finish_reason = choice.finish_reason
        return reply_model, usage, finish_reason

    def _scrub(self, message: str) -> str:
        """Remove the API key from a gateway error message, in case the gateway echoes it."""
        key = self.settings.env.llm_api_key
        secret = key.get_secret_value() if key is not None else ""
        return message.replace(secret, "[redacted]") if secret else message

    # ---- JSON chat

    def chat_json(
        self,
        messages: list[dict[str, Any]],
        *,
        schema: type[SchemaT],
        max_tokens: int,
        temperature: float | None = None,
        model: str | None = None,
        timeout_s: float | None = None,
        json_mode: JsonMode | None = None,
        retry_max_tokens: int | None = None,
        on_text: StreamCallback | None = None,
    ) -> tuple[SchemaT, LLMResult]:
        """Chat call whose reply is validated against `schema` (PRD 9.4).

        The mode comes from `settings.llm.json_mode` unless `json_mode` is given. In `json_schema`
        mode the gateway enforces the schema; in `json_object` and `prompt` modes the schema is
        described in the system message. On a validation failure the call is retried exactly once,
        telling the model what was wrong. The returned LLMResult covers both attempts.

        A reply cut off at the token limit cannot be valid JSON, and a retry with the same limit is cut
        off again. So when the first reply stopped at the limit (`finish_reason` "length"), the retry
        uses `retry_max_tokens` (when given and larger) and asks for a briefer reply, and a second
        failure names the truncation.

        With `on_text`, each call is streamed (`_complete_stream`) and the reply text goes to
        `on_text` piece by piece; before the retry call, `on_text(None)` says the text so far is
        void. Without it, the calls are plain completions.
        """
        mode: JsonMode = json_mode or self.settings.llm.json_mode
        response_format = _response_format(mode, schema)
        conversation = messages if mode == "json_schema" else _with_instruction(messages, _schema_instruction(schema))

        def complete(call_messages: list[dict[str, Any]], call_max_tokens: int) -> LLMResult:
            if on_text is None:
                return self._complete(
                    call_messages,
                    max_tokens=call_max_tokens,
                    temperature=temperature,
                    model=model,
                    timeout_s=timeout_s,
                    response_format=response_format,
                )
            return self._complete_stream(
                call_messages,
                max_tokens=call_max_tokens,
                temperature=temperature,
                model=model,
                timeout_s=timeout_s,
                on_text=on_text,
                response_format=response_format,
            )

        first = complete(conversation, max_tokens)
        try:
            return _parse_into(schema, first.text), first
        except ValueError as error:
            reason = str(error)

        truncated = _cut_off(first)
        if truncated:
            logger.debug("JSON reply cut off at %d tokens; retrying with a larger limit", max_tokens)
            correction = [
                *conversation,
                {
                    "role": "user",
                    "content": "Your previous reply was cut off at the length limit before the JSON object was complete. "
                    "Reply again with only the JSON object, and keep every field brief.",
                },
            ]
            retry_tokens = max(max_tokens, retry_max_tokens or max_tokens)
        else:
            correction = [
                *conversation,
                {"role": "assistant", "content": first.text},
                {
                    "role": "user",
                    "content": f"Your reply was not valid: {reason}. Reply again with only the corrected JSON object.",
                },
            ]
            retry_tokens = max_tokens
        if on_text is not None:
            on_text(None)  # the first reply is void; the retry's text follows
        second = complete(correction, retry_tokens)
        combined = _combine(first, second)
        try:
            return _parse_into(schema, second.text), combined
        except ValueError as error:
            cut = [label for label, result in (("first", first), ("retry", second)) if _cut_off(result)]
            note = f" (reply cut off at the token limit: {', '.join(cut)})" if cut else ""
            raise InvalidJSONError(
                f"Model output failed schema {schema.__name__} twice{note}: {error}", raw_text=second.text, result=combined
            ) from None


def _cut_off(result: LLMResult) -> bool:
    """The reply stopped because it reached max_tokens."""
    return result.finish_reason == "length"


def _add(a: int | None, b: int | None) -> int | None:
    return None if a is None and b is None else (a or 0) + (b or 0)


def _combine(first: LLMResult, second: LLMResult) -> LLMResult:
    """Result of the second attempt, with latency, tokens and attempts summed over both calls."""
    return second.model_copy(
        update={
            "latency_s": first.latency_s + second.latency_s,
            "prompt_tokens": _add(first.prompt_tokens, second.prompt_tokens),
            "completion_tokens": _add(first.completion_tokens, second.completion_tokens),
            "attempts": first.attempts + second.attempts,
        }
    )


__all__ = [
    "ApertusClient",
    "ConfigError",
    "GatewayError",
    "InvalidJSONError",
    "LLMError",
    "LLMResult",
    "StreamCallback",
    "extract_json",
    "image_part",
    "text_part",
]
