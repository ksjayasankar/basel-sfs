"""Stage 1 driver and index writer (PRD 7.1 to 7.6).

`run_ingest` runs, in order: parse (7.1), vision (7.2), labels (7.3), registry (7.4), identity
lines (7.5) and the index (7.6). Every step caches under the work directory, so a rerun only does
missing work. Text embeddings are cached in `<work>/embeddings.sqlite`, keyed by a hash of the
embedding model and the embedded text, so a label change re-embeds only the pages it touches.

The index is built in a temporary directory next to the target and then moved into place, so a
failed build never leaves a half-written index behind.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import shutil
import sqlite3
import time
from collections import Counter
from collections.abc import Callable, Iterable, Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import numpy as np

from sfs_assistant.config import Settings, SourcesConfig, load_aliases, load_settings, load_sources
from sfs_assistant.ingest import label as label_step
from sfs_assistant.ingest import parse as parse_step
from sfs_assistant.ingest import vision as vision_step
from sfs_assistant.ingest.registry import PageRef, Registry, RegistryDoc, RegistryPage, build_registry
from sfs_assistant.model_client import ModelServerClient
from sfs_assistant.store import (
    BM25_DIR,
    DB_FILE,
    SCHEMA,
    SCHEMA_VERSION,
    TEXT_VECS_FILE,
    TOKENIZER_VERSION,
    page_full_text,
    scan_codes,
    tokenize,
)

logger = logging.getLogger(__name__)

EMBED_CACHE_FILE = "embeddings.sqlite"
REGISTRY_REPORT_FILE = "registry_report.json"
INGEST_REPORT_FILE = "ingest_report.json"

Progress = Callable[[str], None]


class IngestError(Exception):
    """Stage 1 cannot run or cannot finish."""


# --------------------------------------------------------------------------- inputs


@dataclass(frozen=True)
class LabelInfo:
    title: str
    doc_type: str
    products: tuple[str, ...]
    version: str | None
    doc_date: str | None
    languages: tuple[str, ...]
    summary: str
    provisional: bool
    missing: bool  # no label file yet; built from the parsed file only


@dataclass(frozen=True)
class MergedPage:
    page: int
    part: int
    language: str
    text: str
    text_native: str | None
    text_source: str  # native | vision
    image: str | None
    image_sha256: str | None
    n_chars: int
    text_vision: str | None = None  # a transcription that was made but not used, kept for checking


@dataclass(frozen=True)
class DocInput:
    sha256: str
    rel_path: str
    file_name: str
    folder: str
    file_type: str
    doc_type_hint: str
    priority: int
    page_count: int
    duplicate_paths: tuple[str, ...]
    label: LabelInfo
    pages: tuple[MergedPage, ...]


@dataclass(frozen=True)
class PageText:
    text: str
    text_native: str | None  # the native text, when the page text is the transcription
    text_vision: str | None  # the transcription, when it was made but not used
    source: str  # native | vision


def native_text_usable(native_chars: int, garbled: bool, vision_min_chars: int) -> bool:
    """The parser's own test for a page with text: not garbled and at least `ingest.vision_min_chars`
    characters, the same threshold that sends a page to vision."""
    return not garbled and native_chars >= vision_min_chars


def merge_page_text(
    native: str, native_chars: int, garbled: bool, vision_text: str | None, vision_min_chars: int
) -> PageText:
    """Final page text (PRD 7.2): one source per page, never a blend.

    Usable native text is kept, also for files listed under `vision_always`: transcriptions invent
    table rows and values, while a native text layer is what the document says. A transcription
    with content is used only for a page without usable native text.
    """
    transcription = vision_text if vision_text is not None and vision_text.strip() else None
    if native_text_usable(native_chars, garbled, vision_min_chars):
        return PageText(native, None, transcription, "native")
    if transcription is not None:
        return PageText(transcription, native, None, "vision")
    return PageText(native, None, None, "native")


class _VisionLanguage:
    """Re-decides a page's language from its transcription with the parser's own rule (PRD 7.1)."""

    def __init__(self, settings: Settings) -> None:
        self.rule = parse_step.LanguageRule.from_settings(settings)
        self.detector = parse_step.LanguageDetector()

    def judge(self, text: str) -> parse_step.PageVerdict:
        detection = None
        if parse_step.content_chars(text) >= self.rule.min_chars:
            detection = self.detector.detect([parse_step.plain_text(text)])[0]
        return parse_step.judge_page(text, detection, self.rule)


def _label_info(work_dir: Path, parsed: parse_step.ParsedFile) -> LabelInfo:
    record = label_step.load_label(work_dir, parsed.sha256)
    if record is not None:
        lab = record.label
        return LabelInfo(
            title=lab.title, doc_type=lab.doc_type, products=tuple(lab.products), version=lab.version,
            doc_date=lab.doc_date, languages=tuple(lab.languages), summary=lab.summary,
            provisional=record.provisional, missing=False,
        )  # fmt: skip
    # No label yet (labelling still running or failed): index with what the parse knows, marked as such.
    languages = Counter(p.language for p in parsed.pages if p.kept and p.language)
    return LabelInfo(
        title=Path(parsed.file_name).stem, doc_type=parsed.doc_type_hint, products=(), version=None, doc_date=None,
        languages=tuple(code for code, _ in languages.most_common()), summary="", provisional=True, missing=True,
    )  # fmt: skip


def load_documents(
    work_dir: Path, settings: Settings, stats: Counter[str], vision_not_used: Counter[str] | None = None
) -> list[DocInput]:
    """Every parsed document with merged page text, vision language and label. Pages with no text are left out.

    `stats` counts page outcomes; `vision_not_used` counts, per file name, pages whose transcription
    was set aside for their native text.
    """
    judge = _VisionLanguage(settings)
    keep = set(settings.languages.keep)
    docs: list[DocInput] = []
    try:
        parsed_files = list(parse_step.iter_parsed(work_dir))
    except FileNotFoundError as error:
        raise IngestError(f"Nothing parsed yet in {work_dir}: {error}") from None
    for parsed in sorted(parsed_files, key=lambda f: f.rel_path):
        pages: list[MergedPage] = []
        for page in sorted((p for p in parsed.pages if p.kept), key=lambda p: (p.page, p.part)):
            native = page.text or ""
            record = vision_step.load_vision(work_dir, page.image_sha256) if page.image_sha256 else None
            vision_text = record.text if record is not None else None
            min_chars = settings.ingest.vision_min_chars
            merged = merge_page_text(native, page.n_chars, page.garbled, vision_text, min_chars)
            text, text_native, source = merged.text, merged.text_native, merged.source
            usable = native_text_usable(page.n_chars, page.garbled, min_chars)
            if record is not None and merged.source == "native" and not usable:
                stats["vision_empty_no_native"] += 1
            language = page.language or ""
            if source == "vision":
                verdict = judge.judge(text)
                if not verdict.kept or (verdict.language is not None and verdict.language not in keep):
                    stats["dropped_language_after_vision"] += 1
                    continue
                if verdict.reliable and verdict.language:
                    language = verdict.language
            elif record is None and page.image_sha256 and not usable:
                stats["awaiting_vision"] += 1
            if not text.strip():
                stats["dropped_empty"] += 1
                continue
            stats[f"text_source_{source}"] += 1
            if merged.text_vision is not None:
                stats["vision_not_used"] += 1
                if vision_not_used is not None:
                    vision_not_used[parsed.file_name] += 1
            pages.append(
                MergedPage(
                    page=page.page, part=page.part, language=language, text=text, text_native=text_native,
                    text_source=source, image=page.image, image_sha256=page.image_sha256,
                    n_chars=parse_step.content_chars(text), text_vision=merged.text_vision,
                )  # fmt: skip
            )
        if not pages:
            stats["documents_without_pages"] += 1
            continue
        label = _label_info(work_dir, parsed)
        stats["labels_missing"] += label.missing
        stats["labels_provisional"] += label.provisional and not label.missing
        docs.append(
            DocInput(
                sha256=parsed.sha256, rel_path=parsed.rel_path, file_name=parsed.file_name, folder=parsed.folder,
                file_type=parsed.file_type, doc_type_hint=parsed.doc_type_hint, priority=parsed.priority,
                page_count=parsed.page_count, duplicate_paths=tuple(parsed.duplicate_paths), label=label,
                pages=tuple(pages),
            )  # fmt: skip
        )
    return docs


# --------------------------------------------------------------------------- identity line (7.5)


def readable_doc_type(doc_type: str, labels: Mapping[str, str]) -> str:
    """'product_sheet' -> 'Product Sheet', unless settings give a name ('eta' -> 'ETA')."""
    if doc_type in labels:
        return labels[doc_type]
    return " ".join(word.capitalize() for word in doc_type.split("_") if word)


_YEAR = re.compile(r"\d{4}")


def identity_line(
    *,
    products: Sequence[str],
    title: str | None,
    doc_type: str,
    version: str | None,
    doc_date: str | None,
    language: str | None,
    page: int,
    page_count: int,
    doc_type_labels: Mapping[str, str],
) -> str:
    """`[Product: BS-6,1] [Type: Product Sheet] [Version: V3.01] [Date: 2025] [Language: EN] [Page 2 of 5]`.

    A document about exactly one product names it; any other document shows `[Title: ...]`. A
    bracket whose value is missing is left out. The date shows the year only.
    """
    parts: list[str] = []
    if len(products) == 1 and products[0].strip():
        parts.append(f"[Product: {products[0].strip()}]")
    elif title and title.strip():
        parts.append(f"[Title: {title.strip()}]")
    if doc_type:
        parts.append(f"[Type: {readable_doc_type(doc_type, doc_type_labels)}]")
    if version and version.strip():
        parts.append(f"[Version: {version.strip()}]")
    year = _YEAR.match(doc_date.strip()) if doc_date else None
    if year:
        parts.append(f"[Date: {year.group()}]")
    if language and language.strip():
        parts.append(f"[Language: {language.strip().upper()}]")
    parts.append(f"[Page {page} of {page_count}]")
    return " ".join(parts)


def document_identity_products(doc: DocInput, registry: Registry) -> tuple[str, ...]:
    """Products for the identity line: the label's, or for an unlabelled document its file name code."""
    if not doc.label.missing:
        return doc.label.products
    seeded = [key for key, source in registry.doc_products.get(doc.sha256, {}).items() if source == "filename"]
    return tuple(registry.products[key].display for key in seeded if key in registry.products)


# --------------------------------------------------------------------------- embedding cache


def embedding_key(model: str, kind: str, text: str) -> str:
    return hashlib.sha256(f"{model}\0{kind}\0{text}".encode()).hexdigest()


class EmbeddingCache:
    """Vectors by text hash, in SQLite. Written batch by batch, so an interrupted run keeps its progress."""

    def __init__(self, path: Path, dim: int) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        self._dim = dim
        self._conn = sqlite3.connect(path)
        self._conn.execute("CREATE TABLE IF NOT EXISTS vectors (key TEXT PRIMARY KEY, dim INTEGER NOT NULL, vec BLOB NOT NULL)")
        self._conn.commit()

    def get_many(self, keys: Sequence[str]) -> dict[str, np.ndarray]:
        found: dict[str, np.ndarray] = {}
        unique = list(dict.fromkeys(keys))
        step = 500  # SQLite's limit on bound parameters is far above this
        for start in range(0, len(unique), step):
            chunk = unique[start : start + step]
            marks = ",".join("?" * len(chunk))
            for key, dim, blob in self._conn.execute(f"SELECT key, dim, vec FROM vectors WHERE key IN ({marks})", chunk):
                if dim == self._dim:
                    found[key] = np.frombuffer(blob, dtype=np.float32).copy()
        return found

    def put_many(self, items: Iterable[tuple[str, np.ndarray]]) -> None:
        rows = [(key, int(vec.shape[0]), np.asarray(vec, dtype=np.float32).tobytes()) for key, vec in items]
        self._conn.executemany("INSERT OR REPLACE INTO vectors (key, dim, vec) VALUES (?, ?, ?)", rows)
        self._conn.commit()

    def close(self) -> None:
        self._conn.close()


def embed_documents(
    texts: Sequence[str],
    settings: Settings,
    cache: EmbeddingCache,
    client_factory: Callable[[], ModelServerClient],
    progress: Progress,
) -> tuple[np.ndarray, dict[str, int]]:
    """Document vectors for every text, from the cache where possible. Returns the matrix and counts."""
    model = settings.models.embedding
    dim = settings.models.embedding_dim
    keys = [embedding_key(model, "document", text) for text in texts]
    vectors = cache.get_many(keys)
    missing: dict[str, str] = {}
    for key, text in zip(keys, texts, strict=True):
        if key not in vectors and key not in missing:
            missing[key] = text
    stats = {"cached": len(texts) - sum(1 for k in keys if k not in vectors), "embedded": len(missing)}
    if missing:
        client = client_factory()
        items = list(missing.items())
        size = settings.model_server.embed_batch_size
        batches = [items[start : start + size] for start in range(0, len(items), size)]
        progress(f"  embedding {len(items)} pages in {len(batches)} requests via {client.base_url}")
        done = 0
        with ThreadPoolExecutor(max_workers=settings.index.embed_workers) as pool:
            futures = {pool.submit(client.embed_texts, [t for _, t in batch], "document"): batch for batch in batches}
            for future in as_completed(futures):
                batch = futures[future]
                result = future.result()
                pairs = [(key, result[i]) for i, (key, _) in enumerate(batch)]
                cache.put_many(pairs)
                vectors.update(pairs)
                done += len(batch)
                logger.info("embedded %d/%d pages", done, len(items))
    matrix = np.zeros((len(texts), dim), dtype=np.float32)
    for row, key in enumerate(keys):
        matrix[row] = vectors[key]
    return matrix, stats


# --------------------------------------------------------------------------- index writing


@dataclass(frozen=True)
class PageOut:
    doc_id: int
    ref: PageRef
    page: MergedPage
    identity: str
    full_text: str


def _json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False)


def write_database(
    path: Path,
    docs: Sequence[DocInput],
    doc_ids: Mapping[str, int],
    pages: Sequence[PageOut],
    registry: Registry,
    meta: Mapping[str, Any],
) -> None:
    row_of = {page.ref: row for row, page in enumerate(pages)}
    conn = sqlite3.connect(path)
    try:
        conn.executescript(SCHEMA)
        for doc in docs:
            doc_products = sorted(registry.doc_products.get(doc.sha256, {}))
            conn.execute(
                "INSERT INTO documents VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (doc_ids[doc.sha256], doc.sha256, doc.rel_path, doc.file_name, doc.folder, doc.file_type,
                 doc.label.title, doc.label.doc_type, doc.label.version, doc.label.doc_date,
                 _json(list(doc.label.languages)), doc.label.summary, _json(doc_products), doc.priority,
                 doc.page_count, int(doc.label.provisional), _json(list(doc.duplicate_paths))),
            )  # fmt: skip
        conn.executemany(
            "INSERT INTO pages VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
            [
                (row, p.doc_id, p.page.page, p.page.part, p.page.language, p.page.text, p.page.text_native,
                 p.page.text_source, p.identity, p.page.image, p.page.image_sha256, p.page.n_chars)
                for row, p in enumerate(pages)
            ],
        )  # fmt: skip
        conn.executemany(
            "INSERT INTO page_vision VALUES (?,?)",
            [(row, p.page.text_vision) for row, p in enumerate(pages) if p.page.text_vision is not None],
        )
        conn.executemany(
            "INSERT INTO products VALUES (?,?,?,?)",
            [(e.key, e.display, e.kind, e.source) for e in registry.products.values()],
        )
        conn.executemany(
            "INSERT INTO product_aliases VALUES (?,?,?)",
            [(alias_key, alias, product) for alias_key, (alias, product) in registry.aliases.items()],
        )
        conn.executemany(
            "INSERT INTO product_relations VALUES (?,?,?)", [(a, b, "generation") for a, b in sorted(registry.relations)]
        )
        conn.executemany(
            "INSERT INTO product_documents VALUES (?,?,?)",
            [
                (key, doc_ids[sha], source)
                for sha, links in registry.doc_products.items()
                if sha in doc_ids
                for key, source in links.items()
            ],
        )
        conn.executemany(
            "INSERT INTO product_pages VALUES (?,?,?,?)",
            [
                (key, row_of[ref], link.mentions, link.via)
                for key, links in registry.product_pages.items()
                for ref, link in links.items()
                if ref in row_of
            ],
        )
        conn.executemany(
            "INSERT OR IGNORE INTO article_numbers VALUES (?,?,?,?,?,?,?,?)",
            [
                (e.number, e.product_key, e.variant, e.display, doc_ids[e.ref.sha256], e.ref.page, row_of.get(e.ref),
                 e.doc_type)
                for entries in registry.article_numbers.values()
                for e in entries
                if e.ref.sha256 in doc_ids
            ],
        )  # fmt: skip
        conn.executemany(
            "INSERT INTO number_pages VALUES (?,?,?)",
            [
                (number, row_of[ref], count)
                for number, links in registry.number_pages.items()
                for ref, count in links.items()
                if ref in row_of
            ],
        )
        conn.executemany("INSERT INTO meta VALUES (?,?)", [(key, _json(value)) for key, value in meta.items()])
        conn.commit()
    finally:
        conn.close()


def write_bm25(path: Path, corpus_tokens: Sequence[list[str]], settings: Settings) -> None:
    import bm25s

    cfg = settings.index
    retriever = bm25s.BM25(k1=cfg.bm25_k1, b=cfg.bm25_b, method=cfg.bm25_method)
    retriever.index(list(corpus_tokens), show_progress=False)
    retriever.save(str(path), show_progress=False)


def replace_directory(built: Path, target: Path) -> None:
    """Move a finished build into place. The old index is removed only after the new one is in place."""
    if target.exists():
        if not target.is_dir():
            raise IngestError(f"{target} exists and is not a directory.")
        # Hidden files such as a desktop's .DS_Store do not make a directory someone else's.
        contents = [item for item in target.iterdir() if not item.name.startswith(".")]
        if contents and not (target / DB_FILE).is_file():
            raise IngestError(f"{target} is not empty and holds no index; refusing to replace it.")
        old = target.with_name(f".{target.name}.old-{os.getpid()}")
        if old.exists():
            shutil.rmtree(old)
        os.replace(target, old)
        try:
            os.replace(built, target)
        except BaseException:
            os.replace(old, target)
            raise
        shutil.rmtree(old, ignore_errors=True)
    else:
        target.parent.mkdir(parents=True, exist_ok=True)
        os.replace(built, target)


# --------------------------------------------------------------------------- driver


@dataclass
class IngestReport:
    index_dir: Path
    step_seconds: dict[str, float] = field(default_factory=dict)
    step_details: dict[str, Any] = field(default_factory=dict)
    documents: int = 0
    pages: int = 0
    products: int = 0
    article_numbers: int = 0
    unresolved_rows: int = 0
    page_stats: dict[str, int] = field(default_factory=dict)
    vision_not_used: dict[str, int] = field(default_factory=dict)  # file name -> pages
    embedding: dict[str, int] = field(default_factory=dict)
    file_bytes: dict[str, int] = field(default_factory=dict)

    def summary_lines(self) -> list[str]:
        lines = [
            f"documents {self.documents}, pages {self.pages}, products {self.products}, "
            f"article numbers {self.article_numbers}, unresolved rows {self.unresolved_rows}",
            "seconds per step: " + ", ".join(f"{k} {v:.1f}" for k, v in self.step_seconds.items()),
        ]
        if self.page_stats:
            lines.append("pages: " + ", ".join(f"{k} {v}" for k, v in sorted(self.page_stats.items())))
        if self.embedding:
            lines.append("embeddings: " + ", ".join(f"{k} {v}" for k, v in self.embedding.items()))
        lines.append(f"index written to {self.index_dir}")
        return lines


def _dir_sizes(path: Path) -> dict[str, int]:
    sizes: dict[str, int] = {}
    for item in sorted(path.iterdir()):
        if item.is_dir():
            sizes[item.name + "/"] = sum(f.stat().st_size for f in item.rglob("*") if f.is_file())
        else:
            sizes[item.name] = item.stat().st_size
    return sizes


def build_index(
    docs: Sequence[DocInput],
    out_dir: Path,
    settings: Settings,
    sources: SourcesConfig,
    work_dir: Path,
    *,
    client_factory: Callable[[], ModelServerClient] | None = None,
    progress: Progress = logger.info,
    report: IngestReport | None = None,
) -> IngestReport:
    """Steps 7.4 to 7.6 over already loaded documents: registry, identity lines, vectors, BM25, files."""
    if settings.features.use_image_vectors:
        raise IngestError(
            "features.use_image_vectors is on, but page image vectors belong to milestone M9 (PRD section 12) "
            "and are not built. Switch the flag off."
        )
    report = report if report is not None else IngestReport(index_dir=Path(out_dir))
    out_dir = Path(out_dir)
    client_factory = client_factory if client_factory is not None else (lambda: ModelServerClient(settings))
    retrieval = settings.retrieval

    started = time.perf_counter()
    registry_docs = [
        RegistryDoc(
            sha256=doc.sha256,
            file_name=doc.file_name,
            doc_type=doc.doc_type_hint,
            label_products=doc.label.products,
            pages=tuple(RegistryPage(PageRef(doc.sha256, p.page, p.part), p.text) for p in doc.pages),
        )
        for doc in docs
    ]
    registry = build_registry(
        registry_docs,
        sources,
        load_aliases(),
        settings.registry,
        min_digits=retrieval.article_number_min_digits,
        max_digits=retrieval.article_number_max_digits,
    )
    registry_report = registry.report()
    _write_json(work_dir / REGISTRY_REPORT_FILE, registry_report)
    report.step_seconds["registry"] = time.perf_counter() - started
    report.step_details["registry"] = {k: v for k, v in registry_report.items() if k not in ("unresolved", "conflicts")}
    report.step_details["registry"]["conflicts"] = len(registry.conflicts)
    progress(
        f"registry: {len(registry.products)} products {registry_report['products_by_source']}, "
        f"{len(registry.article_numbers)} article numbers, {len(registry.unresolved)} unresolved rows "
        f"({report.step_seconds['registry']:.1f}s)"
    )

    started = time.perf_counter()
    doc_ids = {doc.sha256: doc_id for doc_id, doc in enumerate(docs, start=1)}
    labels = settings.index.doc_type_labels
    pages: list[PageOut] = []
    for doc in docs:
        products = document_identity_products(doc, registry)
        for page in doc.pages:
            identity = identity_line(
                products=products, title=doc.label.title, doc_type=doc.label.doc_type, version=doc.label.version,
                doc_date=doc.label.doc_date, language=page.language, page=page.page, page_count=doc.page_count,
                doc_type_labels=labels,
            )  # fmt: skip
            ref = PageRef(doc.sha256, page.page, page.part)
            pages.append(PageOut(doc_ids[doc.sha256], ref, page, identity, page_full_text(identity, page.text)))
    report.step_seconds["identity"] = time.perf_counter() - started
    progress(f"identity lines: {len(pages)} pages ({report.step_seconds['identity']:.1f}s)")
    if not pages:
        raise IngestError("No pages to index: nothing is parsed yet, or every page was dropped.")

    started = time.perf_counter()
    cache = EmbeddingCache(work_dir / EMBED_CACHE_FILE, settings.models.embedding_dim)
    try:
        text_vecs, embed_stats = embed_documents([p.full_text for p in pages], settings, cache, client_factory, progress)
    finally:
        cache.close()
    report.embedding = embed_stats
    report.step_seconds["embed"] = time.perf_counter() - started
    progress(f"embeddings: {embed_stats['embedded']} new, {embed_stats['cached']} cached ({report.step_seconds['embed']:.1f}s)")

    started = time.perf_counter()
    keys = registry.known_keys()
    corpus = []
    for p in pages:
        mentions = Counter(registry.page_mentions.get(p.ref, Counter()))
        for (key, variant), count in scan_codes(p.identity, keys).items():
            mentions[(registry.resolve(key), variant)] += count
        corpus.append(tokenize(p.full_text, mentions))

    out_dir.parent.mkdir(parents=True, exist_ok=True)
    building = out_dir.with_name(f".{out_dir.name}.building-{os.getpid()}")
    if building.exists():
        shutil.rmtree(building)
    building.mkdir()
    try:
        np.save(building / TEXT_VECS_FILE, text_vecs)
        write_bm25(building / BM25_DIR, corpus, settings)
        counts = {
            "documents": len(docs),
            "pages": len(pages),
            "products": len(registry.products),
            "aliases": len(registry.aliases),
            "article_numbers": len(registry.article_numbers),
        }
        meta = {
            "schema_version": SCHEMA_VERSION,
            "tokenizer_version": TOKENIZER_VERSION,
            "embedding_model": settings.models.embedding,
            "embedding_dim": settings.models.embedding_dim,
            "image_vectors": False,
            "built_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "work_dir": str(Path(work_dir).resolve()),
            "counts": counts,
            "registry_steps": registry.counts,
            "page_stats": report.page_stats,
            "settings": settings.effective_config(),
        }
        write_database(building / DB_FILE, docs, doc_ids, pages, registry, meta)
        replace_directory(building, out_dir)
    except BaseException:
        shutil.rmtree(building, ignore_errors=True)
        raise
    report.step_seconds["index"] = time.perf_counter() - started
    report.file_bytes = _dir_sizes(out_dir)
    progress(f"index: {len(pages)} rows written to {out_dir} ({report.step_seconds['index']:.1f}s)")

    report.documents = len(docs)
    report.pages = len(pages)
    report.products = len(registry.products)
    report.article_numbers = len(registry.article_numbers)
    report.unresolved_rows = len(registry.unresolved)
    return report


def _write_json(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
    os.replace(tmp, path)


def run_ingest(
    raw_dir: Path,
    out_dir: Path,
    settings: Settings | None = None,
    *,
    only: Sequence[str] | None = None,
    force: bool = False,
    skip_parse: bool = False,
    progress: Progress = logger.info,
    client_factory: Callable[[], ModelServerClient] | None = None,
) -> IngestReport:
    """Stage 1: parse, vision, labels, registry, identity lines, index.

    `only` limits parse, vision and labels to matching files (glob on the relative path); the
    registry and index always cover everything parsed so far. `skip_parse` skips parse, vision and
    labels and builds from whatever their caches hold now, for use while another process runs them.
    """
    settings = settings if settings is not None else load_settings()
    if settings.features.use_image_vectors:
        raise IngestError(
            "features.use_image_vectors is on, but page image vectors belong to milestone M9 (PRD section 12) "
            "and are not built. Switch the flag off."
        )
    work_dir = Path(settings.paths.work)
    sources = load_sources()
    report = IngestReport(index_dir=Path(out_dir))

    if skip_parse:
        progress("parse, vision, labels: skipped; building from the caches as they are")
    else:
        started = time.perf_counter()
        parse_report = parse_step.parse_all(Path(raw_dir), work_dir, settings, only=only, force=force, sources=sources)
        report.step_seconds["parse"] = time.perf_counter() - started
        report.step_details["parse"] = _short(parse_report)
        progress(f"parse: done ({report.step_seconds['parse']:.1f}s)")

        started = time.perf_counter()
        vision_report = vision_step.run_vision(work_dir, settings, sources=sources, only=only, force=force)
        report.step_seconds["vision"] = time.perf_counter() - started
        report.step_details["vision"] = _short(vision_report)
        progress(
            f"vision: {vision_report.transcribed} transcribed, {vision_report.cached} cached, "
            f"{vision_report.failed} failed ({report.step_seconds['vision']:.1f}s)"
        )

        started = time.perf_counter()
        label_report = label_step.run_labels(work_dir, settings, sources=sources, only=only, force=force)
        report.step_seconds["labels"] = time.perf_counter() - started
        report.step_details["labels"] = _short(label_report)
        progress(
            f"labels: {label_report.labelled} labelled, {label_report.cached} cached, "
            f"{label_report.failed} failed ({report.step_seconds['labels']:.1f}s)"
        )

    started = time.perf_counter()
    stats: Counter[str] = Counter()
    vision_not_used: Counter[str] = Counter()
    docs = load_documents(work_dir, settings, stats, vision_not_used)
    report.page_stats = dict(stats)
    report.vision_not_used = dict(sorted(vision_not_used.items()))
    report.step_seconds["load"] = time.perf_counter() - started
    progress(
        f"load: {len(docs)} documents, {sum(len(d.pages) for d in docs)} pages "
        f"({', '.join(f'{k} {v}' for k, v in sorted(stats.items())) or 'all native, all labelled'}) "
        f"({report.step_seconds['load']:.1f}s)"
    )

    build_index(docs, Path(out_dir), settings, sources, work_dir, client_factory=client_factory, progress=progress, report=report)
    _write_json(
        work_dir / INGEST_REPORT_FILE,
        {
            "index_dir": str(report.index_dir),
            "step_seconds": report.step_seconds,
            "step_details": report.step_details,
            "documents": report.documents,
            "pages": report.pages,
            "products": report.products,
            "article_numbers": report.article_numbers,
            "unresolved_rows": report.unresolved_rows,
            "page_stats": report.page_stats,
            "vision_not_used": report.vision_not_used,
            "embedding": report.embedding,
            "file_bytes": report.file_bytes,
        },
    )
    return report


def _short(model: Any) -> dict[str, Any]:
    """A step report without its long lists, for the ingest summary."""
    data = model.model_dump(mode="json") if hasattr(model, "model_dump") else dict(model)
    return {k: v for k, v in data.items() if not isinstance(v, (list, dict)) or len(v) <= 20}
