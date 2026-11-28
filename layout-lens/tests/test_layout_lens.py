"""Comprehensive test suite for Layout Lens (`layout-lens`)."""

from __future__ import annotations

import importlib.util
import io
import json
from pathlib import Path

from PIL import Image
from typer.testing import CliRunner

from layout_lens import (
    LAYOUT_STANDARDS_REGISTRY,
    TOOL_NAMES,
    audit_html_accessibility_and_layout,
    audit_layout_boxes,
    audit_tui_ansi_screen,
    char_display_width,
    compute_wcag_contrast,
    get_layout_standard_spec,
    get_toolset,
    install_into_code_puppy,
    layout_audit_boxes,
    layout_audit_html,
    layout_audit_tui,
    layout_render_heatmap,
    layout_standards_info,
    layout_wcag_contrast,
    render_layout_heatmap,
)
from layout_lens.cli import app

runner = CliRunner()


# ---------------------------------------------------------------------------
# 1. Standards Registry Tests
# ---------------------------------------------------------------------------


def test_standards_registry_completeness() -> None:
    expected_keys = {"WCAG_22", "WAI_ARIA", "HTML_LIVING", "CSS_BOX_GRID", "ECMA_48_TUI"}
    assert set(LAYOUT_STANDARDS_REGISTRY.keys()) == expected_keys
    for key, spec in LAYOUT_STANDARDS_REGISTRY.items():
        assert spec.standard_id == key
        assert len(spec.invariants) >= 3
        dumped = spec.to_dict()
        assert dumped["standard_id"] == key

    # Alias resolution
    assert get_layout_standard_spec("wcag") is not None
    assert get_layout_standard_spec("wcag").standard_id == "WCAG_22"  # type: ignore[union-attr]
    assert get_layout_standard_spec("aria").standard_id == "WAI_ARIA"  # type: ignore[union-attr]
    assert get_layout_standard_spec("html").standard_id == "HTML_LIVING"  # type: ignore[union-attr]
    assert get_layout_standard_spec("css").standard_id == "CSS_BOX_GRID"  # type: ignore[union-attr]
    assert get_layout_standard_spec("tui").standard_id == "ECMA_48_TUI"  # type: ignore[union-attr]
    assert get_layout_standard_spec("nonexistent_standard") is None


# ---------------------------------------------------------------------------
# 2. WCAG 2.2 Relative Luminance, Contrast & Auto-Remediation Tests
# ---------------------------------------------------------------------------


def test_wcag_contrast_math_and_auto_remediation() -> None:
    # Pure black on pure white -> 21.0:1
    bw = compute_wcag_contrast("#000000", "#FFFFFF")
    assert bw.contrast_ratio == 21.0
    assert bw.fg_luminance == 0.0
    assert bw.bg_luminance == 1.0
    assert bw.aa_normal is True
    assert bw.aaa_normal is True
    assert bw.passes_aa is True
    assert bw.passes_aaa is True
    assert bw.suggested_fg_hex == "#000000"

    # Low-contrast gray #999999 on #FFFFFF fails AA normal (4.5:1)
    low = compute_wcag_contrast("#999999", "#FFFFFF", font_size_px=16.0, bold=False)
    assert low.contrast_ratio < 3.0
    assert low.passes_aa is False
    assert low.passes_aaa is False
    assert low.suggested_fg_hex != "#999999"

    # Verify the suggested foreground hex genuinely achieves >= 4.5:1 against #FFFFFF
    rechecked = compute_wcag_contrast(low.suggested_fg_hex, "#FFFFFF", font_size_px=16.0)
    assert rechecked.passes_aa is True
    assert rechecked.contrast_ratio >= 4.5

    # Verify AAA suggestion achieves >= 7.0:1
    rechecked_aaa = compute_wcag_contrast(low.suggested_fg_aaa, "#FFFFFF", font_size_px=16.0)
    assert rechecked_aaa.passes_aaa is True
    assert rechecked_aaa.contrast_ratio >= 7.0

    # Low-contrast dark theme (#555555 on #18181B) auto-lightens foreground
    dark_low = compute_wcag_contrast("rgb(85, 85, 85)", "#18181B", font_size_px=14.0)
    assert dark_low.passes_aa is False
    dark_fixed = compute_wcag_contrast(dark_low.suggested_fg_hex, "#18181B", font_size_px=14.0)
    assert dark_fixed.passes_aa is True
    assert dark_fixed.contrast_ratio >= 4.5

    # Large bold text (19px bold -> >= 18.66px threshold) requires 3.0:1 AA
    large_bold = compute_wcag_contrast("#767676", "#FFFFFF", font_size_px=19.0, bold=True)
    assert large_bold.is_large_text is True
    assert large_bold.required_aa_ratio == 3.0
    assert large_bold.passes_aa is True


# ---------------------------------------------------------------------------
# 3. 2D Layout Box Collision, Viewport Overflow & Target Size Tests
# ---------------------------------------------------------------------------


def test_audit_layout_boxes_collisions_overflow_and_targets() -> None:
    boxes = [
        {
            "id": "card_a",
            "role": "region",
            "x": 20,
            "y": 20,
            "width": 200,
            "height": 120,
            "fg": "#F4F4F5",
            "bg": "#18181B",
            "text": "Primary Card",
        },
        {
            "id": "card_b",
            "role": "region",
            "x": 150,
            "y": 80,
            "width": 200,
            "height": 120,
            "fg": "#27272A",  # Low contrast against #18181B
            "bg": "#18181B",
            "text": "Colliding Low-Contrast Card",
        },
        {
            "id": "tiny_btn",
            "role": "button",
            "x": 400,
            "y": 20,
            "width": 18,
            "height": 18,
            "fg": "#FFFFFF",
            "bg": "#0369A1",
            "text": "X",
        },
        {
            "id": "offscreen_banner",
            "role": "banner",
            "x": 700,
            "y": 550,
            "width": 200,
            "height": 100,
            "fg": "#FFFFFF",
            "bg": "#0F172A",
            "text": "Overflows 800x600",
        },
    ]

    rep = audit_layout_boxes(boxes, viewport_width=800, viewport_height=600)
    assert rep.passed is False
    assert rep.total_boxes == 4
    assert rep.collision_count == 1
    assert rep.collisions[0].box_a_id == "card_a"
    assert rep.collisions[0].box_b_id == "card_b"
    # Intersection of (20..220, 20..140) and (150..350, 80..200) is (150, 80, 70, 60) -> area 4200
    assert rep.collisions[0].intersection_rect == (150.0, 80.0, 70.0, 60.0)
    assert rep.collisions[0].intersection_area == 4200.0

    assert rep.overflow_count == 1
    assert rep.overflows[0].box_id == "offscreen_banner"
    assert "right" in rep.overflows[0].directions
    assert "bottom" in rep.overflows[0].directions
    assert rep.overflows[0].overflow_right == 100.0
    assert rep.overflows[0].overflow_bottom == 50.0

    assert rep.target_size_violation_count == 1
    assert rep.contrast_failure_count == 1

    codes = {f.code for f in rep.findings}
    assert "CSS-BOX-COLLISION" in codes
    assert "CSS-VIEWPORT-OVERFLOW" in codes
    assert "WCAG-2.5.8-TARGET-SIZE" in codes
    assert "WCAG-1.4.3-CONTRAST" in codes


def test_audit_layout_boxes_clean_passes() -> None:
    clean_boxes = [
        {"id": "nav", "role": "navigation", "x": 0, "y": 0, "width": 1280, "height": 64, "fg": "#FFFFFF", "bg": "#09090B"},
        {"id": "cta_btn", "role": "button", "x": 32, "y": 96, "width": 140, "height": 44, "fg": "#09090B", "bg": "#22D3EE"},
    ]
    rep = audit_layout_boxes(clean_boxes, viewport_width=1280, viewport_height=800)
    assert rep.passed is True
    assert rep.collision_count == 0
    assert rep.overflow_count == 0
    assert rep.contrast_failure_count == 0
    assert rep.target_size_violation_count == 0


# ---------------------------------------------------------------------------
# 4. HTML & WAI-ARIA 1.2 + CSS Layout Auditing Tests
# ---------------------------------------------------------------------------


def test_audit_html_accessibility_and_layout_violations() -> None:
    bad_html = """<!DOCTYPE html>
    <html>
    <head>
      <style>
        #box1 { position: absolute; left: 10px; top: 10px; width: 150px; height: 100px; background: #ffffff; color: #dddddd; }
        #box2 { position: absolute; left: 80px; top: 40px; width: 150px; height: 100px; background: #18181b; color: #f4f4f5; }
        #overflow_div { position: absolute; left: 1200px; top: 10px; width: 300px; height: 80px; }
        #tiny_button { width: 16px; height: 16px; background: #000000; color: #ffffff; }
      </style>
    </head>
    <body>
      <h1>Main Title</h1>
      <h3>Skipped H2 Heading</h3>
      <img id="hero_img" src="logo.png" />
      <input id="email_field" type="email" />
      <button id="empty_btn"></button>
      <button id="tiny_button">Go</button>
      <a id="outer_link" href="/home"><button id="nested_btn">Nested</button></a>
      <div id="dup_id" role="super_invalid_role">First duplicate</div>
      <div id="dup_id">Second duplicate</div>
      <div id="box1">Low contrast text</div>
      <div id="box2">Colliding sibling box</div>
      <div id="overflow_div">Clipping out of viewport</div>
    </body>
    </html>
    """
    rep = audit_html_accessibility_and_layout(bad_html, viewport_width=1280, viewport_height=800)
    assert rep.passed is False
    codes = {f.code for f in rep.findings}

    assert "ARIA-HEADING-SKIP" in codes
    assert "ARIA-IMG-MISSING-ALT" in codes
    assert "ARIA-FORM-UNLABELED" in codes
    assert "ARIA-CONTROL-NO-NAME" in codes
    assert "HTML-NESTED-INTERACTIVE" in codes
    assert "HTML-DUPLICATE-ID" in codes
    assert "ARIA-INVALID-ROLE" in codes
    assert "WCAG-1.4.3-CONTRAST" in codes
    assert "WCAG-2.5.8-TARGET-SIZE" in codes
    assert "CSS-BOX-COLLISION" in codes
    assert "CSS-VIEWPORT-OVERFLOW" in codes


def test_audit_html_clean_accessible_document() -> None:
    good_html = """<!DOCTYPE html>
    <html>
    <body>
      <header style="width: 800px; height: 60px; background-color: #09090B; color: #FFFFFF;">
        <h1>Tanukura Bento Dashboard</h1>
      </header>
      <main style="width: 800px; background-color: #FFFFFF; color: #111827;">
        <h2>Account Settings</h2>
        <img id="avatar" src="avatar.png" alt="User profile avatar" width="64" height="64" />
        <label for="username_input">Username</label>
        <input id="username_input" type="text" style="width: 240px; height: 36px;" />
        <button id="save_btn" style="width: 120px; height: 40px; background-color: #0369A1; color: #FFFFFF;">
          Save Changes
        </button>
      </main>
    </body>
    </html>
    """
    rep = audit_html_accessibility_and_layout(good_html, viewport_width=1280, viewport_height=800)
    assert rep.passed is True
    assert rep.error_count == 0
    assert rep.collision_count == 0
    assert rep.overflow_count == 0
    assert rep.contrast_failure_count == 0


# ---------------------------------------------------------------------------
# 5. ECMA-48 / ANSI X3.64 TUI Width, CJK/Emoji & Box-Drawing Tests
# ---------------------------------------------------------------------------


def test_tui_ansi_screen_valid_box_and_truecolor() -> None:
    # 12-column wide valid Unicode box with 2-column CJK characters properly accounted for:
    # Top: ┌──────────┐ (1 + 10 + 1 = 12 cols)
    # Mid: │狸BENTO🚀 │ (1 + 2(狸) + 5(BENTO) + 2(🚀) + 1(space) + 1(│) = 12 cols)
    # Bot: └──────────┘ (12 cols)
    valid_tui = "\n".join(
        [
            "\x1b[38;2;34;211;238m\x1b[48;2;9;9;11m┌──────────┐\x1b[0m",
            "\x1b[38;2;244;244;245m\x1b[48;2;9;9;11m│狸BENTO🚀 │\x1b[0m",
            "\x1b[38;2;34;211;238m\x1b[48;2;9;9;11m└──────────┘\x1b[0m",
        ]
    )
    assert char_display_width("狸") == 2
    assert char_display_width("🚀") == 2
    assert char_display_width("A") == 1

    rep = audit_tui_ansi_screen(valid_tui, cols=20, rows=10)
    assert rep.passed is True
    assert rep.max_line_width == 12
    assert rep.wide_char_count == 2
    assert rep.overflow_line_count == 0
    assert rep.broken_box_corner_count == 0
    assert rep.low_contrast_cell_count == 0


def test_tui_ansi_screen_cjk_overflow_low_contrast_and_broken_box() -> None:
    # Naive TUI author assumed '漢字' is 2 chars = 2 cols instead of 4 cols, shifting right border │ by +2 cols
    # and overflowing 12-col terminal, plus low-contrast #222222 on #18181B
    broken_tui = "\n".join(
        [
            "┌──────────┐",
            "│漢字OVERFLOW│",  # 1 + 4(漢字) + 8(OVERFLOW) + 1 = 14 cols (> 12 cols, and │ is at col 13 instead of 11!)
            "\x1b[38;2;30;30;35m\x1b[48;2;24;24;27m└──────────┘\x1b[0m",
        ]
    )
    rep = audit_tui_ansi_screen(broken_tui, cols=12, rows=2)
    assert rep.passed is False
    assert rep.overflow_line_count == 1
    assert rep.row_overflow_count == 1  # 3 rendered rows > 2 viewport rows
    assert rep.broken_box_corner_count >= 2  # Top-right ┐ and bottom-right ┘ fail to connect to shifted │
    assert rep.low_contrast_cell_count > 0

    codes = {f.code for f in rep.findings}
    assert "TUI-LINE-OVERFLOW" in codes
    assert "TUI-ROW-OVERFLOW" in codes
    assert "TUI-BOX-CONTINUITY" in codes
    assert "TUI-CELL-CONTRAST" in codes


# ---------------------------------------------------------------------------
# 6. Pillow Visual Layout & Accessibility Heatmap PNG Generation Tests
# ---------------------------------------------------------------------------


def test_render_layout_heatmap_all_modes(tmp_path: Path) -> None:
    # 1. Boxes mode
    boxes = [
        {"id": "a", "role": "button", "x": 10, "y": 10, "width": 100, "height": 50, "fg": "#FFFFFF", "bg": "#18181B"},
        {"id": "b", "role": "button", "x": 60, "y": 30, "width": 120, "height": 50, "fg": "#222222", "bg": "#18181B"},
    ]
    boxes_png_path = tmp_path / "boxes_heatmap.png"
    res_boxes = render_layout_heatmap(
        boxes,
        mode="boxes",
        viewport_width=400,
        viewport_height=300,
        save_preview_path=boxes_png_path,
    )
    assert boxes_png_path.is_file()
    assert res_boxes["passed"] is False
    img_boxes = Image.open(io.BytesIO(res_boxes["png_bytes"]))
    assert img_boxes.format == "PNG"
    assert img_boxes.width > 400

    # 2. HTML mode
    html_png_path = tmp_path / "html_heatmap.png"
    res_html = render_layout_heatmap(
        "<div id='card' style='width:200px;height:100px;background:#18181B;color:#FFFFFF'>Hello</div>",
        mode="html",
        viewport_width=600,
        viewport_height=400,
        save_preview_path=html_png_path,
    )
    assert html_png_path.is_file()
    assert res_html["passed"] is True
    img_html = Image.open(io.BytesIO(res_html["png_bytes"]))
    assert img_html.format == "PNG"

    # 3. TUI mode
    tui_png_path = tmp_path / "tui_heatmap.png"
    res_tui = render_layout_heatmap(
        "┌────┐\n│狸OK│\n└────┘",
        mode="tui",
        cols=20,
        rows=8,
        save_preview_path=tui_png_path,
    )
    assert tui_png_path.is_file()
    assert res_tui["passed"] is True
    img_tui = Image.open(io.BytesIO(res_tui["png_bytes"]))
    assert img_tui.format == "PNG"


# ---------------------------------------------------------------------------
# 7. Code Puppy Plugin, FunctionToolset & CLI Tests
# ---------------------------------------------------------------------------


def test_code_puppy_plugin_tools_and_uc_installer(tmp_path: Path) -> None:
    assert len(TOOL_NAMES) == 6
    ft = get_toolset()
    assert ft.id == "layout_lens"

    # Direct tool calls
    stds = layout_standards_info()
    assert stds["count"] == 5
    wcag_info = layout_standards_info("WCAG_22")
    assert wcag_info["found"] is True

    c_info = layout_wcag_contrast("#888888", "#FFFFFF")
    assert c_info["passes_aa"] is False
    assert c_info["suggested_fg_hex"].startswith("#")

    b_info = layout_audit_boxes([{"id": "btn", "role": "button", "x": 0, "y": 0, "width": 40, "height": 40}])
    assert b_info["passed"] is True

    h_info = layout_audit_html("<h1>Title</h1><p>Paragraph</p>")
    assert h_info["passed"] is True

    t_info = layout_audit_tui("┌──┐\n│OK│\n└──┘", cols=20, rows=5)
    assert t_info["passed"] is True

    hm_ret = layout_render_heatmap([{"id": "b1", "x": 10, "y": 10, "width": 80, "height": 40}], mode="boxes")
    assert hm_ret is not None

    # Test UC installer into isolated tmp_path
    install_res = install_into_code_puppy(target_dir=tmp_path)
    assert install_res["installed"] is True
    uc_file = tmp_path / "layout_lens.py"
    assert uc_file.is_file()

    # Dynamically load generated UC tool and execute its entry function
    spec = importlib.util.spec_from_file_location("bento_layout_lens_uc", uc_file)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    assert mod.TOOL_META["name"] == "layout_lens"
    assert mod.TOOL_META["namespace"] == "bento"
    uc_out = mod.layout_lens(action="contrast", fg_color="#777777", bg_color="#FFFFFF")
    assert "contrast_ratio" in uc_out


def test_cli_commands(tmp_path: Path) -> None:
    res_std = runner.invoke(app, ["standards", "--json"])
    assert res_std.exit_code == 0
    assert "WCAG_22" in res_std.stdout

    res_con = runner.invoke(app, ["contrast", "#000000", "#FFFFFF"])
    assert res_con.exit_code == 0
    data_con = json.loads(res_con.stdout)
    assert data_con["contrast_ratio"] == 21.0

    html_file = tmp_path / "sample.html"
    html_file.write_text("<h1>Hello</h1><button style='width:80px;height:36px'>Save</button>", encoding="utf-8")
    heatmap_png = tmp_path / "cli_html.png"
    res_html = runner.invoke(app, ["audit-html", str(html_file), "-o", str(heatmap_png)])
    assert res_html.exit_code == 0
    assert heatmap_png.is_file()
