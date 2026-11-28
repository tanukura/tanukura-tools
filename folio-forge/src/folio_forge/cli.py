"""Typer CLI for Folio Forge (`folio-forge` / `fforge`)."""

from __future__ import annotations

import json
from pathlib import Path

import typer
from rich.console import Console
from rich.table import Table

from folio_forge.code_puppy_plugin import folio_standards_info, install_into_code_puppy
from folio_forge.engine import convert_document, create_document, inspect_document, redline_diff
from folio_forge.standards import DOCUMENT_STANDARDS_REGISTRY, validate_document_standard
from folio_forge.visual_feedback import render_document_contact_sheet

app = typer.Typer(
    name="folio-forge",
    help="Standards-governed universal document studio & multi-page visual contact-sheet verifier.",
    no_args_is_help=True,
)
console = Console()


@app.command("standards")
def cmd_standards(
    format_id: str | None = typer.Argument(None, help="Optional format ID or extension (PDF, DOCX, XLSX, PPTX, ODT, EPUB, MARKDOWN)."),
    as_json: bool = typer.Option(False, "--json", help="Emit raw JSON."),
) -> None:
    """List governing standards bodies and structural compliance rules for supported document formats."""
    info = folio_standards_info(format_id)
    if as_json or format_id:
        console.print_json(data=info)
        return

    tbl = Table(title="Folio Forge Canonical Document Standards Registry")
    tbl.add_column("Format ID", style="bold cyan")
    tbl.add_column("Extensions", style="green")
    tbl.add_column("Maintaining Body", style="magenta")
    tbl.add_column("Governing Standards", style="yellow")
    for fmt, spec in DOCUMENT_STANDARDS_REGISTRY.items():
        tbl.add_row(
            fmt,
            ", ".join(spec.extensions),
            spec.maintaining_body,
            "; ".join(spec.standard_ids),
        )
    console.print(tbl)


@app.command("validate")
def cmd_validate(
    source_path: str = typer.Argument(..., help="Path to document to validate."),
    format_hint: str | None = typer.Option(None, "--format", "-f", help="Optional explicit format ID hint."),
) -> None:
    """Validate a document against its governing specification."""
    report = validate_document_standard(source_path, format_hint=format_hint)
    console.print_json(data=report.model_dump())
    if not report.valid:
        raise typer.Exit(code=1)


@app.command("inspect")
def cmd_inspect(
    source_path: str = typer.Argument(..., help="Path to document to inspect."),
) -> None:
    """Inspect document headings, paragraphs, tables, metadata, pagination, and structural warnings."""
    report = inspect_document(source_path)
    console.print_json(data=report.model_dump())


@app.command("create")
def cmd_create(
    output_path: str = typer.Argument(..., help="Output path (.docx, .xlsx, .pptx, .odt, .epub, .pdf, .md)."),
    title: str = typer.Option("Untitled Document", "--title", "-t", help="Document title."),
    author: str = typer.Option("Tanukura", "--author", "-a", help="Document author."),
    sections_json: str | None = typer.Option(None, "--sections-json", "-s", help="JSON array of section objects."),
) -> None:
    """Create a standards-compliant document in any supported format."""
    sections = json.loads(sections_json) if sections_json else None
    res = create_document(output_path, title=title, author=author, sections=sections)
    console.print_json(data=res)


@app.command("convert")
def cmd_convert(
    source_path: str = typer.Argument(..., help="Source document path."),
    output_path: str = typer.Argument(..., help="Target document path."),
) -> None:
    """Convert structured sections, paragraphs, and tables between any supported document formats."""
    res = convert_document(source_path, output_path)
    console.print_json(data=res)


@app.command("redline")
def cmd_redline(
    doc_a: str = typer.Argument(..., help="First document path."),
    doc_b: str = typer.Argument(..., help="Second document path."),
) -> None:
    """Compare two documents across formats and output a structured redline diff report."""
    rep = redline_diff(doc_a, doc_b)
    console.print_json(data=rep.model_dump())


@app.command("contact-sheet")
def cmd_contact_sheet(
    source_path: str = typer.Argument(..., help="Document path to render."),
    output_path: str | None = typer.Option(None, "--output", "-o", help="Output PNG path for contact sheet."),
    max_pages: int = typer.Option(4, "--max-pages", help="Maximum pages to render."),
    page_width: int = typer.Option(420, "--page-width", help="Width per page sheet in pixels."),
    page_height: int = typer.Option(594, "--page-height", help="Height per page sheet in pixels."),
) -> None:
    """Render a multi-page visual contact-sheet PNG with margin guides and overflow/orphan badges."""
    out = output_path or str(Path(source_path).with_suffix(".contact-sheet.png"))
    res = render_document_contact_sheet(
        source_path,
        max_pages=max_pages,
        page_width=page_width,
        page_height=page_height,
        save_preview_path=out,
    )
    res.pop("png_bytes", None)
    console.print_json(data=res)


@app.command("install-puppy")
def cmd_install_puppy(
    target_dir: str | None = typer.Option(None, "--target-dir", help="Optional custom target directory for UC tool."),
) -> None:
    """Install Folio Forge Universal Constructor (`bento.folio_forge`) tool into Code Puppy."""
    res = install_into_code_puppy(target_dir=target_dir)
    console.print_json(data=res)


if __name__ == "__main__":
    app()
