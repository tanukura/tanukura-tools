"""Comprehensive test suite for Mesh Marshal (`mesh-marshal`)."""

from __future__ import annotations

import importlib.util
import io
import json
import struct
import zipfile
from pathlib import Path

import pytest
from PIL import Image
from typer.testing import CliRunner

from mesh_marshal import (
    SPATIAL_STANDARDS_REGISTRY,
    TOOL_NAMES,
    MeshData,
    analyze_mesh_topology,
    build_primitive_mesh_data,
    convert_mesh,
    create_primitive_mesh,
    get_standard_spec,
    get_toolset,
    install_into_code_puppy,
    load_mesh,
    mesh_analyze_topology,
    mesh_convert,
    mesh_create_primitive,
    mesh_render_views,
    mesh_standards_info,
    mesh_validate,
    render_mesh_contact_sheet,
    save_mesh,
    validate_against_standard,
)
from mesh_marshal.cli import app

runner = CliRunner()


# ---------------------------------------------------------------------------
# 1. Governing Standards Registry & All 7 Format Validators
# ---------------------------------------------------------------------------


def test_standards_registry_completeness() -> None:
    expected = {"GLTF", "OBJ", "STL", "THREE_MF", "USD", "STEP", "GERBER"}
    assert set(SPATIAL_STANDARDS_REGISTRY.keys()) == expected
    for fmt_id in expected:
        spec = get_standard_spec(fmt_id)
        assert spec is not None
        assert spec.format_id == fmt_id
        assert len(spec.validation_rules) >= 3
    # Aliases and extensions
    assert get_standard_spec("GLB") is not None
    assert get_standard_spec(".glb").format_id == "GLTF"
    assert get_standard_spec(".3mf").format_id == "THREE_MF"
    assert get_standard_spec(".usda").format_id == "USD"
    assert get_standard_spec(".stp").format_id == "STEP"
    assert get_standard_spec(".gbr").format_id == "GERBER"


def test_validate_gltf_and_glb_valid_and_invalid(tmp_path: Path) -> None:
    gltf_path = tmp_path / "cube.gltf"
    glb_path = tmp_path / "cube.glb"
    create_primitive_mesh(gltf_path, primitive="cube", size=2.0)
    create_primitive_mesh(glb_path, primitive="cube", size=2.0)

    rep_gltf = validate_against_standard(gltf_path)
    assert rep_gltf.valid is True
    assert rep_gltf.format_id == "GLTF"
    assert rep_gltf.subformat == "GLTF_JSON"
    assert rep_gltf.summary_metrics["mesh_count"] == 1

    rep_glb = validate_against_standard(glb_path)
    assert rep_glb.valid is True
    assert rep_glb.format_id == "GLTF"
    assert rep_glb.subformat == "GLB_BINARY"
    assert rep_glb.summary_metrics["glb_version"] == 2

    # Invalid glTF version and out-of-range accessor
    bad_gltf = tmp_path / "bad.gltf"
    bad_gltf.write_text(
        json.dumps(
            {
                "asset": {"version": "1.0"},
                "meshes": [{"primitives": [{"attributes": {"POSITION": 99}}]}],
                "accessors": [],
                "bufferViews": [],
                "buffers": [],
            }
        ),
        encoding="utf-8",
    )
    rep_bad = validate_against_standard(bad_gltf)
    assert rep_bad.valid is False
    codes = {f.code for f in rep_bad.findings}
    assert "GLTF_INVALID_ASSET_VERSION" in codes
    assert "GLTF_ACCESSOR_OUT_OF_RANGE" in codes

    # Invalid GLB header magic & length
    bad_glb = tmp_path / "bad.glb"
    bad_glb.write_bytes(struct.pack("<III", 0x12345678, 2, 999) + b"\x00" * 12)
    rep_bad_glb = validate_against_standard(bad_glb)
    assert rep_bad_glb.valid is False
    glb_codes = {f.code for f in rep_bad_glb.findings}
    assert "GLB_INVALID_MAGIC" in glb_codes
    assert "GLB_LENGTH_MISMATCH" in glb_codes


def test_validate_obj_valid_and_out_of_bounds_indices(tmp_path: Path) -> None:
    obj_path = tmp_path / "pyramid.obj"
    create_primitive_mesh(obj_path, primitive="pyramid")
    rep = validate_against_standard(obj_path)
    assert rep.valid is True
    assert rep.format_id == "OBJ"
    assert rep.summary_metrics["vertex_count"] == 5
    assert rep.summary_metrics["face_count"] == 6

    bad_obj = tmp_path / "bad.obj"
    bad_obj.write_text(
        "v 0.0 0.0 0.0\nv 1.0 0.0 0.0\nv 0.0 1.0 0.0\nf 1 2 99\n",
        encoding="utf-8",
    )
    rep_bad = validate_against_standard(bad_obj)
    assert rep_bad.valid is False
    assert any(f.code == "OBJ_FACE_VERTEX_INDEX_OUT_OF_RANGE" for f in rep_bad.findings)


def test_validate_stl_ascii_and_binary(tmp_path: Path) -> None:
    bin_stl = tmp_path / "octa_bin.stl"
    asc_stl = tmp_path / "octa_asc.stl"
    create_primitive_mesh(bin_stl, primitive="octahedron", ascii_stl=False)
    create_primitive_mesh(asc_stl, primitive="octahedron", ascii_stl=True)

    rep_bin = validate_against_standard(bin_stl)
    assert rep_bin.valid is True
    assert rep_bin.subformat == "STL_BINARY"
    assert rep_bin.summary_metrics["triangle_count"] == 8
    assert rep_bin.byte_length == 84 + 50 * 8

    rep_asc = validate_against_standard(asc_stl)
    assert rep_asc.valid is True
    assert rep_asc.subformat == "STL_ASCII"
    assert rep_asc.summary_metrics["triangle_count"] == 8

    # Corrupt binary STL length
    bad_bin = tmp_path / "bad_bin.stl"
    bad_bin.write_bytes(bin_stl.read_bytes()[:-10])
    rep_bad_bin = validate_against_standard(bad_bin)
    assert rep_bad_bin.valid is False
    assert any(f.code == "STL_BINARY_LENGTH_MISMATCH" for f in rep_bad_bin.findings)

    # Corrupt ASCII STL missing endsolid
    bad_asc = tmp_path / "bad_asc.stl"
    bad_asc.write_text("solid broken\nfacet normal 0 0 1\nouter loop\nvertex 0 0 0\nvertex 1 0 0\nendloop\nendfacet\n", encoding="utf-8")
    rep_bad_asc = validate_against_standard(bad_asc)
    assert rep_bad_asc.valid is False
    codes = {f.code for f in rep_bad_asc.findings}
    assert "STL_ASCII_MISSING_ENDSOLID" in codes
    assert "STL_ASCII_LOOP_VERTEX_COUNT" in codes


def test_validate_three_mf_valid_and_invalid(tmp_path: Path) -> None:
    tmf_path = tmp_path / "part.3mf"
    create_primitive_mesh(tmf_path, primitive="cube")
    rep = validate_against_standard(tmf_path)
    assert rep.valid is True
    assert rep.format_id == "THREE_MF"
    assert rep.summary_metrics["vertex_count"] == 8
    assert rep.summary_metrics["triangle_count"] == 12

    # Invalid 3MF missing [Content_Types].xml and bad triangle index
    bad_3mf = tmp_path / "bad.3mf"
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr(
            "3D/3dmodel.model",
            '<model xmlns="http://schemas.microsoft.com/3dmanufacturing/core/2015/02">'
            "<resources><object id='1'><mesh>"
            "<vertices><vertex x='0' y='0' z='0'/><vertex x='1' y='0' z='0'/><vertex x='0' y='1' z='0'/></vertices>"
            "<triangles><triangle v1='0' v2='1' v3='99'/></triangles>"
            "</mesh></object></resources></model>",
        )
    bad_3mf.write_bytes(buf.getvalue())
    rep_bad = validate_against_standard(bad_3mf)
    assert rep_bad.valid is False
    codes = {f.code for f in rep_bad.findings}
    assert "3MF_MISSING_CONTENT_TYPES" in codes
    assert "3MF_TRIANGLE_INDEX_OUT_OF_RANGE" in codes


def test_validate_usd_valid_and_invalid(tmp_path: Path) -> None:
    usda_path = tmp_path / "stage.usda"
    create_primitive_mesh(usda_path, primitive="pyramid")
    rep = validate_against_standard(usda_path)
    assert rep.valid is True
    assert rep.format_id == "USD"
    assert rep.summary_metrics["point_count"] == 5
    assert rep.summary_metrics["face_count"] == 6

    bad_usda = tmp_path / "bad.usda"
    bad_usda.write_text(
        '#usda 1.0\ndef Mesh "Bad" {\n'
        "  point3f[] points = [(0, 0, 0), (1, 0, 0), (0, 1, 0)]\n"
        "  int[] faceVertexCounts = [3]\n"
        "  int[] faceVertexIndices = [0, 1]\n"
        "}\n",
        encoding="utf-8",
    )
    rep_bad = validate_against_standard(bad_usda)
    assert rep_bad.valid is False
    assert any(f.code == "USD_MESH_TOPOLOGY_SUM_MISMATCH" for f in rep_bad.findings)


def test_validate_step_iso_10303_21(tmp_path: Path) -> None:
    step_path = tmp_path / "bracket.step"
    step_path.write_text(
        """ISO-10303-21;
HEADER;
FILE_DESCRIPTION(('Tanukura Bento CAD Bracket'),'2;1');
FILE_NAME('bracket.step','2026-11-26T07:00:00',('Tanukura'),('Bento'),'MeshMarshal','v0.1.0','');
FILE_SCHEMA(('AUTOMOTIVE_DESIGN { 1 0 10303 214 1 1 1 1 }'));
ENDSEC;
DATA;
#10 = CARTESIAN_POINT('Origin',(0.0,0.0,0.0));
#11 = DIRECTION('Z_Axis',(0.0,0.0,1.0));
#12 = AXIS2_PLACEMENT_3D('Placement',#10,#11,$);
ENDSEC;
END-ISO-10303-21;
""",
        encoding="utf-8",
    )
    rep = validate_against_standard(step_path)
    assert rep.valid is True
    assert rep.format_id == "STEP"
    assert rep.summary_metrics["entity_count"] == 3

    bad_step = tmp_path / "bad.stp"
    bad_step.write_text("HEADER;\nDATA;\nENDSEC;\n", encoding="utf-8")
    rep_bad = validate_against_standard(bad_step)
    assert rep_bad.valid is False
    codes = {f.code for f in rep_bad.findings}
    assert "STEP_MISSING_OPEN_TOKEN" in codes
    assert "STEP_MISSING_CLOSE_TOKEN" in codes
    assert "STEP_EMPTY_DATA_ENTITIES" in codes


def test_validate_gerber_rs274x(tmp_path: Path) -> None:
    gbr_path = tmp_path / "top_copper.gbr"
    gbr_path.write_text(
        """G04 Tanukura Bento PCB Top Copper Layer*
%FSLAX46Y46*%
%MOMM*%
%LPD*%
%ADD10C,0.2500*%
%ADD11R,1.5000X1.5000*%
D10*
X0Y0D02*
X10000000Y15000000D01*
D11*
X10000000Y15000000D03*
M02*
""",
        encoding="utf-8",
    )
    rep = validate_against_standard(gbr_path)
    assert rep.valid is True
    assert rep.format_id == "GERBER"
    assert rep.summary_metrics["units"] == "MM"
    assert rep.summary_metrics["aperture_count"] == 2
    assert rep.summary_metrics["operation_count"] == 3

    bad_gbr = tmp_path / "bad.gbr"
    bad_gbr.write_text("X0Y0D02*\n", encoding="utf-8")
    rep_bad = validate_against_standard(bad_gbr)
    assert rep_bad.valid is False
    codes = {f.code for f in rep_bad.findings}
    assert "GERBER_MISSING_FORMAT_SPEC" in codes
    assert "GERBER_MISSING_UNIT_MODE" in codes
    assert "GERBER_MISSING_APERTURE_DEF" in codes
    assert "GERBER_MISSING_M02_EOF" in codes


# ---------------------------------------------------------------------------
# 2. Primitives, Manifold Topology Analysis & Defect Detection
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("primitive", "expected_v", "expected_f", "expected_watertight"),
    [
        ("cube", 8, 12, True),
        ("pyramid", 5, 6, True),
        ("octahedron", 6, 8, True),
        ("cylinder", 26, 48, True),
        ("grid", 25, 32, False),
    ],
)
def test_primitives_and_topology(
    tmp_path: Path,
    primitive: str,
    expected_v: int,
    expected_f: int,
    expected_watertight: bool,
) -> None:
    out_file = tmp_path / f"{primitive}.obj"
    res = create_primitive_mesh(out_file, primitive=primitive, size=2.0, segments=12 if primitive == "cylinder" else 4)
    assert res["valid_standard"] is True
    topo = analyze_mesh_topology(out_file)
    assert topo.vertex_count == expected_v
    assert topo.triangle_count == expected_f
    assert topo.is_manifold is True
    assert topo.is_watertight is expected_watertight
    if expected_watertight:
        assert topo.euler_characteristic == 2
        assert topo.boundary_edge_count == 0
        assert topo.non_manifold_edge_count == 0
        assert topo.consistent_normals is True
        assert topo.volume > 0.0
    else:
        assert topo.boundary_edge_count > 0


def test_cube_exact_analytical_volume_and_area() -> None:
    cube = build_primitive_mesh_data("cube", size=2.0)
    topo = analyze_mesh_topology(cube)
    assert topo.dimensions == (2.0, 2.0, 2.0)
    assert topo.surface_area == pytest.approx(24.0, rel=1e-5)
    assert topo.volume == pytest.approx(8.0, rel=1e-5)
    assert topo.euler_characteristic == 2


def test_non_manifold_and_boundary_defect_detection(tmp_path: Path) -> None:
    # Start with a cube and remove one face (creates boundary hole) + attach a 3rd fin triangle on edge (0, 1)
    cube = build_primitive_mesh_data("cube", size=2.0)
    broken_faces = list(cube.faces[:-1])  # remove 1 bottom triangle -> boundary edges
    # Add an extra fin triangle sharing edge (4, 5) with two existing triangles -> 3 incident triangles on (4, 5)!
    broken_vertices = list(cube.vertices) + [(0.0, -2.0, 2.0)]
    fin_vertex_idx = len(broken_vertices) - 1
    broken_faces.append((4, 5, fin_vertex_idx))
    # Also add a degenerate zero-area triangle
    broken_faces.append((0, 1, 1))

    defective_mesh = MeshData(
        name="DefectiveMesh",
        vertices=broken_vertices,
        faces=broken_faces,
    )
    defective_path = tmp_path / "defective.obj"
    save_mesh(defective_mesh, defective_path)

    topo = analyze_mesh_topology(defective_path)
    assert topo.is_watertight is False
    assert topo.is_manifold is False
    assert topo.boundary_edge_count >= 2
    assert topo.non_manifold_edge_count >= 1
    assert topo.degenerate_triangle_count >= 1
    assert len(topo.defect_edges) >= 3


# ---------------------------------------------------------------------------
# 3. Any-to-Any Conversion Pipeline (OBJ -> STL -> GLTF -> GLB -> 3MF -> USDA -> OBJ)
# ---------------------------------------------------------------------------


def test_any_to_any_conversion_chain(tmp_path: Path) -> None:
    p_obj = tmp_path / "step1.obj"
    p_stl_bin = tmp_path / "step2_bin.stl"
    p_stl_asc = tmp_path / "step2_asc.stl"
    p_gltf = tmp_path / "step3.gltf"
    p_glb = tmp_path / "step4.glb"
    p_3mf = tmp_path / "step5.3mf"
    p_usda = tmp_path / "step6.usda"
    p_final_obj = tmp_path / "step7.obj"

    create_primitive_mesh(p_obj, primitive="octahedron", size=3.0)

    c1 = convert_mesh(p_obj, p_stl_bin, ascii_stl=False)
    assert c1["valid_standard"] is True and c1["output_subformat"] == "STL_BINARY"

    c1b = convert_mesh(p_stl_bin, p_stl_asc, ascii_stl=True)
    assert c1b["valid_standard"] is True and c1b["output_subformat"] == "STL_ASCII"

    c2 = convert_mesh(p_stl_asc, p_gltf)
    assert c2["valid_standard"] is True and c2["output_subformat"] == "GLTF_JSON"

    c3 = convert_mesh(p_gltf, p_glb)
    assert c3["valid_standard"] is True and c3["output_subformat"] == "GLB_BINARY"

    c4 = convert_mesh(p_glb, p_3mf)
    assert c4["valid_standard"] is True and c4["output_format"] == "THREE_MF"

    c5 = convert_mesh(p_3mf, p_usda)
    assert c5["valid_standard"] is True and c5["output_format"] == "USD"

    c6 = convert_mesh(p_usda, p_final_obj)
    assert c6["valid_standard"] is True and c6["output_format"] == "OBJ"

    final_mesh = load_mesh(p_final_obj)
    final_topo = analyze_mesh_topology(final_mesh)
    assert final_topo.vertex_count == 6
    assert final_topo.triangle_count == 8
    assert final_topo.is_watertight is True
    assert final_topo.is_manifold is True
    assert final_topo.euler_characteristic == 2


# ---------------------------------------------------------------------------
# 4. 4-Panel Orthographic + Isometric Normal-Shaded Contact-Sheet Renderer
# ---------------------------------------------------------------------------


def test_render_mesh_contact_sheet_png(tmp_path: Path) -> None:
    glb_path = tmp_path / "cylinder.glb"
    png_path = tmp_path / "cylinder_contact_sheet.png"
    create_primitive_mesh(glb_path, primitive="cylinder", size=2.5, segments=16)

    fb = render_mesh_contact_sheet(
        glb_path,
        width=960,
        height=720,
        save_preview_path=png_path,
    )
    assert png_path.exists()
    assert len(fb["png_bytes"]) > 2000
    assert fb["width"] == 960
    assert fb["height"] == 720
    assert fb["panels"] == [
        "FRONT - XY",
        "RIGHT - ZY",
        "TOP - XZ",
        "ISOMETRIC 3D + NORMAL SHADING",
    ]
    assert fb["topology"]["is_watertight"] is True

    img = Image.open(io.BytesIO(fb["png_bytes"]))
    assert img.size == (960, 720)
    assert img.format == "PNG"


# ---------------------------------------------------------------------------
# 5. Code Puppy Plugin, pydantic-ai Toolset, UC Installer & CLI
# ---------------------------------------------------------------------------


def test_code_puppy_plugin_tools_and_uc_installer(tmp_path: Path) -> None:
    assert set(TOOL_NAMES) == {
        "mesh_render_views",
        "mesh_create_primitive",
        "mesh_analyze_topology",
        "mesh_validate",
        "mesh_convert",
        "mesh_standards_info",
    }

    toolset = get_toolset()
    assert toolset.id == "mesh_marshal"

    # Test all 6 tool functions directly
    s_info = mesh_standards_info("THREE_MF")
    assert s_info["found"] is True
    assert s_info["standard"]["format_id"] == "THREE_MF"

    mesh_file = tmp_path / "tool_cube.glb"
    created_ret = mesh_create_primitive(str(mesh_file), primitive="cube", size=2.0)
    assert mesh_file.exists()
    assert created_ret is not None

    topo_ret = mesh_analyze_topology(str(mesh_file))
    assert topo_ret["is_watertight"] is True
    assert topo_ret["vertex_count"] == 8

    val_ret = mesh_validate(str(mesh_file))
    assert val_ret["valid"] is True

    conv_file = tmp_path / "tool_cube.3mf"
    conv_ret = mesh_convert(str(mesh_file), str(conv_file))
    assert conv_ret["valid_standard"] is True
    assert conv_file.exists()

    preview_file = tmp_path / "tool_views.png"
    views_ret = mesh_render_views(str(conv_file), save_preview_path=str(preview_file))
    assert preview_file.exists()
    assert views_ret is not None

    # Test Universal Constructor installer into tmp_path
    uc_dir = tmp_path / "uc_bento"
    install_res = install_into_code_puppy(target_dir=uc_dir)
    assert install_res["installed"] is True
    uc_script = uc_dir / "mesh_marshal.py"
    assert uc_script.exists()

    spec = importlib.util.spec_from_file_location("bento_mesh_marshal_uc", uc_script)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    assert mod.TOOL_META["name"] == "mesh_marshal"
    assert mod.TOOL_META["namespace"] == "bento"

    uc_out = mod.mesh_marshal(action="topology", source_path=str(conv_file))
    assert uc_out["is_watertight"] is True


def test_cli_commands(tmp_path: Path) -> None:
    r_std = runner.invoke(app, ["standards", "--json"])
    assert r_std.exit_code == 0
    assert json.loads(r_std.stdout)["count"] == 7

    obj_file = tmp_path / "cli_pyramid.obj"
    png_file = tmp_path / "cli_pyramid.png"
    r_create = runner.invoke(
        app,
        ["create", str(obj_file), "--primitive", "pyramid", "--size", "2.0", "--preview", str(png_file)],
    )
    assert r_create.exit_code == 0
    assert obj_file.exists() and png_file.exists()

    r_val = runner.invoke(app, ["validate", str(obj_file)])
    assert r_val.exit_code == 0
    assert json.loads(r_val.stdout)["valid"] is True

    r_topo = runner.invoke(app, ["topology", str(obj_file)])
    assert r_topo.exit_code == 0
    assert json.loads(r_topo.stdout)["is_watertight"] is True

    glb_file = tmp_path / "cli_pyramid.glb"
    r_conv = runner.invoke(app, ["convert", str(obj_file), str(glb_file)])
    assert r_conv.exit_code == 0
    assert glb_file.exists()

    render_out = tmp_path / "cli_render.png"
    r_ren = runner.invoke(app, ["render", str(glb_file), "-o", str(render_out)])
    assert r_ren.exit_code == 0
    assert render_out.exists()
