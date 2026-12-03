"""Backwards-compatibility shim for `savage_web.pipeline.git_sync` (use `web_weaver.pipeline.git_sync`)."""

from __future__ import annotations

import importlib
import sys

sys.modules[__name__] = importlib.import_module("web_weaver.pipeline.git_sync")