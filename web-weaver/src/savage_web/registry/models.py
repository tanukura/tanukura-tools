"""Backwards-compatibility shim for `savage_web.registry.models` (use `web_weaver.registry.models`)."""

from __future__ import annotations

import importlib
import sys

sys.modules[__name__] = importlib.import_module("web_weaver.registry.models")