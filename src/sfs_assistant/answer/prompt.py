"""Prompt for the answering call (PRD 9.4).

The system prompt is general: it states the answering rules, the handoff pointers from
`config/handoffs.yaml`, a one-line description of the collection from settings, and the reading
conventions from `config/domain_notes.md`. It names no product. The user message carries the
context pages as XML, the question and the answer language.

The system prompt does not depend on the question, so the gateway can reuse its prefix cache. It
depends on the settings below, which are fixed for a run.

Five settings under `answer:` (`AnswerSettings`, harness settings of 5 December 2026) change the
wording or the order of the prompt. The first value of each is the prompt as it was before that day;
`options=None` gives the same prompt. Each setting is independent of the others.

- `reasoning_style`: `named` asks the reasoning field first for the product, substrate or thickness the
  question names, then for the page and row the answer relies on. `parts` asks it to list the parts
  of the question and the page that answers each part, and to name a missing product, substrate or
  thickness only when a part cannot be answered without it. Both name pages, never values: on
  4 December 2026, letting the model copy rows or values into its reasoning made table answers worse
  (answer/evidence.py).
- `extras_wording`: how the answer field describes the facts to add after the direct answer.
  `examples` lists kinds of fact in brackets; `general` describes them as facts from the same table
  row or section that limit or qualify the answer, with no list of kinds.
- `evidence_position`: `before_context` puts the <evidence> block first in the user message;
  `after_context` puts it right after the context, next to the question. The rest of the user message
  keeps its order.
- `closing_reminder`: true adds a short reminder (use only the pages, answer and cite each part, name
  the parts the pages do not cover) after the context and the evidence block, right before the answer
  language and the question.
- `synthesis_rule`: true adds rule 9, for questions that compare items or ask which product suits a
  use: answer from what the pages state about each item, and refuse only when no page covers any
  part. It stands after rule 8 so that rules 1 to 8 keep the numbers the PRD and the rest of the
  prompt use, and it states how it relates to rules 2, 3 and 4 (comment at `SYNTHESIS_RULE`).

Which values become the defaults is decided by measurement (docs/state.md, "Harness engineering").
"""

from __future__ import annotations

import html
import re
from collections.abc import Sequence
from typing import Any

from sfs_assistant.answer.evidence import Evidence, render_evidence
from sfs_assistant.answer.schema import WIRE_NAMES, ContextDocument, ContextPage
from sfs_assistant.config import AnswerSettings, Handoff

# Names for the language codes the assistant is likely to see. A code not listed here is given to
# the model as the bare code, which Apertus also understands.
LANGUAGE_NAMES: dict[str, str] = {
    "de": "German",
    "en": "English",
    "fr": "French",
    "it": "Italian",
    "es": "Spanish",
    "nl": "Dutch",
    "pt": "Portuguese",
    "pl": "Polish",
    "cs": "Czech",
}

# An opening or closing <page> or <document> tag inside page text would break the context structure.
_STRUCTURE_TAG = re.compile(r"<(?=\s*/?\s*(?:page|document)\b)", re.IGNORECASE)

SHORT_ID_PREFIX = "D"

# Page attribute value for a page whose text Apertus transcribed from the page image.
TRANSCRIBED_SOURCE = "image transcription"

# Field names as the model sees them (see `WIRE_NAMES` in schema.py). The prompt names every field
# by its wire name, so the instructions match the keys the model writes in all three JSON modes.
_W = WIRE_NAMES
REASONING, STATUS, HANDOFF, ANSWER, USED_PAGES, CONFIDENCE = (
    _W["reasoning"], _W["status"], _W["handoff"], _W["answer"], _W["used_pages"], _W["confidence"]
)

_RULES_HEAD = f"""\
Rules:
1. Use only the pages provided in <context>. Never use outside knowledge for facts.
2. If the pages do not contain the answer, set "{STATUS}" to "not_documented", say what information is missing, and set "{HANDOFF}" to the matching entry under "Handoff pointers". A reply saying that the maker does not supply, offer or document something is never status "answer": use "not_documented" (or "out_of_scope" under rule 3).
3. If the question is outside the documented product range, set "{STATUS}" to "out_of_scope", say what the documents cover, and set "{HANDOFF}" to the matching entry under "Handoff pointers". Kinds of question the documents never answer (prices and availability, load or design calculations for a building, products of other makers) get "not_documented" or "out_of_scope" with the matching handoff entry, also when the question is vague.
4. If the question cannot be answered without knowing which product, substrate or thickness is meant, set "{STATUS}" to "clarify" and ask for exactly the missing information; the answer is then only a short question back that names each missing item, with no product facts. A question back does not list product codes or names from the pages as examples. Check this before rule 2: a question too vague to look up gets "clarify", also when no pages were found. Pages about some product do not show that it is the product the user means: if the question does not name the product it is about, do not assume one from the pages.
5. If a product is not documented for the use asked about, say so, and list documented alternatives only if the pages show them.
6. Copy numbers and units exactly as written on the page. Never estimate, convert or invent a value, a file name or a link.
7. When two sources disagree, prefer the one with the newest date and say which edition the answer comes from.
8. "{USED_PAGES}" lists only pages that directly support the answer, as the document id (for example "D1") and the page number from <page num="...">."""

# Rule 9, added with `synthesis_rule: true`. It comes after rule 8 so that rules 1 to 8 keep their
# numbers (the PRD, the handoff line and the evidence paragraph refer to them). It states how it
# relates to rules 2 to 4: the product such a question asks for is not missing information under
# rule 4; a reply that covers some parts is status "answer" even though it names the parts no page
# covers, which rule 2's last sentence would otherwise forbid; rule 3 keeps its place (another
# maker's product stays out of scope).
SYNTHESIS_RULE = f"""\
9. A question that compares items, or asks which product suits a use, is answered from what the pages state about each item, even if no page compares them directly; the product such a question asks for is not missing information under rule 4. If the pages cover some parts of such a question, set "{STATUS}" to "answer" and name the parts they do not cover; use "not_documented" only when they cover none. Rule 3 still applies."""

_RULES_TAIL = f"""\
When the user message has an <evidence> block, its rows were located in the pages by exact match of an article number or product code from the question, each under its table's header row, with the document id and page; a value marked "(from the row above)" was taken from the nearest filled cell above in the same column. The page text in <context> stays the authority. A "Registry:" line gives the current article number for that code and size and the page it was read from; a different number for the same code and size in another document comes from another edition: answer with the registry's number and say which document it follows. Rule 7 applies to everything else.
A <page> marked source="{TRANSCRIBED_SOURCE}" was read from a scanned image and can contain misread characters. Do not state a number or code from a table on such a page as fact: tell the user which document and page holds the table. When you state anything else from such a page, say that it comes from a scanned page.
Read tables with the reading conventions given at the end of these instructions. Before you call a table value missing, check whether a convention says how to read an empty cell.
Status "answer" is only for replies whose facts come from the pages. Any status may still state facts the pages show (for example an identifier); whenever the answer states a fact from a page, cite that page in "{USED_PAGES}"."""


def rules_text(*, synthesis_rule: bool = False) -> str:
    """The rules block: rules 1 to 8, rule 9 if `synthesis_rule`, then the notes on evidence and tables."""
    head = f"{_RULES_HEAD}\n{SYNTHESIS_RULE}" if synthesis_rule else _RULES_HEAD
    return f"{head}\n\n{_RULES_TAIL}"


RULES = rules_text()

# What the reasoning field asks for, per `reasoning_style`. Neither asks the model to copy values or
# rows into the reasoning (see the module docstring); both keep the 40-word cap, since each output
# token costs time.
REASONING_INSTRUCTIONS: dict[str, str] = {
    "named": (
        "at most 40 words. First, which product, substrate or thickness the question itself names "
        '("none named" if it names none). Then the document id, page and table row or sentence the answer '
        "relies on, or why no page holds it. Do not summarise the table."
    ),
    "parts": (
        "at most 40 words. List what the question asks for, part by part (a value, a choice, a comparison, "
        'a yes or no, a list), and for each part the document id and page that answer it, or "no page". '
        "Name a missing product, substrate or thickness only if a part cannot be answered without it. "
        "Name pages; do not restate values and do not summarise the table."
    ),
}

# The sentence of the answer field on the facts to add after the direct answer, per `extras_wording`.
EXTRAS_SENTENCES: dict[str, str] = {
    "examples": (
        "After the direct answer, add at most two short sentences with the facts from the same table or "
        "section that a technician needs next (for example the range from shortest to longest, the pack unit, "
        "the other condition in the same table, or minimum tool data); never facts from another product's page."
    ),
    "general": (
        "After the direct answer, add at most two short sentences with facts from the same table row or "
        "section that limit or qualify it, such as a condition under which it holds; never facts from "
        "another product's page."
    ),
}


def output_text(*, reasoning_style: str = "named", extras_wording: str = "examples") -> str:
    """The output fields block, with the reasoning instruction and the extras sentence chosen by setting."""
    if reasoning_style not in REASONING_INSTRUCTIONS:
        raise ValueError(f"unknown reasoning_style {reasoning_style!r}; known: {sorted(REASONING_INSTRUCTIONS)}")
    if extras_wording not in EXTRAS_SENTENCES:
        raise ValueError(f"unknown extras_wording {extras_wording!r}; known: {sorted(EXTRAS_SENTENCES)}")
    return f"""\
Output fields:
- "{REASONING}": {REASONING_INSTRUCTIONS[reasoning_style]}
- "{STATUS}": one of "answer", "not_documented", "out_of_scope", "clarify".
- "{HANDOFF}": for "not_documented" and "out_of_scope", the id of the matching handoff entry; otherwise an empty string.
- "{ANSWER}": the reply to the user, short and direct, in the answer language named in the user message. {EXTRAS_SENTENCES[extras_wording]} When the question would need a long list (many products or many rows), name at most five items that answer it, say how many there are in total, and name the document and page that hold the rest. Product codes, document titles and quoted terms stay exactly as written in the pages. Do not list sources or page numbers in it; they are added from "{USED_PAGES}". Do not write the handoff pointer; it is added after the answer. For "clarify", the answer is only the question back.
- "{USED_PAGES}": every page whose facts the answer states, for any status; an empty list only when the answer states no fact from the pages.
- "{CONFIDENCE}": "high", "medium" or "low"."""


OUTPUT = output_text()

# Added with `closing_reminder: true`, after the context (and after the evidence block when that
# stands after the context), right before the answer language and the question. It does not depend
# on the question.
CLOSING_REMINDER = (
    "Use only the pages above. Answer each part of the question that they cover, cite each page you use in "
    f'"{USED_PAGES}", and name any part they do not cover. The rules for "{STATUS}" still apply.'
)

CITATION_REQUIRED_NOTE = f"""\
Note: a reply with "{STATUS}" "answer" must cite at least one page from <context> in "{USED_PAGES}", using the document id (for example "D1") and the page number shown in <page num="...">. If no page in <context> supports the answer, do not use status "answer": set "{STATUS}" to "not_documented" and say, in the answer language, that the answer could not be tied to a source page in the documents."""


def language_name(code: str) -> str:
    """English name of an ISO 639-1 code, for the prompt; the bare code if unknown."""
    key = code.strip().lower()
    name = LANGUAGE_NAMES.get(key)
    return f"{name} ({key})" if name else key


def short_id(index: int) -> str:
    """Short document id for the context position `index` (0 based): D1, D2, ..."""
    return f"{SHORT_ID_PREFIX}{index + 1}"


def _attr(value: str) -> str:
    return html.escape(value, quote=True)


def _guard(text: str) -> str:
    """Page text as it is, except that tags which would end or open a page or document are escaped."""
    return _STRUCTURE_TAG.sub("&lt;", text)


def group_pages(pages: Sequence[ContextPage]) -> list[list[ContextPage]]:
    """Group pages by page number, in order of first appearance; parts of one page in part order.

    Several chunks of one XLSX sheet share a page number and become one <page> element.
    """
    groups: dict[int, list[ContextPage]] = {}
    for page in pages:
        groups.setdefault(page.page, []).append(page)
    return [sorted(group, key=lambda item: item.part) for group in groups.values()]


def render_document(doc_short_id: str, document: ContextDocument) -> str:
    """One <document> element. Attributes whose value is null are left out."""
    attributes: list[tuple[str, str | None]] = [
        ("id", doc_short_id),
        ("title", document.title),
        ("type", document.doc_type),
        ("version", document.version),
        ("date", document.date),
        ("language", document.language),
    ]
    rendered = " ".join(f'{name}="{_attr(value)}"' for name, value in attributes if value is not None)
    lines = [f"<document {rendered}>"]
    for group in group_pages(document.pages):
        text = "\n".join(_guard(part.text) for part in group)
        # Only transcribed pages carry the attribute, so native pages cost no extra tokens.
        source = f' source="{TRANSCRIBED_SOURCE}"' if any(part.text_source == "vision" for part in group) else ""
        lines.append(f'  <page num="{group[0].page}"{source}>{text}</page>')
    lines.append("</document>")
    return "\n".join(lines)


def render_context(documents: Sequence[ContextDocument]) -> tuple[str, dict[str, int]]:
    """Context XML and the map from short id (D1, D2, ...) to real document id."""
    id_map: dict[str, int] = {}
    blocks: list[str] = []
    for index, document in enumerate(documents):
        sid = short_id(index)
        id_map[sid] = document.doc_id
        blocks.append(render_document(sid, document))
    return "\n".join(blocks), id_map


def render_handoffs(handoffs: Sequence[Handoff]) -> str:
    lines = [
        "Handoff pointers (for rules 2 and 3). Pick the entry whose condition matches the question; if none matches, "
        "use the default entry. Its pointer is added after your answer in the answer language. Never write URLs, "
        "phone numbers, e-mail addresses or file names of your own."
    ]
    for entry in handoffs:
        default = " (default)" if entry.default else ""
        lines.append(f"- {entry.id}{default}. When: {entry.applies_when} Pointer: {entry.pointer}")
    return "\n".join(lines)


def build_system_prompt(
    *,
    handoffs: Sequence[Handoff],
    domain_notes: str,
    collection_description: str,
    options: AnswerSettings | None = None,
) -> str:
    """The general system prompt: role, rules, output fields, handoffs, then the domain notes.

    `options` chooses the reasoning instruction, the extras sentence and rule 9 (module docstring);
    `None` gives the prompt of the first value of each setting.
    """
    intro = "You answer questions about technical product documents."
    if collection_description.strip():
        intro += f" The document collection contains {collection_description.strip().rstrip('.')}."
    intro += " You are given pages from these documents and one question."
    if options is None:
        rules, output = RULES, OUTPUT
    else:
        rules = rules_text(synthesis_rule=options.synthesis_rule)
        output = output_text(reasoning_style=options.reasoning_style, extras_wording=options.extras_wording)
    parts = [
        intro,
        rules,
        render_handoffs(handoffs),
        output,
    ]
    if domain_notes.strip():
        parts.append(domain_notes.strip())
    return "\n\n".join(parts)


def build_user_message(
    question: str,
    language: str,
    context_xml: str,
    *,
    citation_required_note: bool = False,
    evidence: str = "",
    options: AnswerSettings | None = None,
) -> str:
    """The user message: evidence block and context (in the order `evidence_position` gives), the
    closing reminder if `closing_reminder`, the answer language, the question, then the citation note
    of a second try. `None` options give the first value of each setting."""
    context = context_xml if context_xml else "No pages were found for this question."
    if options is not None and options.evidence_position not in ("before_context", "after_context"):
        raise ValueError(f"unknown evidence_position {options.evidence_position!r}")
    evidence_after = options is not None and options.evidence_position == "after_context"
    evidence_part = [_guard(evidence)] if evidence else []
    context_part = [f"<context>\n{context}\n</context>"]
    parts = [*context_part, *evidence_part] if evidence_after else [*evidence_part, *context_part]
    if options is not None and options.closing_reminder:
        parts.append(CLOSING_REMINDER)
    parts += [
        f"Answer language: {language_name(language)}",
        f"Question: {question.strip()}",
    ]
    if citation_required_note:
        parts.append(CITATION_REQUIRED_NOTE)
    return "\n\n".join(parts)


def build_messages(
    question: str,
    language: str,
    documents: Sequence[ContextDocument],
    *,
    handoffs: Sequence[Handoff],
    domain_notes: str,
    collection_description: str = "",
    citation_required_note: bool = False,
    evidence: Evidence | None = None,
    options: AnswerSettings | None = None,
) -> tuple[list[dict[str, Any]], dict[str, int]]:
    """Chat messages for the answering call, and the map from short id to real document id.

    `evidence` holds the registry lines and table rows found in code (answer/evidence.py); they go
    before the context, or after it with `evidence_position: after_context`. `options` are the
    answer settings that shape the prompt (module docstring); `None` gives the first value of each.
    """
    context_xml, id_map = render_context(documents)
    evidence_block = (
        render_evidence(
            evidence.rows,
            [short_id(i) for i in range(len(documents))],
            evidence.notes,
            [document.title for document in documents],
        )
        if evidence is not None
        else ""
    )
    system = build_system_prompt(
        handoffs=handoffs, domain_notes=domain_notes, collection_description=collection_description, options=options
    )
    user = build_user_message(
        question,
        language,
        context_xml,
        citation_required_note=citation_required_note,
        evidence=evidence_block,
        options=options,
    )
    return [{"role": "system", "content": system}, {"role": "user", "content": user}], id_map


__all__ = [
    "CITATION_REQUIRED_NOTE",
    "CLOSING_REMINDER",
    "EXTRAS_SENTENCES",
    "LANGUAGE_NAMES",
    "OUTPUT",
    "REASONING_INSTRUCTIONS",
    "RULES",
    "SYNTHESIS_RULE",
    "build_messages",
    "build_system_prompt",
    "build_user_message",
    "group_pages",
    "language_name",
    "output_text",
    "render_context",
    "render_document",
    "render_handoffs",
    "rules_text",
    "short_id",
]
