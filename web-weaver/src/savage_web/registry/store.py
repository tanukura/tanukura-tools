"""Backwards-compatibility shim for `savage_web.registry.store` (use `web_weaver.registry.store`)."""

from __future__ import annotations

import importlib
import sys

sys.modules[__name__] = importlib.import_module("web_weaver.registry.store")