"""Test configuration ensuring sibling `key-keep/src` is importable in bare checkouts."""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

if importlib.util.find_spec("key_keep") is None:
    _key_keep_src = Path(__file__).resolve().parent.parent.parent / "key-keep" / "src"
    if _key_keep_src.is_dir() and str(_key_keep_src) not in sys.path:
        sys.path.insert(0, str(_key_keep_src))
