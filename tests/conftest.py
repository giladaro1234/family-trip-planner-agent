"""Shared pytest fixtures for deterministic offline testing."""

from __future__ import annotations

from pathlib import Path

import pytest

from family_trip_planner.config.settings import get_settings


@pytest.fixture(autouse=True)
def _force_synthetic_test_env(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """Ensure tests run deterministically offline with isolated temporary databases."""
    monkeypatch.setenv("SEARCH_PROVIDER_MODE", "synthetic")
    monkeypatch.setenv("USE_SECRET_MANAGER", "false")
    monkeypatch.setenv("ENABLE_CLOUD_DLP", "false")
    monkeypatch.setenv("OTEL_EXPORTER", "none")
    monkeypatch.setenv("MEMORY_DB_PATH", str(tmp_path / "test_memory.db"))
    monkeypatch.setenv(
        "SESSION_DB_URL",
        f"sqlite+aiosqlite:///{tmp_path / 'test_sessions.db'}",
    )
    get_settings.cache_clear()
