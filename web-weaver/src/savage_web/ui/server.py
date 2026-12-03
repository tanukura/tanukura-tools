"""Backwards-compatibility shim for `savage_web.ui.server` (use `web_weaver.ui.server`)."""

from __future__ import annotations

import importlib
import sys

sys.modules[__name__] = importlib.import_module("web_weaver.ui.server")