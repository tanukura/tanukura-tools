"""Backwards-compatibility shim for `savage_keys.store` (use `key_keep.store`)."""

from __future__ import annotations

import importlib
import sys

sys.modules[__name__] = importlib.import_module("key_keep.store")