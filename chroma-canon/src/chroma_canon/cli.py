"""Typer CLI for Chroma Canon (`chroma-canon` / `ccanon`)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Annotated

import typer
from rich.console import Console
from rich.table import Table

from chroma_canon.code_puppy_plugin import install_into_code_puppy
from chroma_canon.raster_engine import convert_image, create_image, inspect_image
from chroma_canon.standards import (
    FORMAT_STANDARDS_REGISTRY,
    get_standard_spec,
    validate_against_standard,
)
from chroma_canon.svg_engine import analyze_svg, create_svg, edit_svg_element, optimize_svg
from chroma_canon.visual_feedback import render_svg_visual_feedback, visual_diff

app = typer.Typer(
    name="chroma-canon",
    help="Chroma Canon — Standards-governed universal imaging engine & ultra-fast agentic SVG studio.",
    no_args_is_help=True,
)
console = Console()


@app.command("standards")
def cmd_standards(
    format_id: Annotated[
        str | None,
        typer.Argument(help="Optional format ID or extension (e.g. SVG, PNG, WEBP)"),
    ] = None,
    as_json: Annotated[bool, typer.Option("--json", help="Emit raw JSON")] = False,
) -> None:
    """List governing bodies and specifications for supported image standards."""
    if format_id:
        spec = get_standard_spec(format_id)
        if spec is None:
            console.print(f"[red]Unknown format standard:[/red] {format_id}")
            raise typer.Exit(code=1)
        console.print_json(data=spec.to_dict())
        return

    if as_json:
        console.print_json(data={k: v.to_dict() for k, v in FORMAT_STANDARDS_REGISTRY.items()})
        return

    table = Table(title="Chroma Canon · Canonical Image Format Standards Registry")
    table.add_column("Format", style="cyan bold")
    table.add_column("Category", style="magenta")
    table.add_column("Creating / Maintaining Body", style="green")
    table.add_column("Authoritative Standard IDs", style="white")
    table.add_column("Extensions", style="yellow")
    for fmt_id, spec in FORMAT_STANDARDS_REGISTRY.items():
        table.add_row(
            fmt_id,
            spec.category,
            spec.maintaining_body,
            ", ".join(spec.standard_ids[:2]),
            ", ".join(spec.extensions),
        )
    console.print(table)


@app.command("inspect")
def cmd_inspect(
    path: Annotated[Path, typer.Argument(exists=True, readable=True, help="Path to any image file")],
) -> None:
    """Inspect any image file against its governing standard and dump structural & metadata details."""
    info = inspect_image(path)
    console.print_json(data=info)


@app.command("validate")
def cmd_validate(
    path: Annotated[Path, typer.Argument(exists=True, readable=True, help="Path to SVG or raster image file")],
) -> None:
    """Validate an image file against its organizing body's specification (W3C, ISO/IEC, IETF, CIPA, Adobe, MS)."""
    std_rep = validate_against_standard(path)
    out: dict[str, object] = {"standard_validation": std_rep.model_dump()}
    if std_rep.format_id == "SVG":
        svg_rep = analyze_svg(path)
        out["svg_analysis"] = svg_rep.model_dump()
        valid = std_rep.valid and svg_rep.valid_w3c_svg
    else:
        valid = std_rep.valid
    console.print_json(data=out)
    if not valid:
        raise typer.Exit(code=1)


@app.command("render")
def cmd_render(
    svg_path: Annotated[Path, typer.Argument(exists=True, readable=True, help="Path to SVG file")],
    output: Annotated[Path, typer.Option("-o", "--output", help="Output PNG path")],
    width: Annotated[int, typer.Option("--width", "-w", help="Render width in pixels")] = 768,
    grid: Annotated[bool, typer.Option("--grid/--no-grid", help="Overlay viewBox coordinate ruler grid")] = True,
    bboxes: Annotated[bool, typer.Option("--bboxes/--no-bboxes", help="Overlay element bounding boxes")] = True,
    inline: Annotated[bool, typer.Option("--inline", help="Emit inline terminal image preview")] = False,
) -> None:
    """Render an SVG with agentic visual-feedback overlays (coordinate grid + bounding boxes) via resvg-py."""
    fb = render_svg_visual_feedback(
        svg_path,
        width=width,
        grid=grid,
        show_bboxes=bboxes,
        save_preview_path=output,
        emit_terminal_preview=inline,
    )
    fb.pop("png_bytes", None)
    console.print_json(data=fb)


@app.command("create-svg")
def cmd_create_svg(
    output: Annotated[Path, typer.Argument(help="Output .svg path")],
    width: Annotated[int, typer.Option("--width", "-w")] = 512,
    height: Annotated[int, typer.Option("--height", "-h")] = 512,
    title: Annotated[str, typer.Option("--title")] = "Tanukura Graphic",
    background: Annotated[str | None, typer.Option("--background")] = "#18181B",
    body: Annotated[str | None, typer.Option("--body", help="Inner SVG elements XML string")] = None,
) -> None:
    """Create a W3C SVG 2 compliant document."""
    create_svg(
        width=width,
        height=height,
        title=title,
        background=background,
        raw_body=body,
        output_path=output,
    )
    rep = analyze_svg(output)
    console.print_json(
        data={
            "output_path": str(output.resolve()),
            "valid_w3c_svg": rep.valid_w3c_svg,
            "total_elements": rep.total_elements,
            "viewbox": rep.viewbox,
        }
    )


@app.command("optimize-svg")
def cmd_optimize_svg(
    svg_path: Annotated[Path, typer.Argument(exists=True, readable=True)],
    output: Annotated[Path | None, typer.Option("-o", "--output")] = None,
    precision: Annotated[int, typer.Option("--precision")] = 2,
    minify: Annotated[bool, typer.Option("--minify")] = False,
) -> None:
    """Optimize an SVG document (upgrade xlink:href, prune unused defs, round float coordinates)."""
    target = output or svg_path
    res = optimize_svg(svg_path, precision=precision, minify=minify, output_path=target)
    res.pop("svg", None)
    res["output_path"] = str(target.resolve())
    console.print_json(data=res)


@app.command("fit-viewbox")
def cmd_fit_viewbox(
    svg_path: Annotated[Path, typer.Argument(exists=True, readable=True)],
    padding: Annotated[float, typer.Option("--padding")] = 8.0,
    output: Annotated[Path | None, typer.Option("-o", "--output")] = None,
) -> None:
    """Auto-fit an SVG's viewBox to tightly wrap its computed graphical bounding box."""
    target = output or svg_path
    edit_svg_element(svg_path, action="fit_viewbox", padding=padding, output_path=target)
    rep = analyze_svg(target)
    console.print_json(
        data={"output_path": str(target.resolve()), "viewbox": rep.viewbox, "bbox": rep.computed_content_bbox}
    )


@app.command("create-image")
def cmd_create_image(
    output: Annotated[
        Path,
        typer.Argument(help="Output path (.png, .jpg, .webp, .avif, .gif, .tiff, .bmp, .ico, .pdf, .svg)"),
    ],
    width: Annotated[int, typer.Option("--width", "-w")] = 512,
    height: Annotated[int, typer.Option("--height", "-h")] = 512,
    background: Annotated[str, typer.Option("--background")] = "#18181B",
    pattern: Annotated[
        str, typer.Option("--pattern", help="solid | checkerboard | linear_gradient | grid | test_card")
    ] = "solid",
    secondary_color: Annotated[str, typer.Option("--secondary")] = "#27272A",
) -> None:
    """Create a new image in any supported standard format."""
    res = create_image(
        output,
        width=width,
        height=height,
        background=background,
        pattern=pattern,
        secondary_color=secondary_color,
    )
    console.print_json(data=res)


@app.command("convert")
def cmd_convert(
    source: Annotated[Path, typer.Argument(exists=True, readable=True, help="Source image path")],
    output: Annotated[Path, typer.Argument(help="Destination image path with target extension")],
    width: Annotated[int | None, typer.Option("--width", "-w")] = None,
    height: Annotated[int | None, typer.Option("--height", "-h")] = None,
    quality: Annotated[int, typer.Option("--quality", "-q")] = 92,
    background: Annotated[str, typer.Option("--background")] = "#FFFFFF",
    trace_mode: Annotated[
        str, typer.Option("--trace-mode", help="When converting raster -> SVG: 'vector' or 'embed'")
    ] = "vector",
) -> None:
    """Convert between any supported vector, raster, icon, or document image formats."""
    res = convert_image(
        source,
        output,
        width=width,
        height=height,
        quality=quality,
        background=background,
        svg_trace_mode=trace_mode,
    )
    console.print_json(data=res)


@app.command("diff")
def cmd_diff(
    image_a: Annotated[Path, typer.Argument(exists=True, readable=True)],
    image_b: Annotated[Path, typer.Argument(exists=True, readable=True)],
    output: Annotated[
        Path | None, typer.Option("-o", "--output", help="Optional output PNG for 3-panel diff strip")
    ] = None,
    threshold: Annotated[int, typer.Option("--threshold")] = 12,
) -> None:
    """Compare two SVGs or images pixel-by-pixel and report PSNR, MAE, and changed pixel ratio."""
    res = visual_diff(image_a, image_b, output_path=output, threshold=threshold)
    res.pop("png_bytes", None)
    console.print_json(data=res)


@app.command("install-puppy")
def cmd_install_puppy(
    target_dir: Annotated[
        Path | None,
        typer.Option("--target-dir", help="Custom Code Puppy UC tools folder (defaults to ~/.code_puppy/tools/bento)"),
    ] = None,
) -> None:
    """Install Chroma Canon tools into `~/.code_puppy/tools/bento` (`bento.chroma_canon`, `bento.svg_studio`, `bento.image_canon`)."""
    res = install_into_code_puppy(target_dir)
    console.print(json.dumps(res, indent=2))
