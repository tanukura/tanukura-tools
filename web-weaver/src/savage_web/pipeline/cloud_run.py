"""Backwards-compatibility shim for `savage_web.pipeline.cloud_run` (use `web_weaver.pipeline.cloud_run`)."""

from __future__ import annotations

import importlib
import sys

sys.modules[__name__] = importlib.import_module("web_weaver.pipeline.cloud_run")