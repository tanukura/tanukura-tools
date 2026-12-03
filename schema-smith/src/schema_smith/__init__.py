"""Schema Smith — Standards-Governed Universal Schema Validation, Any-to-Any Translation,
Cross-Format Drift Diffing, SQLite `EXPLAIN QUERY PLAN` Analyzer, and ER Diagram Visual-Feedback Studio.
"""

from __future__ import annotations

from schema_smith.code_puppy_plugin import (
    get_toolset,
    install_into_code_puppy,
    schema_diff,
    schema_render_diagram,
    schema_sql_query_plan,
    schema_standards_info,
    schema_translate,
    schema_validate,
)
from schema_smith.engine import (
    CanonicalEntity,
    CanonicalField,
    CanonicalSchemaGraph,
    SchemaDiffItem,
    SchemaDiffReport,
    analyze_sql_query_plan,
    compute_schema_digest,
    diff_schemas,
    parse_schema,
    translate_schema,
)
from schema_smith.standards import (
    SCHEMA_STANDARDS_REGISTRY,
    SchemaFinding,
    SchemaStandardSpec,
    SchemaValidationReport,
    detect_schema_format,
    get_standard_spec,
    validate_against_standard,
    validate_schema,
)
from schema_smith.visual_feedback import render_schema_er_diagram

__version__ = "0.1.0"

__all__ = [
    "__version__",
    "CanonicalEntity",
    "CanonicalField",
    "CanonicalSchemaGraph",
    "SCHEMA_STANDARDS_REGISTRY",
    "SchemaDiffItem",
    "SchemaDiffReport",
    "SchemaFinding",
    "SchemaStandardSpec",
    "SchemaValidationReport",
    "analyze_sql_query_plan",
    "compute_schema_digest",
    "detect_schema_format",
    "diff_schemas",
    "get_standard_spec",
    "get_toolset",
    "install_into_code_puppy",
    "parse_schema",
    "render_schema_er_diagram",
    "schema_diff",
    "schema_render_diagram",
    "schema_sql_query_plan",
    "schema_standards_info",
    "schema_translate",
    "schema_validate",
    "translate_schema",
    "validate_against_standard",
    "validate_schema",
]
