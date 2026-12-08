"""Application configuration via Pydantic Settings.

All tunable parameters (LLM provider, external API URLs, cache TTLs and the
scoring weights used by the deterministic analytics layer) live here so that
the analytics code stays free of magic numbers.
"""
from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path
from typing import Annotated, Any, Literal

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

BASE_DIR = Path(__file__).resolve().parent.parent  # .../backend
PROJECT_ROOT = BASE_DIR.parent                     # repository root
DATA_DIR = BASE_DIR / "data"


class Settings(BaseSettings):
    """Runtime settings loaded from environment / .env file."""

    # Load the repository-root ``.env`` (as documented in the README) and, if
    # present, a ``backend/.env`` override. Absolute paths make this independent
    # of the process working directory (uvicorn is usually started from
    # ``backend/``, where a relative ``.env`` would silently miss the root file).
    model_config = SettingsConfigDict(
        env_file=(PROJECT_ROOT / ".env", BASE_DIR / ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
        # Allow both the field name (``google_api_key``) and the validation
        # alias (``GOOGLE_API_KEY``) to populate the field, so direct kwargs in
        # tests keep working alongside env-var loading.
        populate_by_name=True,
    )

    # --- LLM provider -----------------------------------------------------
    # "auto" (default) picks the first configured key in the order
    # Gemini -> OpenAI -> Anthropic, and only falls back to the offline mock
    # when *no* API key is set at all. An explicit value
    # ("google" | "gemini" | "openai" | "anthropic" | "mock") overrides the
    # auto-detection ("gemini" is an alias for "google").
    llm_provider: Literal[
        "auto", "google", "gemini", "openai", "anthropic", "mock"
    ] = Field(
        default="auto",
        description="Which LLM backend the agent orchestrator talks to.",
    )

    # ``GOOGLE_API_KEY`` enables the Google GenAI (Gemini) client. The field
    # name maps to the ``GOOGLE_API_KEY`` env var (case-insensitive); the
    # explicit alias documents that contract.
    google_api_key: str = Field(default="", validation_alias="GOOGLE_API_KEY")
    google_model: str = "gemini-3.5-flash-lite"

    openai_api_key: str | None = None
    openai_model: str = "gpt-6.2-sol"

    anthropic_api_key: str | None = None
    anthropic_model: str = "claude-sonnet-5-5"

    # --- Agent behaviour --------------------------------------------------
    max_agent_steps: int = 5
    llm_timeout_seconds: float = 60.0
    llm_temperature: float = 0.2

    # --- External data sources -------------------------------------------
    faa_nas_status_url: str = (
        "https://nasstatus.faa.gov/api/airport-status-information"
    )
    opensky_base_url: str = "https://opensky-network.org/api"
    opensky_username: str | None = None
    opensky_password: str | None = None
    bts_soda_base_url: str = "https://data.transportation.gov/resource"

    # --- Cache TTLs (seconds) --------------------------------------------
    faa_cache_ttl: int = 300          # 5 minutes - live status
    opensky_cache_ttl: int = 900      # 15 minutes
    bts_cache_ttl: int = 86_400       # 24 hours - bulk historical data

    # --- Storage ----------------------------------------------------------
    database_path: str = str(DATA_DIR / "aviation.db")

    # --- Scoring weights (AIAI) ------------------------------------------
    # The four AIAI sub-index weights. They must sum to 1.0 and are exposed so
    # the agent can re-weight the model on the fly (e.g. "double the congestion
    # weight"). The scoring engine auto-renormalises them to sum to 1.0.
    weight_demand: float = 0.30
    weight_congestion: float = 0.30
    weight_yield_potential: float = 0.20
    weight_headroom: float = 0.20

    # --- CORS -------------------------------------------------------------
    # ``NoDecode`` disables pydantic-settings' default JSON decoding so the
    # ``before`` validator below can accept BOTH a comma-separated string
    # (``"http://a,http://b"``, as written in ``.env.example``) AND a JSON list
    # (``'["http://a","http://b"]'``). Without this, ``cp .env.example .env``
    # crashed at import time trying to JSON-parse the comma-separated value.
    cors_origins: Annotated[list[str], NoDecode] = [
        "http://localhost:5173",
        "http://127.0.0.1:5173",
    ]

    @field_validator("cors_origins", mode="before")
    @classmethod
    def _parse_cors_origins(cls, value: Any) -> list[str]:
        """Parse CORS origins from a comma-separated string or a JSON list."""
        if value is None:
            return []
        if isinstance(value, str):
            text = value.strip()
            if not text:
                return []
            if text.startswith("["):
                try:
                    parsed = json.loads(text)
                except json.JSONDecodeError:
                    parsed = None
                if isinstance(parsed, list):
                    return [str(item).strip() for item in parsed if str(item).strip()]
            return [item.strip() for item in text.split(",") if item.strip()]
        if isinstance(value, (list, tuple, set)):
            return [str(item).strip() for item in value if str(item).strip()]
        return value

    @property
    def scoring_weights(self) -> dict[str, float]:
        return {
            "demand": self.weight_demand,
            "congestion": self.weight_congestion,
            "yield_potential": self.weight_yield_potential,
            "headroom": self.weight_headroom,
        }

    # --- LLM resolution ---------------------------------------------------
    def resolve_llm(self) -> tuple[str, str]:
        """Return the ``(provider, model)`` that will actually be used.

        ``provider`` is one of ``gemini`` / ``openai`` / ``anthropic`` / ``mock``.
        An explicit ``LLM_PROVIDER`` override wins; otherwise the first
        configured key in the order Gemini -> OpenAI -> Anthropic is selected,
        and the offline mock is used only when no key is set at all.
        """
        provider = self.llm_provider
        if provider == "mock":
            return "mock", "mock"
        if provider in ("google", "gemini"):
            return "gemini", self.google_model
        if provider == "openai":
            return "openai", self.openai_model
        if provider == "anthropic":
            return "anthropic", self.anthropic_model
        # auto-detect
        if self.google_api_key:
            return "gemini", self.google_model
        if self.openai_api_key:
            return "openai", self.openai_model
        if self.anthropic_api_key:
            return "anthropic", self.anthropic_model
        return "mock", "mock"

    @property
    def llm_provider_active(self) -> str:
        return self.resolve_llm()[0]

    @property
    def llm_model_active(self) -> str:
        return self.resolve_llm()[1]


@lru_cache
def get_settings() -> Settings:
    """Cached settings accessor (safe to call from anywhere)."""
    return Settings()
