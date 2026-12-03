<div align="center">

<a href="https://github.com/tanukura">
  <img src="docs/assets/tanukura-bento-shield.svg" alt="Tanukura Bento Suite v0.0.1" width="328" />
</a>

<br />

# Mesh Marshal

**Standards-Governed 3D Mesh, CAD &amp; Hardware Spatial Validator, Manifold Topology Analyzer, Universal Converter &amp; 4-Panel Orthographic Visual-Feedback Studio**

<p>
  <a href="https://github.com/tanukura"><img src="https://img.shields.io/badge/Tanukura-Bento_v0.0.1-BA2F1D?style=flat" alt="Tanukura Bento v0.0.1" /></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/License-MIT-0EA5E9?style=flat" alt="License MIT" /></a>
  <a href="DESIGN.md"><img src="https://img.shields.io/badge/Docs-DESIGN.md-10B981?style=flat" alt="Design Doc" /></a>
  <img src="https://img.shields.io/badge/Standards-Khronos_·_ISO_10303_·_3MF_·_OpenUSD_·_Ucamco-8B5CF6?style=flat" alt="Standards Governed" />
  <img src="https://img.shields.io/badge/Agentic-Code_Puppy_%2B_pydantic--ai-F59E0B?style=flat" alt="Code Puppy Plugin" />
</p>

</div>

---

## Overview

**Mesh Marshal** (`mesh-marshal` / `mmarshal`) gives AI coding agents and robotics/hardware workflows deterministic **3D spatial vision** and **standards-governed structural verification** with zero external GPU, daemon, or native C++ CAD dependencies:

1. **4-Panel Orthographic + Isometric Normal-Shaded Visual Feedback (`render_mesh_contact_sheet`):**
   Renders any 3D mesh into a 4-quadrant engineering contact sheet PNG (`FRONT - XY`, `RIGHT - ZY` with depth ruler, `TOP - XZ` footprint, and `ISOMETRIC 3D + NORMAL SHADING` colored by `(nx, ny, nz) -> RGB`) with bright-red highlighting of any non-manifold or boundary defect edges and a bottom telemetry HUD (`Vertices`, `Triangles`, `Edges`, `Euler V-E+F`, `Watertight/Manifold`, `Volume`, `Surface Area`, `3D BBox`).
2. **Manifold &amp; Combinatorial Topology Health Engine (`analyze_mesh_topology`):**
   Computes exact 3D bounding boxes, divergence-theorem signed volume, surface area, Euler characteristic $V - E + F$, connected components, degenerate zero-area triangles, boundary edges ($<2$ incident triangles), non-manifold edges ($>2$ incident triangles), and half-edge winding consistency.
3. **7 Governing 3D, CAD &amp; PCB Manufacturing Standards (`validate_against_standard`):**
   Validates files directly against the binary and syntactic rules of Khronos Group (`glTF 2.0` / `GLB`), Wavefront (`OBJ`), 3D Systems (`STL` ASCII &amp; Binary), 3MF Consortium (`.3mf` OPC ZIP), Alliance for OpenUSD (`.usda`), ISO TC 184/SC 4 (`STEP` ISO 10303-21), and Ucamco (`Gerber` RS-274X / X2).

---

## Canonical 3D, CAD &amp; Manufacturing Standards Registry

| Format ID | Extensions | Organizing Body | Governing Standards Enforced |
| :--- | :--- | :--- | :--- |
| **`GLTF`** | `.gltf`, `.glb` | **Khronos Group &amp; ISO/IEC JTC 1/SC 24** | **ISO/IEC 12113:2022 / glTF 2.0** — `asset.version == "2.0"`, `scenes`/`nodes`/`meshes`/`accessors`/`bufferViews`/`buffers` index bounds; binary `.glb` 12-byte magic `0x46546C67` (`glTF`), version `2`, total length, 4-byte aligned `JSON` (`0x4E4F534A`) &amp; `BIN\0` (`0x004E4942`) chunks |
| **`OBJ`** | `.obj` | **Wavefront Technologies** | **Wavefront OBJ Specification** — `v`, `vn`, `vt` finite coordinate arity and `f` 1-based / relative vertex, UV, and normal index bounds |
| **`STL`** | `.stl` | **3D Systems Inc.** | **Stereolithography ASCII &amp; Binary Spec** — ASCII `solid ... endsolid` balanced `facet normal` / `outer loop` / 3x `vertex` blocks, or Binary 80-byte header + `uint32LE` count + `84 + 50 * N` exact byte length rule |
| **`THREE_MF`** | `.3mf` | **3MF Consortium** | **3MF Core Spec v1.3.0 &amp; ISO/IEC 29500-2 (OPC)** — OPC ZIP `[Content_Types].xml`, `3D/3dmodel.model` XML namespace `http://schemas.microsoft.com/3dmanufacturing/core/2015/02`, `<mesh><vertices><triangles>` index bounds |
| **`USD`** | `.usda`, `.usd` | **Alliance for OpenUSD (AOUSD) &amp; Pixar** | **OpenUSD USDA 1.0 Grammar** — `#usda 1.0` magic header, balanced prim blocks, `def Xform` / `def Mesh`, `point3f[] points`, `int[] faceVertexCounts`, `int[] faceVertexIndices` topology sum invariant |
| **`STEP`** | `.step`, `.stp` | **ISO TC 184/SC 4** | **ISO 10303-21 Clear Text Encoding** — `ISO-10303-21;` header, `HEADER;` (`FILE_DESCRIPTION`, `FILE_NAME`, `FILE_SCHEMA`), `DATA;` entity instances, `END-ISO-10303-21;` trailer |
| **`GERBER`** | `.gbr`, `.ger`, `.gtl`, `.gbl` | **Ucamco NV** | **Gerber Layer Format RS-274X / X2** — `%FSLAX...Y...*%` coordinate format, `%MOMM*%`/`%MOIN*%` unit mode, `%ADD...*%` aperture definitions, `M02*` EOF marker |

---

## Agentic Tools (`pydantic-ai` &amp; Code Puppy UC)

| Tool Name | Vision (`BinaryContent`) | Description |
| :--- | :---: | :--- |
| **`mesh_render_views`** | Yes (`image/png`) | Renders a 4-panel orthographic (`FRONT-XY`, `RIGHT-ZY`, `TOP-XZ`) + normal-shaded isometric 3D contact sheet PNG with red defect-edge highlighting. |
| **`mesh_create_primitive`** | Yes (`image/png`) | Synthesizes watertight manifold 3D primitives (`cube`, `pyramid`, `cylinder`, `octahedron`, `grid`) in `.obj`, `.stl`, `.gltf`, `.glb`, `.3mf`, or `.usda`. |
| **`mesh_analyze_topology`** | JSON Report | Computes vertex/triangle/edge counts, 3D bounding box, volume, surface area, Euler $V-E+F$, boundary edges, non-manifold edges, and normal consistency. |
| **`mesh_validate`** | JSON Report | Validates any 3D mesh, STEP CAD file, or PCB Gerber layer against its governing specification. |
| **`mesh_convert`** | JSON Report | Converts between `.obj`, `.stl`, `.gltf`, `.glb`, `.3mf`, and `.usda` with post-conversion standard verification. |
| **`mesh_standards_info`** | JSON Report | Queries organizing body metadata, coordinate conventions, and structural rules for any supported format. |

---

## CLI Quick Start (`mesh-marshal` / `mmarshal`)

### 1. Make `mesh-marshal` &amp; `mmarshal` runnable from any directory (e.g. `PS F:\>`)
```powershell
# Install globally onto your PATH (~/.local/bin) as an editable uv tool (one-time setup):
uv tool install --python 3.13 --editable "<path-to-tanukura-tools>\mesh-marshal" --force

# Or run from any folder without global install using --project:
uv run --project "<path-to-tanukura-tools>" mesh-marshal standards
```

### 2. Core CLI Commands
```powershell
# List all 7 governing 3D, CAD, and PCB manufacturing standards (or use short alias `mmarshal`)
mesh-marshal standards

# Create a watertight manifold primitive in GLB, 3MF, STL, OBJ, or USDA and render its 4-view contact sheet
mesh-marshal create gear_blank.glb --primitive cylinder --size 4.0 --segments 24 --preview gear_blank.views.png

# Analyze manifold topology (Euler V-E+F, watertightness, volume, surface area, 3D bounding box)
mesh-marshal topology gear_blank.glb

# Convert across any 3D mesh format with automatic standard validation
mesh-marshal convert gear_blank.glb gear_blank.3mf

# Render 4-panel orthographic + normal-shaded isometric contact sheet PNG
mesh-marshal render gear_blank.3mf -o contact_sheet.png
```

---

## License

Copyright (C) 2026 Tanukura. Released under the **MIT License (`MIT`)**. See [`LICENSE`](LICENSE).
