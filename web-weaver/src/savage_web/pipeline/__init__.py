"""Backwards-compatibility shim for `savage_web.pipeline` (use `web_weaver.pipeline`)."""

from __future__ import annotations

import importlib
from typing import Any

import web_weaver.pipeline as _target
from web_weaver.pipeline import *  # noqa: F401, F403

__all__ = list(getattr(_target, "__all__", []))

_SUBMODULES = frozenset({"cloud_run", "cloudflare", "git_sync", "orchestrator"})


def __getattr__(name: str) -> Any:
    if name in _SUBMODULES:
        mod = importlib.import_module(f"{__name__}.{name}")
        globals()[name] = mod
        return mod
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")