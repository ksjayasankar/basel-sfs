"""Idle time of pooled connections (`llm.keepalive_s`, `model_server.keepalive_s`); no network."""

from __future__ import annotations

import logging
from typing import Any

import httpx
import httpx2
import openai
import pytest
from openai._constants import DEFAULT_CONNECTION_LIMITS

from sfs_assistant import llm as llm_module
from sfs_assistant import model_client as model_client_module
from sfs_assistant.config import (
    DEFAULT_KEEPALIVE_S,
    DEFAULT_LLM_KEEPALIVE_S,
    DEFAULT_MODEL_SERVER_KEEPALIVE_S,
    ConfigError,
    Settings,
    load_settings,
)
from sfs_assistant.llm import ApertusClient, sdk_http_client
from sfs_assistant.model_client import ModelServerClient
from sfs_assistant.pipeline import Pipeline
from tests.test_pipeline import HANDOFFS, FakeApertus, env, synthetic  # noqa: F401 - env and synthetic are fixtures
from tests.test_search import FakeModelClient, SyntheticIndex, make_settings

LONG = "model_server.keepalive_s=300,llm.keepalive_s=300"
OLD = "model_server.keepalive_s=5.0,llm.keepalive_s=5.0"  # the behaviour before 5 December 2026


@pytest.fixture
def settings(fake_env: None, monkeypatch: pytest.MonkeyPatch) -> Settings:
    monkeypatch.setenv("MODEL_SERVER_URL", "http://model-server.invalid")
    monkeypatch.setenv("MODEL_SERVER_TOKEN", "ms-test-token")
    monkeypatch.delenv("HF_TOKEN", raising=False)
    return load_settings(load_env_file=False)


def pool_limits(http_client: Any) -> tuple[Any, Any, Any]:
    pool = http_client._transport._pool
    return pool._max_connections, pool._max_keepalive_connections, pool._keepalive_expiry


# --------------------------------------------------------------------------- settings


def test_constant_is_the_http_library_default() -> None:
    assert DEFAULT_KEEPALIVE_S == httpx.Limits().keepalive_expiry == 5.0


def test_shipped_defaults_since_5_december(settings: Settings) -> None:
    # The settings file and the Python-side defaults agree: 25 s for the gateway, 300 s for the model server.
    assert settings.llm.keepalive_s == DEFAULT_LLM_KEEPALIVE_S == 25.0
    assert settings.model_server.keepalive_s == DEFAULT_MODEL_SERVER_KEEPALIVE_S == 300.0
    assert settings.llm.keepalive_s > DEFAULT_KEEPALIVE_S  # so the warm-up opens the gateway connection


def test_missing_key_falls_back_to_the_default(settings: Settings) -> None:
    data = settings.with_overrides(OLD).model_dump(mode="json")
    del data["llm"]["keepalive_s"], data["model_server"]["keepalive_s"]
    rebuilt = Settings.model_validate({**data, "env": settings.env})
    assert rebuilt.llm.keepalive_s == DEFAULT_LLM_KEEPALIVE_S == 25.0
    assert rebuilt.model_server.keepalive_s == DEFAULT_MODEL_SERVER_KEEPALIVE_S == 300.0


def test_overrides_switch_both_per_run(settings: Settings) -> None:
    changed = settings.with_overrides(LONG)
    assert changed.llm.keepalive_s == 300.0 and changed.model_server.keepalive_s == 300.0
    old = settings.with_overrides(OLD)
    assert old.llm.keepalive_s == old.model_server.keepalive_s == DEFAULT_KEEPALIVE_S
    assert (settings.llm.keepalive_s, settings.model_server.keepalive_s) == (25.0, 300.0)  # the original is unchanged
    with pytest.raises(ConfigError):
        settings.with_overrides("llm.keepalive_s=0")


# --------------------------------------------------------------------------- model server client


class SpyHttpxClient(httpx.Client):
    made: list[dict[str, Any]] = []

    def __init__(self, **kwargs: Any) -> None:
        SpyHttpxClient.made.append(kwargs)
        super().__init__(**kwargs)


@pytest.mark.parametrize(
    "overrides, expected", [("", 300.0), (OLD, 5.0), ("model_server.keepalive_s=5.0", 5.0), (LONG, 300.0)]
)
def test_model_server_client_passes_the_idle_time_to_httpx(
    settings: Settings, monkeypatch: pytest.MonkeyPatch, overrides: str, expected: float
) -> None:
    SpyHttpxClient.made = []
    monkeypatch.setattr(model_client_module.httpx, "Client", SpyHttpxClient)
    cfg = settings.with_overrides(overrides)
    with ModelServerClient(cfg) as client:
        assert pool_limits(client._http) == (cfg.model_server.max_connections, cfg.model_server.max_connections, expected)
    (kwargs,) = SpyHttpxClient.made
    ms = cfg.model_server
    assert kwargs["limits"] == httpx.Limits(
        max_connections=ms.max_connections, max_keepalive_connections=ms.max_connections, keepalive_expiry=expected
    )
    assert kwargs["timeout"] == httpx.Timeout(ms.timeout_s, connect=ms.connect_timeout_s)


# --------------------------------------------------------------------------- Apertus client


def test_sdk_http_client_keeps_the_sdk_defaults_except_the_idle_time() -> None:
    client = sdk_http_client(base_url="http://gateway.invalid/v1", timeout_s=60.0, keepalive_s=300.0)
    assert isinstance(client, openai.DefaultHttpxClient)
    assert client.timeout == httpx2.Timeout(60.0)
    assert str(client.base_url) == "http://gateway.invalid/v1/"
    assert client.follow_redirects is True
    assert pool_limits(client) == (
        DEFAULT_CONNECTION_LIMITS.max_connections,
        DEFAULT_CONNECTION_LIMITS.max_keepalive_connections,
        300.0,
    )
    client.close()


def test_old_setting_builds_the_same_http_client_as_the_sdk(settings: Settings) -> None:
    settings = settings.with_overrides("llm.keepalive_s=5.0")  # the behaviour before 5 December 2026
    ours = ApertusClient(settings)._sdk
    theirs = openai.OpenAI(base_url="http://gateway.invalid/v1", api_key="k", timeout=settings.llm.timeout_s, max_retries=0)
    assert pool_limits(ours._client) == pool_limits(theirs._client)
    assert ours._client.timeout == theirs._client.timeout
    assert ours._client.follow_redirects == theirs._client.follow_redirects
    assert ours._client.base_url == theirs._client.base_url
    assert (ours.timeout, ours.max_retries) == (theirs.timeout, theirs.max_retries) == (settings.llm.timeout_s, 0)


def test_shipped_default_builds_the_sdk_client_with_25_s_idle_time(settings: Settings) -> None:
    ours = ApertusClient(settings)._sdk
    theirs = openai.OpenAI(base_url="http://gateway.invalid/v1", api_key="k", timeout=settings.llm.timeout_s, max_retries=0)
    assert pool_limits(ours._client)[:2] == pool_limits(theirs._client)[:2]
    assert pool_limits(ours._client)[2] == 25.0


def test_apertus_client_passes_the_idle_time_and_keeps_timeout_and_retries(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    made: list[dict[str, Any]] = []
    real = openai.OpenAI

    def spy(**kwargs: Any) -> openai.OpenAI:
        made.append(kwargs)
        return real(**kwargs)

    monkeypatch.setattr(llm_module.openai, "OpenAI", spy)
    cfg = settings.with_overrides(LONG)
    client = ApertusClient(cfg)
    (kwargs,) = made
    assert kwargs["timeout"] == cfg.llm.timeout_s and kwargs["max_retries"] == 0
    assert pool_limits(kwargs["http_client"])[2] == 300.0
    assert client._sdk.timeout == cfg.llm.timeout_s and client._sdk.max_retries == 0


class FakeModels:
    def __init__(self, fail: Exception | None = None) -> None:
        self.calls: list[dict[str, Any]] = []
        self.fail = fail

    def list(self, **kwargs: Any) -> list[Any]:
        self.calls.append(kwargs)
        if self.fail is not None:
            raise self.fail
        return []


class FakeSDK:
    def __init__(self, fail: Exception | None = None) -> None:
        self.models = FakeModels(fail)


def test_open_connection_lists_models_once_without_a_model_call(settings: Settings) -> None:
    sdk = FakeSDK()
    ApertusClient(settings, sdk_client=sdk).open_connection()
    assert sdk.models.calls == [{"timeout": 10.0}]
    failing = FakeSDK(openai.APIConnectionError(request=httpx2.Request("GET", "http://gateway.invalid/v1/models")))
    with pytest.raises(openai.APIConnectionError):
        ApertusClient(settings, sdk_client=failing).open_connection()
    assert len(failing.models.calls) == 1  # no retry


# --------------------------------------------------------------------------- warm-up


class WarmApertus(FakeApertus):
    def __init__(self, fail: Exception | None = None) -> None:
        super().__init__()
        self.opened = 0
        self.open_fail = fail

    def open_connection(self) -> None:
        self.opened += 1
        if self.open_fail is not None:
            raise self.open_fail


def warm_pipeline(synthetic: SyntheticIndex, overrides: str, llm: WarmApertus, model: FakeModelClient) -> Pipeline:
    return Pipeline(
        make_settings(overrides),
        index=synthetic.index,
        model_client=model,  # type: ignore[arg-type]
        llm_client=llm,  # type: ignore[arg-type]
        glossary={},
        handoffs=HANDOFFS,
        domain_notes="Notes.",
    )


def test_warm_up_opens_the_gateway_connection_only_with_a_longer_idle_time(synthetic: SyntheticIndex) -> None:
    llm = WarmApertus()
    warm_pipeline(synthetic, "llm.keepalive_s=5.0", llm, FakeModelClient(synthetic.index, {})).warm_up()
    assert llm.opened == 0  # the behaviour before 5 December 2026
    llm = WarmApertus()
    warm_pipeline(synthetic, "llm.keepalive_s=300", llm, FakeModelClient(synthetic.index, {})).warm_up()
    assert llm.opened == 1
    assert llm.json_calls == [] and llm.chat_calls == []  # no model call


def test_warm_up_opens_the_gateway_connection_with_the_shipped_defaults(synthetic: SyntheticIndex) -> None:
    llm = WarmApertus()
    pipeline = warm_pipeline(synthetic, "", llm, FakeModelClient(synthetic.index, {}))
    assert pipeline.settings.llm.keepalive_s == 25.0
    pipeline.warm_up()
    assert llm.opened == 1
    assert llm.json_calls == [] and llm.chat_calls == []  # no model call


def test_warm_up_tolerates_a_failing_gateway_call(synthetic: SyntheticIndex, caplog: pytest.LogCaptureFixture) -> None:
    error = openai.APIConnectionError(request=httpx2.Request("GET", "http://gateway.invalid/v1/models"))
    llm = WarmApertus(fail=error)
    model = FakeModelClient(synthetic.index, {})
    with caplog.at_level(logging.WARNING, logger="sfs_assistant.pipeline"):
        warm_pipeline(synthetic, "llm.keepalive_s=300", llm, model).warm_up()
    assert llm.opened == 1 and len(model.embed_calls) == 1
    lines = [r.getMessage() for r in caplog.records if r.name == "sfs_assistant.pipeline"]
    assert lines == ["Warm-up could not open a gateway connection (APIConnectionError); the first question opens it."]
