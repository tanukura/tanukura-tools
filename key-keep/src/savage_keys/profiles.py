"""Backwards-compatibility shim for `savage_keys.profiles` (use `key_keep.profiles`)."""

from __future__ import annotations

import importlib
import sys

sys.modules[__name__] = importlib.import_module("key_keep.profiles")