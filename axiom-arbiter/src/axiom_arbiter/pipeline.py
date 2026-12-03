"""One verification pipeline shared by the Code Puppy tools, the CLI and `verify_and_attest`.

Track A (Lean comparator) → Track B (seeded numerical sandbox) → conditional-premise flags → 4-panel audit card →
signed ScienceVerificationReceipt → optional Bento receipt-ledger append.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from axiom_arbiter.card import render_audit_card
from axiom_arbiter.comparator import LeanVerifier, verify_lean_pair
from axiom_arbiter.numeric import run_numeric_check
from axiom_arbiter.premises import flag_conditional_premises
from axiom_arbiter.receipt import build_science_receipt
from axiom_arbiter.receipt_ledger import append_science_receipt
from axiom_arbiter.tensor_sandbox import SandboxRunner, run_numerical_verification


@dataclass(frozen=True)
class ScienceRun:
    """Everything one verification produced: the report, the card, the science receipt and its ledger statement."""

    report: dict[str, Any]
    card: dict[str, Any]
    receipt: dict[str, Any]
    receipt_statement: dict[str, Any] | None = None

    @property
    def png_bytes(self) -> bytes:
        return self.card["png_bytes"]


def run_science_pipeline(
    challenge_text: str,
    solution_text: str,
    *,
    numerical_script: str | None = None,
    numeric_spec: dict[str, Any] | None = None,
    paper_text: str | None = None,
    theorem: str | None = None,
    seed: int = 0,
    use_lean: bool = True,
    lean_verifier: LeanVerifier | None = None,
    lean_executable: str | None = None,
    lake_project: str | None = None,
    timeout: float = 120.0,
    sandbox_runner: SandboxRunner | None = None,
    save_card_path: str | None = None,
    paper_id: str = "",
    claim_id: str = "",
    sign_with: dict[str, Any] | None = None,
    receipts_dir: str | None = None,
) -> ScienceRun:
    """Run the full formal + empirical verification and bind its evidence into a receipt."""
    pair = verify_lean_pair(
        challenge_text,
        solution_text,
        theorem=theorem,
        verifier=lean_verifier,
        use_lean=use_lean,
        lean_executable=lean_executable,
        lake_project=lake_project,
        timeout=timeout,
    )
    report = pair.to_report()
    numeric: dict[str, Any] | None = None
    premises: list[dict[str, Any]] = []
    if numerical_script is not None:
        numeric_report = run_numerical_verification(numerical_script, seed=seed, sandbox_runner=sandbox_runner)
        numeric = numeric_report.to_dict()
        premises = [dict(flag) for flag in numeric_report.premise_flags]
    elif numeric_spec is not None:
        numeric = run_numeric_check(numeric_spec)
    if paper_text is not None:
        premises = flag_conditional_premises(paper_text)
    report["numeric"] = numeric
    report["conditional_premises"] = premises

    card = render_audit_card(report, solution_text=solution_text, save_path=save_card_path)
    receipt = build_science_receipt(
        report,
        card_sha256=card["sha256"],
        paper_id=paper_id,
        claim_id=claim_id,
        sign_with=sign_with,
    )
    statement = append_science_receipt(receipt["spec"], receipts_dir) if receipts_dir else None
    return ScienceRun(report=report, card=card, receipt=receipt, receipt_statement=statement)
