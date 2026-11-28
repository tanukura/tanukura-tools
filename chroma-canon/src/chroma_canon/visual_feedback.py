"""Agentic Visual Feedback Engine for SVG & Universal Imaging.

Renders SVGs and raster images into inspection-ready PNG buffers in single-digit
milliseconds (`resvg-py`), optionally compositing:
- Transparency checkerboard backing (so white/dark strokes on transparent background are visible)
- W3C `viewBox`-mapped `(x, y)` coordinate ruler grid (so an LLM can read exact coordinates)
- Element bounding-box overlays & `#id` callout badges (so an LLM can verify spatial layout)
- Pixel-level visual diff heatmaps with PSNR/MAE metrics
- Inline terminal graphics emission (Kitty / WezTerm / Ghostty / iTerm2)
"""

from __future__ import annotations

import base64
import io
import math
import os
import sys
import time
from pathlib import Path
from typing import Any

from PIL import Image, ImageChops, ImageDraw, ImageStat

from chroma_canon.raster_engine import open_any_image_as_pil, render_svg_to_png_bytes
from chroma_canon.svg_engine import analyze_svg, load_svg_string

BBOX_PALETTE: tuple[str, ...] = (
    "#06B6D4",  # Cyan
    "#EC4899",  # Pink
    "#10B981",  # Emerald
    "#F59E0B",  # Amber
    "#8B5CF6",  # Violet
    "#3B82F6",  # Blue
)


def render_svg_visual_feedback(
    svg_source: str | Path,
    *,
    width: int | float = 768,
    height: int | float | None = None,
    grid: bool = True,
    grid_divisions: int | float = 8,
    show_bboxes: bool = False,
    highlight_ids: list[str] | str | None = None,
    checkerboard: bool = True,
    save_preview_path: str | Path | None = None,
    emit_terminal_preview: bool = False,
) -> dict[str, Any]:
    """Render an SVG with optional coordinate grid and bounding-box diagnostics for agentic vision loops."""
    t0 = time.perf_counter()
    width_int = max(16, int(round(float(width or 768))))
    height_int = max(16, int(round(float(height)))) if height is not None and float(height) > 0 else None
    grid_div_int = max(2, min(32, int(round(float(grid_divisions or 8)))))
    if isinstance(highlight_ids, str):
        s_hl = highlight_ids.strip()
        if s_hl.startswith("["):
            import json as _json

            try:
                highlight_ids = [str(x) for x in _json.loads(s_hl)]
            except Exception:  # noqa: BLE001
                highlight_ids = [x.strip() for x in s_hl.split(",") if x.strip()]
        else:
            highlight_ids = [x.strip() for x in s_hl.split(",") if x.strip()]

    svg_text = load_svg_string(svg_source)
    analysis = analyze_svg(svg_text)

    vb = analysis.viewbox or (0.0, 0.0, float(width_int), float(height_int or width_int))
    vb_min_x, vb_min_y, vb_w, vb_h = vb
    vb_w = max(1.0, vb_w)
    vb_h = max(1.0, vb_h)

    target_w = width_int
    target_h = height_int or max(1, int(round(target_w * (vb_h / vb_w))))

    try:
        raw_png = render_svg_to_png_bytes(svg_text, width=target_w, height=target_h)
        fg = Image.open(io.BytesIO(raw_png)).convert("RGBA")
    except Exception as render_exc:  # noqa: BLE001
        from chroma_canon.standards import StandardFinding

        analysis.valid_w3c_svg = False
        analysis.findings.insert(
            0,
            StandardFinding(
                severity="error",
                code="SVG_RASTERIZATION_FAILED",
                clause="W3C SVG 2 Rendering / resvg-py",
                message=f"SVG rasterization failed: {render_exc}",
            ),
        )
        fg = Image.new("RGBA", (target_w, target_h), (24, 24, 27, 255))
        err_draw = ImageDraw.Draw(fg)
        err_draw.rectangle([2, 2, target_w - 3, target_h - 3], outline="#EF4444", width=2)
        err_draw.text((12, 12), f"SVG RENDER ERROR: {str(render_exc)[:120]}", fill="#FCA5A5")

    # Ground-truth raster pixel analysis on `fg` before compositing checkerboard/grid
    alpha_band = fg.getchannel("A")
    alpha_bytes = alpha_band.tobytes()
    total_px = max(1, fg.width * fg.height)
    visible_px = sum(1 for a in alpha_bytes if a > 0)
    visible_pct = round((visible_px / total_px) * 100.0, 2)
    vis_bbox_raw = alpha_band.getbbox()
    vis_bbox = (
        {"left": vis_bbox_raw[0], "top": vis_bbox_raw[1], "right": vis_bbox_raw[2], "bottom": vis_bbox_raw[3]}
        if vis_bbox_raw
        else None
    )

    # Sample top visible colors actually rendered by resvg
    rendered_colors: list[str] = []
    if visible_px > 0:
        small = fg.copy()
        small.thumbnail((96, 96))
        rgb_q = small.convert("RGB").quantize(colors=6)
        pal = rgb_q.getpalette() or []
        for _cnt, idx in sorted(rgb_q.getcolors() or [], reverse=True)[:6]:
            base = idx * 3
            if base + 2 < len(pal):
                rendered_colors.append(f"#{pal[base]:02X}{pal[base + 1]:02X}{pal[base + 2]:02X}")

    if visible_px == 0:
        from chroma_canon.standards import StandardFinding

        analysis.valid_w3c_svg = False
        analysis.findings.insert(
            0,
            StandardFinding(
                severity="error",
                code="SVG_RENDERED_BLANK_TRANSPARENT",
                clause="Chroma Canon Raster Pixel Verification",
                message="Rendered SVG has 0% visible pixels (100% transparent / alpha 0%). Check missing width/height/fill attributes or empty elements.",
            ),
        )

    rendered_pixel_stats = {
        "visible_pixels": visible_px,
        "total_pixels": total_px,
        "visible_pixel_percent": visible_pct,
        "is_blank_transparent": visible_px == 0,
        "visible_pixel_bbox": vis_bbox,
        "rendered_dominant_colors": rendered_colors,
    }

    if checkerboard:
        canvas = _make_checkerboard(fg.width, fg.height, cell_size=max(8, min(fg.width, fg.height) // 32))
        canvas = Image.alpha_composite(canvas, fg)
    else:
        canvas = fg

    overlay = Image.new("RGBA", canvas.size, (0, 0, 0, 0))
    draw = ImageDraw.Draw(overlay)

    scale_x = canvas.width / vb_w
    scale_y = canvas.height / vb_h

    def _to_px(vx: float, vy: float) -> tuple[int, int]:
        px = int(round((vx - vb_min_x) * scale_x))
        py = int(round((vy - vb_min_y) * scale_y))
        return px, py

    if grid:
        divisions = grid_div_int
        step_vx = vb_w / divisions
        step_vy = vb_h / divisions
        for i in range(divisions + 1):
            vx = vb_min_x + i * step_vx
            vy = vb_min_y + i * step_vy
            px, _ = _to_px(vx, vb_min_y)
            _, py = _to_px(vb_min_x, vy)
            px = min(canvas.width - 1, max(0, px))
            py = min(canvas.height - 1, max(0, py))
            is_major = i in (0, divisions // 2, divisions)
            line_col = (6, 182, 212, 135) if is_major else (148, 163, 184, 75)
            draw.line([(px, 0), (px, canvas.height)], fill=line_col, width=1)
            draw.line([(0, py), (canvas.width, py)], fill=line_col, width=1)

            if i < divisions:
                label_x = f"x={vx:g}"
                draw.rectangle([px + 2, 2, px + 6 + len(label_x) * 6, 14], fill=(9, 9, 11, 190))
                draw.text((px + 4, 3), label_x, fill=(103, 232, 249, 245))
            if 0 < i < divisions:
                label_y = f"y={vy:g}"
                draw.rectangle([2, py + 2, 6 + len(label_y) * 6, py + 14], fill=(9, 9, 11, 190))
                draw.text((4, py + 3), label_y, fill=(103, 232, 249, 245))

    highlight_set = set(highlight_ids or ())
    if show_bboxes or highlight_set:
        for idx, el in enumerate(analysis.elements):
            if el.bbox is None:
                continue
            if highlight_set and el.element_id not in highlight_set:
                continue
            x0, y0 = _to_px(el.bbox["min_x"], el.bbox["min_y"])
            x1, y1 = _to_px(el.bbox["max_x"], el.bbox["max_y"])
            color_hex = "#EF4444" if el.out_of_viewbox else BBOX_PALETTE[idx % len(BBOX_PALETTE)]
            draw.rectangle([x0, y0, x1, y1], outline=color_hex, width=2)
            badge = f"#{el.element_id}" if el.element_id else f"<{el.tag}>"
            bx, by = max(0, x0), max(0, y0 - 14)
            draw.rectangle([bx, by, bx + 6 + len(badge) * 6, by + 13], fill=color_hex)
            draw.text((bx + 3, by + 1), badge, fill="#09090B")

    final_img = Image.alpha_composite(canvas, overlay)
    out_buf = io.BytesIO()
    final_img.save(out_buf, format="PNG", optimize=True)
    png_bytes = out_buf.getvalue()
    elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 2)

    preview_path_str: str | None = None
    if save_preview_path is not None:
        p = Path(save_preview_path)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(png_bytes)
        preview_path_str = str(p.resolve())

    displayed_inline = False
    if emit_terminal_preview:
        displayed_inline = emit_inline_terminal_png(png_bytes, name="svg_preview.png")

    return {
        "png_bytes": png_bytes,
        "width": final_img.width,
        "height": final_img.height,
        "render_time_ms": elapsed_ms,
        "grid_enabled": grid,
        "bboxes_enabled": show_bboxes or bool(highlight_set),
        "preview_path": preview_path_str,
        "displayed_inline": displayed_inline,
        "rendered_pixel_stats": rendered_pixel_stats,
        "analysis": analysis.model_dump(),
    }


def visual_diff(
    image_a: str | Path | bytes,
    image_b: str | Path | bytes,
    *,
    output_path: str | Path | None = None,
    threshold: int = 12,
) -> dict[str, Any]:
    """Compare two SVGs or raster images pixel-by-pixel and generate a side-by-side + diff heatmap PNG."""
    img_a, fmt_a = open_any_image_as_pil(image_a)
    img_b, fmt_b = open_any_image_as_pil(image_b, svg_width=img_a.width, svg_height=img_a.height)

    rgba_a = img_a.convert("RGBA")
    rgba_b = img_b.convert("RGBA")
    if rgba_b.size != rgba_a.size:
        rgba_b = rgba_b.resize(rgba_a.size, resample=Image.Resampling.LANCZOS)

    diff_rgb = ImageChops.difference(rgba_a.convert("RGB"), rgba_b.convert("RGB"))
    stat = ImageStat.Stat(diff_rgb)
    mae = sum(stat.mean) / 3.0
    rms = sum(stat.rms) / 3.0
    psnr_db = 99.0 if rms == 0 else round(20.0 * math.log10(255.0 / rms), 2)

    gray_diff = diff_rgb.convert("L")
    mask = gray_diff.point(lambda p: 255 if p > threshold else 0)
    changed_pixels = sum(1 for p in mask.tobytes() if p > 0)
    total_pixels = rgba_a.width * rgba_a.height
    changed_ratio = changed_pixels / max(1, total_pixels)
    diff_bbox = mask.getbbox()

    # Build 3-panel visual comparison strip: [Image A | Image B | Heatmap Overlay]
    heatmap = rgba_a.copy()
    red_layer = Image.new("RGBA", rgba_a.size, (239, 68, 68, 210))
    heatmap.paste(red_layer, (0, 0), mask)

    w, h = rgba_a.width, rgba_a.height
    strip = Image.new("RGBA", (w * 3 + 16, h + 24), (24, 24, 27, 255))
    draw = ImageDraw.Draw(strip)
    draw.text((6, 5), f"A ({fmt_a})", fill="#E4E4E7")
    draw.text((w + 14, 5), f"B ({fmt_b})", fill="#E4E4E7")
    draw.text((w * 2 + 22, 5), f"Diff ({changed_ratio * 100:.2f}% changed, PSNR={psnr_db}dB)", fill="#FCA5A5")

    strip.paste(rgba_a, (0, 24))
    strip.paste(rgba_b, (w + 8, 24))
    strip.paste(heatmap, (w * 2 + 16, 24))

    buf = io.BytesIO()
    strip.save(buf, format="PNG", optimize=True)
    png_bytes = buf.getvalue()

    saved_path: str | None = None
    if output_path is not None:
        out = Path(output_path)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_bytes(png_bytes)
        saved_path = str(out.resolve())

    return {
        "identical": changed_pixels == 0 and mae == 0.0,
        "format_a": fmt_a,
        "format_b": fmt_b,
        "width": w,
        "height": h,
        "mae": round(mae, 4),
        "rms": round(rms, 4),
        "psnr_db": psnr_db,
        "changed_pixels": changed_pixels,
        "total_pixels": total_pixels,
        "changed_percent": round(changed_ratio * 100.0, 4),
        "diff_bbox": (
            {"left": diff_bbox[0], "top": diff_bbox[1], "right": diff_bbox[2], "bottom": diff_bbox[3]}
            if diff_bbox
            else None
        ),
        "output_path": saved_path,
        "png_bytes": png_bytes,
    }


def _make_checkerboard(width: int, height: int, cell_size: int = 12) -> Image.Image:
    base = Image.new("RGBA", (width, height), (39, 39, 42, 255))
    draw = ImageDraw.Draw(base)
    light = (63, 63, 70, 255)
    for y in range(0, height, cell_size):
        for x in range(0, width, cell_size):
            if ((x // cell_size) + (y // cell_size)) % 2 == 1:
                draw.rectangle([x, y, x + cell_size - 1, y + cell_size - 1], fill=light)
    return base


def emit_inline_terminal_png(png_bytes: bytes, *, name: str = "preview.png") -> bool:
    """Emit inline PNG preview using iTerm2 or Kitty/WezTerm/Ghostty escape sequences when supported."""
    program = os.environ.get("TERM_PROGRAM", "").casefold()
    term = os.environ.get("TERM", "").casefold()
    if not sys.stdout.isatty():
        return False

    try:
        if os.environ.get("ITERM_SESSION_ID") or program == "iterm.app":
            data = base64.b64encode(png_bytes).decode("ascii")
            b64_name = base64.b64encode(name.encode("utf-8")).decode("ascii")
            seq = f"\033]1337;File=name={b64_name};inline=1;width=50%;preserveAspectRatio=1:{data}\a\n"
            sys.stdout.write(seq)
            sys.stdout.flush()
            return True
        if program in {"ghostty", "wezterm"} or os.environ.get("KITTY_WINDOW_ID") or "ghostty" in term or "kitty" in term:
            data = base64.b64encode(png_bytes).decode("ascii")
            seq = f"\033_Ga=T,f=100,q=2,c=64,r=22;{data}\033\\\n"
            sys.stdout.write(seq)
            sys.stdout.flush()
            return True
    except Exception:  # noqa: BLE001
        return False
    return False
