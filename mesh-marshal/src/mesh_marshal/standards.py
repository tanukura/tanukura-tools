"""Canonical 3D Mesh, CAD & Hardware Manufacturing Standards Registry & Validator.

Enforces structural and binary specifications defined by each format's organizing body:
1. GLTF / GLB — Khronos Group glTF 2.0 / ISO/IEC 12113:2022
2. OBJ        — Wavefront Technologies OBJ Geometry Format
3. STL        — 3D Systems Stereolithography ASCII & Binary Format
4. THREE_MF   — 3MF Consortium 3D Manufacturing Format Core Specification v1.3.0
5. USD        — Alliance for OpenUSD (AOUSD) / Pixar Universal Scene Description (.usda)
6. STEP       — ISO TC 184/SC 4 ISO 10303-21 Clear Text Encoding of the Exchange Structure (.step/.stp)
7. GERBER     — Ucamco Gerber Layer Format Specification RS-274X / Gerber X2 (.gbr)
"""

from __future__ import annotations

import io
import json
import math
import re
import struct
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field


class SpatialStandardSpec(BaseModel):
    """Authoritative metadata and validation rules for a 3D mesh, CAD, or hardware manufacturing format."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    format_id: str
    name: str
    extensions: tuple[str, ...]
    mime_types: tuple[str, ...]
    organizing_body: str
    standard_ids: tuple[str, ...]
    specification_url: str
    domain: str
    binary_or_text: Literal["text", "binary", "both"]
    coordinate_system: str
    validation_rules: tuple[str, ...]

    def to_dict(self) -> dict[str, Any]:
        return self.model_dump(mode="json")


class SpatialFinding(BaseModel):
    """Single validation diagnostic tied to a governing specification clause."""

    model_config = ConfigDict(extra="forbid")

    code: str
    severity: Literal["error", "warning", "info"]
    clause: str
    message: str
    location: str | None = None


class SpatialValidationReport(BaseModel):
    """Standards compliance report for a 3D mesh, CAD, or Gerber artifact."""

    model_config = ConfigDict(extra="forbid")

    path: str | None = None
    format_id: str
    subformat: str | None = None
    organizing_body: str
    standard_ids: list[str]
    valid: bool
    byte_length: int
    summary_metrics: dict[str, Any] = Field(default_factory=dict)
    findings: list[SpatialFinding] = Field(default_factory=list)


SPATIAL_STANDARDS_REGISTRY: dict[str, SpatialStandardSpec] = {
    "GLTF": SpatialStandardSpec(
        format_id="GLTF",
        name="Khronos glTF 2.0 & GLB Binary Container (ISO/IEC 12113:2022)",
        extensions=(".gltf", ".glb"),
        mime_types=("model/gltf+json", "model/gltf-binary"),
        organizing_body="Khronos Group 3D Formats Working Group & ISO/IEC JTC 1/SC 24",
        standard_ids=("ISO/IEC 12113:2022", "Khronos glTF 2.0 Specification"),
        specification_url="https://registry.khronos.org/glTF/specs/2.0/glTF-2.0.html",
        domain="3D Asset / Scene Graph & Runtime Delivery",
        binary_or_text="both",
        coordinate_system="Right-handed (+Y up, +Z forward, -X right; meters)",
        validation_rules=(
            "JSON .gltf must contain top-level `asset.version == '2.0'` (Clause 3.1).",
            "Top-level arrays `scenes`, `nodes`, `meshes`, `accessors`, `bufferViews`, `buffers` must have valid in-bounds cross-references.",
            "Binary .glb must begin with 12-byte header: magic `0x46546C67` ('glTF'), version `2`, and exact total byte length (Clause 4.4).",
            "Binary .glb Chunk 0 must have type `0x4E4F534A` ('JSON') and 4-byte aligned payload; optional Chunk 1 must have type `0x004E4942` ('BIN\\0').",
        ),
    ),
    "OBJ": SpatialStandardSpec(
        format_id="OBJ",
        name="Wavefront Technologies OBJ 3D Geometry Format",
        extensions=(".obj",),
        mime_types=("model/obj", "text/plain"),
        organizing_body="Wavefront Technologies / Alias|Wavefront",
        standard_ids=("Wavefront OBJ File Format Specification (Advanced Visualizer B1)",),
        specification_url="https://www.loc.gov/preservation/digital/formats/fdd/fdd000507.shtml",
        domain="3D Mesh Geometry Exchange",
        binary_or_text="text",
        coordinate_system="Right-handed Cartesian (x, y, z)",
        validation_rules=(
            "Vertex records `v x y z [w]` must declare at least 3 finite floating-point coordinates.",
            "Normal records `vn i j k` must declare 3 finite floating-point coordinates; UV records `vt u [v [w]]` must declare 1-3 finite coordinates.",
            "Face records `f v1[/vt1][/vn1] v2...` must contain >= 3 vertices per face.",
            "Every 1-based (or negative relative) vertex, UV, and normal index in `f` must resolve within the declared `v`, `vt`, and `vn` counts.",
        ),
    ),
    "STL": SpatialStandardSpec(
        format_id="STL",
        name="3D Systems Stereolithography Format (ASCII & Binary)",
        extensions=(".stl",),
        mime_types=("model/stl", "model/x.stl-binary", "model/x.stl-ascii"),
        organizing_body="3D Systems Inc.",
        standard_ids=("3D Systems Stereolithography Interface Specification (1988/1989)",),
        specification_url="https://www.loc.gov/preservation/digital/formats/fdd/fdd000504.shtml",
        domain="Additive Manufacturing / 3D Printing & Rapid Prototyping",
        binary_or_text="both",
        coordinate_system="Right-handed Cartesian (positive octant rule in legacy CAD; arbitrary float32)",
        validation_rules=(
            "ASCII STL must open with `solid [name]`, contain balanced `facet normal ... outer loop ... 3x vertex ... endloop ... endfacet` blocks, and close with `endsolid`.",
            "Binary STL must consist of an 80-byte header, a `uint32LE` triangle count `N`, and exactly `50 * N` facet bytes (`total_bytes == 84 + 50 * N`).",
            "Every triangle facet in Binary STL must contain 12 finite IEEE 754 float32 values (normal + 3 vertices) plus a 2-byte attribute count.",
        ),
    ),
    "THREE_MF": SpatialStandardSpec(
        format_id="THREE_MF",
        name="3MF Consortium 3D Manufacturing Format",
        extensions=(".3mf",),
        mime_types=("model/3mf", "application/vnd.ms-package.3dmanufacturing-3dmodel+xml"),
        organizing_body="3MF Consortium & Linux Foundation Joint Development Foundation",
        standard_ids=("3MF Core Specification v1.3.0", "ISO/IEC 29500-2 (OPC Package)"),
        specification_url="https://3mf.io/specification/",
        domain="Additive Manufacturing / 3D Printing",
        binary_or_text="binary",
        coordinate_system="Right-handed Cartesian (+Z up on build plate; millimeter default unit)",
        validation_rules=(
            "Package must be a valid Open Packaging Conventions (OPC) ZIP archive containing `[Content_Types].xml`.",
            "Primary 3D payload `3D/3dmodel.model` must be well-formed XML with root namespace `http://schemas.microsoft.com/3dmanufacturing/core/2015/02`.",
            "Each `<mesh>` object must contain `<vertices>` (`<vertex x y z/>`) and `<triangles>` (`<triangle v1 v2 v3/>`) with valid 0-based vertex indices.",
        ),
    ),
    "USD": SpatialStandardSpec(
        format_id="USD",
        name="Alliance for OpenUSD / Pixar Universal Scene Description (USDA)",
        extensions=(".usda", ".usd"),
        mime_types=("model/vnd.usda", "text/x-usda"),
        organizing_body="Alliance for OpenUSD (AOUSD) & Pixar Animation Studios",
        standard_ids=("OpenUSD Specification v24.x", "Pixar USDA 1.0 ASCII Grammar"),
        specification_url="https://openusd.org/release/spec_usdpreviewsurface.html",
        domain="3D Scene Description, Simulation & VFX Pipelines",
        binary_or_text="text",
        coordinate_system="Right-handed (+Y up or +Z up per `upAxis` stage metadata)",
        validation_rules=(
            "First line must declare the `#usda 1.0` magic header.",
            "Stage must contain balanced `{ ... }` prim blocks and at least one `def Xform` or `def Mesh` definition.",
            "Each `def Mesh` must define `point3f[] points`, `int[] faceVertexCounts`, and `int[] faceVertexIndices` where `sum(faceVertexCounts) == len(faceVertexIndices)` and all indices are `< len(points)`.",
        ),
    ),
    "STEP": SpatialStandardSpec(
        format_id="STEP",
        name="ISO 10303-21 Clear Text Encoding of the Exchange Structure (STEP)",
        extensions=(".step", ".stp", ".p21"),
        mime_types=("model/step", "application/step"),
        organizing_body="ISO TC 184/SC 4 (Industrial Data)",
        standard_ids=("ISO 10303-21:2016", "ISO 10303-203 (AP203)", "ISO 10303-214 (AP214)", "ISO 10303-242 (AP242)"),
        specification_url="https://www.iso.org/standard/63141.html",
        domain="Mechanical CAD & Product Manufacturing Information (B-Rep)",
        binary_or_text="text",
        coordinate_system="Right-handed 3D Parametric B-Rep (millimeters / SI units)",
        validation_rules=(
            "File must start with `ISO-10303-21;` token and terminate with `END-ISO-10303-21;` token.",
            "Must contain a `HEADER; ... ENDSEC;` section defining `FILE_DESCRIPTION`, `FILE_NAME`, and `FILE_SCHEMA`.",
            "Must contain a `DATA; ... ENDSEC;` section with valid `#<id> = ENTITY(...)` instance declarations.",
        ),
    ),
    "GERBER": SpatialStandardSpec(
        format_id="GERBER",
        name="Ucamco Gerber Layer Format (RS-274X / Gerber X2 / X3)",
        extensions=(".gbr", ".ger", ".gtl", ".gbl", ".gts", ".gbs", ".gto", ".gbo", ".gko"),
        mime_types=("application/vnd.gerber", "text/x-gerber"),
        organizing_body="Ucamco NV",
        standard_ids=("Ucamco Gerber Layer Format Specification Rev 2024.05 (RS-274X / X2 / X3)",),
        specification_url="https://www.ucamco.com/en/gerber",
        domain="Electronics & Printed Circuit Board (PCB) CAM Manufacturing",
        binary_or_text="text",
        coordinate_system="2D Cartesian Layer Coordinates (MM or INCH)",
        validation_rules=(
            "Must declare a Format Specification `%FSLAX<int><dec>Y<int><dec>*%` extended command.",
            "Must declare a Unit Mode `%MOMM*%` or `%MOIN*%` extended command.",
            "Must declare at least one Aperture Definition `%ADD<code><shape>,...*%` before drawing operations.",
            "Must terminate with an `M02*` End-of-File command.",
        ),
    ),
}

_FORMAT_ALIASES: dict[str, str] = {
    "GLTF": "GLTF",
    "GLB": "GLTF",
    "OBJ": "OBJ",
    "WAVEFRONT": "OBJ",
    "STL": "STL",
    "THREE_MF": "THREE_MF",
    "3MF": "THREE_MF",
    "USD": "USD",
    "USDA": "USD",
    "STEP": "STEP",
    "STP": "STEP",
    "P21": "STEP",
    "ISO10303": "STEP",
    "GERBER": "GERBER",
    "GBR": "GERBER",
    "RS274X": "GERBER",
}


def get_standard_spec(format_or_ext: str) -> SpatialStandardSpec | None:
    """Resolve a format ID (`GLTF`, `GLB`, `OBJ`, `STL`, `THREE_MF`, `USD`, `STEP`, `GERBER`) or extension to its spec."""
    key = format_or_ext.strip().upper()
    if key in _FORMAT_ALIASES:
        return SPATIAL_STANDARDS_REGISTRY[_FORMAT_ALIASES[key]]
    ext = "." + key.lstrip(".").lower()
    for spec in SPATIAL_STANDARDS_REGISTRY.values():
        if ext in spec.extensions:
            return spec
    return None


def detect_spatial_format(
    source: str | Path | bytes,
    filename_hint: str | None = None,
) -> str:
    """Detect canonical spatial format ID from path extension or magic bytes."""
    hint = filename_hint
    raw: bytes | None = None
    if isinstance(source, (str, Path)):
        p = Path(source)
        if p.suffix:
            spec = get_standard_spec(p.suffix)
            if spec is not None:
                return spec.format_id
        if p.exists() and p.is_file():
            raw = p.read_bytes()
        elif isinstance(source, str):
            raw = source.encode("utf-8", errors="replace")
    else:
        raw = source

    if hint:
        spec = get_standard_spec(Path(hint).suffix or hint)
        if spec is not None:
            return spec.format_id

    if not raw:
        raise ValueError("Unable to detect spatial format from empty input.")

    if raw[:4] == b"glTF":
        return "GLTF"
    if raw[:4] == b"PK\x03\x04":
        return "THREE_MF"

    head_text = raw[:2048].decode("utf-8", errors="ignore").lstrip()
    if head_text.startswith("#usda"):
        return "USD"
    if "ISO-10303-21;" in head_text:
        return "STEP"
    if "%FSLA" in head_text or "%MOMM*%" in head_text or "%MOIN*%" in head_text:
        return "GERBER"
    if head_text.startswith("{") and '"asset"' in head_text:
        return "GLTF"
    if head_text.lower().startswith("solid"):
        return "STL"
    if len(raw) >= 84:
        tri_count = struct.unpack("<I", raw[80:84])[0]
        if 84 + 50 * tri_count == len(raw):
            return "STL"
    if re.search(r"(?m)^(v|vn|vt|f)\s+", head_text):
        return "OBJ"
    raise ValueError("Unrecognized 3D mesh, CAD, or hardware format.")


def _read_source_bytes(source: str | Path | bytes) -> tuple[bytes, str | None]:
    if isinstance(source, bytes):
        return source, None
    p = Path(source)
    if p.exists() and p.is_file():
        return p.read_bytes(), str(p.resolve())
    if isinstance(source, str) and ("\n" in source or source.lstrip().startswith(("{", "#usda", "ISO-10303-21", "solid", "%"))):
        return source.encode("utf-8"), None
    raise FileNotFoundError(f"Spatial source file not found: {source}")


# ---------------------------------------------------------------------------
# Individual Governing Standard Validators
# ---------------------------------------------------------------------------


def _validate_gltf_json_payload(
    doc: dict[str, Any],
    findings: list[SpatialFinding],
    metrics: dict[str, Any],
    bin_chunk_length: int | None = None,
) -> None:
    asset = doc.get("asset")
    if not isinstance(asset, dict):
        findings.append(
            SpatialFinding(
                code="GLTF_MISSING_ASSET",
                severity="error",
                clause="glTF 2.0 Clause 3.1 (Asset)",
                message="Top-level `asset` object is required in glTF 2.0.",
            )
        )
    else:
        version = asset.get("version")
        metrics["asset_version"] = version
        if version != "2.0":
            findings.append(
                SpatialFinding(
                    code="GLTF_INVALID_ASSET_VERSION",
                    severity="error",
                    clause="glTF 2.0 Clause 3.1 (Asset.version)",
                    message=f"Expected `asset.version == '2.0'`, found {version!r}.",
                )
            )

    scenes = doc.get("scenes", [])
    nodes = doc.get("nodes", [])
    meshes = doc.get("meshes", [])
    accessors = doc.get("accessors", [])
    buffer_views = doc.get("bufferViews", [])
    buffers = doc.get("buffers", [])

    for key_name, val in (
        ("scenes", scenes),
        ("nodes", nodes),
        ("meshes", meshes),
        ("accessors", accessors),
        ("bufferViews", buffer_views),
        ("buffers", buffers),
    ):
        if not isinstance(val, list):
            findings.append(
                SpatialFinding(
                    code="GLTF_INVALID_TOP_LEVEL_ARRAY",
                    severity="error",
                    clause="glTF 2.0 Clause 3.2 (Top-Level Arrays)",
                    message=f"Top-level property `{key_name}` must be a JSON array.",
                )
            )
            return

    metrics.update(
        {
            "scene_count": len(scenes),
            "node_count": len(nodes),
            "mesh_count": len(meshes),
            "accessor_count": len(accessors),
            "buffer_view_count": len(buffer_views),
            "buffer_count": len(buffers),
        }
    )

    if len(meshes) == 0:
        findings.append(
            SpatialFinding(
                code="GLTF_NO_MESHES",
                severity="warning",
                clause="glTF 2.0 Clause 3.7 (Meshes)",
                message="glTF asset defines 0 meshes.",
            )
        )

    default_scene = doc.get("scene")
    if default_scene is not None and (not isinstance(default_scene, int) or not (0 <= default_scene < len(scenes))):
        findings.append(
            SpatialFinding(
                code="GLTF_SCENE_INDEX_OUT_OF_RANGE",
                severity="error",
                clause="glTF 2.0 Clause 3.5 (Scenes)",
                message=f"Default `scene` index {default_scene} is out of bounds for {len(scenes)} scenes.",
            )
        )

    for s_idx, scene in enumerate(scenes):
        for n_idx in scene.get("nodes", []) if isinstance(scene, dict) else []:
            if not isinstance(n_idx, int) or not (0 <= n_idx < len(nodes)):
                findings.append(
                    SpatialFinding(
                        code="GLTF_SCENE_NODE_OUT_OF_RANGE",
                        severity="error",
                        clause="glTF 2.0 Clause 3.5",
                        message=f"Scene {s_idx} references out-of-range node index {n_idx}.",
                    )
                )

    for n_idx, node in enumerate(nodes):
        if not isinstance(node, dict):
            continue
        m_idx = node.get("mesh")
        if m_idx is not None and (not isinstance(m_idx, int) or not (0 <= m_idx < len(meshes))):
            findings.append(
                SpatialFinding(
                    code="GLTF_NODE_MESH_OUT_OF_RANGE",
                    severity="error",
                    clause="glTF 2.0 Clause 3.6",
                    message=f"Node {n_idx} references out-of-range mesh index {m_idx}.",
                )
            )

    for m_idx, mesh in enumerate(meshes):
        if not isinstance(mesh, dict):
            continue
        prims = mesh.get("primitives", [])
        if not prims:
            findings.append(
                SpatialFinding(
                    code="GLTF_EMPTY_MESH_PRIMITIVES",
                    severity="error",
                    clause="glTF 2.0 Clause 3.7.2",
                    message=f"Mesh {m_idx} contains no `primitives`.",
                )
            )
        for p_idx, prim in enumerate(prims):
            if not isinstance(prim, dict):
                continue
            attrs = prim.get("attributes", {})
            if "POSITION" not in attrs:
                findings.append(
                    SpatialFinding(
                        code="GLTF_PRIMITIVE_MISSING_POSITION",
                        severity="error",
                        clause="glTF 2.0 Clause 3.7.2.1",
                        message=f"Mesh {m_idx} primitive {p_idx} is missing required `POSITION` attribute.",
                    )
                )
            for attr_name, acc_idx in attrs.items():
                if not isinstance(acc_idx, int) or not (0 <= acc_idx < len(accessors)):
                    findings.append(
                        SpatialFinding(
                            code="GLTF_ACCESSOR_OUT_OF_RANGE",
                            severity="error",
                            clause="glTF 2.0 Clause 3.7.2",
                            message=f"Mesh {m_idx} primitive {p_idx} attribute `{attr_name}` references invalid accessor {acc_idx}.",
                        )
                    )
            indices_acc = prim.get("indices")
            if indices_acc is not None and (not isinstance(indices_acc, int) or not (0 <= indices_acc < len(accessors))):
                findings.append(
                    SpatialFinding(
                        code="GLTF_INDICES_ACCESSOR_OUT_OF_RANGE",
                        severity="error",
                        clause="glTF 2.0 Clause 3.7.2",
                        message=f"Mesh {m_idx} primitive {p_idx} `indices` references invalid accessor {indices_acc}.",
                    )
                )

    for a_idx, acc in enumerate(accessors):
        if not isinstance(acc, dict):
            continue
        bv_idx = acc.get("bufferView")
        if bv_idx is not None and (not isinstance(bv_idx, int) or not (0 <= bv_idx < len(buffer_views))):
            findings.append(
                SpatialFinding(
                    code="GLTF_BUFFERVIEW_OUT_OF_RANGE",
                    severity="error",
                    clause="glTF 2.0 Clause 3.8 (Accessors)",
                    message=f"Accessor {a_idx} references out-of-range bufferView {bv_idx}.",
                )
            )
        if acc.get("count", 0) <= 0:
            findings.append(
                SpatialFinding(
                    code="GLTF_ACCESSOR_COUNT_INVALID",
                    severity="error",
                    clause="glTF 2.0 Clause 3.8",
                    message=f"Accessor {a_idx} must have `count >= 1`.",
                )
            )

    for bv_idx, bv in enumerate(buffer_views):
        if not isinstance(bv, dict):
            continue
        b_idx = bv.get("buffer")
        if not isinstance(b_idx, int) or not (0 <= b_idx < len(buffers)):
            findings.append(
                SpatialFinding(
                    code="GLTF_BUFFER_OUT_OF_RANGE",
                    severity="error",
                    clause="glTF 2.0 Clause 3.9 (BufferViews)",
                    message=f"BufferView {bv_idx} references out-of-range buffer {b_idx}.",
                )
            )

    for b_idx, buf in enumerate(buffers):
        if not isinstance(buf, dict):
            continue
        blen = buf.get("byteLength")
        if not isinstance(blen, int) or blen < 0:
            findings.append(
                SpatialFinding(
                    code="GLTF_BUFFER_BYTELENGTH_INVALID",
                    severity="error",
                    clause="glTF 2.0 Clause 3.10 (Buffers)",
                    message=f"Buffer {b_idx} has invalid `byteLength`: {blen!r}.",
                )
            )
        elif b_idx == 0 and bin_chunk_length is not None and "uri" not in buf and blen > bin_chunk_length:
            findings.append(
                SpatialFinding(
                    code="GLB_BIN_CHUNK_TOO_SMALL",
                    severity="error",
                    clause="glTF 2.0 Clause 4.4.2 (GLB Binary Buffer)",
                    message=f"GLB buffer 0 declares byteLength={blen}, exceeding BIN chunk length {bin_chunk_length}.",
                )
            )


def _validate_gltf_or_glb(raw: bytes, path_str: str | None) -> SpatialValidationReport:
    spec = SPATIAL_STANDARDS_REGISTRY["GLTF"]
    findings: list[SpatialFinding] = []
    metrics: dict[str, Any] = {}
    is_glb = raw[:4] == b"glTF" or (path_str is not None and path_str.lower().endswith(".glb"))

    if is_glb:
        subformat = "GLB_BINARY"
        if len(raw) < 20:
            findings.append(
                SpatialFinding(
                    code="GLB_HEADER_TOO_SHORT",
                    severity="error",
                    clause="glTF 2.0 Clause 4.4 (GLB Header)",
                    message=f"GLB file is only {len(raw)} bytes; minimum valid GLB header + chunk header is 20 bytes.",
                )
            )
        else:
            magic, version, total_length = struct.unpack("<III", raw[:12])
            metrics["glb_magic"] = f"0x{magic:08X}"
            metrics["glb_version"] = version
            metrics["glb_declared_length"] = total_length
            if magic != 0x46546C67:
                findings.append(
                    SpatialFinding(
                        code="GLB_INVALID_MAGIC",
                        severity="error",
                        clause="glTF 2.0 Clause 4.4.1",
                        message=f"Expected GLB magic 0x46546C67 ('glTF'), found 0x{magic:08X}.",
                    )
                )
            if version != 2:
                findings.append(
                    SpatialFinding(
                        code="GLB_UNSUPPORTED_VERSION",
                        severity="error",
                        clause="glTF 2.0 Clause 4.4.1",
                        message=f"Expected GLB container version 2, found {version}.",
                    )
                )
            if total_length != len(raw):
                findings.append(
                    SpatialFinding(
                        code="GLB_LENGTH_MISMATCH",
                        severity="error",
                        clause="glTF 2.0 Clause 4.4.1",
                        message=f"GLB header declares total length {total_length} bytes, but file is {len(raw)} bytes.",
                    )
                )

            offset = 12
            chunk_index = 0
            json_doc: dict[str, Any] | None = None
            bin_chunk_len: int | None = None
            while offset + 8 <= len(raw):
                c_len, c_type = struct.unpack("<II", raw[offset : offset + 8])
                offset += 8
                if offset + c_len > len(raw):
                    findings.append(
                        SpatialFinding(
                            code="GLB_CHUNK_TRUNCATED",
                            severity="error",
                            clause="glTF 2.0 Clause 4.4.2",
                            message=f"GLB chunk {chunk_index} declares {c_len} bytes, exceeding remaining file length.",
                        )
                    )
                    break
                c_data = raw[offset : offset + c_len]
                offset += c_len
                if chunk_index == 0:
                    if c_type != 0x4E4F534A:
                        findings.append(
                            SpatialFinding(
                                code="GLB_FIRST_CHUNK_NOT_JSON",
                                severity="error",
                                clause="glTF 2.0 Clause 4.4.2",
                                message=f"GLB Chunk 0 must be JSON (0x4E4F534A), found 0x{c_type:08X}.",
                            )
                        )
                    else:
                        try:
                            json_doc = json.loads(c_data.decode("utf-8"))
                        except Exception as exc:
                            findings.append(
                                SpatialFinding(
                                    code="GLB_INVALID_JSON_CHUNK",
                                    severity="error",
                                    clause="glTF 2.0 Clause 4.4.2",
                                    message=f"GLB JSON chunk failed to parse: {exc}",
                                )
                            )
                elif chunk_index == 1:
                    if c_type != 0x004E4942:
                        findings.append(
                            SpatialFinding(
                                code="GLB_SECOND_CHUNK_NOT_BIN",
                                severity="error",
                                clause="glTF 2.0 Clause 4.4.2",
                                message=f"GLB Chunk 1 must be BIN (0x004E4942), found 0x{c_type:08X}.",
                            )
                        )
                    else:
                        bin_chunk_len = c_len
                chunk_index += 1

            metrics["glb_chunk_count"] = chunk_index
            if bin_chunk_len is not None:
                metrics["glb_bin_chunk_bytes"] = bin_chunk_len
            if json_doc is not None:
                _validate_gltf_json_payload(json_doc, findings, metrics, bin_chunk_length=bin_chunk_len)
    else:
        subformat = "GLTF_JSON"
        try:
            doc = json.loads(raw.decode("utf-8"))
        except Exception as exc:
            findings.append(
                SpatialFinding(
                    code="GLTF_INVALID_JSON",
                    severity="error",
                    clause="glTF 2.0 Clause 3 (JSON Encoding)",
                    message=f"Failed to parse .gltf JSON: {exc}",
                )
            )
            doc = None
        if isinstance(doc, dict):
            _validate_gltf_json_payload(doc, findings, metrics)

    valid = not any(f.severity == "error" for f in findings)
    return SpatialValidationReport(
        path=path_str,
        format_id="GLTF",
        subformat=subformat,
        organizing_body=spec.organizing_body,
        standard_ids=list(spec.standard_ids),
        valid=valid,
        byte_length=len(raw),
        summary_metrics=metrics,
        findings=findings,
    )


def _validate_obj(raw: bytes, path_str: str | None) -> SpatialValidationReport:
    spec = SPATIAL_STANDARDS_REGISTRY["OBJ"]
    findings: list[SpatialFinding] = []
    text = raw.decode("utf-8", errors="replace")

    v_count = 0
    vt_count = 0
    vn_count = 0
    f_count = 0

    for line_no, raw_line in enumerate(text.splitlines(), start=1):
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        parts = line.split()
        cmd = parts[0]
        args = parts[1:]

        if cmd == "v":
            if len(args) < 3:
                findings.append(
                    SpatialFinding(
                        code="OBJ_VERTEX_ARITY",
                        severity="error",
                        clause="Wavefront OBJ Vertex Specification (`v x y z [w]`)",
                        message=f"Line {line_no}: `v` requires at least 3 coordinates, got {len(args)}.",
                        location=f"line:{line_no}",
                    )
                )
            else:
                try:
                    coords = [float(x) for x in args[:3]]
                    if not all(math.isfinite(c) for c in coords):
                        raise ValueError("non-finite coordinate")
                    v_count += 1
                except ValueError as exc:
                    findings.append(
                        SpatialFinding(
                            code="OBJ_VERTEX_INVALID_FLOAT",
                            severity="error",
                            clause="Wavefront OBJ Vertex Specification",
                            message=f"Line {line_no}: invalid vertex float coordinates ({exc}).",
                            location=f"line:{line_no}",
                        )
                    )
        elif cmd == "vn":
            if len(args) < 3:
                findings.append(
                    SpatialFinding(
                        code="OBJ_NORMAL_ARITY",
                        severity="error",
                        clause="Wavefront OBJ Normal Specification (`vn i j k`)",
                        message=f"Line {line_no}: `vn` requires 3 coordinates, got {len(args)}.",
                        location=f"line:{line_no}",
                    )
                )
            else:
                try:
                    coords = [float(x) for x in args[:3]]
                    if not all(math.isfinite(c) for c in coords):
                        raise ValueError("non-finite normal")
                    vn_count += 1
                except ValueError as exc:
                    findings.append(
                        SpatialFinding(
                            code="OBJ_NORMAL_INVALID_FLOAT",
                            severity="error",
                            clause="Wavefront OBJ Normal Specification",
                            message=f"Line {line_no}: invalid normal float coordinates ({exc}).",
                            location=f"line:{line_no}",
                        )
                    )
        elif cmd == "vt":
            if len(args) < 1:
                findings.append(
                    SpatialFinding(
                        code="OBJ_UV_ARITY",
                        severity="error",
                        clause="Wavefront OBJ Texture Vertex (`vt u [v [w]]`)",
                        message=f"Line {line_no}: `vt` requires at least 1 coordinate.",
                        location=f"line:{line_no}",
                    )
                )
            else:
                try:
                    coords = [float(x) for x in args[:2]]
                    if not all(math.isfinite(c) for c in coords):
                        raise ValueError("non-finite UV")
                    vt_count += 1
                except ValueError as exc:
                    findings.append(
                        SpatialFinding(
                            code="OBJ_UV_INVALID_FLOAT",
                            severity="error",
                            clause="Wavefront OBJ Texture Vertex",
                            message=f"Line {line_no}: invalid UV coordinate ({exc}).",
                            location=f"line:{line_no}",
                        )
                    )
        elif cmd == "f":
            f_count += 1
            if len(args) < 3:
                findings.append(
                    SpatialFinding(
                        code="OBJ_FACE_TOO_FEW_VERTICES",
                        severity="error",
                        clause="Wavefront OBJ Face Elements (`f v1 v2 v3 ...`)",
                        message=f"Line {line_no}: face must have at least 3 vertices, found {len(args)}.",
                        location=f"line:{line_no}",
                    )
                )
                continue
            for token in args:
                sub = token.split("/")
                try:
                    vi = int(sub[0])
                except ValueError:
                    findings.append(
                        SpatialFinding(
                            code="OBJ_FACE_INVALID_INDEX",
                            severity="error",
                            clause="Wavefront OBJ Face Index Grammar",
                            message=f"Line {line_no}: non-integer vertex index in `{token}`.",
                            location=f"line:{line_no}",
                        )
                    )
                    continue
                resolved_v = vi if vi > 0 else (v_count + 1 + vi)
                if vi == 0 or resolved_v < 1 or resolved_v > v_count:
                    findings.append(
                        SpatialFinding(
                            code="OBJ_FACE_VERTEX_INDEX_OUT_OF_RANGE",
                            severity="error",
                            clause="Wavefront OBJ Face Index Bounds",
                            message=f"Line {line_no}: face references vertex index {vi}, but only {v_count} vertices are declared.",
                            location=f"line:{line_no}",
                        )
                    )
                if len(sub) >= 2 and sub[1] != "":
                    try:
                        vti = int(sub[1])
                        resolved_vt = vti if vti > 0 else (vt_count + 1 + vti)
                        if vti == 0 or resolved_vt < 1 or resolved_vt > vt_count:
                            findings.append(
                                SpatialFinding(
                                    code="OBJ_FACE_UV_INDEX_OUT_OF_RANGE",
                                    severity="error",
                                    clause="Wavefront OBJ Face UV Index Bounds",
                                    message=f"Line {line_no}: face references UV index {vti}, but only {vt_count} `vt` records are declared.",
                                    location=f"line:{line_no}",
                                )
                            )
                    except ValueError:
                        findings.append(
                            SpatialFinding(
                                code="OBJ_FACE_INVALID_UV_INDEX",
                                severity="error",
                                clause="Wavefront OBJ Face Index Grammar",
                                message=f"Line {line_no}: non-integer UV index in `{token}`.",
                                location=f"line:{line_no}",
                            )
                        )
                if len(sub) >= 3 and sub[2] != "":
                    try:
                        vni = int(sub[2])
                        resolved_vn = vni if vni > 0 else (vn_count + 1 + vni)
                        if vni == 0 or resolved_vn < 1 or resolved_vn > vn_count:
                            findings.append(
                                SpatialFinding(
                                    code="OBJ_FACE_NORMAL_INDEX_OUT_OF_RANGE",
                                    severity="error",
                                    clause="Wavefront OBJ Face Normal Index Bounds",
                                    message=f"Line {line_no}: face references normal index {vni}, but only {vn_count} `vn` records are declared.",
                                    location=f"line:{line_no}",
                                )
                            )
                    except ValueError:
                        findings.append(
                            SpatialFinding(
                                code="OBJ_FACE_INVALID_NORMAL_INDEX",
                                severity="error",
                                clause="Wavefront OBJ Face Index Grammar",
                                message=f"Line {line_no}: non-integer normal index in `{token}`.",
                                location=f"line:{line_no}",
                            )
                        )

    if v_count == 0:
        findings.append(
            SpatialFinding(
                code="OBJ_NO_VERTICES",
                severity="error",
                clause="Wavefront OBJ Geometry",
                message="OBJ file contains 0 vertex (`v`) declarations.",
            )
        )
    if f_count == 0:
        findings.append(
            SpatialFinding(
                code="OBJ_NO_FACES",
                severity="error",
                clause="Wavefront OBJ Geometry",
                message="OBJ file contains 0 face (`f`) declarations.",
            )
        )

    valid = not any(f.severity == "error" for f in findings)
    return SpatialValidationReport(
        path=path_str,
        format_id="OBJ",
        subformat="WAVEFRONT_OBJ_ASCII",
        organizing_body=spec.organizing_body,
        standard_ids=list(spec.standard_ids),
        valid=valid,
        byte_length=len(raw),
        summary_metrics={
            "vertex_count": v_count,
            "uv_count": vt_count,
            "normal_count": vn_count,
            "face_count": f_count,
        },
        findings=findings,
    )


def _is_ascii_stl(raw: bytes) -> bool:
    head = raw[:512].lstrip()
    if not head.lower().startswith(b"solid"):
        return False
    # If file matches exact binary size AND does not contain "facet" or "endsolid", treat as binary
    text_sample = raw[:4096].decode("utf-8", errors="ignore").lower()
    if "facet" in text_sample or "endsolid" in text_sample:
        return True
    if len(raw) >= 84:
        tri_count = struct.unpack("<I", raw[80:84])[0]
        if 84 + 50 * tri_count == len(raw):
            return False
    return True


def _validate_stl(raw: bytes, path_str: str | None) -> SpatialValidationReport:
    spec = SPATIAL_STANDARDS_REGISTRY["STL"]
    findings: list[SpatialFinding] = []
    metrics: dict[str, Any] = {}

    if _is_ascii_stl(raw):
        subformat = "STL_ASCII"
        text = raw.decode("utf-8", errors="replace").strip()
        lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
        if not lines or not lines[0].lower().startswith("solid"):
            findings.append(
                SpatialFinding(
                    code="STL_ASCII_MISSING_SOLID_HEADER",
                    severity="error",
                    clause="3D Systems ASCII STL Grammar (`solid [name]`)",
                    message="ASCII STL must begin with `solid` keyword.",
                )
            )
        if not lines or not lines[-1].lower().startswith("endsolid"):
            findings.append(
                SpatialFinding(
                    code="STL_ASCII_MISSING_ENDSOLID",
                    severity="error",
                    clause="3D Systems ASCII STL Grammar (`endsolid [name]`)",
                    message="ASCII STL must terminate with `endsolid` keyword.",
                )
            )

        facet_open = 0
        loop_open = 0
        vertex_in_loop = 0
        facet_count = 0
        for line_no, ln in enumerate(lines, start=1):
            low = ln.lower()
            if low.startswith("facet normal"):
                if facet_open != 0:
                    findings.append(
                        SpatialFinding(
                            code="STL_ASCII_NESTED_FACET",
                            severity="error",
                            clause="3D Systems ASCII STL Facet Block",
                            message=f"Line {line_no}: unexpected `facet normal` before `endfacet`.",
                            location=f"line:{line_no}",
                        )
                    )
                facet_open = 1
                parts = ln.split()
                if len(parts) != 5:
                    findings.append(
                        SpatialFinding(
                            code="STL_ASCII_INVALID_NORMAL",
                            severity="error",
                            clause="3D Systems ASCII STL Facet Normal",
                            message=f"Line {line_no}: `facet normal` requires 3 floats.",
                            location=f"line:{line_no}",
                        )
                    )
            elif low == "outer loop":
                loop_open = 1
                vertex_in_loop = 0
            elif low.startswith("vertex"):
                parts = ln.split()
                if len(parts) != 4:
                    findings.append(
                        SpatialFinding(
                            code="STL_ASCII_VERTEX_ARITY",
                            severity="error",
                            clause="3D Systems ASCII STL Vertex",
                            message=f"Line {line_no}: `vertex` requires 3 float coordinates.",
                            location=f"line:{line_no}",
                        )
                    )
                else:
                    try:
                        vals = [float(x) for x in parts[1:4]]
                        if not all(math.isfinite(v) for v in vals):
                            raise ValueError("non-finite")
                    except ValueError:
                        findings.append(
                            SpatialFinding(
                                code="STL_ASCII_VERTEX_FLOAT",
                                severity="error",
                                clause="3D Systems ASCII STL Vertex",
                                message=f"Line {line_no}: invalid float in `vertex`.",
                                location=f"line:{line_no}",
                            )
                        )
                vertex_in_loop += 1
            elif low == "endloop":
                if loop_open != 1 or vertex_in_loop != 3:
                    findings.append(
                        SpatialFinding(
                            code="STL_ASCII_LOOP_VERTEX_COUNT",
                            severity="error",
                            clause="3D Systems ASCII STL Outer Loop",
                            message=f"Line {line_no}: `outer loop` must contain exactly 3 `vertex` records, found {vertex_in_loop}.",
                            location=f"line:{line_no}",
                        )
                    )
                loop_open = 0
            elif low == "endfacet":
                if facet_open != 1 or loop_open != 0:
                    findings.append(
                        SpatialFinding(
                            code="STL_ASCII_UNBALANCED_ENDFACET",
                            severity="error",
                            clause="3D Systems ASCII STL Facet Block",
                            message=f"Line {line_no}: unbalanced `endfacet`.",
                            location=f"line:{line_no}",
                        )
                    )
                facet_open = 0
                facet_count += 1

        if facet_count == 0:
            findings.append(
                SpatialFinding(
                    code="STL_ASCII_ZERO_FACETS",
                    severity="error",
                    clause="3D Systems ASCII STL Geometry",
                    message="ASCII STL contains 0 valid `facet normal ... endfacet` triangles.",
                )
            )
        metrics["triangle_count"] = facet_count
    else:
        subformat = "STL_BINARY"
        if len(raw) < 84:
            findings.append(
                SpatialFinding(
                    code="STL_BINARY_TOO_SHORT",
                    severity="error",
                    clause="3D Systems Binary STL Layout (80-byte header + uint32 count)",
                    message=f"Binary STL is {len(raw)} bytes; minimum length is 84 bytes.",
                )
            )
        else:
            tri_count = struct.unpack("<I", raw[80:84])[0]
            expected_len = 84 + 50 * tri_count
            metrics["triangle_count"] = tri_count
            metrics["expected_byte_length"] = expected_len
            if tri_count == 0:
                findings.append(
                    SpatialFinding(
                        code="STL_BINARY_ZERO_TRIANGLES",
                        severity="error",
                        clause="3D Systems Binary STL Triangle Count",
                        message="Binary STL declares 0 triangles.",
                    )
                )
            if len(raw) != expected_len:
                findings.append(
                    SpatialFinding(
                        code="STL_BINARY_LENGTH_MISMATCH",
                        severity="error",
                        clause="3D Systems Binary STL Byte Rule (`84 + 50 * count`)",
                        message=f"Binary STL declares {tri_count} triangles (expected {expected_len} bytes), but actual file size is {len(raw)} bytes.",
                    )
                )
            else:
                for i in range(min(tri_count, 5000)):
                    off = 84 + i * 50
                    floats = struct.unpack("<12f", raw[off : off + 48])
                    if not all(math.isfinite(v) for v in floats):
                        findings.append(
                            SpatialFinding(
                                code="STL_BINARY_NONFINITE_COORDINATE",
                                severity="error",
                                clause="3D Systems Binary STL IEEE 754 Float32",
                                message=f"Facet {i} contains NaN or Infinite float32 coordinates.",
                                location=f"facet:{i}",
                            )
                        )
                        break

    valid = not any(f.severity == "error" for f in findings)
    return SpatialValidationReport(
        path=path_str,
        format_id="STL",
        subformat=subformat,
        organizing_body=spec.organizing_body,
        standard_ids=list(spec.standard_ids),
        valid=valid,
        byte_length=len(raw),
        summary_metrics=metrics,
        findings=findings,
    )


THREE_MF_CORE_NS = "http://schemas.microsoft.com/3dmanufacturing/core/2015/02"


def _validate_three_mf(raw: bytes, path_str: str | None) -> SpatialValidationReport:
    spec = SPATIAL_STANDARDS_REGISTRY["THREE_MF"]
    findings: list[SpatialFinding] = []
    metrics: dict[str, Any] = {}

    if not zipfile.is_zipfile(io.BytesIO(raw)):
        findings.append(
            SpatialFinding(
                code="3MF_NOT_A_ZIP_PACKAGE",
                severity="error",
                clause="3MF Core Spec Clause 2.1 (Open Packaging Conventions ZIP)",
                message="File is not a valid OPC ZIP archive.",
            )
        )
        return SpatialValidationReport(
            path=path_str,
            format_id="THREE_MF",
            subformat="3MF_OPC_ZIP",
            organizing_body=spec.organizing_body,
            standard_ids=list(spec.standard_ids),
            valid=False,
            byte_length=len(raw),
            summary_metrics=metrics,
            findings=findings,
        )

    with zipfile.ZipFile(io.BytesIO(raw), "r") as zf:
        names = set(zf.namelist())
        metrics["archive_entries"] = sorted(names)
        if "[Content_Types].xml" not in names:
            findings.append(
                SpatialFinding(
                    code="3MF_MISSING_CONTENT_TYPES",
                    severity="error",
                    clause="3MF Core Spec Clause 2.2 ([Content_Types].xml)",
                    message="OPC package is missing required `[Content_Types].xml` part.",
                )
            )
        model_path = "3D/3dmodel.model"
        if model_path not in names:
            alt_models = [n for n in names if n.lower().endswith(".model")]
            if alt_models:
                model_path = alt_models[0]
            else:
                findings.append(
                    SpatialFinding(
                        code="3MF_MISSING_3DMODEL_PART",
                        severity="error",
                        clause="3MF Core Spec Clause 2.3 (3D Model Part)",
                        message="OPC package is missing `3D/3dmodel.model` XML payload.",
                    )
                )
                model_path = ""

        if model_path:
            xml_bytes = zf.read(model_path)
            try:
                root = ET.fromstring(xml_bytes)
            except ET.ParseError as exc:
                findings.append(
                    SpatialFinding(
                        code="3MF_INVALID_MODEL_XML",
                        severity="error",
                        clause="3MF Core Spec Clause 3 (XML Structure)",
                        message=f"Failed to parse `{model_path}` XML: {exc}",
                    )
                )
                root = None

            if root is not None:
                tag = root.tag
                ns = tag[1:].split("}")[0] if tag.startswith("{") else ""
                metrics["xml_namespace"] = ns
                if ns != THREE_MF_CORE_NS:
                    findings.append(
                        SpatialFinding(
                            code="3MF_INVALID_NAMESPACE",
                            severity="error",
                            clause="3MF Core Spec Clause 3.1 (Model Namespace)",
                            message=f"Expected 3MF namespace `{THREE_MF_CORE_NS}`, found `{ns}`.",
                        )
                    )
                ns_prefix = f"{{{ns}}}" if ns else ""
                meshes = root.findall(f".//{ns_prefix}mesh")
                metrics["mesh_count"] = len(meshes)
                if not meshes:
                    findings.append(
                        SpatialFinding(
                            code="3MF_NO_MESH_ELEMENTS",
                            severity="error",
                            clause="3MF Core Spec Clause 4.1 (Mesh)",
                            message="`<model>` contains no `<mesh>` elements.",
                        )
                    )
                total_v = 0
                total_t = 0
                for m_idx, mesh_el in enumerate(meshes):
                    v_parent = mesh_el.find(f"{ns_prefix}vertices")
                    t_parent = mesh_el.find(f"{ns_prefix}triangles")
                    verts = v_parent.findall(f"{ns_prefix}vertex") if v_parent is not None else []
                    tris = t_parent.findall(f"{ns_prefix}triangle") if t_parent is not None else []
                    v_len = len(verts)
                    t_len = len(tris)
                    total_v += v_len
                    total_t += t_len
                    if v_len < 3 or t_len < 1:
                        findings.append(
                            SpatialFinding(
                                code="3MF_EMPTY_MESH_GEOMETRY",
                                severity="error",
                                clause="3MF Core Spec Clause 4.1.1-4.1.2",
                                message=f"Mesh {m_idx} must contain >= 3 `<vertex>` and >= 1 `<triangle>` (found {v_len} vertices, {t_len} triangles).",
                            )
                        )
                    for t_idx, tri_el in enumerate(tris):
                        try:
                            v1 = int(tri_el.attrib["v1"])
                            v2 = int(tri_el.attrib["v2"])
                            v3 = int(tri_el.attrib["v3"])
                        except (KeyError, ValueError):
                            findings.append(
                                SpatialFinding(
                                    code="3MF_INVALID_TRIANGLE_ATTRIBUTES",
                                    severity="error",
                                    clause="3MF Core Spec Clause 4.1.2 (`<triangle v1 v2 v3/>`)",
                                    message=f"Mesh {m_idx} triangle {t_idx} is missing integer `v1`, `v2`, `v3` attributes.",
                                )
                            )
                            continue
                        if not (0 <= v1 < v_len and 0 <= v2 < v_len and 0 <= v3 < v_len):
                            findings.append(
                                SpatialFinding(
                                    code="3MF_TRIANGLE_INDEX_OUT_OF_RANGE",
                                    severity="error",
                                    clause="3MF Core Spec Clause 4.1.2",
                                    message=f"Mesh {m_idx} triangle {t_idx} references vertex indices ({v1}, {v2}, {v3}) outside [0, {v_len - 1}].",
                                )
                            )
                metrics["vertex_count"] = total_v
                metrics["triangle_count"] = total_t

    valid = not any(f.severity == "error" for f in findings)
    return SpatialValidationReport(
        path=path_str,
        format_id="THREE_MF",
        subformat="3MF_OPC_ZIP",
        organizing_body=spec.organizing_body,
        standard_ids=list(spec.standard_ids),
        valid=valid,
        byte_length=len(raw),
        summary_metrics=metrics,
        findings=findings,
    )


def _validate_usd(raw: bytes, path_str: str | None) -> SpatialValidationReport:
    spec = SPATIAL_STANDARDS_REGISTRY["USD"]
    findings: list[SpatialFinding] = []
    text = raw.decode("utf-8", errors="replace")
    lines = text.splitlines()
    first_line = lines[0].strip() if lines else ""

    if not re.match(r"^#usda\s+1\.0\b", first_line):
        findings.append(
            SpatialFinding(
                code="USD_MISSING_MAGIC_HEADER",
                severity="error",
                clause="OpenUSD USDA Grammar (`#usda 1.0`)",
                message=f"First line of `.usda` file must be `#usda 1.0`, found {first_line!r}.",
                location="line:1",
            )
        )

    open_braces = text.count("{")
    close_braces = text.count("}")
    if open_braces != close_braces or open_braces == 0:
        findings.append(
            SpatialFinding(
                code="USD_UNBALANCED_BRACES",
                severity="error",
                clause="OpenUSD Prim Block Syntax",
                message=f"Unbalanced or missing prim braces: `{open_braces}` opening vs `{close_braces}` closing.",
            )
        )

    has_prim = bool(re.search(r'\bdef\s+(Xform|Mesh)\s+"[^"]+"', text))
    if not has_prim:
        findings.append(
            SpatialFinding(
                code="USD_MISSING_PRIM_DEF",
                severity="error",
                clause="OpenUSD UsdGeomMesh / UsdGeomXform Schema",
                message='USDA stage must declare at least one `def Xform "..."` or `def Mesh "..."` prim.',
            )
        )

    points_match = re.search(r"point3f\[\]\s+points\s*=\s*\[(.*?)\]", text, re.DOTALL)
    counts_match = re.search(r"int\[\]\s+faceVertexCounts\s*=\s*\[(.*?)\]", text, re.DOTALL)
    indices_match = re.search(r"int\[\]\s+faceVertexIndices\s*=\s*\[(.*?)\]", text, re.DOTALL)

    point_tuples = re.findall(r"\(\s*([-+0-9.eE]+)\s*,\s*([-+0-9.eE]+)\s*,\s*([-+0-9.eE]+)\s*\)", points_match.group(1)) if points_match else []
    face_counts = [int(x) for x in re.findall(r"[-+]?\d+", counts_match.group(1))] if counts_match else []
    face_indices = [int(x) for x in re.findall(r"[-+]?\d+", indices_match.group(1))] if indices_match else []

    if re.search(r'\bdef\s+Mesh\b', text):
        if not points_match or len(point_tuples) < 3:
            findings.append(
                SpatialFinding(
                    code="USD_MESH_MISSING_POINTS",
                    severity="error",
                    clause="OpenUSD UsdGeomMesh (`point3f[] points`)",
                    message="`def Mesh` must declare `point3f[] points` with at least 3 points.",
                )
            )
        if not counts_match or not face_counts:
            findings.append(
                SpatialFinding(
                    code="USD_MESH_MISSING_FACE_COUNTS",
                    severity="error",
                    clause="OpenUSD UsdGeomMesh (`int[] faceVertexCounts`)",
                    message="`def Mesh` must declare non-empty `int[] faceVertexCounts`.",
                )
            )
        if not indices_match or not face_indices:
            findings.append(
                SpatialFinding(
                    code="USD_MESH_MISSING_FACE_INDICES",
                    severity="error",
                    clause="OpenUSD UsdGeomMesh (`int[] faceVertexIndices`)",
                    message="`def Mesh` must declare non-empty `int[] faceVertexIndices`.",
                )
            )
        if face_counts and face_indices and sum(face_counts) != len(face_indices):
            findings.append(
                SpatialFinding(
                    code="USD_MESH_TOPOLOGY_SUM_MISMATCH",
                    severity="error",
                    clause="OpenUSD UsdGeomMesh Topology Invariant",
                    message=f"Sum of `faceVertexCounts` ({sum(face_counts)}) does not match `len(faceVertexIndices)` ({len(face_indices)}).",
                )
            )
        if point_tuples and face_indices:
            max_pt = len(point_tuples)
            bad = [idx for idx in face_indices if idx < 0 or idx >= max_pt]
            if bad:
                findings.append(
                    SpatialFinding(
                        code="USD_MESH_INDEX_OUT_OF_RANGE",
                        severity="error",
                        clause="OpenUSD UsdGeomMesh Index Bounds",
                        message=f"`faceVertexIndices` contains out-of-range point index {bad[0]} (points count = {max_pt}).",
                    )
                )

    valid = not any(f.severity == "error" for f in findings)
    return SpatialValidationReport(
        path=path_str,
        format_id="USD",
        subformat="USDA_ASCII_1.0",
        organizing_body=spec.organizing_body,
        standard_ids=list(spec.standard_ids),
        valid=valid,
        byte_length=len(raw),
        summary_metrics={
            "point_count": len(point_tuples),
            "face_count": len(face_counts),
            "face_vertex_index_count": len(face_indices),
        },
        findings=findings,
    )


def _validate_step(raw: bytes, path_str: str | None) -> SpatialValidationReport:
    spec = SPATIAL_STANDARDS_REGISTRY["STEP"]
    findings: list[SpatialFinding] = []
    text = raw.decode("utf-8", errors="replace")

    if not re.search(r"^\s*ISO-10303-21\s*;", text):
        findings.append(
            SpatialFinding(
                code="STEP_MISSING_OPEN_TOKEN",
                severity="error",
                clause="ISO 10303-21 Clause 7.2 (`ISO-10303-21;`)",
                message="STEP file must begin with `ISO-10303-21;` token.",
            )
        )
    if not re.search(r"END-ISO-10303-21\s*;\s*$", text):
        findings.append(
            SpatialFinding(
                code="STEP_MISSING_CLOSE_TOKEN",
                severity="error",
                clause="ISO 10303-21 Clause 7.2 (`END-ISO-10303-21;`)",
                message="STEP file must end with `END-ISO-10303-21;` token.",
            )
        )
    if "HEADER;" not in text:
        findings.append(
            SpatialFinding(
                code="STEP_MISSING_HEADER_SECTION",
                severity="error",
                clause="ISO 10303-21 Clause 8 (Header Section)",
                message="STEP file is missing `HEADER;` section.",
            )
        )
    else:
        for req_header in ("FILE_DESCRIPTION", "FILE_NAME", "FILE_SCHEMA"):
            if req_header not in text:
                findings.append(
                    SpatialFinding(
                        code=f"STEP_MISSING_{req_header}",
                        severity="warning",
                        clause="ISO 10303-21 Clause 8.2",
                        message=f"HEADER section should declare `{req_header}`.",
                    )
                )
    if "DATA;" not in text:
        findings.append(
            SpatialFinding(
                code="STEP_MISSING_DATA_SECTION",
                severity="error",
                clause="ISO 10303-21 Clause 10 (Data Section)",
                message="STEP file is missing `DATA;` section.",
            )
        )
    entities = re.findall(r"#(\d+)\s*=\s*([A-Z0-9_]+)\s*\(", text)
    if not entities:
        findings.append(
            SpatialFinding(
                code="STEP_EMPTY_DATA_ENTITIES",
                severity="error",
                clause="ISO 10303-21 Clause 10.2 (Entity Instances)",
                message="DATA section contains 0 `#id = ENTITY(...)` instances.",
            )
        )

    valid = not any(f.severity == "error" for f in findings)
    return SpatialValidationReport(
        path=path_str,
        format_id="STEP",
        subformat="ISO_10303_21_CLEAR_TEXT",
        organizing_body=spec.organizing_body,
        standard_ids=list(spec.standard_ids),
        valid=valid,
        byte_length=len(raw),
        summary_metrics={
            "entity_count": len(entities),
            "sample_entities": [e[1] for e in entities[:10]],
        },
        findings=findings,
    )


def _validate_gerber(raw: bytes, path_str: str | None) -> SpatialValidationReport:
    spec = SPATIAL_STANDARDS_REGISTRY["GERBER"]
    findings: list[SpatialFinding] = []
    text = raw.decode("utf-8", errors="replace")

    fs_match = re.search(r"%FSLAX(\d)(\d)Y(\d)(\d)\*%", text)
    if not fs_match:
        findings.append(
            SpatialFinding(
                code="GERBER_MISSING_FORMAT_SPEC",
                severity="error",
                clause="Ucamco Gerber Spec Clause 4.1 (`%FSLAX...Y...*%`)",
                message="Gerber file is missing required `%FSLAX<int><dec>Y<int><dec>*%` Coordinate Format Specification.",
            )
        )

    mo_match = re.search(r"%MO(MM|IN)\*%", text)
    if not mo_match:
        findings.append(
            SpatialFinding(
                code="GERBER_MISSING_UNIT_MODE",
                severity="error",
                clause="Ucamco Gerber Spec Clause 4.2 (`%MOMM*%` / `%MOIN*%`)",
                message="Gerber file is missing required `%MOMM*%` or `%MOIN*%` Unit Mode statement.",
            )
        )

    apertures = re.findall(r"%ADD(\d+)([A-Za-z_][A-Za-z0-9_]*)(?:,[^*]*)?\*%", text)
    if not apertures:
        findings.append(
            SpatialFinding(
                code="GERBER_MISSING_APERTURE_DEF",
                severity="error",
                clause="Ucamco Gerber Spec Clause 4.3 (`%ADD...*%`)",
                message="Gerber file defines 0 `%ADD...*%` apertures.",
            )
        )

    if not re.search(r"\bM02\*", text):
        findings.append(
            SpatialFinding(
                code="GERBER_MISSING_M02_EOF",
                severity="error",
                clause="Ucamco Gerber Spec Clause 4.13 (`M02*`)",
                message="Gerber file is missing required `M02*` end-of-file command.",
            )
        )

    draw_ops = len(re.findall(r"D0[123]\*", text))
    valid = not any(f.severity == "error" for f in findings)
    return SpatialValidationReport(
        path=path_str,
        format_id="GERBER",
        subformat="GERBER_RS274X",
        organizing_body=spec.organizing_body,
        standard_ids=list(spec.standard_ids),
        valid=valid,
        byte_length=len(raw),
        summary_metrics={
            "units": mo_match.group(1) if mo_match else None,
            "aperture_count": len(apertures),
            "operation_count": draw_ops,
        },
        findings=findings,
    )


def validate_against_standard(
    source: str | Path | bytes,
    format_id: str | None = None,
) -> SpatialValidationReport:
    """Validate any 3D mesh, CAD, or PCB manufacturing file against its governing body specification."""
    raw, path_str = _read_source_bytes(source)
    resolved_fmt = (
        (get_standard_spec(format_id).format_id if get_standard_spec(format_id) else format_id.upper())
        if format_id
        else detect_spatial_format(raw, filename_hint=path_str)
    )

    if resolved_fmt in ("GLTF", "GLB"):
        return _validate_gltf_or_glb(raw, path_str)
    if resolved_fmt == "OBJ":
        return _validate_obj(raw, path_str)
    if resolved_fmt == "STL":
        return _validate_stl(raw, path_str)
    if resolved_fmt in ("THREE_MF", "3MF"):
        return _validate_three_mf(raw, path_str)
    if resolved_fmt in ("USD", "USDA"):
        return _validate_usd(raw, path_str)
    if resolved_fmt in ("STEP", "STP"):
        return _validate_step(raw, path_str)
    if resolved_fmt in ("GERBER", "GBR"):
        return _validate_gerber(raw, path_str)

    raise ValueError(f"Unsupported spatial standard format_id: {resolved_fmt!r}")
