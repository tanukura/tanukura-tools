"""Backwards-compatibility shim for `savage_keys.manifest` (use `key_keep.manifest`)."""

from __future__ import annotations

import importlib
import sys

sys.modules[__name__] = importlib.import_module("key_keep.manifest")