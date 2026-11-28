"""Typer CLI for Mesh Marshal (`mesh-marshal` / `mmarshal`)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Annotated

import typer
from rich.console import Console
from rich.table import Table

from mesh_marshal.code_puppy_plugin import install_into_code_puppy, mesh_standards_info
from mesh_marshal.engine import (
    analyze_mesh_topology,
    convert_mesh,
    create_primitive_mesh,
)
from mesh_marshal.standards import SPATIAL_STANDARDS_REGISTRY, validate_against_standard
from mesh_marshal.visual_feedback import render_mesh_contact_sheet

app = typer.Typer(
    name="mesh-marshal",
    help="Standards-governed 3D mesh, CAD & hardware spatial validator, manifold topology analyzer, universal converter, and 4-panel orthographic visual-feedback studio.",
    no_args_is_help=True,
)
console = Console()


@app.command("standards")
def cmd_standards(
    format_id: Annotated[
        str | None,
        typer.Argument(help="Optional format ID (GLTF, OBJ, STL, THREE_MF, USD, STEP, GERBER)."),
    ] = None,
    as_json: Annotated[
        bool,
        typer.Option("--json", help="Emit raw JSON output."),
    ] = False,
) -> None:
    """List governing bodies, standard IDs, coordinate systems, and rules for all 7 spatial/CAD/PCB formats."""
    info = mesh_standards_info(format_id)
    if as_json or format_id:
        typer.echo(json.dumps(info, indent=2))
        if not info.get("found", True):
            raise typer.Exit(code=1)
        return

    table = Table(title="Mesh Marshal — Canonical 3D, CAD & Hardware Standards Registry")
    table.add_column("Format ID", style="bold cyan")
    table.add_column("Extensions", style="green")
    table.add_column("Organizing Body", style="magenta")
    table.add_column("Governing Standards", style="yellow")
    table.add_column("Domain", style="white")
    for fid, spec in SPATIAL_STANDARDS_REGISTRY.items():
        table.add_row(
            fid,
            ", ".join(spec.extensions),
            spec.organizing_body,
            " | ".join(spec.standard_ids),
            spec.domain,
        )
    console.print(table)


@app.command("validate")
def cmd_validate(
    path: Annotated[
        Path,
        typer.Argument(help="Path to 3D mesh, STEP CAD, or Gerber RS-274X file."),
    ],
    format_id: Annotated[
        str | None,
        typer.Option("--format", "-f", help="Explicit format ID override."),
    ] = None,
) -> None:
    """Validate a 3D mesh, CAD, or Gerber artifact against its organizing body specification."""
    report = validate_against_standard(path, format_id=format_id)
    typer.echo(json.dumps(report.model_dump(), indent=2))
    if not report.valid:
        raise typer.Exit(code=1)


@app.command("topology")
def cmd_topology(
    path: Annotated[
        Path,
        typer.Argument(help="Path to 3D mesh (.obj, .stl, .gltf, .glb, .3mf, .usda)."),
    ],
) -> None:
    """Analyze 3D mesh manifold/watertightness, Euler characteristic V-E+F, volume, surface area, and bounding box."""
    report = analyze_mesh_topology(path)
    typer.echo(json.dumps(report.model_dump(), indent=2))


@app.command("create")
def cmd_create(
    output_path: Annotated[
        Path,
        typer.Argument(help="Destination mesh file (.obj, .stl, .gltf, .glb, .3mf, .usda)."),
    ],
    primitive: Annotated[
        str,
        typer.Option("--primitive", "-p", help="Primitive: cube, pyramid, cylinder, octahedron, grid."),
    ] = "cube",
    size: Annotated[
        float,
        typer.Option("--size", "-s", help="Characteristic spatial size."),
    ] = 2.0,
    segments: Annotated[
        int,
        typer.Option("--segments", "-n", help="Radial or grid segments."),
    ] = 16,
    ascii_stl: Annotated[
        bool,
        typer.Option("--ascii-stl", help="Write ASCII STL when output extension is .stl."),
    ] = False,
    preview: Annotated[
        Path | None,
        typer.Option("--preview", help="Optional path to save 4-panel PNG contact sheet."),
    ] = None,
) -> None:
    """Create a clean watertight manifold 3D primitive mesh and optionally render its 4-panel contact sheet."""
    res = create_primitive_mesh(
        output_path,
        primitive=primitive,
        size=size,
        segments=segments,
        ascii_stl=ascii_stl,
    )
    if preview is not None:
        fb = render_mesh_contact_sheet(output_path, save_preview_path=preview)
        res["saved_preview_path"] = fb["saved_preview_path"]
    typer.echo(json.dumps(res, indent=2))


@app.command("convert")
def cmd_convert(
    source_path: Annotated[
        Path,
        typer.Argument(help="Input mesh file (.obj, .stl, .gltf, .glb, .3mf, .usda)."),
    ],
    output_path: Annotated[
        Path,
        typer.Argument(help="Destination mesh file (.obj, .stl, .gltf, .glb, .3mf, .usda)."),
    ],
    ascii_stl: Annotated[
        bool,
        typer.Option("--ascii-stl", help="Write ASCII STL when converting to .stl."),
    ] = False,
) -> None:
    """Convert a 3D mesh between .obj, .stl, .gltf, .glb, .3mf, and .usda with standards validation."""
    res = convert_mesh(source_path, output_path, ascii_stl=ascii_stl)
    typer.echo(json.dumps(res, indent=2))


@app.command("render")
def cmd_render(
    source_path: Annotated[
        Path,
        typer.Argument(help="Input 3D mesh file (.obj, .stl, .gltf, .glb, .3mf, .usda)."),
    ],
    output_path: Annotated[
        Path | None,
        typer.Option("--output", "-o", help="Output 4-panel PNG contact sheet path."),
    ] = None,
    width: Annotated[
        int,
        typer.Option("--width", "-w", help="Contact sheet width in pixels."),
    ] = 960,
    height: Annotated[
        int,
        typer.Option("--height", "-h", help="Contact sheet height in pixels."),
    ] = 720,
) -> None:
    """Render a 4-panel orthographic (Front/Right/Top) + normal-shaded isometric 3D contact sheet PNG."""
    dest = output_path or source_path.with_suffix(".contact_sheet.png")
    fb = render_mesh_contact_sheet(source_path, width=width, height=height, save_preview_path=dest)
    fb.pop("png_bytes", None)
    typer.echo(json.dumps(fb, indent=2))


@app.command("install-puppy")
def cmd_install_puppy(
    target_dir: Annotated[
        Path | None,
        typer.Option("--target-dir", help="Custom UC tools target directory."),
    ] = None,
) -> None:
    """Install Mesh Marshal Universal Constructor tool (`bento.mesh_marshal`) into Code Puppy."""
    res = install_into_code_puppy(target_dir=target_dir)
    typer.echo(json.dumps(res, indent=2))


if __name__ == "__main__":
    app()
