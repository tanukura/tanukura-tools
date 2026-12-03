"""Standards Registry & Compliance Validators for Schema Smith.

Governs 8 canonical schema, contract, and tabular specifications by their organizing bodies:
1. `JSON_SCHEMA` — IETF / JSON Schema Draft 2020-12 (`https://json-schema.org/draft/2020-12/schema`)
2. `OPENAPI` — Linux Foundation OpenAPI Initiative (OAI) OpenAPI 3.1.0
3. `PYDANTIC` — Pydantic v2 (`BaseModel`, `Field`, `ConfigDict`) Python 3.12+ AST & runtime contract
4. `SQL_DDL` — ISO/IEC 9075 SQL & SQLite3 DDL + `EXPLAIN QUERY PLAN` index/scan analyzer
5. `PROTOBUF` — CNCF / Google Protocol Buffers `proto3` Language Specification
6. `TYPESCRIPT` — ECMA-262 / TypeScript `interface` & `zod` schema definitions
7. `CSV` — IETF RFC 4180 Comma-Separated Values (`text/csv`)
8. `WIT` — Bytecode Alliance / WebAssembly Component Model Interface Types (`.wit`)
"""

from __future__ import annotations

import ast
import csv
import io
import json
import re
import sqlite3
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field


class SchemaStandardSpec(BaseModel):
    """Formal specification entry for a governed schema or contract format."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    format_id: str = Field(..., description="Canonical format identifier (e.g. JSON_SCHEMA, OPENAPI, SQL_DDL).")
    name: str = Field(..., description="Human-readable format name.")
    organizing_body: str = Field(..., description="Governing standards organization.")
    standard_id: str = Field(..., description="Official standard or specification identifier.")
    spec_url: str = Field(..., description="Canonical specification URL.")
    media_types: tuple[str, ...] = Field(..., description="Registered IANA MIME / media types.")
    file_extensions: tuple[str, ...] = Field(..., description="Standard file extensions.")
    structural_rules: tuple[str, ...] = Field(..., description="Normative validation clauses enforced by Schema Smith.")
    supports_translation_to: tuple[str, ...] = Field(
        default=("JSON_SCHEMA", "OPENAPI", "PYDANTIC", "SQL_DDL", "PROTOBUF", "TYPESCRIPT", "WIT"),
        description="Target formats supported by the universal translator.",
    )

    def to_dict(self) -> dict[str, Any]:
        """Serialize specification to a plain dictionary."""
        return self.model_dump()


class SchemaFinding(BaseModel):
    """A single validation finding tied to a specific clause of the governing standard."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    code: str = Field(..., description="Stable diagnostic code (e.g. JSON_SCHEMA_MISSING_DIALECT).")
    severity: Literal["error", "warning", "info"] = Field(..., description="Diagnostic severity level.")
    clause: str = Field(..., description="Governing standard clause or section reference.")
    path: str = Field(default="$", description="JSONPath, AST location, SQL table, or line reference.")
    message: str = Field(..., description="Actionable diagnostic explanation.")
    remediation: str | None = Field(default=None, description="Recommended fix.")


class SchemaValidationReport(BaseModel):
    """Comprehensive standards compliance report for a validated schema source."""

    model_config = ConfigDict(extra="forbid")

    format_id: str = Field(..., description="Resolved canonical format ID.")
    standard_id: str = Field(..., description="Official specification ID.")
    organizing_body: str = Field(..., description="Governing standards organization.")
    valid: bool = Field(..., description="True when zero error-level findings exist.")
    entity_count: int = Field(default=0, description="Number of entities/tables/models/interfaces discovered.")
    field_count: int = Field(default=0, description="Total number of fields/columns discovered across all entities.")
    entities: list[str] = Field(default_factory=list, description="Names of discovered entities.")
    findings: list[SchemaFinding] = Field(default_factory=list, description="Ordered validation findings.")
    metadata: dict[str, Any] = Field(default_factory=dict, description="Format-specific inspection metadata.")


SCHEMA_STANDARDS_REGISTRY: dict[str, SchemaStandardSpec] = {
    "JSON_SCHEMA": SchemaStandardSpec(
        format_id="JSON_SCHEMA",
        name="JSON Schema Draft 2020-12",
        organizing_body="IETF / JSON Schema Organization",
        standard_id="draft-bhutton-json-schema-01 (Draft 2020-12)",
        spec_url="https://json-schema.org/draft/2020-12/schema",
        media_types=("application/schema+json", "application/json"),
        file_extensions=(".schema.json", ".json"),
        structural_rules=(
            "Clause 8.1.1: Root object SHOULD declare `$schema` pointing to Draft 2020-12 (`https://json-schema.org/draft/2020-12/schema`).",
            "Clause 6.1.1: `type` keyword MUST be a valid JSON Schema primitive (`object`, `array`, `string`, `integer`, `number`, `boolean`, `null`) or non-empty list thereof.",
            "Clause 10.3.1.2: `properties` MUST be an object mapping property names to valid sub-schema objects.",  # bento-guard: allow  (JSON-Schema clause number, not an IP)
            "Clause 6.5.3: `required` MUST be an array of unique strings, and every required key SHOULD exist in `properties`.",
            "Clause 8.2.4: Reusable definitions MUST use `$defs` (Draft 2020-12) rather than legacy `definitions` (Draft-07).",
            "Clause 10.3.2.3: Object schemas SHOULD explicitly declare `additionalProperties` (e.g. `false`) for strict contract hygiene.",  # bento-guard: allow  (JSON-Schema clause number, not an IP)
        ),
    ),
    "OPENAPI": SchemaStandardSpec(
        format_id="OPENAPI",
        name="OpenAPI Specification 3.1.0",
        organizing_body="Linux Foundation / OpenAPI Initiative (OAI)",
        standard_id="OAI OpenAPI 3.1.0",
        spec_url="https://spec.openapis.org/oas/v3.1.0",
        media_types=("application/vnd.oai.openapi+json;version=3.1", "application/json"),
        file_extensions=(".openapi.json", ".oas.json"),
        structural_rules=(
            "Section 4.7.1: Root document MUST contain `openapi` semantic version string matching `3.1.x`.",
            "Section 4.7.2: `info` object MUST be present and declare non-empty `title` and `version`.",
            "Section 4.7.1: Root document MUST contain at least one of `paths`, `components`, or `webhooks`.",
            "Section 4.7.10: Every HTTP operation under `paths` SHOULD define a unique `operationId` and a `responses` map with valid HTTP status codes.",
            "Section 4.7.7: `components.schemas` entries MUST be valid JSON Schema Draft 2020-12 dialect objects.",
        ),
    ),
    "PYDANTIC": SchemaStandardSpec(
        format_id="PYDANTIC",
        name="Pydantic v2 BaseModel Contract",
        organizing_body="Pydantic / Python Packaging Authority Typing Council (PEP 484 / PEP 681)",
        standard_id="Pydantic v2.9+ / Python 3.12 AST Contract",
        spec_url="https://docs.pydantic.dev/latest/concepts/models/",
        media_types=("text/x-python",),
        file_extensions=(".py",),
        structural_rules=(
            "Pydantic v2 Model Rule: Source MUST parse as valid Python 3.12 AST and define at least one `BaseModel` subclass.",
            "Pydantic v2 Typing Rule: Every model attribute MUST use explicit type annotations (`AnnAssign`) rather than untyped assignment.",
            "Pydantic v2 Config Rule: Models SHOULD use `model_config = ConfigDict(...)` instead of deprecated Pydantic v1 `class Config:`.",
            "Pydantic v2 Field Rule: Mutable defaults (`list`, `dict`, `set`) MUST use `Field(default_factory=...)` rather than literal mutable defaults.",
            "Pydantic v2 Validators Rule: Validators MUST use `@field_validator` / `@model_validator` instead of deprecated v1 `@validator` / `@root_validator`.",
        ),
    ),
    "SQL_DDL": SchemaStandardSpec(
        format_id="SQL_DDL",
        name="ISO/IEC 9075 SQL & SQLite3 DDL",
        organizing_body="ISO/IEC JTC 1/SC 32 & SQLite Consortium",
        standard_id="ISO/IEC 9075:2023 (SQL) / SQLite 3.45+ STRICT DDL",
        spec_url="https://www.sqlite.org/lang_createtable.html",
        media_types=("application/sql", "text/x-sql"),
        file_extensions=(".sql", ".ddl"),
        structural_rules=(
            "ISO/IEC 9075-2 Clause 11.3: DDL MUST contain at least one syntactically valid `CREATE TABLE` statement executable in SQLite3.",
            "Entity Integrity Rule: Every table MUST declare an explicit `PRIMARY KEY` column or composite table `PRIMARY KEY (...)`.",
            "Referential Integrity Rule: Every `REFERENCES target_table(target_col)` foreign key MUST reference an existing table and column.",
            "Index Performance Rule: Foreign key columns and query filter columns SHOULD be covered by `CREATE INDEX` to prevent full-table scans (`SCAN` in `EXPLAIN QUERY PLAN`).",
            "Type Affinity Rule: Columns SHOULD declare explicit standard affinities (`INTEGER`, `TEXT`, `REAL`, `BLOB`, `NUMERIC`, `BOOLEAN`, `TIMESTAMP`).",
        ),
    ),
    "PROTOBUF": SchemaStandardSpec(
        format_id="PROTOBUF",
        name="Protocol Buffers v3 (proto3)",
        organizing_body="CNCF / Google Protocol Buffers Project",
        standard_id="Protocol Buffers Version 3 Language Specification",
        spec_url="https://protobuf.dev/programming-guides/proto3/",
        media_types=("application/x-protobuf", "text/x-protobuf"),
        file_extensions=(".proto",),
        structural_rules=(
            "Proto3 Syntax Rule: First non-comment line MUST declare `syntax = \"proto3\";`.",
            "Proto3 Message Rule: Document MUST define at least one `message` block with valid field declarations.",
            "Field Number Uniqueness Rule: Every field within a `message` MUST have a unique positive integer tag (`>= 1` and `<= 536870911`).",
            "Reserved Range Rule: Field numbers `19000` through `19999` (`FieldDescriptor::kFirstReservedNumber..kLastReservedNumber`) are reserved for the Protocol Buffers implementation and MUST NOT be used.",
            "Wire Efficiency Rule: Frequently populated fields SHOULD use tags `1..15` (1-byte tag encoding).",
        ),
    ),
    "TYPESCRIPT": SchemaStandardSpec(
        format_id="TYPESCRIPT",
        name="TypeScript Interface & Zod Schema",
        organizing_body="ECMA International (ECMA-262) / Microsoft TypeScript & Zod",
        standard_id="ECMA-262 / TypeScript 5.x + Zod 3.x Contract",
        spec_url="https://www.typescriptlang.org/docs/handbook/2/objects.html",
        media_types=("application/typescript", "text/typescript"),
        file_extensions=(".ts", ".d.ts"),
        structural_rules=(
            "TS Interface Rule: Source MUST define at least one `interface Name { ... }`, `type Name = { ... }`, or `z.object({ ... })` schema.",
            "Property Type Rule: Every property MUST have an explicit TypeScript type annotation or Zod validator expression.",
            "No Implicit Any Rule: Properties SHOULD NOT use untyped `any` in strict data contracts (`unknown` or explicit union types preferred).",
            "Duplicate Key Rule: Each interface or `z.object` block MUST contain unique property names.",
        ),
    ),
    "CSV": SchemaStandardSpec(
        format_id="CSV",
        name="IETF RFC 4180 Comma-Separated Values",
        organizing_body="Internet Engineering Task Force (IETF)",
        standard_id="IETF RFC 4180",
        spec_url="https://www.rfc-editor.org/rfc/rfc4180",
        media_types=("text/csv",),
        file_extensions=(".csv",),
        structural_rules=(
            "RFC 4180 Section 2.3: Header line MUST contain non-empty, unique column names matching the record field count.",
            "RFC 4180 Section 2.4: Each record row MUST contain the exact same number of comma-separated fields as the header row.",
            "Column Type Consistency Rule: Data rows SHOULD maintain consistent inferred scalar types (`integer`, `number`, `boolean`, `string`) per column.",
        ),
    ),
    "WIT": SchemaStandardSpec(
        format_id="WIT",
        name="WebAssembly Interface Types (WIT)",
        organizing_body="Bytecode Alliance / WebAssembly Component Model",
        standard_id="WebAssembly Component Model WIT Specification",
        spec_url="https://component-model.bytecodealliance.org/design/wit.html",
        media_types=("text/x-wit", "application/wasm-wit"),
        file_extensions=(".wit",),
        structural_rules=(
            "WIT Identifier Rule: Identifiers for packages, interfaces, types, and record fields MUST use lowercase kebab-case (`[a-z][a-z0-9-]*(?:-[a-z0-9]+)*`).",
            "WIT Definition Rule: Document MUST define at least one `interface`, `world`, `record`, `variant`, `enum`, or `flags` block with balanced braces.",
            "WIT Record Field Uniqueness Rule: Each `record` MUST declare unique field names with valid WIT primitive or composite types (`bool`, `s8..s64`, `u8..u64`, `f32`, `f64`, `char`, `string`, `list<T>`, `option<T>`, `result<T, E>`, `tuple<...>`).",
        ),
    ),
}

_FORMAT_ALIASES: dict[str, str] = {
    "JSON_SCHEMA": "JSON_SCHEMA",
    "JSONSCHEMA": "JSON_SCHEMA",
    "JSON-SCHEMA": "JSON_SCHEMA",
    "SCHEMA.JSON": "JSON_SCHEMA",
    "JSON": "JSON_SCHEMA",
    "OPENAPI": "OPENAPI",
    "OAS": "OPENAPI",
    "OPENAPI3": "OPENAPI",
    "OPENAPI_3_1": "OPENAPI",
    "SWAGGER": "OPENAPI",
    "PYDANTIC": "PYDANTIC",
    "PYTHON": "PYDANTIC",
    "PY": "PYDANTIC",
    "BASEMODEL": "PYDANTIC",
    "SQL_DDL": "SQL_DDL",
    "SQL": "SQL_DDL",
    "DDL": "SQL_DDL",
    "SQLITE": "SQL_DDL",
    "PROTOBUF": "PROTOBUF",
    "PROTO": "PROTOBUF",
    "PROTO3": "PROTOBUF",
    "TYPESCRIPT": "TYPESCRIPT",
    "TS": "TYPESCRIPT",
    "ZOD": "TYPESCRIPT",
    "CSV": "CSV",
    "RFC4180": "CSV",
    "WIT": "WIT",
    "WASM_WIT": "WIT",
    "COMPONENT_MODEL": "WIT",
}

_VALID_JSON_SCHEMA_TYPES = {"object", "array", "string", "integer", "number", "boolean", "null"}


def get_standard_spec(format_id: str) -> SchemaStandardSpec | None:
    """Resolve a format ID, alias, or file extension to its `SchemaStandardSpec`."""
    cleaned = format_id.strip().upper().lstrip(".")
    canonical = _FORMAT_ALIASES.get(cleaned)
    if canonical:
        return SCHEMA_STANDARDS_REGISTRY[canonical]
    return SCHEMA_STANDARDS_REGISTRY.get(cleaned)


def load_schema_source(source: str | Path) -> tuple[str, str | None]:
    """Load schema content from a file path if it exists on disk, or treat `source` as raw schema text."""
    if isinstance(source, Path):
        return source.read_text(encoding="utf-8"), str(source)
    s = str(source)
    if "\n" not in s and len(s) <= 260:
        try:
            p = Path(s)
            if p.exists() and p.is_file():
                return p.read_text(encoding="utf-8"), str(p)
        except OSError:
            pass
    return s, None


def detect_schema_format(source: str | Path, format_id: str | None = None) -> str:
    """Auto-detect or normalize the canonical schema format ID (`JSON_SCHEMA`, `OPENAPI`, `PYDANTIC`, `SQL_DDL`, `PROTOBUF`, `TYPESCRIPT`, `CSV`, `WIT`)."""
    if format_id:
        spec = get_standard_spec(format_id)
        if spec is not None:
            return spec.format_id
        raise ValueError(
            f"Unknown schema format '{format_id}'. Supported formats: {sorted(SCHEMA_STANDARDS_REGISTRY.keys())}"
        )

    raw_text, path_str = load_schema_source(source)
    if path_str:
        lower_path = path_str.lower()
        if lower_path.endswith((".openapi.json", ".oas.json")):
            return "OPENAPI"
        if lower_path.endswith(".schema.json"):
            return "JSON_SCHEMA"
        if lower_path.endswith(".py"):
            return "PYDANTIC"
        if lower_path.endswith((".sql", ".ddl")):
            return "SQL_DDL"
        if lower_path.endswith(".proto"):
            return "PROTOBUF"
        if lower_path.endswith(".ts"):
            return "TYPESCRIPT"
        if lower_path.endswith(".csv"):
            return "CSV"
        if lower_path.endswith(".wit"):
            return "WIT"

    stripped = raw_text.strip()
    if stripped.startswith("{"):
        try:
            obj = json.loads(stripped)
            if isinstance(obj, dict):
                if "openapi" in obj or "swagger" in obj or ("paths" in obj and "info" in obj):
                    return "OPENAPI"
                return "JSON_SCHEMA"
        except json.JSONDecodeError:
            return "JSON_SCHEMA"

    if (
        re.search(r"^\s*package\s+[a-z0-9-]+:[a-z0-9-]+", stripped, flags=re.MULTILINE)
        or re.search(r"\b(?:interface|world|record|variant|flags)\s+[a-zA-Z0-9_-]+\s*\{", stripped)
    ) and not re.search(r"\b(?:export\s+)?interface\s+[A-Za-z_][A-Za-z0-9_]*\s*\{[^}]*;", stripped, flags=re.DOTALL):
        # Differentiate WIT interface/record from TypeScript interface (TS uses ';' or 'export interface' or PascalCase with TS types)
        has_wit_markers = (
            re.search(r"\bpackage\s+[a-z0-9-]+:[a-z0-9-]+", stripped)
            or re.search(r"\b(?:record|variant|flags|world)\s+[a-zA-Z0-9_-]+\s*\{", stripped)
            or (
                re.search(r"^\s*interface\s+[a-z][a-z0-9-]*\s*\{", stripped, flags=re.MULTILINE)
                and "export " not in stripped
            )
        )
        if has_wit_markers:
            return "WIT"

    if re.search(r'\bsyntax\s*=\s*["\']proto[23]["\']\s*;', stripped) or re.search(
        r"\bmessage\s+[A-Za-z_][A-Za-z0-9_]*\s*\{", stripped
    ):
        return "PROTOBUF"

    if re.search(r"\bCREATE\s+(?:TEMP(?:ORARY)?\s+)?TABLE\b", stripped, flags=re.IGNORECASE):
        return "SQL_DDL"

    if (
        re.search(r"\b(?:export\s+)?interface\s+[A-Za-z_][A-Za-z0-9_]*\s*\{", stripped)
        or re.search(r"\bz\.object\s*\(\s*\{", stripped)
        or re.search(r"\bexport\s+type\s+[A-Za-z_][A-Za-z0-9_]*\s*=\s*\{", stripped)
    ):
        return "TYPESCRIPT"

    if (
        re.search(r"\bclass\s+[A-Za-z_][A-Za-z0-9_]*\s*\([^)]*BaseModel[^)]*\)\s*:", stripped)
        or "from pydantic import" in stripped
        or "import pydantic" in stripped
    ):
        return "PYDANTIC"

    # Check if valid CSV with comma-separated header and rows
    lines = [ln for ln in stripped.splitlines() if ln.strip()]
    if lines and "," in lines[0] and not stripped.startswith(("{", "class ", "def ", "import ")):
        return "CSV"

    # Secondary Python AST fallback
    try:
        tree = ast.parse(stripped)
        if any(isinstance(node, ast.ClassDef) for node in tree.body):
            return "PYDANTIC"
    except SyntaxError:
        pass

    raise ValueError(
        "Could not auto-detect schema format from input. Specify `format_id` explicitly "
        f"({', '.join(SCHEMA_STANDARDS_REGISTRY.keys())})."
    )


# ---------------------------------------------------------------------------
# Format-Specific Standards Validators
# ---------------------------------------------------------------------------


def _validate_json_schema_object(
    schema_obj: dict[str, Any],
    findings: list[SchemaFinding],
    path: str = "$",
    *,
    is_root: bool = True,
) -> tuple[int, int, list[str]]:
    """Validate a JSON Schema Draft 2020-12 object recursively."""
    entity_names: list[str] = []
    field_count = 0

    if is_root:
        dialect = schema_obj.get("$schema")
        if not dialect:
            findings.append(
                SchemaFinding(
                    code="JSON_SCHEMA_MISSING_DIALECT",
                    severity="warning",
                    clause="Draft 2020-12 Clause 8.1.1",
                    path=f"{path}.$schema",
                    message="Root JSON Schema should declare `$schema: \"https://json-schema.org/draft/2020-12/schema\"`.",
                    remediation='Add `"$schema": "https://json-schema.org/draft/2020-12/schema"` to root object.',
                )
            )
        elif "2020-12" not in str(dialect):
            findings.append(
                SchemaFinding(
                    code="JSON_SCHEMA_LEGACY_DIALECT",
                    severity="warning",
                    clause="Draft 2020-12 Clause 8.1.1",
                    path=f"{path}.$schema",
                    message=f"Schema declares legacy dialect '{dialect}' instead of Draft 2020-12.",
                    remediation='Upgrade `$schema` to `"https://json-schema.org/draft/2020-12/schema"`.',
                )
            )

        if "definitions" in schema_obj and "$defs" not in schema_obj:
            findings.append(
                SchemaFinding(
                    code="JSON_SCHEMA_LEGACY_DEFINITIONS",
                    severity="warning",
                    clause="Draft 2020-12 Clause 8.2.4",
                    path=f"{path}.definitions",
                    message="Legacy Draft-07 `definitions` keyword used; Draft 2020-12 standardizes `$defs`.",
                    remediation="Rename `definitions` to `$defs`.",
                )
            )

    schema_type = schema_obj.get("type")
    if schema_type is not None:
        if isinstance(schema_type, str):
            if schema_type not in _VALID_JSON_SCHEMA_TYPES:
                findings.append(
                    SchemaFinding(
                        code="JSON_SCHEMA_INVALID_TYPE",
                        severity="error",
                        clause="Draft 2020-12 Clause 6.1.1",
                        path=f"{path}.type",
                        message=f"Invalid JSON Schema `type` '{schema_type}'. Allowed: {sorted(_VALID_JSON_SCHEMA_TYPES)}.",
                        remediation="Use a standard JSON Schema primitive type.",
                    )
                )
        elif isinstance(schema_type, list):
            if not schema_type or any(t not in _VALID_JSON_SCHEMA_TYPES for t in schema_type):
                findings.append(
                    SchemaFinding(
                        code="JSON_SCHEMA_INVALID_TYPE_LIST",
                        severity="error",
                        clause="Draft 2020-12 Clause 6.1.1",
                        path=f"{path}.type",
                        message=f"Invalid JSON Schema union `type` list: {schema_type!r}.",
                        remediation="Ensure all items in `type` are valid JSON Schema primitive types.",
                    )
                )
        else:
            findings.append(
                SchemaFinding(
                    code="JSON_SCHEMA_INVALID_TYPE",
                    severity="error",
                    clause="Draft 2020-12 Clause 6.1.1",
                    path=f"{path}.type",
                    message="`type` must be a string or non-empty list of strings.",
                )
            )

    props = schema_obj.get("properties")
    if props is not None:
        if not isinstance(props, dict):
            findings.append(
                SchemaFinding(
                    code="JSON_SCHEMA_INVALID_PROPERTIES",
                    severity="error",
                    clause="Draft 2020-12 Clause 10.3.1.2",  # bento-guard: allow  (JSON-Schema clause number, not an IP)
                    path=f"{path}.properties",
                    message="`properties` MUST be a JSON object mapping field names to schema objects.",
                )
            )
        else:
            title = str(schema_obj.get("title") or (path.split(".")[-1] if path != "$" else "RootSchema"))
            entity_names.append(title)
            field_count += len(props)
            if "additionalProperties" not in schema_obj:
                findings.append(
                    SchemaFinding(
                        code="JSON_SCHEMA_MISSING_ADDITIONAL_PROPERTIES",
                        severity="info",
                        clause="Draft 2020-12 Clause 10.3.2.3",  # bento-guard: allow  (JSON-Schema clause number, not an IP)
                        path=f"{path}.additionalProperties",
                        message=f"Object schema '{title}' does not explicitly specify `additionalProperties`.",
                        remediation="Set `\"additionalProperties\": false` to disallow unexpected fields.",
                    )
                )
            for prop_name, prop_schema in props.items():
                if not isinstance(prop_schema, dict):
                    findings.append(
                        SchemaFinding(
                            code="JSON_SCHEMA_INVALID_PROPERTY_SCHEMA",
                            severity="error",
                            clause="Draft 2020-12 Clause 10.3.1.2",  # bento-guard: allow  (JSON-Schema clause number, not an IP)
                            path=f"{path}.properties.{prop_name}",
                            message=f"Property '{prop_name}' schema must be a JSON object.",
                        )
                    )
                else:
                    _validate_json_schema_object(
                        prop_schema, findings, path=f"{path}.properties.{prop_name}", is_root=False
                    )

    req = schema_obj.get("required")
    if req is not None:
        if not isinstance(req, list) or not all(isinstance(x, str) for x in req):
            findings.append(
                SchemaFinding(
                    code="JSON_SCHEMA_INVALID_REQUIRED",
                    severity="error",
                    clause="Draft 2020-12 Clause 6.5.3",
                    path=f"{path}.required",
                    message="`required` MUST be an array of strings.",
                )
            )
        else:
            if len(set(req)) != len(req):
                findings.append(
                    SchemaFinding(
                        code="JSON_SCHEMA_DUPLICATE_REQUIRED",
                        severity="error",
                        clause="Draft 2020-12 Clause 6.5.3",
                        path=f"{path}.required",
                        message="`required` array contains duplicate field names.",
                    )
                )
            if isinstance(props, dict):
                missing_from_props = [r for r in req if r not in props]
                if missing_from_props:
                    findings.append(
                        SchemaFinding(
                            code="JSON_SCHEMA_REQUIRED_UNDECLARED_PROPERTY",
                            severity="warning",
                            clause="Draft 2020-12 Clause 6.5.3",
                            path=f"{path}.required",
                            message=f"`required` lists fields not declared in `properties`: {missing_from_props}.",
                            remediation="Declare all required fields inside `properties`.",
                        )
                    )

    defs = schema_obj.get("$defs") or schema_obj.get("definitions")
    if defs is not None:
        if not isinstance(defs, dict):
            findings.append(
                SchemaFinding(
                    code="JSON_SCHEMA_INVALID_DEFS",
                    severity="error",
                    clause="Draft 2020-12 Clause 8.2.4",
                    path=f"{path}.$defs",
                    message="`$defs` MUST be an object mapping definition names to valid sub-schemas.",
                )
            )
        else:
            for def_name, def_schema in defs.items():
                if isinstance(def_schema, dict):
                    sub_obj = dict(def_schema)
                    sub_obj.setdefault("title", def_name)
                    _, sub_fields, sub_entities = _validate_json_schema_object(
                        sub_obj, findings, path=f"{path}.$defs.{def_name}", is_root=False
                    )
                    field_count += sub_fields
                    for e in sub_entities:
                        if e not in entity_names:
                            entity_names.append(e)

    return len(entity_names), field_count, entity_names


def _validate_json_schema(raw_text: str) -> SchemaValidationReport:
    spec = SCHEMA_STANDARDS_REGISTRY["JSON_SCHEMA"]
    findings: list[SchemaFinding] = []
    try:
        data = json.loads(raw_text)
    except json.JSONDecodeError as exc:
        findings.append(
            SchemaFinding(
                code="JSON_SCHEMA_PARSE_ERROR",
                severity="error",
                clause="RFC 8259 / Draft 2020-12",
                path="$",
                message=f"Invalid JSON syntax: {exc}",
            )
        )
        return SchemaValidationReport(
            format_id=spec.format_id,
            standard_id=spec.standard_id,
            organizing_body=spec.organizing_body,
            valid=False,
            findings=findings,
        )

    if not isinstance(data, dict):
        findings.append(
            SchemaFinding(
                code="JSON_SCHEMA_ROOT_NOT_OBJECT",
                severity="error",
                clause="Draft 2020-12 Clause 4.3",
                path="$",
                message="Root JSON Schema must be a JSON object.",
            )
        )
        return SchemaValidationReport(
            format_id=spec.format_id,
            standard_id=spec.standard_id,
            organizing_body=spec.organizing_body,
            valid=False,
            findings=findings,
        )

    entity_count, field_count, entities = _validate_json_schema_object(data, findings, "$", is_root=True)
    has_errors = any(f.severity == "error" for f in findings)
    return SchemaValidationReport(
        format_id=spec.format_id,
        standard_id=spec.standard_id,
        organizing_body=spec.organizing_body,
        valid=not has_errors,
        entity_count=entity_count,
        field_count=field_count,
        entities=entities,
        findings=findings,
        metadata={"$schema": data.get("$schema"), "title": data.get("title")},
    )


def _validate_openapi(raw_text: str) -> SchemaValidationReport:
    spec = SCHEMA_STANDARDS_REGISTRY["OPENAPI"]
    findings: list[SchemaFinding] = []
    try:
        data = json.loads(raw_text)
    except json.JSONDecodeError as exc:
        findings.append(
            SchemaFinding(
                code="OPENAPI_PARSE_ERROR",
                severity="error",
                clause="OAI OpenAPI 3.1.0 Section 4.1",
                path="$",
                message=f"Invalid OpenAPI JSON syntax: {exc}",
            )
        )
        return SchemaValidationReport(
            format_id=spec.format_id,
            standard_id=spec.standard_id,
            organizing_body=spec.organizing_body,
            valid=False,
            findings=findings,
        )

    if not isinstance(data, dict):
        findings.append(
            SchemaFinding(
                code="OPENAPI_ROOT_NOT_OBJECT",
                severity="error",
                clause="OAI OpenAPI 3.1.0 Section 4.7.1",
                path="$",
                message="OpenAPI root document MUST be a JSON object.",
            )
        )
        return SchemaValidationReport(
            format_id=spec.format_id,
            standard_id=spec.standard_id,
            organizing_body=spec.organizing_body,
            valid=False,
            findings=findings,
        )

    oas_version = str(data.get("openapi") or "")
    if not oas_version:
        findings.append(
            SchemaFinding(
                code="OPENAPI_MISSING_VERSION",
                severity="error",
                clause="OAI OpenAPI 3.1.0 Section 4.7.1",
                path="$.openapi",
                message="Missing required `openapi` version field (expected `3.1.0`).",
                remediation='Add `"openapi": "3.1.0"` to the root object.',
            )
        )
    elif not oas_version.startswith("3.1."):
        findings.append(
            SchemaFinding(
                code="OPENAPI_VERSION_NOT_3_1",
                severity="warning" if oas_version.startswith("3.0.") else "error",
                clause="OAI OpenAPI 3.1.0 Section 4.7.1",
                path="$.openapi",
                message=f"OpenAPI version is '{oas_version}'; OAI OpenAPI 3.1.x is required for full JSON Schema 2020-12 compatibility.",
                remediation='Set `"openapi": "3.1.0"`.',
            )
        )

    info = data.get("info")
    if not isinstance(info, dict):
        findings.append(
            SchemaFinding(
                code="OPENAPI_MISSING_INFO",
                severity="error",
                clause="OAI OpenAPI 3.1.0 Section 4.7.2",
                path="$.info",
                message="OpenAPI document MUST include an `info` object with `title` and `version`.",
            )
        )
    else:
        if not info.get("title") or not isinstance(info.get("title"), str):
            findings.append(
                SchemaFinding(
                    code="OPENAPI_MISSING_INFO_TITLE",
                    severity="error",
                    clause="OAI OpenAPI 3.1.0 Section 4.7.2",
                    path="$.info.title",
                    message="`info.title` MUST be a non-empty string.",
                )
            )
        if not info.get("version") or not isinstance(info.get("version"), str):
            findings.append(
                SchemaFinding(
                    code="OPENAPI_MISSING_INFO_VERSION",
                    severity="error",
                    clause="OAI OpenAPI 3.1.0 Section 4.7.2",
                    path="$.info.version",
                    message="`info.version` MUST be a non-empty string.",
                )
            )

    paths = data.get("paths")
    components = data.get("components")
    webhooks = data.get("webhooks")
    if paths is None and components is None and webhooks is None:
        findings.append(
            SchemaFinding(
                code="OPENAPI_EMPTY_DOCUMENT",
                severity="error",
                clause="OAI OpenAPI 3.1.0 Section 4.7.1",
                path="$",
                message="OpenAPI 3.1 document MUST contain at least one of `paths`, `components`, or `webhooks`.",
            )
        )

    operation_ids: set[str] = set()
    http_methods = {"get", "put", "post", "delete", "options", "head", "patch", "trace"}
    operation_count = 0
    if isinstance(paths, dict):
        for route, path_item in paths.items():
            if not str(route).startswith("/"):
                findings.append(
                    SchemaFinding(
                        code="OPENAPI_INVALID_PATH_KEY",
                        severity="error",
                        clause="OAI OpenAPI 3.1.0 Section 4.7.8",
                        path=f"$.paths[{route!r}]",
                        message=f"Path key '{route}' MUST begin with a forward slash `/`.",
                    )
                )
            if not isinstance(path_item, dict):
                continue
            for method, op in path_item.items():
                if method.lower() not in http_methods or not isinstance(op, dict):
                    continue
                operation_count += 1
                op_path = f"$.paths[{route!r}].{method}"
                op_id = op.get("operationId")
                if not op_id:
                    findings.append(
                        SchemaFinding(
                            code="OPENAPI_MISSING_OPERATION_ID",
                            severity="warning",
                            clause="OAI OpenAPI 3.1.0 Section 4.7.10",
                            path=f"{op_path}.operationId",
                            message=f"Operation `{method.upper()} {route}` is missing `operationId`.",
                            remediation="Define a unique `operationId` for deterministic client SDK generation.",
                        )
                    )
                elif op_id in operation_ids:
                    findings.append(
                        SchemaFinding(
                            code="OPENAPI_DUPLICATE_OPERATION_ID",
                            severity="error",
                            clause="OAI OpenAPI 3.1.0 Section 4.7.10",
                            path=f"{op_path}.operationId",
                            message=f"Duplicate `operationId` '{op_id}' violates OpenAPI uniqueness requirements.",
                        )
                    )
                else:
                    operation_ids.add(str(op_id))

                responses = op.get("responses")
                if not isinstance(responses, dict) or not responses:
                    findings.append(
                        SchemaFinding(
                            code="OPENAPI_MISSING_RESPONSES",
                            severity="error",
                            clause="OAI OpenAPI 3.1.0 Section 4.7.10",
                            path=f"{op_path}.responses",
                            message=f"Operation `{method.upper()} {route}` MUST define a non-empty `responses` object.",
                        )
                    )
                else:
                    for status_code in responses:
                        code_str = str(status_code)
                        if code_str != "default" and not re.match(r"^[1-5](?:\d\d|XX)$", code_str):
                            findings.append(
                                SchemaFinding(
                                    code="OPENAPI_INVALID_STATUS_CODE",
                                    severity="error",
                                    clause="OAI OpenAPI 3.1.0 Section 4.7.14",
                                    path=f"{op_path}.responses[{code_str!r}]",
                                    message=f"Invalid HTTP status code '{code_str}' in `responses`.",
                                )
                            )

    entities: list[str] = []
    field_count = 0
    if isinstance(components, dict):
        schemas = components.get("schemas")
        if isinstance(schemas, dict):
            for schema_name, schema_obj in schemas.items():
                if not isinstance(schema_obj, dict):
                    findings.append(
                        SchemaFinding(
                            code="OPENAPI_INVALID_COMPONENT_SCHEMA",
                            severity="error",
                            clause="OAI OpenAPI 3.1.0 Section 4.7.7",
                            path=f"$.components.schemas.{schema_name}",
                            message=f"Component schema '{schema_name}' must be a JSON object.",
                        )
                    )
                    continue
                named_obj = dict(schema_obj)
                named_obj.setdefault("title", schema_name)
                _, sub_fields, sub_entities = _validate_json_schema_object(
                    named_obj,
                    findings,
                    path=f"$.components.schemas.{schema_name}",
                    is_root=False,
                )
                field_count += sub_fields
                for e in sub_entities:
                    if e not in entities:
                        entities.append(e)

    has_errors = any(f.severity == "error" for f in findings)
    return SchemaValidationReport(
        format_id=spec.format_id,
        standard_id=spec.standard_id,
        organizing_body=spec.organizing_body,
        valid=not has_errors,
        entity_count=len(entities),
        field_count=field_count,
        entities=entities,
        findings=findings,
        metadata={
            "openapi": oas_version,
            "title": info.get("title") if isinstance(info, dict) else None,
            "operation_count": operation_count,
        },
    )


def _validate_pydantic(raw_text: str) -> SchemaValidationReport:
    spec = SCHEMA_STANDARDS_REGISTRY["PYDANTIC"]
    findings: list[SchemaFinding] = []
    try:
        tree = ast.parse(raw_text)
    except SyntaxError as exc:
        findings.append(
            SchemaFinding(
                code="PYDANTIC_SYNTAX_ERROR",
                severity="error",
                clause="Python 3.12 AST Grammar",
                path=f"line:{exc.lineno or 1}",
                message=f"Python syntax error: {exc.msg} (line {exc.lineno}).",
            )
        )
        return SchemaValidationReport(
            format_id=spec.format_id,
            standard_id=spec.standard_id,
            organizing_body=spec.organizing_body,
            valid=False,
            findings=findings,
        )

    model_classes: list[ast.ClassDef] = []
    known_model_names: set[str] = {"BaseModel", "SQLModel"}
    for node in tree.body:
        if isinstance(node, ast.ClassDef):
            base_names = {ast.unparse(b).split(".")[-1] for b in node.bases}
            if base_names & known_model_names:
                model_classes.append(node)
                known_model_names.add(node.name)

    if not model_classes:
        findings.append(
            SchemaFinding(
                code="PYDANTIC_NO_BASEMODEL_FOUND",
                severity="error",
                clause="Pydantic v2 Model Rule",
                path="$",
                message="No `BaseModel` subclass definitions found in Python source.",
                remediation="Define at least one class inheriting from `pydantic.BaseModel`.",
            )
        )
        return SchemaValidationReport(
            format_id=spec.format_id,
            standard_id=spec.standard_id,
            organizing_body=spec.organizing_body,
            valid=False,
            findings=findings,
        )

    entities: list[str] = []
    total_fields = 0

    for cls in model_classes:
        entities.append(cls.name)
        seen_fields: set[str] = set()
        for stmt in cls.body:
            if isinstance(stmt, ast.ClassDef) and stmt.name == "Config":
                findings.append(
                    SchemaFinding(
                        code="PYDANTIC_V1_CLASS_CONFIG",
                        severity="warning",
                        clause="Pydantic v2 Config Rule",
                        path=f"{cls.name}.Config",
                        message=f"Model '{cls.name}' uses deprecated Pydantic v1 `class Config:`.",
                        remediation="Use `model_config = ConfigDict(...)` in Pydantic v2.",
                    )
                )
            elif isinstance(stmt, ast.Assign):
                for target in stmt.targets:
                    if isinstance(target, ast.Name) and target.id != "model_config" and not target.id.startswith("_"):
                        findings.append(
                            SchemaFinding(
                                code="PYDANTIC_UNTYPED_FIELD",
                                severity="error",
                                clause="Pydantic v2 Typing Rule",
                                path=f"{cls.name}.{target.id}",
                                message=f"Attribute '{cls.name}.{target.id}' lacks a PEP 484 type annotation.",
                                remediation=f"Add an explicit type annotation, e.g. `{target.id}: str = ...`.",
                            )
                        )
            elif isinstance(stmt, ast.AnnAssign) and isinstance(stmt.target, ast.Name):
                fname = stmt.target.id
                if fname == "model_config" or fname.startswith("_"):
                    continue
                if fname in seen_fields:
                    findings.append(
                        SchemaFinding(
                            code="PYDANTIC_DUPLICATE_FIELD",
                            severity="error",
                            clause="Pydantic v2 Field Rule",
                            path=f"{cls.name}.{fname}",
                            message=f"Duplicate field '{fname}' declared in model '{cls.name}'.",
                        )
                    )
                seen_fields.add(fname)
                total_fields += 1

                ann_str = ast.unparse(stmt.annotation)
                if re.search(r"\bAny\b", ann_str):
                    findings.append(
                        SchemaFinding(
                            code="PYDANTIC_WEAK_ANY_ANNOTATION",
                            severity="warning",
                            clause="Pydantic v2 Typing Rule",
                            path=f"{cls.name}.{fname}",
                            message=f"Field '{cls.name}.{fname}' uses unconstrained `Any` type annotation.",
                            remediation="Replace `Any` with a specific scalar, union, or nested `BaseModel` type.",
                        )
                    )
                if isinstance(stmt.value, (ast.List, ast.Dict, ast.Set)):
                    findings.append(
                        SchemaFinding(
                            code="PYDANTIC_MUTABLE_DEFAULT",
                            severity="warning",
                            clause="Pydantic v2 Field Rule",
                            path=f"{cls.name}.{fname}",
                            message=f"Field '{cls.name}.{fname}' uses a mutable literal default.",
                            remediation="Use `Field(default_factory=list)` or `Field(default_factory=dict)`.",
                        )
                    )
            elif isinstance(stmt, ast.FunctionDef):
                for dec in stmt.decorator_list:
                    dec_str = ast.unparse(dec)
                    if re.match(r"^(?:pydantic\.)?(?:validator|root_validator)\b", dec_str):
                        findings.append(
                            SchemaFinding(
                                code="PYDANTIC_V1_VALIDATOR_DECORATOR",
                                severity="error",
                                clause="Pydantic v2 Validators Rule",
                                path=f"{cls.name}.{stmt.name}",
                                message=f"Validator '{cls.name}.{stmt.name}' uses deprecated Pydantic v1 `@{dec_str}`.",
                                remediation="Migrate to `@field_validator` or `@model_validator(mode='after')`.",
                            )
                        )

    has_errors = any(f.severity == "error" for f in findings)
    return SchemaValidationReport(
        format_id=spec.format_id,
        standard_id=spec.standard_id,
        organizing_body=spec.organizing_body,
        valid=not has_errors,
        entity_count=len(entities),
        field_count=total_fields,
        entities=entities,
        findings=findings,
    )


def _validate_sql_ddl(raw_text: str, sample_queries: list[str] | None = None) -> SchemaValidationReport:
    spec = SCHEMA_STANDARDS_REGISTRY["SQL_DDL"]
    findings: list[SchemaFinding] = []

    if not re.search(r"\bCREATE\s+(?:TEMP(?:ORARY)?\s+)?TABLE\b", raw_text, flags=re.IGNORECASE):
        findings.append(
            SchemaFinding(
                code="SQL_DDL_NO_CREATE_TABLE",
                severity="error",
                clause="ISO/IEC 9075-2 Clause 11.3",
                path="$",
                message="SQL DDL must contain at least one `CREATE TABLE` statement.",
            )
        )
        return SchemaValidationReport(
            format_id=spec.format_id,
            standard_id=spec.standard_id,
            organizing_body=spec.organizing_body,
            valid=False,
            findings=findings,
        )

    conn = sqlite3.connect(":memory:")
    entities: list[str] = []
    total_fields = 0
    indexed_columns: dict[str, set[str]] = {}
    foreign_keys: list[dict[str, str]] = []

    try:
        conn.executescript(raw_text)
        cur = conn.cursor()
        cur.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY rowid"
        )
        tables = [row[0] for row in cur.fetchall()]
        entities = list(tables)
        table_columns: dict[str, set[str]] = {}

        for tbl in tables:
            cur.execute(f'PRAGMA table_info("{tbl}")')
            cols = cur.fetchall()
            col_names: set[str] = set()
            has_pk = False
            for col in cols:
                # cid, name, type, notnull, dflt_value, pk
                cname = str(col[1])
                ctype = str(col[2] or "").strip()
                pk_flag = int(col[5] or 0)
                col_names.add(cname)
                total_fields += 1
                if pk_flag > 0:
                    has_pk = True
                if not ctype:
                    findings.append(
                        SchemaFinding(
                            code="SQL_DDL_UNTYPED_COLUMN",
                            severity="warning",
                            clause="Type Affinity Rule",
                            path=f"{tbl}.{cname}",
                            message=f"Column '{tbl}.{cname}' has no explicit SQL type affinity.",
                            remediation=f"Declare an explicit SQL type such as `TEXT`, `INTEGER`, or `REAL` on `{tbl}.{cname}`.",
                        )
                    )
            table_columns[tbl.lower()] = {c.lower() for c in col_names}

            if not has_pk:
                findings.append(
                    SchemaFinding(
                        code="SQL_DDL_MISSING_PRIMARY_KEY",
                        severity="warning",
                        clause="Entity Integrity Rule",
                        path=tbl,
                        message=f"Table '{tbl}' does not declare an explicit `PRIMARY KEY`.",
                        remediation=f"Add a `PRIMARY KEY` constraint to '{tbl}'.",
                    )
                )

            # Collect indexes covering this table
            idx_cols: set[str] = set()
            cur.execute(f'PRAGMA index_list("{tbl}")')
            for idx_row in cur.fetchall():
                idx_name = idx_row[1]
                cur.execute(f'PRAGMA index_info("{idx_name}")')
                for info_row in cur.fetchall():
                    if info_row[2]:
                        idx_cols.add(str(info_row[2]).lower())
            # Primary keys are also indexed
            for col in cols:
                if int(col[5] or 0) > 0:
                    idx_cols.add(str(col[1]).lower())
            indexed_columns[tbl.lower()] = idx_cols

        # Validate foreign keys and index coverage on FK columns
        for tbl in tables:
            cur.execute(f'PRAGMA foreign_key_list("{tbl}")')
            for fk in cur.fetchall():
                # id, seq, table, from, to, on_update, on_delete, match
                target_tbl = str(fk[2])
                from_col = str(fk[3])
                to_col = str(fk[4] or "")
                foreign_keys.append({"table": tbl, "column": from_col, "target_table": target_tbl, "target_column": to_col})
                if target_tbl.lower() not in table_columns:
                    findings.append(
                        SchemaFinding(
                            code="SQL_DDL_BROKEN_FOREIGN_KEY_TABLE",
                            severity="error",
                            clause="Referential Integrity Rule",
                            path=f"{tbl}.{from_col}",
                            message=f"Foreign key `{tbl}.{from_col}` references unknown table '{target_tbl}'.",
                            remediation=f"Create referenced table '{target_tbl}' or fix the `REFERENCES` clause.",
                        )
                    )
                elif to_col and to_col.lower() not in table_columns[target_tbl.lower()]:
                    findings.append(
                        SchemaFinding(
                            code="SQL_DDL_BROKEN_FOREIGN_KEY_COLUMN",
                            severity="error",
                            clause="Referential Integrity Rule",
                            path=f"{tbl}.{from_col}",
                            message=f"Foreign key `{tbl}.{from_col}` references missing column '{target_tbl}.{to_col}'.",
                            remediation=f"Ensure column '{to_col}' exists on table '{target_tbl}'.",
                        )
                    )
                if from_col.lower() not in indexed_columns.get(tbl.lower(), set()):
                    findings.append(
                        SchemaFinding(
                            code="SQL_DDL_UNINDEXED_FOREIGN_KEY",
                            severity="warning",
                            clause="Index Performance Rule",
                            path=f"{tbl}.{from_col}",
                            message=f"Foreign key column `{tbl}.{from_col}` has no covering index, causing full-table scans on joins.",
                            remediation=f"CREATE INDEX idx_{tbl}_{from_col} ON {tbl}({from_col});",
                        )
                    )

        # Extract any SELECT queries embedded in the DDL script or passed in sample_queries
        queries_to_check: list[str] = list(sample_queries or [])
        for stmt in re.findall(r"(?:^|;)\s*(SELECT\b[^;]+)", raw_text, flags=re.IGNORECASE | re.MULTILINE):
            stmt_clean = stmt.strip()
            if stmt_clean and stmt_clean not in queries_to_check:
                queries_to_check.append(stmt_clean)

        for q in queries_to_check:
            try:
                cur.execute(f"EXPLAIN QUERY PLAN {q}")
                plan_rows = cur.fetchall()
                for prow in plan_rows:
                    detail = str(prow[-1])
                    if re.search(r"\bSCAN\b", detail) and "USING INDEX" not in detail and "COVERING INDEX" not in detail:
                        findings.append(
                            SchemaFinding(
                                code="SQL_DDL_FULL_TABLE_SCAN",
                                severity="warning",
                                clause="Index Performance Rule (EXPLAIN QUERY PLAN)",
                                path=q[:80],
                                message=f"Query triggers a full-table scan (`{detail}`): `{q}`.",
                                remediation="Add a covering `CREATE INDEX` on the WHERE / JOIN filter columns.",
                            )
                        )
            except sqlite3.Error as q_exc:
                findings.append(
                    SchemaFinding(
                        code="SQL_DDL_QUERY_ERROR",
                        severity="error",
                        clause="ISO/IEC 9075 SQL Query Validation",
                        path=q[:80],
                        message=f"Sample query failed against schema: {q_exc}",
                    )
                )

    except sqlite3.Error as exc:
        findings.append(
            SchemaFinding(
                code="SQL_DDL_EXECUTION_ERROR",
                severity="error",
                clause="ISO/IEC 9075-2 Clause 11.3 / SQLite3 DDL",
                path="$",
                message=f"SQLite3 DDL execution failed: {exc}",
            )
        )
    finally:
        conn.close()

    has_errors = any(f.severity == "error" for f in findings)
    return SchemaValidationReport(
        format_id=spec.format_id,
        standard_id=spec.standard_id,
        organizing_body=spec.organizing_body,
        valid=not has_errors,
        entity_count=len(entities),
        field_count=total_fields,
        entities=entities,
        findings=findings,
        metadata={"foreign_keys": foreign_keys},
    )


def _extract_proto_messages(raw_text: str) -> list[tuple[str, str]]:
    """Extract `(message_name, body)` pairs using balanced braces so `oneof { ... }` blocks stay intact."""
    messages: list[tuple[str, str]] = []
    header_re = re.compile(r"\bmessage\s+([A-Za-z_][A-Za-z0-9_]*)\s*\{")
    pos = 0
    while True:
        match = header_re.search(raw_text, pos)
        if not match:
            break
        msg_name = match.group(1)
        brace_start = match.end()
        depth = 1
        idx = brace_start
        while idx < len(raw_text) and depth > 0:
            ch = raw_text[idx]
            if ch == "{":
                depth += 1
            elif ch == "}":
                depth -= 1
            idx += 1
        if depth == 0:
            messages.append((msg_name, raw_text[brace_start : idx - 1]))
            pos = idx
        else:
            break
    return messages


def _validate_protobuf(raw_text: str) -> SchemaValidationReport:
    spec = SCHEMA_STANDARDS_REGISTRY["PROTOBUF"]
    findings: list[SchemaFinding] = []

    syntax_match = re.search(r'\bsyntax\s*=\s*["\']([^"\']+)["\']\s*;', raw_text)
    if not syntax_match:
        findings.append(
            SchemaFinding(
                code="PROTOBUF_MISSING_SYNTAX",
                severity="error",
                clause="Proto3 Syntax Rule",
                path="line:1",
                message='Missing required `syntax = "proto3";` declaration.',
                remediation='Add `syntax = "proto3";` at the top of the `.proto` file.',
            )
        )
    elif syntax_match.group(1) != "proto3":
        findings.append(
            SchemaFinding(
                code="PROTOBUF_NON_PROTO3_SYNTAX",
                severity="error",
                clause="Proto3 Syntax Rule",
                path="line:1",
                message=f"Unsupported Protobuf syntax '{syntax_match.group(1)}'; Schema Smith requires `proto3`.",
                remediation='Upgrade syntax declaration to `syntax = "proto3";`.',
            )
        )

    messages = _extract_proto_messages(raw_text)
    if not messages:
        findings.append(
            SchemaFinding(
                code="PROTOBUF_NO_MESSAGES",
                severity="error",
                clause="Proto3 Message Rule",
                path="$",
                message="No `message` definitions found in `.proto` source.",
            )
        )
        return SchemaValidationReport(
            format_id=spec.format_id,
            standard_id=spec.standard_id,
            organizing_body=spec.organizing_body,
            valid=False,
            findings=findings,
        )

    entities: list[str] = []
    total_fields = 0
    field_line_re = re.compile(
        r"^\s*(?:(repeated|optional)\s+)?(map<[^>]+>|[A-Za-z0-9_.]+)\s+([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(-?\d+)\s*(?:\[[^\]]*\])?\s*;$"
    )

    for msg_name, body in messages:
        entities.append(msg_name)
        seen_tags: dict[int, str] = {}
        seen_names: set[str] = set()
        for raw_line in body.splitlines():
            line = re.sub(r"//.*$", "", raw_line).strip()
            if not line or line == "}" or line.startswith(("reserved ", "option ", "enum ", "oneof ")):
                continue
            m = field_line_re.match(line)
            if not m:
                continue
            _, _, fname, tag_str = m.groups()
            tag = int(tag_str)
            total_fields += 1

            if fname in seen_names:
                findings.append(
                    SchemaFinding(
                        code="PROTOBUF_DUPLICATE_FIELD_NAME",
                        severity="error",
                        clause="Proto3 Message Rule",
                        path=f"{msg_name}.{fname}",
                        message=f"Duplicate field name '{fname}' in message '{msg_name}'.",
                    )
                )
            seen_names.add(fname)

            if tag < 1 or tag > 536870911:
                findings.append(
                    SchemaFinding(
                        code="PROTOBUF_TAG_OUT_OF_RANGE",
                        severity="error",
                        clause="Field Number Uniqueness Rule",
                        path=f"{msg_name}.{fname}",
                        message=f"Field '{msg_name}.{fname}' has invalid tag number {tag} (must be 1..536870911).",
                    )
                )
            elif 19000 <= tag <= 19999:
                findings.append(
                    SchemaFinding(
                        code="PROTOBUF_RESERVED_TAG_RANGE",
                        severity="error",
                        clause="Reserved Range Rule (19000..19999)",
                        path=f"{msg_name}.{fname}",
                        message=(
                            f"Field '{msg_name}.{fname}' uses reserved tag number {tag}. "
                            "Numbers 19000..19999 are reserved for the Protocol Buffers implementation."
                        ),
                        remediation="Choose a field tag number outside the 19000..19999 range (e.g. 1..15).",
                    )
                )

            if tag in seen_tags:
                findings.append(
                    SchemaFinding(
                        code="PROTOBUF_DUPLICATE_FIELD_NUMBER",
                        severity="error",
                        clause="Field Number Uniqueness Rule",
                        path=f"{msg_name}.{fname}",
                        message=f"Duplicate field number {tag} in message '{msg_name}' (already used by '{seen_tags[tag]}').",
                    )
                )
            else:
                seen_tags[tag] = fname

    has_errors = any(f.severity == "error" for f in findings)
    return SchemaValidationReport(
        format_id=spec.format_id,
        standard_id=spec.standard_id,
        organizing_body=spec.organizing_body,
        valid=not has_errors,
        entity_count=len(entities),
        field_count=total_fields,
        entities=entities,
        findings=findings,
    )


def _validate_typescript(raw_text: str) -> SchemaValidationReport:
    spec = SCHEMA_STANDARDS_REGISTRY["TYPESCRIPT"]
    findings: list[SchemaFinding] = []

    interface_re = re.compile(
        r"\b(?:export\s+)?(?:interface|type)\s+([A-Za-z_][A-Za-z0-9_]*)\s*(?:=)?\s*\{([^}]*)\}",
        re.MULTILINE | re.DOTALL,
    )
    zod_re = re.compile(
        r"\b(?:export\s+)?const\s+([A-Za-z_][A-Za-z0-9_]*)\s*=\s*z\.object\s*\(\s*\{([^}]*)\}\s*\)",
        re.MULTILINE | re.DOTALL,
    )

    interfaces = interface_re.findall(raw_text)
    zod_objects = zod_re.findall(raw_text)

    if not interfaces and not zod_objects:
        findings.append(
            SchemaFinding(
                code="TYPESCRIPT_NO_CONTRACTS_FOUND",
                severity="error",
                clause="TS Interface Rule",
                path="$",
                message="No TypeScript `interface Name { ... }` or Zod `z.object({ ... })` definitions found.",
            )
        )
        return SchemaValidationReport(
            format_id=spec.format_id,
            standard_id=spec.standard_id,
            organizing_body=spec.organizing_body,
            valid=False,
            findings=findings,
        )

    entities: list[str] = []
    total_fields = 0

    for iface_name, body in interfaces:
        entities.append(iface_name)
        seen_props: set[str] = set()
        for raw_line in body.splitlines():
            line = re.sub(r"//.*$", "", raw_line).strip().rstrip(";,")
            if not line:
                continue
            m = re.match(r"^(?:readonly\s+)?([A-Za-z_$][A-Za-z0-9_$]*)(\?)?\s*:\s*(.+)$", line)
            if not m:
                findings.append(
                    SchemaFinding(
                        code="TYPESCRIPT_MALFORMED_PROPERTY",
                        severity="error",
                        clause="Property Type Rule",
                        path=f"{iface_name}",
                        message=f"Malformed TypeScript property declaration: `{line}`.",
                    )
                )
                continue
            prop_name, _, prop_type = m.groups()
            total_fields += 1
            if prop_name in seen_props:
                findings.append(
                    SchemaFinding(
                        code="TYPESCRIPT_DUPLICATE_PROPERTY",
                        severity="error",
                        clause="Duplicate Key Rule",
                        path=f"{iface_name}.{prop_name}",
                        message=f"Duplicate property '{prop_name}' in interface '{iface_name}'.",
                    )
                )
            seen_props.add(prop_name)
            if re.search(r"\bany\b", prop_type):
                findings.append(
                    SchemaFinding(
                        code="TYPESCRIPT_EXPLICIT_ANY",
                        severity="warning",
                        clause="No Implicit Any Rule",
                        path=f"{iface_name}.{prop_name}",
                        message=f"Property '{iface_name}.{prop_name}' uses `any`, weakening type safety.",
                        remediation="Use an explicit scalar, interface, union, or `unknown`.",
                    )
                )

    for zod_name, body in zod_objects:
        clean_name = re.sub(r"Schema$", "", zod_name) or zod_name
        if clean_name not in entities:
            entities.append(clean_name)
        seen_props = set()
        for raw_line in body.splitlines():
            line = re.sub(r"//.*$", "", raw_line).strip().rstrip(",")
            if not line:
                continue
            m = re.match(r"^([A-Za-z_$][A-Za-z0-9_$]*)\s*:\s*(z\..+)$", line)
            if not m:
                continue
            prop_name, z_expr = m.groups()
            if clean_name not in [i[0] for i in interfaces]:
                total_fields += 1
            if prop_name in seen_props:
                findings.append(
                    SchemaFinding(
                        code="TYPESCRIPT_ZOD_DUPLICATE_KEY",
                        severity="error",
                        clause="Duplicate Key Rule",
                        path=f"{zod_name}.{prop_name}",
                        message=f"Duplicate key '{prop_name}' in Zod object '{zod_name}'.",
                    )
                )
            seen_props.add(prop_name)
            if "z.any()" in z_expr:
                findings.append(
                    SchemaFinding(
                        code="TYPESCRIPT_ZOD_ANY",
                        severity="warning",
                        clause="No Implicit Any Rule",
                        path=f"{zod_name}.{prop_name}",
                        message=f"Zod field '{zod_name}.{prop_name}' uses `z.any()`.",
                    )
                )

    has_errors = any(f.severity == "error" for f in findings)
    return SchemaValidationReport(
        format_id=spec.format_id,
        standard_id=spec.standard_id,
        organizing_body=spec.organizing_body,
        valid=not has_errors,
        entity_count=len(entities),
        field_count=total_fields,
        entities=entities,
        findings=findings,
        metadata={"interfaces": [i[0] for i in interfaces], "zod_schemas": [z[0] for z in zod_objects]},
    )


def _infer_csv_cell_type(val: str) -> str:
    s = val.strip()
    if s == "":
        return "null"
    if s.lower() in ("true", "false"):
        return "boolean"
    if re.match(r"^-?\d+$", s):
        return "integer"
    if re.match(r"^-?\d+\.\d+(?:[eE][+-]?\d+)?$", s):
        return "number"
    return "string"


def _validate_csv(raw_text: str) -> SchemaValidationReport:
    spec = SCHEMA_STANDARDS_REGISTRY["CSV"]
    findings: list[SchemaFinding] = []
    reader = csv.reader(io.StringIO(raw_text.strip()))
    rows = [r for r in reader if any(cell.strip() != "" for cell in r)]

    if not rows:
        findings.append(
            SchemaFinding(
                code="CSV_EMPTY_DOCUMENT",
                severity="error",
                clause="RFC 4180 Section 2",
                path="row:1",
                message="CSV document contains no header or data rows.",
            )
        )
        return SchemaValidationReport(
            format_id=spec.format_id,
            standard_id=spec.standard_id,
            organizing_body=spec.organizing_body,
            valid=False,
            findings=findings,
        )

    header = [h.strip() for h in rows[0]]
    col_count = len(header)
    seen_headers: set[str] = set()
    for idx, h in enumerate(header):
        if not h:
            findings.append(
                SchemaFinding(
                    code="CSV_EMPTY_HEADER_NAME",
                    severity="error",
                    clause="RFC 4180 Section 2.3",
                    path=f"column:{idx + 1}",
                    message=f"Header column {idx + 1} is empty.",
                )
            )
        elif h in seen_headers:
            findings.append(
                SchemaFinding(
                    code="CSV_DUPLICATE_HEADER_NAME",
                    severity="error",
                    clause="RFC 4180 Section 2.3",
                    path=f"column:{h}",
                    message=f"Duplicate CSV header column '{h}'.",
                )
            )
        seen_headers.add(h)

    col_types: list[set[str]] = [set() for _ in range(col_count)]
    col_nullable: list[bool] = [False for _ in range(col_count)]

    for row_idx, row in enumerate(rows[1:], start=2):
        if len(row) != col_count:
            findings.append(
                SchemaFinding(
                    code="CSV_RAGGED_ROW_LENGTH",
                    severity="error",
                    clause="RFC 4180 Section 2.4",
                    path=f"row:{row_idx}",
                    message=f"Row {row_idx} has {len(row)} fields, but header declares {col_count} columns.",
                    remediation="Ensure every CSV record has the exact same number of fields as the header row.",
                )
            )
            continue
        for c_idx, cell in enumerate(row):
            inferred = _infer_csv_cell_type(cell)
            if inferred == "null":
                col_nullable[c_idx] = True
            else:
                col_types[c_idx].add(inferred)

    inferred_summary: dict[str, dict[str, Any]] = {}
    for c_idx, h in enumerate(header):
        types_seen = col_types[c_idx]
        if not types_seen:
            resolved_type = "string"
        elif len(types_seen) == 1:
            resolved_type = next(iter(types_seen))
        elif types_seen <= {"integer", "number"}:
            resolved_type = "number"
        else:
            resolved_type = "string"
            findings.append(
                SchemaFinding(
                    code="CSV_MIXED_COLUMN_TYPES",
                    severity="warning",
                    clause="Column Type Consistency Rule",
                    path=f"column:{h}",
                    message=f"Column '{h}' contains mixed scalar types {sorted(types_seen)}; coerced to `string`.",
                )
            )
        inferred_summary[h or f"col_{c_idx + 1}"] = {
            "type": resolved_type,
            "nullable": col_nullable[c_idx],
        }

    has_errors = any(f.severity == "error" for f in findings)
    return SchemaValidationReport(
        format_id=spec.format_id,
        standard_id=spec.standard_id,
        organizing_body=spec.organizing_body,
        valid=not has_errors,
        entity_count=1,
        field_count=col_count,
        entities=["CsvRecord"],
        findings=findings,
        metadata={"row_count": len(rows) - 1, "columns": inferred_summary},
    )


_WIT_KEBAB_RE = re.compile(r"^[a-z][a-z0-9-]*(?:-[a-z0-9]+)*$")
_WIT_RESERVED_KEYWORDS: frozenset[str] = frozenset(
    {
        "use",
        "type",
        "func",
        "u8",
        "u16",
        "u32",
        "u64",
        "s8",
        "s16",
        "s32",
        "s64",
        "f32",
        "f64",
        "char",
        "resource",
        "record",
        "enum",
        "flags",
        "variant",
        "static",
        "interface",
        "world",
        "package",
        "export",
        "import",
        "include",
        "with",
        "as",
        "from",
        "tuple",
        "list",
        "option",
        "result",
        "own",
        "borrow",
        "future",
        "stream",
        "error-context",
        "string",
        "bool",
        "constructor",
        "async",
    }
)
_WIT_PRIMITIVES = {
    "bool",
    "u8",
    "u16",
    "u32",
    "u64",
    "s8",
    "s16",
    "s32",
    "s64",
    "f32",
    "f64",
    "char",
    "string",
}


def _check_wit_identifier(ident: str) -> str | None:
    """Return finding code if `ident` is invalid or an unescaped WIT reserved keyword, else None."""
    if ident.startswith("%"):
        bare = ident[1:]
        if not _WIT_KEBAB_RE.match(bare):
            return "WIT_INVALID_IDENTIFIER"
        return None
    if ident in _WIT_RESERVED_KEYWORDS:
        return "WIT_RESERVED_KEYWORD"
    if not _WIT_KEBAB_RE.match(ident):
        return "WIT_INVALID_IDENTIFIER"
    return None


def _strip_wit_comments(raw_text: str) -> str:
    no_block = re.sub(r"/\*.*?\*/", "", raw_text, flags=re.DOTALL)
    return re.sub(r"//.*$", "", no_block, flags=re.MULTILINE)


def _is_valid_wit_type(type_expr: str, known_types: set[str]) -> bool:
    t = type_expr.strip()
    if not t:
        return False
    if t in _WIT_PRIMITIVES or t in known_types:
        return True
    for prefix in ("list<", "option<", "borrow<", "own<"):
        if t.startswith(prefix) and t.endswith(">"):
            inner = t[len(prefix) : -1].strip()
            return _is_valid_wit_type(inner, known_types)
    if t.startswith("tuple<") and t.endswith(">"):
        inner = t[6:-1].strip()
        parts = _split_wit_top_level(inner, ",")
        return bool(parts) and all(_is_valid_wit_type(p, known_types) for p in parts)
    if t.startswith("result<") and t.endswith(">"):
        inner = t[7:-1].strip()
        parts = _split_wit_top_level(inner, ",")
        return 1 <= len(parts) <= 2 and all(p == "_" or _is_valid_wit_type(p, known_types) for p in parts)
    if t == "result":
        return True
    return False


def _split_wit_top_level(text: str, sep: str) -> list[str]:
    parts: list[str] = []
    depth = 0
    current: list[str] = []
    for ch in text:
        if ch == "<":
            depth += 1
        elif ch == ">":
            depth = max(0, depth - 1)
        if ch == sep and depth == 0:
            item = "".join(current).strip()
            if item:
                parts.append(item)
            current = []
        else:
            current.append(ch)
    tail = "".join(current).strip()
    if tail:
        parts.append(tail)
    return parts


def _validate_wit(raw_text: str) -> SchemaValidationReport:
    spec = SCHEMA_STANDARDS_REGISTRY["WIT"]
    findings: list[SchemaFinding] = []
    cleaned = _strip_wit_comments(raw_text)

    if cleaned.count("{") != cleaned.count("}"):
        findings.append(
            SchemaFinding(
                code="WIT_UNBALANCED_BRACES",
                severity="error",
                clause="WIT Definition Rule",
                path="$",
                message="Unbalanced `{` / `}` braces in WIT document.",
            )
        )

    pkg_match = re.search(r"\bpackage\s+([^;\n]+);", cleaned)
    if not pkg_match:
        findings.append(
            SchemaFinding(
                code="WIT_MISSING_PACKAGE",
                severity="warning",
                clause="WIT Identifier Rule",
                path="$.package",
                message="WIT document does not declare a `package namespace:name;` header.",
                remediation="Add `package tanukura:spec@0.1.0;` at the top of the `.wit` file.",
            )
        )
    else:
        pkg_decl = pkg_match.group(1).strip()
        if not re.match(r"^[a-z][a-z0-9-]*:[a-z][a-z0-9-]*(?:@[0-9]+\.[0-9]+\.[0-9]+(?:-[a-z0-9.]+)?)?$", pkg_decl):
            findings.append(
                SchemaFinding(
                    code="WIT_INVALID_PACKAGE_SYNTAX",
                    severity="error",
                    clause="WIT Identifier Rule",
                    path="$.package",
                    message=f"Invalid WIT package declaration `{pkg_decl}` (expected `namespace:name[@semver]`).",
                )
            )

    record_re = re.compile(r"\brecord\s+(%?[A-Za-z0-9_-]+)\s*\{([^}]*)\}", re.MULTILINE | re.DOTALL)
    enum_re = re.compile(r"\b(?:enum|flags)\s+(%?[A-Za-z0-9_-]+)\s*\{([^}]*)\}", re.MULTILINE | re.DOTALL)
    variant_re = re.compile(r"\bvariant\s+(%?[A-Za-z0-9_-]+)\s*\{([^}]*)\}", re.MULTILINE | re.DOTALL)
    block_re = re.compile(r"\b(?:interface|world)\s+(%?[A-Za-z0-9_-]+)\s*\{", re.MULTILINE)

    records = record_re.findall(cleaned)
    enums = enum_re.findall(cleaned)
    variants = variant_re.findall(cleaned)
    blocks = block_re.findall(cleaned)

    if not records and not enums and not variants and not blocks:
        findings.append(
            SchemaFinding(
                code="WIT_NO_DEFINITIONS_FOUND",
                severity="error",
                clause="WIT Definition Rule",
                path="$",
                message="No WIT `interface`, `world`, `record`, `enum`, `variant`, or `flags` definitions found.",
            )
        )
        return SchemaValidationReport(
            format_id=spec.format_id,
            standard_id=spec.standard_id,
            organizing_body=spec.organizing_body,
            valid=False,
            findings=findings,
        )

    known_types = {name for name, _ in records} | {name for name, _ in enums} | {name for name, _ in variants}
    entities: list[str] = []
    total_fields = 0

    for bname in blocks:
        err_code = _check_wit_identifier(bname)
        if err_code == "WIT_RESERVED_KEYWORD":
            findings.append(
                SchemaFinding(
                    code="WIT_RESERVED_KEYWORD",
                    severity="error",
                    clause="WIT Reserved Keyword Rule",
                    path=bname,
                    message=f"WIT interface/world identifier '{bname}' is a reserved keyword; escape it as '%{bname}'.",
                    remediation=f"Use '%{bname}'.",
                )
            )
        elif err_code:
            findings.append(
                SchemaFinding(
                    code="WIT_INVALID_IDENTIFIER",
                    severity="error",
                    clause="WIT Identifier Rule",
                    path=bname,
                    message=f"WIT interface/world identifier '{bname}' must be lowercase kebab-case.",
                )
            )

    for rec_name, body in records:
        entities.append(rec_name)
        rec_err = _check_wit_identifier(rec_name)
        if rec_err == "WIT_RESERVED_KEYWORD":
            findings.append(
                SchemaFinding(
                    code="WIT_RESERVED_KEYWORD",
                    severity="error",
                    clause="WIT Reserved Keyword Rule",
                    path=rec_name,
                    message=f"WIT record name '{rec_name}' is a reserved keyword; escape it as '%{rec_name}'.",
                    remediation=f"Use '%{rec_name}'.",
                )
            )
        elif rec_err:
            findings.append(
                SchemaFinding(
                    code="WIT_INVALID_IDENTIFIER",
                    severity="error",
                    clause="WIT Identifier Rule",
                    path=rec_name,
                    message=f"WIT record name '{rec_name}' must be lowercase kebab-case.",
                )
            )
        seen_fields: set[str] = set()
        for entry in _split_wit_top_level(body.replace("\n", " "), ","):
            if not entry:
                continue
            if ":" not in entry:
                findings.append(
                    SchemaFinding(
                        code="WIT_MALFORMED_FIELD",
                        severity="error",
                        clause="WIT Record Field Uniqueness Rule",
                        path=rec_name,
                        message=f"Malformed WIT record field `{entry}` in record '{rec_name}'.",
                    )
                )
                continue
            fname_raw, ftype_raw = entry.split(":", 1)
            fname = fname_raw.strip()
            ftype = ftype_raw.strip()
            total_fields += 1
            fld_err = _check_wit_identifier(fname)
            if fld_err == "WIT_RESERVED_KEYWORD":
                findings.append(
                    SchemaFinding(
                        code="WIT_RESERVED_KEYWORD",
                        severity="error",
                        clause="WIT Reserved Keyword Rule",
                        path=f"{rec_name}.{fname}",
                        message=f"WIT field '{fname}' in record '{rec_name}' is a reserved keyword; escape it as '%{fname}'.",
                        remediation=f"Use '%{fname}'.",
                    )
                )
            elif fld_err:
                findings.append(
                    SchemaFinding(
                        code="WIT_INVALID_IDENTIFIER",
                        severity="error",
                        clause="WIT Identifier Rule",
                        path=f"{rec_name}.{fname}",
                        message=f"WIT field '{fname}' in record '{rec_name}' must be lowercase kebab-case.",
                    )
                )
            if fname in seen_fields:
                findings.append(
                    SchemaFinding(
                        code="WIT_DUPLICATE_FIELD",
                        severity="error",
                        clause="WIT Record Field Uniqueness Rule",
                        path=f"{rec_name}.{fname}",
                        message=f"Duplicate field '{fname}' in WIT record '{rec_name}'.",
                    )
                )
            seen_fields.add(fname)
            if not _is_valid_wit_type(ftype, known_types):
                findings.append(
                    SchemaFinding(
                        code="WIT_INVALID_TYPE",
                        severity="error",
                        clause="WIT Record Field Uniqueness Rule",
                        path=f"{rec_name}.{fname}",
                        message=f"Unknown or invalid WIT type '{ftype}' on field '{rec_name}.{fname}'.",
                    )
                )

    for ename, body in enums + variants:
        e_err = _check_wit_identifier(ename)
        if e_err == "WIT_RESERVED_KEYWORD":
            findings.append(
                SchemaFinding(
                    code="WIT_RESERVED_KEYWORD",
                    severity="error",
                    clause="WIT Reserved Keyword Rule",
                    path=ename,
                    message=f"WIT type identifier '{ename}' is a reserved keyword; escape it as '%{ename}'.",
                    remediation=f"Use '%{ename}'.",
                )
            )
        elif e_err:
            findings.append(
                SchemaFinding(
                    code="WIT_INVALID_IDENTIFIER",
                    severity="error",
                    clause="WIT Identifier Rule",
                    path=ename,
                    message=f"WIT type identifier '{ename}' must be lowercase kebab-case.",
                )
            )
        seen_cases: set[str] = set()
        for item in _split_wit_top_level(body.replace("\n", " "), ","):
            case_name = item.split("(", 1)[0].strip()
            if not case_name:
                continue
            c_err = _check_wit_identifier(case_name)
            if c_err == "WIT_RESERVED_KEYWORD":
                findings.append(
                    SchemaFinding(
                        code="WIT_RESERVED_KEYWORD",
                        severity="error",
                        clause="WIT Reserved Keyword Rule",
                        path=f"{ename}.{case_name}",
                        message=f"WIT case '{case_name}' in '{ename}' is a reserved keyword; escape it as '%{case_name}'.",
                    )
                )
            elif c_err:
                findings.append(
                    SchemaFinding(
                        code="WIT_INVALID_IDENTIFIER",
                        severity="error",
                        clause="WIT Identifier Rule",
                        path=f"{ename}.{case_name}",
                        message=f"WIT case '{case_name}' in '{ename}' must be lowercase kebab-case.",
                    )
                )
            if "(" in item and item.rstrip().endswith(")"):
                payload_type = item[item.index("(") + 1 : item.rindex(")")].strip()
                if payload_type and not _is_valid_wit_type(payload_type, known_types):
                    findings.append(
                        SchemaFinding(
                            code="WIT_INVALID_TYPE",
                            severity="error",
                            clause="WIT Variant Payload Rule",
                            path=f"{ename}.{case_name}",
                            message=f"Unknown or invalid WIT payload type '{payload_type}' in variant '{ename}.{case_name}'.",
                        )
                    )
            if case_name in seen_cases:
                findings.append(
                    SchemaFinding(
                        code="WIT_DUPLICATE_CASE",
                        severity="error",
                        clause="WIT Identifier Rule",
                        path=f"{ename}.{case_name}",
                        message=f"Duplicate case '{case_name}' in WIT type '{ename}'.",
                    )
                )
            seen_cases.add(case_name)

    has_errors = any(f.severity == "error" for f in findings)
    return SchemaValidationReport(
        format_id=spec.format_id,
        standard_id=spec.standard_id,
        organizing_body=spec.organizing_body,
        valid=not has_errors,
        entity_count=len(entities),
        field_count=total_fields,
        entities=entities,
        findings=findings,
        metadata={"interfaces": blocks, "records": [r[0] for r in records]},
    )


def validate_schema(
    source: str | Path,
    format_id: str | None = None,
    *,
    sample_queries: list[str] | None = None,
) -> SchemaValidationReport:
    """Validate a schema file or raw string against its governing standard specification."""
    resolved_format = detect_schema_format(source, format_id)
    raw_text, _ = load_schema_source(source)

    if resolved_format == "JSON_SCHEMA":
        return _validate_json_schema(raw_text)
    if resolved_format == "OPENAPI":
        return _validate_openapi(raw_text)
    if resolved_format == "PYDANTIC":
        return _validate_pydantic(raw_text)
    if resolved_format == "SQL_DDL":
        return _validate_sql_ddl(raw_text, sample_queries=sample_queries)
    if resolved_format == "PROTOBUF":
        return _validate_protobuf(raw_text)
    if resolved_format == "TYPESCRIPT":
        return _validate_typescript(raw_text)
    if resolved_format == "CSV":
        return _validate_csv(raw_text)
    if resolved_format == "WIT":
        return _validate_wit(raw_text)

    raise ValueError(f"Unsupported format '{resolved_format}'.")


validate_against_standard = validate_schema
