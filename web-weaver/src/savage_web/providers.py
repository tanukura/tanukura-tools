"""Backwards-compatibility shim for `savage_web.providers` (use `web_weaver.providers`)."""

from __future__ import annotations

import importlib
import sys

sys.modules[__name__] = importlib.import_module("web_weaver.providers")