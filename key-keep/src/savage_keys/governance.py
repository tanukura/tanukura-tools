"""Backwards-compatibility shim for `savage_keys.governance` (use `key_keep.governance`)."""

from __future__ import annotations

import importlib
import sys

sys.modules[__name__] = importlib.import_module("key_keep.governance")