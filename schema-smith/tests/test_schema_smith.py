"""Comprehensive test suite for Schema Smith (`schema-smith`)."""

from __future__ import annotations

import importlib.util
import io
import json
from pathlib import Path

from PIL import Image
from typer.testing import CliRunner

from schema_smith import (
    SCHEMA_STANDARDS_REGISTRY,
    analyze_sql_query_plan,
    detect_schema_format,
    diff_schemas,
    get_standard_spec,
    get_toolset,
    install_into_code_puppy,
    parse_schema,
    render_schema_er_diagram,
    schema_diff,
    schema_render_diagram,
    schema_sql_query_plan,
    schema_standards_info,
    schema_translate,
    schema_validate,
    translate_schema,
    validate_schema,
)
from schema_smith.cli import app
from schema_smith.code_puppy_plugin import handle_schema_command

runner = CliRunner()

SAMPLE_SQL_DDL = """
CREATE TABLE users (
    id INTEGER PRIMARY KEY,
    email TEXT NOT NULL UNIQUE,
    full_name TEXT NOT NULL,
    score REAL DEFAULT 0.0,
    is_active INTEGER NOT NULL DEFAULT 1
) STRICT;

CREATE TABLE orders (
    id INTEGER PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id),
    amount REAL NOT NULL,
    status TEXT NOT NULL
) STRICT;

CREATE INDEX idx_orders_user_id ON orders(user_id);
"""

SAMPLE_PYDANTIC_CODE = """
from __future__ import annotations
from pydantic import BaseModel, ConfigDict, Field


class User(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: int = Field(..., description="Primary key")
    email: str = Field(...)
    full_name: str = Field(...)
    score: float = Field(default=0.0)
    is_active: bool = Field(default=True)


class Order(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: int = Field(...)
    user_id: int = Field(...)
    amount: float = Field(...)
    status: str = Field(...)
"""

SAMPLE_PROTOBUF = """
syntax = "proto3";

package commerce;

message User {
  int64 id = 1;
  string email = 2;
  string full_name = 3;
  optional double score = 4;
}

message Order {
  int64 id = 1;
  int64 user_id = 2;
  double amount = 3;
  string status = 4;
}
"""

SAMPLE_TYPESCRIPT = """
import { z } from "zod";

export interface User {
  id: number;
  email: string;
  full_name: string;
  score?: number;
}

export const UserSchema = z.object({
  id: z.number().int(),
  email: z.string(),
  full_name: z.string(),
  score: z.number().optional(),
});
"""

SAMPLE_CSV = """id,email,score,is_active
1,alice@example.com,98.5,true
2,bob@example.com,87.0,false
3,carol@example.com,,true
"""


def test_standards_registry_covers_all_7_specifications() -> None:
    expected = {"JSON_SCHEMA", "OPENAPI", "PYDANTIC", "SQL_DDL", "PROTOBUF", "TYPESCRIPT", "CSV"}
    assert set(SCHEMA_STANDARDS_REGISTRY.keys()) == expected
    for fmt_id in expected:
        spec = get_standard_spec(fmt_id)
        assert spec is not None
        assert spec.format_id == fmt_id
        assert len(spec.structural_rules) >= 3
        assert spec.to_dict()["format_id"] == fmt_id

    # Check alias resolution
    assert get_standard_spec("oas").format_id == "OPENAPI"
    assert get_standard_spec("proto3").format_id == "PROTOBUF"
    assert get_standard_spec("zod").format_id == "TYPESCRIPT"
    assert get_standard_spec("sqlite").format_id == "SQL_DDL"


def test_validate_all_7_formats_valid_and_invalid() -> None:
    # 1. JSON_SCHEMA valid & invalid
    valid_js = json.dumps(
        {
            "$schema": "https://json-schema.org/draft/2020-12/schema",
            "title": "Customer",
            "type": "object",
            "properties": {
                "id": {"type": "integer"},
                "email": {"type": "string", "format": "email"},
            },
            "required": ["id", "email"],
            "additionalProperties": False,
        }
    )
    rep_js = validate_schema(valid_js)
    assert rep_js.format_id == "JSON_SCHEMA"
    assert rep_js.valid is True
    assert rep_js.entity_count == 1
    assert rep_js.field_count == 2

    invalid_js = json.dumps(
        {
            "type": "not_a_valid_type",
            "properties": {"id": {"type": "integer"}},
            "required": ["id", "id", "ghost_field"],
            "definitions": {},
        }
    )
    rep_js_bad = validate_schema(invalid_js, format_id="JSON_SCHEMA")
    assert rep_js_bad.valid is False
    codes_js = {f.code for f in rep_js_bad.findings}
    assert "JSON_SCHEMA_INVALID_TYPE" in codes_js
    assert "JSON_SCHEMA_DUPLICATE_REQUIRED" in codes_js
    assert "JSON_SCHEMA_LEGACY_DEFINITIONS" in codes_js

    # 2. OPENAPI valid & invalid
    valid_oas = json.dumps(
        {
            "openapi": "3.1.0",
            "info": {"title": "Orders API", "version": "1.0.0"},
            "paths": {
                "/orders": {
                    "get": {
                        "operationId": "list_orders",
                        "responses": {"200": {"description": "OK"}},
                    }
                }
            },
            "components": {
                "schemas": {
                    "Order": {
                        "type": "object",
                        "properties": {"id": {"type": "integer"}, "total": {"type": "number"}},
                        "required": ["id", "total"],
                        "additionalProperties": False,
                    }
                }
            },
        }
    )
    rep_oas = validate_schema(valid_oas)
    assert rep_oas.format_id == "OPENAPI"
    assert rep_oas.valid is True
    assert rep_oas.entity_count == 1

    invalid_oas = json.dumps(
        {
            "openapi": "2.0",
            "info": {"title": ""},
            "paths": {
                "orders_no_slash": {
                    "get": {"operationId": "dup_op", "responses": {"999": {"description": "Bad"}}},
                    "post": {"operationId": "dup_op", "responses": {}},
                }
            },
        }
    )
    rep_oas_bad = validate_schema(invalid_oas, format_id="OPENAPI")
    assert rep_oas_bad.valid is False
    codes_oas = {f.code for f in rep_oas_bad.findings}
    assert "OPENAPI_INVALID_PATH_KEY" in codes_oas
    assert "OPENAPI_DUPLICATE_OPERATION_ID" in codes_oas
    assert "OPENAPI_INVALID_STATUS_CODE" in codes_oas

    # 3. PYDANTIC valid & invalid
    rep_py = validate_schema(SAMPLE_PYDANTIC_CODE)
    assert rep_py.format_id == "PYDANTIC"
    assert rep_py.valid is True
    assert rep_py.entity_count == 2
    assert rep_py.entities == ["User", "Order"]

    invalid_py = """
from pydantic import BaseModel, validator

class LegacyUser(BaseModel):
    untyped_field = 123
    tags: list[str] = []

    class Config:
        extra = "forbid"

    @validator("tags")
    def check_tags(cls, v):
        return v
"""
    rep_py_bad = validate_schema(invalid_py, format_id="PYDANTIC")
    assert rep_py_bad.valid is False
    codes_py = {f.code for f in rep_py_bad.findings}
    assert "PYDANTIC_UNTYPED_FIELD" in codes_py
    assert "PYDANTIC_V1_CLASS_CONFIG" in codes_py
    assert "PYDANTIC_V1_VALIDATOR_DECORATOR" in codes_py
    assert "PYDANTIC_MUTABLE_DEFAULT" in codes_py

    # 4. SQL_DDL valid & invalid
    rep_sql = validate_schema(SAMPLE_SQL_DDL)
    assert rep_sql.format_id == "SQL_DDL"
    assert rep_sql.valid is True
    assert rep_sql.entity_count == 2

    invalid_sql = """
CREATE TABLE items (
    name TEXT,
    category_id INTEGER REFERENCES missing_categories(id)
);
"""
    rep_sql_bad = validate_schema(invalid_sql, format_id="SQL_DDL")
    assert rep_sql_bad.valid is False
    codes_sql = {f.code for f in rep_sql_bad.findings}
    assert "SQL_DDL_BROKEN_FOREIGN_KEY_TABLE" in codes_sql
    assert "SQL_DDL_MISSING_PRIMARY_KEY" in codes_sql
    assert "SQL_DDL_UNINDEXED_FOREIGN_KEY" in codes_sql

    # 5. PROTOBUF valid & invalid
    rep_pb = validate_schema(SAMPLE_PROTOBUF)
    assert rep_pb.format_id == "PROTOBUF"
    assert rep_pb.valid is True
    assert rep_pb.entity_count == 2

    invalid_pb = """
syntax = "proto3";
message BadMsg {
  int64 a = 1;
  string b = 1;
  string reserved_hit = 19500;
}
"""
    rep_pb_bad = validate_schema(invalid_pb, format_id="PROTOBUF")
    assert rep_pb_bad.valid is False
    codes_pb = {f.code for f in rep_pb_bad.findings}
    assert "PROTOBUF_DUPLICATE_FIELD_NUMBER" in codes_pb
    assert "PROTOBUF_RESERVED_TAG_RANGE" in codes_pb

    # 6. TYPESCRIPT valid & invalid
    rep_ts = validate_schema(SAMPLE_TYPESCRIPT)
    assert rep_ts.format_id == "TYPESCRIPT"
    assert rep_ts.valid is True
    assert rep_ts.entity_count == 1

    invalid_ts = """
export interface Broken {
  id: number;
  id: string;
  payload: any;
}
"""
    rep_ts_bad = validate_schema(invalid_ts, format_id="TYPESCRIPT")
    assert rep_ts_bad.valid is False
    codes_ts = {f.code for f in rep_ts_bad.findings}
    assert "TYPESCRIPT_DUPLICATE_PROPERTY" in codes_ts
    assert "TYPESCRIPT_EXPLICIT_ANY" in codes_ts

    # 7. CSV valid & invalid
    rep_csv = validate_schema(SAMPLE_CSV)
    assert rep_csv.format_id == "CSV"
    assert rep_csv.valid is True
    assert rep_csv.field_count == 4
    assert rep_csv.metadata["columns"]["id"]["type"] == "integer"
    assert rep_csv.metadata["columns"]["score"]["nullable"] is True

    invalid_csv = "id,id,name\n1,2\n"
    rep_csv_bad = validate_schema(invalid_csv, format_id="CSV")
    assert rep_csv_bad.valid is False
    codes_csv = {f.code for f in rep_csv_bad.findings}
    assert "CSV_DUPLICATE_HEADER_NAME" in codes_csv
    assert "CSV_RAGGED_ROW_LENGTH" in codes_csv


def test_any_to_any_translation_roundtrip_pipeline(tmp_path: Path) -> None:
    # Chain: SQL_DDL -> PYDANTIC -> JSON_SCHEMA -> OPENAPI -> PROTOBUF -> TYPESCRIPT -> SQL_DDL
    py_res = translate_schema(SAMPLE_SQL_DDL, "PYDANTIC", output_path=tmp_path / "models.py")
    assert py_res["source_format"] == "SQL_DDL"
    assert py_res["target_format"] == "PYDANTIC"
    assert "class Users(BaseModel):" in py_res["output"]
    assert validate_schema(py_res["output"], format_id="PYDANTIC").valid is True

    js_res = translate_schema(py_res["output"], "JSON_SCHEMA", output_path=tmp_path / "schema.json")
    assert js_res["target_format"] == "JSON_SCHEMA"
    assert validate_schema(js_res["output"], format_id="JSON_SCHEMA").valid is True

    oas_res = translate_schema(js_res["output"], "OPENAPI", output_path=tmp_path / "openapi.json")
    assert oas_res["target_format"] == "OPENAPI"
    assert validate_schema(oas_res["output"], format_id="OPENAPI").valid is True

    pb_res = translate_schema(oas_res["output"], "PROTOBUF", output_path=tmp_path / "schema.proto")
    assert pb_res["target_format"] == "PROTOBUF"
    assert validate_schema(pb_res["output"], format_id="PROTOBUF").valid is True

    ts_res = translate_schema(pb_res["output"], "TYPESCRIPT", output_path=tmp_path / "schema.ts")
    assert ts_res["target_format"] == "TYPESCRIPT"
    assert "export interface" in ts_res["output"]
    assert "z.object({" in ts_res["output"]
    assert validate_schema(ts_res["output"], format_id="TYPESCRIPT").valid is True

    sql_back = translate_schema(ts_res["output"], "SQL_DDL", output_path=tmp_path / "roundtrip.sql")
    assert sql_back["target_format"] == "SQL_DDL"
    assert validate_schema(sql_back["output"], format_id="SQL_DDL").valid is True

    # Also test CSV -> PYDANTIC and PYDANTIC -> CSV
    csv_to_py = translate_schema(SAMPLE_CSV, "PYDANTIC")
    assert validate_schema(csv_to_py["output"], format_id="PYDANTIC").valid is True
    py_to_csv = translate_schema(csv_to_py["output"], "CSV")
    assert validate_schema(py_to_csv["output"], format_id="CSV").valid is True


def test_cross_format_diff_sql_ddl_vs_pydantic() -> None:
    # Compare SQL `users` & `orders` against a drifted Pydantic model where:
    # - `orders.status` is removed (breaking: field_removed)
    # - `users.score` is narrowed from REAL (number) to int (integer) (breaking: type_narrowed)
    # - `users.tier` is added as a required field without default (breaking: field_added_required)
    # - `users.nickname` is added as an optional field (non-breaking: field_added_optional)
    drifted_pydantic = """
from pydantic import BaseModel, ConfigDict, Field


class User(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: int = Field(...)
    email: str = Field(...)
    full_name: str = Field(...)
    score: int = Field(default=0)
    is_active: int = Field(default=1)
    tier: str = Field(...)
    nickname: str | None = Field(default=None)


class Order(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: int = Field(...)
    user_id: int = Field(...)
    amount: float = Field(...)
"""
    report = diff_schemas(SAMPLE_SQL_DDL, drifted_pydantic)
    assert report.old_format == "SQL_DDL"
    assert report.new_format == "PYDANTIC"
    assert report.compatible is False
    assert report.breaking_count >= 3
    assert report.non_breaking_count >= 1

    change_types = {(c.entity, c.field, c.change_type, c.breaking) for c in report.changes}
    assert ("Order", "status", "field_removed", True) in change_types
    assert ("User", "score", "type_narrowed", True) in change_types
    assert ("User", "tier", "field_added_required", True) in change_types
    assert ("User", "nickname", "field_added_optional", False) in change_types


def test_explain_query_plan_detects_full_table_scan_and_recommends_index() -> None:
    unindexed_ddl = """
CREATE TABLE customers (
    id INTEGER PRIMARY KEY,
    email TEXT NOT NULL,
    region TEXT NOT NULL
) STRICT;
"""
    queries = ["SELECT * FROM customers WHERE region = 'APAC'"]
    plan_before = analyze_sql_query_plan(unindexed_ddl, queries)
    assert plan_before["full_table_scan_count"] == 1
    assert plan_before["all_indexed"] is False
    assert plan_before["queries"][0]["has_full_table_scan"] is True
    assert any("CREATE INDEX idx_customers_region ON customers(region);" in r for r in plan_before["recommended_indexes"])

    # Apply the recommended index and re-run EXPLAIN QUERY PLAN
    indexed_ddl = unindexed_ddl + "\n" + "\n".join(plan_before["recommended_indexes"])
    plan_after = analyze_sql_query_plan(indexed_ddl, queries)
    assert plan_after["full_table_scan_count"] == 0
    assert plan_after["all_indexed"] is True
    assert plan_after["queries"][0]["has_full_table_scan"] is False
    assert plan_after["queries"][0]["uses_index"] is True


def test_render_schema_er_diagram_png_visual_feedback(tmp_path: Path) -> None:
    out_png = tmp_path / "er_preview.png"
    res = render_schema_er_diagram(SAMPLE_SQL_DDL, width=960, save_preview_path=out_png)
    assert out_png.exists()
    assert res["entity_count"] == 2
    assert res["field_count"] == 9
    assert res["relationship_count"] == 1
    assert res["relationships"][0] == {
        "from_entity": "orders",
        "from_field": "user_id",
        "to_entity": "users",
        "to_field": "id",
    }
    assert "users" in res["entity_boxes"]
    assert "orders" in res["entity_boxes"]

    png_bytes = res["png_bytes"]
    assert png_bytes.startswith(b"\x89PNG\r\n\x1a\n")
    img = Image.open(io.BytesIO(png_bytes))
    assert img.width == 960
    assert img.height >= 320


def test_code_puppy_plugin_toolset_and_uc_installer(tmp_path: Path) -> None:
    # 1. Test FunctionToolset creation
    toolset = get_toolset()
    assert toolset.id == "schema_smith"

    # 2. Test direct plugin tools
    std_info = schema_standards_info("PROTOBUF")
    assert std_info["found"] is True
    assert std_info["standard"]["format_id"] == "PROTOBUF"

    val_res = schema_validate(SAMPLE_PROTOBUF)
    assert val_res["valid"] is True

    tr_res = schema_translate(SAMPLE_PROTOBUF, "JSON_SCHEMA")
    assert tr_res["target_format"] == "JSON_SCHEMA"

    diff_res = schema_diff(SAMPLE_PROTOBUF, SAMPLE_TYPESCRIPT)
    assert "compatible" in diff_res

    plan_res = schema_sql_query_plan(SAMPLE_SQL_DDL, ["SELECT * FROM orders WHERE user_id = 1"])
    assert plan_res["all_indexed"] is True

    diag_res = schema_render_diagram(SAMPLE_SQL_DDL, save_preview_path=str(tmp_path / "plugin_er.png"))
    assert (tmp_path / "plugin_er.png").exists()
    assert diag_res is not None

    # 3. Test `/schema` slash command handler
    help_text = handle_schema_command([])
    assert "/schema validate" in help_text
    cmd_std = json.loads(handle_schema_command(["standards", "SQL_DDL"]))
    assert cmd_std["found"] is True

    # 4. Test Universal Constructor (UC) tool installation & dynamic execution
    install_res = install_into_code_puppy(target_dir=tmp_path / "bento_uc")
    assert install_res["installed"] is True
    uc_path = Path(install_res["uc_tool_path"])
    assert uc_path.exists()

    spec = importlib.util.spec_from_file_location("bento_schema_smith_uc", uc_path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    assert mod.TOOL_META["name"] == "schema_smith"
    assert mod.TOOL_META["namespace"] == "bento"

    uc_out = mod.schema_smith(action="validate", source=SAMPLE_SQL_DDL)
    assert uc_out["valid"] is True

    uc_diag = mod.schema_smith(
        action="diagram",
        source=SAMPLE_SQL_DDL,
        output_path=str(tmp_path / "uc_er.png"),
    )
    assert uc_diag["png_byte_length"] > 500
    assert (tmp_path / "uc_er.png").exists()


def test_cli_commands(tmp_path: Path) -> None:
    sql_file = tmp_path / "schema.sql"
    sql_file.write_text(SAMPLE_SQL_DDL, encoding="utf-8")

    r_std = runner.invoke(app, ["standards", "--json"])
    assert r_std.exit_code == 0
    assert "JSON_SCHEMA" in r_std.stdout

    r_val = runner.invoke(app, ["validate", str(sql_file)])
    assert r_val.exit_code == 0

    out_py = tmp_path / "generated_models.py"
    r_tr = runner.invoke(app, ["translate", str(sql_file), "PYDANTIC", "-o", str(out_py)])
    assert r_tr.exit_code == 0
    assert out_py.exists()

    r_diff = runner.invoke(app, ["diff", str(sql_file), str(out_py)])
    assert r_diff.exit_code == 0

    out_er = tmp_path / "cli_er.png"
    r_diag = runner.invoke(app, ["diagram", str(sql_file), "-o", str(out_er)])
    assert r_diag.exit_code == 0
    assert out_er.exists()

    assert detect_schema_format(sql_file) == "SQL_DDL"
    assert len(parse_schema(sql_file).entities) == 2
