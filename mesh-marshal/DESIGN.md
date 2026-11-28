# Mesh Marshal — Architecture & Design Document

## 1. Purpose & Scope

**Mesh Marshal** (`mesh-marshal` / `mmarshal`) is the Tanukura Bento 3D spatial, CAD, and hardware manufacturing engine. It runs 100% in-process with **zero network ports, zero background servers, and zero native GPU driver requirements**, enabling LLM agents and automated CI pipelines to create, validate, convert, topologically audit, and visually inspect 3D geometry.

---

## 2. Four-Layer Architecture

```mermaid
flowchart LR
    A["Input Artifact (.gltf/.glb/.obj/.stl/.3mf/.usda/.step/.gbr)"] --> B["standards.py (7 Governing Body Validators)"]
    A --> C["engine.py (MeshData + Manifold Topology + Any-to-Any Converter)"]
    C --> D["visual_feedback.py (4-Panel Orthographic + Isometric Normal Rasterizer)"]
    B --> E["code_puppy_plugin.py & cli.py (pydantic-ai Toolset + UC bento.mesh_marshal)"]
    C --> E
    D --> E
```

### 2.1 Governing Standards Registry (`src/mesh_marshal/standards.py`)
- Enforces strict Pydantic v2 models (`SpatialStandardSpec`, `SpatialFinding`, `SpatialValidationReport`).
- Validates binary headers, chunk alignment, XML namespaces, B-Rep STEP exchange structure tokens, and PCB Gerber RS-274X extended command statements across 7 canonical standards (`GLTF`/`GLB`, `OBJ`, `STL`, `THREE_MF`, `USD`, `STEP`, `GERBER`).

### 2.2 Canonical Mesh & Topology Engine (`src/mesh_marshal/engine.py`)
- **`MeshData`**: Unified triangle mesh container (`vertices`, `faces`, `normals`, `uvs`) with area-weighted vertex normal and face normal solvers.
- **Triangle Soup Welding**: Automatically welds coincident vertices when loading triangle-soup formats (`.stl` ASCII/Binary) so shared-edge combinatorial topology matches indexed formats (`.obj`, `.gltf`, `.glb`, `.3mf`, `.usda`).
- **Combinatorial & Differential Topology (`analyze_mesh_topology`)**:
  - Builds undirected and directed half-edge incidence maps across all triangles.
  - Classifies edges into **interior manifold edges** ($2$ incident triangles with opposite half-edges $(u, v)$ and $(v, u)$), **boundary edges** ($<2$ incident triangles), **non-manifold edges** ($>2$ incident triangles), and **inconsistent-winding edges** ($2$ incident triangles traversing $(u, v)$ in the same direction).
  - Computes exact **Euler characteristic** $\chi = V - E + F$, **Divergence-Theorem signed volume** $V = \frac{1}{6}\sum \mathbf{v}_0 \cdot (\mathbf{v}_1 \times \mathbf{v}_2)$, **surface area**, and **BFS connected components**.

### 2.3 4-Panel Orthographic & Isometric Contact-Sheet Rasterizer (`src/mesh_marshal/visual_feedback.py`)
- Projects 3D geometry into four synchronized views on a single dark-mode engineering blueprint PNG:
  1. **Top-Left (`FRONT - XY`)**: Orthographic front view with origin crosshairs and $(\Delta X, \Delta Y)$ bounding box callout.
  2. **Top-Right (`RIGHT - ZY`)**: Orthographic side view with horizontal depth ruler and $(\Delta Z, \Delta Y)$ dimensions.
  3. **Bottom-Left (`TOP - XZ`)**: Orthographic top-down footprint view with $(\Delta X, \Delta Z)$ dimensions.
  4. **Bottom-Right (`ISOMETRIC 3D + NORMAL SHADING`)**: True isometric rotation ($\text{yaw}=45^\circ, \text{pitch}=35.264^\circ$) rendered via Painter's algorithm with face-normal RGB color mapping $(n_x, n_y, n_z) \mapsto (R, G, B)$, XYZ axis triad gizmo, and bright-red `#FF3040` highlighting of any boundary or non-manifold defect edges.

### 2.4 Agentic Toolset & Code Puppy UC Integration (`src/mesh_marshal/code_puppy_plugin.py`)
- Provides `get_toolset()` returning `pydantic_ai.toolsets.FunctionToolset(id="mesh_marshal")` with `BinaryContent(media_type="image/png")` visual return wrapping.
- Provides `install_into_code_puppy()` to emit `mesh_marshal.py` (`namespace="bento"`, `name="mesh_marshal"`) for Code Puppy's Universal Constructor.
