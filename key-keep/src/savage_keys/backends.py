"""Backwards-compatibility shim for `savage_keys.backends` (use `key_keep.backends`)."""

from __future__ import annotations

import importlib
import sys

sys.modules[__name__] = importlib.import_module("key_keep.backends")