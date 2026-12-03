"""Detect conditional / counterfactual premises that qualify an otherwise-verified claim."""

from __future__ import annotations

import re
from typing import Any

_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("assumption", re.compile(r"\b(?:assum(?:e|es|ed|ing|ption)|suppos(?:e|es|ing)|provided that|conditional(?:ly)? on|"
                              r"under the (?:hypothesis|assumption)|hypothes(?:is|ize))\b", re.I)),
    ("counterfactual", re.compile(r"\b(?:counterfactual|contrary to (?:known|fact)|were it the case|if (?:it were|there were))\b", re.I)),
    ("bound_hypothesis", re.compile(r"(?:ω|omega)[_a-z0-9]*\s*(?:<|≤|<=)\s*\d+\s*/\s*\d+", re.I)),
    ("open_conjecture", re.compile(r"\b(?:conjecture|unproven|open problem|we do not prove)\b", re.I)),
)


def flag_conditional_premises(text: str) -> list[dict[str, Any]]:
    """Return one entry per line carrying a hypothesis that qualifies the result (never silently dropped)."""
    flags: list[dict[str, Any]] = []
    for no, line in enumerate(text.splitlines(), start=1):
        for kind, rx in _PATTERNS:
            m = rx.search(line)
            if m:
                flags.append({"line": no, "kind": kind, "match": m.group(0), "text": line.strip()[:240]})
                break
    return flags
