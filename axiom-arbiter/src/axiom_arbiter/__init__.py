"""Axiom Arbiter: Lean 4 Challenge/Solution comparator, seeded numerical sandbox and 4-panel audit card."""

from __future__ import annotations

from axiom_arbiter.attest import (
    AuditCardReceipt,
    SciencePredicate,
    ScienceVerificationReceipt,
    verify_and_attest,
    verify_and_render_audit_card,
)
from axiom_arbiter.card import render_audit_card
from axiom_arbiter.code_puppy_plugin import (
    AGENT_SYSTEM_PROMPT,
    TOOL_FUNCTIONS,
    TOOL_NAMES,
    axiom_verify_tool,
    build_axiom_arbiter_toolset,
    get_toolset,
    register_tools_on_target,
)
from axiom_arbiter.comparator import LeanPairVerdict, verify_lean_pair
from axiom_arbiter.lean import ALLOWED_AXIOMS, compare_challenge_solution, extract_theorems, scan_forbidden
from axiom_arbiter.numeric import SandboxError, run_numeric_check
from axiom_arbiter.premises import flag_conditional_premises
from axiom_arbiter.receipt import build_science_receipt, derive_status
from axiom_arbiter.receipts import sign_science_receipt, verify_science_receipt
from axiom_arbiter.tensor_sandbox import NumericalReport

__version__ = "0.1.0"

__all__ = [
    "AGENT_SYSTEM_PROMPT",
    "ALLOWED_AXIOMS",
    "TOOL_FUNCTIONS",
    "TOOL_NAMES",
    "AuditCardReceipt",
    "LeanPairVerdict",
    "NumericalReport",
    "SandboxError",
    "SciencePredicate",
    "ScienceVerificationReceipt",
    "axiom_verify_tool",
    "build_axiom_arbiter_toolset",
    "build_science_receipt",
    "compare_challenge_solution",
    "derive_status",
    "extract_theorems",
    "flag_conditional_premises",
    "get_toolset",
    "register_tools_on_target",
    "render_audit_card",
    "run_numeric_check",
    "scan_forbidden",
    "sign_science_receipt",
    "verify_and_attest",
    "verify_and_render_audit_card",
    "verify_lean_pair",
    "verify_science_receipt",
]
