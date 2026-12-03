"""`run_numerical_verification` adapter for inline numerical snippets (`code=`) rather than script files.

The sandbox itself lives in `axiom_arbiter.tensor_sandbox`; this module only names the inline-snippet entry point
used by callers that hold the paper's code in memory and declare their conditional premises explicitly.
"""

from __future__ import annotations

from collections.abc import Sequence

from axiom_arbiter.tensor_sandbox import (
    DENY_ALL,
    UNTRUSTED_EXTERNAL,
    NumericalReport,
    SandboxRunner,
)
from axiom_arbiter.tensor_sandbox import (
    run_numerical_verification as _run_script,
)


def run_numerical_verification(
    code: str,
    *,
    conditional_premises: Sequence[str] = (),
    seed: int = 0,
    network_egress: str = DENY_ALL,
    taint_level: str = UNTRUSTED_EXTERNAL,
    sandbox_runner: SandboxRunner | None = None,
    timeout: float = 15.0,
) -> NumericalReport:
    """Run an inline numerical snippet, surfacing every conditional premise it depends on."""
    return _run_script(
        code,
        hypotheses=conditional_premises,
        seed=seed,
        sandbox_runner=sandbox_runner,
        network_egress=network_egress,
        taint_level=taint_level,
        timeout=timeout,
    )


__all__ = ["NumericalReport", "run_numerical_verification"]
