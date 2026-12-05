"""Settings and config file loading.

Everything specific to SFS lives in the `config/` directory (PRD goal G8). This module turns those
files into typed objects, reads the environment variables from PRD hard rule 7, and keeps secrets
out of every repr, log line and error message.
"""

from __future__ import annotations

import fnmatch
import os
import re
from pathlib import Path, PurePosixPath
from typing import Any, Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, SecretStr, ValidationError, field_validator, model_validator

CONFIG_DIR_ENV = "SFS_CONFIG_DIR"
SETTINGS_FILE = "settings.yaml"
SOURCES_FILE = "sources.yaml"
HANDOFFS_FILE = "handoffs.yaml"
GLOSSARY_FILE = "glossary.yaml"
ALIASES_FILE = "aliases.yaml"
DOMAIN_NOTES_FILE = "domain_notes.md"

JsonMode = Literal["json_schema", "json_object", "prompt"]
ParseProfile = Literal["tables", "fast", "skip"]

# httpx's own idle time for a pooled connection (`httpx.Limits.keepalive_expiry`), in seconds.
# Setting `llm.keepalive_s` and `model_server.keepalive_s` to it gives the behaviour from before
# these settings existed; the warm-up opens a gateway connection only above it.
DEFAULT_KEEPALIVE_S = 5.0
# The defaults since 5 December 2026 (config/settings.yaml holds the same values). The gateway closes
# idle connections somewhere between 30 and 75 s, so 25 stays below that.
DEFAULT_LLM_KEEPALIVE_S = 25.0
DEFAULT_MODEL_SERVER_KEEPALIVE_S = 300.0


class ConfigError(Exception):
    """A configuration file, setting or environment variable is missing or invalid."""


class _Strict(BaseModel):
    """Base for config models: unknown keys are errors, so typos do not pass silently."""

    model_config = ConfigDict(extra="forbid")


# --------------------------------------------------------------------------- locations


def repo_root() -> Path:
    """Return the directory that holds both `config/` and `pyproject.toml`.

    Searches upwards from the current working directory first, then from this package's location,
    so the CLI works from any subdirectory and from an installed checkout.
    """
    starts = [Path.cwd().resolve(), Path(__file__).resolve().parent]
    for start in starts:
        for candidate in (start, *start.parents):
            if (candidate / "config").is_dir() and (candidate / "pyproject.toml").is_file():
                return candidate
    raise ConfigError(
        "Cannot find the repository root (a directory with config/ and pyproject.toml). "
        f"Run from inside the repository or set {CONFIG_DIR_ENV}."
    )


def config_dir() -> Path:
    """Return the config directory: `$SFS_CONFIG_DIR` if set, else `<repo root>/config`."""
    override = os.environ.get(CONFIG_DIR_ENV)
    if override:
        path = Path(override).expanduser().resolve()
        if not path.is_dir():
            raise ConfigError(f"{CONFIG_DIR_ENV} points to {path}, which is not a directory.")
        return path
    return repo_root() / "config"


def base_dir() -> Path:
    """Directory that relative paths in settings.yaml and the `.env` file are resolved against."""
    return config_dir().parent


# --------------------------------------------------------------------------- environment


def _parse_env_line(line: str) -> tuple[str, str] | None:
    stripped = line.strip()
    if not stripped or stripped.startswith("#"):
        return None
    if stripped.startswith("export "):
        stripped = stripped[len("export ") :].lstrip()
    key, sep, value = stripped.partition("=")
    key = key.strip()
    if not sep or not key:
        return None
    value = value.strip()
    if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
        value = value[1:-1]
    return key, value


def load_dotenv(path: Path | None = None) -> list[str]:
    """Read `KEY=VALUE` lines from `.env` into the process environment.

    Variables already set in the environment win, so a shell export always overrides the file.
    Returns the names that were set (never the values). A missing file is not an error.
    """
    env_path = path if path is not None else base_dir() / ".env"
    if not env_path.is_file():
        return []
    set_names: list[str] = []
    for line in env_path.read_text(encoding="utf-8").splitlines():
        parsed = _parse_env_line(line)
        if parsed is None:
            continue
        key, value = parsed
        if key not in os.environ:
            os.environ[key] = value
            set_names.append(key)
    return set_names


class EnvConfig(BaseModel):
    """Endpoints and secrets from environment variables (PRD hard rule 7). Secrets are SecretStr."""

    model_config = ConfigDict(frozen=True)

    llm_name: str | None = None
    llm_base_url: str | None = None
    llm_api_key: SecretStr | None = None
    model_server_url: str | None = None
    model_server_token: SecretStr | None = None
    # Optional. Only for a model server behind a private Hugging Face Space, whose edge wants the
    # Hugging Face token in `Authorization`; our own token then goes in `X-Model-Server-Token`.
    hf_token: SecretStr | None = None

    @classmethod
    def from_environ(cls) -> EnvConfig:
        def get(name: str) -> str | None:
            value = os.environ.get(name, "").strip()
            return value or None

        return cls(
            llm_name=get("LLM_NAME"),
            llm_base_url=get("LLM_BASE_URL"),
            llm_api_key=get("LLM_API_KEY"),
            model_server_url=get("MODEL_SERVER_URL"),
            model_server_token=get("MODEL_SERVER_TOKEN"),
            hf_token=get("HF_TOKEN"),
        )

    def require(self, name: str) -> str:
        """Return the variable's value, or raise ConfigError naming it. Secret values are unwrapped."""
        field = name.lower()
        if field not in type(self).model_fields:
            raise ConfigError(f"Unknown environment setting {name}.")
        value = getattr(self, field)
        if value is None:
            raise ConfigError(f"Environment variable {name} is not set. Put it in .env or export it.")
        return value.get_secret_value() if isinstance(value, SecretStr) else value

    def public_summary(self) -> dict[str, Any]:
        """Non-secret view for saved run configs: endpoints in clear, secrets only as set or not set."""
        return {
            "LLM_NAME": self.llm_name,
            "LLM_BASE_URL": self.llm_base_url,
            "LLM_API_KEY_set": self.llm_api_key is not None,
            "MODEL_SERVER_URL": self.model_server_url,
            "MODEL_SERVER_TOKEN_set": self.model_server_token is not None,
            "HF_TOKEN_set": self.hf_token is not None,
        }


# --------------------------------------------------------------------------- settings.yaml


class PathsSettings(_Strict):
    raw: Path
    work: Path
    index: Path
    eval: Path
    page_images: Path


class LanguageSettings(_Strict):
    keep: list[str] = Field(min_length=1)
    drop_min_confidence: float = Field(ge=0, le=1)
    drop_min_letters: int = Field(ge=0)
    drop_min_letter_ratio: float = Field(ge=0, le=1)
    drop_languages: list[str] = Field(default_factory=list)
    max_unreadable_ratio: float = Field(ge=0, le=1)

    @field_validator("keep")
    @classmethod
    def _lower(cls, value: list[str]) -> list[str]:
        return [code.strip().lower() for code in value]


class IngestSettings(_Strict):
    vision_min_chars: int = Field(ge=0)
    image_scale: float = Field(gt=0)
    image_max_side_px: int = Field(gt=0)
    xlsx_rows_per_page: int = Field(gt=0)
    transcript_words_per_block: int = Field(gt=0)
    label_second_page_chars: int = Field(ge=0)
    parse_workers: int = Field(ge=1)
    docling_threads: int = Field(ge=1)
    vision_workers: int = Field(ge=1)
    label_workers: int = Field(ge=1)
    vision_max_tokens: int = Field(gt=0)
    vision_retry_max_tokens: int = Field(gt=0)
    vision_timeout_s: float = Field(gt=0)
    label_max_tokens: int = Field(gt=0)
    label_first_page_chars: int = Field(gt=0)
    label_json_mode: JsonMode
    label_path_skip_components: int = Field(ge=0)
    vision_repeat_min_chars: int = Field(gt=0)
    vision_char_run_max: int = Field(gt=0)
    vision_fallback_max_tokens: int = Field(gt=0)
    tables_workers: int = Field(ge=1)
    min_free_disk_mb: int = Field(ge=0)
    pdf_pages_per_chunk: int = Field(ge=1)
    image_jpeg_quality: int = Field(ge=1, le=100)
    table_cell_overlap_ratio: float = Field(gt=0, le=1)
    native_same_line_ratio: float = Field(gt=0)
    native_paragraph_gap_ratio: float = Field(gt=0)
    transcript_empty_markers: list[str] = Field(default_factory=list)


class LLMSettings(_Strict):
    temperature: float = Field(ge=0)
    answer_max_tokens: int = Field(gt=0)
    answer_retry_max_tokens: int = Field(gt=0)  # limit of the one retry after a reply cut off at answer_max_tokens
    timeout_s: float = Field(gt=0)
    max_parallel_calls: int = Field(ge=1)
    json_mode: JsonMode
    label_model: str | None = None
    vision_model: str | None = None
    retry_attempts: int = Field(ge=0)
    retry_base_delay_s: float = Field(ge=0)
    retry_max_delay_s: float = Field(ge=0)
    keepalive_s: float = Field(default=DEFAULT_LLM_KEEPALIVE_S, gt=0)  # idle time of a pooled gateway connection


class ModelSettings(_Strict):
    embedding: str
    embedding_dim: int = Field(gt=0)
    reranker_fallback: str


class RetrievalSettings(_Strict):
    product_pool_size: int = Field(ge=0)
    number_pool_size: int = Field(ge=0)
    broad_pool_size: int = Field(ge=0)
    rrf_k: int = Field(gt=0)
    product_guarantee: int = Field(ge=0)
    number_guarantee: int = Field(ge=0)
    max_products: int = Field(ge=0)
    # Rule 4 of `entities._resolve_span`: a single letter after a size keeps its place in the variant even
    # when whitespace stands between them ('AB-1×120 e'). False: only a letter glued to the size is kept.
    size_letter_across_space: bool = True
    article_number_min_digits: int = Field(gt=0)
    article_number_max_digits: int = Field(gt=0)
    context_max_tokens: int = Field(gt=0)
    small_document_pages: int = Field(ge=0)
    rerank_max_tokens: int = Field(gt=0)
    doc_type_priority_weight: float = Field(ge=0)
    newest_date_bonus: float = Field(ge=0)
    fusion_list_size: int = Field(gt=0)
    small_document_top_pages: int = Field(ge=0)
    chars_per_token: float = Field(gt=0)
    translate_max_tokens: int = Field(gt=0)
    rerank_instruction: str = Field(min_length=1)
    pinned_doc_types: list[str]
    pinned_max_pages: int = Field(ge=1)
    own_document_pages: int = Field(ge=0)
    own_pool_pages: int = Field(ge=1)
    # Order of the context documents (retrieval/context.py): "best_first" puts the best ranked document
    # first, "best_last" puts it last, next to the question. Pinned documents come first in both.
    context_order: Literal["best_first", "best_last"]
    # Relevance floor for fill pages (retrieval/context.py): a fill page whose re-ranker score is below
    # this share of the best re-ranker score of the selection is left out. 0 = off; at most 1, so the
    # best page always passes.
    fill_min_score_ratio: float = Field(ge=0, le=1)

    @field_validator("pinned_doc_types", mode="before")
    @classmethod
    def _type_list(cls, value: Any) -> Any:
        """Also read the --flags form, where commas separate overrides: 'a;b', '[a;b]', '[]' or none."""
        if value is None:
            return []
        if isinstance(value, str):
            inner = value.strip().removeprefix("[").removesuffix("]")
            return [part.strip().strip("'\"") for part in inner.split(";") if part.strip()]
        return value

    @model_validator(mode="after")
    def _digit_range(self) -> RetrievalSettings:
        if self.article_number_min_digits > self.article_number_max_digits:
            raise ValueError("article_number_min_digits must not exceed article_number_max_digits")
        return self


class AnswerSettings(_Strict):
    number_check_min_digits: int = Field(gt=0)
    collection_description: str = Field(min_length=1)
    uncited_message: dict[str, str]

    @field_validator("uncited_message")
    @classmethod
    def _uncited_has_english(cls, value: dict[str, str]) -> dict[str, str]:
        cleaned = {code.strip().lower(): text.strip() for code, text in value.items()}
        if not cleaned.get("en"):
            raise ValueError("uncited_message needs an 'en' entry; it is used for languages not listed")
        return cleaned

    def uncited_message_for(self, language: str) -> str:
        return self.uncited_message.get(language.strip().lower()) or self.uncited_message["en"]

    pointer_overlap_skip: float = Field(gt=0, le=1)
    pointer_word_min_chars: int = Field(ge=1)
    evidence_max_rows: int = Field(ge=0)  # rows in the <evidence> block (answer/evidence.py); 0 turns it off
    evidence_fill_headers: list[str]  # column headers whose empty cells are filled from above in evidence rows
    # Harness settings of 5 December 2026. Each first value is the behaviour before that day; the others are
    # switched on per run with --flags and become a default only after a measurement (docs/decisions.md).
    repair_short_ids: bool  # replace an internal document id (D1, D2) in the answer text by the document title
    clarify_codes: Literal["keep", "strip", "retry"]  # product codes in a question back that the question did not name
    unsupported_codes: Literal["off", "flag", "retry"]  # a product code in an answer, neither in the question nor on a cited page
    reasoning_style: Literal["named", "parts"]  # what the reasoning field asks for (answer/prompt.py)
    extras_wording: Literal["examples", "general"]  # how the answer field describes the facts to add after the direct answer
    evidence_position: Literal["before_context", "after_context"]  # where the <evidence> block stands in the user message
    closing_reminder: bool  # a short reminder of the main rules right before the question
    synthesis_rule: bool  # one rule for comparisons and 'which product suits this use' questions
    unknown_code_note: bool  # tell the model when a product code of the question stands in no document
    # Sizes given apart from a product name ('the AB-1 in 80 and 120') read as sized products, at most this
    # many per product (answer/evidence.py `sizes_apart`); more are ambiguous and none is used. 1 = before 5 Dec.
    sizes_apart_max: int = Field(default=1, ge=1)
    # Table reading of the evidence block (answer/evidence.py docstring). evidence_conflict_rows=one_per_doc is the
    # default since 5 December 2026 ("all" gives the behaviour before); the other two defaults are the behaviour before.
    evidence_fill_strict: bool = False  # fill only clean pack unit columns; a merged or shifted one gets a table check line
    evidence_conflict_rows: Literal["all", "one_per_doc"] = "one_per_doc"  # "all" before 5 Dec
    single_size_as_sized: bool = False  # a product named without a size whose registry knows one size is that size



class FeatureFlags(_Strict):
    """The seven switches compared in PRD section 11."""

    use_bm25: bool
    use_image_vectors: bool
    use_rerank: bool
    reranker: str
    context_pages: int = Field(ge=1)
    translate_query: bool
    vision_at_answer: bool


class SmokeSettings(_Strict):
    burst_calls: int = Field(ge=1)
    max_tokens: int = Field(gt=0)


EvalSetName = Literal["train", "extra", "test"]
LookupShape = Literal["product_of_number", "number_of_product"]  # see eval/lookup.py


class EvalSettings(_Strict):
    """Evaluation harness (PRD section 11)."""

    practice_dir: Path
    set_files: dict[EvalSetName, str]
    judge_model: str | None = None
    judge_temperature: float = Field(ge=0)
    judge_max_tokens: int = Field(gt=0)
    judge_workers: int = Field(ge=1)
    judge_cache_file: str = Field(min_length=1)
    time_percentile: float = Field(gt=0, lt=100)
    lookup_count: int = Field(ge=1)
    lookup_seed: int
    lookup_max_per_product: int = Field(ge=1)
    lookup_doc_types: list[str] = Field(min_length=1)
    lookup_workers: int = Field(ge=1)
    lookup_questions: dict[LookupShape, dict[str, str]]

    @field_validator("lookup_questions")
    @classmethod
    def _lookup_wordings(cls, value: dict[LookupShape, dict[str, str]]) -> dict[LookupShape, dict[str, str]]:
        placeholder = {"product_of_number": "{number}", "number_of_product": "{code}"}
        missing = [shape for shape in placeholder if not value.get(shape)]
        if missing:
            raise ValueError(f"needs wordings for {', '.join(missing)}")
        if set(value["product_of_number"]) != set(value["number_of_product"]):
            raise ValueError("both shapes need the same languages")
        for shape, wordings in value.items():
            for language, text in wordings.items():
                if placeholder[shape] not in text:
                    raise ValueError(f"{shape}.{language} must contain {placeholder[shape]}")
        return value

    def set_path(self, name: EvalSetName) -> Path:
        """Practice file for a set name; a relative practice_dir is resolved against the repository root."""
        directory = self.practice_dir if self.practice_dir.is_absolute() else base_dir() / self.practice_dir
        return directory / self.set_files[name]


class BatchSettings(_Strict):
    """Batch runner (PRD section 10)."""

    header_scan_rows: int = Field(ge=1)
    csv_fallback_encoding: str = Field(min_length=1)
    xlsx_min_column_width: int = Field(ge=1)
    xlsx_max_column_width: int = Field(ge=1)
    xlsx_column_padding: int = Field(ge=0)


class RegistryBuildSettings(_Strict):
    """Product registry rules (PRD 7.4). The file name patterns live in sources.yaml."""

    article_number_doc_types: list[str] = Field(min_length=1)
    new_product_doc_types: list[str] = Field(default_factory=list)
    code_cell_max_chars: int = Field(gt=0)
    code_cell_max_words: int = Field(ge=1)
    product_table_code_headers: list[str]
    product_table_number_headers: list[str]
    name_min_letters: int = Field(ge=1)
    date_years: tuple[int, int]
    new_product_min_sizes: int = Field(ge=1)
    doc_link_max_products: int = Field(ge=0)


class IndexSettings(_Strict):
    """Index build (PRD 7.5, 7.6)."""

    bm25_k1: float = Field(gt=0)
    bm25_b: float = Field(ge=0, le=1)
    bm25_method: Literal["robertson", "atire", "bm25l", "bm25+", "lucene"]
    embed_workers: int = Field(ge=1)
    doc_type_labels: dict[str, str] = Field(default_factory=dict)


class ModelServerClientSettings(_Strict):
    """Client side of the model server (PRD section 8). Batch sizes must stay within the server's limits."""

    timeout_s: float = Field(gt=0)
    connect_timeout_s: float = Field(gt=0)
    embed_batch_size: int = Field(ge=1)
    image_batch_size: int = Field(ge=1)
    rerank_batch_size: int = Field(ge=1)
    max_connections: int = Field(ge=1)
    retry_attempts: int = Field(ge=0)
    retry_base_delay_s: float = Field(ge=0)
    retry_max_delay_s: float = Field(ge=0)
    keepalive_s: float = Field(default=DEFAULT_MODEL_SERVER_KEEPALIVE_S, gt=0)  # idle time of a pooled connection


class ServeSettings(_Strict):
    """HTTP API for the browser UI (PRD section 10, src/sfs_assistant/api.py)."""

    host: str = Field(min_length=1)
    port: int = Field(ge=1, le=65535)
    cors_origin_regex: str = Field(min_length=1)
    # Folder of the browser UI served at `/`; a relative path is resolved against the repository root.
    ui_dir: Path = Path("src/ui-react/dist")
    # Append "[1] [2] ..." for all sources to the top-level answer of an `answer` reply (see settings.yaml).
    append_source_marks: bool = True
    # Offer POST /ask/stream, the answer streamed as it is written (see settings.yaml).
    stream_answers: bool = True

    @field_validator("cors_origin_regex")
    @classmethod
    def _valid_regex(cls, value: str) -> str:
        try:
            re.compile(value)
        except re.error as error:
            raise ValueError(f"is not a valid regular expression: {error}") from None
        return value


class Settings(_Strict):
    paths: PathsSettings
    languages: LanguageSettings
    ingest: IngestSettings
    llm: LLMSettings
    models: ModelSettings
    retrieval: RetrievalSettings
    answer: AnswerSettings
    features: FeatureFlags
    smoke: SmokeSettings
    eval: EvalSettings
    batch: BatchSettings
    registry: RegistryBuildSettings
    index: IndexSettings
    model_server: ModelServerClientSettings
    serve: ServeSettings
    env: EnvConfig = Field(default_factory=EnvConfig, exclude=True)

    # ---- model ids, resolved against LLM_NAME

    def answer_model(self) -> str:
        return self.env.require("LLM_NAME")

    def judge_model(self) -> str:
        return self.eval.judge_model or self.answer_model()

    def label_model(self) -> str:
        return self.llm.label_model or self.answer_model()

    def vision_model(self) -> str:
        return self.llm.vision_model or self.answer_model()

    # ---- overrides and dumps

    def with_overrides(self, spec: str | None) -> Settings:
        """Return a copy with overrides applied, for `sfs eval --flags ...`.

        `spec` is a comma-separated list of `key=value`. A bare key names a feature flag
        (`use_bm25=false`); a dotted key names any setting (`retrieval.broad_pool_size=20`).
        Values are coerced to the setting's type; `null` or `none` clears an optional value.
        """
        if not spec or not spec.strip():
            return self
        data = self.model_dump(mode="json")
        for item in spec.split(","):
            item = item.strip()
            if not item:
                continue
            key, sep, raw_value = item.partition("=")
            key = key.strip()
            if not sep or not key:
                raise ConfigError(f"Override '{item}' must have the form key=value.")
            dotted = key if "." in key else f"features.{key}"
            section, _, field = dotted.partition(".")
            if section not in data or not isinstance(data[section], dict) or field not in data[section]:
                known = ", ".join(type(self.features).model_fields)
                raise ConfigError(f"Unknown setting '{key}'. Feature flags are: {known}. Other settings use section.key.")
            value = raw_value.strip()
            data[section][field] = None if value.lower() in {"null", "none"} else value
        return _validate_settings(data, env=self.env, source="--flags")

    def effective_config(self) -> dict[str, Any]:
        """Full effective configuration without secrets, for saving next to eval runs."""
        dump = self.model_dump(mode="json")
        dump["environment"] = self.env.public_summary()
        return dump


def _format_validation_error(error: ValidationError, source: str) -> str:
    lines = []
    for item in error.errors():
        location = ".".join(str(part) for part in item["loc"]) or "(top level)"
        lines.append(f"  {location}: {item['msg']}")
    return f"Invalid settings in {source}:\n" + "\n".join(lines)


def _validate_settings(data: dict[str, Any], *, env: EnvConfig, source: str) -> Settings:
    try:
        return Settings.model_validate({**data, "env": env})
    except ValidationError as error:
        raise ConfigError(_format_validation_error(error, source)) from None


def _read_yaml(path: Path) -> Any:
    if not path.is_file():
        raise ConfigError(f"Config file not found: {path}")
    try:
        return yaml.safe_load(path.read_text(encoding="utf-8"))
    except yaml.YAMLError as error:
        raise ConfigError(f"{path} is not valid YAML: {error}") from None


def load_settings(path: Path | None = None, *, load_env_file: bool = True) -> Settings:
    """Load settings.yaml and the environment.

    Relative paths become absolute under the parent of the config directory (the repo root), and
    `.env` is read from that same directory.
    """
    settings_path = (path if path is not None else config_dir() / SETTINGS_FILE).resolve()
    root = settings_path.parent.parent
    if load_env_file:
        load_dotenv(root / ".env")
    data = _read_yaml(settings_path)
    if not isinstance(data, dict):
        raise ConfigError(f"{settings_path} must contain a mapping at the top level.")
    paths = data.get("paths")
    if isinstance(paths, dict):
        data["paths"] = {
            key: str(value if Path(str(value)).is_absolute() else root / str(value)) for key, value in paths.items()
        }
    serve = data.get("serve")
    if isinstance(serve, dict):
        ui_dir = Path(str(serve.get("ui_dir") or ServeSettings.model_fields["ui_dir"].default))
        serve["ui_dir"] = str(ui_dir if ui_dir.is_absolute() else root / ui_dir)
    return _validate_settings(data, env=EnvConfig.from_environ(), source=str(settings_path))


# --------------------------------------------------------------------------- other config files


def _validate_file(model: type[BaseModel], data: Any, path: Path) -> Any:
    try:
        return model.model_validate(data if data is not None else {})
    except ValidationError as error:
        raise ConfigError(_format_validation_error(error, str(path))) from None


class Handoff(_Strict):
    id: str = Field(min_length=1)
    applies_when: str = Field(min_length=1)
    pointer: str = Field(min_length=1)  # English
    translations: dict[str, str] = Field(default_factory=dict)  # ISO 639-1 code -> pointer in that language
    default: bool = False

    @field_validator("translations", mode="before")
    @classmethod
    def _clean_translations(cls, value: Any) -> Any:
        # YAML `translations:` with nothing after it loads as None.
        if value is None:
            return {}
        if isinstance(value, dict):
            return {str(code).strip().lower(): str(text).strip() for code, text in value.items()}
        return value

    def pointer_for(self, language: str) -> str:
        """The pointer in the given language, or the English pointer if there is no translation."""
        return self.translations.get(language.strip().lower()) or self.pointer


class HandoffsFile(_Strict):
    handoffs: list[Handoff] = Field(min_length=1)

    @model_validator(mode="after")
    def _check(self) -> HandoffsFile:
        ids = [entry.id for entry in self.handoffs]
        if len(ids) != len(set(ids)):
            raise ValueError("handoff ids must be unique")
        if sum(entry.default for entry in self.handoffs) != 1:
            raise ValueError("exactly one handoff must have default: true")
        return self


def load_handoffs(path: Path | None = None) -> list[Handoff]:
    file_path = path if path is not None else config_dir() / HANDOFFS_FILE
    return _validate_file(HandoffsFile, _read_yaml(file_path), file_path).handoffs


def load_domain_notes(path: Path | None = None) -> str:
    """Return the reading conventions appended to the answering system prompt (PRD 9.4)."""
    file_path = path if path is not None else config_dir() / DOMAIN_NOTES_FILE
    if not file_path.is_file():
        raise ConfigError(f"Config file not found: {file_path}")
    return file_path.read_text(encoding="utf-8").strip()


class GlossaryFile(_Strict):
    terms: dict[str, dict[str, list[str]]] = Field(default_factory=dict)

    @field_validator("terms", mode="before")
    @classmethod
    def _empty_maps(cls, value: Any) -> Any:
        # YAML `de:` with nothing after it loads as None; treat it as an empty map.
        if isinstance(value, dict):
            return {lang: (terms if terms is not None else {}) for lang, terms in value.items()}
        return value

    @field_validator("terms")
    @classmethod
    def _normalise(cls, value: dict[str, dict[str, list[str]]]) -> dict[str, dict[str, list[str]]]:
        result: dict[str, dict[str, list[str]]] = {}
        for lang, mapping in value.items():
            lang_key = lang.strip().lower()
            entries: dict[str, list[str]] = {}
            for term, english in mapping.items():
                key = term.strip().lower()
                if not key:
                    raise ValueError(f"empty term in language '{lang}'")
                cleaned = [word.strip() for word in english if word.strip()]
                if not cleaned:
                    raise ValueError(f"term '{term}' in language '{lang}' has no English terms")
                if key in entries:
                    raise ValueError(f"term '{term}' appears twice in language '{lang}' (keys are case-insensitive)")
                entries[key] = cleaned
            result[lang_key] = entries
        return result


def load_glossary(path: Path | None = None) -> dict[str, dict[str, list[str]]]:
    """Return `{language: {term (lower case): [english terms]}}`."""
    file_path = path if path is not None else config_dir() / GLOSSARY_FILE
    return _validate_file(GlossaryFile, _read_yaml(file_path), file_path).terms


class Alias(_Strict):
    alias: str = Field(min_length=1)
    product: str = Field(min_length=1)


class AliasesFile(_Strict):
    aliases: list[Alias] | None = None


def load_aliases(path: Path | None = None) -> list[Alias]:
    file_path = path if path is not None else config_dir() / ALIASES_FILE
    return _validate_file(AliasesFile, _read_yaml(file_path), file_path).aliases or []


_GLOB_CHARS = re.compile(r"[*?\[]")


class SourceRule(_Strict):
    id: str = ""  # stable name recorded in the parse manifest; derived from the pattern when left out
    pattern: str = Field(min_length=1)
    doc_type: str
    priority: int
    parse_profile: ParseProfile

    @model_validator(mode="after")
    def _default_id(self) -> SourceRule:
        if not self.id:
            self.id = re.sub(r"[^a-z0-9]+", "_", self.pattern.lower()).strip("_") or "rule"
        return self

    def matches(self, relative_path: str) -> bool:
        """True if the path (relative to the raw data directory) falls under this rule."""
        path = PurePosixPath(relative_path.replace("\\", "/")).as_posix().lower()
        pattern = self.pattern.replace("\\", "/").strip("/").lower()
        if _GLOB_CHARS.search(pattern):
            return fnmatch.fnmatchcase(path, pattern)
        return path == pattern or path.startswith(pattern + "/")


class SystemEntry(_Strict):
    name: str = Field(min_length=1)
    kind: Literal["system"] = "system"


class RegistrySettings(_Strict):
    filename_patterns: dict[str, list[str]] = Field(default_factory=dict)

    @field_validator("filename_patterns")
    @classmethod
    def _compile(cls, value: dict[str, list[str]]) -> dict[str, list[str]]:
        for doc_type, patterns in value.items():
            for pattern in patterns:
                try:
                    compiled = re.compile(pattern)
                except re.error as error:
                    raise ValueError(f"pattern {pattern!r} for {doc_type} is not a valid regex: {error}") from None
                if "code" not in compiled.groupindex:
                    raise ValueError(f"pattern {pattern!r} for {doc_type} has no named group 'code'")
        return value

    def compiled(self) -> dict[str, list[re.Pattern[str]]]:
        return {doc_type: [re.compile(p) for p in patterns] for doc_type, patterns in self.filename_patterns.items()}


class SourcesConfig(_Strict):
    doc_types: list[str] = Field(min_length=1)
    rules: list[SourceRule] = Field(default_factory=list)
    vision_always: list[str] = Field(default_factory=list)
    registry: RegistrySettings = Field(default_factory=RegistrySettings)
    systems: list[SystemEntry] = Field(default_factory=list)

    @model_validator(mode="after")
    def _check_doc_types(self) -> SourcesConfig:
        if len(self.doc_types) != len(set(self.doc_types)):
            raise ValueError("doc_types must be unique")
        rule_ids = [rule.id for rule in self.rules]
        if len(rule_ids) != len(set(rule_ids)):
            raise ValueError("rule ids must be unique")
        known = set(self.doc_types)
        for index, rule in enumerate(self.rules):
            if rule.doc_type not in known:
                raise ValueError(f"rules[{index}] ({rule.pattern!r}) has unknown doc_type '{rule.doc_type}'")
        for doc_type in self.registry.filename_patterns:
            if doc_type not in known:
                raise ValueError(f"registry.filename_patterns has unknown doc_type '{doc_type}'")
        return self

    def rule_for(self, relative_path: str) -> SourceRule | None:
        """First rule that matches the path, or None."""
        return next((rule for rule in self.rules if rule.matches(relative_path)), None)

    def vision_always_for(self, relative_path: str) -> bool:
        """True if the file name matches a `vision_always` pattern."""
        name = PurePosixPath(relative_path.replace("\\", "/")).name.lower()
        return any(fnmatch.fnmatchcase(name, pattern.lower()) for pattern in self.vision_always)


def load_sources(path: Path | None = None) -> SourcesConfig:
    file_path = path if path is not None else config_dir() / SOURCES_FILE
    return _validate_file(SourcesConfig, _read_yaml(file_path), file_path)
