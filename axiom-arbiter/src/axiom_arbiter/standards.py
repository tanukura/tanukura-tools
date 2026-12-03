"""Verification standards governing `axiom-arbiter`."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Any

from axiom_arbiter.lean import ALLOWED_AXIOMS


@dataclass(frozen=True)
class StandardSpec:
    standard_id: str
    name: str
    body: str
    summary: str
    enforced_rules: tuple[str, ...]

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d["enforced_rules"] = list(self.enforced_rules)
        return d


STANDARDS_REGISTRY: dict[str, StandardSpec] = {
    "LEAN4": StandardSpec(
        "LEAN4", "Lean 4 kernel Challenge/Solution comparison", "Lean FRO / leanprover",
        "Frozen Challenge.lean statement must be proved verbatim by Solution.lean with only standard axioms.",
        (f"allowed axioms: {sorted(ALLOWED_AXIOMS)}", "reject sorryAx, custom axiom, native_decide, unsafe, "
         "implemented_by, extern, ofReduceBool", "statement (binders + type) must match the Challenge exactly",
         "VERIFIED_FORMAL requires the kernel to run; without Lean the verdict is STATIC_ONLY_UNVERIFIED")),
    "NUMERICAL-SANDBOX": StandardSpec(
        "NUMERICAL-SANDBOX", "Seeded deterministic numerical verification", "Tanukura",
        "Declarative claims evaluated by a whitelisted interpreter; paper-supplied code is never executed.",
        ("fixed PRNG seed recorded in the receipt", "exact rational rank/det via Fraction",
         "no eval/exec/import/attribute access", "bounded trials, expression size and matrix dimensions")),
    "SCIENCE-RECEIPT": StandardSpec(
        "SCIENCE-RECEIPT", "ScienceVerificationReceipt", "Tanukura (Playbook 08 §6.B)",
        "in-toto style predicate with optional RFC 7515 EdDSA JWS signature.",
        ("conditional premises are always surfaced", "audit card PNG SHA-256 bound into the receipt")),
}


def get_standard_spec(standard_id: str) -> StandardSpec | None:
    return STANDARDS_REGISTRY.get(standard_id.upper())


def list_standards() -> list[dict[str, Any]]:
    return [s.to_dict() for s in STANDARDS_REGISTRY.values()]
