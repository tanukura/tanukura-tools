"""`python -m model_mapper.wire_worker`: the cartridge's `tanukura-wire/v1` stdio worker (`WC-02`)."""

from __future__ import annotations

from tanukura_bento.wire.worker import WireWorker

CARTRIDGE_PACKAGE = "model_mapper"


def main(argv: list[str] | None = None) -> int:
    """Serve `tanukura.vault.v1` over stdio (also `python -m model_mapper serve-worker`)."""
    return WireWorker.for_package(CARTRIDGE_PACKAGE).run(argv)


if __name__ == "__main__":
    raise SystemExit(main())
