"""Standalone CLI (`tanukura-hub` / `thub`) for managing the Tanukura · Bento Code Puppy hub."""

from __future__ import annotations

import json
import sys
from collections.abc import Sequence

from tanukura_hub.code_puppy_plugin import install_into_code_puppy
from tanukura_hub.commands import handle_tanukura_command


def main(argv: Sequence[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if args and args[0] == "install":
        res = install_into_code_puppy()
        print(json.dumps(res, indent=2))
        return 0

    output = handle_tanukura_command(args)
    if hasattr(sys.stdout, "reconfigure"):
        try:
            sys.stdout.reconfigure(encoding="utf-8")
        except Exception:
            pass
    print(output)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
