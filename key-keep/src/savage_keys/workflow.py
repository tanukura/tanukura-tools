"""Backwards-compatibility shim for `savage_keys.workflow` (use `key_keep.workflow`)."""

from __future__ import annotations

import importlib
import sys

sys.modules[__name__] = importlib.import_module("key_keep.workflow")