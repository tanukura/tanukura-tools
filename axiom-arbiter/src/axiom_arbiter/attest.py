"""`verify_and_attest` / `verify_and_render_audit_card`: Challenge + Solution + numerical script → signed receipt.

Track A runs the Lean comparator (or the injected `lean_verifier`), Track B runs the seeded numerical script in the
sandbox (or the injected `sandbox_runner`), the 4-panel audit card is written to disk, and the resulting predicate is
Ed25519-signed via cipher-crest.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_validator

from axiom_arbiter.comparator import LeanVerifier
from axiom_arbiter.pipeline import run_science_pipeline
from axiom_arbiter.receipts import generate_signing_keypair
from axiom_arbiter.tensor_sandbox import SandboxRunner

PREDICATE_TYPE = "https://tanukura.dev/attestation/science-verification-receipt/v1"
AUDIT_CARD_NAME = "audit_card.png"
_SHA256_HEX = re.compile(r"[0-9a-f]{64}")


@dataclass(frozen=True)
class SciencePredicate:
    """The `science.verified.v1` predicate, with the digests an attestation verifier recomputes."""

    challenge_lean_sha256: str
    solution_lean_sha256: str
    numerical_script_sha256: str
    audit_card_png_sha256: str
    random_seed: int | None
    status: str
    axioms_used: tuple[str, ...]
    forbidden_axioms_detected: tuple[str, ...]
    conditional_premises_flagged: tuple[str, ...]


@dataclass(frozen=True)
class ScienceVerificationReceipt:
    """In-toto style attestation over a formal + empirical verification run."""

    predicateType: str  # noqa: N815 - in-toto predicate type is camelCase by specification
    predicate: SciencePredicate
    jws_signature: str
    status: str
    spec: dict[str, Any]
    audit_card_path: str


class AuditCardReceipt(BaseModel):
    """`tanukura_spec.ScienceVerificationReceipt` spec plus the Playbook 08 digests.

    `model_dump(mode="json", by_alias=True)` is directly appendable to a
    `tanukura_bento.receipts.ledger.ReceiptLedger`.
    """

    model_config = ConfigDict(extra="forbid")

    challenge_id: str = Field(..., min_length=1)
    lean_kernel_passed: bool
    axioms_used: list[str] = Field(default_factory=list)
    numerical_passed: bool
    audit_card_png_sha256: str
    forbidden_axioms_detected: list[str] = Field(default_factory=list)
    timestamp: str = Field(default_factory=lambda: datetime.now(UTC).isoformat())
    signatures: dict[str, Any] = Field(default_factory=dict)
    receipt_id: str = ""

    @field_validator("audit_card_png_sha256")
    @classmethod
    def _validate_card_sha256(cls, value: str) -> str:
        if not _SHA256_HEX.fullmatch(value):
            raise ValueError("audit_card_png_sha256 must be a 64-character lowercase hex digest")
        return value

    @property
    def audit_card_sha256(self) -> str:
        """The `tanukura_spec` field name for the same PNG digest."""
        return self.audit_card_png_sha256


def _signing_keypair() -> dict[str, Any] | None:
    """Author keypair, or None when `cipher-crest[signing]` is unavailable (the receipt stays unsigned)."""
    try:
        return generate_signing_keypair()
    except (ImportError, RuntimeError):
        return None


def verify_and_attest(
    challenge_src: str,
    solution_src: str,
    numerical_script: str,
    *,
    seed: int = 0,
    out_dir: str | Path,
    card_path: str | Path | None = None,
    use_lean: bool = True,
    lean_verifier: LeanVerifier | None = None,
    sandbox_runner: SandboxRunner | None = None,
    paper_id: str = "",
    claim_id: str = "",
    sign_with: dict[str, Any] | None = None,
) -> ScienceVerificationReceipt:
    """Verify a Challenge/Solution pair plus a seeded numerical script and return the signed receipt."""
    out_dir = Path(out_dir)
    card_path = Path(card_path) if card_path is not None else out_dir / AUDIT_CARD_NAME
    card_path.parent.mkdir(parents=True, exist_ok=True)
    run = run_science_pipeline(
        challenge_src,
        solution_src,
        numerical_script=numerical_script,
        seed=seed,
        use_lean=use_lean,
        lean_verifier=lean_verifier,
        sandbox_runner=sandbox_runner,
        save_card_path=str(card_path),
        paper_id=paper_id,
        claim_id=claim_id,
        sign_with=sign_with or _signing_keypair(),
    )
    predicate = run.receipt["predicate"]
    environment = predicate["verification_environment"]
    return ScienceVerificationReceipt(
        predicateType=PREDICATE_TYPE,
        predicate=SciencePredicate(
            challenge_lean_sha256=predicate["challenge_lean_sha256"],
            solution_lean_sha256=predicate["solution_lean_sha256"],
            numerical_script_sha256=predicate["numerical_script_sha256"],
            audit_card_png_sha256=predicate["audit_card_png_sha256"],
            random_seed=predicate["random_seed"],
            status=run.receipt["status"],
            axioms_used=tuple(environment["axioms_used"]),
            forbidden_axioms_detected=tuple(environment["forbidden_axioms_detected"]),
            conditional_premises_flagged=tuple(predicate["verdict"]["conditional_premises_flagged"]),
        ),
        jws_signature=str(run.receipt.get("jws", "")),
        status=run.receipt["status"],
        spec=run.receipt["spec"],
        audit_card_path=str(card_path),
    )


def verify_and_render_audit_card(
    challenge_src: str,
    solution_src: str,
    tensor_script: str,
    *,
    output_png: str | Path,
    bento_home: str | Path | None = None,
    allow_stub_fallback: bool = False,
    seed: int = 0,
) -> AuditCardReceipt:
    """Verify a Lean pair, run the seeded numerical script, render the PNG card and return the signed receipt.

    `bento_home` names the receipt ledger the caller will append the returned receipt to; the append itself stays
    with the caller, so verification writes nothing but the audit card. `allow_stub_fallback` skips the Lean kernel
    when no toolchain is installed, which keeps `lean_kernel_passed` false rather than claiming formal verification.
    """
    output_png = Path(output_png)
    run = verify_and_attest(
        challenge_src,
        solution_src,
        tensor_script,
        seed=seed,
        out_dir=output_png.parent,
        card_path=output_png,
        use_lean=not allow_stub_fallback,
    )
    return AuditCardReceipt(
        challenge_id=run.spec["challenge_id"],
        lean_kernel_passed=run.spec["lean_kernel_passed"],
        axioms_used=list(run.spec["axioms_used"]),
        numerical_passed=run.spec["numerical_passed"],
        audit_card_png_sha256=run.predicate.audit_card_png_sha256,
        forbidden_axioms_detected=list(run.predicate.forbidden_axioms_detected),
        timestamp=run.spec["timestamp"],
        signatures=dict(run.spec["signatures"]),
    )
