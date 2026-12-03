"""Verification Audit Card entry points (Playbook 08 §5 step 5).

Both functions delegate rasterisation to `axiom_arbiter.card.render_audit_card` (the 4-panel 1200x800 PNG); this
module only adapts the two caller-facing shapes and guarantees the returned SHA-256 matches the written bytes.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from axiom_arbiter.card import render_audit_card

# The kernel never ran for a bare card render, so the verdict may not claim formal verification.
DEFAULT_VERDICT = "STATIC_ONLY_UNVERIFIED"


@dataclass(frozen=True)
class AuditCardVerdict:
    """Where the card was written and which digest binds it into a receipt."""

    audit_card_png_sha256: str
    path: str
    width: int
    height: int


# public-api: https://tanukura.dev/axiom-arbiter/api#render_verification_audit_card
def render_verification_audit_card(
    *,
    out_path: str | Path,
    theorem_name: str,
    axioms_used: list[str] | tuple[str, ...] = (),
    metrics: Mapping[str, Any] | None = None,
    verdict: str = DEFAULT_VERDICT,
) -> AuditCardVerdict:
    """Render the 4-panel card for one theorem, its axiom footprint and its numerical convergence metrics."""
    if not theorem_name:
        raise ValueError("theorem_name is required to render a verification audit card")
    metrics = dict(metrics or {})
    residual = metrics.get("residual") or ()
    report = {
        "verdict": verdict,
        "theorems": [theorem_name],
        "axioms_used": list(axioms_used),
        "numeric": {
            "convergence": [float(v) for v in residual],
            "seed": metrics.get("seed", "-"),
        },
    }
    card = render_audit_card(report, save_path=out_path)
    return AuditCardVerdict(
        audit_card_png_sha256=card["sha256"],
        path=str(out_path),
        width=card["width"],
        height=card["height"],
    )


# public-api: https://tanukura.dev/axiom-arbiter/api#render_audit_card_png
def render_audit_card_png(report: Mapping[str, Any]) -> tuple[bytes, str]:
    """Render a card from a flat report (`theorem`, `axioms_used`, `verdict`) and return `(png_bytes, sha256)`."""
    if not isinstance(report, Mapping) or not report.get("theorem"):
        raise ValueError("audit card report requires a non-empty 'theorem'")
    card = render_audit_card(
        {
            "verdict": str(report.get("verdict") or DEFAULT_VERDICT),
            "theorems": [str(report["theorem"])],
            "axioms_used": list(report.get("axioms_used") or ()),
        }
    )
    return card["png_bytes"], card["sha256"]
