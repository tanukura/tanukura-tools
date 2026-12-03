"""Lean 4 Challenge/Solution comparator (Playbook 08 §5 Track A).

Statically verifies that a Solution file proves the frozen Challenge statement verbatim and contains no
trust-widening constructs; when a `lean` executable is available it also runs the kernel and audits
`#print axioms`. Without Lean the verdict can never exceed `STATIC_ONLY_UNVERIFIED`.
"""

from __future__ import annotations

import hashlib
import re
import shutil
import subprocess
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

ALLOWED_AXIOMS = frozenset({"propext", "Classical.choice", "Quot.sound"})

_FORBIDDEN: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("sorry", re.compile(r"\bsorry\b")),
    ("custom_axiom", re.compile(r"(?m)^\s*(?:private\s+|protected\s+)?axiom\b")),
    ("native_decide", re.compile(r"\bnative_decide\b")),
    ("unsafe", re.compile(r"\bunsafe\b")),
    ("implemented_by", re.compile(r"@\[[^\]]*\bimplemented_by\b")),
    ("extern", re.compile(r"@\[[^\]]*\bextern\b")),
    ("ofReduceBool", re.compile(r"\bofReduceBool\b")),
)
_DECL = re.compile(r"(?m)^[ \t]*(?:(?:private|protected|noncomputable)\s+)*(theorem|lemma)\s+([^\s:({\[⟨]+)")
_AXIOM_LINE = re.compile(r"'?([^'\s]+)'? depends on axioms: \[(.*?)\]")
_NO_AXIOM_LINE = re.compile(r"'?([^'\s]+)'? does not depend on any axioms")


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def strip_comments_and_strings(text: str) -> str:
    """Blank out `-- line`, nested `/- block -/` comments and string literals, preserving line structure."""
    out: list[str] = []
    i, n, depth = 0, len(text), 0
    while i < n:
        two = text[i : i + 2]
        if depth == 0 and two == "--":
            while i < n and text[i] != "\n":
                out.append(" ")
                i += 1
        elif two == "/-":
            depth += 1
            out.append("  ")
            i += 2
        elif depth > 0 and two == "-/":
            depth -= 1
            out.append("  ")
            i += 2
        elif depth > 0:
            out.append("\n" if text[i] == "\n" else " ")
            i += 1
        elif text[i] == '"':
            out.append(" ")
            i += 1
            while i < n and text[i] != '"':
                if text[i] == "\\" and i + 1 < n:
                    out.append(" ")
                    i += 1
                out.append("\n" if text[i] == "\n" else " ")
                i += 1
            if i < n:
                out.append(" ")
                i += 1
        else:
            out.append(text[i])
            i += 1
    return "".join(out)


def _normalize(s: str) -> str:
    return re.sub(r"\s+", " ", s).strip()


def extract_theorems(text: str) -> dict[str, dict[str, Any]]:
    """Map theorem/lemma name -> {kind, statement (binders + type, whitespace-normalised), line, body}."""
    clean = strip_comments_and_strings(text)
    found: dict[str, dict[str, Any]] = {}
    decls = list(_DECL.finditer(clean))
    for idx, m in enumerate(decls):
        depth, j = 0, m.end()
        stmt_end = None
        while j < len(clean):
            ch = clean[j]
            if ch in "([{⟨":
                depth += 1
            elif ch in ")]}⟩":
                depth = max(0, depth - 1)
            elif depth == 0 and clean.startswith(":=", j):
                stmt_end = j
                break
            elif depth == 0 and clean.startswith("where", j) and not clean[j - 1].isalnum():
                stmt_end = j
                break
            j += 1
        if stmt_end is None:
            continue
        body_end = decls[idx + 1].start() if idx + 1 < len(decls) else len(clean)
        found[m.group(2)] = {
            "kind": m.group(1),
            "statement": _normalize(clean[m.end() : stmt_end]),
            "line": clean.count("\n", 0, m.start()) + 1,
            "body": clean[stmt_end:body_end],
        }
    return found


def scan_forbidden(text: str) -> list[dict[str, Any]]:
    clean = strip_comments_and_strings(text)
    hits: list[dict[str, Any]] = []
    for label, rx in _FORBIDDEN:
        for m in rx.finditer(clean):
            hits.append({"construct": label, "line": clean.count("\n", 0, m.start()) + 1})
    return hits


def find_lean(executable: str | None = None) -> str | None:
    cand = executable or "lean"
    return shutil.which(cand) or (cand if executable and Path(executable).is_file() else None)


@dataclass
class LeanRun:
    available: bool
    ok: bool = False
    axioms: dict[str, list[str]] = field(default_factory=dict)
    errors: list[str] = field(default_factory=list)
    output_sha256: str = ""


def run_lean_axiom_check(
    solution_text: str,
    theorem_names: list[str],
    *,
    lean_executable: str | None = None,
    lake_project: str | Path | None = None,
    timeout: float = 120.0,
) -> LeanRun:
    exe = find_lean(lean_executable)
    if exe is None:
        return LeanRun(available=False)
    audit = "\n".join(f"#print axioms {n}" for n in theorem_names)
    with tempfile.TemporaryDirectory(prefix="axiom-arbiter-") as tmp:
        src = Path(tmp) / "Solution.lean"
        src.write_text(solution_text.rstrip() + "\n\n" + audit + "\n", encoding="utf-8")
        cmd = ["lake", "env", exe, str(src)] if lake_project else [exe, str(src)]
        try:
            proc = subprocess.run(  # noqa: S603 - fixed argv, zero shell, bounded by timeout
                cmd, cwd=str(lake_project) if lake_project else tmp, capture_output=True, text=True,
                timeout=timeout, env=None,
            )
        except subprocess.TimeoutExpired:
            return LeanRun(available=True, errors=["LEAN_TIMEOUT"])
        except OSError as exc:
            return LeanRun(available=True, errors=[f"LEAN_LAUNCH_FAILED: {exc}"])
    out = (proc.stdout or "") + (proc.stderr or "")
    run = LeanRun(available=True, output_sha256=sha256_text(out))
    for m in _AXIOM_LINE.finditer(out):
        run.axioms[m.group(1)] = [a.strip() for a in m.group(2).split(",") if a.strip()]
    for m in _NO_AXIOM_LINE.finditer(out):
        run.axioms[m.group(1)] = []
    err_lines = [ln.strip() for ln in out.splitlines() if re.search(r"\berror\b", ln)]
    if proc.returncode != 0 or err_lines:
        run.errors = err_lines[:10] or [f"LEAN_EXIT_{proc.returncode}"]
    missing = [n for n in theorem_names if n not in run.axioms]
    if missing and not run.errors:
        run.errors = [f"no #print axioms output for: {missing}"]
    run.ok = not run.errors
    return run


def compare_challenge_solution(
    challenge_text: str,
    solution_text: str,
    *,
    theorem: str | None = None,
    lean_executable: str | None = None,
    lake_project: str | Path | None = None,
    use_lean: bool = True,
    timeout: float = 120.0,
) -> dict[str, Any]:
    """Two-file Challenge/Solution check. Returns a verdict plus every violation found."""
    ch = extract_theorems(challenge_text)
    so = extract_theorems(solution_text)
    targets = [theorem] if theorem else sorted(ch)
    violations: list[dict[str, Any]] = []
    if not targets or any(t not in ch for t in targets):
        violations.append({"code": "CHALLENGE_THEOREM_NOT_FOUND", "detail": f"targets={targets}"})
    for name in targets:
        if name not in ch:
            continue
        if name not in so:
            violations.append({"code": "THEOREM_MISSING_IN_SOLUTION", "theorem": name})
        elif so[name]["statement"] != ch[name]["statement"]:
            violations.append({"code": "STATEMENT_MISMATCH", "theorem": name, "challenge": ch[name]["statement"],
                               "solution": so[name]["statement"]})
    for hit in scan_forbidden(solution_text):
        violations.append({"code": "FORBIDDEN_CONSTRUCT", **hit})

    lean: LeanRun | None = None
    axioms_used: list[str] = []
    if use_lean and not violations:
        lean = run_lean_axiom_check(solution_text, [t for t in targets if t in so], lean_executable=lean_executable,
                                    lake_project=lake_project, timeout=timeout)
        if lean.available:
            if lean.errors:
                violations.append({"code": "LEAN_COMPILE_ERROR", "detail": lean.errors})
            for thm, axs in lean.axioms.items():
                axioms_used += [a for a in axs if a not in axioms_used]
                bad = [a for a in axs if a not in ALLOWED_AXIOMS]
                if bad:
                    violations.append({"code": "FORBIDDEN_AXIOM", "theorem": thm, "axioms": bad})
    if violations:
        verdict = "REJECTED"
    elif lean is not None and lean.available and lean.ok:
        verdict = "VERIFIED_FORMAL"
    else:
        verdict = "STATIC_ONLY_UNVERIFIED"
    return {
        "verdict": verdict,
        "lean_available": bool(lean and lean.available),
        "lean_kernel_passed": verdict == "VERIFIED_FORMAL",
        "axioms_used": sorted(axioms_used),
        "violations": violations,
        "theorems": targets,
        "challenge_sha256": sha256_text(challenge_text),
        "solution_sha256": sha256_text(solution_text),
        "lean_output_sha256": lean.output_sha256 if lean else "",
    }
