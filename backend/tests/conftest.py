"""Every test gets its own discovery database, so runs never leak into each other."""
from __future__ import annotations

import pytest

from app.discovery import settings


@pytest.fixture(autouse=True)
def isolated_db(tmp_path, monkeypatch):
    path = str(tmp_path / "discovery.sqlite")
    monkeypatch.setenv("DISCOVERY_DB_PATH", path)
    settings.get_discovery_env.cache_clear()
    yield path
    settings.get_discovery_env.cache_clear()
