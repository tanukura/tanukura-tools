"""Backwards-compatibility shim for `savage_web.contracts.governance` (use `web_weaver.contracts.governance`)."""

from __future__ import annotations

import importlib
import sys

sys.modules[__name__] = importlib.import_module("web_weaver.contracts.governance")