"""Backwards-compatibility shim for `savage_keys.transport` (use `key_keep.transport`)."""

from __future__ import annotations

import importlib
import sys

sys.modules[__name__] = importlib.import_module("key_keep.transport")