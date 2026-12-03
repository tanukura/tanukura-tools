"""Backwards-compatibility shim for `savage_web.pipeline.cloudflare` (use `web_weaver.pipeline.cloudflare`)."""

from __future__ import annotations

import importlib
import sys

sys.modules[__name__] = importlib.import_module("web_weaver.pipeline.cloudflare")