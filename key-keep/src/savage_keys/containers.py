"""Backwards-compatibility shim for `savage_keys.containers` (use `key_keep.containers`)."""

from __future__ import annotations

import importlib
import sys

sys.modules[__name__] = importlib.import_module("key_keep.containers")