<div align="center">

<a href="https://github.com/tanukura">
  <img src="docs/assets/tanukura-bento-shield.svg" alt="Tanukura Bento Suite v0.0.1" width="328" />
</a>

<br />

# Schema Smith (`schema-smith`)

**Standards-Governed Universal Schema Validation, Any-to-Any Translation, Cross-Format Semantic Drift Diffing, SQLite `EXPLAIN QUERY PLAN` Analyzer, and Entity-Relationship (ER) Visual-Feedback Studio for Code Puppy &amp; Tanukura Bento**

<p>
  <a href="https://github.com/tanukura"><img src="https://img.shields.io/badge/Tanukura-Bento_v0.0.1-BA2F1D?style=flat" alt="Tanukura Bento v0.0.1" /></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/License-MIT-0EA5E9?style=flat" alt="License MIT" /></a>
  <a href="DESIGN.md"><img src="https://img.shields.io/badge/Docs-DESIGN.md-10B981?style=flat" alt="Design Doc" /></a>
  <img src="https://img.shields.io/badge/Engine-Zero_Ports_%2B_Zero_Daemons-06B6D4?style=flat" alt="Zero Ports + Zero Daemons" />
  <img src="https://img.shields.io/badge/Standards-ISO_%C2%B7_IETF_%C2%B7_W3C_%C2%B7_NIST_%C2%B7_Ecma-8B5CF6?style=flat" alt="Standards Governed" />
  <img src="https://img.shields.io/badge/Agentic-Code_Puppy_%2B_Pax_Plugin-F59E0B?style=flat" alt="Code Puppy + Pax Plugin" />
</p>

</div>

Zero ports. Zero daemons. Zero background servers. Pure in-process Python 3.12+ library, strict `pydantic` v2 intermediate representation, `pydantic-ai` `FunctionToolset`, Typer CLI (`schema-smith` / `ssmith`), and Code Puppy Universal Constructor (`bento.schema_smith`) installer.

---

## Governed Standards Registry (`SCHEMA_STANDARDS_REGISTRY`)

| Format ID | Organizing Body | Official Specification | Validated Clauses & Guarantees |
| :--- | :--- | :--- | :--- |
| `JSON_SCHEMA` | IETF / JSON Schema Org | Draft 2020-12 (`draft-bhutton-json-schema-01`) | `$schema` dialect, `type`, `properties`, `required` uniqueness & declaration, `$defs`, `additionalProperties` |
| `OPENAPI` | Linux Foundation / OAI | OpenAPI Specification `3.1.0` | `openapi: "3.1.x"`, `info.title`/`version`, `paths`, unique `operationId`, valid HTTP response codes, `components.schemas` |
| `PYDANTIC` | Pydantic / PyPA Typing | Pydantic v2 (`BaseModel`, `Field`, `ConfigDict`) | Python 3.12 AST parsing, `BaseModel` subclasses, PEP 484 type annotations, mutable default protection, v1 deprecation checks |
| `SQL_DDL` | ISO/IEC JTC 1/SC 32 & SQLite | ISO/IEC 9075 SQL / SQLite3 `STRICT` DDL | In-memory SQLite3 DDL execution, `PRIMARY KEY` presence, `REFERENCES` foreign-key integrity, FK index coverage, `EXPLAIN QUERY PLAN` scan detection |
| `PROTOBUF` | CNCF / Google Protobuf | Protocol Buffers `proto3` | `syntax = "proto3";`, `message` blocks, field tag uniqueness, reserved implementation tag range (`19000..19999`) |
| `TYPESCRIPT` | ECMA-262 / Microsoft & Zod | TypeScript 5.x `interface` + Zod `z.object` | `interface` / `type` / `z.object` contracts, unique property keys, explicit types, `any` detection |
| `CSV` | IETF | RFC 4180 (`text/csv`) | Header non-empty uniqueness, uniform record column count, per-column scalar type & nullability inference |

---

## Key Capabilities

1. **Universal Any-to-Any Schema Translation (`translate_schema`)**
   Parse any of the 7 governed schema formats into a unified `CanonicalSchemaGraph` IR and emit clean, standards-compliant targets:
   - `PYDANTIC` — Python 3.12+ `from pydantic import BaseModel, ConfigDict, Field` models
   - `JSON_SCHEMA` — Draft 2020-12 JSON Schema with `$defs` and `additionalProperties: false`
   - `OPENAPI` — OpenAPI 3.1.0 specification with `components.schemas` and REST CRUD path stubs
   - `SQL_DDL` — ISO/IEC 9075 / SQLite `CREATE TABLE ... STRICT;` + covering `CREATE INDEX` statements
   - `PROTOBUF` — `syntax = "proto3";` `.proto` messages
   - `TYPESCRIPT` — TypeScript `export interface` + `zod` `z.object({...})` contracts
2. **Cross-Format Semantic Drift & Breaking-Change Differ (`diff_schemas`)**
   Compare schemas **across different formats** (e.g. comparing a SQL `CREATE TABLE users` directly against a Python Pydantic `class User(BaseModel)` or OpenAPI 3.1 spec). Automatically normalizes table/model naming (`users` <-> `User`) and flags removed fields, type narrowing, newly required fields without defaults, and tightened nullability.
3. **In-Memory SQLite `EXPLAIN QUERY PLAN` Full-Table-Scan Analyzer (`analyze_sql_query_plan`)**
   Executes SQL DDL inside an isolated `:memory:` SQLite instance, runs `EXPLAIN QUERY PLAN` on target queries, flags `SCAN` (full-table scans) vs `SEARCH ... USING INDEX`, and generates exact `CREATE INDEX` remediation statements.
4. **Pillow ER & Type Contract Diagram Visual Feedback (`render_schema_er_diagram`)**
   Renders a dark-mode Entity-Relationship (ER) PNG diagram showing entity cards, field names, normalized types, `[PK]` / `[FK]` / `[REQ]` / `[OPT]` badges, and orthogonal foreign-key connector arrows.

---

## CLI Quick Start (`schema-smith` / `ssmith`)

### 1. Make `schema-smith` &amp; `ssmith` runnable from any directory (e.g. `PS F:\>`)
```powershell
# Install globally onto your PATH (~/.local/bin) as an editable uv tool (one-time setup):
uv tool install --python 3.13 --editable "<path-to-tanukura-tools>\schema-smith" --force

# Or run from any folder without global install using --project:
uv run --project "<path-to-tanukura-tools>" schema-smith standards
```

### 2. Core CLI Commands
```powershell
# List all 7 governed schema specifications (or use short alias `ssmith`)
schema-smith standards

# Validate any schema against its governing specification
schema-smith validate schema.sql
schema-smith validate openapi.json --format OPENAPI

# Translate SQL DDL -> Pydantic v2, OpenAPI 3.1, Protobuf proto3, or TypeScript + Zod
schema-smith translate schema.sql PYDANTIC -o models.py
schema-smith translate models.py OPENAPI -o openapi.json

# Diff a SQL DDL file directly against a Pydantic BaseModel file for drift
schema-smith diff schema.sql models.py

# Run EXPLAIN QUERY PLAN to catch full-table scans and recommend indexes
schema-smith query-plan schema.sql "SELECT * FROM orders WHERE user_id = 42"

# Render an Entity-Relationship (ER) diagram PNG
schema-smith diagram schema.sql -o er-diagram.png

# Install the bento.schema_smith Universal Constructor tool into Code Puppy
schema-smith install-code-puppy
```

---

## License

Licensed under the **MIT License (`MIT`)**. See [LICENSE](LICENSE).
