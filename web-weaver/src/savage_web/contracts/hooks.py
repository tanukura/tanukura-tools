"""Backwards-compatibility shim for `savage_web.contracts.hooks` (use `web_weaver.contracts.hooks`)."""

from __future__ import annotations

import importlib
import sys

sys.modules[__name__] = importlib.import_module("web_weaver.contracts.hooks")