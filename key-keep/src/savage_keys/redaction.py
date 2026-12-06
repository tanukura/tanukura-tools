"""Backwards-compatibility shim for `savage_keys.redaction` (use `key_keep.redaction`)."""

from __future__ import annotations

import importlib
import sys

sys.modules[__name__] = importlib.import_module("key_keep.redaction")