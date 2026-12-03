"""Shared pytest fixtures for model-mapper tests."""

from __future__ import annotations

from pathlib import Path

import pytest


@pytest.fixture(autouse=True)
def _isolate_bento_home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Keep Horizon 0 Bento token and registry state isolated per test."""
    monkeypatch.setenv("TANUKURA_BENTO_HOME", str(tmp_path / "bento_home"))
    monkeypatch.delenv("BENTO_TOKEN", raising=False)
    monkeypatch.delenv("BENTO_ALLOWED_ORIGINS", raising=False)
    monkeypatch.delenv("BENTO_ALLOWED_HOSTS", raising=False)
    try:
        from tanukura_bento import auth as bento_auth

        bento_auth._cache.clear()
    except ImportError:
        pass
    from model_mapper.core import bento_bridge

    cache = getattr(bento_bridge, "_TOKEN_CACHE", None)
    if isinstance(cache, dict):
        cache.clear()
