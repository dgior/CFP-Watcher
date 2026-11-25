"""Configuration loader combining YAML source definitions and .env overrides."""

from __future__ import annotations

from dataclasses import dataclass
import os
from pathlib import Path

from dotenv import load_dotenv
import yaml

from cfp_watcher.models import FilterConfig, Source, VALID_SOURCE_TYPES


@dataclass(slots=True)
class AppConfig:
    """Runtime settings resolved from YAML config, .env, and CLI flags."""

    sources: list[Source]
    filters: FilterConfig
    db_path: Path
    telegram_bot_token: str | None = None
    telegram_chat_id: str | None = None
    discord_webhook_url: str | None = None
    llm_api_key: str | None = None
    llm_base_url: str = "https://api.openai.com/v1"
    llm_model: str = "gpt-4o-mini"
    request_timeout: float = 15.0


def _clean_env(name: str) -> str | None:
    value = os.getenv(name, "").strip()
    return value or None


def _parse_sources(raw_sources: object) -> list[Source]:
    if not isinstance(raw_sources, list) or not raw_sources:
        raise ValueError("Config must define a non-empty 'sources' list.")

    sources: list[Source] = []
    for idx, entry in enumerate(raw_sources):
        if not isinstance(entry, dict):
            raise ValueError(f"Source at index {idx} must be a mapping.")
        name = str(entry.get("name", "")).strip()
        source_type = str(entry.get("type", "")).strip().lower()
        url = str(entry.get("url", "")).strip()
        if not name or not url:
            raise ValueError(f"Source at index {idx} requires non-empty 'name' and 'url'.")
        if source_type not in VALID_SOURCE_TYPES:
            raise ValueError(f"Source '{name}' has unsupported type '{source_type}'.")

        raw_selectors = entry.get("selectors") or {}
        if not isinstance(raw_selectors, dict):
            raise ValueError(f"Source '{name}' selectors must be a mapping.")
        selectors = {str(k): str(v) for k, v in raw_selectors.items()}

        sources.append(
            Source(
                name=name,
                type=source_type,
                url=url,
                category=str(entry.get("category", "general")).strip() or "general",
                organization=str(entry["organization"]).strip() if entry.get("organization") else None,
                default_modality=str(entry.get("default_modality", "unknown")).strip().lower(),
                enabled=bool(entry.get("enabled", True)),
                selectors=selectors,
                items_path=str(entry["items_path"]).strip() if entry.get("items_path") else None,
            )
        )
    return sources


def _parse_filters(raw_filters: object, min_score_override: int | None) -> FilterConfig:
    if raw_filters is None:
        raw_filters = {}
    if not isinstance(raw_filters, dict):
        raise ValueError("'filters' section must be a mapping.")

    env_min_score = _clean_env("CFP_MIN_SCORE")
    default_min_score = int(env_min_score) if env_min_score is not None else int(raw_filters.get("min_score", 2))
    min_score = min_score_override if min_score_override is not None else default_min_score

    max_days = raw_filters.get("max_days_until_deadline")
    return FilterConfig(
        include_keywords=[str(k).strip().lower() for k in raw_filters.get("include_keywords", []) if str(k).strip()],
        exclude_keywords=[str(k).strip().lower() for k in raw_filters.get("exclude_keywords", []) if str(k).strip()],
        allowed_modalities=[str(m).strip().lower() for m in raw_filters.get("allowed_modalities", []) if str(m).strip()],
        min_score=min_score,
        allow_missing_deadline=bool(raw_filters.get("allow_missing_deadline", True)),
        max_days_until_deadline=int(max_days) if max_days is not None else None,
    )


def load_config(
    config_path: str | Path | None = None,
    db_path_override: str | Path | None = None,
    min_score_override: int | None = None,
) -> AppConfig:
    """Load YAML config and environment variables into an AppConfig instance."""
    load_dotenv()

    resolved_config = Path(config_path or _clean_env("CFP_CONFIG_PATH") or "config/sources.yaml")
    if not resolved_config.exists():
        raise FileNotFoundError(f"Configuration file not found: {resolved_config}")

    with resolved_config.open("r", encoding="utf-8") as fh:
        data = yaml.safe_load(fh) or {}
    if not isinstance(data, dict):
        raise ValueError("Root of configuration YAML must be a mapping.")

    sources = _parse_sources(data.get("sources"))
    filters = _parse_filters(data.get("filters"), min_score_override)

    db_raw = db_path_override or _clean_env("CFP_DB_PATH") or "data/cfp_watcher.db"
    db_path = Path(db_raw) if str(db_raw) != ":memory:" else Path(":memory:")

    return AppConfig(
        sources=sources,
        filters=filters,
        db_path=db_path,
        telegram_bot_token=_clean_env("TELEGRAM_BOT_TOKEN"),
        telegram_chat_id=_clean_env("TELEGRAM_CHAT_ID"),
        discord_webhook_url=_clean_env("DISCORD_WEBHOOK_URL"),
        llm_api_key=_clean_env("LLM_API_KEY"),
        llm_base_url=(_clean_env("LLM_BASE_URL") or "https://api.openai.com/v1").rstrip("/"),
        llm_model=_clean_env("LLM_MODEL") or "gpt-4o-mini",
    )
