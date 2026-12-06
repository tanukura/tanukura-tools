"""Backwards-compatibility shim for `savage_keys.metadata` (use `key_keep.metadata`)."""

from __future__ import annotations

import importlib
import sys

sys.modules[__name__] = importlib.import_module("key_keep.metadata")