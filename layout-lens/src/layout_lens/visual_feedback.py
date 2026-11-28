"""Visual Layout & Accessibility Heatmap Renderer for Layout Lens.

Uses `Pillow` to synthesize crisp diagnostic PNG heatmaps for:
- `"boxes"` and `"html"` modes:
  - Draws the viewport frame, coordinate ruler ticks, and every UI element box with its actual `bg`/`fg` colors and label.
  - Overlays bright red hatched intersection zones where two sibling elements collide.
  - Overlays amber border callouts where an element overflows the viewport or violates WCAG 2.2 contrast / 24x24 target size.
  - Renders a top telemetry banner (`Boxes`, `Collisions`, `Overflows`, `WCAG Contrast Failures`, `ARIA Issues`).
- `"tui"` mode:
  - Renders the terminal character grid (`cols x rows`) with ANSI colors.
  - Highlights any line-wrap overflow past column `cols` in red.
  - Marks low-contrast cells and broken box-drawing corners with diagnostic badges.
"""

from __future__ import annotations

import io
import time
from pathlib import Path
from typing import Any, Literal

from PIL import Image, ImageDraw, ImageFont

from layout_lens.engine import (
    LayoutAuditReport,
    TuiAuditReport,
    audit_html_accessibility_and_layout,
    audit_layout_boxes,
    audit_tui_ansi_screen,
    parse_css_color,
)


def _safe_rgba(color_str: str | None, default: tuple[int, int, int, int]) -> tuple[int, int, int, int]:
    if not color_str:
        return default
    try:
        r, g, b = parse_css_color(color_str)
        return (r, g, b, 255)
    except Exception:
        return default


def _draw_hatched_collision_rect(
    draw: ImageDraw.ImageDraw,
    x1: float,
    y1: float,
    x2: float,
    y2: float,
    *,
    step: int = 8,
) -> None:
    """Draw a bright red semi-transparent hatched intersection zone over colliding UI boxes."""
    ix1, iy1, ix2, iy2 = int(round(x1)), int(round(y1)), int(round(x2)), int(round(y2))
    if ix2 <= ix1 or iy2 <= iy1:
        return
    draw.rectangle([ix1, iy1, ix2, iy2], fill=(239, 68, 68, 96), outline=(239, 68, 68, 255), width=2)
    w = ix2 - ix1
    h = iy2 - iy1
    for offset in range(-h, w + h, step):
        sx = max(ix1, min(ix2, ix1 + offset))
        sy = max(iy1, min(iy2, iy1 + max(0, -offset)))
        ex = max(ix1, min(ix2, ix1 + offset + h))
        ey = max(iy1, min(iy2, iy1 + min(h, w + h - offset)))
        draw.line([(sx, sy), (ex, ey)], fill=(254, 202, 202, 220), width=1)


def _render_boxes_or_html_heatmap(
    report: LayoutAuditReport,
    *,
    scale_max_width: int = 1280,
) -> tuple[bytes, int, int]:
    """Render a layout & accessibility heatmap PNG from a `LayoutAuditReport`."""
    vp_w = max(320, report.viewport_width)
    vp_h = max(200, report.viewport_height)

    # Reserve margin around the viewport so out-of-viewport overflow boxes remain visible
    margin_left = 44
    margin_top = 84  # top telemetry banner + ruler
    margin_right = 96
    margin_bottom = 64

    canvas_w = vp_w + margin_left + margin_right
    canvas_h = vp_h + margin_top + margin_bottom

    base = Image.new("RGBA", (canvas_w, canvas_h), (9, 9, 11, 255))
    overlay = Image.new("RGBA", (canvas_w, canvas_h), (0, 0, 0, 0))
    draw = ImageDraw.Draw(base)
    ov_draw = ImageDraw.Draw(overlay)
    font = ImageFont.load_default()

    # 1. Top Telemetry Banner
    status_bg = (6, 78, 59, 255) if report.passed else (127, 29, 29, 255)
    status_border = (16, 185, 129, 255) if report.passed else (239, 68, 68, 255)
    draw.rectangle([0, 0, canvas_w - 1, 52], fill=(24, 24, 27, 255))
    draw.line([(0, 52), (canvas_w, 52)], fill=status_border, width=2)

    badge_text = "PASS" if report.passed else "FAIL"
    draw.rectangle([12, 12, 68, 40], fill=status_bg, outline=status_border, width=1)
    draw.text((24, 20), badge_text, fill=(255, 255, 255, 255), font=font)

    banner_summary = (
        f"LAYOUT LENS [{report.source_type.upper()} {vp_w}x{vp_h}]  |  "
        f"Boxes: {report.total_boxes}  |  "
        f"Collisions: {report.collision_count}  |  "
        f"Overflows: {report.overflow_count}  |  "
        f"WCAG Contrast Failures: {report.contrast_failure_count}  |  "
        f"Target<24px: {report.target_size_violation_count}  |  "
        f"ARIA Issues: {report.aria_html_issue_count}"
    )
    draw.text((82, 20), banner_summary, fill=(244, 244, 245, 255), font=font)

    # 2. Viewport Frame & Ruler Ticks
    vx1 = margin_left
    vy1 = margin_top
    vx2 = margin_left + vp_w
    vy2 = margin_top + vp_h

    draw.rectangle([vx1, vy1, vx2, vy2], fill=(24, 24, 30, 255), outline=(63, 63, 70, 255), width=2)

    # Subtle internal grid lines every 100px + ruler tick labels
    for gx in range(0, vp_w + 1, 100):
        px = vx1 + gx
        draw.line([(px, vy1 - 6), (px, vy1)], fill=(161, 161, 170, 255), width=1)
        draw.line([(px, vy1), (px, vy2)], fill=(39, 39, 42, 255), width=1)
        draw.text((px + 2, vy1 - 18), str(gx), fill=(161, 161, 170, 255), font=font)

    for gy in range(0, vp_h + 1, 100):
        py = vy1 + gy
        draw.line([(vx1 - 6, py), (vx1, py)], fill=(161, 161, 170, 255), width=1)
        draw.line([(vx1, py), (vx2, py)], fill=(39, 39, 42, 255), width=1)
        draw.text((4, py - 6), str(gy), fill=(161, 161, 170, 255), font=font)

    # Collect IDs with warnings/violations for amber callouts
    overflow_ids = {ov.box_id for ov in report.overflows}
    contrast_fail_ids = {
        bid for bid, cres in report.contrast_results.items() if not cres.passes_aa
    }
    target_fail_ids = {
        f.element_id for f in report.findings if f.code == "WCAG-2.5.8-TARGET-SIZE" and f.element_id
    }

    # 3. Draw every UI element box
    for box in report.boxes:
        bx1 = int(round(vx1 + box.x))
        by1 = int(round(vy1 + box.y))
        bx2 = int(round(vx1 + box.x2))
        by2 = int(round(vy1 + box.y2))
        if bx2 <= bx1 or by2 <= by1:
            continue

        bg_rgba = _safe_rgba(box.bg, (39, 39, 42, 220))
        fg_rgba = _safe_rgba(box.fg, (244, 244, 245, 255))

        has_amber_issue = (
            box.id in overflow_ids
            or box.id in contrast_fail_ids
            or box.id in target_fail_ids
        )
        border_color = (245, 158, 11, 255) if has_amber_issue else (56, 189, 248, 220)
        border_width = 3 if has_amber_issue else 1

        draw.rectangle([bx1, by1, bx2, by2], fill=bg_rgba, outline=border_color, width=border_width)

        label = f"#{box.id}"
        if box.text:
            short_txt = box.text[:22]
            label = f"#{box.id}: {short_txt}"
        draw.text((bx1 + 4, by1 + 4), label, fill=fg_rgba, font=font)

        if has_amber_issue:
            tags: list[str] = []
            if box.id in overflow_ids:
                tags.append("OVERFLOW")
            if box.id in contrast_fail_ids:
                cr = report.contrast_results[box.id].contrast_ratio
                tags.append(f"WCAG {cr}:1")
            if box.id in target_fail_ids:
                tags.append(f"{int(box.width)}x{int(box.height)}<24px")
            badge_str = " | ".join(tags)
            badge_w = max(56, len(badge_str) * 6 + 10)
            ov_draw.rectangle(
                [bx1, max(54, by1 - 16), min(canvas_w - 4, bx1 + badge_w), max(70, by1)],
                fill=(245, 158, 11, 235),
                outline=(254, 243, 199, 255),
                width=1,
            )
            ov_draw.text((bx1 + 4, max(56, by1 - 14)), badge_str, fill=(9, 9, 11, 255), font=font)

    # 4. Overlay bright red hatched intersection zones for all collisions
    for col in report.collisions:
        ix, iy, iw, ih = col.intersection_rect
        cx1 = vx1 + ix
        cy1 = vy1 + iy
        cx2 = cx1 + iw
        cy2 = cy1 + ih
        _draw_hatched_collision_rect(ov_draw, cx1, cy1, cx2, cy2, step=8)
        col_label = f"COLLISION {col.box_a_id}<->{col.box_b_id} ({int(col.intersection_area)}px2)"
        ov_draw.rectangle(
            [int(cx1), int(cy1), min(canvas_w - 4, int(cx1) + len(col_label) * 6 + 8), int(cy1) + 15],
            fill=(220, 38, 38, 240),
        )
        ov_draw.text((int(cx1) + 4, int(cy1) + 2), col_label, fill=(255, 255, 255, 255), font=font)

    # Re-stroke viewport boundary in dashed/bright cyan so clipping line is unmistakable
    ov_draw.rectangle([vx1, vy1, vx2, vy2], outline=(34, 211, 238, 200), width=2)

    composited = Image.alpha_composite(base, overlay)
    if composited.width > scale_max_width:
        ratio = scale_max_width / float(composited.width)
        new_h = max(120, int(round(composited.height * ratio)))
        composited = composited.resize((scale_max_width, new_h), Image.Resampling.LANCZOS)

    buf = io.BytesIO()
    composited.save(buf, format="PNG", optimize=True)
    return buf.getvalue(), composited.width, composited.height


def _render_tui_heatmap(report: TuiAuditReport) -> tuple[bytes, int, int]:
    """Render an ECMA-48 terminal character grid (`cols x rows`) heatmap PNG."""
    cell_w = 10
    cell_h = 18
    margin_left = 40
    margin_top = 64
    margin_right = 32
    margin_bottom = 28

    max_cols_drawn = max(report.cols, min(report.max_line_width, report.cols + 20))
    max_rows_drawn = max(report.rows, min(report.rendered_rows, report.rows + 10))

    canvas_w = margin_left + max_cols_drawn * cell_w + margin_right
    canvas_h = margin_top + max_rows_drawn * cell_h + margin_bottom

    img = Image.new("RGBA", (canvas_w, canvas_h), (9, 9, 11, 255))
    draw = ImageDraw.Draw(img)
    font = ImageFont.load_default()

    # Top Telemetry Banner
    status_bg = (6, 78, 59, 255) if report.passed else (127, 29, 29, 255)
    status_border = (16, 185, 129, 255) if report.passed else (239, 68, 68, 255)
    draw.rectangle([0, 0, canvas_w - 1, 44], fill=(24, 24, 27, 255))
    draw.line([(0, 44), (canvas_w, 44)], fill=status_border, width=2)

    badge_text = "PASS" if report.passed else "FAIL"
    draw.rectangle([10, 10, 62, 34], fill=status_bg, outline=status_border, width=1)
    draw.text((20, 16), badge_text, fill=(255, 255, 255, 255), font=font)

    banner = (
        f"LAYOUT LENS [ECMA-48 TUI {report.cols}x{report.rows}]  |  "
        f"MaxWidth: {report.max_line_width}  |  "
        f"OverflowLines: {report.overflow_line_count}  |  "
        f"WideCJK: {report.wide_char_count}  |  "
        f"BrokenBoxCorners: {report.broken_box_corner_count}  |  "
        f"LowContrastCells: {report.low_contrast_cell_count}"
    )
    draw.text((74, 16), banner, fill=(244, 244, 245, 255), font=font)

    gx1 = margin_left
    gy1 = margin_top
    gx2 = gx1 + report.cols * cell_w
    gy2 = gy1 + report.rows * cell_h

    # Terminal viewport background & column ruler
    draw.rectangle([gx1, gy1, gx2, gy2], fill=(15, 15, 20, 255), outline=(34, 211, 238, 220), width=2)
    for c in range(0, max_cols_drawn + 1, 10):
        px = gx1 + c * cell_w
        draw.line([(px, gy1 - 4), (px, gy1)], fill=(161, 161, 170, 255), width=1)
        draw.text((px + 1, gy1 - 14), str(c), fill=(161, 161, 170, 255), font=font)
    for r in range(0, max_rows_drawn, 2):
        py = gy1 + r * cell_h
        draw.text((6, py + 2), f"{r:02d}", fill=(113, 113, 122, 255), font=font)

    broken_coords = {(b["col"], b["row"]) for b in report.broken_box_cells}

    # Draw cells
    for cell in report.cells:
        if cell.col >= max_cols_drawn or cell.row >= max_rows_drawn:
            continue
        cx1 = gx1 + cell.col * cell_w
        cy1 = gy1 + cell.row * cell_h
        cx2 = cx1 + cell.width * cell_w
        cy2 = cy1 + cell_h

        bg_rgba = _safe_rgba(cell.bg, (15, 15, 20, 255))
        fg_rgba = _safe_rgba(cell.fg, (228, 228, 231, 255))

        if cell.overflow:
            bg_rgba = (185, 28, 28, 235)
            fg_rgba = (255, 255, 255, 255)

        draw.rectangle([cx1, cy1, cx2, cy2], fill=bg_rgba)

        # Draw character representation (ASCII directly, box-drawing as geometric vectors, CJK as wide block glyph)
        ch = cell.char
        if ord(ch) < 128 and ch.isprintable():
            draw.text((cx1 + 2, cy1 + 3), ch, fill=fg_rgba, font=font)
        elif ch in ("─", "━", "═"):
            mid_y = (cy1 + cy2) // 2
            draw.line([(cx1, mid_y), (cx2, mid_y)], fill=fg_rgba, width=2)
        elif ch in ("│", "┃", "║"):
            mid_x = (cx1 + cx2) // 2
            draw.line([(mid_x, cy1), (mid_x, cy2)], fill=fg_rgba, width=2)
        elif not ch.isspace():
            draw.rectangle([cx1 + 2, cy1 + 3, cx2 - 2, cy2 - 3], outline=fg_rgba, width=1)

        if cell.low_contrast:
            draw.rectangle([cx1, cy1, cx2, cy2], outline=(245, 158, 11, 255), width=2)
        if (cell.col, cell.row) in broken_coords:
            draw.rectangle([cx1, cy1, cx2, cy2], outline=(239, 68, 68, 255), width=2)

    # Highlight the right-edge column boundary (col = cols)
    draw.line([(gx2, gy1), (gx2, gy1 + max_rows_drawn * cell_h)], fill=(239, 68, 68, 220), width=2)

    buf = io.BytesIO()
    img.save(buf, format="PNG", optimize=True)
    return buf.getvalue(), img.width, img.height


def render_layout_heatmap(
    source_or_boxes: Any,
    *,
    mode: Literal["boxes", "html", "tui"] = "boxes",
    viewport_width: int = 1280,
    viewport_height: int = 800,
    cols: int = 80,
    rows: int = 24,
    save_preview_path: str | Path | None = None,
) -> dict[str, Any]:
    """Audit a layout (`"boxes"`, `"html"`, or `"tui"`) and render its visual diagnostic heatmap PNG."""
    t0 = time.perf_counter()
    norm_mode = mode.strip().lower()

    if norm_mode == "boxes":
        if isinstance(source_or_boxes, LayoutAuditReport):
            report = source_or_boxes
        else:
            report = audit_layout_boxes(
                source_or_boxes,
                viewport_width=viewport_width,
                viewport_height=viewport_height,
            )
        png_bytes, img_w, img_h = _render_boxes_or_html_heatmap(report)
        audit_dict = report.model_dump(mode="json")
        passed = report.passed
    elif norm_mode == "html":
        if isinstance(source_or_boxes, LayoutAuditReport):
            report = source_or_boxes
        else:
            report = audit_html_accessibility_and_layout(
                source_or_boxes,
                viewport_width=viewport_width,
                viewport_height=viewport_height,
            )
        png_bytes, img_w, img_h = _render_boxes_or_html_heatmap(report)
        audit_dict = report.model_dump(mode="json")
        passed = report.passed
    elif norm_mode == "tui":
        if isinstance(source_or_boxes, TuiAuditReport):
            tui_report = source_or_boxes
        else:
            tui_report = audit_tui_ansi_screen(
                source_or_boxes,
                cols=cols,
                rows=rows,
            )
        png_bytes, img_w, img_h = _render_tui_heatmap(tui_report)
        audit_dict = tui_report.model_dump(mode="json")
        passed = tui_report.passed
    else:
        raise ValueError(f"Unsupported heatmap mode {mode!r}; expected 'boxes', 'html', or 'tui'.")

    saved_path: str | None = None
    if save_preview_path is not None:
        out_p = Path(save_preview_path)
        out_p.parent.mkdir(parents=True, exist_ok=True)
        out_p.write_bytes(png_bytes)
        saved_path = str(out_p.resolve())

    elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 2)
    return {
        "mode": norm_mode,
        "passed": passed,
        "image_width": img_w,
        "image_height": img_h,
        "render_time_ms": elapsed_ms,
        "saved_preview_path": saved_path,
        "png_bytes": png_bytes,
        "audit": audit_dict,
    }
