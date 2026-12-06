"""Backwards-compatibility shim for legacy `savage_keys` imports (use `key_keep`)."""

from __future__ import annotations

import importlib
from typing import Any

import key_keep as _key_keep
from key_keep import *  # noqa: F401, F403

__all__ = list(_key_keep.__all__)

_SUBMODULES = frozenset(
    {
        "aead",
        "backends",
        "cli",
        "containers",
        "governance",
        "manifest",
        "metadata",
        "profiles",
        "redaction",
        "scaffold",
        "store",
        "transport",
        "workflow",
    }
)


def __getattr__(name: str) -> Any:
    if name in _SUBMODULES:
        mod = importlib.import_module(f"{__name__}.{name}")
        globals()[name] = mod
        return mod
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
