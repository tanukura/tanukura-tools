"""Backwards-compatibility shim for `savage_web.workflows.canvas` (use `web_weaver.workflows.canvas`)."""

from __future__ import annotations

import importlib
import sys

sys.modules[__name__] = importlib.import_module("web_weaver.workflows.canvas")