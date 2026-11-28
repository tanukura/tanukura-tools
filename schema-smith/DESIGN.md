<p align="left">
  <img src="docs/assets/tanukura-bento-shield.svg" alt="Tanukura Bento Suite" width="328" height="64" />
</p>

# Schema Smith — Architecture & Design Specification

## 1. Design Philosophy

AI coding agents frequently work across polyglot data boundaries: SQL migrations (`CREATE TABLE`), backend domain models (`pydantic.BaseModel`), REST contracts (`OpenAPI 3.1` / `JSON Schema 2020-12`), RPC wire definitions (`Protobuf proto3`), frontend validators (`TypeScript` + `Zod`), and tabular datasets (`RFC 4180 CSV`).

**Schema Smith** eliminates contract drift across these 7 boundaries through a pure in-process, zero-daemon architecture:

```mermaid
flowchart LR
    subgraph Inputs["7 Governed Input Formats"]
        JS["JSON_SCHEMA (Draft 2020-12)"]
        OAS["OPENAPI (OAI 3.1.0)"]
        PY["PYDANTIC (v2 AST)"]
        SQL["SQL_DDL (ISO 9075 / SQLite)"]
        PB["PROTOBUF (proto3)"]
        TS["TYPESCRIPT (Interface + Zod)"]
        CSV["CSV (IETF RFC 4180)"]
    end

    IR["CanonicalSchemaGraph IR\n(CanonicalEntity + CanonicalField)"]

    subgraph Engines["Core Engines"]
        VAL["Standards Validator\n(SchemaValidationReport)"]
        TR["Any-to-Any Translator\n(translate_schema)"]
        DIFF["Cross-Format Drift Differ\n(diff_schemas)"]
        EQP["SQLite :memory: EXPLAIN QUERY PLAN\n(analyze_sql_query_plan)"]
        ER["Pillow ER Diagram Renderer\n(render_schema_er_diagram)"]
    end

    Inputs --> IR
    IR --> VAL
    IR --> TR
    IR --> DIFF
    SQL --> EQP
    IR --> ER
```

---

## 2. Canonical Intermediate Representation (`CanonicalSchemaGraph`)

Defined in `src/schema_smith/engine.py` using strict Pydantic v2 models (`ConfigDict(extra="forbid")`):

- **`CanonicalField`**:
  - `name`: Field, property, or column identifier.
  - `canonical_type`: One of 11 normalized types (`integer`, `number`, `string`, `boolean`, `bytes`, `datetime`, `date`, `uuid`, `json`, `array`, `object`).
  - `required`, `nullable`, `primary_key`, `unique`, `indexed`, `default`, `description`.
  - `items_type`: Element type when `canonical_type == "array"`.
  - `ref_entity` / `ref_field`: Foreign-key or `$ref` target entity and column for relationship graphing and DDL generation.
  - `field_number`: Deterministic Protobuf tag number (validated outside `19000..19999`).
- **`CanonicalEntity`**:
  - `name`, `description`, ordered `fields: list[CanonicalField]`, and `indexes: list[str]`.
- **`CanonicalSchemaGraph`**:
  - `title`, `version`, `source_format`, `entities: list[CanonicalEntity]`, and `metadata`.

---

## 3. Cross-Format Entity & Type Matching (`diff_schemas`)

When comparing schemas across formats (for example, `SQL_DDL` vs `PYDANTIC`):
1. Table and class identifiers are normalized via `_normalize_entity_name` (`users` -> `user`, `User` -> `user`, `order_items` -> `order_item`, `OrderItem` -> `order_item`).
2. Each change is classified into a `SchemaDiffItem` with `breaking: bool`:
   - **Breaking**: `entity_removed`, `field_removed`, `field_added_required` (without default), `type_narrowed` (e.g. `number -> integer`, `string -> integer`), `type_changed`, `requirement_tightened`, `nullability_tightened`.
   - **Non-Breaking**: `entity_added`, `field_added_optional`, `type_widened` (`integer -> number`), `requirement_relaxed`, `nullability_relaxed`.

---

## 4. In-Memory SQLite `EXPLAIN QUERY PLAN` Analyzer

`analyze_sql_query_plan(ddl_sql, queries)` executes the schema inside an ephemeral `:memory:` SQLite3 connection and inspects `EXPLAIN QUERY PLAN` for each query:
- Detects `SCAN <table_name>` steps that lack a covering index.
- Parses qualified (`alias.col`) and unqualified filter/join/sort columns against `PRAGMA table_info` and recommends exact `CREATE INDEX idx_<table>_<cols> ON <table>(<cols>);` statements.

---

## 5. Visual-Feedback ER Diagram Engine (`render_schema_er_diagram`)

Using `Pillow`, Schema Smith renders a dark-mode (`#09090B`) blueprint canvas with:
- Header banner showing schema title, source standard, entity count, field count, and badge legend.
- Multi-column responsive entity cards with `[PK]` (gold), `[FK]` (cyan), `[REQ]` (emerald), and `[OPT]` (zinc) badges.
- Orthogonal 3-segment connector lines with arrowheads linking `[FK]` fields to their referenced entity cards.
- Wrapped in `pydantic_ai.ToolReturn` + `BinaryContent(media_type="image/png")` when invoked from a multimodal Code Puppy agent.
