"""Backwards-compatibility shim for `savage_web.config` (use `web_weaver.config`)."""

from __future__ import annotations

import importlib
import sys

sys.modules[__name__] = importlib.import_module("web_weaver.config")