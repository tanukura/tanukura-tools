"""3D Mesh Geometry Engine: Primitives, Loaders, Exporters, Manifold Topology & Converters.

Supports:
- Formats: `.obj`, `.stl` (binary & ASCII), `.gltf` (2.0 JSON), `.glb` (2.0 Binary), `.3mf` (OPC ZIP), `.usda` (OpenUSD ASCII)
- Watertight manifold primitive synthesis (`cube`, `pyramid`, `cylinder`, `octahedron`, `grid`)
- Full differential/combinatorial topology analysis (Euler characteristic V - E + F, boundary & non-manifold edge detection,
  winding/normal consistency, signed divergence-theorem volume, surface area, 3D bounding box)
- Standards-verified any-to-any 3D mesh translation
"""

from __future__ import annotations

import base64
import collections
import io
import json
import math
import re
import struct
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from mesh_marshal.standards import (
    THREE_MF_CORE_NS,
    _is_ascii_stl,
    detect_spatial_format,
    validate_against_standard,
)

Vec3 = tuple[float, float, float]
Vec2 = tuple[float, float]
TriFace = tuple[int, int, int]


class MeshData(BaseModel):
    """Canonical in-memory 3D triangle mesh representation."""

    model_config = ConfigDict(extra="forbid")

    name: str = "MeshMarshalObject"
    source_format: str | None = None
    vertices: list[Vec3] = Field(default_factory=list)
    faces: list[TriFace] = Field(default_factory=list)
    normals: list[Vec3] = Field(default_factory=list)
    uvs: list[Vec2] = Field(default_factory=list)

    def compute_face_normals(self) -> list[Vec3]:
        """Compute unit normal vector `(nx, ny, nz)` for each triangle face."""
        out: list[Vec3] = []
        verts = self.vertices
        for i0, i1, i2 in self.faces:
            v0 = verts[i0]
            v1 = verts[i1]
            v2 = verts[i2]
            ux, uy, uz = v1[0] - v0[0], v1[1] - v0[1], v1[2] - v0[2]
            vx, vy, vz = v2[0] - v0[0], v2[1] - v0[1], v2[2] - v0[2]
            nx = uy * vz - uz * vy
            ny = uz * vx - ux * vz
            nz = ux * vy - uy * vx
            length = math.sqrt(nx * nx + ny * ny + nz * nz)
            if length > 1e-12:
                out.append((nx / length, ny / length, nz / length))
            else:
                out.append((0.0, 0.0, 1.0))
        return out

    def compute_vertex_normals(self) -> list[Vec3]:
        """Compute area-weighted unit vertex normals."""
        acc = [[0.0, 0.0, 0.0] for _ in self.vertices]
        verts = self.vertices
        for i0, i1, i2 in self.faces:
            v0, v1, v2 = verts[i0], verts[i1], verts[i2]
            ux, uy, uz = v1[0] - v0[0], v1[1] - v0[1], v1[2] - v0[2]
            vx, vy, vz = v2[0] - v0[0], v2[1] - v0[1], v2[2] - v0[2]
            nx = uy * vz - uz * vy
            ny = uz * vx - ux * vz
            nz = ux * vy - uy * vx
            for idx in (i0, i1, i2):
                acc[idx][0] += nx
                acc[idx][1] += ny
                acc[idx][2] += nz
        result: list[Vec3] = []
        for nx, ny, nz in acc:
            length = math.sqrt(nx * nx + ny * ny + nz * nz)
            if length > 1e-12:
                result.append((nx / length, ny / length, nz / length))
            else:
                result.append((0.0, 1.0, 0.0))
        return result


class MeshTopologyReport(BaseModel):
    """Comprehensive geometric and topological health report for a 3D mesh."""

    model_config = ConfigDict(extra="forbid")

    path: str | None = None
    format_id: str | None = None
    vertex_count: int
    triangle_count: int
    edge_count: int
    bbox_min: Vec3
    bbox_max: Vec3
    dimensions: Vec3
    centroid: Vec3
    surface_area: float
    signed_volume: float
    volume: float
    euler_characteristic: int
    is_watertight: bool
    is_manifold: bool
    boundary_edge_count: int
    non_manifold_edge_count: int
    degenerate_triangle_count: int
    inconsistent_winding_edge_count: int
    consistent_normals: bool
    connected_components: int
    defect_edges: list[tuple[int, int]] = Field(default_factory=list)


# ---------------------------------------------------------------------------
# Procedural Watertight Manifold Primitive Generators
# ---------------------------------------------------------------------------


def build_primitive_mesh_data(
    primitive: str = "cube",
    *,
    size: float = 2.0,
    segments: int = 16,
) -> MeshData:
    """Construct an in-memory `MeshData` for `cube`, `pyramid`, `cylinder`, `octahedron`, or `grid`."""
    kind = primitive.strip().lower()
    if size <= 0:
        raise ValueError(f"size must be positive, got {size}")
    h = size / 2.0

    if kind == "cube":
        vertices: list[Vec3] = [
            (-h, -h, -h),
            (h, -h, -h),
            (h, h, -h),
            (-h, h, -h),
            (-h, -h, h),
            (h, -h, h),
            (h, h, h),
            (-h, h, h),
        ]
        faces: list[TriFace] = [
            (4, 5, 6),
            (4, 6, 7),  # Front (+Z)
            (1, 0, 3),
            (1, 3, 2),  # Back (-Z)
            (5, 1, 2),
            (5, 2, 6),  # Right (+X)
            (0, 4, 7),
            (0, 7, 3),  # Left (-X)
            (7, 6, 2),
            (7, 2, 3),  # Top (+Y)
            (0, 1, 5),
            (0, 5, 4),  # Bottom (-Y)
        ]
        mesh = MeshData(name="Cube", vertices=vertices, faces=faces)
        mesh.normals = mesh.compute_vertex_normals()
        return mesh

    if kind == "octahedron":
        r = h
        vertices = [
            (0.0, r, 0.0),   # 0: +Y top
            (0.0, -r, 0.0),  # 1: -Y bottom
            (r, 0.0, 0.0),   # 2: +X
            (0.0, 0.0, r),   # 3: +Z
            (-r, 0.0, 0.0),  # 4: -X
            (0.0, 0.0, -r),  # 5: -Z
        ]
        faces = [
            (0, 3, 2),
            (0, 2, 5),
            (0, 5, 4),
            (0, 4, 3),
            (1, 2, 3),
            (1, 5, 2),
            (1, 4, 5),
            (1, 3, 4),
        ]
        mesh = MeshData(name="Octahedron", vertices=vertices, faces=faces)
        mesh.normals = mesh.compute_vertex_normals()
        return mesh

    if kind == "pyramid":
        vertices = [
            (-h, -h, h),   # 0: front-left
            (h, -h, h),    # 1: front-right
            (h, -h, -h),   # 2: back-right
            (-h, -h, -h),  # 3: back-left
            (0.0, h, 0.0),  # 4: apex
        ]
        faces = [
            (4, 0, 1),  # Front
            (4, 1, 2),  # Right
            (4, 2, 3),  # Back
            (4, 3, 0),  # Left
            (0, 3, 2),  # Base 1
            (0, 2, 1),  # Base 2
        ]
        mesh = MeshData(name="Pyramid", vertices=vertices, faces=faces)
        mesh.normals = mesh.compute_vertex_normals()
        return mesh

    if kind == "cylinder":
        n = max(6, int(segments))
        r = h
        vertices = [
            (0.0, -h, 0.0),  # 0: bottom center
            (0.0, h, 0.0),   # 1: top center
        ]
        for i in range(n):
            theta = 2.0 * math.pi * i / n
            x = round(r * math.cos(theta), 6)
            z = round(-r * math.sin(theta), 6)
            vertices.append((x, -h, z))  # bottom ring: 2 + 2*i
            vertices.append((x, h, z))   # top ring: 3 + 2*i

        faces = []
        for i in range(n):
            nxt = (i + 1) % n
            b_i = 2 + 2 * i
            t_i = 3 + 2 * i
            b_nxt = 2 + 2 * nxt
            t_nxt = 3 + 2 * nxt
            # Top cap (+Y)
            faces.append((1, t_i, t_nxt))
            # Bottom cap (-Y)
            faces.append((0, b_nxt, b_i))
            # Cylindrical side quads
            faces.append((b_i, b_nxt, t_nxt))
            faces.append((b_i, t_nxt, t_i))

        mesh = MeshData(name="Cylinder", vertices=vertices, faces=faces)
        mesh.normals = mesh.compute_vertex_normals()
        return mesh

    if kind == "grid":
        steps = max(2, min(int(segments), 32))
        vertices = []
        for iz in range(steps + 1):
            z = -h + size * (iz / steps)
            for ix in range(steps + 1):
                x = -h + size * (ix / steps)
                y = 0.15 * h * math.sin(math.pi * x / h) * math.cos(math.pi * z / h)
                vertices.append((round(x, 6), round(y, 6), round(z, 6)))
        faces = []
        stride = steps + 1
        for iz in range(steps):
            for ix in range(steps):
                v00 = iz * stride + ix
                v10 = v00 + 1
                v01 = (iz + 1) * stride + ix
                v11 = v01 + 1
                faces.append((v00, v01, v11))
                faces.append((v00, v11, v10))
        mesh = MeshData(name="Grid", vertices=vertices, faces=faces)
        mesh.normals = mesh.compute_vertex_normals()
        return mesh

    raise ValueError(
        f"Unsupported primitive {primitive!r}. Choose from 'cube', 'pyramid', 'cylinder', 'octahedron', or 'grid'."
    )


# ---------------------------------------------------------------------------
# Serializers / Exporters (.obj, .stl, .gltf, .glb, .3mf, .usda)
# ---------------------------------------------------------------------------


def _export_obj(mesh: MeshData) -> bytes:
    lines = [
        f"# Generated by Tanukura Mesh Marshal v0.1.0 ({mesh.name})",
        f"o {mesh.name}",
    ]
    for vx, vy, vz in mesh.vertices:
        lines.append(f"v {vx:.6f} {vy:.6f} {vz:.6f}")
    normals = mesh.normals if len(mesh.normals) == len(mesh.vertices) else mesh.compute_vertex_normals()
    for nx, ny, nz in normals:
        lines.append(f"vn {nx:.6f} {ny:.6f} {nz:.6f}")
    for i0, i1, i2 in mesh.faces:
        a, b, c = i0 + 1, i1 + 1, i2 + 1
        lines.append(f"f {a}//{a} {b}//{b} {c}//{c}")
    return ("\n".join(lines) + "\n").encode("utf-8")


def _export_stl_ascii(mesh: MeshData) -> bytes:
    face_normals = mesh.compute_face_normals()
    lines = [f"solid {mesh.name}"]
    verts = mesh.vertices
    for (i0, i1, i2), (nx, ny, nz) in zip(mesh.faces, face_normals, strict=False):
        v0, v1, v2 = verts[i0], verts[i1], verts[i2]
        lines.append(f"  facet normal {nx:.6f} {ny:.6f} {nz:.6f}")
        lines.append("    outer loop")
        lines.append(f"      vertex {v0[0]:.6f} {v0[1]:.6f} {v0[2]:.6f}")
        lines.append(f"      vertex {v1[0]:.6f} {v1[1]:.6f} {v1[2]:.6f}")
        lines.append(f"      vertex {v2[0]:.6f} {v2[1]:.6f} {v2[2]:.6f}")
        lines.append("    endloop")
        lines.append("  endfacet")
    lines.append(f"endsolid {mesh.name}")
    return ("\n".join(lines) + "\n").encode("utf-8")


def _export_stl_binary(mesh: MeshData) -> bytes:
    header_text = f"Tanukura Mesh Marshal Binary STL ({mesh.name})".encode("ascii", errors="ignore")[:80]
    header = header_text.ljust(80, b"\x00")
    face_normals = mesh.compute_face_normals()
    verts = mesh.vertices
    buf = io.BytesIO()
    buf.write(header)
    buf.write(struct.pack("<I", len(mesh.faces)))
    for (i0, i1, i2), (nx, ny, nz) in zip(mesh.faces, face_normals, strict=False):
        v0, v1, v2 = verts[i0], verts[i1], verts[i2]
        buf.write(
            struct.pack(
                "<12fH",
                nx,
                ny,
                nz,
                v0[0],
                v0[1],
                v0[2],
                v1[0],
                v1[1],
                v1[2],
                v2[0],
                v2[1],
                v2[2],
                0,
            )
        )
    return buf.getvalue()


def _build_gltf_payload(mesh: MeshData) -> tuple[dict[str, Any], bytes]:
    verts = mesh.vertices
    normals = mesh.normals if len(mesh.normals) == len(verts) else mesh.compute_vertex_normals()

    pos_bytes = b"".join(struct.pack("<3f", *v) for v in verts)
    norm_bytes = b"".join(struct.pack("<3f", *n) for n in normals)
    idx_bytes = b"".join(struct.pack("<3I", i0, i1, i2) for i0, i1, i2 in mesh.faces)

    raw_bin = pos_bytes + norm_bytes + idx_bytes
    while len(raw_bin) % 4 != 0:
        raw_bin += b"\x00"

    xs = [v[0] for v in verts] or [0.0]
    ys = [v[1] for v in verts] or [0.0]
    zs = [v[2] for v in verts] or [0.0]

    doc: dict[str, Any] = {
        "asset": {
            "version": "2.0",
            "generator": "Tanukura Mesh Marshal v0.1.0",
        },
        "scene": 0,
        "scenes": [{"name": "DefaultScene", "nodes": [0]}],
        "nodes": [{"name": mesh.name, "mesh": 0}],
        "meshes": [
            {
                "name": mesh.name,
                "primitives": [
                    {
                        "attributes": {"POSITION": 0, "NORMAL": 1},
                        "indices": 2,
                        "mode": 4,
                    }
                ],
            }
        ],
        "accessors": [
            {
                "bufferView": 0,
                "byteOffset": 0,
                "componentType": 5126,  # FLOAT
                "count": len(verts),
                "type": "VEC3",
                "min": [min(xs), min(ys), min(zs)],
                "max": [max(xs), max(ys), max(zs)],
            },
            {
                "bufferView": 1,
                "byteOffset": 0,
                "componentType": 5126,  # FLOAT
                "count": len(normals),
                "type": "VEC3",
            },
            {
                "bufferView": 2,
                "byteOffset": 0,
                "componentType": 5125,  # UNSIGNED_INT
                "count": len(mesh.faces) * 3,
                "type": "SCALAR",
            },
        ],
        "bufferViews": [
            {
                "buffer": 0,
                "byteOffset": 0,
                "byteLength": len(pos_bytes),
                "target": 34962,  # ARRAY_BUFFER
            },
            {
                "buffer": 0,
                "byteOffset": len(pos_bytes),
                "byteLength": len(norm_bytes),
                "target": 34962,  # ARRAY_BUFFER
            },
            {
                "buffer": 0,
                "byteOffset": len(pos_bytes) + len(norm_bytes),
                "byteLength": len(idx_bytes),
                "target": 34963,  # ELEMENT_ARRAY_BUFFER
            },
        ],
        "buffers": [{"byteLength": len(raw_bin)}],
    }
    return doc, raw_bin


def _export_gltf_json(mesh: MeshData) -> bytes:
    doc, raw_bin = _build_gltf_payload(mesh)
    b64 = base64.b64encode(raw_bin).decode("ascii")
    doc["buffers"][0]["uri"] = f"data:application/octet-stream;base64,{b64}"
    return json.dumps(doc, indent=2).encode("utf-8")


def _export_glb_binary(mesh: MeshData) -> bytes:
    doc, raw_bin = _build_gltf_payload(mesh)
    json_bytes = json.dumps(doc, separators=(",", ":")).encode("utf-8")
    while len(json_bytes) % 4 != 0:
        json_bytes += b" "
    while len(raw_bin) % 4 != 0:
        raw_bin += b"\x00"

    total_len = 12 + 8 + len(json_bytes) + 8 + len(raw_bin)
    out = io.BytesIO()
    out.write(struct.pack("<III", 0x46546C67, 2, total_len))
    out.write(struct.pack("<II", len(json_bytes), 0x4E4F534A))
    out.write(json_bytes)
    out.write(struct.pack("<II", len(raw_bin), 0x004E4942))
    out.write(raw_bin)
    return out.getvalue()


def _export_three_mf(mesh: MeshData) -> bytes:
    content_types_xml = """<?xml version="1.0" encoding="UTF-8"?>
<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">
  <Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>
  <Default Extension="model" ContentType="application/vnd.ms-package.3dmanufacturing-3dmodel+xml"/>
</Types>
"""
    rels_xml = """<?xml version="1.0" encoding="UTF-8"?>
<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
  <Relationship Target="/3D/3dmodel.model" Id="rel0" Type="http://schemas.microsoft.com/3dmanufacturing/2013/01/3dmodel"/>
</Relationships>
"""
    v_lines = [f'          <vertex x="{vx:.6f}" y="{vy:.6f}" z="{vz:.6f}"/>' for vx, vy, vz in mesh.vertices]
    t_lines = [f'          <triangle v1="{i0}" v2="{i1}" v3="{i2}"/>' for i0, i1, i2 in mesh.faces]
    model_xml = (
        f'<?xml version="1.0" encoding="UTF-8"?>\n'
        f'<model unit="millimeter" xml:lang="en-US" xmlns="{THREE_MF_CORE_NS}">\n'
        f"  <resources>\n"
        f'    <object id="1" name="{mesh.name}" type="model">\n'
        f"      <mesh>\n"
        f"        <vertices>\n"
        + "\n".join(v_lines)
        + "\n        </vertices>\n"
        "        <triangles>\n"
        + "\n".join(t_lines)
        + "\n        </triangles>\n"
        "      </mesh>\n"
        "    </object>\n"
        "  </resources>\n"
        "  <build>\n"
        '    <item objectid="1"/>\n'
        "  </build>\n"
        "</model>\n"
    )
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("[Content_Types].xml", content_types_xml)
        zf.writestr("_rels/.rels", rels_xml)
        zf.writestr("3D/3dmodel.model", model_xml)
    return buf.getvalue()


def _export_usda(mesh: MeshData) -> bytes:
    pts_str = ", ".join(f"({vx:.6f}, {vy:.6f}, {vz:.6f})" for vx, vy, vz in mesh.vertices)
    counts_str = ", ".join("3" for _ in mesh.faces)
    indices_flat: list[str] = []
    for i0, i1, i2 in mesh.faces:
        indices_flat.extend((str(i0), str(i1), str(i2)))
    indices_str = ", ".join(indices_flat)
    safe_name = re.sub(r"[^A-Za-z0-9_]", "_", mesh.name) or "MeshObject"
    usda_text = f"""#usda 1.0
(
    defaultPrim = "Root"
    metersPerUnit = 1
    upAxis = "Y"
)

def Xform "Root"
{{
    def Mesh "{safe_name}"
    {{
        int[] faceVertexCounts = [{counts_str}]
        int[] faceVertexIndices = [{indices_str}]
        point3f[] points = [{pts_str}]
        uniform token subdivisionScheme = "none"
    }}
}}
"""
    return usda_text.encode("utf-8")


def save_mesh(
    mesh: MeshData,
    output_path: str | Path,
    *,
    ascii_stl: bool = False,
) -> dict[str, Any]:
    """Serialize `MeshData` to `.obj`, `.stl`, `.gltf`, `.glb`, `.3mf`, or `.usda` and validate output."""
    out_p = Path(output_path)
    out_p.parent.mkdir(parents=True, exist_ok=True)
    ext = out_p.suffix.lower()

    if ext == ".obj":
        payload = _export_obj(mesh)
    elif ext == ".stl":
        payload = _export_stl_ascii(mesh) if ascii_stl else _export_stl_binary(mesh)
    elif ext == ".gltf":
        payload = _export_gltf_json(mesh)
    elif ext == ".glb":
        payload = _export_glb_binary(mesh)
    elif ext == ".3mf":
        payload = _export_three_mf(mesh)
    elif ext in (".usda", ".usd"):
        payload = _export_usda(mesh)
    else:
        raise ValueError(
            f"Unsupported output mesh extension {ext!r}. Supported: .obj, .stl, .gltf, .glb, .3mf, .usda"
        )

    out_p.write_bytes(payload)
    validation = validate_against_standard(out_p)
    return {
        "output_path": str(out_p.resolve()),
        "format_id": validation.format_id,
        "subformat": validation.subformat,
        "byte_length": len(payload),
        "vertex_count": len(mesh.vertices),
        "triangle_count": len(mesh.faces),
        "valid_standard": validation.valid,
        "validation": validation.model_dump(),
    }


def create_primitive_mesh(
    output_path: str | Path,
    *,
    primitive: str = "cube",
    size: float = 2.0,
    segments: int = 16,
    ascii_stl: bool = False,
) -> dict[str, Any]:
    """Generate a clean 3D mesh primitive (`cube`, `pyramid`, `cylinder`, `octahedron`, `grid`) and save it."""
    mesh = build_primitive_mesh_data(primitive, size=size, segments=segments)
    saved = save_mesh(mesh, output_path, ascii_stl=ascii_stl)
    topo = analyze_mesh_topology(mesh)
    topo.path = saved["output_path"]
    topo.format_id = saved["format_id"]
    saved["primitive"] = primitive.lower()
    saved["topology"] = topo.model_dump()
    return saved


# ---------------------------------------------------------------------------
# Deserializers / Loaders (.obj, .stl, .gltf, .glb, .3mf, .usda)
# ---------------------------------------------------------------------------


def _load_obj(raw: bytes, name: str) -> MeshData:
    text = raw.decode("utf-8", errors="replace")
    vertices: list[Vec3] = []
    normals: list[Vec3] = []
    uvs: list[Vec2] = []
    faces: list[TriFace] = []
    obj_name = name

    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        parts = line.split()
        cmd, args = parts[0], parts[1:]
        if cmd in ("o", "g") and args:
            obj_name = args[0]
        elif cmd == "v" and len(args) >= 3:
            vertices.append((float(args[0]), float(args[1]), float(args[2])))
        elif cmd == "vn" and len(args) >= 3:
            normals.append((float(args[0]), float(args[1]), float(args[2])))
        elif cmd == "vt" and len(args) >= 2:
            uvs.append((float(args[0]), float(args[1])))
        elif cmd == "f" and len(args) >= 3:
            poly_indices: list[int] = []
            for tok in args:
                vi = int(tok.split("/")[0])
                resolved = (vi - 1) if vi > 0 else (len(vertices) + vi)
                poly_indices.append(resolved)
            for k in range(1, len(poly_indices) - 1):
                faces.append((poly_indices[0], poly_indices[k], poly_indices[k + 1]))

    return MeshData(
        name=obj_name,
        source_format="OBJ",
        vertices=vertices,
        faces=faces,
        normals=normals,
        uvs=uvs,
    )


def _weld_triangle_soup(raw_triangles: list[tuple[Vec3, Vec3, Vec3]], name: str, subformat: str) -> MeshData:
    vertices: list[Vec3] = []
    vertex_map: dict[Vec3, int] = {}
    faces: list[TriFace] = []

    def _get_or_add(pt: Vec3) -> int:
        key = (round(pt[0], 5), round(pt[1], 5), round(pt[2], 5))
        idx = vertex_map.get(key)
        if idx is None:
            idx = len(vertices)
            vertices.append(key)
            vertex_map[key] = idx
        return idx

    for v0, v1, v2 in raw_triangles:
        i0 = _get_or_add(v0)
        i1 = _get_or_add(v1)
        i2 = _get_or_add(v2)
        faces.append((i0, i1, i2))

    mesh = MeshData(name=name, source_format=subformat, vertices=vertices, faces=faces)
    mesh.normals = mesh.compute_vertex_normals()
    return mesh


def _load_stl(raw: bytes, name: str) -> MeshData:
    triangles: list[tuple[Vec3, Vec3, Vec3]] = []
    if _is_ascii_stl(raw):
        text = raw.decode("utf-8", errors="replace")
        current: list[Vec3] = []
        for raw_line in text.splitlines():
            ln = raw_line.strip()
            if ln.lower().startswith("vertex"):
                parts = ln.split()
                if len(parts) >= 4:
                    current.append((float(parts[1]), float(parts[2]), float(parts[3])))
                    if len(current) == 3:
                        triangles.append((current[0], current[1], current[2]))
                        current = []
        return _weld_triangle_soup(triangles, name, "STL_ASCII")

    tri_count = struct.unpack("<I", raw[80:84])[0]
    for i in range(tri_count):
        off = 84 + i * 50
        vals = struct.unpack("<12f", raw[off : off + 48])
        v0: Vec3 = (vals[3], vals[4], vals[5])
        v1: Vec3 = (vals[6], vals[7], vals[8])
        v2: Vec3 = (vals[9], vals[10], vals[11])
        triangles.append((v0, v1, v2))
    return _weld_triangle_soup(triangles, name, "STL_BINARY")


def _load_gltf_or_glb(raw: bytes, base_dir: Path | None, name: str) -> MeshData:
    is_glb = raw[:4] == b"glTF"
    bin_chunk = b""
    if is_glb:
        offset = 12
        json_bytes = b"{}"
        while offset + 8 <= len(raw):
            c_len, c_type = struct.unpack("<II", raw[offset : offset + 8])
            offset += 8
            c_data = raw[offset : offset + c_len]
            offset += c_len
            if c_type == 0x4E4F534A:
                json_bytes = c_data
            elif c_type == 0x004E4942:
                bin_chunk = c_data
        doc = json.loads(json_bytes.decode("utf-8"))
        subformat = "GLB"
    else:
        doc = json.loads(raw.decode("utf-8"))
        subformat = "GLTF"

    buffers_raw: list[bytes] = []
    for b_idx, buf in enumerate(doc.get("buffers", [])):
        uri = buf.get("uri")
        if uri is None and b_idx == 0:
            buffers_raw.append(bin_chunk)
        elif isinstance(uri, str) and uri.startswith("data:"):
            b64_part = uri.split(",", 1)[1]
            buffers_raw.append(base64.b64decode(b64_part))
        elif isinstance(uri, str) and base_dir is not None:
            buffers_raw.append((base_dir / uri).read_bytes())
        else:
            buffers_raw.append(b"")

    accessors = doc.get("accessors", [])
    buffer_views = doc.get("bufferViews", [])

    def _read_accessor(acc_idx: int) -> list[Any]:
        acc = accessors[acc_idx]
        bv = buffer_views[acc["bufferView"]]
        buf_bytes = buffers_raw[bv["buffer"]]
        base_off = bv.get("byteOffset", 0) + acc.get("byteOffset", 0)
        count = acc["count"]
        comp_type = acc["componentType"]
        acc_type = acc["type"]
        num_comp = {"SCALAR": 1, "VEC2": 2, "VEC3": 3, "VEC4": 4}[acc_type]
        fmt_char, comp_size = {
            5120: ("b", 1),
            5121: ("B", 1),
            5122: ("h", 2),
            5123: ("H", 2),
            5125: ("I", 4),
            5126: ("f", 4),
        }[comp_type]
        elem_size = num_comp * comp_size
        stride = bv.get("byteStride") or elem_size
        fmt = f"<{num_comp}{fmt_char}"
        items: list[Any] = []
        for i in range(count):
            off = base_off + i * stride
            unpacked = struct.unpack(fmt, buf_bytes[off : off + elem_size])
            items.append(unpacked[0] if num_comp == 1 else unpacked)
        return items

    all_vertices: list[Vec3] = []
    all_normals: list[Vec3] = []
    all_faces: list[TriFace] = []

    for mesh_def in doc.get("meshes", []):
        for prim in mesh_def.get("primitives", []):
            attrs = prim.get("attributes", {})
            if "POSITION" not in attrs:
                continue
            v_base = len(all_vertices)
            pos_list = _read_accessor(attrs["POSITION"])
            for p in pos_list:
                all_vertices.append((float(p[0]), float(p[1]), float(p[2])))
            if "NORMAL" in attrs:
                norm_list = _read_accessor(attrs["NORMAL"])
                for n in norm_list:
                    all_normals.append((float(n[0]), float(n[1]), float(n[2])))
            if "indices" in prim:
                idx_list = [int(x) for x in _read_accessor(prim["indices"])]
            else:
                idx_list = list(range(len(pos_list)))
            for k in range(0, len(idx_list) - 2, 3):
                all_faces.append((v_base + idx_list[k], v_base + idx_list[k + 1], v_base + idx_list[k + 2]))

    mesh = MeshData(
        name=name,
        source_format=subformat,
        vertices=all_vertices,
        faces=all_faces,
        normals=all_normals,
    )
    if not mesh.normals:
        mesh.normals = mesh.compute_vertex_normals()
    return mesh


def _load_three_mf(raw: bytes, name: str) -> MeshData:
    all_vertices: list[Vec3] = []
    all_faces: list[TriFace] = []
    with zipfile.ZipFile(io.BytesIO(raw), "r") as zf:
        model_files = [n for n in zf.namelist() if n.lower().endswith(".model")]
        if not model_files:
            raise ValueError("3MF archive contains no `.model` XML payload.")
        root = ET.fromstring(zf.read(model_files[0]))
        tag = root.tag
        ns = tag[1:].split("}")[0] if tag.startswith("{") else ""
        ns_prefix = f"{{{ns}}}" if ns else ""
        for mesh_el in root.findall(f".//{ns_prefix}mesh"):
            v_base = len(all_vertices)
            v_parent = mesh_el.find(f"{ns_prefix}vertices")
            t_parent = mesh_el.find(f"{ns_prefix}triangles")
            if v_parent is not None:
                for v_el in v_parent.findall(f"{ns_prefix}vertex"):
                    all_vertices.append(
                        (
                            float(v_el.attrib["x"]),
                            float(v_el.attrib["y"]),
                            float(v_el.attrib["z"]),
                        )
                    )
            if t_parent is not None:
                for t_el in t_parent.findall(f"{ns_prefix}triangle"):
                    all_faces.append(
                        (
                            v_base + int(t_el.attrib["v1"]),
                            v_base + int(t_el.attrib["v2"]),
                            v_base + int(t_el.attrib["v3"]),
                        )
                    )
    mesh = MeshData(name=name, source_format="THREE_MF", vertices=all_vertices, faces=all_faces)
    mesh.normals = mesh.compute_vertex_normals()
    return mesh


def _load_usda(raw: bytes, name: str) -> MeshData:
    text = raw.decode("utf-8", errors="replace")
    points_match = re.search(r"point3f\[\]\s+points\s*=\s*\[(.*?)\]", text, re.DOTALL)
    counts_match = re.search(r"int\[\]\s+faceVertexCounts\s*=\s*\[(.*?)\]", text, re.DOTALL)
    indices_match = re.search(r"int\[\]\s+faceVertexIndices\s*=\s*\[(.*?)\]", text, re.DOTALL)

    if not (points_match and counts_match and indices_match):
        raise ValueError("USDA stage does not contain complete Mesh `points`, `faceVertexCounts`, and `faceVertexIndices`.")

    pt_tuples = re.findall(
        r"\(\s*([-+0-9.eE]+)\s*,\s*([-+0-9.eE]+)\s*,\s*([-+0-9.eE]+)\s*\)",
        points_match.group(1),
    )
    vertices: list[Vec3] = [(float(x), float(y), float(z)) for x, y, z in pt_tuples]
    face_counts = [int(x) for x in re.findall(r"[-+]?\d+", counts_match.group(1))]
    face_indices = [int(x) for x in re.findall(r"[-+]?\d+", indices_match.group(1))]

    faces: list[TriFace] = []
    cursor = 0
    for c in face_counts:
        poly = face_indices[cursor : cursor + c]
        cursor += c
        for k in range(1, len(poly) - 1):
            faces.append((poly[0], poly[k], poly[k + 1]))

    mesh = MeshData(name=name, source_format="USD", vertices=vertices, faces=faces)
    mesh.normals = mesh.compute_vertex_normals()
    return mesh


def load_mesh(source_path: str | Path) -> MeshData:
    """Parse `.obj`, `.stl` (ASCII & binary), `.gltf`, `.glb`, `.3mf`, or `.usda` into `MeshData`."""
    p = Path(source_path)
    if not p.exists() or not p.is_file():
        raise FileNotFoundError(f"3D mesh file not found: {source_path}")
    raw = p.read_bytes()
    fmt = detect_spatial_format(raw, filename_hint=p.name)
    stem = p.stem or "Mesh"

    if fmt == "OBJ":
        return _load_obj(raw, stem)
    if fmt == "STL":
        return _load_stl(raw, stem)
    if fmt == "GLTF":
        return _load_gltf_or_glb(raw, p.parent, stem)
    if fmt == "THREE_MF":
        return _load_three_mf(raw, stem)
    if fmt == "USD":
        return _load_usda(raw, stem)
    raise ValueError(
        f"Format {fmt!r} ({p.suffix}) is a CAD/CAM specification format validated via `validate_against_standard`, "
        "not a direct triangle mesh format. Supported triangle mesh formats: .obj, .stl, .gltf, .glb, .3mf, .usda."
    )


# ---------------------------------------------------------------------------
# Topological & Geometric Health Analyzer
# ---------------------------------------------------------------------------


def analyze_mesh_topology(source: str | Path | MeshData) -> MeshTopologyReport:
    """Compute full 3D bounding box, surface area, signed volume, Euler V-E+F, and manifold/watertightness."""
    path_str: str | None = None
    fmt_id: str | None = None
    if isinstance(source, MeshData):
        mesh = source
        fmt_id = mesh.source_format
    else:
        p = Path(source)
        path_str = str(p.resolve())
        fmt_id = detect_spatial_format(p)
        mesh = load_mesh(p)

    verts = mesh.vertices
    faces = mesh.faces
    v_count = len(verts)
    f_count = len(faces)

    if v_count == 0:
        zero: Vec3 = (0.0, 0.0, 0.0)
        return MeshTopologyReport(
            path=path_str,
            format_id=fmt_id,
            vertex_count=0,
            triangle_count=0,
            edge_count=0,
            bbox_min=zero,
            bbox_max=zero,
            dimensions=zero,
            centroid=zero,
            surface_area=0.0,
            signed_volume=0.0,
            volume=0.0,
            euler_characteristic=0,
            is_watertight=False,
            is_manifold=False,
            boundary_edge_count=0,
            non_manifold_edge_count=0,
            degenerate_triangle_count=0,
            inconsistent_winding_edge_count=0,
            consistent_normals=False,
            connected_components=0,
            defect_edges=[],
        )

    xs = [v[0] for v in verts]
    ys = [v[1] for v in verts]
    zs = [v[2] for v in verts]
    min_x, max_x = min(xs), max(xs)
    min_y, max_y = min(ys), max(ys)
    min_z, max_z = min(zs), max(zs)

    bbox_min: Vec3 = (round(min_x, 6), round(min_y, 6), round(min_z, 6))
    bbox_max: Vec3 = (round(max_x, 6), round(max_y, 6), round(max_z, 6))
    dimensions: Vec3 = (
        round(max_x - min_x, 6),
        round(max_y - min_y, 6),
        round(max_z - min_z, 6),
    )
    centroid: Vec3 = (
        round(sum(xs) / v_count, 6),
        round(sum(ys) / v_count, 6),
        round(sum(zs) / v_count, 6),
    )

    undirected_edge_incidents: dict[tuple[int, int], int] = collections.defaultdict(int)
    directed_edge_counts: dict[tuple[int, int], int] = collections.defaultdict(int)
    adj: dict[int, set[int]] = collections.defaultdict(set)

    total_area = 0.0
    signed_vol_6 = 0.0
    degenerate_count = 0

    for i0, i1, i2 in faces:
        if i0 == i1 or i1 == i2 or i2 == i0:
            degenerate_count += 1
        v0, v1, v2 = verts[i0], verts[i1], verts[i2]

        # Surface area via 0.5 * |(v1 - v0) x (v2 - v0)|
        ux, uy, uz = v1[0] - v0[0], v1[1] - v0[1], v1[2] - v0[2]
        vx, vy, vz = v2[0] - v0[0], v2[1] - v0[1], v2[2] - v0[2]
        cx = uy * vz - uz * vy
        cy = uz * vx - ux * vz
        cz = ux * vy - uy * vx
        tri_area = 0.5 * math.sqrt(cx * cx + cy * cy + cz * cz)
        if tri_area < 1e-10 and not (i0 == i1 or i1 == i2 or i2 == i0):
            degenerate_count += 1
        total_area += tri_area

        # Signed volume via Divergence Theorem: (1/6) * sum(v0 . (v1 x v2))
        signed_vol_6 += (
            v0[0] * (v1[1] * v2[2] - v1[2] * v2[1])
            + v0[1] * (v1[2] * v2[0] - v1[0] * v2[2])
            + v0[2] * (v1[0] * v2[1] - v1[1] * v2[0])
        )

        for a, b in ((i0, i1), (i1, i2), (i2, i0)):
            u, v = (a, b) if a < b else (b, a)
            undirected_edge_incidents[(u, v)] += 1
            directed_edge_counts[(a, b)] += 1
            adj[a].add(b)
            adj[b].add(a)

    e_count = len(undirected_edge_incidents)
    euler = v_count - e_count + f_count

    boundary_edges = 0
    non_manifold_edges = 0
    inconsistent_winding_edges = 0
    defect_edges: list[tuple[int, int]] = []

    for (u, v), inc in sorted(undirected_edge_incidents.items()):
        if inc < 2:
            boundary_edges += 1
            defect_edges.append((u, v))
        elif inc > 2:
            non_manifold_edges += 1
            defect_edges.append((u, v))
        else:
            # Exactly 2 incident triangles: in a consistently oriented manifold,
            # one triangle traverses (u, v) and the other traverses (v, u).
            if directed_edge_counts[(u, v)] != 1 or directed_edge_counts[(v, u)] != 1:
                inconsistent_winding_edges += 1
                defect_edges.append((u, v))

    # Connected components via BFS on vertex adjacency
    visited: set[int] = set()
    components = 0
    for v_idx in range(v_count):
        if v_idx not in visited and v_idx in adj:
            components += 1
            queue = collections.deque([v_idx])
            visited.add(v_idx)
            while queue:
                curr = queue.popleft()
                for nb in adj[curr]:
                    if nb not in visited:
                        visited.add(nb)
                        queue.append(nb)

    is_watertight = (
        f_count > 0
        and boundary_edges == 0
        and non_manifold_edges == 0
        and degenerate_count == 0
    )
    is_manifold = f_count > 0 and non_manifold_edges == 0 and degenerate_count == 0
    consistent_normals = (
        f_count > 0
        and inconsistent_winding_edges == 0
        and non_manifold_edges == 0
        and (not is_watertight or signed_vol_6 > 0)
    )

    signed_volume = round(signed_vol_6 / 6.0, 6)
    volume = round(abs(signed_vol_6) / 6.0, 6) if is_watertight else 0.0

    return MeshTopologyReport(
        path=path_str,
        format_id=fmt_id,
        vertex_count=v_count,
        triangle_count=f_count,
        edge_count=e_count,
        bbox_min=bbox_min,
        bbox_max=bbox_max,
        dimensions=dimensions,
        centroid=centroid,
        surface_area=round(total_area, 6),
        signed_volume=signed_volume,
        volume=volume,
        euler_characteristic=euler,
        is_watertight=is_watertight,
        is_manifold=is_manifold,
        boundary_edge_count=boundary_edges,
        non_manifold_edge_count=non_manifold_edges,
        degenerate_triangle_count=degenerate_count,
        inconsistent_winding_edge_count=inconsistent_winding_edges,
        consistent_normals=consistent_normals,
        connected_components=components,
        defect_edges=defect_edges,
    )


def convert_mesh(
    source_path: str | Path,
    output_path: str | Path,
    *,
    ascii_stl: bool = False,
) -> dict[str, Any]:
    """Translate between `.obj`, `.stl`, `.gltf`, `.glb`, `.3mf`, and `.usda` with standard validation."""
    src_p = Path(source_path)
    src_val = validate_against_standard(src_p)
    mesh = load_mesh(src_p)
    saved = save_mesh(mesh, output_path, ascii_stl=ascii_stl)
    topo = analyze_mesh_topology(mesh)
    topo.path = saved["output_path"]
    topo.format_id = saved["format_id"]
    return {
        "source_path": str(src_p.resolve()),
        "source_format": src_val.format_id,
        "source_subformat": src_val.subformat,
        "output_path": saved["output_path"],
        "output_format": saved["format_id"],
        "output_subformat": saved["subformat"],
        "byte_length": saved["byte_length"],
        "vertex_count": saved["vertex_count"],
        "triangle_count": saved["triangle_count"],
        "valid_standard": saved["valid_standard"],
        "topology": topo.model_dump(),
        "validation": saved["validation"],
    }
