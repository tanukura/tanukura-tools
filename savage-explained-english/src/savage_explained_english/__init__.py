"""Savage Explained English (SEE) — 80/20 ASD-STE100 + plain human explanation toolkit."""

from __future__ import annotations

from savage_explained_english.engine import (
    SeeAdvice,
    SeeAuditReport,
    SeeFinding,
    SeeSplitMetrics,
    advise_when_to_use,
    audit_path,
    audit_text,
)
from savage_explained_english.glossary import (
    SeeGlossary,
    build_preset_glossary,
    load_glossary,
)
from savage_explained_english.standards import (
    SEE_APPLICABILITY_MATRIX,
    SEE_PROFILES,
    SEE_STANDARDS_REGISTRY,
    get_standard_spec,
)

__version__ = "0.1.0"

__all__ = [
    "SEE_APPLICABILITY_MATRIX",
    "SEE_PROFILES",
    "SEE_STANDARDS_REGISTRY",
    "SeeAdvice",
    "SeeAuditReport",
    "SeeFinding",
    "SeeGlossary",
    "SeeSplitMetrics",
    "__version__",
    "advise_when_to_use",
    "audit_path",
    "audit_text",
    "build_preset_glossary",
    "get_standard_spec",
    "load_glossary",
]
