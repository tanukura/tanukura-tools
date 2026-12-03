"""Backwards-compatibility module entrypoint for ``python -m savage_web``."""

from __future__ import annotations

import sys

from web_weaver.cli import main

if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
