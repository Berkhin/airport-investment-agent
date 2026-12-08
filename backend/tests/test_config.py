"""Config tests: CORS parsing (P0-1) and the GOOGLE_API_KEY provider (P0-2).

These tests isolate from any developer ``.env`` by passing ``_env_file=None``
(env vars only) or an explicit ``_env_file`` path.
"""
from __future__ import annotations

from app.config import Settings


def test_cors_origins_comma_separated_string() -> None:
    """A comma-separated string (as in .env.example) parses into a list."""
    s = Settings(_env_file=None, cors_origins="http://a,http://b")
    assert s.cors_origins == ["http://a", "http://b"]


def test_cors_origins_json_list() -> None:
    """A JSON list string also parses cleanly."""
    s = Settings(_env_file=None, cors_origins='["http://a", "http://b"]')
    assert s.cors_origins == ["http://a", "http://b"]


def test_env_example_loads_without_error() -> None:
    """``cp .env.example .env`` must not crash Settings (P0-1 regression)."""
    s = Settings(_env_file="../.env.example")
    assert isinstance(s.cors_origins, list)
    assert s.cors_origins  # non-empty


def test_google_api_key_resolves_to_gemini(monkeypatch) -> None:
    """GOOGLE_API_KEY must enable Gemini, not silently fall back to the mock."""
    monkeypatch.setenv("GOOGLE_API_KEY", "test-key")
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.setenv("LLM_PROVIDER", "auto")

    s = Settings(_env_file=None)
    assert s.google_api_key == "test-key"
    provider, _ = s.resolve_llm()
    assert provider in ("gemini", "google")
    assert provider != "mock"


def test_empty_google_api_key_falls_back_to_mock(monkeypatch) -> None:
    """An empty GOOGLE_API_KEY (and no other key) selects the offline mock."""
    monkeypatch.setenv("GOOGLE_API_KEY", "")
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.setenv("LLM_PROVIDER", "auto")

    s = Settings(_env_file=None)
    assert s.google_api_key == ""
    provider, _ = s.resolve_llm()
    assert provider == "mock"
