"""Backwards-compatibility shim for `savage_keys.aead` (use `key_keep.aead`)."""

from __future__ import annotations

import importlib
import sys

sys.modules[__name__] = importlib.import_module("key_keep.aead")