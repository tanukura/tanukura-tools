"""Seeded numerical verification inside an isolated sandbox (Playbook 08 §5 Track B).

The submitted script runs in a scrubbed environment: no credentials, no proxy route, an ephemeral workdir and a
bounded timeout. Declarative claims that never need code still go through `axiom_arbiter.numeric.run_numeric_check`.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import tempfile
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from axiom_arbiter.lean import sha256_text
from axiom_arbiter.numeric import SandboxError
from axiom_arbiter.premises import flag_conditional_premises
from axiom_arbiter.receipt import derive_status

DENY_ALL = "deny_all"
UNTRUSTED_EXTERNAL = "UNTRUSTED_EXTERNAL"

_NETWORK_RE = re.compile(
    r"\b(?:urllib|requests|httpx|aiohttp|socket|http\.client|urlopen|ftplib|smtplib|telnetlib)\b", re.I
)

SandboxRunner = Callable[[list[str]], Any]


@dataclass(frozen=True)
class NumericalReport:
    """Outcome of one seeded numerical verification run."""

    passed: bool
    verdict_status: str
    seed: int
    script_sha256: str
    returncode: int
    stdout: str
    stderr: str
    output: dict[str, Any] | None
    network_egress: str
    taint_level: str
    egress_blocked: bool
    conditional_premises: tuple[str, ...]
    premise_flags: tuple[dict[str, Any], ...]
    conditional_premises_flagged: bool

    def to_dict(self) -> dict[str, Any]:
        """Return the `numeric` block expected by `receipt.build_science_receipt` and the audit card."""
        return {
            "ok": self.passed,
            "vacuous": False,
            "seed": self.seed,
            "spec_sha256": self.script_sha256,
            "script_sha256": self.script_sha256,
            "verdict_status": self.verdict_status,
            "network_egress": self.network_egress,
            "taint_level": self.taint_level,
            "egress_blocked": self.egress_blocked,
            "conditional_premises": list(self.conditional_premises),
            "conditional_premises_flagged": self.conditional_premises_flagged,
            "returncode": self.returncode,
            "output": self.output,
        }


@dataclass(frozen=True)
class _SandboxRun:
    returncode: int
    stdout: str
    stderr: str
    network_egress: str
    taint_level: str


def _sandbox_env(workdir: str, network_egress: str, taint_level: str) -> dict[str, str]:
    """Minimal allow-list environment: no tokens, no credentials, deny-all network routed into a dead proxy."""
    deny = network_egress == DENY_ALL
    return {
        "PATH": os.environ.get("PATH", ""),
        "SYSTEMROOT": os.environ.get("SYSTEMROOT", ""),
        "TEMP": workdir,
        "TMP": workdir,
        "PYTHONUTF8": "1",
        "PYTHONIOENCODING": "utf-8",
        "TANUKURA_SANDBOX_NETWORK_EGRESS": network_egress,
        "TANUKURA_TAINT_LEVEL": taint_level,
        "HTTP_PROXY": "http://127.0.0.1:0" if deny else "",
        "HTTPS_PROXY": "http://127.0.0.1:0" if deny else "",
    }


def _run_local(
    command: list[str], *, workdir: str, network_egress: str, taint_level: str, timeout: float
) -> _SandboxRun:
    """Local fallback when no microVM runtime is available: fixed argv, scrubbed env, bounded timeout."""
    try:
        completed = subprocess.run(  # noqa: S603 - fixed argv, zero shell, scrubbed env, bounded timeout
            command,
            cwd=workdir,
            env=_sandbox_env(workdir, network_egress, taint_level),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            check=False,
        )
    except subprocess.TimeoutExpired:
        return _SandboxRun(-1, "", "SANDBOX_TIMEOUT", network_egress, taint_level)
    except OSError as exc:
        return _SandboxRun(-1, "", f"SANDBOX_LAUNCH_FAILED: {exc}", network_egress, taint_level)
    return _SandboxRun(
        returncode=completed.returncode,
        stdout=completed.stdout or "",
        stderr=completed.stderr or "",
        network_egress=network_egress,
        taint_level=taint_level,
    )


def _parse_output(stdout: str) -> dict[str, Any] | None:
    """Return the last JSON object printed by the script, if any."""
    for line in reversed(stdout.splitlines()):
        if line.strip():
            try:
                parsed = json.loads(line)
            except json.JSONDecodeError:
                return None
            return parsed if isinstance(parsed, dict) else None
    return None


def run_numerical_verification(
    script_src: str,
    *,
    hypotheses: Sequence[str] = (),
    seed: int = 0,
    sandbox_runner: SandboxRunner | None = None,
    network_egress: str = DENY_ALL,
    taint_level: str = UNTRUSTED_EXTERNAL,
    timeout: float = 15.0,
) -> NumericalReport:
    """Run one seeded numerical script in the sandbox and report pass, egress and premise status."""
    if not isinstance(script_src, str) or not script_src.strip():
        raise SandboxError("numerical script must be a non-empty string")
    seed = int(seed)
    with tempfile.TemporaryDirectory(prefix="axiom-arbiter-numeric-") as tmp:
        script_path = Path(tmp) / "numerical_check.py"
        script_path.write_text(script_src, encoding="utf-8")
        command = [sys.executable, str(script_path)]
        if sandbox_runner is not None:
            result = sandbox_runner(command)
        else:
            result = _run_local(
                command, workdir=tmp, network_egress=network_egress, taint_level=taint_level, timeout=timeout
            )
    returncode = int(getattr(result, "returncode", 1))
    stdout = str(getattr(result, "stdout", "") or "")
    stderr = str(getattr(result, "stderr", "") or "")
    premises = tuple(str(h) for h in hypotheses)
    passed = returncode == 0
    return NumericalReport(
        passed=passed,
        verdict_status=derive_status("REJECTED" if not passed else "STATIC_ONLY_UNVERIFIED", {"ok": passed}),
        seed=seed,
        script_sha256=sha256_text(script_src),
        returncode=returncode,
        stdout=stdout,
        stderr=stderr,
        output=_parse_output(stdout),
        network_egress=str(getattr(result, "network_egress", network_egress)),
        taint_level=str(getattr(result, "taint_level", taint_level)),
        egress_blocked=bool(_NETWORK_RE.search(script_src)) and network_egress == DENY_ALL,
        conditional_premises=premises,
        premise_flags=tuple(flag_conditional_premises("\n".join(premises))),
        conditional_premises_flagged=bool(premises),
    )
