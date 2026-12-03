"""web-weaver: Web deployment pipeline, credential manager, and Tanukura asset registry."""

from __future__ import annotations

import importlib
from typing import Any

__version__ = "0.1.0"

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
