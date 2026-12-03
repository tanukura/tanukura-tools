"""`python -m model_mapper`: the standalone CLI, or `serve-worker` for the `tanukura-wire/v1` worker."""

from __future__ import annotations

import sys

from model_mapper.cli import app

SERVE_WORKER = "serve-worker"


def main(argv: list[str] | None = None) -> None:
    args = list(sys.argv[1:] if argv is None else argv)
    if args[:1] == [SERVE_WORKER]:
        from model_mapper.wire_worker import main as serve_worker

        raise SystemExit(serve_worker(args[1:]))
    app(args)


if __name__ == "__main__":
    main()
