"""Backwards-compatibility shim for `savage_web.cli` (use `web_weaver.cli`)."""

from __future__ import annotations

import importlib
import sys

sys.modules[__name__] = importlib.import_module("web_weaver.cli")

if __name__ == "__main__":
    raise SystemExit(sys.modules[__name__].main())