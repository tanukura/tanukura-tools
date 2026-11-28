"""Folio Forge: Standards-governed universal document studio & multi-page visual contact-sheet verifier."""

from __future__ import annotations

from folio_forge.code_puppy_plugin import (
    TOOL_NAMES,
    folio_convert,
    folio_create,
    folio_inspect,
    folio_redline_diff,
    folio_render_contact_sheet,
    folio_standards_info,
    folio_validate,
    get_toolset,
    install_into_code_puppy,
)
from folio_forge.engine import (
    DocumentInspectionReport,
    DocumentPageModel,
    RedlineDiffReport,
    convert_document,
    create_document,
    inspect_document,
    paginate_sections,
    redline_diff,
)
from folio_forge.standards import (
    DOCUMENT_STANDARDS_REGISTRY,
    DocumentFinding,
    DocumentStandardSpec,
    DocumentValidationReport,
    detect_document_format,
    get_standard_spec,
    validate_against_standard,
    validate_document_standard,
)
from folio_forge.visual_feedback import render_document_contact_sheet

__version__ = "0.1.0"

__all__ = [
    "DOCUMENT_STANDARDS_REGISTRY",
    "DocumentFinding",
    "DocumentInspectionReport",
    "DocumentPageModel",
    "DocumentStandardSpec",
    "DocumentValidationReport",
    "RedlineDiffReport",
    "TOOL_NAMES",
    "__version__",
    "convert_document",
    "create_document",
    "detect_document_format",
    "folio_convert",
    "folio_create",
    "folio_inspect",
    "folio_redline_diff",
    "folio_render_contact_sheet",
    "folio_standards_info",
    "folio_validate",
    "get_standard_spec",
    "get_toolset",
    "inspect_document",
    "install_into_code_puppy",
    "paginate_sections",
    "redline_diff",
    "render_document_contact_sheet",
    "validate_against_standard",
    "validate_document_standard",
]
