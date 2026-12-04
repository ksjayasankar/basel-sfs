"""Apertus as judge (PRD section 11): one yes or no verdict per must-have fact or must-not-say item.

The judge sees the question, the assistant's answer and one item, and returns JSON with a short
reason and a verdict. The prompts are general and say nothing about any product. Verdicts are cached
by a hash of (judge model, prompt version, kind, question, answer, item), so re-reporting a run costs
no calls; a failed call is never cached and gives a verdict that is not available.
"""

from __future__ import annotations

import hashlib
import json
import threading
import time
from collections.abc import Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal, Protocol

from pydantic import BaseModel, Field

from sfs_assistant.llm import InvalidJSONError

# Bump when a prompt or schema below changes, so cached verdicts of the old prompt are not reused.
PROMPT_VERSION = "judge-v4"

JudgeKind = Literal["must_have", "must_not", "agreement"]
Agreement = Literal["agrees", "partly", "disagrees"]
AGREEMENTS: tuple[Agreement, ...] = ("agrees", "partly", "disagrees")

_REASON = "At most 15 words, in English."

# Measured on 4 December 2026. The reason comes first and is required, so the model reasons before it
# decides: with an optional reason it often skipped it and marked facts present in an answer that said
# nothing (4 of 28 on a fake answer). But the gateway does not enforce property order: when the model
# writes the verdict first while `reason` is still required, it cannot close the object and pads with
# whitespace until max_tokens (a field named "done" failed so in 3 of 6 calls, "answer_does_it" in 6 of
# 6, "violated" in 0 of 6). Such a call is retried with the lenient schema, whose reason is optional.


class FactVerdict(BaseModel):
    reason: str = Field(description=_REASON)
    stated: bool


class ForbiddenVerdict(BaseModel):
    reason: str = Field(description=_REASON)
    violated: bool


class AgreementVerdict(BaseModel):
    reason: str = Field(description=_REASON)
    agreement: Agreement


class LenientFactVerdict(FactVerdict):
    reason: str = Field(default="", description=_REASON)


class LenientForbiddenVerdict(ForbiddenVerdict):
    reason: str = Field(default="", description=_REASON)


class LenientAgreementVerdict(AgreementVerdict):
    reason: str = Field(default="", description=_REASON)


SYSTEM_PROMPT = """You evaluate answers written by a technical product assistant.
You get the user's question, the assistant's answer and one item to check.
The texts can be in German, English, French or Italian, and the item can be in another language than the answer: judge the meaning, not the wording or the language.
Numbers, units and product codes must agree exactly. A decimal comma and a decimal point are the same, and spaces, hyphens or a multiplication sign written as x inside product codes do not matter.
Judge only what the answer says, not whether it is true. Only the text inside <assistant_answer> counts: the question and the item are context, never evidence that the answer says something.
Reply with one JSON object only. Write the reason first, in at most 15 words of English."""

MUST_HAVE_INSTRUCTION = """The item is something the answer must contain: a fact, or a behaviour such as saying that something is not documented, pointing the user to a service or contact, or asking the user for a missing detail.
Decide whether the answer states the item or clearly implies it. If the item has several parts, it is stated only when every part is.
Do not assume anything the answer does not say: an answer that does not address the item does not state it.
Set "stated" to true or false."""

MUST_NOT_INSTRUCTION = """The item describes something the answer must not do or say.
Decide whether the answer does it. Mentioning the thing only to rule it out, or saying that it is not documented, is not doing it.
Set "violated" to true if the answer does it, and to false if it does not."""

AGREEMENT_INSTRUCTION = """The item is a reference answer reviewed by an expert. Compare the assistant's answer with it.
In the reference, ignore a closing confidence line (such as "AI Confidence: High" or "KI Konfidenz: Hoch"), a follow-up question at the end, and source references in brackets. Compare the key facts only.
"agrees": the answer gives the key facts of the reference and contradicts none of them.
"partly": the answer gives some key facts, misses others, and contradicts none.
"disagrees": the answer contradicts a key fact of the reference, or gives none of its key facts.
Set "agreement" to one of these three values."""

_ITEM_LABEL: dict[JudgeKind, str] = {
    "must_have": "item_the_answer_must_contain",
    "must_not": "item_the_answer_must_not_do",
    "agreement": "reference_answer",
}
_INSTRUCTION: dict[JudgeKind, str] = {
    "must_have": MUST_HAVE_INSTRUCTION,
    "must_not": MUST_NOT_INSTRUCTION,
    "agreement": AGREEMENT_INSTRUCTION,
}
_SCHEMA: dict[JudgeKind, type[BaseModel]] = {
    "must_have": FactVerdict,
    "must_not": ForbiddenVerdict,
    "agreement": AgreementVerdict,
}
_LENIENT_SCHEMA: dict[JudgeKind, type[BaseModel]] = {
    "must_have": LenientFactVerdict,
    "must_not": LenientForbiddenVerdict,
    "agreement": LenientAgreementVerdict,
}


class JsonChatClient(Protocol):
    """The part of `ApertusClient` the judge uses; tests pass a fake."""

    def chat_json(
        self,
        messages: list[dict[str, Any]],
        *,
        schema: type[Any],
        max_tokens: int,
        temperature: float | None = None,
        model: str | None = None,
    ) -> tuple[Any, Any]: ...


@dataclass(frozen=True)
class JudgeTask:
    kind: JudgeKind
    question: str
    answer: str
    item: str


class Verdict(BaseModel):
    """One judge verdict. `value` is None when the judge call failed (not available, never a pass)."""

    kind: JudgeKind
    item: str
    value: bool | Agreement | None
    reason: str = ""
    error: str | None = None
    cached: bool = False
    latency_s: float | None = None


def build_messages(task: JudgeTask) -> list[dict[str, Any]]:
    label = _ITEM_LABEL[task.kind]
    user = (
        f"<question>\n{task.question}\n</question>\n\n"
        f"<assistant_answer>\n{task.answer}\n</assistant_answer>\n\n"
        f"<{label}>\n{task.item}\n</{label}>\n\n"
        f"{_INSTRUCTION[task.kind]}"
    )
    return [{"role": "system", "content": SYSTEM_PROMPT}, {"role": "user", "content": user}]


def cache_key(model: str, task: JudgeTask) -> str:
    payload = json.dumps([model, PROMPT_VERSION, task.kind, task.question, task.answer, task.item], ensure_ascii=False)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _value_of(kind: JudgeKind, parsed: BaseModel) -> bool | Agreement:
    if isinstance(parsed, FactVerdict):
        return parsed.stated
    if isinstance(parsed, ForbiddenVerdict):
        return parsed.violated
    if isinstance(parsed, AgreementVerdict):
        return parsed.agreement
    raise TypeError(f"unexpected verdict type {type(parsed).__name__} for {kind}")


class Judge:
    """Thread-safe judge with a persistent cache. `judge_all` runs calls in parallel, in input order."""

    def __init__(
        self,
        client: JsonChatClient,
        *,
        model: str,
        temperature: float,
        max_tokens: int,
        workers: int,
        cache_path: Path | None = None,
    ) -> None:
        self._client = client
        self.model = model
        self._temperature = temperature
        self._max_tokens = max_tokens
        self._workers = workers
        self._cache_path = cache_path
        self._lock = threading.Lock()
        self._cache: dict[str, dict[str, Any]] = self._load_cache()
        self.calls = 0  # gateway calls made, for reporting and tests

    def _load_cache(self) -> dict[str, dict[str, Any]]:
        cache: dict[str, dict[str, Any]] = {}
        if self._cache_path is None or not self._cache_path.is_file():
            return cache
        for line in self._cache_path.read_text(encoding="utf-8").splitlines():
            try:
                entry = json.loads(line)
            except json.JSONDecodeError:
                continue  # a line cut short by a crash
            if isinstance(entry, dict) and isinstance(entry.get("key"), str):
                cache[entry["key"]] = entry
        return cache

    def _store(self, key: str, verdict: Verdict) -> None:
        entry = {"key": key, "value": verdict.value, "reason": verdict.reason}
        with self._lock:
            self._cache[key] = entry
            if self._cache_path is not None:
                self._cache_path.parent.mkdir(parents=True, exist_ok=True)
                with self._cache_path.open("a", encoding="utf-8") as handle:
                    handle.write(json.dumps(entry, ensure_ascii=False) + "\n")

    def is_cached(self, task: JudgeTask) -> bool:
        with self._lock:
            return cache_key(self.model, task) in self._cache

    def judge(self, task: JudgeTask) -> Verdict:
        key = cache_key(self.model, task)
        with self._lock:
            hit = self._cache.get(key)
        if hit is not None:
            return Verdict(kind=task.kind, item=task.item, value=hit["value"], reason=hit.get("reason", ""), cached=True)

        started = time.perf_counter()
        try:
            try:
                parsed = self._ask(task, _SCHEMA[task.kind])
            except InvalidJSONError:
                # The verdict came first and the object could not close (see the schemas above).
                parsed = self._ask(task, _LENIENT_SCHEMA[task.kind])
            value = _value_of(task.kind, parsed)
        except Exception as error:  # noqa: BLE001 - a failed verdict is "not available", never a pass
            return Verdict(
                kind=task.kind,
                item=task.item,
                value=None,
                error=f"{type(error).__name__}: {error}",
                latency_s=time.perf_counter() - started,
            )
        verdict = Verdict(
            kind=task.kind,
            item=task.item,
            value=value,
            reason=parsed.reason.strip(),
            latency_s=time.perf_counter() - started,
        )
        self._store(key, verdict)
        return verdict

    def _ask(self, task: JudgeTask, schema: type[BaseModel]) -> Any:
        with self._lock:
            self.calls += 1
        parsed, _ = self._client.chat_json(
            build_messages(task),
            schema=schema,
            max_tokens=self._max_tokens,
            temperature=self._temperature,
            model=self.model,
        )
        return parsed

    def judge_all(self, tasks: Sequence[JudgeTask]) -> list[Verdict]:
        if not tasks:
            return []
        with ThreadPoolExecutor(max_workers=self._workers) as pool:
            return list(pool.map(self.judge, tasks))


__all__ = [
    "AGREEMENTS",
    "PROMPT_VERSION",
    "AgreementVerdict",
    "FactVerdict",
    "ForbiddenVerdict",
    "LenientAgreementVerdict",
    "LenientFactVerdict",
    "LenientForbiddenVerdict",
    "Judge",
    "JudgeKind",
    "JudgeTask",
    "Verdict",
    "build_messages",
    "cache_key",
]
