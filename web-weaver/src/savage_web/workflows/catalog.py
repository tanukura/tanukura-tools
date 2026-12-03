"""Backwards-compatibility shim for `savage_web.workflows.catalog` (use `web_weaver.workflows.catalog`)."""

from __future__ import annotations

import importlib
import sys

sys.modules[__name__] = importlib.import_module("web_weaver.workflows.catalog")