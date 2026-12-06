"""Backwards-compatibility module entrypoint for ``python -m savage_keys``."""

from __future__ import annotations

import sys

from key_keep.cli import main

if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
