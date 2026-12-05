from __future__ import annotations

import json
import os
from pathlib import Path

import pytest
import yaml

from sfs_assistant.config import (
    ConfigError,
    EnvConfig,
    config_dir,
    load_aliases,
    load_domain_notes,
    load_dotenv,
    load_glossary,
    load_handoffs,
    load_settings,
    load_sources,
)
from tests.conftest import FAKE_KEY


def _write_yaml(path: Path, data: object) -> Path:
    path.write_text(yaml.safe_dump(data, sort_keys=False), encoding="utf-8")
    return path


def _edit_settings(config: Path, section: str, key: str, value: object) -> None:
    path = config / "settings.yaml"
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    data[section][key] = value
    _write_yaml(path, data)


# --------------------------------------------------------------------------- .env and secrets


def test_dotenv_sets_missing_variables_and_keeps_existing(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    env_file = tmp_path / ".env"
    env_file.write_text(
        "# comment line\n"
        "\n"
        "LLM_NAME=from-file\n"
        "export LLM_BASE_URL='http://quoted.invalid'\n"
        'LLM_API_KEY="sk-from-file"\n'
        "NOT A PAIR\n",
        encoding="utf-8",
    )
    monkeypatch.setenv("LLM_NAME", "from-shell")

    set_names = load_dotenv(env_file)

    assert os.environ["LLM_NAME"] == "from-shell"
    assert os.environ["LLM_BASE_URL"] == "http://quoted.invalid"
    assert os.environ["LLM_API_KEY"] == "sk-from-file"
    assert sorted(set_names) == ["LLM_API_KEY", "LLM_BASE_URL"]


def test_missing_dotenv_is_not_an_error(tmp_path: Path) -> None:
    assert load_dotenv(tmp_path / "absent.env") == []


def test_settings_read_dotenv_next_to_config_dir(isolated_config: Path) -> None:
    (isolated_config.parent / ".env").write_text("LLM_NAME=from-dotenv\n", encoding="utf-8")
    settings = load_settings()
    assert settings.answer_model() == "from-dotenv"


def test_secrets_never_appear_in_repr_or_dump(fake_env: None, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("MODEL_SERVER_TOKEN", "token-secret-987")
    settings = load_settings(load_env_file=False)

    text = repr(settings) + str(settings) + repr(settings.env) + json.dumps(settings.effective_config())
    assert FAKE_KEY not in text
    assert "token-secret-987" not in text
    assert settings.effective_config()["environment"]["LLM_API_KEY_set"] is True
    assert settings.env.require("LLM_API_KEY") == FAKE_KEY


def test_missing_environment_variable_is_named(monkeypatch: pytest.MonkeyPatch) -> None:
    settings = load_settings(load_env_file=False)
    with pytest.raises(ConfigError, match="LLM_NAME"):
        settings.answer_model()
    with pytest.raises(ConfigError, match="MODEL_SERVER_URL"):
        settings.env.require("MODEL_SERVER_URL")


def test_blank_environment_variable_counts_as_missing(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("LLM_API_KEY", "   ")
    assert EnvConfig.from_environ().llm_api_key is None


# --------------------------------------------------------------------------- locations


def test_config_dir_override_must_exist(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SFS_CONFIG_DIR", str(tmp_path / "missing"))
    with pytest.raises(ConfigError, match="SFS_CONFIG_DIR"):
        config_dir()


def test_relative_paths_resolve_under_repo_root(isolated_config: Path) -> None:
    settings = load_settings(load_env_file=False)
    assert settings.paths.raw == isolated_config.parent / "data" / "raw"
    assert settings.paths.page_images.is_absolute()


def test_ui_dir_resolves_under_repo_root(isolated_config: Path, tmp_path: Path) -> None:
    assert load_settings(load_env_file=False).serve.ui_dir == isolated_config.parent / "src" / "ui-react" / "dist"
    _edit_settings(isolated_config, "serve", "ui_dir", str(tmp_path / "elsewhere"))
    assert load_settings(load_env_file=False).serve.ui_dir == tmp_path / "elsewhere"
    path = isolated_config / "settings.yaml"
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    del data["serve"]["ui_dir"]
    _write_yaml(path, data)
    assert load_settings(load_env_file=False).serve.ui_dir == isolated_config.parent / "src" / "ui-react" / "dist"


# --------------------------------------------------------------------------- settings.yaml


def test_shipped_settings_hold_prd_defaults(fake_env: None) -> None:
    settings = load_settings(load_env_file=False)
    assert settings.languages.keep == ["en", "de", "fr", "it"]
    assert settings.ingest.vision_min_chars == 60
    assert settings.llm.temperature == 0
    assert settings.llm.answer_max_tokens == 700
    r = settings.retrieval
    assert (r.product_pool_size, r.number_pool_size, r.broad_pool_size, r.rrf_k) == (15, 10, 30, 60)
    assert (r.product_guarantee, r.number_guarantee, r.max_products) == (3, 2, 4)
    assert (r.context_max_tokens, r.small_document_pages, r.rerank_max_tokens) == (12000, 6, 1024)
    assert settings.features.context_pages == 8
    assert settings.models.embedding_dim == 768
    assert settings.label_model() == "apertus-test"
    assert settings.vision_model() == "apertus-test"


def test_unknown_settings_key_is_named(isolated_config: Path) -> None:
    _edit_settings(isolated_config, "retrieval", "broad_pool_sise", 30)
    with pytest.raises(ConfigError, match=r"retrieval\.broad_pool_sise"):
        load_settings(load_env_file=False)


def test_bad_settings_value_is_named(isolated_config: Path) -> None:
    _edit_settings(isolated_config, "llm", "json_mode", "xml")
    with pytest.raises(ConfigError, match=r"llm\.json_mode"):
        load_settings(load_env_file=False)


def test_separate_label_model_wins_over_llm_name(isolated_config: Path, fake_env: None) -> None:
    _edit_settings(isolated_config, "llm", "label_model", "apertus-v1-5-8b")
    settings = load_settings(load_env_file=False)
    assert settings.label_model() == "apertus-v1-5-8b"
    assert settings.vision_model() == "apertus-test"


# --------------------------------------------------------------------------- flag overrides


def test_flag_overrides_coerce_types_and_leave_original_alone() -> None:
    settings = load_settings(load_env_file=False)
    changed = settings.with_overrides(
        "use_bm25=false, context_pages=6,reranker=Qwen/Qwen3-Reranker-0.6B,retrieval.broad_pool_size=20"
    )
    assert changed.features.use_bm25 is False
    assert changed.features.context_pages == 6
    assert changed.features.reranker == "Qwen/Qwen3-Reranker-0.6B"
    assert changed.retrieval.broad_pool_size == 20
    assert settings.features.use_bm25 is True
    assert settings.features.context_pages == 8


def test_context_order_and_fill_floor_defaults_and_flags() -> None:
    settings = load_settings(load_env_file=False)
    # Shipped defaults are the behaviour from before the settings existed.
    assert settings.retrieval.context_order == "best_first"
    assert settings.retrieval.fill_min_score_ratio == 0
    changed = settings.with_overrides("retrieval.context_order=best_last,retrieval.fill_min_score_ratio=0.25")
    assert changed.retrieval.context_order == "best_last"
    assert changed.retrieval.fill_min_score_ratio == 0.25
    assert settings.with_overrides("retrieval.fill_min_score_ratio=1").retrieval.fill_min_score_ratio == 1


@pytest.mark.parametrize(
    ("spec", "message"),
    [
        ("retrieval.context_order=best_middle", r"retrieval\.context_order"),
        ("retrieval.fill_min_score_ratio=1.01", r"retrieval\.fill_min_score_ratio"),
        ("retrieval.fill_min_score_ratio=-0.5", r"retrieval\.fill_min_score_ratio"),
    ],
)
def test_bad_context_order_or_floor_is_rejected(spec: str, message: str) -> None:
    with pytest.raises(ConfigError, match=message):
        load_settings(load_env_file=False).with_overrides(spec)


def test_context_order_and_fill_floor_are_required_in_settings_file(isolated_config: Path) -> None:
    path = isolated_config / "settings.yaml"
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    del data["retrieval"]["fill_min_score_ratio"]
    _write_yaml(path, data)
    with pytest.raises(ConfigError, match=r"retrieval\.fill_min_score_ratio"):
        load_settings(load_env_file=False)


def test_flag_override_null_clears_optional_value(isolated_config: Path) -> None:
    _edit_settings(isolated_config, "llm", "vision_model", "apertus-v1-5-8b")
    settings = load_settings(load_env_file=False)
    assert settings.with_overrides("llm.vision_model=null").llm.vision_model is None


def test_empty_flag_override_returns_same_settings() -> None:
    settings = load_settings(load_env_file=False)
    assert settings.with_overrides("") is settings
    assert settings.with_overrides(None) is settings


@pytest.mark.parametrize(
    ("spec", "message"),
    [
        ("use_bm2=false", "Unknown setting 'use_bm2'"),
        ("retrieval.nope=1", "Unknown setting 'retrieval.nope'"),
        ("context_pages=many", r"features\.context_pages"),
        ("use_bm25", "key=value"),
    ],
)
def test_bad_flag_overrides_are_rejected(spec: str, message: str) -> None:
    settings = load_settings(load_env_file=False)
    with pytest.raises(ConfigError, match=message):
        settings.with_overrides(spec)


def test_overrides_keep_environment(fake_env: None) -> None:
    settings = load_settings(load_env_file=False).with_overrides("use_rerank=false")
    assert settings.answer_model() == "apertus-test"


def test_effective_config_is_json_and_complete() -> None:
    dump = load_settings(load_env_file=False).effective_config()
    json.dumps(dump)
    assert set(dump["features"]) == {
        "use_bm25",
        "use_image_vectors",
        "use_rerank",
        "reranker",
        "context_pages",
        "translate_query",
        "vision_at_answer",
    }
    assert "env" not in dump


# --------------------------------------------------------------------------- sources.yaml


def _sources(**overrides: object) -> dict[str, object]:
    data: dict[str, object] = {
        "doc_types": ["product_sheet", "fr_info", "other"],
        "rules": [
            {"pattern": "Product Sheets", "doc_type": "product_sheet", "priority": 10, "parse_profile": "tables"},
            {"pattern": "FR Infos/*.pdf", "doc_type": "fr_info", "priority": 3, "parse_profile": "fast"},
            {"pattern": "FR Images", "doc_type": "other", "priority": 0, "parse_profile": "skip"},
        ],
        "vision_always": ["*system overview*"],
        "registry": {"filename_patterns": {"product_sheet": [r"Product Sheet (?P<code>[A-Z0-9,.\-]+)"]}},
        "systems": [{"name": "isofast", "kind": "system"}],
    }
    data.update(overrides)
    return data


def test_shipped_sources_file_is_valid() -> None:
    sources = load_sources()
    assert [system.name for system in sources.systems] == ["isofast", "isotak", "isoweld"]
    assert "product_sheet" in sources.doc_types


def test_source_rules_match_folders_and_globs(tmp_path: Path) -> None:
    sources = load_sources(_write_yaml(tmp_path / "sources.yaml", _sources()))
    assert sources.rule_for("Product Sheets/BS-6,1.pdf").doc_type == "product_sheet"
    assert sources.rule_for("product sheets/sub/x.pdf").parse_profile == "tables"
    assert sources.rule_for("Product Sheets Old/x.pdf") is None
    assert sources.rule_for("FR Infos/2019/x.pdf").doc_type == "fr_info"
    assert sources.rule_for("FR Infos/x.docx") is None
    assert sources.rule_for("FR Images/a.jpg").parse_profile == "skip"
    assert sources.vision_always_for("Others/SFS System Overview 2024.pdf")
    assert not sources.vision_always_for("Others/cover boards.pdf")


def test_registry_patterns_compile_with_code_group(tmp_path: Path) -> None:
    sources = load_sources(_write_yaml(tmp_path / "sources.yaml", _sources()))
    match = sources.registry.compiled()["product_sheet"][0].search("Product Sheet BS-6,1 EN")
    assert match is not None and match.group("code") == "BS-6,1"


def test_unknown_parse_profile_is_rejected(tmp_path: Path) -> None:
    data = _sources()
    data["rules"][0]["parse_profile"] = "ocr"  # type: ignore[index]
    with pytest.raises(ConfigError, match=r"rules\.0\.parse_profile"):
        load_sources(_write_yaml(tmp_path / "sources.yaml", data))


def test_unknown_rule_doc_type_is_rejected(tmp_path: Path) -> None:
    data = _sources()
    data["rules"][1]["doc_type"] = "brochure"  # type: ignore[index]
    with pytest.raises(ConfigError, match="unknown doc_type 'brochure'"):
        load_sources(_write_yaml(tmp_path / "sources.yaml", data))


def test_registry_pattern_without_code_group_is_rejected(tmp_path: Path) -> None:
    data = _sources(registry={"filename_patterns": {"product_sheet": [r"Product Sheet (\S+)"]}})
    with pytest.raises(ConfigError, match="named group 'code'"):
        load_sources(_write_yaml(tmp_path / "sources.yaml", data))


def test_registry_pattern_for_unknown_doc_type_is_rejected(tmp_path: Path) -> None:
    data = _sources(registry={"filename_patterns": {"datasheet": [r"(?P<code>\w+)"]}})
    with pytest.raises(ConfigError, match="unknown doc_type 'datasheet'"):
        load_sources(_write_yaml(tmp_path / "sources.yaml", data))


# --------------------------------------------------------------------------- other files


def test_shipped_handoffs_have_one_default() -> None:
    handoffs = load_handoffs()
    assert {entry.id for entry in handoffs} == {"sales", "wind_design", "technical_support"}
    assert [entry.id for entry in handoffs if entry.default] == ["technical_support"]
    assert all("http" not in entry.pointer for entry in handoffs)


def test_handoff_translations(tmp_path: Path) -> None:
    data = {
        "handoffs": [
            {"id": "a", "applies_when": "x", "pointer": "Ask us.", "translations": {"DE ": "Fragen Sie uns."}},
            {"id": "b", "applies_when": "y", "pointer": "Call us.", "translations": None, "default": True},
        ]
    }
    first, second = load_handoffs(_write_yaml(tmp_path / "handoffs.yaml", data))
    assert first.pointer_for("de") == "Fragen Sie uns." and first.pointer_for("it") == "Ask us."
    assert second.translations == {} and second.pointer_for("de") == "Call us."
    shipped = load_handoffs()
    assert all(set(entry.translations) == {"de", "fr", "it"} for entry in shipped)


def test_handoffs_need_exactly_one_default(tmp_path: Path) -> None:
    data = {
        "handoffs": [
            {"id": "a", "applies_when": "x", "pointer": "y", "default": True},
            {"id": "b", "applies_when": "x", "pointer": "y", "default": True},
        ]
    }
    with pytest.raises(ConfigError, match="exactly one handoff"):
        load_handoffs(_write_yaml(tmp_path / "handoffs.yaml", data))


def test_glossary_keys_are_lower_cased(tmp_path: Path) -> None:
    path = tmp_path / "glossary.yaml"
    path.write_text("terms:\n  DE:\n    Dichtscheibe: [sealing washer]\n  fr:\n  it: {}\n", encoding="utf-8")
    assert load_glossary(path) == {"de": {"dichtscheibe": ["sealing washer"]}, "fr": {}, "it": {}}


def test_glossary_term_without_english_is_rejected(tmp_path: Path) -> None:
    path = _write_yaml(tmp_path / "glossary.yaml", {"terms": {"de": {"schraube": []}}})
    with pytest.raises(ConfigError, match="no English terms"):
        load_glossary(path)


def test_shipped_glossary_is_filled_and_valid_and_aliases_are_empty() -> None:
    glossary = load_glossary()
    assert set(glossary) == {"de", "fr", "it"}
    for language, terms in glossary.items():
        assert terms, f"the shipped glossary has no terms for {language}"
        for term, english in terms.items():
            assert term == term.lower() and term.strip() == term
            assert english and all(word.strip() for word in english)
    assert load_aliases() == []


def test_aliases_load(tmp_path: Path) -> None:
    path = _write_yaml(tmp_path / "aliases.yaml", {"aliases": [{"alias": "Sarnafast X", "product": "X-1"}]})
    assert [(a.alias, a.product) for a in load_aliases(path)] == [("Sarnafast X", "X-1")]


def test_domain_notes_are_short() -> None:
    notes = load_domain_notes()
    assert notes
    assert len(notes.split()) < 150
