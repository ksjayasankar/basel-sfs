"""Watching the answer being written: the events of a streamed answer and the answer-text extractor.

The model writes one JSON object (`ModelAnswer`, fields in the order of `WIRE_NAMES`); the gateway
hands it over piece by piece. `AnswerTextStream` is fed those raw pieces and returns, each time, the
new characters of the answer field only, decoded: a small tokenizer over the top-level object, so a
key counts only at the top level, never inside another field's string. JSON string escapes are
resolved, including `\\uXXXX` and surrogate pairs; an escape cut in half at the end of the text so
far is held back until it is complete. Leading white space of the answer is dropped (the final
answer is `.strip()`ped). Once the answer string has ended, nothing more is returned.

Everything streamed is a draft: the code still checks the reply after the call and may replace the
text (citation retry, fixed refusal sentence, pointer sentence, source marks). `AnswerEvent` is the
one event type for the stages, the draft pieces and the resets; the HTTP API turns each into one
line of `POST /ask/stream`.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable
from dataclasses import dataclass
from typing import Any, Literal

from sfs_assistant.answer.schema import WIRE_NAMES

EventKind = Literal["stage", "delta", "reset"]
Stage = Literal["search", "rank", "write", "check"]


@dataclass(frozen=True)
class AnswerEvent:
    """One step of a streamed answer.

    - `stage`: `search` (reading the question, searching), `rank` (re-ranking), `write` (the model
      call starts) or `check` (the model has finished; citations and numbers are checked).
    - `delta`: `text` is the next piece of the draft answer text; the receiver appends it.
    - `reset`: the draft so far is void, because another model call follows.
    """

    kind: EventKind
    stage: Stage | None = None
    text: str = ""

    def as_json(self) -> dict[str, Any]:
        """The event as the JSON object of one `/ask/stream` line."""
        if self.kind == "stage":
            return {"event": "stage", "stage": self.stage}
        if self.kind == "delta":
            return {"event": "delta", "text": self.text}
        return {"event": "reset"}


EventCallback = Callable[[AnswerEvent], None]


def stage(name: Stage) -> AnswerEvent:
    return AnswerEvent("stage", stage=name)


def delta(text: str) -> AnswerEvent:
    return AnswerEvent("delta", text=text)


RESET = AnswerEvent("reset")

_WHITESPACE = " \t\n\r"
_SIMPLE_ESCAPES = {'"': '"', "\\": "\\", "/": "/", "b": "\b", "f": "\f", "n": "\n", "r": "\r", "t": "\t"}
_HEX = frozenset("0123456789abcdefABCDEF")
_INCOMPLETE = object()  # an escape cut off at the end of the text so far
_END = object()  # the closing quote of the string


def _decode_one(text: str, i: int) -> tuple[Any, int]:
    """Decode one character of a JSON string body at `text[i]`.

    Returns (character, next index), (_END, index after the quote) or (_INCOMPLETE, i).
    """
    char = text[i]
    if char == '"':
        return _END, i + 1
    if char != "\\":
        return char, i + 1
    if i + 1 >= len(text):
        return _INCOMPLETE, i
    escape = text[i + 1]
    if escape != "u":
        # An unknown escape is invalid JSON; the draft shows the character, the final reply decides.
        return _SIMPLE_ESCAPES.get(escape, escape), i + 2
    digits = text[i + 2 : i + 6]
    if len(digits) < 4:
        return (_INCOMPLETE, i) if all(d in _HEX for d in digits) else ("", i + 2 + len(digits))
    if not all(d in _HEX for d in digits):
        return "", i + 2  # invalid escape: show nothing for it
    code = int(digits, 16)
    if 0xD800 <= code <= 0xDBFF:
        # A high surrogate: combine it with a following `\uDC00`..`\uDFFF`, as json.loads does.
        follow = text[i + 6 : i + 12]
        expected = "\\u"
        if len(follow) < 6:
            could_follow = follow[:2] == expected[: len(follow[:2])] and all(d in _HEX for d in follow[2:])
            if could_follow:
                return _INCOMPLETE, i
            return chr(code), i + 6
        if follow[:2] == expected and all(d in _HEX for d in follow[2:]):
            low = int(follow[2:], 16)
            if 0xDC00 <= low <= 0xDFFF:
                return chr(0x10000 + ((code - 0xD800) << 10) + (low - 0xDC00)), i + 12
        return chr(code), i + 6
    return chr(code), i + 6


class AnswerTextStream:
    """Incremental extractor of the answer field from a JSON reply that arrives piece by piece.

    `feed(piece)` returns the answer characters that became known with this piece ("" when none).
    The key is `WIRE_NAMES["answer"]` or the plain name `answer`, at the top level of the object.
    """

    def __init__(self, keys: Iterable[str] = (WIRE_NAMES["answer"], "answer")) -> None:
        self._keys = frozenset(keys)
        self._pending = ""  # raw text not yet consumed (an incomplete escape)
        self._state = "start"
        self._key: list[str] = []
        self._is_answer = False
        self._depth = 0  # nesting depth while skipping an object or array value
        self._in_string = False  # inside a string while skipping a value
        self._escaped = False  # the previous character was a backslash, while skipping
        self._leading = True  # still dropping the answer's leading white space
        self._parts: list[str] = []

    @property
    def text(self) -> str:
        """All answer characters returned so far."""
        return "".join(self._parts)

    @property
    def done(self) -> bool:
        """The answer string has ended (or the object has ended)."""
        return self._state == "done"

    def feed(self, piece: str) -> str:
        if self._state == "done" or not piece:
            return ""
        text = self._pending + piece
        self._pending = ""
        out: list[str] = []
        i, n = 0, len(text)
        while i < n and self._state != "done":
            state = self._state
            char = text[i]
            if state == "start":
                # Anything before the object (a code fence, prose) is skipped.
                if char == "{":
                    self._state = "key_or_end"
                i += 1
            elif state == "key_or_end":
                if char == '"':
                    self._key = []
                    self._state = "key"
                elif char == "}":
                    self._state = "done"
                i += 1  # white space, commas
            elif state == "key":
                value, j = _decode_one(text, i)
                if value is _INCOMPLETE:
                    self._pending = text[i:]
                    break
                if value is _END:
                    self._is_answer = "".join(self._key) in self._keys
                    self._state = "colon"
                else:
                    self._key.append(value)
                i = j
            elif state == "colon":
                if char == ":":
                    self._state = "value"
                i += 1
            elif state == "value":
                if char in _WHITESPACE:
                    pass
                elif char == '"':
                    self._state = "answer" if self._is_answer else "skip"
                    self._depth, self._in_string, self._escaped = 0, not self._is_answer, False
                elif char in "{[":
                    self._state, self._depth, self._in_string, self._escaped = "skip", 1, False, False
                else:
                    self._state = "scalar"
                    continue  # the scalar state reads this character again
                i += 1
            elif state == "answer":
                value, j = _decode_one(text, i)
                if value is _INCOMPLETE:
                    self._pending = text[i:]
                    break
                if value is _END:
                    self._state = "done"
                elif not (self._leading and value.isspace()):
                    self._leading = False
                    out.append(value)
                i = j
            elif state == "skip":
                if self._escaped:
                    self._escaped = False
                elif self._in_string:
                    if char == "\\":
                        self._escaped = True
                    elif char == '"':
                        self._in_string = False
                elif char == '"':
                    self._in_string = True
                elif char in "{[":
                    self._depth += 1
                elif char in "}]":
                    self._depth -= 1
                if not self._in_string and not self._escaped and self._depth == 0:
                    self._state = "after_value"
                i += 1
            elif state == "scalar":
                if char == ",":
                    self._state = "key_or_end"
                elif char == "}":
                    self._state = "done"
                elif char in _WHITESPACE:
                    self._state = "after_value"
                i += 1
            else:  # after_value
                if char == ",":
                    self._state = "key_or_end"
                elif char == "}" or char not in _WHITESPACE:
                    self._state = "done"  # end of the object, or not JSON any more
                i += 1
        new = "".join(out)
        if new:
            self._parts.append(new)
        return new


__all__ = ["RESET", "AnswerEvent", "AnswerTextStream", "EventCallback", "Stage", "delta", "stage"]
