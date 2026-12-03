"""Bridge from a ScienceVerificationReceipt spec into Bento's signed Merkle receipt ledger.

Bento owns the trust root, host key, batching and anchoring; this module only hands it the spec and returns the
signed in-toto statement. When Bento is not importable (standalone cartridge use) the call is a no-op.
"""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
from typing import Any


def append_science_receipt(spec: Mapping[str, Any], receipts_dir: str | Path) -> dict[str, Any] | None:
    """Append one science receipt to `receipts_dir`; return its signed in-toto statement, or None if unavailable."""
    try:
        from tanukura_bento.receipts.ledger import ReceiptLedger
    except ImportError:
        return None

    ledger = ReceiptLedger(receipts_dir)
    try:
        pending = ledger.append_receipt(dict(spec))
        flushed = ledger.flush()
        return (flushed[0] if flushed else pending).model_dump()
    finally:
        ledger.close()
