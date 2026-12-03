"""Canonical Schema Intermediate Representation (IR), Universal Any-to-Any Translator,
Cross-Format Semantic Drift Differ, and In-Memory SQLite `EXPLAIN QUERY PLAN` Analyzer.
"""

from __future__ import annotations

import ast
import csv
import hashlib
import io
import json
import re
import sqlite3
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from schema_smith.standards import (
    _extract_proto_messages,
    detect_schema_format,
    get_standard_spec,
    load_schema_source,
)

CanonicalScalarType = Literal[
    "integer",
    "number",
    "string",
    "boolean",
    "bytes",
    "datetime",
    "date",
    "uuid",
    "json",
    "array",
    "object",
]


class CanonicalField(BaseModel):
    """Canonical representation of an entity field, column, or property across all 7 schema standards."""

    model_config = ConfigDict(extra="forbid")

    name: str = Field(..., description="Field or column identifier.")
    canonical_type: CanonicalScalarType = Field(..., description="Normalized canonical scalar or composite type.")
    original_type: str = Field(default="string", description="Source-native type expression.")
    required: bool = Field(default=True, description="Whether the field is required (non-optional).")
    nullable: bool = Field(default=False, description="Whether null/None is permitted.")
    primary_key: bool = Field(default=False, description="Whether the field is a primary key.")
    unique: bool = Field(default=False, description="Whether the field carries a unique constraint.")
    indexed: bool = Field(default=False, description="Whether the field is indexed.")
    default: Any | None = Field(default=None, description="Optional default value or expression.")
    description: str | None = Field(default=None, description="Human-readable field documentation.")
    items_type: str | None = Field(default=None, description="Element type when `canonical_type == 'array'`.")
    ref_entity: str | None = Field(
        default=None, description="Target entity name for object reference or foreign key."
    )
    ref_field: str | None = Field(default=None, description="Target column/field for SQL foreign keys.")
    union_refs: list[str] = Field(
        default_factory=list,
        description="Union target entity names when a field accepts multiple $ref types.",
    )
    field_number: int | None = Field(default=None, description="Protobuf field tag number (`1..536870911`).")
    constraints: dict[str, Any] = Field(default_factory=dict, description="Additional bounds/format constraints.")


class CanonicalEntity(BaseModel):
    """Canonical representation of a table, model, message, interface, or schema object."""

    model_config = ConfigDict(extra="forbid")

    name: str = Field(..., description="Entity name (e.g. `User`, `Order`, `users`).")
    description: str | None = Field(default=None, description="Entity documentation string.")
    fields: list[CanonicalField] = Field(default_factory=list, description="Ordered fields belonging to this entity.")
    indexes: list[str] = Field(default_factory=list, description="Explicit index declarations or indexed column names.")


class CanonicalSchemaGraph(BaseModel):
    """Unified intermediate representation (IR) of a multi-entity schema contract."""

    model_config = ConfigDict(extra="forbid")

    title: str = Field(default="SchemaContract", description="Top-level schema or service title.")
    version: str = Field(default="0.1.0", description="Contract semantic version.")
    source_format: str = Field(..., description="Original canonical format ID from which this graph was parsed.")
    entities: list[CanonicalEntity] = Field(default_factory=list, description="Ordered entities in the schema graph.")
    metadata: dict[str, Any] = Field(default_factory=dict, description="Format-specific parser metadata.")

    def get_entity(self, name: str) -> CanonicalEntity | None:
        """Look up an entity by exact or normalized entity name."""
        norm = _normalize_entity_name(name)
        for ent in self.entities:
            if ent.name == name or _normalize_entity_name(ent.name) == norm:
                return ent
        return None


class SchemaDiffItem(BaseModel):
    """A single semantic difference detected between two schemas (potentially across different formats)."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    change_type: Literal[
        "entity_removed",
        "entity_added",
        "field_removed",
        "field_added_required",
        "field_added_optional",
        "type_narrowed",
        "type_changed",
        "type_widened",
        "nullability_tightened",
        "nullability_relaxed",
        "requirement_tightened",
        "requirement_relaxed",
    ] = Field(..., description="Semantic classification of the schema change.")
    breaking: bool = Field(..., description="True if this change breaks backward compatibility or causes runtime drift.")
    entity: str = Field(..., description="Normalized PascalCase entity name.")
    field: str | None = Field(default=None, description="Field or column name (None for entity-level changes).")
    old_value: str | None = Field(default=None, description="Previous type/constraint state.")
    new_value: str | None = Field(default=None, description="New type/constraint state.")
    message: str = Field(..., description="Human-readable explanation of the compatibility impact.")


class SchemaDiffReport(BaseModel):
    """Cross-format semantic drift and compatibility diff report."""

    model_config = ConfigDict(extra="forbid")

    old_format: str = Field(..., description="Source format of the baseline (`old`) schema.")
    new_format: str = Field(..., description="Source format of the target (`new`) schema.")
    compatible: bool = Field(..., description="True when zero breaking changes exist.")
    breaking_count: int = Field(default=0, description="Number of breaking changes detected.")
    non_breaking_count: int = Field(default=0, description="Number of non-breaking changes detected.")
    changes: list[SchemaDiffItem] = Field(default_factory=list, description="Ordered list of detected changes.")
    summary: str = Field(..., description="Concise summary of schema drift.")


# ---------------------------------------------------------------------------
# Naming & Type Normalization Helpers
# ---------------------------------------------------------------------------


def _to_snake_case(name: str) -> str:
    s1 = re.sub(r"(.)([A-Z][a-z]+)", r"\1_\2", name.strip())
    s2 = re.sub(r"([a-z0-9])([A-Z])", r"\1_\2", s1)
    return re.sub(r"[^a-zA-Z0-9_]+", "_", s2).lower().strip("_")


def _to_pascal_case(name: str) -> str:
    snake = _to_snake_case(name)
    parts = [p for p in snake.split("_") if p]
    if not parts:
        return "Entity"
    return "".join(p[:1].upper() + p[1:] for p in parts)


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


def _to_kebab_case(name: str, fallback: str = "item") -> str:
    snake = _to_snake_case(name)
    kebab = re.sub(r"-+", "-", snake.replace("_", "-")).strip("-")
    if not kebab:
        return fallback
    if not kebab[0].isalpha():
        kebab = f"x-{kebab}"
    return kebab


def _to_wit_ident(name: str, fallback: str = "item") -> str:
    kebab = _to_kebab_case(name, fallback=fallback)
    if kebab in _WIT_RESERVED_KEYWORDS:
        return f"%{kebab}"
    return kebab


def _singularize(word: str) -> str:
    w = word.lower()
    if w.endswith("ies") and len(w) > 3:
        return w[:-3] + "y"
    if w.endswith("ses") and len(w) > 3:
        return w[:-2]
    if w.endswith("s") and not w.endswith(("ss", "us", "is")) and len(w) > 2:
        return w[:-1]
    return w


def _normalize_entity_name(name: str) -> str:
    """Normalize table/model/interface names (`users`, `User`, `user_records` -> `user` / `user_record`)."""
    snake = _to_snake_case(name)
    parts = [p for p in snake.split("_") if p]
    if not parts:
        return snake
    parts[-1] = _singularize(parts[-1])
    return "_".join(parts)


def _normalize_scalar_type(raw_type: str, fmt_hint: str | None = None) -> CanonicalScalarType:
    """Map any format's type token + format hint to one of the 11 `CanonicalScalarType` values."""
    t = raw_type.strip().lower()
    h = (fmt_hint or "").strip().lower()

    if h in ("date-time", "datetime", "timestamp") or t in (
        "datetime",
        "datetime.datetime",
        "timestamp",
        "timestamptz",
        "google.protobuf.timestamp",
    ):
        return "datetime"
    if h == "date" or t in ("date", "datetime.date"):
        return "date"
    if h == "uuid" or t in ("uuid", "uuid.uuid", "uuid4"):
        return "uuid"
    if t in ("bool", "boolean"):
        return "boolean"
    if t in (
        "int",
        "integer",
        "int32",
        "int64",
        "uint32",
        "uint64",
        "sint32",
        "sint64",
        "fixed32",
        "fixed64",
        "sfixed32",
        "sfixed64",
        "smallint",
        "bigint",
        "tinyint",
        "serial",
        "bigserial",
    ) or t.startswith("int"):
        return "integer"
    if t in (
        "float",
        "double",
        "number",
        "real",
        "numeric",
        "decimal",
        "float32",
        "float64",
    ) or t.startswith(("numeric(", "decimal(", "float(")):
        return "number"
    if t in ("bytes", "bytea", "blob", "binary", "varbinary", "uint8array"):
        return "bytes"
    if t in ("dict", "json", "jsonb", "record", "map") or t.startswith(("dict[", "record<", "map<")):
        return "json"
    if t in ("list", "array", "tuple", "set") or t.startswith(("list[", "array<", "set[")) or t.endswith("[]"):
        return "array"
    if t in (
        "str",
        "string",
        "text",
        "varchar",
        "char",
        "nvarchar",
        "clob",
    ) or t.startswith(("varchar(", "char(", "nvarchar(")):
        return "string"
    return "object"


# ---------------------------------------------------------------------------
# Format Parsers -> CanonicalSchemaGraph
# ---------------------------------------------------------------------------


def _parse_json_schema_props(
    entity_name: str,
    schema_obj: dict[str, Any],
    known_entities: set[str],
    defs: dict[str, Any] | None = None,
) -> CanonicalEntity:
    props = schema_obj.get("properties") or {}
    req_set = set(schema_obj.get("required") or [])
    fields: list[CanonicalField] = []
    all_defs = defs or {}

    for idx, (fname, fschema) in enumerate(props.items(), start=1):
        if not isinstance(fschema, dict):
            continue
        raw_type = fschema.get("type", "string")
        nullable = False
        if isinstance(raw_type, list):
            non_null = [t for t in raw_type if t != "null"]
            nullable = "null" in raw_type
            raw_type_str = str(non_null[0]) if non_null else "string"
        else:
            raw_type_str = str(raw_type)

        resolved_ref: str | None = None
        union_refs: list[str] = []
        array_branch: dict[str, Any] | None = None
        if "$ref" in fschema:
            resolved_ref = str(fschema["$ref"]).split("/")[-1]
        elif "anyOf" in fschema and isinstance(fschema["anyOf"], list):
            types_in_any: list[str] = []
            refs_in_any: list[str] = []
            for branch in fschema["anyOf"]:
                if isinstance(branch, dict):
                    if branch.get("type") == "null":
                        nullable = True
                    elif "$ref" in branch:
                        refs_in_any.append(str(branch["$ref"]).split("/")[-1])
                    elif branch.get("type") == "array":
                        array_branch = branch
                        types_in_any.append("array")
                    elif "type" in branch:
                        types_in_any.append(str(branch["type"]))
            if len(refs_in_any) > 1:
                union_refs = refs_in_any
            elif len(refs_in_any) == 1:
                resolved_ref = refs_in_any[0]
            elif types_in_any:
                raw_type_str = types_in_any[0]

        ref_target: str | None = None
        if union_refs:
            c_type: CanonicalScalarType = "object"
            raw_type_str = " | ".join(union_refs)
        elif resolved_ref is not None:
            if resolved_ref in known_entities:
                ref_target = resolved_ref
                c_type = "object"
                raw_type_str = resolved_ref
            elif resolved_ref in all_defs and isinstance(all_defs[resolved_ref], dict):
                def_target = all_defs[resolved_ref]
                def_type = str(def_target.get("type") or "string")
                c_type = _normalize_scalar_type(def_type, def_target.get("format"))
                raw_type_str = def_type
            else:
                ref_target = resolved_ref
                c_type = "object"
                raw_type_str = resolved_ref
        elif raw_type_str in known_entities:
            ref_target = raw_type_str
            c_type = "object"
        else:
            c_type = _normalize_scalar_type(raw_type_str, fschema.get("format"))

        effective_items = fschema.get("items")
        if not isinstance(effective_items, dict) and isinstance(array_branch, dict):
            effective_items = array_branch.get("items")

        items_type: str | None = None
        if c_type == "array" and isinstance(effective_items, dict):
            if "$ref" in effective_items:
                item_ref = str(effective_items["$ref"]).split("/")[-1]
                if item_ref in known_entities:
                    items_type = item_ref
                    ref_target = item_ref
                elif item_ref in all_defs and isinstance(all_defs[item_ref], dict):
                    items_type = str(all_defs[item_ref].get("type", "string"))
                else:
                    items_type = item_ref
                    ref_target = item_ref
            else:
                items_type = str(effective_items.get("type", "string"))

        if fschema.get("x-ref-entity"):
            ref_target = str(fschema["x-ref-entity"])

        is_pk = bool(fschema.get("x-primary-key")) or fname in ("id", f"{_to_snake_case(entity_name)}_id")
        is_req = fname in req_set
        constraints: dict[str, Any] = {}
        for k in ("minimum", "maximum", "minLength", "maxLength", "pattern", "format", "enum"):
            if k in fschema:
                constraints[k] = fschema[k]

        fields.append(
            CanonicalField(
                name=fname,
                canonical_type=c_type,
                original_type=raw_type_str,
                required=is_req,
                nullable=nullable or not is_req,
                primary_key=is_pk,
                unique=is_pk or bool(fschema.get("x-unique")),
                indexed=is_pk or bool(fschema.get("x-indexed")) or ref_target is not None,
                default=fschema.get("default"),
                description=fschema.get("description"),
                items_type=items_type,
                ref_entity=ref_target,
                ref_field="id" if ref_target else None,
                union_refs=union_refs,
                field_number=idx,
                constraints=constraints,
            )
        )

    return CanonicalEntity(
        name=entity_name,
        description=schema_obj.get("description"),
        fields=fields,
    )


def _parse_json_schema_to_ir(raw_text: str) -> CanonicalSchemaGraph:
    data = json.loads(raw_text)
    defs = data.get("$defs") or data.get("definitions") or {}
    known_entities: set[str] = {
        k for k, v in defs.items() if isinstance(v, dict) and ("properties" in v or v.get("type") == "object")
    }
    root_title = str(data.get("title") or "RootEntity")
    if "properties" in data:
        known_entities.add(root_title)

    entities: list[CanonicalEntity] = []
    for def_name, def_schema in defs.items():
        if isinstance(def_schema, dict) and ("properties" in def_schema or def_schema.get("type") == "object"):
            entities.append(_parse_json_schema_props(def_name, def_schema, known_entities, defs=defs))

    if "properties" in data and isinstance(data["properties"], dict):
        if not any(e.name == root_title for e in entities):
            entities.insert(0, _parse_json_schema_props(root_title, data, known_entities, defs=defs))

    return CanonicalSchemaGraph(
        title=root_title,
        source_format="JSON_SCHEMA",
        entities=entities,
        metadata={"$schema": data.get("$schema")},
    )


def _parse_openapi_to_ir(raw_text: str) -> CanonicalSchemaGraph:
    data = json.loads(raw_text)
    info = data.get("info") or {}
    components = data.get("components") or {}
    schemas = components.get("schemas") or {}
    known_entities = set(schemas.keys())

    entities: list[CanonicalEntity] = []
    for s_name, s_obj in schemas.items():
        if isinstance(s_obj, dict):
            entities.append(_parse_json_schema_props(s_name, s_obj, known_entities))

    return CanonicalSchemaGraph(
        title=str(info.get("title") or "OpenAPIService"),
        version=str(info.get("version") or "0.1.0"),
        source_format="OPENAPI",
        entities=entities,
        metadata={"openapi": data.get("openapi", "3.1.0")},
    )


def _parse_python_type_annotation(
    ann_str: str,
    known_models: set[str],
) -> tuple[CanonicalScalarType, bool, str | None, str | None]:
    """Parse a Python type annotation string into `(canonical_type, nullable, items_type, ref_entity)`."""
    cleaned = ann_str.strip()
    nullable = False

    # Handle Optional[T]
    opt_m = re.match(r"^(?:typing\.)?Optional\[(.+)\]$", cleaned)
    if opt_m:
        nullable = True
        cleaned = opt_m.group(1).strip()

    # Handle PEP 604 `T | None` or `None | T`
    if "|" in cleaned:
        parts = [p.strip() for p in cleaned.split("|")]
        if "None" in parts:
            nullable = True
            non_none = [p for p in parts if p != "None"]
            cleaned = non_none[0] if non_none else "str"

    # Handle list[T] / List[T]
    list_m = re.match(r"^(?:list|List|Sequence|set|Set)\[(.+)\]$", cleaned)
    if list_m:
        inner = list_m.group(1).strip()
        ref = inner if inner in known_models else None
        return "array", nullable, inner, ref

    # Handle dict[K, V] / Dict[K, V]
    if re.match(r"^(?:dict|Dict|Mapping)\[", cleaned) or cleaned in ("dict", "Dict"):
        return "json", nullable, None, None

    if cleaned in known_models:
        return "object", nullable, None, cleaned

    c_type = _normalize_scalar_type(cleaned)
    return c_type, nullable, None, None


def _parse_pydantic_to_ir(raw_text: str) -> CanonicalSchemaGraph:
    tree = ast.parse(raw_text)
    model_classes: list[ast.ClassDef] = []
    known_models: set[str] = set()

    for node in tree.body:
        if isinstance(node, ast.ClassDef):
            base_names = {ast.unparse(b).split(".")[-1] for b in node.bases}
            if base_names & {"BaseModel", "SQLModel"} or base_names & known_models:
                model_classes.append(node)
                known_models.add(node.name)

    entities: list[CanonicalEntity] = []
    for cls in model_classes:
        fields: list[CanonicalField] = []
        doc = ast.get_docstring(cls)
        field_idx = 0
        for stmt in cls.body:
            if not isinstance(stmt, ast.AnnAssign) or not isinstance(stmt.target, ast.Name):
                continue
            fname = stmt.target.id
            if fname == "model_config" or fname.startswith("_"):
                continue
            field_idx += 1
            ann_str = ast.unparse(stmt.annotation)
            c_type, nullable, items_type, ref_entity = _parse_python_type_annotation(ann_str, known_models)

            required = True
            default_val: Any = None
            description: str | None = None
            constraints: dict[str, Any] = {}

            if stmt.value is not None:
                if isinstance(stmt.value, ast.Constant):
                    if stmt.value.value is Ellipsis:
                        required = True
                    else:
                        required = False
                        default_val = stmt.value.value
                elif isinstance(stmt.value, ast.Call) and ast.unparse(stmt.value.func).split(".")[-1] == "Field":
                    if stmt.value.args:
                        first_arg = stmt.value.args[0]
                        if isinstance(first_arg, ast.Constant) and first_arg.value is Ellipsis:
                            required = True
                        elif isinstance(first_arg, ast.Constant):
                            required = False
                            default_val = first_arg.value
                    for kw in stmt.value.keywords:
                        if kw.arg == "default":
                            if isinstance(kw.value, ast.Constant) and kw.value.value is not Ellipsis:
                                required = False
                                default_val = kw.value.value
                        elif kw.arg == "default_factory":
                            required = False
                        elif kw.arg == "description" and isinstance(kw.value, ast.Constant):
                            description = str(kw.value.value)
                        elif kw.arg in ("ge", "gt", "le", "lt", "min_length", "max_length", "pattern") and isinstance(
                            kw.value, ast.Constant
                        ):
                            constraints[kw.arg] = kw.value.value
                else:
                    required = False

            if nullable and stmt.value is None:
                # e.g. `bio: str | None` without `= None` is still nullable, treat as required unless default given
                pass

            # Detect convention-based foreign key (e.g. `user_id: int` when `User` model exists)
            if ref_entity is None and fname.endswith("_id") and fname != "id":
                candidate_prefix = fname[:-3]
                for mname in known_models:
                    if _normalize_entity_name(mname) == _normalize_entity_name(candidate_prefix):
                        ref_entity = mname
                        break

            is_pk = fname == "id" or fname == f"{_to_snake_case(cls.name)}_id"
            fields.append(
                CanonicalField(
                    name=fname,
                    canonical_type=c_type,
                    original_type=ann_str,
                    required=required,
                    nullable=nullable,
                    primary_key=is_pk,
                    unique=is_pk,
                    indexed=is_pk or ref_entity is not None,
                    default=default_val,
                    description=description,
                    items_type=items_type,
                    ref_entity=ref_entity,
                    ref_field="id" if ref_entity else None,
                    field_number=field_idx,
                    constraints=constraints,
                )
            )
        entities.append(CanonicalEntity(name=cls.name, description=doc, fields=fields))

    title = entities[0].name if entities else "PydanticSchema"
    return CanonicalSchemaGraph(
        title=title,
        source_format="PYDANTIC",
        entities=entities,
    )


def _parse_sql_ddl_to_ir(raw_text: str) -> CanonicalSchemaGraph:
    conn = sqlite3.connect(":memory:")
    entities: list[CanonicalEntity] = []
    try:
        conn.executescript(raw_text)
        cur = conn.cursor()
        cur.execute(
            "SELECT name, sql FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY rowid"
        )
        tables = cur.fetchall()

        for tbl_name, create_sql in tables:
            create_sql_str = str(create_sql or "")
            cur.execute(f'PRAGMA foreign_key_list("{tbl_name}")')
            fk_map: dict[str, tuple[str, str]] = {}
            for fk in cur.fetchall():
                # id, seq, table, from, to
                fk_map[str(fk[3]).lower()] = (str(fk[2]), str(fk[4] or "id"))

            cur.execute(f'PRAGMA index_list("{tbl_name}")')
            unique_cols: set[str] = set()
            indexed_cols: set[str] = set()
            index_names: list[str] = []
            for idx_row in cur.fetchall():
                idx_name = str(idx_row[1])
                is_unique = bool(idx_row[2])
                index_names.append(idx_name)
                cur.execute(f'PRAGMA index_info("{idx_name}")')
                idx_col_rows = cur.fetchall()
                for c_row in idx_col_rows:
                    if c_row[2]:
                        cname_lower = str(c_row[2]).lower()
                        indexed_cols.add(cname_lower)
                        if is_unique and len(idx_col_rows) == 1:
                            unique_cols.add(cname_lower)

            cur.execute(f'PRAGMA table_info("{tbl_name}")')
            fields: list[CanonicalField] = []
            for idx, col in enumerate(cur.fetchall(), start=1):
                # cid, name, type, notnull, dflt_value, pk
                cname = str(col[1])
                ctype = str(col[2] or "TEXT").strip()
                notnull = bool(col[3])
                dflt_raw = col[4]
                is_pk = int(col[5] or 0) > 0

                # Refine type detection (BOOLEAN, TIMESTAMP, UUID, JSON)
                c_scalar = _normalize_scalar_type(ctype)
                if c_scalar == "string" and cname.endswith("_at"):
                    if "TIMESTAMP" in ctype.upper() or "DATETIME" in ctype.upper():
                        c_scalar = "datetime"

                ref_ent: str | None = None
                ref_fld: str | None = None
                if cname.lower() in fk_map:
                    ref_ent, ref_fld = fk_map[cname.lower()]
                else:
                    # Also parse inline REFERENCES if SQLite pragma skipped anything
                    inline_m = re.search(
                        rf"\b{re.escape(cname)}\b[^,\n]*\bREFERENCES\s+([A-Za-z_][A-Za-z0-9_]*)\s*(?:\(\s*([A-Za-z_][A-Za-z0-9_]*)\s*\))?",
                        create_sql_str,
                        flags=re.IGNORECASE,
                    )
                    if inline_m:
                        ref_ent = inline_m.group(1)
                        ref_fld = inline_m.group(2) or "id"

                has_default = dflt_raw is not None
                required = (notnull or is_pk) and not has_default
                nullable = not (notnull or is_pk)

                fields.append(
                    CanonicalField(
                        name=cname,
                        canonical_type=c_scalar,
                        original_type=ctype,
                        required=required,
                        nullable=nullable,
                        primary_key=is_pk,
                        unique=is_pk or cname.lower() in unique_cols,
                        indexed=is_pk or cname.lower() in indexed_cols,
                        default=dflt_raw,
                        ref_entity=ref_ent,
                        ref_field=ref_fld,
                        field_number=idx,
                    )
                )

            entities.append(CanonicalEntity(name=str(tbl_name), fields=fields, indexes=index_names))
    finally:
        conn.close()

    title = _to_pascal_case(entities[0].name) if entities else "SqlDatabaseSchema"
    return CanonicalSchemaGraph(
        title=title,
        source_format="SQL_DDL",
        entities=entities,
    )


def _parse_protobuf_to_ir(raw_text: str) -> CanonicalSchemaGraph:
    messages = _extract_proto_messages(raw_text)
    known_messages = {m[0] for m in messages}

    field_line_re = re.compile(
        r"^\s*(?:(repeated|optional)\s+)?(map<[^>]+>|[A-Za-z0-9_.]+)\s+([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(-?\d+)\s*(?:\[[^\]]*\])?\s*;$"
    )

    entities: list[CanonicalEntity] = []
    for msg_name, body in messages:
        fields: list[CanonicalField] = []
        in_oneof = False
        for raw_line in body.splitlines():
            line = re.sub(r"//.*$", "", raw_line).strip()
            if not line:
                continue
            if line.startswith("oneof ") and line.endswith("{"):
                in_oneof = True
                continue
            if line == "}":
                in_oneof = False
                continue
            m = field_line_re.match(line)
            if not m:
                continue
            modifier, ptype, fname, tag_str = m.groups()
            tag = int(tag_str)
            is_repeated = modifier == "repeated"
            is_optional = modifier == "optional" or in_oneof

            ref_entity: str | None = None
            items_type: str | None = None
            if is_repeated:
                c_type: CanonicalScalarType = "array"
                items_type = ptype
                if ptype in known_messages:
                    ref_entity = ptype
            elif ptype.startswith("map<"):
                c_type = "json"
            elif ptype in known_messages:
                c_type = "object"
                ref_entity = ptype
            else:
                c_type = _normalize_scalar_type(ptype)

            if ref_entity is None and fname.endswith("_id") and fname != "id":
                cand = fname[:-3]
                for km in known_messages:
                    if _normalize_entity_name(km) == _normalize_entity_name(cand):
                        ref_entity = km
                        break

            is_pk = fname == "id" or fname == f"{_to_snake_case(msg_name)}_id"
            fields.append(
                CanonicalField(
                    name=fname,
                    canonical_type=c_type,
                    original_type=f"{modifier + ' ' if modifier else ''}{ptype}",
                    required=not is_optional,
                    nullable=is_optional,
                    primary_key=is_pk,
                    unique=is_pk,
                    indexed=is_pk or ref_entity is not None,
                    items_type=items_type,
                    ref_entity=ref_entity,
                    ref_field="id" if ref_entity else None,
                    field_number=tag,
                )
            )
        entities.append(CanonicalEntity(name=msg_name, fields=fields))

    title = entities[0].name if entities else "ProtobufSchema"
    return CanonicalSchemaGraph(
        title=title,
        source_format="PROTOBUF",
        entities=entities,
    )


def _parse_typescript_to_ir(raw_text: str) -> CanonicalSchemaGraph:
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
    known_names = {i[0] for i in interfaces} | {re.sub(r"Schema$", "", z[0]) or z[0] for z in zod_objects}

    entities: list[CanonicalEntity] = []

    for iface_name, body in interfaces:
        fields: list[CanonicalField] = []
        idx = 0
        for raw_line in body.splitlines():
            line = re.sub(r"//.*$", "", raw_line).strip().rstrip(";,")
            if not line:
                continue
            m = re.match(r"^(?:readonly\s+)?([A-Za-z_$][A-Za-z0-9_$]*)(\?)?\s*:\s*(.+)$", line)
            if not m:
                continue
            idx += 1
            prop_name, qmark, prop_type = m.groups()
            is_optional = qmark == "?"
            nullable = is_optional
            clean_type = prop_type.strip()
            union_refs: list[str] = []
            if "|" in clean_type:
                parts = [p.strip() for p in clean_type.split("|")]
                if "null" in parts or "undefined" in parts:
                    nullable = True
                    parts = [p for p in parts if p not in ("null", "undefined")]
                if len(parts) > 1 and all(p in known_names for p in parts):
                    union_refs = list(parts)
                clean_type = parts[0] if parts else "string"

            items_type: str | None = None
            ref_entity: str | None = None
            if union_refs:
                c_type: CanonicalScalarType = "object"
            elif clean_type.endswith("[]"):
                c_type = "array"
                items_type = clean_type[:-2].strip()
                if items_type in known_names:
                    ref_entity = items_type
            elif clean_type.startswith("Array<") and clean_type.endswith(">"):
                c_type = "array"
                items_type = clean_type[6:-1].strip()
                if items_type in known_names:
                    ref_entity = items_type
            elif clean_type in known_names:
                c_type = "object"
                ref_entity = clean_type
            else:
                c_type = _normalize_scalar_type(clean_type)

            if not union_refs and ref_entity is None and prop_name.endswith("_id") and prop_name != "id":
                cand = prop_name[:-3]
                for kn in known_names:
                    if _normalize_entity_name(kn) == _normalize_entity_name(cand):
                        ref_entity = kn
                        break

            is_pk = prop_name == "id" or prop_name == f"{_to_snake_case(iface_name)}_id"
            fields.append(
                CanonicalField(
                    name=prop_name,
                    canonical_type=c_type,
                    original_type=prop_type.strip(),
                    required=not is_optional,
                    nullable=nullable,
                    primary_key=is_pk,
                    unique=is_pk,
                    indexed=is_pk or ref_entity is not None,
                    items_type=items_type,
                    ref_entity=ref_entity,
                    ref_field="id" if ref_entity else None,
                    union_refs=union_refs,
                    field_number=idx,
                )
            )
        entities.append(CanonicalEntity(name=iface_name, fields=fields))

    existing_names = {e.name for e in entities}
    for zod_name, body in zod_objects:
        clean_name = re.sub(r"Schema$", "", zod_name) or zod_name
        if clean_name in existing_names:
            continue
        fields = []
        idx = 0
        for raw_line in body.splitlines():
            line = re.sub(r"//.*$", "", raw_line).strip().rstrip(",")
            if not line:
                continue
            m = re.match(r"^([A-Za-z_$][A-Za-z0-9_$]*)\s*:\s*(z\..+)$", line)
            if not m:
                continue
            idx += 1
            prop_name, z_expr = m.groups()
            is_optional = ".optional()" in z_expr
            is_nullable = ".nullable()" in z_expr or is_optional
            if "z.number().int()" in z_expr or "z.bigint()" in z_expr:
                c_type = "integer"
            elif "z.number()" in z_expr:
                c_type = "number"
            elif "z.boolean()" in z_expr:
                c_type = "boolean"
            elif "z.date()" in z_expr or ".datetime()" in z_expr:
                c_type = "datetime"
            elif ".uuid()" in z_expr:
                c_type = "uuid"
            elif "z.array(" in z_expr:
                c_type = "array"
            elif "z.record(" in z_expr:
                c_type = "json"
            else:
                c_type = "string"

            is_pk = prop_name == "id"
            fields.append(
                CanonicalField(
                    name=prop_name,
                    canonical_type=c_type,
                    original_type=z_expr,
                    required=not is_optional,
                    nullable=is_nullable,
                    primary_key=is_pk,
                    unique=is_pk,
                    indexed=is_pk,
                    field_number=idx,
                )
            )
        entities.append(CanonicalEntity(name=clean_name, fields=fields))

    title = entities[0].name if entities else "TypeScriptSchema"
    return CanonicalSchemaGraph(
        title=title,
        source_format="TYPESCRIPT",
        entities=entities,
    )


def _parse_csv_to_ir(raw_text: str, entity_name: str = "CsvRecord") -> CanonicalSchemaGraph:
    reader = csv.reader(io.StringIO(raw_text.strip()))
    rows = [r for r in reader if any(cell.strip() != "" for cell in r)]
    if not rows:
        return CanonicalSchemaGraph(title=entity_name, source_format="CSV", entities=[])

    header = [h.strip() or f"col_{i + 1}" for i, h in enumerate(rows[0])]
    col_count = len(header)
    col_types: list[set[str]] = [set() for _ in range(col_count)]
    col_nullable: list[bool] = [False for _ in range(col_count)]

    for row in rows[1:]:
        if len(row) != col_count:
            continue
        for c_idx, cell in enumerate(row):
            s = cell.strip()
            if s == "":
                col_nullable[c_idx] = True
            elif s.lower() in ("true", "false"):
                col_types[c_idx].add("boolean")
            elif re.match(r"^-?\d+$", s):
                col_types[c_idx].add("integer")
            elif re.match(r"^-?\d+\.\d+(?:[eE][+-]?\d+)?$", s):
                col_types[c_idx].add("number")
            else:
                col_types[c_idx].add("string")

    fields: list[CanonicalField] = []
    for c_idx, h in enumerate(header):
        tset = col_types[c_idx]
        if not tset:
            c_type: CanonicalScalarType = "string"
        elif len(tset) == 1:
            c_type = next(iter(tset))  # type: ignore[assignment]
        elif tset <= {"integer", "number"}:
            c_type = "number"
        else:
            c_type = "string"

        is_pk = h.lower() == "id" or (c_idx == 0 and h.lower().endswith("_id"))
        fields.append(
            CanonicalField(
                name=h,
                canonical_type=c_type,
                original_type=c_type,
                required=not col_nullable[c_idx],
                nullable=col_nullable[c_idx],
                primary_key=is_pk,
                unique=is_pk,
                indexed=is_pk,
                field_number=c_idx + 1,
            )
        )

    return CanonicalSchemaGraph(
        title=entity_name,
        source_format="CSV",
        entities=[CanonicalEntity(name=entity_name, fields=fields)],
    )


def _parse_wit_type(
    type_expr: str,
    known_records: dict[str, str],
) -> tuple[CanonicalScalarType, bool, bool, str | None, str | None]:
    """Return `(canonical_type, required, nullable, items_type, ref_entity)` for a WIT type expression."""
    t = type_expr.strip()
    required = True
    nullable = False
    if t.startswith("option<") and t.endswith(">"):
        required = False
        nullable = True
        t = t[7:-1].strip()

    if t == "list<u8>":
        return "bytes", required, nullable, None, None
    if t.startswith("list<") and t.endswith(">"):
        inner = t[5:-1].strip()
        if inner in known_records:
            target = known_records[inner]
            return "array", required, nullable, target, target
        inner_c, _, _, _, _ = _parse_wit_type(inner, known_records)
        return "array", required, nullable, inner_c, None
    if t in known_records:
        target = known_records[t]
        return "object", required, nullable, None, target
    if t == "bool":
        return "boolean", required, nullable, None, None
    if t in ("u8", "u16", "u32", "u64", "s8", "s16", "s32", "s64"):
        return "integer", required, nullable, None, None
    if t in ("f32", "f64"):
        return "number", required, nullable, None, None
    if t in ("string", "char"):
        return "string", required, nullable, None, None
    if t.startswith(("tuple<", "result<")) or t == "result":
        return "json", required, nullable, None, None
    return "object", required, nullable, None, None


def _parse_wit_to_ir(raw_text: str) -> CanonicalSchemaGraph:
    no_block = re.sub(r"/\*.*?\*/", "", raw_text, flags=re.DOTALL)
    cleaned = re.sub(r"//.*$", "", no_block, flags=re.MULTILINE)

    title = "WitSchema"
    version = "0.1.0"
    pkg_match = re.search(
        r"\bpackage\s+[a-z][a-z0-9-]*:([a-z][a-z0-9-]*)(?:@([0-9]+\.[0-9]+\.[0-9]+(?:-[a-z0-9.]+)?))?\s*;",
        cleaned,
    )
    if pkg_match:
        title = _to_pascal_case(pkg_match.group(1))
        if pkg_match.group(2):
            version = pkg_match.group(2)

    record_re = re.compile(r"\brecord\s+(%?[A-Za-z0-9_-]+)\s*\{([^}]*)\}", re.MULTILINE | re.DOTALL)
    variant_re = re.compile(r"\bvariant\s+(%?[A-Za-z0-9_-]+)\s*\{([^}]*)\}", re.MULTILINE | re.DOTALL)
    records = record_re.findall(cleaned)
    variants = variant_re.findall(cleaned)
    known_records = {rname: _to_pascal_case(rname.lstrip("%")) for rname, _ in records}
    known_variants: dict[str, list[str]] = {}
    for vname, vbody in variants:
        v_refs: list[str] = []
        for item in vbody.replace("\n", " ").split(","):
            item_s = item.strip()
            if "(" in item_s and item_s.endswith(")"):
                payload = item_s[item_s.index("(") + 1 : -1].strip()
                if payload in known_records:
                    v_refs.append(known_records[payload])
        if v_refs:
            known_variants[vname] = v_refs

    entities: list[CanonicalEntity] = []
    for rec_name, body in records:
        ent_name = known_records[rec_name]
        fields: list[CanonicalField] = []
        # Split top-level comma-separated fields
        entries: list[str] = []
        depth = 0
        cur: list[str] = []
        for ch in body.replace("\n", " "):
            if ch == "<":
                depth += 1
            elif ch == ">":
                depth = max(0, depth - 1)
            if ch == "," and depth == 0:
                item = "".join(cur).strip()
                if item:
                    entries.append(item)
                cur = []
            else:
                cur.append(ch)
        tail = "".join(cur).strip()
        if tail:
            entries.append(tail)

        for idx, entry in enumerate(entries, start=1):
            if ":" not in entry:
                continue
            fname_raw, ftype_raw = entry.split(":", 1)
            fname = _to_snake_case(fname_raw.strip().lstrip("%"))
            ftype = ftype_raw.strip()
            ftype_inner = ftype[7:-1].strip() if ftype.startswith("option<") and ftype.endswith(">") else ftype
            union_refs = list(known_variants.get(ftype_inner, []))
            c_type, is_req, is_null, items_type, ref_entity = _parse_wit_type(ftype, known_records)
            if union_refs:
                c_type = "object"
                ref_entity = None
            if not union_refs and ref_entity is None and fname.endswith("_id") and fname != "id":
                cand = fname[:-3]
                for target in known_records.values():
                    if _normalize_entity_name(target) == _normalize_entity_name(cand):
                        ref_entity = target
                        break
            is_pk = fname == "id" or fname == f"{_to_snake_case(ent_name)}_id"
            fields.append(
                CanonicalField(
                    name=fname,
                    canonical_type=c_type,
                    original_type=ftype,
                    required=is_req,
                    nullable=is_null,
                    primary_key=is_pk,
                    unique=is_pk,
                    indexed=is_pk or ref_entity is not None,
                    items_type=items_type,
                    ref_entity=ref_entity,
                    ref_field="id" if ref_entity else None,
                    union_refs=union_refs,
                    field_number=idx,
                )
            )
        entities.append(CanonicalEntity(name=ent_name, fields=fields))

    if title == "WitSchema" and entities:
        title = entities[0].name
    return CanonicalSchemaGraph(
        title=title,
        version=version,
        source_format="WIT",
        entities=entities,
    )


def parse_schema(source: str | Path, format_id: str | None = None) -> CanonicalSchemaGraph:
    """Parse any of the 8 supported schema formats into a unified `CanonicalSchemaGraph` IR."""
    resolved_format = detect_schema_format(source, format_id)
    raw_text, path_str = load_schema_source(source)

    if resolved_format == "JSON_SCHEMA":
        return _parse_json_schema_to_ir(raw_text)
    if resolved_format == "OPENAPI":
        return _parse_openapi_to_ir(raw_text)
    if resolved_format == "PYDANTIC":
        return _parse_pydantic_to_ir(raw_text)
    if resolved_format == "SQL_DDL":
        return _parse_sql_ddl_to_ir(raw_text)
    if resolved_format == "PROTOBUF":
        return _parse_protobuf_to_ir(raw_text)
    if resolved_format == "TYPESCRIPT":
        return _parse_typescript_to_ir(raw_text)
    if resolved_format == "CSV":
        ent_name = _to_pascal_case(Path(path_str).stem) if path_str else "CsvRecord"
        return _parse_csv_to_ir(raw_text, entity_name=ent_name)
    if resolved_format == "WIT":
        return _parse_wit_to_ir(raw_text)

    raise ValueError(f"Unsupported schema format '{resolved_format}'.")


# ---------------------------------------------------------------------------
# Code & Schema Generators (CanonicalSchemaGraph -> Target Standard)
# ---------------------------------------------------------------------------

_PY_TYPE_MAP: dict[CanonicalScalarType, str] = {
    "integer": "int",
    "number": "float",
    "string": "str",
    "boolean": "bool",
    "bytes": "bytes",
    "datetime": "datetime",
    "date": "date",
    "uuid": "UUID",
    "json": "dict[str, Any]",
    "array": "list[Any]",
    "object": "dict[str, Any]",
}


def _emit_pydantic(graph: CanonicalSchemaGraph) -> str:
    needs_datetime = any(f.canonical_type == "datetime" for e in graph.entities for f in e.fields)
    needs_date = any(f.canonical_type == "date" for e in graph.entities for f in e.fields)
    needs_uuid = any(f.canonical_type == "uuid" for e in graph.entities for f in e.fields)
    needs_any = any(f.canonical_type in ("json", "array", "object") for e in graph.entities for f in e.fields)

    lines: list[str] = ["from __future__ import annotations", ""]
    if needs_datetime or needs_date:
        dt_imports = [x for x, flag in (("date", needs_date), ("datetime", needs_datetime)) if flag]
        lines.append(f"from datetime import {', '.join(dt_imports)}")
    if needs_any:
        lines.append("from typing import Any")
    if needs_uuid:
        lines.append("from uuid import UUID")
    lines.append("from pydantic import BaseModel, ConfigDict, Field")
    lines.append("")

    entity_pascal_map = {e.name: _to_pascal_case(e.name) for e in graph.entities}

    for ent in graph.entities:
        cls_name = entity_pascal_map[ent.name]
        lines.append("")
        lines.append(f"class {cls_name}(BaseModel):")
        if ent.description:
            lines.append(f'    """{ent.description}"""')
            lines.append("")
        lines.append('    model_config = ConfigDict(extra="forbid")')
        lines.append("")

        if not ent.fields:
            lines.append("    pass")
            continue

        for fld in ent.fields:
            if fld.union_refs:
                py_type = " | ".join(entity_pascal_map.get(r, _to_pascal_case(r)) for r in fld.union_refs)
            elif fld.canonical_type == "array":
                inner = fld.items_type or "str"
                if inner in entity_pascal_map:
                    py_type = f"list[{entity_pascal_map[inner]}]"
                else:
                    inner_c = _normalize_scalar_type(inner)
                    py_type = f"list[{_PY_TYPE_MAP.get(inner_c, 'str')}]"
            elif fld.canonical_type == "object" and fld.ref_entity:
                py_type = entity_pascal_map.get(fld.ref_entity, _to_pascal_case(fld.ref_entity))
            else:
                py_type = _PY_TYPE_MAP.get(fld.canonical_type, "str")

            if fld.nullable:
                py_type = f"{py_type} | None"

            field_kwargs: list[str] = []
            if fld.required and fld.default is None:
                field_kwargs.append("...")
            elif fld.default is not None:
                field_kwargs.append(f"default={fld.default!r}")
            else:
                field_kwargs.append("default=None")

            if fld.description:
                field_kwargs.append(f"description={fld.description!r}")

            lines.append(f"    {fld.name}: {py_type} = Field({', '.join(field_kwargs)})")

    return "\n".join(lines).strip() + "\n"


def _canonical_field_to_json_schema(fld: CanonicalField) -> dict[str, Any]:
    type_map: dict[CanonicalScalarType, tuple[str, str | None]] = {
        "integer": ("integer", None),
        "number": ("number", None),
        "string": ("string", None),
        "boolean": ("boolean", None),
        "bytes": ("string", "byte"),
        "datetime": ("string", "date-time"),
        "date": ("string", "date"),
        "uuid": ("string", "uuid"),
        "json": ("object", None),
        "array": ("array", None),
        "object": ("object", None),
    }

    if fld.union_refs:
        branches: list[dict[str, Any]] = [
            {"$ref": f"#/$defs/{_to_pascal_case(r)}"} for r in fld.union_refs
        ]
        if fld.nullable:
            branches.append({"type": "null"})
        prop: dict[str, Any] = {"anyOf": branches}
    elif fld.canonical_type == "object" and fld.ref_entity:
        ref_pascal = _to_pascal_case(fld.ref_entity)
        prop = {"$ref": f"#/$defs/{ref_pascal}"}
    else:
        js_type, js_fmt = type_map.get(fld.canonical_type, ("string", None))
        prop = {"type": [js_type, "null"] if fld.nullable else js_type}
        if js_fmt:
            prop["format"] = js_fmt
        if fld.canonical_type == "array":
            if fld.ref_entity:
                prop["items"] = {"$ref": f"#/$defs/{_to_pascal_case(fld.ref_entity)}"}
            else:
                inner_c = _normalize_scalar_type(fld.items_type or "string")
                inner_js, _ = type_map.get(inner_c, ("string", None))
                prop["items"] = {"type": inner_js}

    if fld.description:
        prop["description"] = fld.description
    if fld.default is not None:
        prop["default"] = fld.default
    if fld.primary_key:
        prop["x-primary-key"] = True
    if fld.ref_entity:
        prop["x-ref-entity"] = _to_pascal_case(fld.ref_entity)
    return prop


def _emit_json_schema(graph: CanonicalSchemaGraph) -> str:
    defs: dict[str, Any] = {}
    for ent in graph.entities:
        ent_name = _to_pascal_case(ent.name)
        props: dict[str, Any] = {}
        req: list[str] = []
        for fld in ent.fields:
            props[fld.name] = _canonical_field_to_json_schema(fld)
            if fld.required:
                req.append(fld.name)
        ent_schema: dict[str, Any] = {
            "type": "object",
            "title": ent_name,
            "properties": props,
            "required": req,
            "additionalProperties": False,
        }
        if ent.description:
            ent_schema["description"] = ent.description
        defs[ent_name] = ent_schema

    if len(graph.entities) == 1:
        only_name = _to_pascal_case(graph.entities[0].name)
        root = {
            "$schema": "https://json-schema.org/draft/2020-12/schema",
            **defs[only_name],
        }
    else:
        primary_name = _to_pascal_case(graph.entities[0].name) if graph.entities else _to_pascal_case(graph.title)
        primary_obj = defs.get(primary_name, {"type": "object", "properties": {}, "required": [], "additionalProperties": False})
        root = {
            "$schema": "https://json-schema.org/draft/2020-12/schema",
            "title": _to_pascal_case(graph.title),
            **primary_obj,
            "$defs": defs,
        }
    return json.dumps(root, indent=2) + "\n"


def _emit_openapi(graph: CanonicalSchemaGraph) -> str:
    schemas: dict[str, Any] = {}
    paths: dict[str, Any] = {}

    for ent in graph.entities:
        ent_name = _to_pascal_case(ent.name)
        props: dict[str, Any] = {}
        req: list[str] = []
        for fld in ent.fields:
            prop = _canonical_field_to_json_schema(fld)
            # Rewrite #/$defs/X to #/components/schemas/X for OpenAPI 3.1
            if "$ref" in prop:
                prop["$ref"] = str(prop["$ref"]).replace("#/$defs/", "#/components/schemas/")
            if "items" in prop and isinstance(prop["items"], dict) and "$ref" in prop["items"]:
                prop["items"]["$ref"] = str(prop["items"]["$ref"]).replace("#/$defs/", "#/components/schemas/")
            if "anyOf" in prop and isinstance(prop["anyOf"], list):
                for br in prop["anyOf"]:
                    if isinstance(br, dict) and "$ref" in br:
                        br["$ref"] = str(br["$ref"]).replace("#/$defs/", "#/components/schemas/")
            props[fld.name] = prop
            if fld.required:
                req.append(fld.name)

        schemas[ent_name] = {
            "type": "object",
            "title": ent_name,
            "properties": props,
            "required": req,
            "additionalProperties": False,
        }

        route_slug = _to_snake_case(ent.name) + "s"
        paths[f"/{route_slug}"] = {
            "get": {
                "operationId": f"list_{route_slug}",
                "summary": f"List {ent_name} records",
                "responses": {
                    "200": {
                        "description": f"Array of {ent_name}",
                        "content": {
                            "application/json": {
                                "schema": {
                                    "type": "array",
                                    "items": {"$ref": f"#/components/schemas/{ent_name}"},
                                }
                            }
                        },
                    }
                },
            },
            "post": {
                "operationId": f"create_{_to_snake_case(ent.name)}",
                "summary": f"Create a new {ent_name}",
                "requestBody": {
                    "required": True,
                    "content": {
                        "application/json": {
                            "schema": {"$ref": f"#/components/schemas/{ent_name}"}
                        }
                    },
                },
                "responses": {
                    "201": {
                        "description": f"Created {ent_name}",
                        "content": {
                            "application/json": {
                                "schema": {"$ref": f"#/components/schemas/{ent_name}"}
                            }
                        },
                    }
                },
            },
        }

    doc = {
        "openapi": "3.1.0",
        "info": {
            "title": graph.title,
            "version": graph.version,
        },
        "paths": paths,
        "components": {
            "schemas": schemas,
        },
    }
    return json.dumps(doc, indent=2) + "\n"


_SQL_TYPE_MAP: dict[CanonicalScalarType, str] = {
    "integer": "INTEGER",
    "number": "REAL",
    "string": "TEXT",
    "boolean": "INTEGER",
    "bytes": "BLOB",
    "datetime": "TEXT",
    "date": "TEXT",
    "uuid": "TEXT",
    "json": "TEXT",
    "array": "TEXT",
    "object": "TEXT",
}


_EXPLICIT_SQL_PK_NAMES: frozenset[str] = frozenset(
    {
        "id",
        "vault_id",
        "batch_id",
        "anchor_id",
        "approval_request_id",
        "receipt_id",
    }
)


def _choose_sql_pk_field(ent: CanonicalEntity) -> str | None:
    """Return explicit identifier column name suitable for PRIMARY KEY, else None (synthesize `row_id`)."""
    for f in ent.fields:
        if f.primary_key and not f.union_refs and f.canonical_type in ("integer", "string", "uuid"):
            if f.required or f.name == "id":
                return f.name
    for f in ent.fields:
        if (
            f.name in _EXPLICIT_SQL_PK_NAMES
            and f.required
            and not f.nullable
            and not f.union_refs
            and f.canonical_type in ("integer", "string", "uuid")
        ):
            return f.name
    return None


def _emit_sql_ddl(graph: CanonicalSchemaGraph) -> str:
    statements: list[str] = []
    index_statements: list[str] = []

    table_cols: dict[str, set[str]] = {}
    table_pk_col: dict[str, str] = {}
    explicit_pks: dict[str, str | None] = {}
    for ent in graph.entities:
        tbl_name = _to_snake_case(ent.name)
        existing_cols = {f.name for f in ent.fields}
        explicit_pk = _choose_sql_pk_field(ent)
        explicit_pks[tbl_name] = explicit_pk
        if explicit_pk is not None:
            table_cols[tbl_name] = existing_cols
            table_pk_col[tbl_name] = explicit_pk
        else:
            synth_pk = "row_id" if "row_id" not in existing_cols else "_row_id"
            table_cols[tbl_name] = existing_cols | {synth_pk}
            table_pk_col[tbl_name] = synth_pk

    for ent in graph.entities:
        tbl_name = _to_snake_case(ent.name)
        col_lines: list[str] = []
        explicit_pk = explicit_pks[tbl_name]

        if explicit_pk is None:
            synth_pk = table_pk_col[tbl_name]
            col_lines.append(f"    {synth_pk} INTEGER PRIMARY KEY")

        for fld in ent.fields:
            sql_type = _SQL_TYPE_MAP.get(fld.canonical_type, "TEXT")
            parts = [f"    {fld.name} {sql_type}"]
            is_pk = fld.name == explicit_pk
            if is_pk:
                parts.append("PRIMARY KEY")
            else:
                if fld.required and not fld.nullable:
                    parts.append("NOT NULL")
                if fld.unique:
                    parts.append("UNIQUE")
            if (
                fld.ref_entity
                and not fld.union_refs
                and fld.canonical_type not in ("array", "object")
            ):
                target_tbl = _to_snake_case(fld.ref_entity)
                if target_tbl in table_pk_col:
                    cand_col = fld.ref_field or "id"
                    target_col = cand_col if cand_col in table_cols[target_tbl] else table_pk_col[target_tbl]
                    parts.append(f"REFERENCES {target_tbl}({target_col})")
                    index_statements.append(
                        f"CREATE INDEX IF NOT EXISTS idx_{tbl_name}_{fld.name} ON {tbl_name}({fld.name});"
                    )
            elif fld.indexed and not is_pk:
                index_statements.append(
                    f"CREATE INDEX IF NOT EXISTS idx_{tbl_name}_{fld.name} ON {tbl_name}({fld.name});"
                )
            col_lines.append(" ".join(parts))

        cols_joined = ",\n".join(col_lines)
        statements.append(f"CREATE TABLE {tbl_name} (\n{cols_joined}\n) STRICT;")

    all_stmts = statements + index_statements
    return "\n\n".join(all_stmts) + "\n"


_PROTO_TYPE_MAP: dict[CanonicalScalarType, str] = {
    "integer": "int64",
    "number": "double",
    "string": "string",
    "boolean": "bool",
    "bytes": "bytes",
    "datetime": "string",
    "date": "string",
    "uuid": "string",
    "json": "string",
    "array": "string",
    "object": "string",
}


def _emit_protobuf(graph: CanonicalSchemaGraph) -> str:
    lines: list[str] = ['syntax = "proto3";', "", f"package {_to_snake_case(graph.title) or 'schema_smith'};", ""]
    entity_pascal_map = {e.name: _to_pascal_case(e.name) for e in graph.entities}

    for ent in graph.entities:
        msg_name = entity_pascal_map[ent.name]
        lines.append(f"message {msg_name} {{")
        next_tag = 1
        for fld in ent.fields:
            if fld.union_refs:
                lines.append(f"  oneof {fld.name}_value {{")
                for uref in fld.union_refs:
                    while 19000 <= next_tag <= 19999:
                        next_tag += 1
                    target_msg = entity_pascal_map.get(uref, _to_pascal_case(uref))
                    case_field = f"{fld.name}_{_to_snake_case(uref)}"
                    lines.append(f"    {target_msg} {case_field} = {next_tag};")
                    next_tag += 1
                lines.append("  }")
                continue
            tag = (
                fld.field_number
                if (fld.field_number and fld.field_number >= next_tag and not (19000 <= fld.field_number <= 19999))
                else next_tag
            )
            while 19000 <= tag <= 19999:
                tag += 1
            next_tag = tag + 1
            if fld.canonical_type == "array":
                if fld.ref_entity:
                    ptype = f"repeated {entity_pascal_map.get(fld.ref_entity, _to_pascal_case(fld.ref_entity))}"
                else:
                    inner_c = _normalize_scalar_type(fld.items_type or "string")
                    ptype = f"repeated {_PROTO_TYPE_MAP.get(inner_c, 'string')}"
            elif fld.canonical_type == "object" and fld.ref_entity:
                target_msg = entity_pascal_map.get(fld.ref_entity, _to_pascal_case(fld.ref_entity))
                prefix = "optional " if (not fld.required or fld.nullable) else ""
                ptype = f"{prefix}{target_msg}"
            else:
                base_p = _PROTO_TYPE_MAP.get(fld.canonical_type, "string")
                prefix = "optional " if (not fld.required or fld.nullable) else ""
                ptype = f"{prefix}{base_p}"
            lines.append(f"  {ptype} {fld.name} = {tag};")
        lines.append("}")
        lines.append("")

    return "\n".join(lines).strip() + "\n"


_TS_TYPE_MAP: dict[CanonicalScalarType, tuple[str, str]] = {
    "integer": ("number", "z.number().int()"),
    "number": ("number", "z.number()"),
    "string": ("string", "z.string()"),
    "boolean": ("boolean", "z.boolean()"),
    "bytes": ("Uint8Array", "z.instanceof(Uint8Array)"),
    "datetime": ("string", "z.string().datetime()"),
    "date": ("string", "z.string().date()"),
    "uuid": ("string", "z.string().uuid()"),
    "json": ("Record<string, unknown>", "z.record(z.string(), z.unknown())"),
    "array": ("unknown[]", "z.array(z.unknown())"),
    "object": ("Record<string, unknown>", "z.record(z.string(), z.unknown())"),
}


def _emit_typescript(graph: CanonicalSchemaGraph) -> str:
    lines: list[str] = ['import { z } from "zod";', ""]
    entity_pascal_map = {e.name: _to_pascal_case(e.name) for e in graph.entities}

    for ent in graph.entities:
        iface_name = entity_pascal_map[ent.name]
        lines.append(f"export interface {iface_name} {{")
        zod_fields: list[str] = []

        for fld in ent.fields:
            if fld.union_refs:
                targets = [entity_pascal_map.get(r, _to_pascal_case(r)) for r in fld.union_refs]
                ts_t = " | ".join(targets)
                zod_t = f"z.union([{', '.join(f'{t}Schema' for t in targets)}])"
            elif fld.canonical_type == "array":
                if fld.ref_entity:
                    target = entity_pascal_map.get(fld.ref_entity, _to_pascal_case(fld.ref_entity))
                    ts_t = f"{target}[]"
                    zod_t = f"z.array({target}Schema)"
                else:
                    inner_c = _normalize_scalar_type(fld.items_type or "string")
                    inner_ts, inner_zod = _TS_TYPE_MAP.get(inner_c, ("string", "z.string()"))
                    ts_t = f"{inner_ts}[]"
                    zod_t = f"z.array({inner_zod})"
            elif fld.canonical_type == "object" and fld.ref_entity:
                target = entity_pascal_map.get(fld.ref_entity, _to_pascal_case(fld.ref_entity))
                ts_t = target
                zod_t = f"{target}Schema"
            else:
                ts_t, zod_t = _TS_TYPE_MAP.get(fld.canonical_type, ("string", "z.string()"))

            opt_mark = "?" if not fld.required else ""
            null_union = " | null" if fld.nullable and fld.required else ""
            lines.append(f"  {fld.name}{opt_mark}: {ts_t}{null_union};")

            if fld.nullable:
                zod_t += ".nullable()"
            if not fld.required:
                zod_t += ".optional()"
            zod_fields.append(f"  {fld.name}: {zod_t},")

        lines.append("}")
        lines.append("")
        lines.append(f"export const {iface_name}Schema = z.object({{")
        lines.extend(zod_fields)
        lines.append("});")
        lines.append("")

    return "\n".join(lines).strip() + "\n"


def _emit_csv(graph: CanonicalSchemaGraph) -> str:
    if not graph.entities:
        return "id\n1\n"
    ent = graph.entities[0]
    headers = [f.name for f in ent.fields]
    sample_vals: list[str] = []
    for f in ent.fields:
        if f.canonical_type == "integer":
            sample_vals.append("1")
        elif f.canonical_type == "number":
            sample_vals.append("1.0")
        elif f.canonical_type == "boolean":
            sample_vals.append("true")
        elif f.canonical_type == "datetime":
            sample_vals.append("2026-01-01T00:00:00Z")
        elif f.canonical_type == "date":
            sample_vals.append("2026-01-01")
        elif f.canonical_type == "uuid":
            sample_vals.append("00000000-0000-0000-0000-000000000001")
        else:
            sample_vals.append(f"sample_{f.name}")
    buf = io.StringIO()
    writer = csv.writer(buf, lineterminator="\n")
    writer.writerow(headers)
    writer.writerow(sample_vals)
    return buf.getvalue()


_WIT_TYPE_MAP: dict[CanonicalScalarType, str] = {
    "integer": "s64",
    "number": "f64",
    "string": "string",
    "boolean": "bool",
    "bytes": "list<u8>",
    "datetime": "string",
    "date": "string",
    "uuid": "string",
    "json": "string",
    "array": "list<string>",
    "object": "string",
}


def _emit_wit(graph: CanonicalSchemaGraph) -> str:
    pkg_name = _to_kebab_case(graph.title, fallback="schema-contract")
    iface_name = _to_wit_ident(f"{pkg_name}-types", fallback="contract-types")
    ver = graph.version if re.match(r"^[0-9]+\.[0-9]+\.[0-9]+(?:-[a-z0-9.]+)?$", graph.version) else "0.1.0"
    entity_kebab_map = {e.name: _to_wit_ident(e.name, fallback="entity") for e in graph.entities}

    lines: list[str] = [
        f"package tanukura:{pkg_name}@{ver};",
        "",
        f"interface {iface_name} {{",
    ]

    if not graph.entities:
        lines.append("  record empty-contract {")
        lines.append("    id: string,")
        lines.append("  }")
    else:
        used_variants: dict[tuple[str, str], str] = {}
        seen_variant_names: set[str] = set()
        variant_defs: list[tuple[str, list[str]]] = []

        for ent in graph.entities:
            rec_name = entity_kebab_map[ent.name]
            for fld in ent.fields:
                if fld.union_refs:
                    base_kebab = _to_kebab_case(fld.name, fallback="field")
                    cand_vname = _to_wit_ident(f"{base_kebab}-value", fallback="union-value")
                    if cand_vname in seen_variant_names:
                        cand_vname = _to_wit_ident(
                            f"{rec_name.lstrip('%')}-{base_kebab}-value",
                            fallback="union-value",
                        )
                    seen_variant_names.add(cand_vname)
                    used_variants[(ent.name, fld.name)] = cand_vname
                    variant_defs.append((cand_vname, fld.union_refs))

        for vname, urefs in variant_defs:
            lines.append(f"  variant {vname} {{")
            for uref in urefs:
                target = entity_kebab_map.get(uref, _to_wit_ident(uref))
                case_name = _to_wit_ident(uref, fallback="case")
                lines.append(f"    {case_name}({target}),")
            lines.append("  }")
            lines.append("")

        for ent in graph.entities:
            rec_name = entity_kebab_map[ent.name]
            lines.append(f"  record {rec_name} {{")
            seen_fnames: set[str] = set()
            for fld in ent.fields:
                fkebab = _to_wit_ident(fld.name, fallback="field")
                if fkebab in seen_fnames:
                    fkebab = f"{fkebab}-{len(seen_fnames) + 1}"
                seen_fnames.add(fkebab)

                if fld.union_refs:
                    wtype = used_variants[(ent.name, fld.name)]
                elif fld.canonical_type == "array":
                    if fld.ref_entity:
                        target = entity_kebab_map.get(fld.ref_entity, _to_wit_ident(fld.ref_entity))
                        wtype = f"list<{target}>"
                    else:
                        inner_c = _normalize_scalar_type(fld.items_type or "string")
                        wtype = f"list<{_WIT_TYPE_MAP.get(inner_c, 'string')}>"
                elif fld.canonical_type == "object" and fld.ref_entity:
                    wtype = entity_kebab_map.get(fld.ref_entity, _to_wit_ident(fld.ref_entity))
                else:
                    wtype = _WIT_TYPE_MAP.get(fld.canonical_type, "string")

                if not fld.required or fld.nullable:
                    wtype = f"option<{wtype}>"
                lines.append(f"    {fkebab}: {wtype},")
            lines.append("  }")
            lines.append("")

    if lines[-1] == "":
        lines.pop()
    lines.append("}")
    return "\n".join(lines) + "\n"


def translate_schema(
    source: str | Path,
    target_format: str,
    *,
    source_format: str | None = None,
    output_path: str | Path | None = None,
) -> dict[str, Any]:
    """Translate any supported schema format into `PYDANTIC`, `JSON_SCHEMA`, `OPENAPI`, `SQL_DDL`, `PROTOBUF`, `TYPESCRIPT`, `CSV`, or `WIT`."""
    target_spec = get_standard_spec(target_format)
    if target_spec is None:
        raise ValueError(f"Unsupported target format '{target_format}'.")

    graph = parse_schema(source, format_id=source_format)
    tgt_id = target_spec.format_id

    if tgt_id == "PYDANTIC":
        rendered = _emit_pydantic(graph)
    elif tgt_id == "JSON_SCHEMA":
        rendered = _emit_json_schema(graph)
    elif tgt_id == "OPENAPI":
        rendered = _emit_openapi(graph)
    elif tgt_id == "SQL_DDL":
        rendered = _emit_sql_ddl(graph)
    elif tgt_id == "PROTOBUF":
        rendered = _emit_protobuf(graph)
    elif tgt_id == "TYPESCRIPT":
        rendered = _emit_typescript(graph)
    elif tgt_id == "CSV":
        rendered = _emit_csv(graph)
    elif tgt_id == "WIT":
        rendered = _emit_wit(graph)
    else:
        raise ValueError(f"Unsupported target format '{tgt_id}'.")

    saved_path: str | None = None
    if output_path is not None:
        out_p = Path(output_path)
        out_p.parent.mkdir(parents=True, exist_ok=True)
        out_p.write_text(rendered, encoding="utf-8")
        saved_path = str(out_p.resolve())

    return {
        "source_format": graph.source_format,
        "target_format": tgt_id,
        "target_standard_id": target_spec.standard_id,
        "entity_count": len(graph.entities),
        "entities": [e.name for e in graph.entities],
        "output_path": saved_path,
        "output": rendered,
    }


def compute_schema_digest(
    source: str | Path,
    format_id: str | None = None,
) -> dict[str, Any]:
    """Compute deterministic canonical SHA-256 contract digests for capability handshake verification."""
    resolved_format = detect_schema_format(source, format_id)
    raw_text, _ = load_schema_source(source)
    graph = parse_schema(raw_text, format_id=resolved_format)

    if resolved_format in ("JSON_SCHEMA", "OPENAPI"):
        parsed_raw = json.loads(raw_text)
        canonical_source_bytes = json.dumps(parsed_raw, sort_keys=True, separators=(",", ":")).encode("utf-8")
    else:
        canonical_source_bytes = raw_text.replace("\r\n", "\n").encode("utf-8")

    ir_canonical = json.dumps(graph.model_dump(mode="json"), sort_keys=True, separators=(",", ":")).encode("utf-8")
    emitted_js = json.loads(_emit_json_schema(graph))
    js_canonical = json.dumps(emitted_js, sort_keys=True, separators=(",", ":")).encode("utf-8")

    return {
        "format_id": resolved_format,
        "title": graph.title,
        "version": graph.version,
        "schema_sha256": hashlib.sha256(canonical_source_bytes).hexdigest(),
        "ir_sha256": hashlib.sha256(ir_canonical).hexdigest(),
        "json_schema_sha256": hashlib.sha256(js_canonical).hexdigest(),
        "entity_count": len(graph.entities),
        "entities": [e.name for e in graph.entities],
    }


# ---------------------------------------------------------------------------
# Cross-Format Semantic Drift & Breaking-Change Differ
# ---------------------------------------------------------------------------

_WIDENING_PAIRS: set[tuple[CanonicalScalarType, CanonicalScalarType]] = {
    ("integer", "number"),
    ("date", "datetime"),
    ("date", "string"),
    ("datetime", "string"),
    ("uuid", "string"),
}

_NARROWING_PAIRS: set[tuple[CanonicalScalarType, CanonicalScalarType]] = {
    ("number", "integer"),
    ("string", "integer"),
    ("string", "number"),
    ("string", "boolean"),
    ("string", "uuid"),
    ("string", "datetime"),
    ("string", "date"),
    ("datetime", "date"),
}


def diff_schemas(
    old_source: str | Path,
    new_source: str | Path,
    *,
    old_format: str | None = None,
    new_format: str | None = None,
) -> SchemaDiffReport:
    """Detect breaking vs non-breaking changes and schema drift across ANY two schema formats."""
    old_graph = parse_schema(old_source, format_id=old_format)
    new_graph = parse_schema(new_source, format_id=new_format)

    old_by_norm = {_normalize_entity_name(e.name): e for e in old_graph.entities}
    new_by_norm = {_normalize_entity_name(e.name): e for e in new_graph.entities}

    # If both graphs have exactly 1 entity and their names differ (e.g. `RootSchema` vs `User`), compare them directly
    if len(old_graph.entities) == 1 and len(new_graph.entities) == 1 and set(old_by_norm) != set(new_by_norm):
        only_old = old_graph.entities[0]
        only_new = new_graph.entities[0]
        shared_key = _normalize_entity_name(only_new.name)
        old_by_norm = {shared_key: only_old}
        new_by_norm = {shared_key: only_new}

    changes: list[SchemaDiffItem] = []

    for norm_name, old_ent in old_by_norm.items():
        display_name = _to_pascal_case(old_ent.name)
        if norm_name not in new_by_norm:
            changes.append(
                SchemaDiffItem(
                    change_type="entity_removed",
                    breaking=True,
                    entity=display_name,
                    old_value=old_ent.name,
                    new_value=None,
                    message=f"Entity '{old_ent.name}' was removed.",
                )
            )
            continue

        new_ent = new_by_norm[norm_name]
        display_name = _to_pascal_case(new_ent.name)
        old_fields = {f.name: f for f in old_ent.fields}
        new_fields = {f.name: f for f in new_ent.fields}

        for fname, old_f in old_fields.items():
            if fname not in new_fields:
                changes.append(
                    SchemaDiffItem(
                        change_type="field_removed",
                        breaking=True,
                        entity=display_name,
                        field=fname,
                        old_value=old_f.canonical_type,
                        new_value=None,
                        message=f"Field '{display_name}.{fname}' ({old_f.canonical_type}) was removed.",
                    )
                )
                continue

            new_f = new_fields[fname]
            # Check type compatibility
            if old_f.canonical_type != new_f.canonical_type:
                pair = (old_f.canonical_type, new_f.canonical_type)
                # Note: in SQLite, datetime/uuid/json are stored as TEXT ("string"), and boolean as INTEGER.
                # Only treat as type change if it isn't a harmless storage representation or if explicitly narrowed/changed.
                if pair in _NARROWING_PAIRS:
                    changes.append(
                        SchemaDiffItem(
                            change_type="type_narrowed",
                            breaking=True,
                            entity=display_name,
                            field=fname,
                            old_value=old_f.canonical_type,
                            new_value=new_f.canonical_type,
                            message=(
                                f"Field '{display_name}.{fname}' type narrowed from "
                                f"`{old_f.canonical_type}` to `{new_f.canonical_type}` (breaking)."
                            ),
                        )
                    )
                elif pair in _WIDENING_PAIRS:
                    changes.append(
                        SchemaDiffItem(
                            change_type="type_widened",
                            breaking=False,
                            entity=display_name,
                            field=fname,
                            old_value=old_f.canonical_type,
                            new_value=new_f.canonical_type,
                            message=(
                                f"Field '{display_name}.{fname}' type widened from "
                                f"`{old_f.canonical_type}` to `{new_f.canonical_type}` (non-breaking)."
                            ),
                        )
                    )
                else:
                    changes.append(
                        SchemaDiffItem(
                            change_type="type_changed",
                            breaking=True,
                            entity=display_name,
                            field=fname,
                            old_value=old_f.canonical_type,
                            new_value=new_f.canonical_type,
                            message=(
                                f"Field '{display_name}.{fname}' incompatible type change from "
                                f"`{old_f.canonical_type}` to `{new_f.canonical_type}` (breaking)."
                            ),
                        )
                    )

            # Check requirement / nullability tightening
            if not old_f.required and new_f.required and new_f.default is None:
                changes.append(
                    SchemaDiffItem(
                        change_type="requirement_tightened",
                        breaking=True,
                        entity=display_name,
                        field=fname,
                        old_value="optional",
                        new_value="required",
                        message=f"Field '{display_name}.{fname}' changed from optional to required without a default (breaking).",
                    )
                )
            elif old_f.required and not new_f.required:
                changes.append(
                    SchemaDiffItem(
                        change_type="requirement_relaxed",
                        breaking=False,
                        entity=display_name,
                        field=fname,
                        old_value="required",
                        new_value="optional",
                        message=f"Field '{display_name}.{fname}' changed from required to optional (non-breaking).",
                    )
                )
            elif old_f.nullable and not new_f.nullable:
                changes.append(
                    SchemaDiffItem(
                        change_type="nullability_tightened",
                        breaking=True,
                        entity=display_name,
                        field=fname,
                        old_value="nullable",
                        new_value="non-nullable",
                        message=f"Field '{display_name}.{fname}' disallowed null values (breaking).",
                    )
                )
            elif not old_f.nullable and new_f.nullable:
                changes.append(
                    SchemaDiffItem(
                        change_type="nullability_relaxed",
                        breaking=False,
                        entity=display_name,
                        field=fname,
                        old_value="non-nullable",
                        new_value="nullable",
                        message=f"Field '{display_name}.{fname}' now allows null values (non-breaking).",
                    )
                )

        # Added fields in new_ent
        for fname, new_f in new_fields.items():
            if fname not in old_fields:
                is_breaking_add = new_f.required and new_f.default is None and not new_f.nullable
                changes.append(
                    SchemaDiffItem(
                        change_type="field_added_required" if is_breaking_add else "field_added_optional",
                        breaking=is_breaking_add,
                        entity=display_name,
                        field=fname,
                        old_value=None,
                        new_value=new_f.canonical_type,
                        message=(
                            f"Added required field '{display_name}.{fname}' ({new_f.canonical_type}) without default (breaking)."
                            if is_breaking_add
                            else f"Added optional/defaulted field '{display_name}.{fname}' ({new_f.canonical_type}) (non-breaking)."
                        ),
                    )
                )

    for norm_name, new_ent in new_by_norm.items():
        if norm_name not in old_by_norm:
            display_name = _to_pascal_case(new_ent.name)
            changes.append(
                SchemaDiffItem(
                    change_type="entity_added",
                    breaking=False,
                    entity=display_name,
                    old_value=None,
                    new_value=new_ent.name,
                    message=f"Added new entity '{new_ent.name}' (non-breaking).",
                )
            )

    breaking_count = sum(1 for c in changes if c.breaking)
    non_breaking_count = sum(1 for c in changes if not c.breaking)
    compatible = breaking_count == 0
    summary = (
        f"Compared {old_graph.source_format} -> {new_graph.source_format}: "
        f"{'COMPATIBLE' if compatible else 'BREAKING DRIFT DETECTED'} "
        f"({breaking_count} breaking, {non_breaking_count} non-breaking changes)."
    )

    return SchemaDiffReport(
        old_format=old_graph.source_format,
        new_format=new_graph.source_format,
        compatible=compatible,
        breaking_count=breaking_count,
        non_breaking_count=non_breaking_count,
        changes=changes,
        summary=summary,
    )


# ---------------------------------------------------------------------------
# In-Memory SQLite `EXPLAIN QUERY PLAN` Full-Table-Scan & Index Recommender
# ---------------------------------------------------------------------------


def _recommend_indexes_for_query(
    query: str,
    scanned_tables: list[str],
    table_columns: dict[str, set[str]],
    alias_to_table: dict[str, str],
) -> list[str]:
    """Recommend exact `CREATE INDEX` statements for tables undergoing full-table scans in `query`."""
    recommendations: list[str] = []
    # Extract candidate columns from WHERE, ON, and ORDER BY clauses
    candidate_cols_by_table: dict[str, list[str]] = {t: [] for t in scanned_tables}

    # Qualified column references like `u.email = ...` or `orders.user_id = ...`
    for prefix, col in re.findall(r"\b([A-Za-z_][A-Za-z0-9_]*)\.([A-Za-z_][A-Za-z0-9_]*)\b", query):
        resolved_tbl = alias_to_table.get(prefix.lower(), prefix.lower())
        for st in scanned_tables:
            if st.lower() == resolved_tbl and col.lower() in table_columns.get(st.lower(), set()):
                if col not in candidate_cols_by_table[st]:
                    candidate_cols_by_table[st].append(col)

    # Unqualified column references in WHERE / ORDER BY / GROUP BY
    clause_tail = ""
    m_clause = re.search(r"\b(?:WHERE|ON|ORDER\s+BY|GROUP\s+BY)\b(.+)$", query, flags=re.IGNORECASE | re.DOTALL)
    if m_clause:
        clause_tail = m_clause.group(1)
    for token in re.findall(r"\b([A-Za-z_][A-Za-z0-9_]*)\b", clause_tail):
        t_low = token.lower()
        if t_low in {"and", "or", "not", "in", "like", "is", "null", "asc", "desc", "by", "order", "group", "limit"}:
            continue
        for st in scanned_tables:
            if t_low in table_columns.get(st.lower(), set()) and token not in candidate_cols_by_table[st]:
                candidate_cols_by_table[st].append(token)

    for st, cols in candidate_cols_by_table.items():
        non_pk_cols = [c for c in cols if c.lower() != "id"] or cols
        if non_pk_cols:
            col_slug = "_".join(c.lower() for c in non_pk_cols[:2])
            col_expr = ", ".join(non_pk_cols[:2])
            stmt = f"CREATE INDEX idx_{st}_{col_slug} ON {st}({col_expr});"
            if stmt not in recommendations:
                recommendations.append(stmt)

    return recommendations


def analyze_sql_query_plan(ddl_sql: str | Path, queries: list[str]) -> dict[str, Any]:
    """Execute DDL in an in-memory `:memory:` SQLite database, run `EXPLAIN QUERY PLAN` on each query,
    detect `SCAN` (full-table scan) vs `SEARCH ... USING INDEX`, and recommend exact `CREATE INDEX` statements.
    """
    raw_ddl, _ = load_schema_source(ddl_sql)
    conn = sqlite3.connect(":memory:")
    query_reports: list[dict[str, Any]] = []
    all_recommendations: list[str] = []
    total_scans = 0

    try:
        conn.executescript(raw_ddl)
        cur = conn.cursor()
        cur.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY rowid"
        )
        tables = [row[0] for row in cur.fetchall()]
        table_columns: dict[str, set[str]] = {}
        for tbl in tables:
            cur.execute(f'PRAGMA table_info("{tbl}")')
            table_columns[tbl.lower()] = {str(r[1]).lower() for r in cur.fetchall()}

        for q in queries:
            q_clean = q.strip()
            if not q_clean:
                continue

            # Map table aliases in FROM / JOIN clauses
            alias_to_table: dict[str, str] = {t.lower(): t.lower() for t in tables}
            for tbl_tok, alias_tok in re.findall(
                r"\b(?:FROM|JOIN)\s+([A-Za-z_][A-Za-z0-9_]*)(?:\s+(?:AS\s+)?([A-Za-z_][A-Za-z0-9_]*))?",
                q_clean,
                flags=re.IGNORECASE,
            ):
                if alias_tok and alias_tok.upper() not in {"ON", "WHERE", "JOIN", "LEFT", "INNER", "ORDER", "GROUP"}:
                    alias_to_table[alias_tok.lower()] = tbl_tok.lower()

            cur.execute(f"EXPLAIN QUERY PLAN {q_clean}")
            plan_rows = cur.fetchall()
            steps: list[str] = []
            scanned_tables: list[str] = []
            uses_index = False
            has_full_table_scan = False

            for prow in plan_rows:
                detail = str(prow[-1])
                steps.append(detail)
                if "USING INDEX" in detail or "USING COVERING INDEX" in detail or "USING INTEGER PRIMARY KEY" in detail:
                    uses_index = True
                if re.search(r"\bSCAN\b", detail) and "USING INDEX" not in detail and "COVERING INDEX" not in detail:
                    has_full_table_scan = True
                    m_tbl = re.search(r"\bSCAN\s+(?:TABLE\s+)?([A-Za-z_][A-Za-z0-9_]*)", detail)
                    if m_tbl:
                        raw_t = m_tbl.group(1)
                        resolved_t = alias_to_table.get(raw_t.lower(), raw_t)
                        for real_t in tables:
                            if real_t.lower() == resolved_t.lower() and real_t not in scanned_tables:
                                scanned_tables.append(real_t)

            recs: list[str] = []
            if has_full_table_scan:
                total_scans += 1
                recs = _recommend_indexes_for_query(q_clean, scanned_tables or tables, table_columns, alias_to_table)
                for r in recs:
                    if r not in all_recommendations:
                        all_recommendations.append(r)

            query_reports.append(
                {
                    "query": q_clean,
                    "plan_steps": steps,
                    "has_full_table_scan": has_full_table_scan,
                    "uses_index": uses_index,
                    "scanned_tables": scanned_tables,
                    "recommended_indexes": recs,
                }
            )
    finally:
        conn.close()

    return {
        "tables": tables,
        "query_count": len(query_reports),
        "full_table_scan_count": total_scans,
        "all_indexed": total_scans == 0,
        "queries": query_reports,
        "recommended_indexes": all_recommendations,
    }
