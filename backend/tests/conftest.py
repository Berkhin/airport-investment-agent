"""Shared pytest fixtures.

Ensures the SQLite database is seeded before any test runs, using a temporary
database file so the developer's real ``aviation.db`` is never touched.
"""
from __future__ import annotations

import os
import tempfile

import pytest


@pytest.fixture(scope="session", autouse=True)
def _seeded_db() -> None:
    # Point the app at a throwaway database *before* importing app modules.
    tmp_dir = tempfile.mkdtemp(prefix="aia-test-")
    os.environ["DATABASE_PATH"] = os.path.join(tmp_dir, "aviation.db")

    from app.config import get_settings

    get_settings.cache_clear()

    from app.data.seed_data import seed

    seed()
