"""ScienceVerificationReceipt construction (Playbook 08 §6.B), optionally Ed25519/JWS signed via cipher-crest."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

STATUS_FORMAL_AND_EMPIRICAL = "VERIFIED_FORMAL_AND_EMPIRICAL"


def derive_status(verdict: str, numeric: dict[str, Any] | None) -> str:
    numeric_ok = bool(numeric and numeric.get("ok"))
    numeric_ran = bool(numeric and not numeric.get("vacuous"))
    if verdict == "REJECTED" or (numeric_ran and not numeric_ok):
        return "REJECTED"
    if verdict == "VERIFIED_FORMAL":
        return STATUS_FORMAL_AND_EMPIRICAL if numeric_ok else "VERIFIED_FORMAL"
    if numeric_ok:
        return "VERIFIED_EMPIRICAL"
    return "UNVERIFIED_STATIC_ONLY"


def build_science_receipt(
    report: dict[str, Any],
    *,
    card_sha256: str,
    paper_id: str = "",
    claim_id: str = "",
    sign_with: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Return `{spec, predicate}`: `spec` matches `tanukura_spec.ScienceVerificationReceipt`; `predicate` is the
    Playbook 08 `science.verified.v1` document. When `sign_with` (a cipher-crest Ed25519 keypair) is given, the
    predicate is wrapped in a compact EdDSA JWS."""
    numeric = report.get("numeric") or {}
    status = derive_status(str(report.get("verdict", "")), numeric)
    ts = datetime.now(UTC).isoformat()
    spec = {
        "challenge_id": claim_id or report.get("challenge_sha256", "")[:16] or "unknown",
        "lean_kernel_passed": bool(report.get("lean_kernel_passed")),
        "axioms_used": list(report.get("axioms_used") or []),
        "numerical_passed": bool(numeric.get("ok")),
        "audit_card_sha256": card_sha256,
        "timestamp": ts,
        "signatures": {},
    }
    environment = {
        "challenge_lean_sha256": report.get("challenge_sha256", ""),
        "solution_lean_sha256": report.get("solution_sha256", ""),
        "axioms_used": list(report.get("axioms_used") or []),
        "forbidden_axioms_detected": list(
            report.get("forbidden_axioms_detected")
            or [
                a
                for v in report.get("violations", [])
                if v.get("code") == "FORBIDDEN_AXIOM"
                for a in v.get("axioms", [])
            ]
        ),
        "lean_available": bool(report.get("lean_available")),
        "numerical_spec_sha256": numeric.get("spec_sha256", ""),
        "numerical_script_sha256": numeric.get("script_sha256", ""),
        "random_seed": numeric.get("seed"),
    }
    predicate = {
        # Flat mirrors of the environment digests, so an attestation verifier can bind the exact bytes without
        # walking the nested blocks below.
        **{key: environment[key] for key in ("challenge_lean_sha256", "solution_lean_sha256", "random_seed")},
        "numerical_script_sha256": environment["numerical_script_sha256"],
        "audit_card_png_sha256": card_sha256,
        "paper_source": {"identifier": paper_id, "claim_id": claim_id},
        "verification_environment": environment,
        "verdict": {
            "status": status,
            "conditional_premises_flagged": [f["text"] for f in report.get("conditional_premises", [])],
            "audit_card_png_sha256": card_sha256,
        },
        "timestamp": ts,
    }
    out: dict[str, Any] = {"spec": spec, "predicate": predicate, "status": status}
    if sign_with is not None:
        from cipher_crest.engine import sign_jws_eddsa

        jws = sign_with.get("jws_signer") or sign_jws_eddsa
        out["jws"] = jws(predicate, sign_with["private_jwk"], kid=sign_with.get("kid"))
        spec["signatures"] = {"author": {"alg": "EdDSA", "kid": sign_with.get("kid"), "jws": out["jws"]}}
    return out
