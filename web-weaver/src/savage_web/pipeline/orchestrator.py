"""Backwards-compatibility shim for `savage_web.pipeline.orchestrator` (use `web_weaver.pipeline.orchestrator`)."""

from __future__ import annotations

import importlib
import sys

sys.modules[__name__] = importlib.import_module("web_weaver.pipeline.orchestrator")