"""Axiom Arbiter: Lean comparator, numeric sandbox, premises, audit card, receipts, tools and CLI."""

from __future__ import annotations

import json
import os
import stat
import sys
from pathlib import Path

import pytest
from typer.testing import CliRunner

from axiom_arbiter import (
    TOOL_NAMES,
    SandboxError,
    build_science_receipt,
    compare_challenge_solution,
    derive_status,
    extract_theorems,
    flag_conditional_premises,
    get_toolset,
    render_audit_card,
    run_numeric_check,
    scan_forbidden,
)
from axiom_arbiter.card import theorem_dependency_edges
from axiom_arbiter.cli import app
from axiom_arbiter.code_puppy_plugin import (
    TOOL_FUNCTIONS,
    axiom_compare_challenge,
    axiom_flag_conditionals,
    axiom_run_numeric_check,
    axiom_standards_info,
    axiom_verify_claim,
    handle_axiom_command,
)
from axiom_arbiter.numeric import det, rank

CHALLENGE = """import Mathlib

/-- The frozen challenge. -/
theorem add_zero_right (n : Nat) : n + 0 = n := by
  sorry

lemma helper_comm (a b : Nat) :
    a + b = b + a := by
  sorry
"""
SOLUTION = """import Mathlib

-- proof of the frozen statement (the word sorry here is only a comment)
theorem add_zero_right (n : Nat) : n + 0 = n := by
  simp

lemma helper_comm (a b : Nat) :
    a + b = b + a := by
  exact Nat.add_comm a b

theorem uses_both (n : Nat) : n + 0 = n := by
  have := helper_comm n 0
  exact add_zero_right n
"""


def make_fake_lean(tmp: Path, axioms: str = "propext, Classical.choice, Quot.sound", *, fail: bool = False) -> str:
    """A stand-in `lean` that answers `#print axioms NAME` lines (mock of an unavailable external runtime)."""
    py = tmp / "fake_lean.py"
    py.write_text(
        "import re, sys\n"
        f"AX = {axioms!r}\nFAIL = {fail!r}\n"
        "src = open(sys.argv[-1], encoding='utf-8').read()\n"
        "if FAIL:\n    print('Solution.lean:3:4: error: unsolved goals'); sys.exit(1)\n"
        "for n in re.findall(r'#print axioms (\\S+)', src):\n"
        "    print(f\"'{n}' depends on axioms: [{AX}]\" if AX else f\"'{n}' does not depend on any axioms\")\n",
        encoding="utf-8")
    if os.name == "nt":
        exe = tmp / "fake_lean.cmd"
        exe.write_text(f'@echo off\r\n"{sys.executable}" "{py}" %*\r\n', encoding="utf-8")
    else:
        exe = tmp / "fake_lean.sh"
        exe.write_text(f'#!/bin/sh\nexec "{sys.executable}" "{py}" "$@"\n', encoding="utf-8")
        exe.chmod(exe.stat().st_mode | stat.S_IEXEC)
    return str(exe)


# ----- Lean parsing & static comparison -----------------------------------------------------------


def test_extract_theorems_handles_comments_multiline_and_lemma() -> None:
    thms = extract_theorems(SOLUTION)
    assert set(thms) == {"add_zero_right", "helper_comm", "uses_both"}
    assert thms["add_zero_right"]["statement"] == "(n : Nat) : n + 0 = n"
    assert thms["helper_comm"]["statement"] == "(a b : Nat) : a + b = b + a" and thms["helper_comm"]["kind"] == "lemma"
    assert "uses_both" not in extract_theorems("/- theorem hidden : True := trivial -/\n-- theorem hidden2 : True := trivial\n")


def test_forbidden_constructs_ignore_comments_and_strings() -> None:
    assert scan_forbidden('-- sorry\n/- native_decide /- nested -/ unsafe -/\ndef s := "sorry axiom"\n') == []
    hits = {h["construct"] for h in scan_forbidden("theorem t : True := by\n  sorry\nunsafe def f := 1\naxiom bad : False\n"
                                                    "theorem u : 1 = 1 := by native_decide\n@[implemented_by foo] def g := 1\n")}
    assert hits == {"sorry", "unsafe", "custom_axiom", "native_decide", "implemented_by"}


def test_static_only_never_claims_formal_verification() -> None:
    res = compare_challenge_solution(CHALLENGE, SOLUTION, use_lean=False)
    assert res["verdict"] == "STATIC_ONLY_UNVERIFIED" and res["lean_kernel_passed"] is False and not res["violations"]
    res2 = compare_challenge_solution(CHALLENGE, SOLUTION, lean_executable="definitely-not-installed-lean")
    assert res2["verdict"] == "STATIC_ONLY_UNVERIFIED" and res2["lean_available"] is False


def test_statement_mismatch_and_missing_theorem_rejected() -> None:
    changed = SOLUTION.replace("n + 0 = n := by\n  simp", "0 + n = n := by\n  simp")
    res = compare_challenge_solution(CHALLENGE, changed, use_lean=False)
    assert res["verdict"] == "REJECTED" and res["violations"][0]["code"] == "STATEMENT_MISMATCH"
    missing = compare_challenge_solution(CHALLENGE, SOLUTION.replace("lemma helper_comm", "lemma other_name"), use_lean=False)
    assert {v["code"] for v in missing["violations"]} == {"THEOREM_MISSING_IN_SOLUTION"}
    none = compare_challenge_solution("def x := 1", SOLUTION, use_lean=False)
    assert none["violations"][0]["code"] == "CHALLENGE_THEOREM_NOT_FOUND"


@pytest.mark.parametrize("bad", ["  sorry", "  native_decide", "unsafe def z := 1", "axiom cheat : False"])
def test_forbidden_solution_constructs_rejected(bad: str) -> None:
    sol = SOLUTION.replace("  simp", f"  simp\n{bad}", 1) if bad.startswith(("unsafe", "axiom")) else SOLUTION.replace("  simp", bad, 1)
    res = compare_challenge_solution(CHALLENGE, sol, use_lean=False)
    assert res["verdict"] == "REJECTED" and any(v["code"] == "FORBIDDEN_CONSTRUCT" for v in res["violations"])


def test_theorem_filter() -> None:
    res = compare_challenge_solution(CHALLENGE, SOLUTION, theorem="add_zero_right", use_lean=False)
    assert res["theorems"] == ["add_zero_right"]
    assert compare_challenge_solution(CHALLENGE, SOLUTION, theorem="nope", use_lean=False)["verdict"] == "REJECTED"


# ----- Lean kernel path (mocked executable) -------------------------------------------------------


def test_kernel_pass_with_standard_axioms_is_verified_formal(tmp_path: Path) -> None:
    res = compare_challenge_solution(CHALLENGE, SOLUTION, lean_executable=make_fake_lean(tmp_path))
    assert res["verdict"] == "VERIFIED_FORMAL" and res["lean_kernel_passed"] is True
    assert res["axioms_used"] == ["Classical.choice", "Quot.sound", "propext"] and res["lean_output_sha256"]


def test_axiom_free_proof_is_verified(tmp_path: Path) -> None:
    res = compare_challenge_solution(CHALLENGE, SOLUTION, lean_executable=make_fake_lean(tmp_path, axioms=""))
    assert res["verdict"] == "VERIFIED_FORMAL" and res["axioms_used"] == []


@pytest.mark.parametrize("axioms", ["propext, sorryAx", "MyCustomAxiom", "Classical.choice, Lean.ofReduceBool"])
def test_kernel_reporting_forbidden_axioms_is_rejected(tmp_path: Path, axioms: str) -> None:
    res = compare_challenge_solution(CHALLENGE, SOLUTION, lean_executable=make_fake_lean(tmp_path, axioms=axioms))
    assert res["verdict"] == "REJECTED" and res["lean_kernel_passed"] is False
    assert any(v["code"] == "FORBIDDEN_AXIOM" for v in res["violations"])


def test_kernel_compile_error_is_rejected(tmp_path: Path) -> None:
    res = compare_challenge_solution(CHALLENGE, SOLUTION, lean_executable=make_fake_lean(tmp_path, fail=True))
    assert res["verdict"] == "REJECTED" and res["violations"][0]["code"] == "LEAN_COMPILE_ERROR"


# ----- numeric sandbox ---------------------------------------------------------------------------


def test_exact_rank_and_det() -> None:
    assert rank([[1, 2], [2, 4]]) == 1 and rank([[1, 0], [0, 1]]) == 2 and rank([[0, 0], [0, 0]]) == 0
    assert det([[1, 2], [3, 4]]) == -2 and det([[2, 0, 0], [0, 3, 0], [0, 0, 4]]) == 24 and det([[1, 2], [2, 4]]) == 0
    with pytest.raises(SandboxError):
        det([[1, 2, 3], [4, 5, 6]])


MATRIX_SPEC = {"seed": 7, "trials": 200, "vars": {"A": {"dist": "matrix", "rows": 3, "cols": 3, "lo": -2, "hi": 2}},
               "assert": "rank(matmul(A, A)) <= rank(A)"}


def test_numeric_true_claim_passes_deterministically() -> None:
    a, b = run_numeric_check(MATRIX_SPEC), run_numeric_check(MATRIX_SPEC)
    assert a["ok"] and a["passes"] == a["evaluated"] == 200 and a["first_counterexample"] is None
    assert a["convergence"] == b["convergence"] and a["spec_sha256"] == b["spec_sha256"]
    other = run_numeric_check({**MATRIX_SPEC, "seed": 8})
    assert other["spec_sha256"] != a["spec_sha256"]


def test_numeric_false_claim_reports_counterexample() -> None:
    res = run_numeric_check({"seed": 1, "trials": 100, "vars": {"x": {"dist": "uniform", "lo": 0, "hi": 10}}, "assert": "x < 5"})
    assert not res["ok"] and res["failures"] > 0 and res["first_counterexample"]["inputs"]["x"] >= 5


def test_numeric_assume_filters_and_vacuous_is_not_ok() -> None:
    res = run_numeric_check({"seed": 1, "trials": 200, "vars": {"n": {"dist": "int", "lo": 1, "hi": 50}},
                             "assume": "n > 10", "assert": "n * n > n"})
    assert res["ok"] and res["evaluated"] < 200
    vac = run_numeric_check({"seed": 1, "trials": 20, "vars": {"n": {"dist": "int", "lo": 1, "hi": 5}}, "assume": "n > 100", "assert": "n > 0"})
    assert vac["vacuous"] and vac["ok"] is False


def test_numeric_identity_with_tolerance() -> None:
    res = run_numeric_check({"seed": 3, "trials": 300, "vars": {"x": {"dist": "uniform", "lo": -3, "hi": 3}},
                             "assert": "abs(sin(x)*sin(x) + cos(x)*cos(x) - 1) < tol * 1000"})
    assert res["ok"]


@pytest.mark.parametrize("expr", [
    "__import__('os').system('echo hi')", "().__class__", "open('x')", "x.real", "[i for i in range(3)]",
    "lambda: 1", "(a := 1)", "2 ** 1000", "'a' + 'b'", "eval('1')", "x[0]", "f'{x}'", "_hidden", "max(key=abs)",
])
def test_sandbox_rejects_unsafe_expressions(expr: str) -> None:
    with pytest.raises(SandboxError):
        run_numeric_check({"seed": 0, "trials": 1, "vars": {"x": {"dist": "int", "lo": 0, "hi": 1}}, "assert": expr})


def test_sandbox_limits() -> None:
    with pytest.raises(SandboxError):
        run_numeric_check({"assert": "1 == 1", "trials": 10**9})
    with pytest.raises(SandboxError):
        run_numeric_check({"assert": "1" + " + 1" * 1500})
    with pytest.raises(SandboxError):
        run_numeric_check({"assert": "1 == 1", "vars": {"M": {"dist": "matrix", "rows": 99, "cols": 2}}})
    with pytest.raises(SandboxError):
        run_numeric_check({"assert": "1 == 1", "vars": {"M": {"dist": "nope"}}})
    with pytest.raises(SandboxError):
        run_numeric_check({"vars": {}})


def test_division_by_zero_counts_as_failure_not_crash() -> None:
    res = run_numeric_check({"seed": 0, "trials": 5, "vars": {"n": {"dist": "int", "lo": 0, "hi": 0}}, "assert": "1 / n > 0"})
    assert res["failures"] == 5 and "ZeroDivisionError" in json.dumps(res["first_counterexample"])


# ----- premises, card, receipt -------------------------------------------------------------------


def test_conditional_premise_flags() -> None:
    text = "Theorem 2.1 holds assuming ω_k < 9/4.\nPlain statement.\nThis is a conjecture we do not prove.\nSuppose n is even.\n"
    flags = flag_conditional_premises(text)
    assert [f["line"] for f in flags] == [1, 3, 4] and flags[0]["kind"] in {"assumption", "bound_hypothesis"}
    assert flag_conditional_premises("A clean unconditional theorem.") == []


def test_audit_card_png_and_dag_edges(tmp_path: Path) -> None:
    assert ("add_zero_right", "uses_both") in theorem_dependency_edges(SOLUTION)
    assert ("uses_both", "add_zero_right") not in theorem_dependency_edges(SOLUTION)
    report = compare_challenge_solution(CHALLENGE, SOLUTION, use_lean=False)
    report["numeric"] = run_numeric_check(MATRIX_SPEC)
    out = tmp_path / "card.png"
    card = render_audit_card(report, solution_text=SOLUTION, save_path=out)
    assert card["png_bytes"][:8] == b"\x89PNG\r\n\x1a\n" and (card["width"], card["height"]) == (1200, 800)
    assert out.read_bytes() == card["png_bytes"] and len(card["sha256"]) == 64


@pytest.mark.parametrize(("verdict", "numeric", "expected"), [
    ("VERIFIED_FORMAL", {"ok": True}, "VERIFIED_FORMAL_AND_EMPIRICAL"),
    ("VERIFIED_FORMAL", None, "VERIFIED_FORMAL"),
    ("STATIC_ONLY_UNVERIFIED", {"ok": True}, "VERIFIED_EMPIRICAL"),
    ("STATIC_ONLY_UNVERIFIED", None, "UNVERIFIED_STATIC_ONLY"),
    ("VERIFIED_FORMAL", {"ok": False}, "REJECTED"),
    ("REJECTED", {"ok": True}, "REJECTED"),
    ("VERIFIED_FORMAL", {"ok": False, "vacuous": True}, "VERIFIED_FORMAL"),
])
def test_derive_status_matrix(verdict: str, numeric: dict | None, expected: str) -> None:
    assert derive_status(verdict, numeric) == expected


def test_receipt_spec_core_and_signature() -> None:
    pytest.importorskip("cryptography", reason="Ed25519 receipt signing needs cipher-crest[signing]")
    from cipher_crest.engine import generate_ed25519_keypair, verify_jws_eddsa

    report = {**compare_challenge_solution(CHALLENGE, SOLUTION, use_lean=False), "numeric": run_numeric_check(MATRIX_SPEC),
              "conditional_premises": flag_conditional_premises("assuming X")}
    kp = generate_ed25519_keypair()
    r = build_science_receipt(report, card_sha256="a" * 64, paper_id="arXiv:0000.00000", claim_id="lemma-1", sign_with=kp)
    assert set(r["spec"]) == {"challenge_id", "lean_kernel_passed", "axioms_used", "numerical_passed", "audit_card_sha256", "timestamp", "signatures"}
    assert r["status"] == "VERIFIED_EMPIRICAL" and r["predicate"]["verdict"]["conditional_premises_flagged"] == ["assuming X"]
    ver = verify_jws_eddsa(r["jws"], kp["public_jwk"])
    assert ver["valid"] and ver["payload"]["verdict"]["status"] == "VERIFIED_EMPIRICAL"


# ----- tools / CLI -------------------------------------------------------------------------------


def test_toolset_registers_all_tools_and_json_safe_errors() -> None:
    ts = get_toolset()
    names = set(getattr(ts, "tools", {}) or {})
    assert set(TOOL_NAMES) == set(TOOL_FUNCTIONS) and len(TOOL_NAMES) == 6
    if names:
        assert names == set(TOOL_NAMES)
    err = axiom_run_numeric_check({"assert": "__import__('os')"})
    assert err["ok"] is False and err["error_type"] == "SandboxError"
    assert axiom_standards_info("NOPE")["found"] is False and axiom_standards_info("LEAN4")["found"] is True


def test_verify_claim_end_to_end_without_lean(tmp_path: Path) -> None:
    res = axiom_verify_claim(CHALLENGE, SOLUTION, MATRIX_SPEC, "Assuming Hypothesis H, the bound holds.", paper_id="p1",
                             claim_id="c1", render_card=False, save_card_path=str(tmp_path / "c.png"), use_lean=False)
    assert res["status"] == "VERIFIED_EMPIRICAL" and res["verdict"] == "STATIC_ONLY_UNVERIFIED"
    assert res["receipt"]["predicate"]["verdict"]["conditional_premises_flagged"]
    assert (tmp_path / "c.png").is_file() and res["audit_card"]["sha256"] == res["receipt"]["spec"]["audit_card_sha256"]


def test_verify_claim_with_mock_kernel(tmp_path: Path) -> None:
    res = axiom_verify_claim(CHALLENGE, SOLUTION, MATRIX_SPEC, lean_executable=make_fake_lean(tmp_path), render_card=False)
    assert res["status"] == "VERIFIED_FORMAL_AND_EMPIRICAL" and res["receipt"]["spec"]["lean_kernel_passed"] is True


def test_tool_accepts_paths_and_slash_command(tmp_path: Path) -> None:
    c, s, sp = tmp_path / "C.lean", tmp_path / "S.lean", tmp_path / "spec.json"
    c.write_text(CHALLENGE, encoding="utf-8")
    s.write_text(SOLUTION, encoding="utf-8")
    sp.write_text(json.dumps(MATRIX_SPEC), encoding="utf-8")
    assert axiom_compare_challenge(str(c), str(s), use_lean=False)["verdict"] == "STATIC_ONLY_UNVERIFIED"
    assert axiom_run_numeric_check(str(sp))["ok"] is True
    paper = tmp_path / "p.md"
    paper.write_text("Suppose the conjecture holds.", encoding="utf-8")
    assert axiom_flag_conditionals(str(paper))["count"] == 1
    assert "Axiom Arbiter" in handle_axiom_command([]) and "Invalid" in handle_axiom_command(["compare"])
    assert json.loads(handle_axiom_command(["numeric", str(sp)]))["ok"] is True


def test_cli_exit_codes(tmp_path: Path) -> None:
    c, s, bad = tmp_path / "C.lean", tmp_path / "S.lean", tmp_path / "B.lean"
    c.write_text(CHALLENGE, encoding="utf-8")
    s.write_text(SOLUTION, encoding="utf-8")
    bad.write_text(SOLUTION.replace("  simp", "  sorry", 1), encoding="utf-8")
    runner = CliRunner()
    assert runner.invoke(app, ["compare", str(c), str(s), "--no-lean"]).exit_code == 3  # static only, never 0
    assert runner.invoke(app, ["compare", str(c), str(bad), "--no-lean"]).exit_code == 1
    assert runner.invoke(app, ["compare", str(c), str(s), "--lean", make_fake_lean(tmp_path)]).exit_code == 0
    spec = tmp_path / "spec.json"
    spec.write_text(json.dumps(MATRIX_SPEC), encoding="utf-8")
    assert runner.invoke(app, ["numeric", str(spec)]).exit_code == 0
    spec.write_text(json.dumps({**MATRIX_SPEC, "assert": "rank(A) > 3"}), encoding="utf-8")
    assert runner.invoke(app, ["numeric", str(spec)]).exit_code == 1
    assert runner.invoke(app, ["standards"]).exit_code == 0
