"""Tokeniser and index reader checks (PRD 7.6). Codes and texts are invented."""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path

import pytest

from sfs_assistant.config import load_settings
from sfs_assistant.store import (
    DB_FILE,
    SCHEMA,
    SCHEMA_VERSION,
    TOKENIZER_VERSION,
    Index,
    IndexStoreError,
    code_tokens,
    scan_codes,
    tokenize,
    word_tokens,
)


def test_word_tokens_in_four_languages() -> None:
    assert word_tokens("Bis zu welcher LÄNGE gibt es die Schraube?") == [
        "bis", "zu", "welcher", "länge", "gibt", "es", "die", "schraube",
    ]  # fmt: skip
    assert word_tokens("Which length, in mm?") == ["which", "length", "in", "mm"]
    assert word_tokens("Quelle longueur pour l'écrou ÉTANCHE ?") == ["quelle", "longueur", "pour", "l", "écrou", "étanche"]
    assert word_tokens("Qual è la lunghezza della vite?") == ["qual", "è", "la", "lunghezza", "della", "vite"]
    # Casefold and NFKC: 'STRASSE' and 'Straße' agree, full-width letters become ASCII.
    assert word_tokens("Straße") == word_tokens("STRASSE")
    assert word_tokens("ＡＢ") == ["ab"]


def test_article_numbers_are_single_tokens() -> None:
    assert "2156413" in word_tokens("Material no. 2156413.")
    assert word_tokens("2156413/2156411") == ["2156413", "2156411"]


def test_code_tokens_use_the_normalised_key() -> None:
    assert code_tokens("AB6.1") == ["code:ab6.1"]
    assert code_tokens("AB6.1", "300") == ["code:ab6.1", "code:ab6.1x300"]


def test_tokenize_adds_code_tokens_by_count_and_extra_keys() -> None:
    tokens = tokenize("AB-6,1 fastener", {("AB6.1", None): 2}, extra_keys=["CD-20n"])
    assert tokens[:3] == ["ab", "6", "1"]
    assert tokens.count("code:ab6.1") == 2
    assert "code:cd20n" in tokens


def test_scan_codes_counts_lines_and_ignores_following_numbers() -> None:
    keys = frozenset({"AB6.1", "CD20N"})
    text = "AB-6,1×300 300 2156413\nUse AB 6,1 or CD-20×70n.\n\nnothing"
    counts = scan_codes(text, keys)
    # The length and number after the code do not become part of its size.
    assert counts[("AB6.1", "300")] == 1
    assert counts[("AB6.1", None)] == 1
    assert counts[("CD20N", "70")] == 1
    assert scan_codes(text, frozenset()) == {}


def test_open_fails_without_index(tmp_path: Path) -> None:
    with pytest.raises(IndexStoreError, match="No index"):
        Index.open(tmp_path / "missing", load_settings())


def _db_with_meta(index_dir: Path, **meta: object) -> None:
    index_dir.mkdir(parents=True)
    conn = sqlite3.connect(index_dir / DB_FILE)
    conn.executescript(SCHEMA)
    conn.executemany("INSERT INTO meta VALUES (?, ?)", [(k, json.dumps(v)) for k, v in meta.items()])
    conn.commit()
    conn.close()


def test_open_fails_for_another_embedding_model(tmp_path: Path) -> None:
    settings = load_settings()
    _db_with_meta(
        tmp_path / "index",
        schema_version=SCHEMA_VERSION,
        tokenizer_version=TOKENIZER_VERSION,
        embedding_model="other/model",
        embedding_dim=settings.models.embedding_dim,
    )
    with pytest.raises(IndexStoreError, match="other/model"):
        Index.open(tmp_path / "index", settings)


def test_open_fails_for_another_dimension(tmp_path: Path) -> None:
    settings = load_settings()
    _db_with_meta(
        tmp_path / "index",
        schema_version=SCHEMA_VERSION,
        tokenizer_version=TOKENIZER_VERSION,
        embedding_model=settings.models.embedding,
        embedding_dim=settings.models.embedding_dim + 1,
    )
    with pytest.raises(IndexStoreError, match="dimension"):
        Index.open(tmp_path / "index", settings)


def test_open_fails_for_another_tokenizer(tmp_path: Path) -> None:
    settings = load_settings()
    _db_with_meta(
        tmp_path / "index",
        schema_version=SCHEMA_VERSION,
        tokenizer_version=TOKENIZER_VERSION + 1,
        embedding_model=settings.models.embedding,
        embedding_dim=settings.models.embedding_dim,
    )
    with pytest.raises(IndexStoreError, match="tokenised"):
        Index.open(tmp_path / "index", settings)
