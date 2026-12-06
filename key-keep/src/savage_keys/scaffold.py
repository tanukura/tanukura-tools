"""Backwards-compatibility shim for `savage_keys.scaffold` (use `key_keep.scaffold`)."""

from __future__ import annotations

import importlib
import sys

sys.modules[__name__] = importlib.import_module("key_keep.scaffold")