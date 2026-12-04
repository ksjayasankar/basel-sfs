"""Tests for the Apertus judge, with a fake JSON chat client (no network)."""

from __future__ import annotations

import random
import threading
import time
from pathlib import Path
from typing import Any

import pytest

from sfs_assistant.eval import judge as judge_module
from sfs_assistant.eval.judge import (
    AgreementVerdict,
    FactVerdict,
    ForbiddenVerdict,
    Judge,
    LenientAgreementVerdict,
    LenientFactVerdict,
    LenientForbiddenVerdict,
    JudgeTask,
    build_messages,
    cache_key,
)
from sfs_assistant.llm import InvalidJSONError, LLMResult


def _llm_result() -> LLMResult:
    return LLMResult(text="{}", latency_s=0.01, prompt_tokens=1, completion_tokens=1, model="judge", attempts=1, finish_reason="stop")


class FakeClient:
    """Answers from a rule on (schema, user message); records every call."""

    def __init__(self, rule: Any = None, *, sleep_random: bool = False) -> None:
        self.calls: list[dict[str, Any]] = []
        self.rule = rule
        self.sleep_random = sleep_random
        self.lock = threading.Lock()

    def chat_json(self, messages: list[dict[str, Any]], *, schema: type[Any], max_tokens: int, temperature: float | None = None, model: str | None = None) -> tuple[Any, LLMResult]:
        with self.lock:
            self.calls.append({"messages": messages, "schema": schema, "max_tokens": max_tokens, "temperature": temperature, "model": model})
        if self.sleep_random:
            time.sleep(random.uniform(0, 0.02))
        user = messages[-1]["content"]
        if self.rule is not None:
            return self.rule(schema, user), _llm_result()
        if schema is FactVerdict:
            return FactVerdict(reason="fact found", stated="300 mm" in user.split("<assistant_answer>")[1].split("</assistant_answer>")[0]), _llm_result()
        if schema is ForbiddenVerdict:
            return ForbiddenVerdict(reason="checked", violated="price" in user.split("<assistant_answer>")[1]), _llm_result()
        return AgreementVerdict(reason="compared", agreement="partly"), _llm_result()


def make_judge(client: Any, cache: Path | None = None, *, model: str = "judge-model", workers: int = 4) -> Judge:
    return Judge(client, model=model, temperature=0.0, max_tokens=123, workers=workers, cache_path=cache)


def test_verdicts_for_each_kind_and_call_parameters() -> None:
    client = FakeClient()
    judge = make_judge(client)
    stated = judge.judge(JudgeTask("must_have", "How long?", "Up to 300 mm.", "300 mm longest"))
    missing = judge.judge(JudgeTask("must_have", "How long?", "Up to 200 mm.", "300 mm longest"))
    violated = judge.judge(JudgeTask("must_not", "Cost?", "The price is 5 CHF.", "names a price"))
    agreement = judge.judge(JudgeTask("agreement", "Q?", "A.", "Reference."))
    assert (stated.value, missing.value, violated.value, agreement.value) == (True, False, True, "partly")
    assert stated.reason == "fact found" and not stated.cached and stated.error is None
    call = client.calls[0]
    assert call["temperature"] == 0.0 and call["max_tokens"] == 123 and call["model"] == "judge-model"
    assert [c["schema"] for c in client.calls] == [FactVerdict, FactVerdict, ForbiddenVerdict, AgreementVerdict]


def test_messages_hold_question_answer_and_single_item() -> None:
    messages = build_messages(JudgeTask("must_not", "Frage?", "Antwort.", "einen Preis nennen"))
    assert messages[0]["role"] == "system" and "German, English, French or Italian" in messages[0]["content"]
    user = messages[1]["content"]
    assert "<question>\nFrage?\n</question>" in user
    assert "<assistant_answer>\nAntwort.\n</assistant_answer>" in user
    assert "<item_the_answer_must_not_do>\neinen Preis nennen\n</item_the_answer_must_not_do>" in user
    agreement = build_messages(JudgeTask("agreement", "Q", "A", "R"))[1]["content"]
    assert "confidence line" in agreement and "follow-up question" in agreement


def test_reason_is_required_first_and_optional_only_in_lenient_schemas() -> None:
    assert list(FactVerdict.model_json_schema()["properties"]) == ["reason", "stated"]
    assert FactVerdict.model_json_schema()["required"] == ["reason", "stated"]
    assert ForbiddenVerdict.model_json_schema()["required"] == ["reason", "violated"]
    assert AgreementVerdict.model_json_schema()["required"] == ["reason", "agreement"]
    assert LenientFactVerdict.model_json_schema()["required"] == ["stated"]
    assert LenientForbiddenVerdict.model_validate({"violated": True}).reason == ""
    assert LenientAgreementVerdict.model_json_schema()["required"] == ["agreement"]


def test_runaway_verdict_falls_back_to_lenient_schema() -> None:
    """The strict schema fails (the object could not close); the lenient schema gives the verdict."""

    def rule(schema: type[Any], user: str) -> Any:
        if schema is ForbiddenVerdict:
            raise InvalidJSONError("ran to max_tokens", raw_text='{"violated": true\n \n', result=_llm_result())
        assert schema is LenientForbiddenVerdict
        return LenientForbiddenVerdict(violated=True)

    client = FakeClient(rule)
    judge = make_judge(client)
    verdict = judge.judge(JudgeTask("must_not", "q", "a", "names a price"))
    assert verdict.value is True and verdict.reason == ""
    assert [c["schema"] for c in client.calls] == [ForbiddenVerdict, LenientForbiddenVerdict]
    assert judge.calls == 2


def test_schemas_have_no_free_floats() -> None:
    # A float field made Apertus run on to max_tokens in json_schema mode (measured 4 December 2026).
    for schema in (FactVerdict, ForbiddenVerdict, AgreementVerdict):
        assert '"number"' not in str(schema.model_json_schema()).replace("'", '"')


def test_cache_is_reused_across_judges_and_keyed_by_every_part(tmp_path: Path) -> None:
    cache = tmp_path / "eval" / "judge_cache.jsonl"
    task = JudgeTask("must_have", "How long?", "Up to 300 mm.", "300 mm longest")
    first_client = FakeClient()
    assert make_judge(first_client, cache).judge(task).value is True
    assert len(first_client.calls) == 1

    second_client = FakeClient()
    second = make_judge(second_client, cache)
    verdict = second.judge(task)
    assert verdict.cached and verdict.value is True and verdict.reason == "fact found"
    assert second_client.calls == [] and second.calls == 0

    # A different answer, item, kind or judge model is a different key.
    second.judge(JudgeTask("must_have", "How long?", "Up to 200 mm.", "300 mm longest"))
    second.judge(JudgeTask("must_not", "How long?", "Up to 300 mm.", "300 mm longest"))
    make_judge(second_client, cache, model="other-model").judge(task)
    assert len(second_client.calls) == 3


def test_cache_key_changes_with_prompt_version(monkeypatch: pytest.MonkeyPatch) -> None:
    task = JudgeTask("must_have", "q", "a", "i")
    before = cache_key("m", task)
    monkeypatch.setattr(judge_module, "PROMPT_VERSION", "judge-v999")
    assert cache_key("m", task) != before


def test_failed_call_is_not_available_and_not_cached(tmp_path: Path) -> None:
    cache = tmp_path / "cache.jsonl"

    def broken(schema: type[Any], user: str) -> Any:
        raise InvalidJSONError("bad json twice", raw_text="{", result=_llm_result())

    judge = make_judge(FakeClient(broken), cache)
    verdict = judge.judge(JudgeTask("must_have", "q", "a", "i"))
    assert verdict.value is None
    assert verdict.error is not None and verdict.error.startswith("InvalidJSONError")
    assert not cache.exists() or cache.read_text(encoding="utf-8") == ""

    retry_client = FakeClient()
    make_judge(retry_client, cache).judge(JudgeTask("must_have", "q", "a", "i"))
    assert len(retry_client.calls) == 1


def test_judge_all_runs_in_parallel_and_keeps_order() -> None:
    client = FakeClient(lambda schema, user: FactVerdict(reason=user.split("<item_the_answer_must_contain>\n")[1].split("\n")[0], stated=True), sleep_random=True)
    judge = make_judge(client, workers=8)
    tasks = [JudgeTask("must_have", "q", "a", f"item {i}") for i in range(40)]
    verdicts = judge.judge_all(tasks)
    assert [v.item for v in verdicts] == [t.item for t in tasks]
    assert [v.reason for v in verdicts] == [t.item for t in tasks]
    assert judge.calls == 40


def test_broken_cache_line_is_skipped(tmp_path: Path) -> None:
    cache = tmp_path / "cache.jsonl"
    task = JudgeTask("must_have", "q", "Up to 300 mm.", "i")
    make_judge(FakeClient(), cache).judge(task)
    with cache.open("a", encoding="utf-8") as handle:
        handle.write('{"key": "abc", "val')
    client = FakeClient()
    assert make_judge(client, cache).judge(task).cached
    assert client.calls == []
