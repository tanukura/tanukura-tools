"""Backwards-compatibility shim for `savage_keys.cli` (use `key_keep.cli`)."""

from __future__ import annotations

import importlib
import sys

sys.modules[__name__] = importlib.import_module("key_keep.cli")

if __name__ == "__main__":
    raise SystemExit(sys.modules[__name__].main())