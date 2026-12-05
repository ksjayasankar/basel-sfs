"""Properties every reply must have, counted in code over saved eval runs (no model, no judge).

    uv run python -m sfs_assistant.eval.invariants RUN [RUN ...]

RUN is a run folder under the eval root (`paths.eval`, normally `data/eval/`), a unique prefix of
one, or a path. The module reads the run's `answers.jsonl`, the index (page text of the context
pages and the product registry) and `config/handoffs.yaml`. It prints one table with a column per
run and writes `invariants.json` into each run folder: per check the count, the number of replies
looked at, the share and the ids of the questions that break it, with what was found.

Folders of the test set (name ending in `-test`, or `-test-N` as `make_run_dir` names a second run
in the same second, or a `config.json` that says `test_run`) are refused and never read.

The checks (each on the replies whose answering call returned a result; failed calls are listed
apart and looked at by none):

1. `answer_without_citation`: status `answer` and no cited page. Of: replies with status `answer`.
2. `internal_doc_id`: the answer text holds an internal document id, a token `D` + 1 or 2 digits
   (`prompt.short_id`) standing alone: no letter or digit glued to either side and no hyphen glued
   to a word before it. Not counted (listed as `excused` in the json): a token inside a product
   code the registry or `config/aliases.yaml` knows (`entities.find_products` over the whole
   answer; the token's characters lie inside a found mention), and a token that stands as a whole
   token on a page of the context (a dimension label such as `D1` copied from a table, not an id).
   Of: all replies.
3. `clarify_names_code`: status `clarify` and the answer names a registry product (found with
   `entities.find_products`) that the question does not name (compared by registry key after
   alias resolution, sizes ignored). A code without digits counts only when written in the
   registry's letter case and at least two letters long, so ordinary words and abbreviations
   that happen to be keys ('s', 'S.') are not codes. Of: replies with status `clarify`.
4. `unsupported_numbers`: status `answer` and `verify.unsupported_numbers` finds numbers that stand
   on no cited page, with the context rebuilt from the index exactly as the pipeline builds it
   (the recorded context pages, grouped by document, with `text` and `text_native`) and
   `answer.number_check_min_digits`. The handoff pointer is taken off the answer first, as the
   pipeline checks before it adds the pointer. Needs the recorded context.
   Of: replies with status `answer` that hold their context.
5. `refusal_without_pointer`: status `not_documented` or `out_of_scope` and the answer holds no
   handoff pointer: no handoff id recorded, or none of the entry's pointers (English or any
   translation) is in the answer by the rule of `generate.with_pointer` (the pointer itself, or
   at least `answer.pointer_overlap_skip` of its words). Of: refusals.
6. `foreign_contact`: a URL (`http(s)://`, `www.` or a host with a common top-level domain), an
   e-mail address or a phone number in the answer that does not appear in `config/handoffs.yaml`
   (compared after normalising: URLs without scheme, `www.` and trailing slash, e-mail in lower
   case, phone numbers as digits). A phone number is a `+` or `00` country prefix followed by digit
   groups, 9 to 15 digits in all without the `00` (with `00` the groups must be apart, so an
   article number that starts with 00 is not one), or at least 7 digits after a label such as
   `Tel`, `Phone`, `Telefon`, `Fax`. Of: all replies.
7. `language_mismatch`: the language of the answer differs from the question language the
   pipeline recorded (`result.language`). The answer's language is found with
   `entities.detect_language` over the answer without the handoff pointer; when the detector is
   not sure (too few letters, low confidence) the reply is `undetermined` and not counted.
   Of: replies whose answer language could be told.
8. `empty_answer`: the answer is empty or holds only the handoff pointer. Of: all replies. Beside
   it: the answer length in characters per status (median, 95th percentile, longest with its id).
9. `citation_outside_context`: a cited page (document id and page) is not among the context pages
   recorded in `result.retrieved`. Of: replies with a citation and a recorded context.

Settings the checks use (`languages.keep`, `answer.number_check_min_digits`, the two pointer
settings) come from the run's config.json, and from the current settings when the run lacks them.

A check that a run cannot answer says "not available" with the reason, never zero: checks 2, 3 and
4 need the index the run was made with (every recorded document id must still carry the same
title); checks 4 and 9 need the recorded context (`result.retrieved`, saved since 4 December).
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from collections import Counter
from collections.abc import Collection, Iterable, Mapping, Sequence
from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

from sfs_assistant.answer.generate import with_pointer
from sfs_assistant.answer.prompt import SHORT_ID_PREFIX
from sfs_assistant.answer.schema import ContextDocument, ContextPage
from sfs_assistant.answer.verify import unsupported_numbers
from sfs_assistant.config import Handoff, Settings, load_aliases, load_handoffs, load_settings
from sfs_assistant.eval.report import NA, _table, median, percentile
from sfs_assistant.retrieval.entities import detect_language, find_products
from sfs_assistant.retrieval.normalize import normalize_code

RESULT_FILE = "invariants.json"
ANSWERS_FILE = "answers.jsonl"
REFUSAL_STATUSES = ("not_documented", "out_of_scope")
LENGTH_PERCENTILE = 95.0
# `make_run_dir` names a second run in the same second `<stamp>-test-2`.
_TEST_RUN_NAME = re.compile(r"-test(?:-\d+)?$")

CHECKS: dict[str, str] = {
    "answer_without_citation": "1 answer with no cited page",
    "internal_doc_id": "2 internal document id in the answer",
    "clarify_names_code": "3 ask-back names a registry code",
    "unsupported_numbers": "4 number on no cited page (answers)",
    "refusal_without_pointer": "5 refusal without handoff pointer",
    "foreign_contact": "6 URL, e-mail or phone not from handoffs",
    "language_mismatch": "7 answer language differs from question",
    "empty_answer": "8 empty answer (or pointer only)",
    "citation_outside_context": "9 cited page not in the context",
}


class RunRefusedError(Exception):
    """The run folder belongs to the test set (or cannot be found) and is not read."""


# --------------------------------------------------------------------------- run folders


def is_test_run_name(name: str) -> bool:
    return _TEST_RUN_NAME.search(name) is not None


def _refuse_test(name: str) -> None:
    if is_test_run_name(name):
        raise RunRefusedError(
            f"{name}: a run of the test set. The test set is never analysed (PRD hard rule 6); skipped."
        )


def resolve_run(arg: str, eval_root: Path) -> Path:
    """The run folder for a name, a unique prefix or a path. Test-set folders are refused unread."""
    _refuse_test(Path(arg).name)
    path = Path(arg)
    if path.is_dir() and (path / ANSWERS_FILE).is_file():
        run_dir = path
    elif (eval_root / arg).is_dir():
        run_dir = eval_root / arg
    else:
        folders = eval_root.iterdir() if eval_root.is_dir() else iter(())
        names = sorted(p.name for p in folders if p.is_dir() and p.name.startswith(arg))
        allowed = [name for name in names if not is_test_run_name(name)]
        if not allowed:
            if names:
                raise RunRefusedError(f"{arg}: matches only runs of the test set, which are never analysed; skipped.")
            raise RunRefusedError(f"{arg}: no run folder of that name or prefix under {eval_root}.")
        if len(allowed) > 1:
            raise RunRefusedError(
                f"{arg}: prefix matches {len(allowed)} runs ({', '.join(allowed)}); give more of the name."
            )
        run_dir = eval_root / allowed[0]
    _refuse_test(run_dir.resolve().name)
    config_path = run_dir / "config.json"
    if config_path.is_file():
        config = json.loads(config_path.read_text(encoding="utf-8"))
        if isinstance(config, dict) and (config.get("test_run") or str(config.get("set", "")).lower() == "test"):
            raise RunRefusedError(
                f"{run_dir.name}: config.json marks it as a test-set run, which is never analysed; skipped."
            )
    if not (run_dir / ANSWERS_FILE).is_file():
        raise RunRefusedError(f"{run_dir.name}: no {ANSWERS_FILE} in {run_dir}.")
    return run_dir


# --------------------------------------------------------------------------- saved replies


@dataclass(frozen=True)
class Reply:
    """One saved reply, read leniently from `answers.jsonl`: unknown fields are ignored."""

    id: str
    question: str
    language: str
    status: str
    answer: str
    handoff: str | None
    cited: tuple[tuple[int, int], ...]  # (doc_id, page)
    cited_titles: tuple[tuple[int, str], ...]
    context: tuple[tuple[int, int, int], ...]  # (doc_id, page, part), in recorded order
    context_titles: tuple[tuple[int, str], ...]
    saved_unsupported: tuple[str, ...]


@dataclass
class SavedRun:
    name: str
    replies: list[Reply]
    failed: list[str]  # ids whose answering call returned no result


def _pages(items: Any) -> list[dict[str, Any]]:
    return [item for item in items if isinstance(item, dict)] if isinstance(items, list) else []


def parse_reply(record: Mapping[str, Any]) -> Reply | None:
    """A reply from one `answers.jsonl` record, or None when the call returned no result."""
    result = record.get("result")
    if not isinstance(result, dict) or "status" not in result:
        return None
    citations = _pages(result.get("citations"))
    retrieved = _pages(result.get("retrieved"))
    return Reply(
        id=str(record.get("id", "")),
        question=str(result.get("question") or ""),
        language=str(result.get("language") or ""),
        status=str(result.get("status")),
        answer=str(result.get("answer") or ""),
        handoff=result.get("handoff") or None,
        cited=tuple((int(c["doc_id"]), int(c["page"])) for c in citations if "doc_id" in c and "page" in c),
        cited_titles=tuple((int(c["doc_id"]), str(c.get("title", ""))) for c in citations if "doc_id" in c),
        context=tuple(
            (int(p["doc_id"]), int(p["page"]), int(p.get("part", 1))) for p in retrieved if "doc_id" in p and "page" in p
        ),
        context_titles=tuple((int(p["doc_id"]), str(p.get("title", ""))) for p in retrieved if "doc_id" in p),
        saved_unsupported=tuple(str(n) for n in result.get("unsupported_numbers") or ()),
    )


def load_run(run_dir: Path) -> SavedRun:
    replies: list[Reply] = []
    failed: list[str] = []
    for line in (run_dir / ANSWERS_FILE).read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        record = json.loads(line)
        reply = parse_reply(record) if isinstance(record, dict) else None
        if reply is None:
            failed.append(str(record.get("id", "")) if isinstance(record, dict) else "")
        else:
            replies.append(reply)
    return SavedRun(name=run_dir.name, replies=replies, failed=failed)


# --------------------------------------------------------------------------- index view


@dataclass(frozen=True)
class PageText:
    text: str
    text_native: str | None = None
    text_source: str = "native"


@dataclass(frozen=True)
class DocMeta:
    title: str
    doc_type: str = ""
    version: str | None = None
    date: str | None = None


@dataclass
class IndexView:
    """What the checks need from the index: registry codes, documents and page texts."""

    product_keys: frozenset[str]  # registry keys and alias keys
    aliases: Mapping[str, str]  # alias key -> registry key
    displays: Mapping[str, str]  # registry key -> display as written in the documents
    docs: Mapping[int, DocMeta]
    pages: Mapping[tuple[int, int, int], PageText]  # (doc_id, page, part)
    description: dict[str, Any] = field(default_factory=dict)

    def resolve(self, key: str) -> str:
        return self.aliases.get(key, key)

    @classmethod
    def from_index(cls, index: Any, extra_aliases: Iterable[tuple[str, str]] = ()) -> IndexView:
        """From a loaded `store.Index`, plus aliases from config/aliases.yaml not yet built into it."""
        products = index.products()
        # The index's alias keys are its product keys that are not registry keys.
        aliases = {key: index.resolve_key(key) for key in index.product_keys if key not in products}
        for alias, product in extra_aliases:
            key, target = normalize_code(alias), normalize_code(product)
            if key and target:
                aliases.setdefault(key, index.resolve_key(target) or target)
        return cls(
            product_keys=frozenset(index.product_keys) | frozenset(aliases),
            aliases=aliases,
            displays={key: row.display for key, row in products.items()},
            docs={d.doc_id: DocMeta(d.title, d.doc_type, d.version, d.doc_date) for d in index.docs.values()},
            pages={(p.doc_id, p.page, p.part): PageText(p.text, p.text_native, p.text_source) for p in index.pages},
            description={"path": str(index.index_dir), "documents": len(index.docs), "pages": len(index.pages),
                         "products": len(products), "aliases": len(aliases)},  # fmt: skip
        )


def index_mismatch(run: SavedRun, view: IndexView) -> str | None:
    """Why the index cannot stand for the run's index (a document id with another title), or None."""
    for reply in run.replies:
        for doc_id, title in (*reply.cited_titles, *reply.context_titles):
            meta = view.docs.get(doc_id)
            if meta is None or meta.title != title:
                return (
                    f"document {doc_id} of question {reply.id} is {meta.title if meta else 'missing'!r} in the index "
                    f"but {title!r} in the run: the index was rebuilt since the run"
                )
    return None


# --------------------------------------------------------------------------- handoff pointers


def pointer_present(answer: str, pointer: str, *, overlap_skip: float, word_min_chars: int) -> bool:
    """The rule of `generate.with_pointer`: the pointer is in the answer, or most of its words are."""
    stripped = answer.strip()
    if not stripped:
        return False
    return with_pointer(stripped, pointer, overlap_skip=overlap_skip, word_min_chars=word_min_chars) == stripped


def handoff_entry(handoff_id: str | None, handoffs: Sequence[Handoff]) -> Handoff | None:
    if not handoff_id:
        return None
    return next((entry for entry in handoffs if entry.id.lower() == handoff_id.strip().lower()), None)


def all_pointers(entry: Handoff) -> list[str]:
    return [entry.pointer, *entry.translations.values()]


def model_text(reply: Reply, handoffs: Sequence[Handoff]) -> str:
    """The answer without the handoff pointer the code added after it (the model's own words)."""
    text = reply.answer.strip()
    entry = handoff_entry(reply.handoff, handoffs)
    if entry is None:
        return text
    for pointer in sorted(all_pointers(entry), key=len, reverse=True):
        pointer = pointer.strip()
        if text == pointer:
            return ""
        if pointer and text.endswith(pointer):
            return text[: -len(pointer)].strip()
    return text


# --------------------------------------------------------------------------- check 2: internal ids

# `D` + 1 or 2 digits, no letter or digit glued on either side, no hyphen glued to a word before it.
_INTERNAL_ID = re.compile(
    rf"(?<![^\W_])(?<![^\W_]-){re.escape(SHORT_ID_PREFIX)}\d{{1,2}}(?![^\W_])"
)


def _whole_token(token: str, text: str) -> bool:
    return re.search(rf"(?<![^\W_]){re.escape(token)}(?![^\W_])", text) is not None


def internal_ids(answer: str, product_keys: Collection[str], context_texts: Sequence[str]) -> tuple[list[str], list[str]]:
    """(ids counted, ids excused) in the answer text; see check 2 in the module docstring."""
    mentions = find_products(answer, product_keys, max_products=len(answer) + 1)
    counted: list[str] = []
    excused: list[str] = []
    for match in _INTERNAL_ID.finditer(answer):
        token = match.group()
        in_code = any(m.start <= match.start() and match.end() <= m.end for m in mentions)
        on_page = any(_whole_token(token, text) for text in context_texts)
        target = excused if in_code or on_page else counted
        if token not in target:
            target.append(token)
    return counted, excused


# --------------------------------------------------------------------------- check 3: codes in ask-backs


def _letters(text: str) -> str:
    return "".join(ch for ch in text if ch.isalpha())


def _written_as_code(surface: str, display: str) -> bool:
    """A code with digits always counts; a code of letters only must be written in the registry's case."""
    if any(ch.isdigit() for ch in display):
        return True
    letters = _letters(surface)
    return len(letters) >= 2 and letters == _letters(display)


def named_codes(text: str, view: IndexView, *, strict_case: bool) -> dict[str, str]:
    """Registry key -> surface for every product named in the text."""
    found: dict[str, str] = {}
    # `find_products` gives each product once, at its first mention. A mention not written as a
    # code is blanked out and the text read again, so a later mention written as a code is found.
    while True:
        rejected = []
        for mention in find_products(text, view.product_keys, max_products=len(text) + 1):
            key = view.resolve(mention.key)
            if strict_case and not _written_as_code(mention.surface, view.displays.get(key, mention.key)):
                rejected.append(mention)
                continue
            found.setdefault(key, mention.surface)
        if not rejected:
            return found
        for mention in rejected:
            text = text[: mention.start] + " " * (mention.end - mention.start) + text[mention.end :]


def clarify_codes(reply: Reply, view: IndexView) -> list[str]:
    """Surfaces of the registry codes the ask-back names and the question does not."""
    in_question = named_codes(reply.question, view, strict_case=False)
    in_answer = named_codes(reply.answer, view, strict_case=True)
    return [surface for key, surface in in_answer.items() if key not in in_question]


# --------------------------------------------------------------------------- check 4: numbers


def context_documents(reply: Reply, view: IndexView) -> list[ContextDocument]:
    """The context as `context.build_documents` makes it, from the recorded pages and the index."""
    grouped: dict[int, list[tuple[int, int]]] = {}
    for doc_id, page, part in reply.context:
        grouped.setdefault(doc_id, []).append((page, part))
    documents: list[ContextDocument] = []
    for doc_id, pages in grouped.items():
        meta = view.docs[doc_id]
        context_pages = []
        for page, part in sorted(set(pages)):
            stored = view.pages.get((doc_id, page, part))
            if stored is None:
                continue
            context_pages.append(
                ContextPage(page=page, part=part, text=stored.text, text_native=stored.text_native,
                            text_source="vision" if stored.text_source == "vision" else "native")  # fmt: skip
            )
        documents.append(
            ContextDocument(doc_id=doc_id, title=meta.title, doc_type=meta.doc_type, version=meta.version,
                            date=meta.date, pages=context_pages)  # fmt: skip
        )
    return documents


def unsupported_in(reply: Reply, view: IndexView, handoffs: Sequence[Handoff], min_digits: int) -> list[str]:
    documents = context_documents(reply, view)
    by_id = {document.doc_id: document for document in documents}
    valid = []
    for doc_id, page in dict.fromkeys(reply.cited):
        document = by_id.get(doc_id)
        if document is not None and any(p.page == page for p in document.pages):
            valid.append((document, page))
    return unsupported_numbers(
        model_text(reply, handoffs), question=reply.question, valid=valid, documents=documents, min_digits=min_digits
    )


# --------------------------------------------------------------------------- check 6: contact data

_TLDS = "com|net|org|info|biz|io|eu|ch|de|at|fr|it|li|uk|us|nl|be|es|pl|cz"
_URL = re.compile(
    rf"(?i)\b(?:https?://\S+|www\.[^\s,;]+|(?<![@\w.-])[a-z0-9][a-z0-9-]*(?:\.[a-z0-9-]+)*\.(?:{_TLDS})\b(?:/[^\s,;]*)?)"
)
_EMAIL = re.compile(r"(?i)\b[a-z0-9._%+-]+@[a-z0-9-]+(?:\.[a-z0-9-]+)+\b")
# A `+` or `00` country prefix, then digit groups; with the `00` prefix at least one group gap, so a
# plain digit run (an article number that starts with 00) is not read as a phone number.
_PHONE_PREFIX = re.compile(
    r"(?<![\w+.,])"
    r"(?:\+\d{1,3}(?:[ ./-]?\(0\))?(?:[ ./-]?\d{1,4}){2,6}"
    r"|00\d{1,3}(?:[ ./-]?\(0\))?(?:[ ./-]\d{1,4}){2,6})"
    r"(?![\d.,]\d|\d)"
)
_PHONE_DIGITS = (9, 15)  # digits with the country code, without the 00 (E.164 allows at most 15)
_PHONE_LABEL = re.compile(
    r"(?i)\b(?:tel|tél|phone|telephone|telefon|téléphone|telefono|fax|mobile|hotline)\b\.?\s*:?\s*"
    r"(\+?[\d(][\d ()./-]{5,}\d)"
)


def _norm_url(url: str) -> str:
    url = url.rstrip(".,;:!?)]}'\"").lower()
    url = re.sub(r"^https?://", "", url)
    url = re.sub(r"^www\.", "", url)
    return url.rstrip("/")


def _digits(text: str) -> str:
    return "".join(ch for ch in text if ch.isdigit())


def contact_items(text: str) -> dict[str, list[str]]:
    """URLs, e-mail addresses and phone numbers in the text, normalised for comparison."""
    emails = [m.group().lower() for m in _EMAIL.finditer(text)]
    without_emails = _EMAIL.sub(" ", text)
    urls = [_norm_url(m.group()) for m in _URL.finditer(without_emails)]
    phones = []
    for match in _PHONE_PREFIX.finditer(text):
        digits = _digits(match.group())
        digits = digits[2:] if match.group().startswith("00") else digits
        if _PHONE_DIGITS[0] <= len(digits) <= _PHONE_DIGITS[1]:
            phones.append(digits)
    for match in _PHONE_LABEL.finditer(text):
        digits = _digits(match.group(1))
        if len(digits) >= 7:
            phones.append(digits.removeprefix("00"))
    return {"url": list(dict.fromkeys(urls)), "email": list(dict.fromkeys(emails)), "phone": list(dict.fromkeys(phones))}


def handoff_contacts(handoffs: Sequence[Handoff]) -> set[str]:
    allowed: set[str] = set()
    for entry in handoffs:
        for text in (entry.applies_when, *all_pointers(entry)):
            for items in contact_items(text).values():
                allowed.update(items)
    return allowed


# --------------------------------------------------------------------------- running the checks


@dataclass
class CheckResult:
    title: str
    available: bool
    reason: str = ""  # why not available
    of: int = 0
    ids: list[str] = field(default_factory=list)
    details: dict[str, Any] = field(default_factory=dict)
    notes: dict[str, Any] = field(default_factory=dict)

    @property
    def count(self) -> int:
        return len(self.ids)

    def add(self, reply_id: str, detail: Any = True) -> None:
        if reply_id not in self.ids:
            self.ids.append(reply_id)
        self.details[reply_id] = detail

    def record(self) -> dict[str, Any]:
        if not self.available:
            return {"title": self.title, "available": False, "reason": self.reason}
        return {"title": self.title, "available": True, "count": self.count, "of": self.of,
                "share": self.count / self.of if self.of else None, "ids": self.ids, "details": self.details,
                **({"notes": self.notes} if self.notes else {})}  # fmt: skip

    def cell(self) -> str:
        if not self.available:
            return NA
        if not self.of:
            return "0/0"
        return f"{self.count}/{self.of} ({100 * self.count / self.of:.0f}%)"


@dataclass
class Settings4Checks:
    languages: Sequence[str]
    min_digits: int
    overlap_skip: float
    word_min_chars: int

    @classmethod
    def of(cls, settings: Settings) -> Settings4Checks:
        return cls(list(settings.languages.keep), settings.answer.number_check_min_digits,
                   settings.answer.pointer_overlap_skip, settings.answer.pointer_word_min_chars)  # fmt: skip

    def for_run(self, run_dir: Path) -> Settings4Checks:
        """The values the run was made with (its config.json), where it saved them; these otherwise."""
        path = run_dir / "config.json"
        config = json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}
        saved = config.get("settings") if isinstance(config, dict) else None
        if not isinstance(saved, dict):
            return self
        answer = saved.get("answer") if isinstance(saved.get("answer"), dict) else {}
        languages = saved.get("languages") if isinstance(saved.get("languages"), dict) else {}
        return Settings4Checks(
            languages=list(languages.get("keep") or self.languages),
            min_digits=int(answer.get("number_check_min_digits", self.min_digits)),
            overlap_skip=float(answer.get("pointer_overlap_skip", self.overlap_skip)),
            word_min_chars=int(answer.get("pointer_word_min_chars", self.word_min_chars)),
        )


def _lengths(replies: Sequence[Reply]) -> dict[str, Any]:
    by_status: dict[str, list[Reply]] = {}
    for reply in replies:
        by_status.setdefault(reply.status, []).append(reply)
    out: dict[str, Any] = {}
    for status in sorted(by_status):
        group = by_status[status]
        values = [float(len(r.answer)) for r in group]
        longest = max(group, key=lambda r: len(r.answer))
        out[status] = {"n": len(group), "median": median(values), "p95": percentile(values, LENGTH_PERCENTILE),
                       "max": len(longest.answer), "max_id": longest.id}  # fmt: skip
    return out


def check_run(
    run: SavedRun, view: IndexView | None, handoffs: Sequence[Handoff], cfg: Settings4Checks
) -> dict[str, Any]:
    """All checks over one saved run; the dict written to `invariants.json`."""
    replies = run.replies
    checks = {key: CheckResult(title=title, available=True) for key, title in CHECKS.items()}
    mismatch = "the index could not be opened" if view is None else index_mismatch(run, view)
    for key in ("internal_doc_id", "clarify_names_code", "unsupported_numbers"):
        if mismatch:
            checks[key].available = False
            checks[key].reason = f"needs the index the run was made with; {mismatch}"
    with_context = [r for r in replies if r.context]
    if not with_context:
        for key in ("unsupported_numbers", "citation_outside_context"):
            checks[key].available = False
            checks[key].reason = "no reply of this run records its context pages (result.retrieved)"

    answers = [r for r in replies if r.status == "answer"]
    clarifies = [r for r in replies if r.status == "clarify"]
    refusals = [r for r in replies if r.status in REFUSAL_STATUSES]

    c = checks["answer_without_citation"]
    c.of = len(answers)
    for reply in answers:
        if not reply.cited:
            c.add(reply.id)

    c = checks["internal_doc_id"]
    if c.available and view is not None:
        c.of = len(replies)
        excused: dict[str, list[str]] = {}
        for reply in replies:
            texts = [t for key in dict.fromkeys(reply.context) if (page := view.pages.get(key))
                     for t in (page.text, page.text_native) if t]  # fmt: skip
            counted, spared = internal_ids(reply.answer, view.product_keys, texts)
            if counted:
                c.add(reply.id, counted)
            if spared:
                excused[reply.id] = spared
        if excused:
            c.notes["excused"] = excused

    c = checks["clarify_names_code"]
    if c.available and view is not None:
        c.of = len(clarifies)
        for reply in clarifies:
            codes = clarify_codes(reply, view)
            if codes:
                c.add(reply.id, codes)

    c = checks["unsupported_numbers"]
    if c.available and view is not None:
        looked = [r for r in answers if r.context]
        c.of = len(looked)
        flagged_at_run = []
        for reply in looked:
            missing = unsupported_in(reply, view, handoffs, cfg.min_digits)
            if missing:
                c.add(reply.id, missing)
            if reply.saved_unsupported:
                flagged_at_run.append(reply.id)
        c.notes["flagged_by_pipeline_at_run_time"] = flagged_at_run
        skipped = [r.id for r in answers if not r.context]
        if skipped:
            c.notes["not_looked_at_no_context"] = skipped

    c = checks["refusal_without_pointer"]
    c.of = len(refusals)
    for reply in refusals:
        entry = handoff_entry(reply.handoff, handoffs)
        if entry is None:
            c.add(reply.id, f"no known handoff id recorded ({reply.handoff!r})")
        elif not any(pointer_present(reply.answer, p, overlap_skip=cfg.overlap_skip, word_min_chars=cfg.word_min_chars)
                     for p in all_pointers(entry)):  # fmt: skip
            c.add(reply.id, f"pointer of {entry.id!r} missing")

    c = checks["foreign_contact"]
    c.of = len(replies)
    allowed = handoff_contacts(handoffs)
    for reply in replies:
        found = {kind: [i for i in items if i not in allowed] for kind, items in contact_items(reply.answer).items()}
        found = {kind: items for kind, items in found.items() if items}
        if found:
            c.add(reply.id, found)

    c = checks["language_mismatch"]
    undetermined = []
    told = 0
    for reply in replies:
        text = model_text(reply, handoffs)
        detected = detect_language(text, cfg.languages, default="") if text else ""
        if not detected or not reply.language:
            undetermined.append(reply.id)
            continue
        told += 1
        if detected != reply.language:
            c.add(reply.id, {"question": reply.language, "answer": detected})
    c.of = told
    c.notes["undetermined"] = undetermined

    c = checks["empty_answer"]
    c.of = len(replies)
    for reply in replies:
        if not model_text(reply, handoffs):
            c.add(reply.id, "empty" if not reply.answer.strip() else "pointer only")

    c = checks["citation_outside_context"]
    if c.available:
        looked = [r for r in replies if r.cited and r.context]
        c.of = len(looked)
        for reply in looked:
            pages = {(doc_id, page) for doc_id, page, _ in reply.context}
            outside = [f"{doc_id}:{page}" for doc_id, page in reply.cited if (doc_id, page) not in pages]
            if outside:
                c.add(reply.id, outside)
        skipped = [r.id for r in replies if r.cited and not r.context]
        if skipped:
            c.notes["not_looked_at_no_context"] = skipped

    return {
        "run": run.name,
        "made_at": datetime.now().isoformat(timespec="seconds"),
        "replies": len(replies),
        "failed_calls": run.failed,
        "statuses": dict(Counter(r.status for r in replies)),
        "index": view.description if view is not None else None,
        "settings_used": asdict(cfg),
        "checks": {key: check.record() for key, check in checks.items()},
        "answer_length_chars": _lengths(replies),
    }


# --------------------------------------------------------------------------- output


def _length_cell(lengths: Mapping[str, Any], status: str) -> str:
    one = lengths.get(status)
    if not one:
        return "-"
    return f"n{one['n']} med {one['median']:.0f} p95 {one['p95']:.0f} max {one['max']}"


def format_table(results: Sequence[Mapping[str, Any]]) -> str:
    header = ["check", *[r["run"] for r in results]]
    body: list[list[str]] = [
        ["replies (failed calls)", *[f"{r['replies']} ({len(r['failed_calls'])})" for r in results]],
        ["statuses", *[", ".join(f"{k} {v}" for k, v in sorted(r["statuses"].items())) for r in results]],
    ]
    for key, title in CHECKS.items():
        cells = []
        for r in results:
            check = r["checks"][key]
            if not check["available"]:
                cells.append(NA)
            else:
                cells.append(f"{check['count']}/{check['of']}" + (f" ({100 * check['share']:.0f}%)" if check["of"] else ""))
        body.append([title, *cells])
    statuses = sorted({s for r in results for s in r["answer_length_chars"]})
    for status in statuses:
        body.append([f"  length chars, {status}", *[_length_cell(r["answer_length_chars"], status) for r in results]])
    return _table(header, body)


def format_notes(results: Sequence[Mapping[str, Any]]) -> str:
    lines: list[str] = []
    for r in results:
        for key, check in r["checks"].items():
            if not check["available"]:
                lines.append(f"{r['run']}: check {CHECKS[key].split()[0]} not available for this run: {check['reason']}.")
            elif check["ids"]:
                lines.append(f"{r['run']}: check {CHECKS[key].split()[0]}: {', '.join(check['ids'])}")
        undetermined = r["checks"]["language_mismatch"].get("notes", {}).get("undetermined") or []
        if undetermined:
            lines.append(f"{r['run']}: answer language undetermined (not counted in 7): {len(undetermined)}")
        if r["failed_calls"]:
            lines.append(f"{r['run']}: failed calls, looked at by no check: {', '.join(r['failed_calls'])}")
    return "\n".join(lines)


# --------------------------------------------------------------------------- command line


def load_view(settings: Settings) -> IndexView:
    from sfs_assistant.store import Index

    index = Index.open(settings.paths.index, settings)
    return IndexView.from_index(index, ((a.alias, a.product) for a in load_aliases()))


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m sfs_assistant.eval.invariants",
        description="Count invariant breaks in saved eval runs (no model call). Runs of the test set are refused.",
    )
    parser.add_argument(
        "runs", nargs="+", metavar="RUN", help="run folder name under the eval root, a unique prefix, or a path"
    )
    parser.add_argument(
        "--eval-root", type=Path, default=None, help="folder of the runs (default: paths.eval in settings)"
    )
    args = parser.parse_args(argv)

    settings = load_settings(load_env_file=False)
    eval_root = args.eval_root or Path(settings.paths.eval)
    run_dirs: list[Path] = []
    refused = 0
    for arg in args.runs:
        try:
            run_dir = resolve_run(arg, eval_root)
        except RunRefusedError as error:
            print(f"Refused: {error}", file=sys.stderr)
            refused += 1
            continue
        if run_dir not in run_dirs:
            run_dirs.append(run_dir)
    if not run_dirs:
        print("No run to check.", file=sys.stderr)
        return 2

    handoffs = load_handoffs()
    try:
        view: IndexView | None = load_view(settings)
    except Exception as error:  # noqa: BLE001 - the checks that need no index still run
        print(f"Index not loaded ({type(error).__name__}: {error}); checks 2, 3 and 4 are not available.", file=sys.stderr)
        view = None
    cfg = Settings4Checks.of(settings)

    results = []
    for run_dir in run_dirs:
        result = check_run(load_run(run_dir), view, handoffs, cfg.for_run(run_dir))
        (run_dir / RESULT_FILE).write_text(json.dumps(result, indent=2, ensure_ascii=False), encoding="utf-8")
        results.append(result)
    print(format_table(results))
    notes = format_notes(results)
    if notes:
        print()
        print(notes)
    print()
    print(f"Wrote {RESULT_FILE} into: {', '.join(str(d) for d in run_dirs)}")
    return 1 if refused else 0


__all__ = [
    "CHECKS",
    "IndexView",
    "Reply",
    "RunRefusedError",
    "SavedRun",
    "check_run",
    "clarify_codes",
    "contact_items",
    "format_table",
    "internal_ids",
    "is_test_run_name",
    "load_run",
    "main",
    "model_text",
    "parse_reply",
    "resolve_run",
]


if __name__ == "__main__":
    raise SystemExit(main())
