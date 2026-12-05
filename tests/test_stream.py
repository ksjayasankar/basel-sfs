"""The answer-text extractor of a streamed reply and the stream events (answer/stream.py)."""

from __future__ import annotations

import json

import pytest

from sfs_assistant.answer.schema import WIRE_NAMES, ModelAnswer
from sfs_assistant.answer.stream import RESET, AnswerEvent, AnswerTextStream, delta, stage


def wire_reply(answer: str, *, reasoning: str = "Page 2 has the table.", plain: bool = False,
               ensure_ascii: bool = False, indent: int | None = None) -> str:  # fmt: skip
    fields = {"reasoning": reasoning, "status": "answer", "handoff": "", "answer": answer,
              "used_pages": [{"doc": "D1", "page": 2}], "confidence": "high"}  # fmt: skip
    data = fields if plain else {WIRE_NAMES[name]: value for name, value in fields.items()}
    return json.dumps(data, ensure_ascii=ensure_ascii, indent=indent)


REPLIES = {
    "umlauts-and-times": wire_reply("Die BS-6,1×300 gibt es bis zu einer Länge von 300 mm."),
    "escaped-non-ascii": wire_reply("Länge × 300 mm, Größe ä", ensure_ascii=True),
    "quotes-backslash-newline": wire_reply('Er sagt "ja" \\ nein.\nZweite Zeile\tmit Tab.'),
    "emoji-surrogate-pair": wire_reply("Gut 😀 und 𝔘", ensure_ascii=True),
    "emoji-raw": wire_reply("Gut 😀"),
    "plain-key": wire_reply("Plain key answer.", plain=True),
    "key-inside-reasoning": wire_reply(
        "The real answer.",
        reasoning='I will write "d_answer": "fake" and {"answer": "also fake"} [d_answer] here',
    ),
    "empty-answer": wire_reply(""),
    "leading-white-space": wire_reply("  \n  Text after white space.  "),
    "only-white-space": wire_reply("   \n "),
    "white-space-between-tokens": wire_reply("Indented reply.", indent=2),
    "escaped-white-space-first": '{"d_answer" : "\\n\\t \\u00e4 first", "a_reasoning": "r", "b_status": "answer",'
    ' "c_handoff": "", "e_used_pages": [], "f_confidence": "low"}',
    "escaped-key": '{"a_reasoning": "r", "b_status": "clarify", "c_handoff": "", "d_\\u0061nswer": "Escaped key.",'
    ' "e_used_pages": [], "f_confidence": "low"}',
    "code-fence": '```json\n' + wire_reply("Fenced.") + '\n```',
}


def expected(reply: str) -> str:
    text = reply.strip().removeprefix("```json").removesuffix("```")
    return ModelAnswer.model_validate_json(text).answer.lstrip()


def feed_all(pieces: list[str]) -> str:
    extractor = AnswerTextStream()
    return "".join(extractor.feed(piece) for piece in pieces)


@pytest.mark.parametrize("reply", REPLIES.values(), ids=REPLIES.keys())
def test_every_split_into_two_pieces_gives_the_answer(reply: str) -> None:
    want = expected(reply)
    for cut in range(len(reply) + 1):
        assert feed_all([reply[:cut], reply[cut:]]) == want, cut


@pytest.mark.parametrize("reply", REPLIES.values(), ids=REPLIES.keys())
def test_one_character_at_a_time_gives_the_answer(reply: str) -> None:
    assert feed_all(list(reply)) == expected(reply)


@pytest.mark.parametrize("reply", REPLIES.values(), ids=REPLIES.keys())
def test_a_cut_off_reply_gives_a_prefix(reply: str) -> None:
    want = expected(reply)
    for cut in range(len(reply) + 1):
        extractor = AnswerTextStream()
        got = "".join(extractor.feed(char) for char in reply[:cut])
        assert want.startswith(got), cut
        assert got == extractor.text


def test_half_escapes_are_held_back() -> None:
    extractor = AnswerTextStream()
    assert extractor.feed('{"d_answer": "a\\') == "a"
    assert extractor.feed("u00") == ""
    assert extractor.feed("e4") == "ä"
    assert extractor.feed("\\ud83d") == ""  # a high surrogate waits for its low half
    assert extractor.feed("\\ude00!") == "😀!"
    assert extractor.feed('", "e_used_pages": []}') == ""
    assert extractor.done


def test_nothing_after_the_answer_string() -> None:
    extractor = AnswerTextStream()
    assert extractor.feed('{"d_answer": "Done."') == "Done."
    assert extractor.feed(', "answer": "second", "d_answer": "third"}') == ""
    assert extractor.text == "Done."


def test_no_answer_field_gives_nothing() -> None:
    assert feed_all(['{"a_reasoning": "d_answer", "b_status": "clarify", "e_used_pages": [{"doc": "D1"}]}']) == ""
    assert feed_all(['{"d_answer": null, "b_status": "clarify"}']) == ""
    assert feed_all(["no json at all"]) == ""


def test_events_as_json() -> None:
    assert stage("search").as_json() == {"event": "stage", "stage": "search"}
    assert delta("Länge").as_json() == {"event": "delta", "text": "Länge"}
    assert RESET.as_json() == {"event": "reset"}
    assert RESET == AnswerEvent("reset")
