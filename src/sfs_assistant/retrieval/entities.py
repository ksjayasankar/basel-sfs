"""Read a question without a model call (PRD section 9.1).

Finds product codes, article numbers and glossary terms in a question and
detects its language. All product knowledge (registry keys, article numbers,
glossary) is passed in by the caller; this module holds only general rules.
"""

from __future__ import annotations

import re
import threading
import unicodedata
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING

from sfs_assistant.retrieval.normalize import (
    _TRADEMARK_SIGNS,
    normalize_code,
    split_infix_variant,
    split_size_after_letter,
    split_variant,
)

if TYPE_CHECKING:
    from lingua import LanguageDetector


@dataclass(frozen=True)
class ProductMention:
    key: str  # the registry key that matched
    variant: str | None  # trailing size if one was written, e.g. '300'
    surface: str  # the text as written in the question
    start: int  # character offsets in the question
    end: int


# --- products -----------------------------------------------------------------

# An atom is a maximal run of letters and digits. Codes are built from atoms
# joined by short connectors, so a span of consecutive atoms is a candidate.
_ATOM = re.compile(r"[^\W_]+")

# Connectors that may join two atoms inside one code: spaces (not line breaks),
# slashes, multiplication signs and the dash family (hyphen-minus, hyphen,
# non-breaking hyphen, figure dash, en dash, em dash, minus sign). At most three
# characters, so ' × ' and ' / ' are allowed but longer gaps break the span.
_CONNECTOR_GAP = re.compile(r"[ \t   /×*∗\-‐‑‒–—−]{1,3}")

# A decimal separator joins two atoms only when it sits directly between digits.
_DECIMAL_GAP = re.compile(r"[,._]")

# Multiplication signs that may stand between two numbers of one code ('82 × 40').
_TIMES_SIGNS = frozenset("×*∗")

# The size marker before a trailing number, as written: a multiplication sign, or
# a letter x that does not follow a letter directly ('R50-LN×100', 'R50-LN x100').
_WRITTEN_SIZE_MARKER = re.compile(r"(?:[×*∗]|(?<![^\W\d_])[xX])\s*\d+(?:[,._]\d+)?$")

# A letter x glued to the letter before it, then a trailing number: 'R50-LNx100'.
# Such an x may be the size marker or the last letter of a code ('SP-70-DX100');
# the registry decides (see `_resolve_span`). The group holds any space after the x.
_GLUED_X_BEFORE_NUMBER = re.compile(r"(?<=[^\W\d_])[xX](\s*)\d+(?:[,._]\d+)?$")

# A letter after a size with whitespace between them, at the end of a span: '120 e', '120 - e'.
_LETTER_APART_FROM_SIZE = re.compile(r"\d[^\w]*\s[^\w]*[^\W\d_]$")

# Longest code we try to assemble, counted in atoms ('IF/IG-C-82×40×100' has 6).
_MAX_ATOMS_PER_SPAN = 8


def _atoms_can_join(text: str, left: re.Match[str], right: re.Match[str]) -> bool:
    """True when the gap between two neighbouring atoms can be inside a code."""
    gap = text[left.end() : right.start()]
    if _CONNECTOR_GAP.fullmatch(gap):
        return True
    return bool(_DECIMAL_GAP.fullmatch(gap)) and left.group()[-1].isdigit() and right.group()[0].isdigit()


def _separates_numbers(text: str, left: re.Match[str], right: re.Match[str]) -> bool:
    """True when a gap between a digit and the next digit is neither a multiplication sign nor a decimal point.

    Whitespace, a slash or a dash between two digits separates two numbers: in
    running text and in table rows flattened to text ('BS-6,1×300 300 2156413'),
    or in a range ('300-400'). Such a gap may sit inside a known code, but a
    size is one number and must never span it.
    """
    if not (left.group()[-1].isdigit() and right.group()[0].isdigit()):
        return False
    gap = text[left.end() : right.start()]
    return not _DECIMAL_GAP.fullmatch(gap) and not any(ch in _TIMES_SIGNS for ch in gap)


def _resolve_span(
    span_text: str,
    keys: Collection[str],
    last_cut: int | None = None,
    *,
    letter_across_space: bool = True,
    registered_sizes: Collection[tuple[str, str]] | None = None,
) -> tuple[str, str | None] | None:
    """Registry key and variant for a span, or None when the span is not a known product.

    Resolution order:
    1. The full key is known: that product, no variant. This keeps a
       registered code that ends in a size (for example 'IFIGC82X40') whole.
    2. A trailing size is split off and the base is known: base, size.
    3. A size sits before a generation letter ('FIR20X70N') and base plus
       letter is known: 'FIR20N' with variant '70'.
    4. Same shape, but only the base is known: 'FIR20' with variant '70N', so
       the generation letter is kept and two generations are never merged.
       With `letter_across_space` False, a letter written apart from the size
       ('FI-R-20×70 e') is read this way only when (base, size plus letter) is
       in `registered_sizes` (a size registered with that letter, written with
       a space); otherwise, or without `registered_sizes`, a one-letter word
       after a size ('e', 'o', 'a') is no generation letter, and the shorter
       span without it gives the product. Steps 1 and 3 still take such a
       letter, because there the registry knows the key with it.
    5. A size follows a code that ends in a letter ('R50LNX100') and that code
       is known: 'R50LN' with variant '100'. Last, because the letter 'X' is
       also an ordinary letter in codes, so steps 1 to 4 always win. When the
       x is written as a sign or apart from the letters ('R50-LN×100',
       'R50-LN x100'), a known code before it is enough. When the x is glued
       to a letter ('R50-LNx100'), it may be the last letter of a code, so the
       registry decides: if code plus 'X' is not a known key, the x is the
       size marker; if it is a known key ('SP-70-DX100' with 'SP70D' and
       'SP70DX' both known), the longer known key wins, without a size,
       because no marker was written. With a space after a glued x
       ('SP-70-DX 100') the number is not read at all, so the shorter span
       ('SP-70-DX') gives the product.

    `last_cut` is the length of the key up to the last gap in the span that
    separates two numbers (see `_separates_numbers`), or None when there is
    none. Such a gap may lie inside a known key, but never inside a size: a
    reading whose size starts before the cut is rejected.
    """
    key = normalize_code(span_text)
    if not key:
        return None
    if key in keys:
        return key, None

    def base_covers_cut(base: str) -> bool:
        return last_cut is None or last_cut <= len(base)

    base, variant = split_variant(key)
    if variant is not None and base in keys and base_covers_cut(base):
        return base, variant
    infix = split_infix_variant(key)
    if infix is not None and base_covers_cut(infix[0]):
        infix_base, size, letter = infix
        if infix_base + letter in keys:
            return infix_base + letter, size
        if infix_base in keys and (
            letter_across_space
            or not _LETTER_APART_FROM_SIZE.search(span_text)
            or (registered_sizes is not None and (infix_base, size + letter) in registered_sizes)
        ):
            return infix_base, size + letter
    after_letter = split_size_after_letter(key)
    if after_letter is None or after_letter[0] not in keys or not base_covers_cut(after_letter[0]):
        return None
    letter_base = after_letter[0]
    if _WRITTEN_SIZE_MARKER.search(span_text):
        return after_letter
    glued = _GLUED_X_BEFORE_NUMBER.search(span_text)
    if glued is None:
        return None
    if letter_base + "X" not in keys:
        return after_letter
    if not glued.group(1):
        return letter_base + "X", None
    return None


def find_products(
    text: str,
    known_keys: Collection[str],
    *,
    max_products: int = 4,
    size_letter_across_space: bool = True,
    registered_sizes: Collection[tuple[str, str]] | None = None,
) -> list[ProductMention]:
    """Products named in the question, in order of position, at most `max_products`.

    Every span of one to eight consecutive atoms joined by code connectors is
    normalised and must equal a known key exactly, or a known key plus a size
    (trailing, after a code that ends in a letter as in 'R50-LN×100', or
    written before a generation letter as in 'FI-R-20×70n'; see
    `_resolve_span`). A size is one number: numbers separated by whitespace,
    a slash or a dash are never joined into one size, so in
    'BS-6,1×300 300 2156413' the size is '300' and the numbers after it are
    not part of the mention. There is no substring or fuzzy matching, so
    ordinary words match only when they are a registry key. Where matches overlap, the longest
    span wins (the earlier one on a tie). The same (key, variant) pair is
    returned once; the same product with two different sizes gives two
    mentions, because the size matters for table lookups.

    The surface excludes punctuation around the code, so in 'RP48N.' or
    '(isofast®)' the surface is 'RP48N' or 'isofast'.

    `size_letter_across_space` (setting `retrieval.size_letter_across_space`): with False, a single letter
    written apart from the size before it is not kept in the variant when only the code without it is
    known (rule 4 of `_resolve_span`), so in 'AB-1×120 e AB-1×220' the first mention is 'AB-1×120'.
    The exception are sizes in `registered_sizes`, (key, size) pairs in the index's spelling ('90B'):
    a registered size with its letter written apart ('AB-1×90 B') keeps the letter. With True,
    `registered_sizes` is not used.
    """
    if max_products <= 0 or not text.strip():
        return []
    keys = known_keys if isinstance(known_keys, (set, frozenset)) else frozenset(known_keys)
    atoms = list(_ATOM.finditer(text))

    candidates: list[ProductMention] = []
    for i, first in enumerate(atoms):
        last_index = i
        last_cut: int | None = None
        while True:
            last = atoms[last_index]
            span_text = text[first.start() : last.end()]
            resolved = _resolve_span(
                span_text,
                keys,
                last_cut,
                letter_across_space=size_letter_across_space,
                registered_sizes=registered_sizes,
            )
            if resolved is not None:
                key, variant = resolved
                candidates.append(ProductMention(key, variant, span_text, first.start(), last.end()))
            next_index = last_index + 1
            if next_index >= len(atoms) or next_index - i >= _MAX_ATOMS_PER_SPAN:
                break
            if not _atoms_can_join(text, last, atoms[next_index]):
                break
            if _separates_numbers(text, last, atoms[next_index]):
                # No normalisation rule acts across such a gap, so the key of the
                # span so far is a prefix of every longer span's key.
                last_cut = len(normalize_code(span_text))
            last_index = next_index

    # Longest first, then earliest; keep spans that do not overlap a kept one.
    candidates.sort(key=lambda m: (-(m.end - m.start), m.start))
    kept: list[ProductMention] = []
    for mention in candidates:
        if all(mention.end <= other.start or mention.start >= other.end for other in kept):
            kept.append(mention)
    kept.sort(key=lambda m: m.start)

    result: list[ProductMention] = []
    seen: set[tuple[str, str | None]] = set()
    for mention in kept:
        identity = (mention.key, mention.variant)
        if identity in seen:
            continue
        seen.add(identity)
        result.append(mention)
        if len(result) == max_products:
            break
    return result


# --- codes that name no product -----------------------------------------------

# Shape of a product code, on its match key: two to five letters, then a number of one to four
# digits that is not part of a longer digit run. Derived from how the registry's codes look (most
# start with a short letter prefix and a short number); it leaves out one-letter prefixes (thread
# sizes, strength and corrosion classes, steel grades), numbers with units (they start with a digit),
# plain numbers and dates (no letter), and approval numbers whose digit groups join into a long run.
_CODE_SHAPE = re.compile(r"^[^\W\d_]{2,5}\d{1,4}(?!\d)")

# A code's match key is never longer than this; longer runs are not codes.
_MAX_CODE_KEY_LEN = 40

# Letters after the last digit of a key: a generation letter ('48N'), a unit glued to a number ('12MM').
_TRAILING_LETTERS = re.compile(r"(?<=\d)[^\W\d_]+$")

_ASCII_DIGITS = frozenset("0123456789")


@dataclass(frozen=True)
class CodeToken:
    surface: str  # as written in the question, without surrounding punctuation
    key: str  # match key (`normalize_code`)
    start: int
    end: int


def code_stem(key: str) -> str:
    """The key without letters after its last digit: 'RP48N' -> 'RP48', 'AB12MM' -> 'AB12'; else the key."""
    return _TRAILING_LETTERS.sub("", key)


def has_code_shape(key: str) -> bool:
    """True when a match key has the shape of a product code (see `_CODE_SHAPE`)."""
    return len(key) <= _MAX_CODE_KEY_LEN and _CODE_SHAPE.match(key) is not None


def code_shaped_tokens(text: str) -> list[CodeToken]:
    """Whitespace-free tokens of the text that are written like a product code, in order.

    A token is a run of non-space characters with punctuation around it removed. It counts when
    - its atoms are joined only by code connectors (hyphen, slash, multiplication sign, or a decimal
      separator between two digits), so 'Nr.123' or 'a@b1' are not codes;
    - its digits are ASCII digits, so '2' from 'mm²' or '½' never makes one;
    - it is not a single atom written entirely in lower case ('mm2', 'mp3'): a code written that way
      cannot be told from a unit or a word;
    - its match key has the code shape (`has_code_shape`).
    """
    found: list[CodeToken] = []
    for match in re.finditer(r"\S+", text):
        token, start = match.group(), match.start()
        left, right = 0, len(token)
        while left < right and not token[left].isalnum():
            left += 1
        while right > left and not token[right - 1].isalnum():
            right -= 1
        core = token[left:right]
        if not core or any(ch.isdigit() and ch not in _ASCII_DIGITS for ch in core):
            continue
        atoms = list(_ATOM.finditer(core))
        if not atoms or atoms[0].start() != 0 or atoms[-1].end() != len(core):
            continue
        if not all(_atoms_can_join(core, a, b) for a, b in zip(atoms, atoms[1:])):
            continue
        if len(atoms) == 1 and core.islower():
            continue
        key = normalize_code(core)
        if has_code_shape(key):
            found.append(CodeToken(core, key, start + left, start + right))
    return found


def _gap_key(gap: str, left_digit: bool, right_digit: bool, cache: dict[tuple[str, bool, bool], str]) -> str:
    """What `normalize_code` keeps of a gap between two atoms: '.', 'X' or ''."""
    slot = (gap, left_digit, right_digit)
    kept = cache.get(slot)
    if kept is None:
        kept = normalize_code(("1" if left_digit else "A") + gap + ("1" if right_digit else "A"))[1:-1]
        cache[slot] = kept
    return kept


def code_keys_in_text(text: str, *, max_atoms: int = _MAX_ATOMS_PER_SPAN) -> set[str]:
    """Match keys of every code-shaped span in a text, with their stems (`code_stem`).

    A span is one to `max_atoms` consecutive atoms joined by code connectors, as in `find_products`
    (so 'AB 12' and 'AB-12' both give 'AB12'). Its key is the span's `normalize_code`; only keys with
    the code shape are kept. Built for whole pages: the text is normalised once and the keys of a
    span are assembled from its atoms, so no span is normalised on its own.
    """
    upper = unicodedata.normalize("NFKC", text.translate(_TRADEMARK_SIGNS)).upper()
    atoms = list(_ATOM.finditer(upper))
    words = [m.group() for m in atoms]
    pieces = [w if w.isascii() else "".join(ch for ch in w if ch.isalpha() or ch in _ASCII_DIGITS) for w in words]
    cache: dict[tuple[str, bool, bool], str] = {}
    keys: set[str] = set()
    for i, first in enumerate(atoms):
        if not words[i][0].isalpha():
            continue
        key = pieces[i]
        j = i
        while True:
            letters = _letter_run(key)
            if letters > 5 or len(key) > _MAX_CODE_KEY_LEN:
                break
            if letters < len(key) and has_code_shape(key):
                keys.add(key)
                keys.add(code_stem(key))
            j += 1
            if j >= len(atoms) or j - i >= max_atoms or not _atoms_can_join(upper, atoms[j - 1], atoms[j]):
                break
            gap = upper[atoms[j - 1].end() : atoms[j].start()]
            key += _gap_key(gap, words[j - 1][-1].isdigit(), words[j][0].isdigit(), cache) + pieces[j]
    return keys


def _letter_run(key: str) -> int:
    """Number of letters at the start of a key."""
    count = 0
    for ch in key:
        if not ch.isalpha():
            break
        count += 1
    return count


def find_unknown_codes(
    text: str, known_keys: Collection[str], present_keys: Collection[str], *, limit: int
) -> list[CodeToken]:
    """Code-shaped tokens that name no known product and stand in no document, in order, once per key.

    `known_keys` are the registry's keys and aliases: a token that overlaps a product mention of
    `find_products` is never unknown, so every spelling the reader resolves (space or hyphen, case,
    comma or point, a size, a size before a generation letter) is safe. `present_keys` are the keys
    found on the pages, with their stems (`code_keys_in_text`). A token is known when one of its forms
    is a known key, the stem of a known key, or a present key. Its forms are its key, the key without
    a trailing size (`split_variant`, `split_infix_variant` with and without the generation letter,
    `split_size_after_letter`), and the stems of these (`code_stem`), so a code written without its
    generation letter ('AB12' for 'AB12N') or with a unit glued on ('AB12mm') is not unknown.
    """
    if limit <= 0:
        return []
    keys = known_keys if isinstance(known_keys, (set, frozenset)) else frozenset(known_keys)
    present = present_keys if isinstance(present_keys, (set, frozenset)) else frozenset(present_keys)
    known = keys | {code_stem(key) for key in keys}
    mentions = find_products(text, keys, max_products=max(len(text), 1))
    result: list[CodeToken] = []
    seen: set[str] = set()
    for token in code_shaped_tokens(text):
        if token.key in seen or any(token.start < m.end and m.start < token.end for m in mentions):
            continue
        forms = {token.key}
        base, size = split_variant(token.key)
        if size is not None:
            forms.add(base)
        infix = split_infix_variant(token.key)
        if infix is not None:
            forms.update((infix[0] + infix[2], infix[0]))
        after_letter = split_size_after_letter(token.key)
        if after_letter is not None:
            forms.add(after_letter[0])
        forms |= {code_stem(form) for form in forms}
        if any(form in known or form in present for form in forms):
            continue
        seen.add(token.key)
        result.append(token)
        if len(result) == limit:
            break
    return result


# --- article numbers ----------------------------------------------------------

# A run of exactly 6 to 8 digits that is not part of a longer digit run, of a
# decimal number ('12.345678', '1234567,5') or of a code with letters ('AB123456').
_ARTICLE_NUMBER = re.compile(
    r"(?<![\d])(?<!\d[.,])(?<![^\W\d_])"
    r"(\d{6,8})"
    r"(?![\d])(?![.,]\d)(?![^\W\d_])"
)


def find_article_numbers(text: str, known_numbers: Collection[str]) -> list[str]:
    """Every 6 to 8 digit number in the text that exists in `known_numbers`, in order, without duplicates."""
    numbers = known_numbers if isinstance(known_numbers, (set, frozenset)) else frozenset(known_numbers)
    result: list[str] = []
    for match in _ARTICLE_NUMBER.finditer(text):
        number = match.group(1)
        if number in numbers and number not in result:
            result.append(number)
    return result


# --- glossary -----------------------------------------------------------------

# German forms compounds, so a glossary term is often only part of a word
# ('Tülle' in 'Tüllensystem', 'befestiger' in 'Flachdachbefestiger'). The
# length of the term decides how freely it may match:
#   - up to 3 letters: whole word only ('rp' must not hit 'Gruppe');
#   - 4 letters: at the start of a word ('dach' hits 'Dachrand', not 'Flachdach');
#   - 5 letters or more: anywhere in a word ('länge' hits 'Tüllenlänge').
# Matching is case-insensitive (casefold, so 'ß' and 'ss' are equal).
_WHOLE_WORD_MAX_LEN = 3
_WORD_START_LEN = 4
_NOT_LETTER_BEFORE = r"(?<![^\W\d_])"
_NOT_LETTER_AFTER = r"(?![^\W\d_])"


def _glossary_pattern(term: str) -> re.Pattern[str]:
    """Regex for one casefolded glossary term following the length rule above."""
    words = term.split()
    body = r"\s+".join(re.escape(word) for word in words)
    length = len(term.replace(" ", ""))
    if length <= _WHOLE_WORD_MAX_LEN:
        return re.compile(_NOT_LETTER_BEFORE + body + _NOT_LETTER_AFTER)
    if length == _WORD_START_LEN:
        return re.compile(_NOT_LETTER_BEFORE + body)
    return re.compile(body)


def expand_with_glossary(text: str, terms: Mapping[str, Sequence[str]]) -> str:
    """The question followed by the English terms for every glossary term found, each added once.

    English terms are added in the order their source terms first appear in
    the question. The question itself is returned unchanged at the start; when
    no term is found, the question is returned as it is.
    """
    folded = text.casefold()
    found: list[tuple[int, int, Sequence[str]]] = []
    for order, (term, english) in enumerate(terms.items()):
        folded_term = " ".join(term.casefold().split())
        if not folded_term:
            continue
        match = _glossary_pattern(folded_term).search(folded)
        if match is not None:
            found.append((match.start(), order, english))
    found.sort(key=lambda item: (item[0], item[1]))

    additions: list[str] = []
    added: set[str] = set()
    for _, _, english in found:
        for word in english:
            word = word.strip()
            if word and word.casefold() not in added:
                added.add(word.casefold())
                additions.append(word)
    if not additions:
        return text
    return text + " " + " ".join(additions)


# --- language -----------------------------------------------------------------

# Below this many letters (after dropping tokens that contain digits) the text
# carries too little language signal, so the default is returned.
_MIN_LETTERS_FOR_DETECTION = 3
# With four candidate languages an even split is 0.25 each. Below 0.5 the top
# language is not clearly ahead, so the default is safer.
_MIN_CONFIDENCE = 0.5

_TOKEN_WITH_DIGIT = re.compile(r"\S*\d\S*")

_detectors: dict[tuple[str, ...], LanguageDetector] = {}
_detectors_lock = threading.Lock()


def _detector(allowed: tuple[str, ...]) -> LanguageDetector:
    """One lingua detector per set of allowed languages, built on first use."""
    detector = _detectors.get(allowed)
    if detector is not None:
        return detector
    with _detectors_lock:
        detector = _detectors.get(allowed)
        if detector is None:
            from lingua import IsoCode639_1, LanguageDetectorBuilder

            codes = [IsoCode639_1.from_str(code) for code in allowed]
            detector = LanguageDetectorBuilder.from_iso_codes_639_1(*codes).with_preloaded_language_models().build()
            _detectors[allowed] = detector
        return detector


def detect_language(text: str, allowed: Sequence[str] = ("en", "de", "fr", "it"), default: str = "en") -> str:
    """Language of the question as a lower-case ISO 639-1 code, limited to `allowed`.

    Tokens that contain a digit (product codes, sizes, article numbers) are
    ignored, because they say nothing about the language. When fewer than
    three letters remain, or lingua's top confidence is below 0.5, `default`
    is returned, so short and code-only inputs give a fixed answer.
    """
    codes = tuple(sorted({code.strip().lower() for code in allowed if code.strip()}))
    if not codes:
        return default
    if len(codes) == 1:
        return codes[0]
    words = _TOKEN_WITH_DIGIT.sub(" ", text)
    if sum(ch.isalpha() for ch in words) < _MIN_LETTERS_FOR_DETECTION:
        return default
    confidences = _detector(codes).compute_language_confidence_values(words)
    if not confidences or confidences[0].value < _MIN_CONFIDENCE:
        return default
    return confidences[0].language.iso_code_639_1.name.lower()
