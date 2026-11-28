"""Comprehensive test suite for Chroma Canon:
- Standards Registry & Binary Compliance Validator (W3C, ISO/IEC, IETF, AOMedia, CIPA, CompuServe, Adobe, Microsoft)
- W3C SVG 2 / 1.1 Engine (Creation, Path BNF Grammar, Bounding Boxes, Validation, Mutation, Optimization)
- Agentic Visual Feedback Loop (resvg-py Coordinate Grid, BBox Overlay, Pixel Visual Diff & Heatmap)
- Universal Multi-Format Creation, Editing, Inspection, and Any-to-Any Format Conversion (including Raster-to-SVG Vector Tracing)
- Code Puppy Plugin Tools, Slash Commands, Drop-in Installer & FastAPI Live Workbench (:8775)
"""

from __future__ import annotations

from pathlib import Path

import pytest

from chroma_canon.code_puppy_plugin import (
    TOOL_NAMES,
    get_toolset,
    handle_image_command,
    handle_svg_command,
    install_into_code_puppy,
    register_tools_on_target,
    tool_image_convert,
    tool_image_create,
    tool_image_edit,
    tool_image_inspect,
    tool_image_standards_info,
    tool_image_visual_diff,
    tool_svg_create,
    tool_svg_edit,
    tool_svg_render_feedback,
    tool_svg_validate,
)
from chroma_canon.raster_engine import (
    convert_image,
    create_image,
    edit_image,
    inspect_image,
)
from chroma_canon.standards import (
    FORMAT_STANDARDS_REGISTRY,
    get_standard_spec,
    validate_against_standard,
)
from chroma_canon.svg_engine import (
    analyze_svg,
    create_svg,
    edit_svg_element,
    optimize_svg,
    parse_and_validate_path_d,
)
from chroma_canon.visual_feedback import render_svg_visual_feedback, visual_diff


def test_standards_registry_completeness() -> None:
    expected = {"SVG", "PNG", "JPEG", "WEBP", "AVIF", "GIF", "TIFF", "BMP", "ICO", "PDF", "PPM", "TGA"}
    assert expected.issubset(set(FORMAT_STANDARDS_REGISTRY.keys()))
    for fmt_id, spec in FORMAT_STANDARDS_REGISTRY.items():
        assert spec.creating_body
        assert spec.maintaining_body
        assert len(spec.standard_ids) >= 1
        assert len(spec.structural_rules) >= 1
        assert get_standard_spec(fmt_id) == spec
        for ext in spec.extensions:
            assert get_standard_spec(ext) == spec


def test_png_crc_and_structure_validation(tmp_path: Path) -> None:
    png_file = tmp_path / "valid.png"
    create_image(png_file, width=64, height=64, background="#06B6D4", pattern="checkerboard")
    rep = validate_against_standard(png_file)
    assert rep.valid is True
    assert rep.format_id == "PNG"
    assert rep.structure_summary["width"] == 64
    assert rep.structure_summary["crc_errors"] == 0
    assert "IHDR" in rep.structure_summary["chunks"]
    assert "IEND" in rep.structure_summary["chunks"]

    # Corrupt a byte inside the IHDR CRC-32 and verify W3C PNG Sec 5.5 catches it
    raw = bytearray(png_file.read_bytes())
    raw[25] ^= 0xFF
    corrupted_rep = validate_against_standard(bytes(raw), filename_hint="corrupt.png")
    assert corrupted_rep.valid is False
    assert any(f.code == "PNG_CRC_MISMATCH" for f in corrupted_rep.findings)


def test_svg_engine_create_analyze_validate_edit_and_optimize(tmp_path: Path) -> None:
    svg_path = tmp_path / "badge.svg"
    svg_xml = create_svg(
        width=200,
        height=100,
        title="Agentic Badge",
        desc="W3C SVG 2 unit test",
        background="#18181B",
        elements=[
            {
                "tag": "defs",
                "children": [
                    {
                        "tag": "linearGradient",
                        "id": "used-grad",
                        "children": [
                            {"tag": "stop", "offset": "0%", "stop_color": "#06B6D4"},
                            {"tag": "stop", "offset": "100%", "stop_color": "#10B981"},
                        ],
                    },
                    {
                        "tag": "linearGradient",
                        "id": "unused-grad",
                        "children": [{"tag": "stop", "offset": "0%", "stop_color": "#FF0000"}],
                    },
                ],
            },
            {"tag": "circle", "id": "dot", "cx": 40, "cy": 50, "r": 20, "fill": "url(#used-grad)"},
            {"tag": "path", "id": "wave", "d": "M 70 50 Q 95 25 120 50 T 170 50", "stroke": "#F4F4F5", "stroke_width": 3},
            {"tag": "text", "id": "label", "x": 120, "y": 82, "fill": "#E4E4E7", "text_anchor": "middle", "text": "CANON"},
        ],
        output_path=svg_path,
    )
    assert svg_path.is_file()

    rep = analyze_svg(svg_xml)
    assert rep.valid_xml is True
    assert rep.valid_w3c_svg is True
    assert rep.has_title is True
    assert rep.has_desc is True
    assert "used-grad" in rep.referenced_ids
    assert "unused-grad" in rep.unused_defs_ids
    assert rep.computed_content_bbox is not None

    # Edit element and auto-fit viewBox
    edit_svg_element(
        svg_path,
        target_id="dot",
        action="update",
        attributes={"r": "24", "stroke": "#FFFFFF"},
    )
    edit_svg_element(svg_path, action="fit_viewbox", padding=4.0)
    opt = optimize_svg(svg_path, remove_unused_defs=True, precision=2, output_path=svg_path)
    assert "unused-grad" in opt["removed_unused_defs"]

    rep_after = analyze_svg(svg_path)
    assert rep_after.valid_w3c_svg is True
    assert "unused-grad" not in rep_after.defined_ids


def test_svg_validation_catches_bad_path_broken_refs_and_clipping() -> None:
    bad_svg = """<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 100 100">
      <rect id="dup" x="10" y="10" width="20" height="20" fill="url(#missing-gradient)" />
      <circle id="dup" cx="250" cy="250" r="40" fill="#06B6D4" />
      <path id="broken-path" d="L 10 20 C 1 2" stroke="#FFF" />
    </svg>"""
    rep = analyze_svg(bad_svg)
    assert rep.valid_xml is True
    assert rep.valid_w3c_svg is False
    codes = {f.code for f in rep.findings}
    assert "SVG_DUPLICATE_ID" in codes
    assert "SVG_BROKEN_URL_REFERENCE" in codes
    assert "SVG_ELEMENT_OUTSIDE_VIEWBOX" in codes
    assert "SVG_INVALID_PATH_DATA" in codes

    cmds, errs, _ = parse_and_validate_path_d("L 10 20 C 1 2")
    assert len(errs) >= 2


def test_visual_feedback_and_visual_diff(tmp_path: Path) -> None:
    svg_a = tmp_path / "a.svg"
    svg_b = tmp_path / "b.svg"
    preview_png = tmp_path / "feedback.png"
    diff_png = tmp_path / "diff.png"

    create_svg(
        width=256,
        height=256,
        background="#18181B",
        elements=[{"tag": "circle", "id": "c1", "cx": 128, "cy": 128, "r": 60, "fill": "#06B6D4"}],
        output_path=svg_a,
    )
    create_svg(
        width=256,
        height=256,
        background="#18181B",
        elements=[{"tag": "circle", "id": "c1", "cx": 148, "cy": 128, "r": 60, "fill": "#EC4899"}],
        output_path=svg_b,
    )

    fb = render_svg_visual_feedback(
        svg_a,
        width=512,
        grid=True,
        show_bboxes=True,
        save_preview_path=preview_png,
    )
    assert preview_png.is_file()
    assert fb["width"] == 512
    assert fb["height"] == 512
    assert fb["render_time_ms"] >= 0.0
    assert validate_against_standard(preview_png).valid is True

    diff_res = visual_diff(svg_a, svg_b, output_path=diff_png)
    assert diff_res["identical"] is False
    assert diff_res["changed_pixels"] > 0
    assert diff_res["diff_bbox"] is not None
    assert diff_png.is_file()


@pytest.mark.parametrize(
    "ext,expected_fmt",
    [
        (".png", "PNG"),
        (".jpg", "JPEG"),
        (".webp", "WEBP"),
        (".avif", "AVIF"),
        (".gif", "GIF"),
        (".tiff", "TIFF"),
        (".bmp", "BMP"),
        (".ico", "ICO"),
        (".pdf", "PDF"),
        (".ppm", "PPM"),
        (".tga", "TGA"),
        (".svg", "SVG"),
    ],
)
def test_universal_conversion_and_standard_validation(tmp_path: Path, ext: str, expected_fmt: str) -> None:
    src_svg = tmp_path / "source.svg"
    create_svg(
        width=64,
        height=64,
        background="#18181B",
        elements=[
            {"tag": "rect", "id": "box", "x": 12, "y": 12, "width": 40, "height": 40, "rx": 6, "fill": "#10B981"}
        ],
        output_path=src_svg,
    )

    target_file = tmp_path / f"converted{ext}"
    res = convert_image(src_svg, target_file)
    assert target_file.is_file()
    assert res["target_format"] == expected_fmt
    assert res["valid"] is True

    if expected_fmt not in ("PDF", "ICO"):
        info = inspect_image(target_file)
        assert info["format_id"] == expected_fmt
        assert info["standard_validation"]["valid"] is True


def test_edit_image_pipeline_and_raster_to_svg_trace(tmp_path: Path) -> None:
    base_png = tmp_path / "base.png"
    edited_png = tmp_path / "edited.png"
    traced_svg = tmp_path / "traced.svg"

    create_image(base_png, width=128, height=128, pattern="test_card")
    res = edit_image(
        base_png,
        edited_png,
        operations=[
            {"op": "resize", "width": 64, "height": 64},
            {"op": "pad", "padding": 4, "fill": "#000000"},
            {"op": "adjust", "contrast": 1.1, "brightness": 1.05},
            {"op": "annotate", "shape": "rect", "x": 8, "y": 8, "width": 24, "height": 24, "stroke": "#FFFFFF"},
            {"op": "strip_metadata"},
        ],
    )
    assert res["valid"] is True
    assert res["width"] == 72
    assert res["height"] == 72

    conv = convert_image(edited_png, traced_svg, svg_trace_mode="vector")
    assert conv["target_format"] == "SVG"
    assert conv["valid"] is True
    svg_rep = analyze_svg(traced_svg)
    assert svg_rep.valid_w3c_svg is True
    assert svg_rep.path_count >= 1


def test_code_puppy_plugin_tools_commands_and_installer(tmp_path: Path) -> None:
    svg_out = tmp_path / "puppy.svg"
    res_create = tool_svg_create(
        output_path=str(svg_out),
        width=128,
        height=128,
        title="Puppy Icon",
        background="#09090B",
        elements=[{"tag": "circle", "id": "paw", "cx": 64, "cy": 64, "r": 32, "fill": "#06B6D4"}],
    )
    assert svg_out.is_file()
    assert res_create is not None

    res_edit = tool_svg_edit(str(svg_out), action="update", target_id="paw", attributes={"r": "40"})
    assert res_edit is not None

    res_fb = tool_svg_render_feedback(str(svg_out), width=256, grid=True, show_bboxes=True, emit_terminal_preview=False)
    assert res_fb is not None

    res_val = tool_svg_validate(str(svg_out), optimize=True)
    assert res_val["valid_w3c_svg"] is True

    png_out = tmp_path / "puppy.png"
    res_img = tool_image_create(str(png_out), width=64, height=64, pattern="linear_gradient")
    assert res_img["valid"] is True

    res_insp = tool_image_inspect(str(png_out), include_visual_preview=False)
    assert res_insp["format_id"] == "PNG"

    res_img_edit = tool_image_edit(
        str(png_out),
        operations=[{"op": "flip", "direction": "horizontal"}],
        include_visual_preview=False,
    )
    assert res_img_edit["valid"] is True

    webp_out = tmp_path / "puppy.webp"
    res_conv = tool_image_convert(str(png_out), str(webp_out))
    assert res_conv["target_format"] == "WEBP"

    res_diff = tool_image_visual_diff(str(png_out), str(webp_out))
    assert res_diff is not None

    res_std = tool_image_standards_info("PNG")
    assert res_std["found"] is True
    assert "W3C" in res_std["standard"]["maintaining_body"]

    # Slash command handlers
    assert "VALID" in handle_svg_command(["validate", str(svg_out)])
    assert "Rendered" in handle_svg_command(["view", str(svg_out)])
    assert "PNG" in handle_image_command(["standards", "PNG"])

    # Dummy target registration
    class _DummyToolset:
        def __init__(self) -> None:
            self.registered: dict[str, object] = {}

        def tool_plain(self, *, name: str, metadata: dict[str, object] | None = None):
            def _decorator(fn):
                self.registered[name] = (fn, metadata)
                return fn

            return _decorator

    dummy = _DummyToolset()
    reg_map = register_tools_on_target(dummy)
    assert set(reg_map.keys()) == set(TOOL_NAMES)

    # Drop-in Code Puppy UC bento tools installer
    install_res = install_into_code_puppy(tmp_path / "tools" / "bento", also_install_plugin_bridge=False)
    assert install_res["installed"] is True
    assert len(install_res["uc_tools_installed"]) == 3
    for tool_file in install_res["uc_tools_installed"]:
        assert Path(tool_file).is_file()


def test_llm_nested_attrs_and_content_unpacking_and_cjk_hanko(tmp_path: Path) -> None:
    """Verify that LLM element dicts using `attrs={...}`, `content='狸'`, and nested `<svg>` unpack cleanly."""
    hanko_svg = tmp_path / "hanko.svg"
    res = tool_svg_create(
        output_path=str(hanko_svg),
        width=512,
        height=512,
        viewbox="0 0 48 48",
        title="None",
        desc="Authentic Tanukura Hanko Stamp",
        background=None,
        elements=[
            {"tag": "svg", "attrs": {"xmlns": "http://www.w3.org/2000/svg", "width": "48", "height": "48", "viewBox": "0 0 48 48"}},
            {"tag": "defs"},
            {
                "tag": "linearGradient",
                "id": "sealGrad",
                "attrs": {"x1": "0", "y1": "0", "x2": "0", "y2": "1"},
                "children": [
                    {"tag": "stop", "offset": "0%", "stop-color": "#C83622"},
                    {"tag": "stop", "offset": "100%", "stop-color": "#A62616"},
                ],
            },
            {
                "tag": "rect",
                "attrs": {"width": "48", "height": "48", "rx": "9", "fill": "url(#sealGrad)"},
                "children": [{"tag": "rect"}, {"tag": "rect"}],
            },
            {
                "tag": "rect",
                "attrs": {
                    "x": "2.5",
                    "y": "2.5",
                    "width": "43",
                    "height": "43",
                    "rx": "7",
                    "fill": "none",
                    "stroke": "#FBF4E8",
                    "stroke-opacity": "0.22",
                    "stroke-width": "1",
                },
            },
            {
                "tag": "text",
                "attrs": {
                    "x": "24",
                    "y": "25",
                    "fill": "#FBF4E8",
                    "font-family": "'Yu Mincho','MS Mincho',serif",
                    "font-size": "31",
                    "font-weight": "700",
                    "text-anchor": "middle",
                    "dominant-baseline": "central",
                },
                "content": "狸",
            },
        ],
    )
    svg_text = hanko_svg.read_text(encoding="utf-8")
    assert "attrs=" not in svg_text
    assert ">狸</text>" in svg_text

    payload = getattr(res, "return_value", res)
    assert payload["rendered_pixel_stats"]["is_blank_transparent"] is False
    assert payload["rendered_pixel_stats"]["visible_pixel_percent"] > 80.0
    assert payload["analysis"]["valid_w3c_svg"] is True
    assert payload["analysis"]["text_elements"] == ["狸"]
    assert all(not el.get("out_of_viewbox") for el in payload["analysis"]["elements"])


def test_pydantic_ai_toolset_export() -> None:
    ts = get_toolset()
    assert getattr(ts, "id", None) == "chroma_canon"
    tools_dict = getattr(ts, "tools", {})
    assert set(tools_dict.keys()) == set(TOOL_NAMES)


def test_svg_create_hardened_against_xml_comment_double_hyphens_and_llm_quirks(tmp_path: Path) -> None:
    """Regression test for `not well-formed (invalid token): line 10, column 20` and pydantic-ai contract stability."""
    tail_svg = tmp_path / "tanukura-tail-hardened.svg"
    raw_body_with_traps = """```svg
<!--
  Traced from tanukura-logo.jpg -- eye overseeing everything & git branch nodes:
    o----o----( O )----o----o
    upper pipe -- y 58..82
    lower pipe -- y 124..149
    eye centre -- x 174, y 112 --->
<?xml version="1.0" encoding="UTF-8"?>
<g id="tail" fill="none" stroke="#1C2333" stroke-width="24" stroke-linecap="butt">
  <path id="rail-upper" d="M 0 70 L 96 70 C 132 70, 142 100, 174 100 C 206 100, 216 70, 252 70 L 880 70"/>
  <path id="rail-lower" d="M 0 136 L 96 136 C 132 136, 142 124, 174 124 C 206 124, 216 136, 252 136 L 880 136"/>
</g>
<circle id="eye-ring" cx=174 cy=112 r=26 fill="#1C2333"/>
<circle id="eye-pupil" cx="174" cy="112" r="15" fill="#FBF4E8"/>
<text id="label" x="480" y="40" fill="#1C2333">Eye &amp; Git Nodes & Branches</text>
<!-- unclosed trailing comment -- with double hyphens
```"""
    res = tool_svg_create(
        output_path=str(tail_svg),
        width=960,
        height=160,
        viewbox="0 0 960 160",
        title="Tanukura Tail & Git Nodes",
        background="#00000000",
        elements='[{"tag": "circle", "id": "node-1", "cx": 60, "cy": 70, "r": 8, "fill": "#C83622"}]',
        raw_body=raw_body_with_traps,
    )
    assert tail_svg.is_file()
    payload = getattr(res, "return_value", res)
    assert payload["analysis"]["valid_xml"] is True
    assert payload["analysis"]["valid_w3c_svg"] is True

    # Verify irrecoverable XML or missing files return structured error dicts instead of crashing pydantic-ai
    bad_res = tool_svg_create(
        output_path=str(tmp_path / "broken.svg"),
        raw_body="<g><circle cx='10'></rect></g>",
    )
    assert isinstance(bad_res, dict)
    assert bad_res["ok"] is False
    assert bad_res["success"] is False
    assert bad_res["valid_xml"] is False
    assert "Line" in bad_res["error"]

    bad_edit = tool_svg_edit(str(tail_svg), action="delete", target_id="nonexistent-id")
    assert isinstance(bad_edit, dict)
    assert bad_edit["ok"] is False
    assert "nonexistent-id" in bad_edit["error"]

    bad_img = tool_image_inspect(str(tmp_path / "missing-file.png"))
    assert isinstance(bad_img, dict)
    assert bad_img["ok"] is False
