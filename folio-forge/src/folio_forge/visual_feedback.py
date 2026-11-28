"""Multi-page visual contact-sheet layout verifier for Folio Forge.

Paginates document sections, headings, paragraphs, and tables and renders a
multi-page visual contact-sheet PNG using Pillow with dashed margin guides,
header/footer rules, bordered tables, red right-margin overflow badges, and
amber orphan-heading warning badges.
"""

from __future__ import annotations

import io
import time
from pathlib import Path
from typing import Any

from PIL import Image, ImageDraw, ImageFont

from folio_forge.engine import DocumentPageModel, inspect_document


def _draw_dashed_rect(
    draw: ImageDraw.ImageDraw,
    box: tuple[int, int, int, int],
    color: tuple[int, int, int],
    dash_len: int = 6,
    gap_len: int = 4,
) -> None:
    x0, y0, x1, y1 = box
    # Top and bottom edges
    for x in range(x0, x1, dash_len + gap_len):
        xe = min(x + dash_len, x1)
        draw.line([(x, y0), (xe, y0)], fill=color, width=1)
        draw.line([(x, y1), (xe, y1)], fill=color, width=1)
    # Left and right edges
    for y in range(y0, y1, dash_len + gap_len):
        ye = min(y + dash_len, y1)
        draw.line([(x0, y), (x0, ye)], fill=color, width=1)
        draw.line([(x1, y), (x1, ye)], fill=color, width=1)


def _render_single_page_sheet(
    page: DocumentPageModel,
    *,
    doc_title: str,
    format_id: str,
    total_pages: int,
    page_width: int,
    page_height: int,
) -> Image.Image:
    sheet = Image.new("RGBA", (page_width, page_height), (252, 252, 253, 255))
    draw = ImageDraw.Draw(sheet)
    font = ImageFont.load_default()

    margin_x = max(28, int(page_width * 0.085))
    margin_top = max(36, int(page_height * 0.075))
    margin_bottom = max(36, int(page_height * 0.075))
    left = margin_x
    right = page_width - margin_x
    top = margin_top
    bottom = page_height - margin_bottom
    usable_width = right - left

    # Outer paper border
    draw.rectangle([0, 0, page_width - 1, page_height - 1], outline=(212, 212, 216), width=2)

    # Dashed margin guide box
    _draw_dashed_rect(draw, (left, top, right, bottom), color=(161, 161, 170))

    # Header rule and running title
    header_y = top - 16
    draw.text((left, header_y - 10), f"{format_id} · {doc_title[:36]}", fill=(113, 113, 122), font=font)
    draw.line([(left, top - 4), (right, top - 4)], fill=(228, 228, 231), width=1)

    # Footer rule and page number
    draw.line([(left, bottom + 4), (right, bottom + 4)], fill=(228, 228, 231), width=1)
    footer_label = f"Page {page.page_number} of {total_pages}"
    draw.text((left, bottom + 10), footer_label, fill=(113, 113, 122), font=font)

    cursor_y = top + 8

    for item in page.items:
        if cursor_y > bottom - 18:
            break
        itype = item["type"]

        if itype == "heading":
            level = int(item.get("level", 1))
            text = str(item.get("text") or "")
            is_orphan = bool(item.get("orphan", False))

            # If orphan heading, position near the bottom margin and draw amber warning badge
            if is_orphan and cursor_y < bottom - 34:
                cursor_y = max(cursor_y, bottom - 30)

            bar_h = 20 if level == 1 else 17
            bg_color = (241, 245, 249) if level == 1 else (248, 250, 252)
            accent_color = (14, 116, 144) if not is_orphan else (217, 119, 6)
            draw.rectangle([left + 2, cursor_y, right - 2, cursor_y + bar_h], fill=bg_color)
            draw.rectangle([left + 2, cursor_y, left + 6, cursor_y + bar_h], fill=accent_color)
            draw.text((left + 12, cursor_y + 4), f"H{level}  {text[:46]}", fill=(24, 24, 27), font=font)

            if is_orphan:
                # Amber warning badge for orphan heading at page bottom
                badge_w = 112
                bx0 = right - badge_w - 4
                by0 = cursor_y + 2
                draw.rectangle([bx0, by0, right - 4, by0 + 16], fill=(245, 158, 11), outline=(180, 83, 9))
                draw.text((bx0 + 6, by0 + 2), "ORPHAN HEADING", fill=(255, 255, 255), font=font)

            cursor_y += bar_h + 8

        elif itype == "paragraph":
            text = str(item.get("text") or "")
            overflow = bool(item.get("overflow", False))
            chars_per_row = 52
            chunks = [text[i : i + chars_per_row] for i in range(0, max(1, len(text)), chars_per_row)]
            for c_idx, chunk in enumerate(chunks[:6]):
                if cursor_y > bottom - 16:
                    break
                if overflow and c_idx == 0:
                    # Highlight line spilling past right margin
                    draw.rectangle([left + 4, cursor_y - 1, page_width - 4, cursor_y + 13], fill=(254, 226, 226))
                    draw.text((left + 6, cursor_y), chunk[:62], fill=(185, 28, 28), font=font)
                    badge_x = right - 74
                    draw.rectangle(
                        [badge_x, cursor_y - 1, page_width - 4, cursor_y + 13],
                        fill=(220, 38, 38),
                        outline=(153, 27, 27),
                    )
                    draw.text((badge_x + 6, cursor_y), "OVERFLOW!", fill=(255, 255, 255), font=font)
                else:
                    draw.text((left + 6, cursor_y), chunk, fill=(63, 63, 70), font=font)
                cursor_y += 14
            cursor_y += 5

        elif itype == "table":
            rows: list[list[str]] = item.get("rows") or []
            overflow = bool(item.get("overflow", False))
            col_count = max((len(r) for r in rows), default=1)
            table_right = (page_width - 4) if overflow else (right - 4)
            table_w = max(60, table_right - (left + 4))
            col_w = max(28, table_w // max(1, col_count))
            row_h = 18

            for r_idx, row in enumerate(rows[:8]):
                if cursor_y + row_h > bottom - 6:
                    break
                for c_idx in range(col_count):
                    cx0 = left + 4 + c_idx * col_w
                    cx1 = min(page_width - 3, cx0 + col_w)
                    is_past_margin = cx1 > right
                    if r_idx == 0:
                        cell_bg = (254, 226, 226) if is_past_margin else (228, 228, 231)
                    else:
                        cell_bg = (254, 242, 242) if is_past_margin else (255, 255, 255)
                    border_col = (220, 38, 38) if (overflow or is_past_margin) else (161, 161, 170)
                    draw.rectangle([cx0, cursor_y, cx1, cursor_y + row_h], fill=cell_bg, outline=border_col)
                    cell_val = str(row[c_idx]) if c_idx < len(row) else ""
                    max_cell_chars = max(3, (col_w - 8) // 6)
                    draw.text(
                        (cx0 + 4, cursor_y + 3),
                        cell_val[:max_cell_chars],
                        fill=(24, 24, 27),
                        font=font,
                    )
                cursor_y += row_h

            if overflow:
                # Red overflow badge on the right margin
                bx0 = right - 92
                by0 = max(top + 4, cursor_y - row_h * min(len(rows), 8))
                draw.rectangle([bx0, by0, page_width - 4, by0 + 16], fill=(220, 38, 38), outline=(127, 29, 29))
                draw.text((bx0 + 5, by0 + 2), "OVERFLOW ->", fill=(255, 255, 255), font=font)

            cursor_y += 8

    # Top-right status pill on page sheet
    has_err = bool(page.overflow_warnings)
    has_warn = bool(page.orphan_headings)
    if has_err:
        pill_fill = (220, 38, 38)
        pill_text = f"OVERFLOW ({len(page.overflow_warnings)})"
    elif has_warn:
        pill_fill = (245, 158, 11)
        pill_text = f"ORPHAN ({len(page.orphan_headings)})"
    else:
        pill_fill = (16, 185, 129)
        pill_text = "LAYOUT OK"

    pill_w = len(pill_text) * 6 + 14
    draw.rectangle([right - pill_w, header_y - 12, right, header_y + 4], fill=pill_fill)
    draw.text((right - pill_w + 7, header_y - 10), pill_text, fill=(255, 255, 255), font=font)

    del usable_width
    return sheet


def render_document_contact_sheet(
    source_path: str | Path | bytes,
    *,
    max_pages: int = 4,
    page_width: int = 420,
    page_height: int = 594,
    save_preview_path: str | Path | None = None,
) -> dict[str, Any]:
    """Paginate a document and render a Multi-Page Visual Contact-Sheet PNG with layout diagnostics."""
    t0 = time.perf_counter()
    report = inspect_document(source_path)

    rendered_models = report.pages[: max(1, max_pages)]
    num_sheets = len(rendered_models)
    cols = min(2, num_sheets) if num_sheets > 1 else 1
    rows = (num_sheets + cols - 1) // cols

    pad = 24
    banner_h = 44
    canvas_w = cols * page_width + (cols + 1) * pad
    canvas_h = banner_h + rows * page_height + (rows + 1) * pad

    canvas = Image.new("RGBA", (canvas_w, canvas_h), (24, 24, 27, 255))
    cdraw = ImageDraw.Draw(canvas)
    font = ImageFont.load_default()

    # Top dark studio banner
    cdraw.rectangle([0, 0, canvas_w, banner_h], fill=(9, 9, 11, 255))
    all_overflows: list[str] = []
    all_orphans: list[str] = []
    for p in report.pages:
        all_overflows.extend(p.overflow_warnings)
        for oh in p.orphan_headings:
            all_orphans.append(f"Page {p.page_number}: {oh}")

    banner_title = (
        f"FOLIO FORGE CONTACT SHEET · {report.format_id} · {report.title[:40]} · "
        f"{report.page_count} page(s) · Overflows: {len(all_overflows)} · Orphans: {len(all_orphans)}"
    )
    cdraw.text((pad, 15), banner_title, fill=(244, 244, 245), font=font)

    for idx, page_model in enumerate(rendered_models):
        r = idx // cols
        c = idx % cols
        x0 = pad + c * (page_width + pad)
        y0 = banner_h + pad + r * (page_height + pad)

        # Drop shadow
        cdraw.rectangle(
            [x0 + 5, y0 + 5, x0 + page_width + 5, y0 + page_height + 5],
            fill=(9, 9, 11, 180),
        )
        sheet_img = _render_single_page_sheet(
            page_model,
            doc_title=report.title,
            format_id=report.format_id,
            total_pages=report.page_count,
            page_width=page_width,
            page_height=page_height,
        )
        canvas.paste(sheet_img, (x0, y0))

    buf = io.BytesIO()
    canvas.save(buf, format="PNG", optimize=True)
    png_bytes = buf.getvalue()

    saved_path_str: str | None = None
    if save_preview_path is not None:
        out_p = Path(save_preview_path)
        out_p.parent.mkdir(parents=True, exist_ok=True)
        out_p.write_bytes(png_bytes)
        saved_path_str = str(out_p.resolve())

    elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 2)
    return {
        "format_id": report.format_id,
        "valid": report.valid,
        "title": report.title,
        "page_count": report.page_count,
        "rendered_pages": num_sheets,
        "contact_sheet_width": canvas_w,
        "contact_sheet_height": canvas_h,
        "overflow_warnings": all_overflows,
        "orphan_headings": all_orphans,
        "structural_warnings": report.structural_warnings,
        "render_time_ms": elapsed_ms,
        "preview_path": saved_path_str,
        "png_bytes": png_bytes,
    }


__all__ = ["render_document_contact_sheet"]
