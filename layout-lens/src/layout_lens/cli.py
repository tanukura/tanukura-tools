"""Typer CLI for Layout Lens (`layout-lens` / `llens`)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Annotated

import typer
from rich.console import Console
from rich.table import Table

from layout_lens.code_puppy_plugin import install_into_code_puppy
from layout_lens.engine import (
    audit_html_accessibility_and_layout,
    audit_layout_boxes,
    audit_tui_ansi_screen,
    compute_wcag_contrast,
)
from layout_lens.standards import (
    LAYOUT_STANDARDS_REGISTRY,
    get_layout_standard_spec,
)
from layout_lens.visual_feedback import render_layout_heatmap

app = typer.Typer(
    name="layout-lens",
    help=(
        "Layout Lens — Standards-governed UI layout collision, viewport overflow, "
        "WCAG 2.2 contrast, WAI-ARIA 1.2 accessibility, and ECMA-48 TUI visual heatmap engine."
    ),
    no_args_is_help=True,
)
console = Console()


@app.command("standards")
def cmd_standards(
    standard_id: Annotated[
        str | None,
        typer.Argument(help="Optional standard ID (WCAG_22, WAI_ARIA, HTML_LIVING, CSS_BOX_GRID, ECMA_48_TUI)"),
    ] = None,
    as_json: Annotated[bool, typer.Option("--json", help="Emit raw JSON")] = False,
) -> None:
    """List governing bodies, formulas, and invariants for supported UI layout & accessibility standards."""
    if standard_id:
        spec = get_layout_standard_spec(standard_id)
        if spec is None:
            console.print(f"[red]Unknown layout standard:[/red] {standard_id}")
            raise typer.Exit(code=1)
        console.print_json(data=spec.to_dict())
        return

    if as_json:
        console.print_json(data={k: v.to_dict() for k, v in LAYOUT_STANDARDS_REGISTRY.items()})
        return

    table = Table(title="Layout Lens · Canonical UI Layout & Accessibility Standards Registry")
    table.add_column("Standard ID", style="cyan bold")
    table.add_column("Category", style="magenta")
    table.add_column("Maintaining Body", style="green")
    table.add_column("Official Specifications", style="white")
    for std_key, spec in LAYOUT_STANDARDS_REGISTRY.items():
        table.add_row(
            std_key,
            spec.category,
            spec.maintaining_body,
            ", ".join(spec.standard_ids[:2]),
        )
    console.print(table)


@app.command("contrast")
def cmd_contrast(
    fg_color: Annotated[str, typer.Argument(help="Foreground CSS color (e.g. '#777777', 'rgb(120,120,120)')")],
    bg_color: Annotated[str, typer.Argument(help="Background CSS color (e.g. '#FFFFFF', '#18181B')")],
    font_size: Annotated[float, typer.Option("--font-size", "-s", help="Font size in CSS pixels")] = 16.0,
    bold: Annotated[bool, typer.Option("--bold", "-b", help="Whether text is bold")] = False,
) -> None:
    """Compute W3C WCAG 2.2 relative luminance, contrast ratio, AA/AAA status, and auto-remediated hex color."""
    res = compute_wcag_contrast(fg_color, bg_color, font_size_px=font_size, bold=bold)
    console.print_json(data=res.model_dump(mode="json"))


@app.command("audit-html")
def cmd_audit_html(
    source: Annotated[str, typer.Argument(help="Path to HTML file or raw HTML markup")],
    viewport_width: Annotated[int, typer.Option("--width", "-w")] = 1280,
    viewport_height: Annotated[int, typer.Option("--height", "-h")] = 800,
    heatmap_out: Annotated[
        Path | None,
        typer.Option("-o", "--heatmap", help="Optional path to save visual diagnostic heatmap PNG"),
    ] = None,
) -> None:
    """Audit HTML & CSS against WHATWG HTML, W3C WAI-ARIA 1.2, WCAG 2.2 contrast/target-size, and 2D box collisions."""
    rep = audit_html_accessibility_and_layout(
        source,
        viewport_width=viewport_width,
        viewport_height=viewport_height,
    )
    if heatmap_out is not None:
        render_layout_heatmap(
            rep,
            mode="html",
            viewport_width=viewport_width,
            viewport_height=viewport_height,
            save_preview_path=heatmap_out,
        )
    console.print_json(data=rep.model_dump(mode="json"))
    if not rep.passed:
        raise typer.Exit(code=1)


@app.command("audit-boxes")
def cmd_audit_boxes(
    boxes_source: Annotated[str, typer.Argument(help="Path to JSON file or raw JSON list of UI box dicts")],
    viewport_width: Annotated[int, typer.Option("--width", "-w")] = 1280,
    viewport_height: Annotated[int, typer.Option("--height", "-h")] = 800,
    heatmap_out: Annotated[
        Path | None,
        typer.Option("-o", "--heatmap", help="Optional path to save visual diagnostic heatmap PNG"),
    ] = None,
) -> None:
    """Audit explicit UI layout boxes for pairwise collisions, viewport overflow, 24x24 target sizes, and WCAG contrast."""
    s = boxes_source.strip()
    if s.startswith("["):
        boxes_data = json.loads(s)
    else:
        boxes_data = json.loads(Path(s).read_text(encoding="utf-8"))

    rep = audit_layout_boxes(
        boxes_data,
        viewport_width=viewport_width,
        viewport_height=viewport_height,
    )
    if heatmap_out is not None:
        render_layout_heatmap(
            rep,
            mode="boxes",
            viewport_width=viewport_width,
            viewport_height=viewport_height,
            save_preview_path=heatmap_out,
        )
    console.print_json(data=rep.model_dump(mode="json"))
    if not rep.passed:
        raise typer.Exit(code=1)


@app.command("audit-tui")
def cmd_audit_tui(
    ansi_source: Annotated[str, typer.Argument(help="Path to ANSI capture file or raw ANSI text")],
    cols: Annotated[int, typer.Option("--cols", "-c")] = 80,
    rows: Annotated[int, typer.Option("--rows", "-r")] = 24,
    heatmap_out: Annotated[
        Path | None,
        typer.Option("-o", "--heatmap", help="Optional path to save visual TUI character grid heatmap PNG"),
    ] = None,
) -> None:
    """Audit an ECMA-48 / ANSI X3.64 terminal screen for CJK/emoji display width overflow, contrast, and box corners."""
    rep = audit_tui_ansi_screen(ansi_source, cols=cols, rows=rows)
    if heatmap_out is not None:
        render_layout_heatmap(rep, mode="tui", cols=cols, rows=rows, save_preview_path=heatmap_out)
    console.print_json(data=rep.model_dump(mode="json"))
    if not rep.passed:
        raise typer.Exit(code=1)


@app.command("heatmap")
def cmd_heatmap(
    source: Annotated[str, typer.Argument(help="Input file path or inline markup/JSON")],
    output: Annotated[Path, typer.Option("-o", "--output", help="Output PNG path")],
    mode: Annotated[str, typer.Option("--mode", "-m", help="boxes | html | tui")] = "html",
    viewport_width: Annotated[int, typer.Option("--width", "-w")] = 1280,
    viewport_height: Annotated[int, typer.Option("--height", "-h")] = 800,
    cols: Annotated[int, typer.Option("--cols", "-c")] = 80,
    rows: Annotated[int, typer.Option("--rows", "-r")] = 24,
) -> None:
    """Render a Visual Layout & Accessibility Heatmap PNG for boxes, HTML, or ECMA-48 TUI screens."""
    norm_mode = mode.strip().lower()
    raw_in: object = source
    if norm_mode == "boxes":
        s = source.strip()
        raw_in = json.loads(s) if s.startswith("[") else json.loads(Path(s).read_text(encoding="utf-8"))
    res = render_layout_heatmap(
        raw_in,
        mode=norm_mode,  # type: ignore[arg-type]
        viewport_width=viewport_width,
        viewport_height=viewport_height,
        cols=cols,
        rows=rows,
        save_preview_path=output,
    )
    res.pop("png_bytes", None)
    console.print_json(data=res)


@app.command("install-puppy")
def cmd_install_puppy(
    target_dir: Annotated[
        Path | None,
        typer.Option("--target-dir", help="Custom Code Puppy UC tools folder (defaults to ~/.code_puppy/tools/bento)"),
    ] = None,
) -> None:
    """Install Layout Lens (`bento.layout_lens`) into Code Puppy."""
    res = install_into_code_puppy(target_dir)
    console.print(json.dumps(res, indent=2))
