"""Checks on the model's reply, without a model call (PRD 9.5).

1. Citation check: a cited page counts only if that short document id and page number were in the
   context. Everything else is dropped.
2. Number check: every number with at least `answer.number_check_min_digits` digits in the answer
   must appear on a cited page. The rules, each covered by a test:
   - Digits are counted without separators: `12,5` has three digits; `6,1` has two and is not checked.
   - Decimal comma and decimal point are equal, on both sides: `12,5` matches `12.5`.
   - Apostrophes and thin or no-break spaces between groups of three digits are thousands
     separators and are dropped: `1'000` matches `1000`. A plain space and a dot are not dropped,
     because `35 300` is usually two values and `1.000` may be a decimal.
   - A range such as `300–700` or `300-700` is two numbers.
   - A number glued to a unit or a multiplication sign (`×300`, `300mm`) still counts.
   - Numbers are compared as whole tokens, so `215` is not supported by `2156413`.
   - Both `text` and `text_native` of every part of a cited page are searched.
   - A number that also appears in the question is exempt: the model repeats it, it does not invent it.
   - Citation-like numbers are exempt: a number equal to the page number of a cited page, and a
     number that appears in the title, version or date of a document in the context (for example
     an edition year or `V3.01`). These are metadata the model was shown, not values it computed.

Three more checks, each the ONE definition used both by the repairs after the model's reply
(`generate.answer_question`, behind `answer.repair_short_ids`, `answer.clarify_codes` and
`answer.unsupported_codes`) and by the count over saved runs (`eval/invariants.py`, checks 2 and 3):

3. Internal document id (`find_internal_ids`): a token `D` + 1 or 2 digits standing alone (no
   letter or digit glued to either side, no hyphen glued to a word before it). Excused: a token
   inside a product code the registry knows (`entities.find_products` over the whole text), and a
   token that stands as a whole token on a page of the context (a dimension label copied from a
   table). `repair_internal_ids` replaces the other ids that name a context document by its title.
4. Codes in an ask-back (`ask_back_codes`): registry products named in the answer whose registry
   key holds a digit (`is_code_key`; entries without digits are not codes) and that the question
   does not name (aliases resolved, sizes ignored).
   `strip_clarify_codes` removes a bracketed group or a "for example" clause holding them.
5. Unsupported codes (`unsupported_codes`): products named in the answer (same reading as 4) whose
   key is neither named in the question nor found in the text or title of a cited page.
"""

from __future__ import annotations

import re
from collections.abc import Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, Protocol

from sfs_assistant.answer.prompt import SHORT_ID_PREFIX, short_id
from sfs_assistant.answer.schema import ContextDocument, UsedPage
from sfs_assistant.retrieval.entities import ProductMention, find_products
from sfs_assistant.retrieval.normalize import normalize_code

# Digits, optionally followed by decimal parts (`.5`, `,5`) or thousands groups (`'000`, thin space 000).
_NUMBER = re.compile(r"\d+(?:[.,]\d+|['’   ]\d{3}(?!\d))*")
_THOUSANDS = re.compile(r"['’   ]")


# --------------------------------------------------------------------------- citations


def documents_by_short_id(documents: Sequence[ContextDocument]) -> dict[str, ContextDocument]:
    """Short id (D1, D2, ...) to document, in the same order the context was rendered."""
    return {short_id(index): document for index, document in enumerate(documents)}


def resolve_used_pages(
    used_pages: Sequence[UsedPage], documents: Sequence[ContextDocument]
) -> tuple[list[tuple[ContextDocument, int]], list[UsedPage]]:
    """Split the model's cited pages into valid (document, page) pairs and removed entries.

    Valid means the short id names a context document and that document contributed that page
    number. The short id is matched without surrounding spaces and case-insensitively.
    """
    by_id = documents_by_short_id(documents)
    valid: list[tuple[ContextDocument, int]] = []
    removed: list[UsedPage] = []
    for used in used_pages:
        document = by_id.get(used.doc.strip().upper())
        if document is not None and any(page.page == used.page for page in document.pages):
            valid.append((document, used.page))
        else:
            removed.append(used)
    return valid, removed


# --------------------------------------------------------------------------- numbers


def digit_count(token: str) -> int:
    return sum(char.isdigit() for char in token)


def normalise_number(token: str) -> str:
    """Thousands separators dropped, decimal comma turned into a decimal point."""
    return _THOUSANDS.sub("", token).replace(",", ".")


def extract_numbers(text: str) -> list[str]:
    """Number tokens in the text, as written."""
    return _NUMBER.findall(text)


def number_set(texts: Iterable[str | None]) -> set[str]:
    """Normalised number tokens of all texts, of any length."""
    found: set[str] = set()
    for text in texts:
        if text:
            found.update(normalise_number(token) for token in extract_numbers(text))
    return found


def cited_page_texts(valid: Sequence[tuple[ContextDocument, int]]) -> list[str]:
    """`text` and `text_native` of every part of every cited page."""
    texts: list[str] = []
    for document, page_number in valid:
        for page in document.pages:
            if page.page == page_number:
                texts.append(page.text)
                if page.text_native:
                    texts.append(page.text_native)
    return texts


def metadata_texts(documents: Sequence[ContextDocument]) -> list[str]:
    """Title, version and date of every context document."""
    texts: list[str] = []
    for document in documents:
        texts.extend(value for value in (document.title, document.version, document.date) if value)
    return texts


def unsupported_numbers(
    answer: str,
    *,
    question: str,
    valid: Sequence[tuple[ContextDocument, int]],
    documents: Sequence[ContextDocument],
    min_digits: int,
) -> list[str]:
    """Numbers in the answer (as written, unique, in order) that no cited page supports."""
    supported = number_set(cited_page_texts(valid))
    exempt = number_set([question, *metadata_texts(documents)])
    exempt.update(str(page) for _, page in valid)
    missing: list[str] = []
    for token in extract_numbers(answer):
        if digit_count(token) < min_digits:
            continue
        normalised = normalise_number(token)
        if normalised in supported or normalised in exempt or token in missing:
            continue
        missing.append(token)
    return missing


# --------------------------------------------------------------------------- product codes


class CodeLookup(Protocol):
    """What the code checks need from the registry: known keys, displays and alias resolution."""

    @property
    def product_keys(self) -> Collection[str]: ...  # registry keys and alias keys

    @property
    def displays(self) -> Mapping[str, str]: ...  # registry key -> code as written in the documents

    def resolve(self, key: str) -> str: ...  # alias key -> registry key; a registry key stays


@dataclass(frozen=True)
class ProductCodes:
    """The registry's codes and aliases, read once from a loaded `store.Index`."""

    product_keys: frozenset[str]
    aliases: Mapping[str, str] = field(default_factory=dict)  # alias key -> registry key
    displays: Mapping[str, str] = field(default_factory=dict)  # registry key -> display

    def resolve(self, key: str) -> str:
        return self.aliases.get(key, key)

    @classmethod
    def from_index(cls, index: Any, extra_aliases: Iterable[tuple[str, str]] = ()) -> ProductCodes:
        """From the index's registry and aliases, plus (alias, product) pairs not yet built into it."""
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
        )


def _letters(text: str) -> str:
    return "".join(ch for ch in text if ch.isalpha())


def written_as_code(surface: str, display: str) -> bool:
    """A code with digits always counts; a code of letters only must be written in the registry's case."""
    if any(ch.isdigit() for ch in display):
        return True
    letters = _letters(surface)
    return len(letters) >= 2 and letters == _letters(display)


def is_code_key(key: str) -> bool:
    """A registry entry counts as a product code only if its registry key holds a digit.

    Entries without any digit (abbreviations, other makers' products, material names, ordinary
    words that a document label made into entries, system names) are not read as codes by the
    checks below, so "which system do you mean: A, B or C?" stays untouched. A stricter lower
    bound for the ask-back check than reading them, accepted on 5 December 2026.
    """
    return any(ch.isdigit() for ch in key)


def named_codes(text: str, codes: CodeLookup, *, strict_case: bool) -> dict[str, str]:
    """Registry key -> surface for every product named in the text."""
    found: dict[str, str] = {}
    # `find_products` gives each product once, at its first mention. A mention not written as a
    # code is blanked out and the text read again, so a later mention written as a code is found.
    while True:
        rejected = []
        for mention in find_products(text, codes.product_keys, max_products=len(text) + 1):
            key = codes.resolve(mention.key)
            if not is_code_key(key) or (
                strict_case and not written_as_code(mention.surface, codes.displays.get(key, mention.key))
            ):
                rejected.append(mention)
                continue
            found.setdefault(key, mention.surface)
        if not rejected:
            return found
        for mention in rejected:
            text = text[: mention.start] + " " * (mention.end - mention.start) + text[mention.end :]


def code_mentions(text: str, codes: CodeLookup) -> list[tuple[str, ProductMention]]:
    """Every mention written as a code (strict reading), with its registry key, in text order.

    `find_products` returns a product once, at its first mention; every found mention is blanked
    out and the text read again until nothing more is found, so repeated mentions come out too.
    """
    found: list[tuple[str, ProductMention]] = []
    while True:
        mentions = find_products(text, codes.product_keys, max_products=len(text) + 1)
        if not mentions:
            return sorted(found, key=lambda item: item[1].start)
        for mention in mentions:
            key = codes.resolve(mention.key)
            if is_code_key(key) and written_as_code(mention.surface, codes.displays.get(key, mention.key)):
                found.append((key, mention))
            text = text[: mention.start] + " " * (mention.end - mention.start) + text[mention.end :]


def ask_back_codes(answer: str, question: str, codes: CodeLookup) -> dict[str, str]:
    """Registry key -> surface of the products the answer names and the question does not (check 4)."""
    in_question = named_codes(question, codes, strict_case=False)
    in_answer = named_codes(answer, codes, strict_case=True)
    return {key: surface for key, surface in in_answer.items() if key not in in_question}


def unsupported_codes(
    answer: str, *, question: str, valid: Sequence[tuple[ContextDocument, int]], codes: CodeLookup
) -> list[str]:
    """Surfaces of the products the answer names that neither the question nor a cited page names (check 5).

    A cited page counts with its `text`, its `text_native` and the title of its document (the page
    text is stored without the identity line, so a product sheet's own code may stand only there).
    """
    named = ask_back_codes(answer, question, codes)
    if not named:
        return []
    supported: set[str] = set()
    for text in [*cited_page_texts(valid), *dict.fromkeys(document.title for document, _ in valid)]:
        supported.update(named_codes(text, codes, strict_case=False))
    return [surface for key, surface in named.items() if key not in supported]


# --------------------------------------------------------------------------- internal document ids

# `D` + 1 or 2 digits, no letter or digit glued on either side, no hyphen glued to a word before it.
INTERNAL_ID = re.compile(rf"(?<![^\W_])(?<![^\W_]-){re.escape(SHORT_ID_PREFIX)}\d{{1,2}}(?![^\W_])")


def _whole_token(token: str, text: str) -> bool:
    return re.search(rf"(?<![^\W_]){re.escape(token)}(?![^\W_])", text) is not None


@dataclass(frozen=True)
class IdHit:
    token: str
    start: int
    end: int
    excused: bool  # inside a product code, or a whole token on a context page


def find_internal_ids(answer: str, product_keys: Collection[str], context_texts: Sequence[str]) -> list[IdHit]:
    """Every id-shaped token in the answer, in order, marked excused or not (check 3)."""
    mentions = find_products(answer, product_keys, max_products=len(answer) + 1)
    hits: list[IdHit] = []
    for match in INTERNAL_ID.finditer(answer):
        token = match.group()
        in_code = any(m.start <= match.start() and match.end() <= m.end for m in mentions)
        on_page = any(_whole_token(token, text) for text in context_texts)
        hits.append(IdHit(token, match.start(), match.end(), in_code or on_page))
    return hits


def internal_ids(answer: str, product_keys: Collection[str], context_texts: Sequence[str]) -> tuple[list[str], list[str]]:
    """(ids counted, ids excused) in the answer text, each once, in order of first appearance."""
    counted: list[str] = []
    excused: list[str] = []
    for hit in find_internal_ids(answer, product_keys, context_texts):
        target = excused if hit.excused else counted
        if hit.token not in target:
            target.append(hit.token)
    return counted, excused


def context_texts(documents: Sequence[ContextDocument]) -> list[str]:
    """`text` and `text_native` of every page of every context document."""
    return [t for document in documents for page in document.pages for t in (page.text, page.text_native) if t]


# Between two ids of one list: a comma, slash, ampersand or semicolon and/or a conjunction.
_ID_SEPARATOR = re.compile(
    r"\s*[,/&;]?\s*(?:(?:and|und|sowie|et|e|ed|or|oder|ou|o)\s+)?", re.IGNORECASE
)
_CONJUNCTION = re.compile(r"(?i)\b(and|und|sowie|et|e|ed|or|oder|ou|o)\b")
# A document noun right before an id: the title then goes in quotes ("im Dokument „Title“").
_DOCUMENT_NOUN = re.compile(r"(?i)\b(?:documents?|dokument(?:e|en|s)?|documento|documenti|doc\.)\s+$")
QUOTES: dict[str, tuple[str, str]] = {"de": ("„", "“"), "fr": ("« ", " »"), "it": ("«", "»")}
DEFAULT_QUOTES = ("“", "”")
# How far before an opening bracket the title may stand for "Title (D1)" to count as said already.
_TITLE_BEFORE_BRACKET_CHARS = 40


def _title_words(title: str, count: int) -> str:
    return r"\s+".join(re.escape(word) for word in title.split()[:count])


def _repeated_words_before(before: str, title: str) -> int:
    """Where the words right before an id that repeat the title's first words start (whole words,
    any case), most words first; `len(before)` when none do."""
    for count in range(len(title.split()), 0, -1):
        match = re.search(rf"(?<![^\W_]){_title_words(title, count)}\s+$", before, re.IGNORECASE)
        if match:
            return match.start()
    return len(before)


def _repeated_words_after(after: str, title: str) -> tuple[int, int] | None:
    """The span (in `after`) to remove when the words right after an id, after an optional comma,
    repeat the title's first words: "D1 Product Sheet V3.01" -> " Product Sheet";
    "D1, Product Sheet V3.01" -> "Product Sheet " (the comma stays: "Title, V3.01"), and the comma
    goes too when nothing but punctuation or the end follows ("D1, Product Sheet)")."""
    for count in range(len(title.split()), 0, -1):
        match = re.match(rf"(\s*,\s*|\s+)({_title_words(title, count)})(?![^\W_])", after, re.IGNORECASE)
        if match is None:
            continue
        if "," not in match.group(1):
            return match.start(1), match.end(2)
        rest = after[match.end(2) :]
        if re.match(r"\s*(?:[,;:.!?)\]]|$)", rest):
            return 0, match.end(2)
        return match.start(2), match.end(2) + len(rest) - len(rest.lstrip())
    return None


@dataclass
class IdRepair:
    text: str
    replaced: dict[str, str] = field(default_factory=dict)  # id -> title
    unknown: list[str] = field(default_factory=list)  # standalone ids that name no context document


def repair_internal_ids(
    answer: str, documents: Sequence[ContextDocument], *, product_keys: Collection[str], language: str
) -> IdRepair:
    """The answer with every counted internal id (check 3) that names a context document replaced by its title.

    Forms, each covered by a test:
    - A single id anywhere ("from D1", "D1, p. 3", "D1 S. 3", "D1 V2.0", "(D1)"): the title in its place.
    - A list of ids ("D1 and D2", "D1, D2 und D3", "D1/D2"): each id by its title; when two ids
      name documents with the same title, the title is written once, and the list is rebuilt with
      its last conjunction ("from A and A" never appears).
    - An id after a document noun ("document D1", "im Dokument D1"): the title in the quotes of
      the answer language.
    - An id next to its own title, so the title is never said twice: "D1, Sheet A" and
      "(from D1, Sheet A V2.0)" lose the id and its separator; "Sheet A, D1" and "Sheet A D1"
      lose the separator and the id; "Sheet A (D1)" and "Sheet A (D1, p. 3)" lose the id, an
      empty bracket goes with the space before it, and a separator left at the bracket's start
      goes too ("Sheet A (p. 3)"). The title is compared without regard to letter case.
    - Words around an id that repeat the first words of its title are written once (whole
      words, any case; the title itself is never translated or shortened): "(Product Sheet D1)"
      -> "(Product Sheet X-1)"; "(as per D1 Product Sheet V3.01)" -> "(as per Product Sheet X-1
      V3.01)"; "(from D1, Product Sheet V3.01)" -> "(from Product Sheet X-1, V3.01)".
    Ids that name no context document (D9 with three documents) are left and listed as unknown.
    """
    by_id = documents_by_short_id(documents)
    result = IdRepair(text=answer)
    known: list[tuple[IdHit, str]] = []
    for hit in find_internal_ids(answer, product_keys, context_texts(documents)):
        if hit.excused:
            continue
        document = by_id.get(hit.token)
        if document is None:
            if hit.token not in result.unknown:
                result.unknown.append(hit.token)
            continue
        known.append((hit, document.title))
        result.replaced.setdefault(hit.token, document.title)
    if not known:
        return result

    runs: list[list[tuple[IdHit, str]]] = []
    for item in known:
        if runs and _ID_SEPARATOR.fullmatch(answer[runs[-1][-1][0].end : item[0].start]):
            runs[-1].append(item)
        else:
            runs.append([item])

    opening, closing = QUOTES.get(language.strip().lower(), DEFAULT_QUOTES)
    edits: list[tuple[int, int, str]] = []
    for run in runs:
        start, end = run[0][0].start, run[-1][0].end
        titles = list(dict.fromkeys(title for _, title in run))
        before = answer[:start]
        if len(titles) == 1:
            # "D1, Title" or "D1 - Title": the title follows; drop the id and the separator after it.
            follows = re.match(rf"\s*[,:;–—-]?\s*(?={re.escape(titles[0])})", answer[end:], re.IGNORECASE)
            if follows:
                edits.append((start, end + follows.end(), ""))
                continue
            # "Title, D1" or "Title: D1": the title stands right before; drop the separator and the id.
            said = re.search(rf"{re.escape(titles[0])}(\s*[,:;–—-]\s*|\s+)$", before, re.IGNORECASE)
            if said:
                edits.append((said.start(1), end, ""))
                continue
        # "Title (D1)" or "Title (D1, p. 3)": the title is already said; drop the id.
        stripped_before = before.rstrip()
        if len(titles) == 1 and stripped_before.endswith(("(", "[")):
            bracket = len(stripped_before) - 1
            window = answer[max(0, bracket - len(titles[0]) - _TITLE_BEFORE_BRACKET_CHARS) : bracket].casefold()
            if titles[0].casefold() in window:
                after = answer[end:]
                close = re.match(r"\s*[)\]]", after)
                if close:  # the bracket held only the id: remove it with the space before it
                    space = len(answer[:bracket]) - len(answer[:bracket].rstrip())
                    edits.append((bracket - space, end + close.end(), ""))
                    continue
                separator = re.match(r"\s*[,;:]\s*", after)
                edits.append((start, end + (separator.end() if separator else 0), ""))
                continue
        # "(Product Sheet D1)" or "(D1 Product Sheet V3.01)" with a title that starts "Product Sheet":
        # the words that repeat the title's first words are written once.
        lead = _repeated_words_before(before, run[0][1])
        tail = _repeated_words_after(answer[end:], run[-1][1])
        if tail is not None:
            edits.append((end + tail[0], end + tail[1], ""))
        quoted = lead == start and _DOCUMENT_NOUN.search(before) is not None
        shown = [f"{opening}{title}{closing}" if quoted else title for title in titles]
        if len(titles) == len(run):  # all titles differ: each id in place, the separators kept
            for position, ((hit, _), title) in enumerate(zip(run, shown, strict=True)):
                edits.append((lead if position == 0 else hit.start, hit.end, title))
            continue
        start = lead
        if len(shown) == 1:
            edits.append((start, end, shown[0]))
            continue
        last_gap = answer[run[-2][0].end : run[-1][0].start]
        conjunction = _CONJUNCTION.search(last_gap)
        last_separator = f" {conjunction.group(1)} " if conjunction else ", "
        edits.append((start, end, ", ".join(shown[:-1]) + last_separator + shown[-1]))

    text = answer
    for edit_start, edit_end, replacement in sorted(edits, reverse=True):
        text = text[:edit_start] + replacement + text[edit_end:]
    result.text = text
    return result


# --------------------------------------------------------------------------- codes in an ask-back

# Markers that open a "for example" clause, in English, German, French and Italian.
_EXAMPLE_MARKER = re.compile(
    r"(?i)(?:for example|for instance|e\.\s?g\.|such as|"
    r"(?:wie\s+)?(?:zum Beispiel|z\.\s?B\.)|beispielsweise|bspw\.|etwa|"
    r"par exemple|p\.\s?ex\.|tel(?:le)?s? que|"
    r"(?:come\s+)?(?:ad esempio|per esempio|ad es\.|per es\.))"
    r"\s*:?\s*"
)
# The text before a marker that a removal takes along: a comma with its spaces, or spaces.
_MARKER_LEAD = re.compile(r"(?:\s*,\s*|\s+)$")
_ARTICLE = re.compile(
    r"(?i)(?:the|an?|der|die|das|den|dem|ein|eine|einen|le|la|les|l'|une?|il|lo|gli|i|uno|una|un')\s*"
)
_LIST_SEPARATOR = re.compile(r"(?i)\s*[,/;]?\s*(?:(?:or|and|oder|und|bzw\.|sowie|ou|et|oppure|o|ed|e)\s+)?")
_LIST_TAIL = re.compile(r"(?i),?\s*(?:etc\.|usw\.|ecc\.|…|\.\.\.)")
_CLAUSE_END = re.compile(r"\s*(?:[?.!;:,)\]\n]|$)")
_BRACKET_GROUP = re.compile(r"\s*(?:\([^()\[\]]*\)|\[[^()\[\]]*\])")


@dataclass
class ClarifyStrip:
    text: str
    stripped: list[str] = field(default_factory=list)  # removed pieces, as written
    left: list[str] = field(default_factory=list)  # codes the question did not name, still in the text


def _example_clauses(text: str, mentions: Sequence[ProductMention]) -> list[tuple[int, int]]:
    """Spans of "for example" clauses that hold nothing but a list of codes, with the comma before them."""
    starts = {m.start: m for m in mentions}
    spans: list[tuple[int, int]] = []
    for marker in _EXAMPLE_MARKER.finditer(text):
        lead = _MARKER_LEAD.search(text[: marker.start()])
        if lead is None or (marker.start() > 0 and text[marker.start() - 1].isalnum()):
            continue
        position = marker.end()
        items = 0
        while True:
            at = position
            if items:
                separator = _LIST_SEPARATOR.match(text, position)
                at = separator.end() if separator else position
                if at == position:
                    break
            article = _ARTICLE.match(text, at)
            if article and article.end() in starts and article.end() > at:
                at = article.end()
            mention = starts.get(at)
            if mention is None:
                break
            position = mention.end
            items += 1
        if not items:
            continue
        tail = _LIST_TAIL.match(text, position)
        if tail:
            position = tail.end()
        if not _CLAUSE_END.match(text, position):
            continue  # other words follow the codes ("for example AB-1 anchors"): not a pure list
        start = lead.start()
        if "," in lead.group() and text[position : position + 1] == ",":
            position += 1  # "Which one, e.g. AB-1, do you use?" -> "Which one do you use?"
        spans.append((start, position))
    return spans


def _broken(before: str, after: str) -> bool:
    """True when a removal left a sentence fault that was not there before."""
    if not after.strip() or not any(ch.isalpha() for ch in after):
        return True
    if "?" in before and "?" not in after:
        return True
    if re.match(r"\s*[,;:.?!)\]]", after):
        return True
    faults = (r"  ", r",\s*,", r"[(\[]\s*[)\]]", r"\s[,;]", r"[(\[]\s*[,;]")
    return any(len(re.findall(pattern, after)) > len(re.findall(pattern, before)) for pattern in faults)


def strip_clarify_codes(answer: str, question: str, codes: CodeLookup) -> ClarifyStrip:
    """The ask-back with the codes the question did not name removed where the sentence allows it.

    Removed whole: a bracketed group, `( )` or `[ ]`, that holds such a code (with the space before
    it), and a "for example" clause (English, German, French, Italian markers) that is nothing but
    a list of codes, with the comma before it (and the comma after it when the clause stood
    between two commas). A removal that would leave an empty or broken sentence (no letters, a
    lost question mark, a leading comma, empty brackets, a doubled comma or space) is not made.
    Codes that stand anywhere else stay, and are listed in `left`.
    """
    offending = ask_back_codes(answer, question, codes)
    result = ClarifyStrip(text=answer)
    if not offending:
        return result
    mentions = code_mentions(answer, codes)
    bad = [m for key, m in mentions if key in offending]
    spans: list[tuple[int, int]] = []
    for group in _BRACKET_GROUP.finditer(answer):
        if any(group.start() <= m.start and m.end <= group.end() for m in bad):
            spans.append((group.start(), group.end()))
    for start, end in _example_clauses(answer, [m for _, m in mentions]):
        if any(start <= m.start and m.end <= end for m in bad) and all(e <= start or s >= end for s, e in spans):
            spans.append((start, end))
    text = answer
    stripped: list[str] = []
    for start, end in sorted(spans, reverse=True):
        candidate = text[:start] + text[end:]
        if _broken(text, candidate):
            continue
        stripped.append(text[start:end].strip(" ,"))
        text = candidate
    result.text = text.strip()
    result.stripped = stripped[::-1]
    result.left = list(ask_back_codes(result.text, question, codes).values())
    return result


__all__ = [
    "INTERNAL_ID",
    "ClarifyStrip",
    "CodeLookup",
    "IdHit",
    "IdRepair",
    "ProductCodes",
    "ask_back_codes",
    "code_mentions",
    "context_texts",
    "find_internal_ids",
    "internal_ids",
    "is_code_key",
    "named_codes",
    "repair_internal_ids",
    "strip_clarify_codes",
    "unsupported_codes",
    "written_as_code",
    "cited_page_texts",
    "digit_count",
    "documents_by_short_id",
    "extract_numbers",
    "metadata_texts",
    "normalise_number",
    "number_set",
    "resolve_used_pages",
    "unsupported_numbers",
]
