"""Comprehensive test suite for Schema Smith (`schema-smith`)."""

from __future__ import annotations

import importlib.util
import io
import json
import sqlite3
from pathlib import Path

from PIL import Image
from typer.testing import CliRunner

from schema_smith import (
    SCHEMA_STANDARDS_REGISTRY,
    analyze_sql_query_plan,
    compute_schema_digest,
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


def test_standards_registry_covers_all_8_specifications() -> None:
    expected = {"JSON_SCHEMA", "OPENAPI", "PYDANTIC", "SQL_DDL", "PROTOBUF", "TYPESCRIPT", "CSV", "WIT"}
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
    assert get_standard_spec("wasm_wit").format_id == "WIT"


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


def test_wit_validation_translation_digest_and_strict_semver(tmp_path: Path) -> None:
    sample_wit = """
package tanukura:vault@0.1.0;

interface vault-types {
  record verify-request {
    artifact-uri: string,
    expected-sha256: string,
    max-bytes: option<u64>,
  }
}
"""
    assert detect_schema_format(sample_wit) == "WIT"
    rep_wit = validate_schema(sample_wit)
    assert rep_wit.format_id == "WIT"
    assert rep_wit.valid is True
    assert rep_wit.entities == ["verify-request"]

    bad_wit = """
package BadPkg;
interface BadName {
  record BadRec {
    BadField: unknown_type,
    BadField: string,
  }
}
"""
    rep_bad = validate_schema(bad_wit, format_id="WIT")
    assert rep_bad.valid is False
    codes = {f.code for f in rep_bad.findings}
    assert "WIT_INVALID_PACKAGE_SYNTAX" in codes
    assert "WIT_INVALID_IDENTIFIER" in codes
    assert "WIT_DUPLICATE_FIELD" in codes
    assert "WIT_INVALID_TYPE" in codes

    # JSON_SCHEMA -> WIT -> PROTOBUF / TYPESCRIPT / SQL_DDL roundtrip
    js_in = json.dumps(
        {
            "$schema": "https://json-schema.org/draft/2020-12/schema",
            "title": "VaultRequest",
            "type": "object",
            "properties": {
                "id": {"type": "string"},
                "expected_sha256": {"type": "string"},
                "retries": {"type": "integer"},
            },
            "required": ["id", "expected_sha256"],
            "additionalProperties": False,
        }
    )
    wit_res = translate_schema(js_in, "WIT", output_path=tmp_path / "vault.wit")
    assert wit_res["target_format"] == "WIT"
    assert validate_schema(wit_res["output"], format_id="WIT").valid is True

    for tgt in ("PROTOBUF", "TYPESCRIPT", "SQL_DDL", "JSON_SCHEMA"):
        out = translate_schema(tmp_path / "vault.wit", tgt)
        assert validate_schema(out["output"], format_id=tgt).valid is True

    # Digest determinism (formatted vs compact JSON produce identical canonical SHA-256)
    d1 = compute_schema_digest(js_in)
    d2 = compute_schema_digest(json.dumps(json.loads(js_in)))
    assert d1["schema_sha256"] == d2["schema_sha256"]
    assert d1["ir_sha256"] == d2["ir_sha256"]
    assert len(d1["schema_sha256"]) == 64

    r_dig = runner.invoke(app, ["digest", str(tmp_path / "vault.wit")])
    assert r_dig.exit_code == 0
    assert d1["ir_sha256"] != ""

    # --strict-semver exits 1 on breaking diff, 0 on compatible diff
    f_old = tmp_path / "old.json"
    f_new_ok = tmp_path / "new_ok.json"
    f_new_bad = tmp_path / "new_bad.json"
    f_old.write_text(js_in, encoding="utf-8")
    new_ok = json.loads(js_in)
    new_ok["properties"]["note"] = {"type": "string"}
    f_new_ok.write_text(json.dumps(new_ok), encoding="utf-8")
    new_bad = json.loads(js_in)
    del new_bad["properties"]["expected_sha256"]
    new_bad["required"] = ["id"]
    f_new_bad.write_text(json.dumps(new_bad), encoding="utf-8")

    r_ok = runner.invoke(app, ["diff", str(f_old), str(f_new_ok), "--strict-semver"])
    assert r_ok.exit_code == 0
    r_bad = runner.invoke(app, ["diff", str(f_old), str(f_new_bad), "--strict-semver"])
    assert r_bad.exit_code == 1


def test_tanukura_spec_contracts_compile_and_validate_end_to_end() -> None:
    suite_src = Path(__file__).resolve().parents[3] / "tanukura-bento-suite" / "src"
    for spec_dir in (suite_src / "tanukura_spec", suite_src / "tanukura_bento" / "spec"):
        schemas_dir = spec_dir / "schemas"
        compiled_dir = spec_dir / "compiled"
        schema_files = sorted(schemas_dir.glob("*.schema.json"))
        assert len(schema_files) >= 6

        for sf in schema_files:
            name = sf.name.replace(".schema.json", "")
            rep = validate_schema(sf, format_id="JSON_SCHEMA")
            assert rep.valid is True, f"{sf.name}: {rep.findings}"
            dig = compute_schema_digest(sf, format_id="JSON_SCHEMA")
            assert len(dig["schema_sha256"]) == 64

            for sub, fmt, ext in (
                ("proto3", "PROTOBUF", ".proto"),
                ("zod", "TYPESCRIPT", ".ts"),
                ("sqlite_strict", "SQL_DDL", ".sql"),
                ("wit", "WIT", ".wit"),
            ):
                artifact = compiled_dir / sub / f"{name}{ext}"
                assert artifact.exists(), f"Missing compiled artifact {artifact}"
                art_rep = validate_schema(artifact, format_id=fmt)
                assert art_rep.valid is True, f"{artifact.name}: {art_rep.findings}"


def test_schema_smith_unions_array_refs_wit_keywords_and_sqlite_pk_fixes() -> None:
    suite_src = Path(__file__).resolve().parents[3] / "tanukura-bento-suite" / "src"
    schemas_dir = suite_src / "tanukura_spec" / "schemas"

    # 1. anyOf multi-$ref union preservation on VaultPort
    vault_schema = schemas_dir / "vault_port.schema.json"
    vault_proto = translate_schema(vault_schema, "PROTOBUF")["output"]
    assert "oneof request_value {" in vault_proto
    assert "oneof response_value {" in vault_proto
    for req_type in (
        "VaultVerifyWeightRequest",
        "VaultMapZeroCopyRequest",
        "VaultResolveArtifactRequest",
        "VaultListModelsRequest",
    ):
        assert req_type in vault_proto
    assert validate_schema(vault_proto, format_id="PROTOBUF").valid is True

    vault_ts = translate_schema(vault_schema, "TYPESCRIPT")["output"]
    assert (
        "VaultVerifyWeightRequest | VaultMapZeroCopyRequest | VaultResolveArtifactRequest | VaultListModelsRequest"
        in vault_ts
    )
    assert "z.union([VaultVerifyWeightRequestSchema, VaultMapZeroCopyRequestSchema" in vault_ts
    assert validate_schema(vault_ts, format_id="TYPESCRIPT").valid is True

    vault_wit = translate_schema(vault_schema, "WIT")["output"]
    assert "variant request-value {" in vault_wit
    assert "variant response-value {" in vault_wit
    assert validate_schema(vault_wit, format_id="WIT").valid is True

    # 2. anyOf array-of-$ref InTotoSubject preservation on ExecutionReceipt
    receipt_schema = schemas_dir / "execution_receipt.schema.json"
    receipt_proto = translate_schema(receipt_schema, "PROTOBUF")["output"]
    assert "repeated InTotoSubject subject =" in receipt_proto
    receipt_ts = translate_schema(receipt_schema, "TYPESCRIPT")["output"]
    assert "InTotoSubject[]" in receipt_ts
    assert "z.array(InTotoSubjectSchema)" in receipt_ts
    receipt_wit = translate_schema(receipt_schema, "WIT")["output"]
    assert "subject: option<list<in-toto-subject>>" in receipt_wit

    # 3. WIT %type reserved keyword escaping & unescaped keyword rejection
    assert "%type: option<string>" in receipt_wit
    assert validate_schema(receipt_wit, format_id="WIT").valid is True

    unescaped_kw_wit = """
package tanukura:kwtest@0.1.0;

interface kwtest-types {
  record sample {
    type: string,
    record: string,
  }
}
"""
    kw_rep = validate_schema(unescaped_kw_wit, format_id="WIT")
    assert kw_rep.valid is False
    assert any(f.code == "WIT_RESERVED_KEYWORD" for f in kw_rep.findings)

    # 4. SQLite surrogate row_id PK and multi-row inserts on execution_receipt & cartridge_manifest
    receipt_sql = translate_schema(receipt_schema, "SQL_DDL")["output"]
    assert "row_id INTEGER PRIMARY KEY" in receipt_sql
    assert "_type TEXT PRIMARY KEY" not in receipt_sql
    assert "alg TEXT PRIMARY KEY" not in receipt_sql

    manifest_sql = translate_schema(schemas_dir / "cartridge_manifest.schema.json", "SQL_DDL")["output"]
    assert "apiVersion TEXT PRIMARY KEY" not in manifest_sql

    for ddl in (receipt_sql, manifest_sql):
        conn = sqlite3.connect(":memory:")
        try:
            conn.execute("PRAGMA foreign_keys=ON;")
            conn.executescript(ddl)
            if "execution_receipt" in ddl:
                for i in range(2):
                    conn.execute(
                        "INSERT INTO execution_receipt (_type, cartridge_id, seq) VALUES (?, ?, ?)",
                        ("https://in-toto.io/Statement/v1", "model-mapper", i),
                    )
                    conn.execute(
                        "INSERT INTO signature_entry (alg, kid, jws) VALUES (?, ?, ?)",
                        ("EdDSA", f"kid-{i}", f"jws-{i}"),
                    )
                assert conn.execute("SELECT COUNT(*) FROM execution_receipt").fetchone()[0] == 2
                assert conn.execute("SELECT COUNT(*) FROM signature_entry").fetchone()[0] == 2
            else:
                for i in range(2):
                    conn.execute(
                        "INSERT INTO cartridge_manifest (apiVersion, kind, metadata) VALUES (?, ?, ?)",
                        ("tanukura.dev/v1", "Cartridge", json.dumps({"id": f"c-{i}"})),
                    )
                assert conn.execute("SELECT COUNT(*) FROM cartridge_manifest").fetchone()[0] == 2
        finally:
            conn.close()

