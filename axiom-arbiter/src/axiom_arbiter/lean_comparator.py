"""`verify_lean_submission` — the Challenge/Solution submission comparator.

A submission is a pair (frozen Challenge, candidate Solution); the comparator itself lives in
`axiom_arbiter.comparator` so both entry points share one implementation.
"""

from __future__ import annotations

from axiom_arbiter.comparator import LeanPairVerdict, verify_lean_pair

verify_lean_submission = verify_lean_pair

__all__ = ["LeanPairVerdict", "verify_lean_submission"]
