"""Backwards-compatibility shim for `savage_web.connectivity` (use `web_weaver.connectivity`)."""

from __future__ import annotations

import importlib
import sys

sys.modules[__name__] = importlib.import_module("web_weaver.connectivity")