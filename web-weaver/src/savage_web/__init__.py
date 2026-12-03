"""Backwards-compatibility shim for legacy `savage_web` imports (use `web_weaver`)."""

from __future__ import annotations

import importlib
from typing import Any

from web_weaver import __version__

__all__ = ["__version__"]

_SUBMODULES = frozenset(
    {
        "cli",
        "config",
        "connectivity",
        "contracts",
        "pipeline",
        "providers",
        "registry",
        "ui",
        "vault",
        "workflows",
    }
)


def __getattr__(name: str) -> Any:
    if name in _SUBMODULES:
        mod = importlib.import_module(f"{__name__}.{name}")
        globals()[name] = mod
        return mod
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
