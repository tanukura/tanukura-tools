"""Lean 4 Challenge/Solution pair comparator (Playbook 08 §5 Track A).

Static analysis from `axiom_arbiter.lean` always runs: the frozen statement must be proved verbatim and no
trust-widening construct may appear. A caller may inject a `verifier` (a gated stub or a remote prover) or let
the real `lean` kernel audit `#print axioms`; without a kernel run the pair is never reported as verified.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from axiom_arbiter.lean import compare_challenge_solution

LeanVerifier = Callable[[str, str], Any]


@dataclass(frozen=True)
class LeanPairVerdict:
    """Outcome of comparing a frozen Challenge against a submitted Solution."""

    verified: bool
    verdict: str
    theorems: tuple[str, ...] = ()
    axioms_used: tuple[str, ...] = ()
    violations: tuple[str, ...] = ()
    forbidden_axioms_detected: tuple[str, ...] = ()
    challenge_sha256: str = ""
    solution_sha256: str = ""
    lean_available: bool = False
    lean_kernel_passed: bool = False
    verifier_used: bool = False

    def to_report(self) -> dict[str, Any]:
        """Return the `compare_challenge_solution`-shaped report consumed by the audit card and receipts."""
        return {
            "verified": self.verified,
            "verdict": self.verdict,
            "lean_available": self.lean_available,
            "lean_kernel_passed": self.lean_kernel_passed,
            "axioms_used": list(self.axioms_used),
            "forbidden_axioms_detected": list(self.forbidden_axioms_detected),
            "violations": [{"code": "FORBIDDEN_CONSTRUCT", "construct": c} for c in self.forbidden_axioms_detected],
            "theorems": list(self.theorems),
            "challenge_sha256": self.challenge_sha256,
            "solution_sha256": self.solution_sha256,
        }


def _violation_text(violation: dict[str, Any]) -> str:
    detail = violation.get("theorem") or violation.get("construct") or violation.get("detail") or ""
    return f"{violation['code']}:{detail}" if detail else str(violation["code"])


def verify_lean_pair(
    challenge_text: str,
    solution_text: str,
    *,
    theorem: str | None = None,
    verifier: LeanVerifier | None = None,
    use_lean: bool = True,
    lean_executable: str | None = None,
    lake_project: str | None = None,
    timeout: float = 120.0,
) -> LeanPairVerdict:
    """Compare a Challenge/Solution pair: verbatim statement, forbidden constructs, then kernel or `verifier`."""
    report = compare_challenge_solution(
        challenge_text,
        solution_text,
        theorem=theorem,
        lean_executable=lean_executable,
        lake_project=lake_project,
        use_lean=use_lean and verifier is None,
        timeout=timeout,
    )
    violations = [_violation_text(v) for v in report["violations"]]
    forbidden = {v["construct"] for v in report["violations"] if v["code"] == "FORBIDDEN_CONSTRUCT"}
    forbidden |= {a for v in report["violations"] if v["code"] == "FORBIDDEN_AXIOM" for a in v["axioms"]}
    axioms = set(report["axioms_used"])
    attested = True
    if verifier is not None:
        result = verifier(challenge_text, solution_text)
        attested = bool(getattr(result, "verified", False))
        violations += [str(v) for v in getattr(result, "violations", ())]
        axioms |= {str(a) for a in getattr(result, "axioms_used", ())}
    kernel_passed = report["verdict"] == "VERIFIED_FORMAL"
    verified = (attested and not report["violations"]) if verifier is not None else kernel_passed
    return LeanPairVerdict(
        verified=verified,
        verdict=report["verdict"],
        theorems=tuple(report["theorems"]),
        axioms_used=tuple(sorted(axioms)),
        violations=tuple(violations),
        forbidden_axioms_detected=tuple(sorted(forbidden)),
        challenge_sha256=report["challenge_sha256"],
        solution_sha256=report["solution_sha256"],
        lean_available=report["lean_available"],
        lean_kernel_passed=kernel_passed,
        verifier_used=verifier is not None,
    )
