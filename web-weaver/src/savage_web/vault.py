"""Backwards-compatibility shim for `savage_web.vault` (use `web_weaver.vault`)."""

from __future__ import annotations

import importlib
import sys

sys.modules[__name__] = importlib.import_module("web_weaver.vault")