"""Normalisation of product codes into match keys (PRD section 7.4).

The same code is written in many ways in documents and questions
(`BS-6,1`, `BS-6.1`, `BS-6_1`; `ASTL-50`, `ASTL50`; `IF/IG-C-82×40`,
`IF-IG-C-82x40`). Every spelling is turned into one match key so that a
plain set lookup finds it. The rules are general string rules; nothing
here knows about any manufacturer's products.

Match key rules, applied in this order:

1. Trademark signs (`®`, `™`, `℠`, `©`) are removed, then Unicode NFKC is
   applied. They are removed first because NFKC would turn `™` into the
   letters `TM`. NFKC also turns non-breaking and thin spaces into plain
   spaces, the non-breaking hyphen into a hyphen and full-width characters
   into ASCII.
2. Uppercase.
3. A multiplication sign (`×`, `*`, `∗`) followed by a digit becomes `X`
   when a digit or a letter comes before it (`82×40`, `R50-LN×100`).
   Spaces around the sign are allowed (`82 × 40`). A lower-case `x`
   already became `X` in step 2.
4. A comma, point or underscore directly between two digits becomes a
   decimal point (`6,1` -> `6.1`).
5. Every character that is not a letter, an ASCII digit or such a decimal
   point is removed. A point that is not between two digits (for example a
   full stop after a code) is removed too.
"""

from __future__ import annotations

import re
import unicodedata

# Removed before NFKC, because NFKC expands '™' to 'TM' and '℠' to 'SM'.
_TRADEMARK_SIGNS = str.maketrans("", "", "®™℠©")

# Multiplication sign, ASCII asterisk and the asterisk operator, after a digit or
# a letter and before a digit. After a letter it marks a size on a code that ends
# in a letter ('R50-LN×100'); dropping it would glue the size onto the code.
_TIMES_BEFORE_DIGIT = re.compile(r"(?<=[^\W_])\s*[×*∗]\s*(?=\d)")

# Decimal separators written directly between two digits.
_SEPARATOR_BETWEEN_DIGITS = re.compile(r"(?<=\d)[,._](?=\d)")

# Stands in for a decimal point while all other punctuation is removed, so
# that only points that were between digits in the written text survive.
_DECIMAL_MARK = "\x00"

# Trailing size: 'X' directly after a digit, followed by a number that may
# have one decimal part, at the very end of the key.
_TRAILING_SIZE = re.compile(r"^(?P<base>.*\d)X(?P<size>\d+(?:\.\d+)?)$")

# Size written before a generation letter: 'FIR20X70N' is base 'FIR20', size 70, letter 'N'.
_INFIX_SIZE = re.compile(r"^(?P<base>.*\d)X(?P<size>\d+(?:\.\d+)?)(?P<letter>[A-Z])$")

# Size after a code that ends in a letter: 'R50LNX100' is base 'R50LN', size 100.
_SIZE_AFTER_LETTER = re.compile(r"^(?P<base>.*[^\W\d_])X(?P<size>\d+(?:\.\d+)?)$")

# A base key that ends in a digit, followed by one generation letter.
_GENERATION_SUFFIX = re.compile(r"^(?P<base>.*\d)(?P<letter>[A-Z])$")


def normalize_code(text: str) -> str:
    """Match key for a product code as written anywhere: 'BS-6,1' -> 'BS6.1'.

    Examples: 'BS-6_1' -> 'BS6.1', 'ASTL-50' -> 'ASTL50',
    'IF/IG-C-82×40' -> 'IFIGC82X40', 'isofast®' -> 'ISOFAST'.
    Empty or whitespace-only input gives ''. The function is idempotent:
    a match key normalises to itself.
    """
    text = unicodedata.normalize("NFKC", text.translate(_TRADEMARK_SIGNS))
    text = text.upper()
    text = _TIMES_BEFORE_DIGIT.sub("X", text)
    text = _SEPARATOR_BETWEEN_DIGITS.sub(_DECIMAL_MARK, text)
    kept = [ch for ch in text if ch.isalpha() or ch in "0123456789" or ch == _DECIMAL_MARK]
    return "".join(kept).replace(_DECIMAL_MARK, ".")


def split_variant(key: str) -> tuple[str, str | None]:
    """Split a trailing size off a match key: 'BS6.1X300' -> ('BS6.1', '300'); no trailing size -> (key, None).

    A size is split only when the key ends in `X<number>`, the `X` follows a
    digit, and the part before it is not empty. The `X` must follow a digit so
    that a code such as 'FIX50' is never cut into 'FI' plus '50'.

    Only the last group is split, once:
    - 'DT4.8X60' -> ('DT4.8', '60'), a diameter-times-length after a prefix;
    - 'AB10X4.8X60' -> ('AB10X4.8', '60');
    - 'BS6.1X12.5' -> ('BS6.1', '12.5'), a size with a decimal part.

    This pure function cannot know whether 'IFIGC82X40' is a complete product
    code or product 'IFIGC82' with size 40; it always splits. The caller
    (`entities.find_products`) resolves that by looking up the full key in the
    product registry first and splitting only when the full key is unknown.
    """
    match = _TRAILING_SIZE.match(key)
    if match is None:
        return key, None
    return match.group("base"), match.group("size")


def split_infix_variant(key: str) -> tuple[str, str, str] | None:
    """Split a size written before a generation letter: 'FIR20X70N' -> ('FIR20', '70', 'N'); else None.

    Some codes put the size between the product and its generation letter
    ('FI-R-20×70n' is product 'FI-R-20n' with length 70). The key must have the
    shape `<base ending in a digit>X<size><one letter A-Z>`, with the same
    guards as `split_variant`: the `X` follows a digit, the base is not empty
    and contains a letter, and the size may have one decimal part
    ('FIR20X70.5N' -> ('FIR20', '70.5', 'N')). Every other shape gives None.

    Whether 'FIR20N' (or only 'FIR20') is a product is decided by the caller
    (`entities.find_products`) against the registry.
    """
    match = _INFIX_SIZE.match(key)
    if match is None:
        return None
    base = match.group("base")
    if not any(ch.isalpha() for ch in base):
        return None
    return base, match.group("size"), match.group("letter")


def split_size_after_letter(key: str) -> tuple[str, str] | None:
    """Split a size off a key whose code part ends in a letter: 'R50LNX100' -> ('R50LN', '100'); else None.

    The key must have the shape `<base ending in a letter>X<number>`, where the
    number may have one decimal part. Because the letter `X` is also an
    ordinary letter in codes, this shape is ambiguous: 'SX14' gives ('S', '14')
    and 'FIX50' gives ('FI', '50'). The caller (`entities.find_products`) uses
    the split only when the full key is unknown and the base is a known key.
    """
    match = _SIZE_AFTER_LETTER.match(key)
    if match is None:
        return None
    return match.group("base"), match.group("size")


def generation_base(key: str) -> tuple[str, str] | None:
    """'RP48N' -> ('RP48', 'N') when the key is a base key ending in a digit plus one trailing letter; else None.

    Used by the registry to link two existing products as related. It never
    merges them: 'RP48' and 'RP48N' stay two products. The base must contain
    at least one letter, so a plain number with a letter ('48N') is not
    treated as a product generation.
    """
    match = _GENERATION_SUFFIX.match(key)
    if match is None:
        return None
    base = match.group("base")
    if not any(ch.isalpha() for ch in base):
        return None
    return base, match.group("letter")


def display_variant(code: str, variant: str | None) -> str:
    """Human-readable code with size, using the multiplication sign: ('BS-6,1', '300') -> 'BS-6,1×300'.

    `code` is kept as written (only surrounding whitespace is removed). A
    decimal point in the variant is shown as a comma when the code itself
    writes its decimal with a comma, so 'BS-6,1' with '12.5' reads
    'BS-6,1×12,5'. A variant that keeps a generation letter ('70N') is joined
    as given, without changing its letter case. Without a variant the code is
    returned unchanged.
    """
    code = code.strip()
    if not variant:
        return code
    if re.search(r"\d,\d", code):
        variant = variant.replace(".", ",")
    return f"{code}×{variant}"
