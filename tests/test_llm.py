"""Tests for the Apertus client, with a fake SDK object in place of the gateway (no network)."""

from __future__ import annotations

import base64
import threading
import time
from types import SimpleNamespace
from typing import Any, Literal

import httpx2
import openai
import pytest
from pydantic import BaseModel, ConfigDict, Field

from sfs_assistant.config import Settings, load_settings
from sfs_assistant.llm import (
    ApertusClient,
    GatewayError,
    InvalidJSONError,
    extract_json,
    image_part,
    text_part,
)
from tests.conftest import FAKE_KEY

PNG_BYTES = b"\x89PNG\r\n\x1a\n" + b"\x00" * 16


# --------------------------------------------------------------------------- fake SDK


def completion(
    text: str, *, prompt_tokens: int = 10, completion_tokens: int = 5, finish_reason: str = "stop"
) -> SimpleNamespace:
    return SimpleNamespace(
        choices=[SimpleNamespace(message=SimpleNamespace(content=text), finish_reason=finish_reason)],
        usage=SimpleNamespace(prompt_tokens=prompt_tokens, completion_tokens=completion_tokens),
        model="apertus-test",
    )


class FakeRaw:
    def __init__(self, parsed: SimpleNamespace, headers: dict[str, str]) -> None:
        self._parsed = parsed
        self.headers = headers

    def parse(self) -> SimpleNamespace:
        return self._parsed


class FakeSDK:
    """Mimics `client.chat.completions.with_raw_response.create(...)` from the openai SDK."""

    def __init__(self, script: list[Any], headers: dict[str, str] | None = None) -> None:
        self.script = list(script)
        self.headers = headers or {}
        self.calls: list[dict[str, Any]] = []
        self.chat = SimpleNamespace(completions=SimpleNamespace(with_raw_response=SimpleNamespace(create=self.create)))

    def create(self, **kwargs: Any) -> FakeRaw:
        self.calls.append(kwargs)
        item = self.script.pop(0)
        if isinstance(item, Exception):
            raise item
        return FakeRaw(item, self.headers)


def status_error(status: int, *, retry_after: str | None = None, message: str = "error") -> openai.APIStatusError:
    headers = {"retry-after": retry_after} if retry_after else {}
    response = httpx2.Response(status, request=httpx2.Request("POST", "http://gateway.invalid/v1"), headers=headers)
    error_class = {429: openai.RateLimitError, 400: openai.BadRequestError}.get(status, openai.InternalServerError)
    return error_class(message, response=response, body=None)


@pytest.fixture
def settings(fake_env: None) -> Settings:
    return load_settings(load_env_file=False)


def make_client(settings: Settings, script: list[Any], **kwargs: Any) -> tuple[ApertusClient, FakeSDK, list[float]]:
    sdk = FakeSDK(script, **kwargs)
    sleeps: list[float] = []
    return ApertusClient(settings, sdk_client=sdk, sleep=sleeps.append), sdk, sleeps


class Facts(BaseModel):
    status: Literal["answer", "clarify"]
    pages: list[int]


# --------------------------------------------------------------------------- JSON extraction


@pytest.mark.parametrize(
    "text",
    [
        '{"status": "answer", "pages": [2]}',
        '```json\n{"status": "answer", "pages": [2]}\n```',
        'Here is the result: {"status": "answer", "pages": [2]} Hope it helps.',
        'Note {not json} then {"status": "answer", "pages": [2]}',
    ],
)
def test_extract_json_finds_the_object(text: str) -> None:
    assert extract_json(text) == {"status": "answer", "pages": [2]}


def test_extract_json_keeps_braces_inside_strings() -> None:
    assert extract_json('{"answer": "use {M6} } here", "n": 1}') == {"answer": "use {M6} } here", "n": 1}


def test_extract_json_without_object_raises() -> None:
    with pytest.raises(ValueError, match="no JSON object"):
        extract_json("I cannot answer that.")


# --------------------------------------------------------------------------- chat


def test_chat_uses_settings_defaults_and_reports_usage(settings: Settings) -> None:
    client, sdk, _ = make_client(settings, [completion("Bern.", prompt_tokens=12, completion_tokens=3)])
    result = client.chat([{"role": "user", "content": "Capital?"}], max_tokens=50)

    call = sdk.calls[0]
    assert call["model"] == "apertus-test"
    assert call["temperature"] == 0
    assert call["max_tokens"] == 50
    assert call["timeout"] == settings.llm.timeout_s
    assert "response_format" not in call
    assert (result.text, result.prompt_tokens, result.completion_tokens) == ("Bern.", 12, 3)
    assert result.attempts == 1
    assert result.finish_reason == "stop"


def test_chat_overrides_model_temperature_and_timeout(settings: Settings) -> None:
    client, sdk, _ = make_client(settings, [completion("ok")])
    client.chat([{"role": "user", "content": "x"}], max_tokens=5, temperature=0.3, model="apertus-v1-5-8b", timeout_s=9)
    assert (sdk.calls[0]["model"], sdk.calls[0]["temperature"], sdk.calls[0]["timeout"]) == ("apertus-v1-5-8b", 0.3, 9)


def test_rate_limit_headers_are_recorded(settings: Settings) -> None:
    headers = {"X-RateLimit-Remaining-Requests": "99", "content-type": "application/json"}
    client, _, _ = make_client(settings, [completion("ok")], headers=headers)
    result = client.chat([{"role": "user", "content": "x"}], max_tokens=5)
    assert result.rate_limit_headers == {"x-ratelimit-remaining-requests": "99"}


def test_429_is_retried_with_backoff_respecting_retry_after(settings: Settings) -> None:
    client, sdk, sleeps = make_client(settings, [status_error(429, retry_after="3"), completion("ok")])
    result = client.chat([{"role": "user", "content": "x"}], max_tokens=5)

    assert result.text == "ok"
    assert result.attempts == 2
    assert len(sdk.calls) == 2
    assert sleeps == [3.0]


def test_backoff_grows_and_stays_bounded(fake_env: None) -> None:
    settings = load_settings(load_env_file=False).with_overrides(
        "llm.retry_attempts=4,llm.retry_base_delay_s=1,llm.retry_max_delay_s=3"
    )
    script: list[Any] = [status_error(503)] * 4 + [completion("ok")]
    client, _, sleeps = make_client(settings, script)
    assert client.chat([{"role": "user", "content": "x"}], max_tokens=5).attempts == 5

    # Base delays 1, 2, 4 -> capped at 3, 8 -> capped at 3; jitter takes 50 to 100 percent of each.
    for delay, upper in zip(sleeps, [1, 2, 3, 3], strict=True):
        assert upper * 0.5 <= delay <= upper


def test_connection_errors_are_retried(settings: Settings) -> None:
    error = openai.APIConnectionError(request=httpx2.Request("POST", "http://gateway.invalid/v1"))
    client, _, sleeps = make_client(settings, [error, completion("ok")])
    assert client.chat([{"role": "user", "content": "x"}], max_tokens=5).attempts == 2
    assert len(sleeps) == 1


def test_persistent_5xx_raises_gateway_error_after_all_attempts(settings: Settings) -> None:
    attempts = settings.llm.retry_attempts + 1
    client, sdk, sleeps = make_client(settings, [status_error(503)] * attempts)
    with pytest.raises(GatewayError) as info:
        client.chat([{"role": "user", "content": "x"}], max_tokens=5)
    assert info.value.status_code == 503
    assert info.value.attempts == attempts
    assert len(sdk.calls) == attempts
    assert len(sleeps) == attempts - 1


def test_403_is_retried_because_the_gateway_refused_a_valid_key_for_a_while(settings: Settings) -> None:
    client, sdk, sleeps = make_client(settings, [status_error(403, message="invalid API key"), completion("ok")])
    result = client.chat([{"role": "user", "content": "x"}], max_tokens=5)
    assert result.text == "ok" and result.attempts == 2
    assert len(sdk.calls) == 2 and len(sleeps) == 1


def test_persistent_403_raises_gateway_error_after_all_attempts(settings: Settings) -> None:
    attempts = settings.llm.retry_attempts + 1
    client, sdk, _ = make_client(settings, [status_error(403, message="invalid API key")] * attempts)
    with pytest.raises(GatewayError, match="HTTP 403") as info:
        client.chat([{"role": "user", "content": "x"}], max_tokens=5)
    assert info.value.status_code == 403 and info.value.attempts == attempts and len(sdk.calls) == attempts


def test_client_error_is_not_retried(settings: Settings) -> None:
    client, sdk, sleeps = make_client(settings, [status_error(400, message="response_format not supported")])
    with pytest.raises(GatewayError, match="HTTP 400") as info:
        client.chat([{"role": "user", "content": "x"}], max_tokens=5)
    assert info.value.attempts == 1
    assert len(sdk.calls) == 1
    assert sleeps == []


def test_api_key_is_scrubbed_from_gateway_errors(settings: Settings) -> None:
    client, _, _ = make_client(settings, [status_error(400, message=f"bad key {FAKE_KEY}")])
    with pytest.raises(GatewayError) as info:
        client.chat([{"role": "user", "content": "x"}], max_tokens=5)
    assert FAKE_KEY not in str(info.value)
    assert FAKE_KEY not in repr(client)


def test_parallel_calls_are_capped_process_wide(fake_env: None) -> None:
    settings = load_settings(load_env_file=False).with_overrides("llm.max_parallel_calls=2")
    lock = threading.Lock()
    state = {"active": 0, "peak": 0}

    class SlowSDK(FakeSDK):
        def create(self, **kwargs: Any) -> FakeRaw:
            with lock:
                state["active"] += 1
                state["peak"] = max(state["peak"], state["active"])
            time.sleep(0.05)
            with lock:
                state["active"] -= 1
            return FakeRaw(completion("ok"), {})

    # Two clients share the one process-wide limit.
    first = ApertusClient(settings, sdk_client=SlowSDK([]))
    second = ApertusClient(settings, sdk_client=SlowSDK([]))
    threads = [
        threading.Thread(target=client.chat, args=([{"role": "user", "content": "x"}],), kwargs={"max_tokens": 5})
        for client in [first, second] * 4
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert state["peak"] == 2


# --------------------------------------------------------------------------- chat_json


def test_chat_json_schema_mode_sends_schema_and_parses(settings: Settings) -> None:
    client, sdk, _ = make_client(settings, [completion('{"status": "answer", "pages": [2, 3]}')])
    messages = [{"role": "user", "content": "q"}]
    parsed, result = client.chat_json(messages, schema=Facts, max_tokens=100, json_mode="json_schema")

    assert parsed == Facts(status="answer", pages=[2, 3])
    assert result.attempts == 1
    response_format = sdk.calls[0]["response_format"]
    assert response_format["type"] == "json_schema"
    assert response_format["json_schema"]["schema"]["properties"]["status"]["enum"] == ["answer", "clarify"]
    assert sdk.calls[0]["messages"] == messages


def test_chat_json_uses_mode_from_settings(fake_env: None) -> None:
    settings = load_settings(load_env_file=False).with_overrides("llm.json_mode=json_object")
    client, sdk, _ = make_client(settings, [completion('{"status": "clarify", "pages": []}')])
    client.chat_json([{"role": "user", "content": "q"}], schema=Facts, max_tokens=100)
    assert sdk.calls[0]["response_format"] == {"type": "json_object"}


def test_chat_json_prompt_mode_describes_schema_in_system_message(settings: Settings) -> None:
    client, sdk, _ = make_client(settings, [completion('Sure: {"status": "clarify", "pages": []}')])
    messages = [{"role": "system", "content": "Be brief."}, {"role": "user", "content": "q"}]
    parsed, _ = client.chat_json(messages, schema=Facts, max_tokens=100, json_mode="prompt")

    assert parsed.status == "clarify"
    call = sdk.calls[0]
    assert "response_format" not in call
    system = call["messages"][0]["content"]
    assert system.startswith("Be brief.")
    assert "top-level keys are exactly: status, pages" in system
    assert messages[0]["content"] == "Be brief."  # the caller's messages are not mutated


class AliasedFacts(BaseModel):
    model_config = ConfigDict(validate_by_name=True, validate_by_alias=True)

    status: Literal["answer", "clarify"] = Field(alias="1_status")
    pages: list[int] = Field(alias="2_pages")


def test_chat_json_prompt_mode_names_the_aliases_the_reply_must_use(settings: Settings) -> None:
    client, sdk, _ = make_client(settings, [completion('{"1_status": "clarify", "2_pages": [4]}')])
    parsed, _ = client.chat_json([{"role": "user", "content": "q"}], schema=AliasedFacts, max_tokens=100, json_mode="prompt")

    assert (parsed.status, parsed.pages) == ("clarify", [4])
    assert "top-level keys are exactly: 1_status, 2_pages" in sdk.calls[0]["messages"][0]["content"]


def test_chat_json_retries_once_with_the_error_and_sums_usage(settings: Settings) -> None:
    script = [
        completion('{"status": "maybe", "pages": [2]}', prompt_tokens=100, completion_tokens=10),
        completion('{"status": "answer", "pages": [2]}', prompt_tokens=120, completion_tokens=11),
    ]
    client, sdk, _ = make_client(settings, script)
    parsed, result = client.chat_json([{"role": "user", "content": "q"}], schema=Facts, max_tokens=100)

    assert parsed.status == "answer"
    assert result.attempts == 2
    assert (result.prompt_tokens, result.completion_tokens) == (220, 21)
    retry_messages = sdk.calls[1]["messages"]
    assert retry_messages[-2] == {"role": "assistant", "content": '{"status": "maybe", "pages": [2]}'}
    assert "status" in retry_messages[-1]["content"]
    assert "not valid" in retry_messages[-1]["content"]


def test_chat_json_retry_after_cut_off_reply_gets_larger_limit_and_asks_for_brevity(settings: Settings) -> None:
    script = [
        completion('{"status": "answer", "pages": [1, 2', completion_tokens=100, finish_reason="length"),
        completion('{"status": "answer", "pages": [1]}', completion_tokens=20),
    ]
    client, sdk, _ = make_client(settings, script)
    parsed, result = client.chat_json(
        [{"role": "user", "content": "q"}], schema=Facts, max_tokens=100, retry_max_tokens=300, json_mode="json_schema"
    )
    assert parsed.pages == [1] and result.attempts == 2
    assert sdk.calls[0]["max_tokens"] == 100 and sdk.calls[1]["max_tokens"] == 300
    retry_messages = sdk.calls[1]["messages"]
    # The cut-off text is not sent back; the model is told why and asked to be brief.
    assert all(message["role"] != "assistant" for message in retry_messages)
    assert "cut off at the length limit" in retry_messages[-1]["content"]
    assert "brief" in retry_messages[-1]["content"]


def test_chat_json_retry_after_invalid_but_complete_reply_keeps_the_limit(settings: Settings) -> None:
    script = [completion('{"status": "maybe", "pages": [2]}'), completion('{"status": "answer", "pages": [2]}')]
    client, sdk, _ = make_client(settings, script)
    client.chat_json([{"role": "user", "content": "q"}], schema=Facts, max_tokens=100, retry_max_tokens=300)
    assert sdk.calls[1]["max_tokens"] == 100


def test_chat_json_failure_names_truncation(settings: Settings) -> None:
    script = [
        completion('{"status": "answer", "pages": [1', finish_reason="length"),
        completion('{"status": "answer", "pa', finish_reason="length"),
    ]
    client, _, _ = make_client(settings, script)
    with pytest.raises(InvalidJSONError) as info:
        client.chat_json([{"role": "user", "content": "q"}], schema=Facts, max_tokens=100, retry_max_tokens=300)
    assert "cut off at the token limit: first, retry" in str(info.value)


def test_chat_json_raises_typed_error_after_second_failure(settings: Settings) -> None:
    client, sdk, _ = make_client(settings, [completion("no json here"), completion('{"status": 5}')])
    with pytest.raises(InvalidJSONError) as info:
        client.chat_json([{"role": "user", "content": "q"}], schema=Facts, max_tokens=100)

    assert len(sdk.calls) == 2
    assert info.value.raw_text == '{"status": 5}'
    assert info.value.result.attempts == 2


def test_chat_json_attempts_include_transport_retries(settings: Settings) -> None:
    script = [status_error(429), completion('{"status": "answer", "pages": [1]}')]
    client, _, _ = make_client(settings, script)
    _, result = client.chat_json([{"role": "user", "content": "q"}], schema=Facts, max_tokens=100)
    assert result.attempts == 2


# --------------------------------------------------------------------------- streamed calls


def chunks(text: str, *, size: int = 3, finish_reason: str = "stop", prompt_tokens: int = 10,
           completion_tokens: int = 5, usage: bool = True) -> list[Any]:  # fmt: skip
    """The chunks of a streamed reply as the gateway sends them: content pieces, the finish reason in
    the last content chunk, then a usage chunk with no choices."""
    pieces = [text[i : i + size] for i in range(0, len(text), size)] or [""]
    items: list[Any] = []
    for number, piece in enumerate(pieces):
        last = number == len(pieces) - 1
        choice = SimpleNamespace(delta=SimpleNamespace(content=piece, role=None), finish_reason=finish_reason if last else None)
        items.append(SimpleNamespace(choices=[choice], usage=None, model="apertus-test"))
    if usage:
        items.append(SimpleNamespace(choices=[], model="apertus-test",
                                     usage=SimpleNamespace(prompt_tokens=prompt_tokens, completion_tokens=completion_tokens)))  # fmt: skip
    return items


class FakeStream:
    """Mimics openai's `Stream`: iterates chunks; an exception among them is raised mid-stream."""

    def __init__(self, items: list[Any]) -> None:
        self.items = items
        self.closed = False

    def __iter__(self) -> Any:
        for item in self.items:
            if isinstance(item, Exception):
                raise item
            yield item

    def close(self) -> None:
        self.closed = True


class FakeStreamSDK(FakeSDK):
    """`with_raw_response.create(stream=True)` returns a raw response whose `parse()` is a FakeStream."""

    def __init__(self, script: list[Any], headers: dict[str, str] | None = None) -> None:
        super().__init__(script, headers)
        self.streams: list[FakeStream] = []

    def create(self, **kwargs: Any) -> Any:
        self.calls.append(kwargs)
        item = self.script.pop(0)
        if isinstance(item, Exception):
            raise item
        if not kwargs.get("stream"):
            return FakeRaw(item, self.headers)
        stream = FakeStream(item)
        self.streams.append(stream)
        return SimpleNamespace(headers=self.headers, parse=lambda: stream)


def stream_client(settings: Settings, script: list[Any], **kwargs: Any) -> tuple[ApertusClient, FakeStreamSDK, list[float]]:
    sdk = FakeStreamSDK(script, **kwargs)
    sleeps: list[float] = []
    return ApertusClient(settings, sdk_client=sdk, sleep=sleeps.append), sdk, sleeps


def connection_error() -> openai.APIConnectionError:
    return openai.APIConnectionError(request=httpx2.Request("POST", "http://gateway.invalid/v1"))


FACTS_JSON = '{"status": "answer", "pages": [2, 3]}'


def test_chat_json_streams_pieces_and_reads_usage_from_the_last_chunk(settings: Settings) -> None:
    headers = {"X-RateLimit-Remaining-Requests": "7"}
    client, sdk, _ = stream_client(settings, [chunks(FACTS_JSON, prompt_tokens=40, completion_tokens=12)], headers=headers)
    seen: list[str | None] = []
    parsed, result = client.chat_json([{"role": "user", "content": "q"}], schema=Facts, max_tokens=100,
                                      json_mode="json_schema", on_text=seen.append)  # fmt: skip
    assert parsed == Facts(status="answer", pages=[2, 3])
    assert seen == [FACTS_JSON[i : i + 3] for i in range(0, len(FACTS_JSON), 3)]
    assert (result.text, result.prompt_tokens, result.completion_tokens) == (FACTS_JSON, 40, 12)
    assert (result.finish_reason, result.attempts, result.model) == ("stop", 1, "apertus-test")
    assert result.rate_limit_headers == {"x-ratelimit-remaining-requests": "7"}
    call = sdk.calls[0]
    assert call["stream"] is True and call["stream_options"] == {"include_usage": True}
    assert call["response_format"]["type"] == "json_schema" and call["max_tokens"] == 100
    assert sdk.streams[0].closed


def test_stream_without_usage_chunk_has_no_token_counts(settings: Settings) -> None:
    client, _, _ = stream_client(settings, [chunks(FACTS_JSON, usage=False)])
    _, result = client.chat_json([{"role": "user", "content": "q"}], schema=Facts, max_tokens=100, on_text=lambda _: None)
    assert (result.prompt_tokens, result.completion_tokens) == (None, None)


def test_stream_failure_before_any_text_is_retried_without_reset(settings: Settings) -> None:
    client, sdk, sleeps = stream_client(settings, [status_error(503), [connection_error()], chunks(FACTS_JSON)])
    seen: list[str | None] = []
    parsed, result = client.chat_json([{"role": "user", "content": "q"}], schema=Facts, max_tokens=100, on_text=seen.append)
    assert parsed.pages == [2, 3] and result.attempts == 3 and len(sleeps) == 2
    assert None not in seen and "".join(seen) == FACTS_JSON  # type: ignore[arg-type]
    assert sdk.streams[0].closed


def test_stream_failure_after_text_resets_then_retries(settings: Settings) -> None:
    broken = [*chunks('{"status": "ans', usage=False), connection_error()]
    broken[-2].choices[0].finish_reason = None  # the stream breaks before it finishes
    client, sdk, sleeps = stream_client(settings, [broken, chunks(FACTS_JSON)])
    seen: list[str | None] = []
    parsed, result = client.chat_json([{"role": "user", "content": "q"}], schema=Facts, max_tokens=100, on_text=seen.append)
    assert parsed.pages == [2, 3] and result.attempts == 2 and len(sleeps) == 1
    reset = seen.index(None)
    assert "".join(seen[:reset]) == '{"status": "ans'  # type: ignore[arg-type]
    assert "".join(seen[reset + 1 :]) == FACTS_JSON == result.text  # type: ignore[arg-type]
    assert seen.count(None) == 1 and all(stream.closed for stream in sdk.streams)


def test_stream_refused_mid_stream_is_a_gateway_error_without_the_key(settings: Settings) -> None:
    error = openai.APIError(f"stream broke {FAKE_KEY}", request=httpx2.Request("POST", "http://gateway.invalid/v1"), body=None)
    client, sdk, sleeps = stream_client(settings, [[*chunks('{"st', usage=False), error]])
    with pytest.raises(GatewayError) as info:
        client.chat_json([{"role": "user", "content": "q"}], schema=Facts, max_tokens=100, on_text=lambda _: None)
    assert FAKE_KEY not in str(info.value) and info.value.attempts == 1 and sleeps == []
    assert sdk.streams[0].closed


def test_stream_persistent_failure_raises_after_all_attempts(settings: Settings) -> None:
    attempts = settings.llm.retry_attempts + 1
    client, sdk, _ = stream_client(settings, [[*chunks('{"', usage=False), connection_error()]] * attempts)
    seen: list[str | None] = []
    with pytest.raises(GatewayError, match=f"after {attempts} attempts"):
        client.chat_json([{"role": "user", "content": "q"}], schema=Facts, max_tokens=100, on_text=seen.append)
    assert seen.count(None) == attempts - 1 and len(sdk.calls) == attempts


def test_stream_cut_off_resets_and_retries_with_the_larger_limit(settings: Settings) -> None:
    cut = '{"status": "answer", "pages": [1, 2'
    client, sdk, _ = stream_client(settings, [chunks(cut, finish_reason="length", completion_tokens=100),
                                              chunks('{"status": "answer", "pages": [1]}', completion_tokens=20)])  # fmt: skip
    seen: list[str | None] = []
    parsed, result = client.chat_json([{"role": "user", "content": "q"}], schema=Facts, max_tokens=100,
                                      retry_max_tokens=300, json_mode="json_schema", on_text=seen.append)  # fmt: skip
    assert parsed.pages == [1] and result.attempts == 2 and result.completion_tokens == 120
    assert sdk.calls[0]["max_tokens"] == 100 and sdk.calls[1]["max_tokens"] == 300
    assert "cut off at the length limit" in sdk.calls[1]["messages"][-1]["content"]
    reset = seen.index(None)
    assert "".join(seen[:reset]) == cut and seen.count(None) == 1  # type: ignore[arg-type]


def test_stream_invalid_json_resets_and_retries_with_the_correction(settings: Settings) -> None:
    bad = '{"status": "maybe", "pages": [2]}'
    client, sdk, _ = stream_client(settings, [chunks(bad), chunks(FACTS_JSON)])
    seen: list[str | None] = []
    parsed, _ = client.chat_json([{"role": "user", "content": "q"}], schema=Facts, max_tokens=100, on_text=seen.append)
    assert parsed.pages == [2, 3]
    assert sdk.calls[1]["messages"][-2] == {"role": "assistant", "content": bad}
    assert "not valid" in sdk.calls[1]["messages"][-1]["content"]
    assert seen.count(None) == 1 and "".join(seen[seen.index(None) + 1 :]) == FACTS_JSON  # type: ignore[arg-type]


def test_stream_second_failure_raises_typed_error(settings: Settings) -> None:
    client, _, _ = stream_client(settings, [chunks("no json"), chunks('{"status": 5}')])
    with pytest.raises(InvalidJSONError) as info:
        client.chat_json([{"role": "user", "content": "q"}], schema=Facts, max_tokens=100, on_text=lambda _: None)
    assert info.value.raw_text == '{"status": 5}' and info.value.result.attempts == 2


def test_without_callback_the_call_is_not_streamed(settings: Settings) -> None:
    client, sdk, _ = stream_client(settings, [completion(FACTS_JSON)])
    parsed, result = client.chat_json([{"role": "user", "content": "q"}], schema=Facts, max_tokens=100)
    assert parsed.pages == [2, 3] and result.prompt_tokens == 10
    assert "stream" not in sdk.calls[0] and "stream_options" not in sdk.calls[0] and sdk.streams == []


def test_stream_holds_the_parallel_limit_for_the_whole_stream(fake_env: None) -> None:
    settings = load_settings(load_env_file=False).with_overrides("llm.max_parallel_calls=1")
    lock = threading.Lock()
    state = {"active": 0, "peak": 0}

    class SlowStream(FakeStream):
        def __iter__(self) -> Any:
            with lock:
                state["active"] += 1
                state["peak"] = max(state["peak"], state["active"])
            for item in chunks(FACTS_JSON):
                time.sleep(0.005)
                yield item
            with lock:
                state["active"] -= 1

    class SlowSDK(FakeStreamSDK):
        def create(self, **kwargs: Any) -> Any:
            return SimpleNamespace(headers={}, parse=lambda: SlowStream([]))

    clients = [ApertusClient(settings, sdk_client=SlowSDK([])) for _ in range(2)]
    threads = [
        threading.Thread(target=client.chat_json, args=([{"role": "user", "content": "q"}],),
                         kwargs={"schema": Facts, "max_tokens": 5, "on_text": lambda _: None})  # fmt: skip
        for client in clients * 2
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert state["peak"] == 1


# --------------------------------------------------------------------------- message parts


def test_image_part_from_bytes_sniffs_png() -> None:
    part = image_part(PNG_BYTES)
    url = part["image_url"]["url"]
    assert part["type"] == "image_url"
    assert url.startswith("data:image/png;base64,")
    assert base64.b64decode(url.split(",", 1)[1]) == PNG_BYTES


def test_image_part_from_file(tmp_path: Any) -> None:
    path = tmp_path / "page.jpg"
    path.write_bytes(b"\xff\xd8\xff\xe0" + b"\x00" * 8)
    assert image_part(path)["image_url"]["url"].startswith("data:image/jpeg;base64,")


def test_image_part_passes_urls_through() -> None:
    assert image_part("https://example.invalid/a.png")["image_url"]["url"] == "https://example.invalid/a.png"


def test_image_part_unknown_bytes_need_mime() -> None:
    with pytest.raises(ValueError, match="mime"):
        image_part(b"not an image")
    assert image_part(b"raw", mime="image/webp")["image_url"]["url"].startswith("data:image/webp;base64,")


def test_text_part() -> None:
    assert text_part("hello") == {"type": "text", "text": "hello"}
