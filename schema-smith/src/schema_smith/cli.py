"""Typer CLI (`schema-smith` / `ssmith`) for Schema Smith."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Annotated

import typer
from rich.console import Console
from rich.table import Table

from schema_smith.code_puppy_plugin import install_into_code_puppy, tool_schema_standards_info
from schema_smith.engine import (
    analyze_sql_query_plan,
    compute_schema_digest,
    diff_schemas,
    translate_schema,
)
from schema_smith.standards import SCHEMA_STANDARDS_REGISTRY, validate_schema
from schema_smith.visual_feedback import render_schema_er_diagram

app = typer.Typer(
    name="schema-smith",
    help="Standards-governed schema validator, any-to-any translator, cross-format differ, SQLite EXPLAIN QUERY PLAN analyzer, and ER diagram engine.",
    no_args_is_help=True,
)
console = Console()


@app.command("standards")
def cmd_standards(
    format_id: Annotated[
        str | None,
        typer.Argument(help="Optional format ID (e.g. JSON_SCHEMA, SQL_DDL, PROTOBUF)."),
    ] = None,
    as_json: Annotated[bool, typer.Option("--json", help="Emit JSON output.")] = False,
) -> None:
    """Inspect the 8 governing schema standards and normative rules."""
    if as_json or format_id:
        info = tool_schema_standards_info(format_id)
        console.print_json(json.dumps(info))
        return

    table = Table(title="Schema Smith Governing Standards Registry")
    table.add_column("Format ID", style="cyan bold")
    table.add_column("Organizing Body", style="magenta")
    table.add_column("Standard ID", style="green")
    table.add_column("Extensions")
    for spec in SCHEMA_STANDARDS_REGISTRY.values():
        table.add_row(
            spec.format_id,
            spec.organizing_body,
            spec.standard_id,
            ", ".join(spec.file_extensions),
        )
    console.print(table)


@app.command("validate")
def cmd_validate(
    source: Annotated[str, typer.Argument(help="Path to schema file or raw schema text.")],
    format_id: Annotated[str | None, typer.Option("--format", "-f", help="Explicit format ID.")] = None,
    query: Annotated[
        list[str] | None,
        typer.Option("--query", "-q", help="Optional SQL SELECT queries for EXPLAIN QUERY PLAN."),
    ] = None,
) -> None:
    """Validate a schema against its organizing body's specification."""
    report = validate_schema(source, format_id=format_id, sample_queries=query)
    console.print_json(report.model_dump_json(indent=2))
    if not report.valid:
        raise typer.Exit(code=1)


@app.command("translate")
def cmd_translate(
    source: Annotated[str, typer.Argument(help="Path to input schema file or raw schema text.")],
    target_format: Annotated[
        str,
        typer.Argument(help="Target format (PYDANTIC, JSON_SCHEMA, OPENAPI, SQL_DDL, PROTOBUF, TYPESCRIPT, CSV, WIT)."),
    ],
    source_format: Annotated[str | None, typer.Option("--from", "-f", help="Explicit source format ID.")] = None,
    output: Annotated[Path | None, typer.Option("--output", "-o", help="Destination file path.")] = None,
) -> None:
    """Translate any schema format into another governed format."""
    res = translate_schema(
        source,
        target_format,
        source_format=source_format,
        output_path=output,
    )
    if output:
        console.print(
            f"[green]Translated {res['source_format']} -> {res['target_format']}:[/green] {res['output_path']}"
        )
    else:
        typer.echo(res["output"], nl=False)


@app.command("diff")
def cmd_diff(
    old_source: Annotated[str, typer.Argument(help="Baseline schema path or text.")],
    new_source: Annotated[str, typer.Argument(help="Updated schema path or text.")],
    old_format: Annotated[
        str | None, typer.Option("--old-format", help="Explicit format for baseline schema.")
    ] = None,
    new_format: Annotated[
        str | None, typer.Option("--new-format", help="Explicit format for updated schema.")
    ] = None,
    strict_semver: Annotated[
        bool,
        typer.Option("--strict-semver", help="Exit with non-zero code (1) if breaking changes are detected."),
    ] = False,
) -> None:
    """Detect breaking vs non-breaking changes and drift across any two schema formats."""
    report = diff_schemas(old_source, new_source, old_format=old_format, new_format=new_format)
    console.print_json(report.model_dump_json(indent=2))
    if strict_semver and not report.compatible:
        raise typer.Exit(code=1)


@app.command("digest")
def cmd_digest(
    source: Annotated[str, typer.Argument(help="Path to schema file or raw schema text.")],
    format_id: Annotated[str | None, typer.Option("--format", "-f", help="Explicit format ID.")] = None,
) -> None:
    """Compute deterministic canonical SHA-256 digests for capability handshake verification."""
    res = compute_schema_digest(source, format_id=format_id)
    console.print_json(json.dumps(res, indent=2))


@app.command("query-plan")
def cmd_query_plan(
    ddl_sql: Annotated[str, typer.Argument(help="Path to SQL DDL file or raw CREATE TABLE script.")],
    query: Annotated[list[str], typer.Argument(help="One or more SQL SELECT queries to analyze.")],
) -> None:
    """Run in-memory SQLite EXPLAIN QUERY PLAN to catch full-table scans and recommend indexes."""
    res = analyze_sql_query_plan(ddl_sql, query)
    console.print_json(json.dumps(res, indent=2))


@app.command("diagram")
def cmd_diagram(
    source: Annotated[str, typer.Argument(help="Path to schema file or raw schema text.")],
    output: Annotated[
        str,
        typer.Option("--output", "-o", help="Destination PNG path."),
    ] = "schema-er.png",
    source_format: Annotated[str | None, typer.Option("--format", "-f", help="Explicit format ID.")] = None,
    width: Annotated[int, typer.Option("--width", "-w", help="Canvas width in pixels.")] = 960,
) -> None:
    """Render an Entity-Relationship (ER) & Type Contract Diagram PNG."""
    res = render_schema_er_diagram(
        source,
        source_format=source_format,
        width=width,
        save_preview_path=Path(output),
    )
    res.pop("png_bytes", None)
    console.print_json(json.dumps(res, indent=2))


@app.command("install-code-puppy")
def cmd_install_code_puppy(
    target_dir: Annotated[Path | None, typer.Option("--target-dir", help="Custom UC tools directory.")] = None,
) -> None:
    """Install the `bento.schema_smith` Universal Constructor tool into Code Puppy."""
    res = install_into_code_puppy(target_dir=target_dir)
    console.print_json(json.dumps(res, indent=2))


if __name__ == "__main__":
    app()
