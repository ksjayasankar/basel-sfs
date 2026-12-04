"""The index on disk (PRD 7.6): schema, BM25 tokeniser and the typed read-only reader.

Files in the index directory:

- `sfs.db`         SQLite: documents, pages, products, aliases, relations, product to page links,
                   article numbers, article number to page links, and a `meta` table.
- `text_vecs.npy`  float32 (pages, dim): one L2-normalised text vector per page row, in row order.
- `image_vecs.npy` float32 (pages, dim), only when built with image vectors (milestone M9).
- `bm25/`          bm25s index over the page tokens, in row order.

The tokeniser lives here because build time and query time must use exactly the same one.
`build_index.py` writes the files; search code reads them through `Index.open`.
"""

from __future__ import annotations

import json
import re
import sqlite3
import unicodedata
from collections import Counter
from collections.abc import Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from types import MappingProxyType
from typing import Any

import numpy as np

from sfs_assistant.config import Settings, load_settings
from sfs_assistant.retrieval.entities import find_products
from sfs_assistant.retrieval.normalize import normalize_code

DB_FILE = "sfs.db"
TEXT_VECS_FILE = "text_vecs.npy"
IMAGE_VECS_FILE = "image_vecs.npy"
BM25_DIR = "bm25"

# Bump when the tables change; Index.open refuses an index with another version.
SCHEMA_VERSION = 1
# Bump when `tokenize` changes; the BM25 index must then be rebuilt.
TOKENIZER_VERSION = 1

SCHEMA = """
CREATE TABLE meta (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL                -- JSON
);
CREATE TABLE documents (
    doc_id      INTEGER PRIMARY KEY,
    sha256      TEXT NOT NULL UNIQUE,
    rel_path    TEXT NOT NULL,
    file_name   TEXT NOT NULL,
    folder      TEXT NOT NULL,
    file_type   TEXT NOT NULL,
    title       TEXT NOT NULL,
    doc_type    TEXT NOT NULL,
    version     TEXT,
    doc_date    TEXT,
    languages   TEXT NOT NULL,         -- JSON list
    summary     TEXT NOT NULL,
    products    TEXT NOT NULL,         -- JSON list of product keys
    priority    INTEGER NOT NULL,
    page_count  INTEGER NOT NULL,
    label_provisional INTEGER NOT NULL,
    duplicate_paths TEXT NOT NULL      -- JSON list
);
CREATE TABLE pages (
    row          INTEGER PRIMARY KEY,  -- 0-based; equals the row in text_vecs.npy and bm25
    doc_id       INTEGER NOT NULL REFERENCES documents(doc_id),
    page         INTEGER NOT NULL,
    part         INTEGER NOT NULL,
    language     TEXT NOT NULL,
    text         TEXT NOT NULL,
    text_native  TEXT,
    text_source  TEXT NOT NULL,        -- native | vision (the source of `text`)
    identity     TEXT NOT NULL,
    image        TEXT,                 -- relative to the work directory
    image_sha256 TEXT,
    n_chars      INTEGER NOT NULL,
    UNIQUE (doc_id, page, part)
);
CREATE TABLE page_vision (             -- transcriptions made but not used: the native text was kept
    row          INTEGER PRIMARY KEY REFERENCES pages(row),
    text         TEXT NOT NULL
);
CREATE TABLE products (
    key     TEXT PRIMARY KEY,          -- normalised match key
    display TEXT NOT NULL,             -- as written in the documents
    kind    TEXT NOT NULL,             -- product | system
    source  TEXT NOT NULL              -- filename | system | label | table
);
CREATE TABLE product_aliases (
    alias_key   TEXT PRIMARY KEY,
    alias       TEXT NOT NULL,
    product_key TEXT NOT NULL REFERENCES products(key)
);
CREATE TABLE product_relations (
    key_a    TEXT NOT NULL,
    key_b    TEXT NOT NULL,
    relation TEXT NOT NULL,            -- generation
    PRIMARY KEY (key_a, key_b)
);
CREATE TABLE product_documents (
    product_key TEXT NOT NULL,
    doc_id      INTEGER NOT NULL,
    source      TEXT NOT NULL,         -- filename | label
    PRIMARY KEY (product_key, doc_id)
);
CREATE TABLE product_pages (
    product_key TEXT NOT NULL,
    row         INTEGER NOT NULL,
    mentions    INTEGER NOT NULL,      -- lines on the page that name the product
    via         TEXT NOT NULL,         -- mention | document | both
    PRIMARY KEY (product_key, row)
);
CREATE TABLE article_numbers (
    number      TEXT NOT NULL,
    product_key TEXT NOT NULL,
    variant     TEXT,
    display     TEXT NOT NULL,         -- the code cell as written, e.g. BS-6,1×300
    doc_id      INTEGER NOT NULL,
    page        INTEGER NOT NULL,
    row         INTEGER,               -- page row the number was read from
    doc_type    TEXT NOT NULL,
    PRIMARY KEY (number, product_key, variant, doc_id)
);
CREATE TABLE number_pages (
    number TEXT NOT NULL,
    row    INTEGER NOT NULL,
    count  INTEGER NOT NULL,
    PRIMARY KEY (number, row)
);
CREATE INDEX pages_doc ON pages (doc_id, page, part);
CREATE INDEX product_pages_row ON product_pages (row);
CREATE INDEX number_pages_row ON number_pages (row);
"""


class IndexStoreError(Exception):
    """The index directory is missing, incomplete or does not match the settings."""


# --------------------------------------------------------------------------- tokeniser

# A word is a maximal run of Unicode letters and digits, so 'Länge', 'écrou' and '2156413' are
# one token each and punctuation never is.
_WORD = re.compile(r"[^\W_]+")

# Whitespace between two digits on one line. A plain-text table row such as 'BS-6,1×300 300 2156413'
# would otherwise be read as one code with size '3003002156413'; a cell break stops that.
_DIGIT_GAP = re.compile(r"(?<=\d)[^\S\n]+(?=\d)")

# Code tokens carry a prefix that no word token can contain, so they never collide with words.
CODE_TOKEN_PREFIX = "code:"


def word_tokens(text: str) -> list[str]:
    """Lower-case Unicode word tokens. NFKC first, then casefold, so 'STRASSE' and 'Straße' agree."""
    return _WORD.findall(unicodedata.normalize("NFKC", text).casefold())


def code_tokens(key: str, variant: str | None = None) -> list[str]:
    """BM25 tokens for a product mention: the product key, plus the key with its size when one is given."""
    tokens = [CODE_TOKEN_PREFIX + key.lower()]
    if variant:
        tokens.append(CODE_TOKEN_PREFIX + f"{key}X{variant}".lower())
    return tokens


def scan_codes(text: str, known_keys: Collection[str]) -> Counter[tuple[str, str | None]]:
    """Count product mentions per line: {(key, variant): number of lines that name it}.

    Uses `entities.find_products`, line by line, after cutting whitespace between digits (see
    `_DIGIT_GAP`). The keys are returned as matched; resolve aliases with the caller's alias map.
    """
    counts: Counter[tuple[str, str | None]] = Counter()
    if not known_keys:
        return counts
    keys = known_keys if isinstance(known_keys, (set, frozenset)) else frozenset(known_keys)
    for line in _DIGIT_GAP.sub(" | ", text).splitlines():
        if not line.strip():
            continue
        # Every distinct (key, variant) on the line; a line cannot hold more mentions than characters.
        for mention in find_products(line, keys, max_products=len(line)):
            counts[(mention.key, mention.variant)] += 1
    return counts


def tokenize(
    text: str,
    mentions: Mapping[tuple[str, str | None], int] | Iterable[tuple[str, str | None]] = (),
    extra_keys: Iterable[str] = (),
) -> list[str]:
    """BM25 tokens: word tokens of the text, then code tokens.

    `mentions` are (product key, variant) pairs found in the text, with a count when given as a
    mapping (each is added that many times). `extra_keys` are codes in any spelling; they are
    normalised and added once each. Article numbers are digit runs, so they are word tokens already.
    """
    tokens = word_tokens(text)
    items = mentions.items() if isinstance(mentions, Mapping) else ((pair, 1) for pair in mentions)
    for (key, variant), count in items:
        tokens.extend(code_tokens(key, variant) * max(1, int(count)))
    for raw in extra_keys:
        key = normalize_code(raw)
        if key:
            tokens.extend(code_tokens(key))
    return tokens


# --------------------------------------------------------------------------- rows


@dataclass(frozen=True)
class DocRow:
    doc_id: int
    sha256: str
    rel_path: str
    file_name: str
    folder: str
    file_type: str
    title: str
    doc_type: str
    version: str | None
    doc_date: str | None
    languages: tuple[str, ...]
    summary: str
    products: tuple[str, ...]  # product keys named by the label or the file name
    priority: int
    page_count: int
    label_provisional: bool = False


@dataclass(frozen=True)
class PageRow:
    row: int
    doc_id: int
    page: int
    part: int
    language: str
    text: str
    text_native: str | None
    text_source: str
    identity: str
    image: str | None
    n_chars: int

    @property
    def full_text(self) -> str:
        """The text that was embedded and is re-ranked: identity line, then the page text."""
        return page_full_text(self.identity, self.text)


@dataclass(frozen=True)
class ProductRow:
    key: str
    display: str
    kind: str
    source: str
    related: tuple[str, ...]


@dataclass(frozen=True)
class ArticleNumber:
    number: str
    product_key: str
    variant: str | None
    display: str
    row: int | None


def page_full_text(identity: str, text: str) -> str:
    return f"{identity}\n{text}" if identity else text


# --------------------------------------------------------------------------- reader


def _meta_value(conn: sqlite3.Connection) -> dict[str, Any]:
    return {key: json.loads(value) for key, value in conn.execute("SELECT key, value FROM meta")}


def _rows_by_key(pairs: Iterable[tuple[str, int]]) -> dict[str, np.ndarray]:
    grouped: dict[str, list[int]] = {}
    for key, row in pairs:
        grouped.setdefault(key, []).append(row)
    result = {}
    for key, rows in grouped.items():
        array = np.array(sorted(set(rows)), dtype=np.int64)
        array.setflags(write=False)
        result[key] = array
    return result


_EMPTY_ROWS = np.zeros(0, dtype=np.int64)
_EMPTY_ROWS.setflags(write=False)


class Index:
    """The whole index in memory. Read-only after `open`, so one instance can serve many threads."""

    docs: Mapping[int, DocRow]
    pages: Sequence[PageRow]
    text_vecs: np.ndarray
    image_vecs: np.ndarray | None
    product_keys: frozenset[str]
    article_numbers: frozenset[str]
    meta: Mapping[str, Any]

    def __init__(self) -> None:  # use Index.open
        self.index_dir = Path()
        self.work_dir: Path | None = None

    @classmethod
    def open(cls, index_dir: Path, settings: Settings | None = None) -> Index:
        """Load an index directory. Fails if it is missing, incomplete, or built for other settings."""
        settings = settings if settings is not None else load_settings()
        index_dir = Path(index_dir)
        db_path = index_dir / DB_FILE
        if not db_path.is_file():
            raise IndexStoreError(
                f"No index at {index_dir} (missing {DB_FILE}). Build it with `uv run sfs ingest`."
            )
        conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
        try:
            meta = _meta_value(conn)
            cls._check_meta(meta, settings, index_dir)
            self = cls()
            self.index_dir = index_dir
            work = meta.get("work_dir")
            self.work_dir = Path(work) if work else None
            self.meta = MappingProxyType(meta)
            self._load_tables(conn)
        finally:
            conn.close()
        self._load_arrays(index_dir, settings)
        return self

    @staticmethod
    def _check_meta(meta: Mapping[str, Any], settings: Settings, index_dir: Path) -> None:
        if meta.get("schema_version") != SCHEMA_VERSION:
            raise IndexStoreError(
                f"Index at {index_dir} has schema version {meta.get('schema_version')}, this code reads "
                f"{SCHEMA_VERSION}. Rebuild it with `uv run sfs ingest`."
            )
        if meta.get("tokenizer_version") != TOKENIZER_VERSION:
            raise IndexStoreError(
                f"Index at {index_dir} was tokenised with version {meta.get('tokenizer_version')}, this code "
                f"uses {TOKENIZER_VERSION}. Rebuild it with `uv run sfs ingest`."
            )
        model, dim = meta.get("embedding_model"), meta.get("embedding_dim")
        if model != settings.models.embedding or dim != settings.models.embedding_dim:
            raise IndexStoreError(
                f"Index at {index_dir} was built with embedding model {model!r} (dimension {dim}), but the "
                f"settings say {settings.models.embedding!r} (dimension {settings.models.embedding_dim}). "
                "Rebuild the index or fix models.embedding in settings.yaml."
            )

    def _load_tables(self, conn: sqlite3.Connection) -> None:
        docs: dict[int, DocRow] = {}
        for r in conn.execute(
            "SELECT doc_id, sha256, rel_path, file_name, folder, file_type, title, doc_type, version, doc_date,"
            " languages, summary, products, priority, page_count, label_provisional FROM documents"
        ):
            docs[r[0]] = DocRow(
                doc_id=r[0], sha256=r[1], rel_path=r[2], file_name=r[3], folder=r[4], file_type=r[5], title=r[6],
                doc_type=r[7], version=r[8], doc_date=r[9], languages=tuple(json.loads(r[10])), summary=r[11],
                products=tuple(json.loads(r[12])), priority=r[13], page_count=r[14], label_provisional=bool(r[15]),
            )  # fmt: skip
        self.docs = MappingProxyType(docs)

        pages = [
            PageRow(*r)
            for r in conn.execute(
                "SELECT row, doc_id, page, part, language, text, text_native, text_source, identity, image, n_chars"
                " FROM pages ORDER BY row"
            )
        ]
        if any(page.row != position for position, page in enumerate(pages)):
            raise IndexStoreError(f"Index at {self.index_dir}: page rows are not numbered 0 to {len(pages) - 1}.")
        self.pages = tuple(pages)
        doc_rows: dict[int, list[int]] = {}
        for page in pages:  # pages are stored in document and page order
            doc_rows.setdefault(page.doc_id, []).append(page.row)
        self._doc_rows = {doc_id: tuple(rows) for doc_id, rows in doc_rows.items()}

        related: dict[str, set[str]] = {}
        for key_a, key_b in conn.execute("SELECT key_a, key_b FROM product_relations"):
            related.setdefault(key_a, set()).add(key_b)
            related.setdefault(key_b, set()).add(key_a)
        self._products = {
            key: ProductRow(key, display, kind, source, tuple(sorted(related.get(key, ()))))
            for key, display, kind, source in conn.execute("SELECT key, display, kind, source FROM products")
        }
        self._aliases = dict(conn.execute("SELECT alias_key, product_key FROM product_aliases"))
        self.product_keys = frozenset(self._products) | frozenset(self._aliases)

        self._product_rows = _rows_by_key(conn.execute("SELECT product_key, row FROM product_pages"))
        self._number_rows = _rows_by_key(conn.execute("SELECT number, row FROM number_pages"))
        numbers: dict[str, list[ArticleNumber]] = {}
        for number, key, variant, display, row in conn.execute(
            "SELECT number, product_key, variant, display, row FROM article_numbers ORDER BY number, doc_id, page"
        ):
            numbers.setdefault(number, []).append(ArticleNumber(number, key, variant, display, row))
        self._numbers = {number: tuple(entries) for number, entries in numbers.items()}
        self.article_numbers = frozenset(self._numbers)

    def _load_arrays(self, index_dir: Path, settings: Settings) -> None:
        dim = settings.models.embedding_dim
        vec_path = index_dir / TEXT_VECS_FILE
        if not vec_path.is_file():
            raise IndexStoreError(f"Index at {index_dir} is incomplete: {TEXT_VECS_FILE} is missing.")
        text_vecs = np.load(vec_path)
        if text_vecs.dtype != np.float32 or text_vecs.shape != (len(self.pages), dim):
            raise IndexStoreError(
                f"Index at {index_dir}: {TEXT_VECS_FILE} has shape {text_vecs.shape} ({text_vecs.dtype}), "
                f"expected ({len(self.pages)}, {dim}) float32."
            )
        text_vecs.setflags(write=False)
        self.text_vecs = text_vecs

        image_path = index_dir / IMAGE_VECS_FILE
        self.image_vecs = None
        if image_path.is_file():
            image_vecs = np.load(image_path)
            if image_vecs.shape != (len(self.pages), dim):
                raise IndexStoreError(f"Index at {index_dir}: {IMAGE_VECS_FILE} has shape {image_vecs.shape}.")
            image_vecs.setflags(write=False)
            self.image_vecs = image_vecs

        import bm25s  # imported here: it is only needed once an index exists

        bm25_path = index_dir / BM25_DIR
        if not bm25_path.is_dir():
            raise IndexStoreError(f"Index at {index_dir} is incomplete: {BM25_DIR}/ is missing.")
        self._bm25 = bm25s.BM25.load(str(bm25_path), show_progress=False)
        indexed = int(self._bm25.scores["num_docs"])
        if indexed != len(self.pages):
            raise IndexStoreError(f"Index at {index_dir}: BM25 holds {indexed} pages, the database {len(self.pages)}.")

    # ------------------------------------------------------------------ lookups

    def resolve_key(self, key: str) -> str | None:
        """Registry key for a code in any spelling or an alias; None if unknown."""
        normal = normalize_code(key)
        if normal in self._products:
            return normal
        return self._aliases.get(normal)

    def product(self, key: str) -> ProductRow:
        """The product for a key, spelling or alias. Raises KeyError if it is not in the registry."""
        resolved = self.resolve_key(key)
        if resolved is None:
            raise KeyError(key)
        return self._products[resolved]

    def products(self) -> Mapping[str, ProductRow]:
        return MappingProxyType(self._products)

    def rows_for_product(self, key: str) -> np.ndarray:
        """Page rows linked to the product (by mention or by the document label), ascending."""
        resolved = self.resolve_key(key)
        if resolved is None:
            return _EMPTY_ROWS
        return self._product_rows.get(resolved, _EMPTY_ROWS)

    def rows_for_number(self, number: str) -> np.ndarray:
        """Page rows whose text contains the exact article number, ascending."""
        return self._number_rows.get(number.strip(), _EMPTY_ROWS)

    def number_info(self, number: str) -> list[ArticleNumber]:
        return list(self._numbers.get(number.strip(), ()))

    def rows_for_doc(self, doc_id: int) -> list[int]:
        """Page rows of a document, in page order."""
        return list(self._doc_rows.get(doc_id, ()))

    def image_path(self, row: int) -> Path | None:
        """Absolute path of the page image, if the page has one and the work directory is known."""
        image = self.pages[row].image
        if image is None or self.work_dir is None:
            return None
        return self.work_dir / image

    # ------------------------------------------------------------------ BM25

    def tokenize(self, text: str, extra_keys: Iterable[str] = ()) -> list[str]:
        """Query tokens, made exactly as page tokens are: words plus codes found against the registry.

        Codes in the text are found with the same scan as at build time and aliases resolve to their
        product. `extra_keys` adds codes the caller already found (any spelling or alias).
        """
        mentions: Counter[tuple[str, str | None]] = Counter()
        for (key, variant), count in scan_codes(text, self.product_keys).items():
            mentions[(self._aliases.get(key, key), variant)] += count
        extra = []
        for raw in extra_keys:
            resolved = self.resolve_key(raw)
            extra.append(resolved if resolved is not None else raw)
        return tokenize(text, mentions, extra)

    def bm25_search(self, tokens: Sequence[str], k: int) -> list[tuple[int, float]]:
        """Top `k` (row, score) pairs, best first. Pages with score 0 are left out."""
        if k <= 0 or not tokens or not self.pages:
            return []
        scores = self._bm25.get_scores(list(tokens))
        k = min(k, len(scores))
        top = np.argpartition(-scores, k - 1)[:k]
        top = top[np.argsort(-scores[top], kind="stable")]
        return [(int(row), float(scores[row])) for row in top if scores[row] > 0]
