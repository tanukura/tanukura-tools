"""Entity-Relationship (ER) & Type Contract Visual-Feedback Renderer for Schema Smith.

Renders any parsed `CanonicalSchemaGraph` (from SQL DDL, Pydantic v2, JSON Schema, OpenAPI 3.1,
Protobuf proto3, TypeScript/Zod, or RFC 4180 CSV) into a crisp dark-themed ER diagram PNG using Pillow,
complete with entity cards, field names, canonical types, `[PK]` / `[REQ]` / `[OPT]` / `[FK]` badges,
and foreign-key / reference connector arrows.
"""

from __future__ import annotations

import io
import math
import time
from pathlib import Path
from typing import Any

from PIL import Image, ImageDraw, ImageFont

from schema_smith.engine import (
    CanonicalEntity,
    CanonicalSchemaGraph,
    _normalize_entity_name,
    _to_pascal_case,
    parse_schema,
)


def _draw_arrow(
    draw: ImageDraw.ImageDraw,
    start: tuple[float, float],
    end: tuple[float, float],
    color: tuple[int, int, int, int] = (34, 211, 238, 230),
    width: int = 2,
) -> None:
    """Draw an orthogonal/cubic-styled connector line with an arrowhead at `end`."""
    sx, sy = start
    ex, ey = end
    mid_x = (sx + ex) / 2.0

    # Orthogonal 3-segment routing for crisp ER lines
    p1 = (sx, sy)
    p2 = (mid_x, sy)
    p3 = (mid_x, ey)
    p4 = (ex, ey)
    draw.line([p1, p2, p3, p4], fill=color, width=width)

    # Origin dot
    r = 3.5
    draw.ellipse((sx - r, sy - r, sx + r, sy + r), fill=color)

    # Arrowhead pointing from p3 -> p4
    dx = ex - mid_x
    dy = ey - ey
    if abs(dx) < 1e-3:
        dx = ex - sx
        dy = ey - sy
    angle = math.atan2(dy, dx)
    arrow_len = 9.0
    arrow_angle = 0.48
    ax1 = ex - arrow_len * math.cos(angle - arrow_angle)
    ay1 = ey - arrow_len * math.sin(angle - arrow_angle)
    ax2 = ex - arrow_len * math.cos(angle + arrow_angle)
    ay2 = ey - arrow_len * math.sin(angle + arrow_angle)
    draw.polygon([(ex, ey), (ax1, ay1), (ax2, ay2)], fill=color)


def render_schema_er_diagram(
    source: str | Path | CanonicalSchemaGraph,
    *,
    source_format: str | None = None,
    width: int = 960,
    save_preview_path: str | Path | None = None,
) -> dict[str, Any]:
    """Render an Entity-Relationship (ER) & Type Contract Diagram PNG from any schema source or `CanonicalSchemaGraph`."""
    t0 = time.perf_counter()
    if isinstance(source, CanonicalSchemaGraph):
        graph = source
    else:
        graph = parse_schema(source, format_id=source_format)

    canvas_w = max(640, int(width))
    entities: list[CanonicalEntity] = graph.entities
    num_entities = len(entities)

    cols = 1 if num_entities <= 1 else (2 if num_entities <= 4 else 3)
    margin_x = 36
    margin_top = 84
    margin_bottom = 44
    gap_x = 44
    gap_y = 36

    card_w = max(240, (canvas_w - 2 * margin_x - (cols - 1) * gap_x) // cols)
    header_h = 36
    row_h = 26
    card_pad_bottom = 12

    # Compute row heights and positions for each entity card
    rows_count = max(1, math.ceil(num_entities / cols))
    row_max_heights: list[int] = []
    for r_idx in range(rows_count):
        slice_ents = entities[r_idx * cols : (r_idx + 1) * cols]
        max_fields = max((len(e.fields) for e in slice_ents), default=1)
        card_h = header_h + max(1, max_fields) * row_h + card_pad_bottom
        row_max_heights.append(card_h)

    total_cards_h = sum(row_max_heights) + max(0, rows_count - 1) * gap_y
    canvas_h = max(320, margin_top + total_cards_h + margin_bottom)

    img = Image.new("RGBA", (canvas_w, canvas_h), (9, 9, 11, 255))
    draw = ImageDraw.Draw(img, "RGBA")
    font = ImageFont.load_default()

    # Subtle background blueprint grid
    grid_step = 32
    for gx in range(0, canvas_w, grid_step):
        draw.line([(gx, 0), (gx, canvas_h)], fill=(24, 24, 27, 255), width=1)
    for gy in range(0, canvas_h, grid_step):
        draw.line([(0, gy), (canvas_w, gy)], fill=(24, 24, 27, 255), width=1)

    # Top Title Banner
    draw.rounded_rectangle(
        (20, 16, canvas_w - 20, 64),
        radius=10,
        fill=(24, 24, 27, 245),
        outline=(63, 63, 70, 255),
        width=1,
    )
    title_text = f"SCHEMA SMITH ER & CONTRACT GRAPH  |  {graph.title} ({graph.source_format})"
    draw.text((34, 26), title_text, fill=(244, 244, 245, 255), font=font)
    total_fields = sum(len(e.fields) for e in entities)
    stats_text = f"Entities: {num_entities}   Fields: {total_fields}   Legend: [PK]=Primary Key  [REQ]=Required  [OPT]=Optional  [FK]=Reference"
    draw.text((34, 43), stats_text, fill=(161, 161, 170, 255), font=font)

    # Track card boxes and field row anchor coordinates for FK connector arrows
    entity_boxes: dict[str, dict[str, int]] = {}
    entity_norm_to_key: dict[str, str] = {}
    field_anchors: dict[tuple[str, str], tuple[int, int, int]] = {}  # (entity_key, field_name_low) -> (x0, x1, center_y)

    curr_y = margin_top
    for r_idx in range(rows_count):
        for c_idx in range(cols):
            e_idx = r_idx * cols + c_idx
            if e_idx >= num_entities:
                break
            ent = entities[e_idx]
            x0 = margin_x + c_idx * (card_w + gap_x)
            y0 = curr_y
            card_h = header_h + max(1, len(ent.fields)) * row_h + card_pad_bottom
            x1 = x0 + card_w
            y1 = y0 + card_h

            entity_boxes[ent.name] = {"x0": x0, "y0": y0, "x1": x1, "y1": y1}
            entity_norm_to_key[_normalize_entity_name(ent.name)] = ent.name

            for f_idx, fld in enumerate(ent.fields):
                fy_center = y0 + header_h + f_idx * row_h + (row_h // 2)
                field_anchors[(ent.name, fld.name.lower())] = (x0, x1, fy_center)
                if fld.primary_key:
                    field_anchors[(ent.name, "__pk__")] = (x0, x1, fy_center)
            if (ent.name, "__pk__") not in field_anchors:
                field_anchors[(ent.name, "__pk__")] = (x0, x1, y0 + header_h + (row_h // 2))

        curr_y += row_max_heights[r_idx] + gap_y

    # Collect relationships
    relationships: list[dict[str, str]] = []
    for ent in entities:
        for fld in ent.fields:
            if not fld.ref_entity:
                continue
            target_key = entity_norm_to_key.get(_normalize_entity_name(fld.ref_entity))
            if not target_key or target_key == ent.name:
                continue
            relationships.append(
                {
                    "from_entity": ent.name,
                    "from_field": fld.name,
                    "to_entity": target_key,
                    "to_field": fld.ref_field or "id",
                }
            )

    # Draw entity cards first
    for ent in entities:
        box = entity_boxes[ent.name]
        x0, y0, x1, y1 = box["x0"], box["y0"], box["x1"], box["y1"]

        # Card body
        draw.rounded_rectangle(
            (x0, y0, x1, y1),
            radius=10,
            fill=(24, 24, 27, 250),
            outline=(63, 63, 70, 255),
            width=2,
        )
        # Header plate
        draw.rounded_rectangle(
            (x0, y0, x1, y0 + header_h),
            radius=10,
            fill=(39, 39, 42, 255),
            outline=(34, 211, 238, 180),
            width=1,
        )
        header_label = f"{_to_pascal_case(ent.name)}  ({ent.name})" if _to_pascal_case(ent.name) != ent.name else ent.name
        draw.text((x0 + 12, y0 + 11), header_label[:34], fill=(34, 211, 238, 255), font=font)

        if not ent.fields:
            draw.text((x0 + 12, y0 + header_h + 6), "(no fields)", fill=(113, 113, 122, 255), font=font)
            continue

        for f_idx, fld in enumerate(ent.fields):
            ry = y0 + header_h + f_idx * row_h
            if f_idx % 2 == 1:
                draw.rectangle((x0 + 2, ry, x1 - 2, ry + row_h), fill=(31, 31, 35, 220))

            # Badge (`[PK]`, `[FK]`, `[REQ]`, `[OPT]`)
            if fld.primary_key:
                badge = "[PK]"
                badge_bg = (161, 98, 7, 230)
                badge_fg = (254, 240, 138, 255)
            elif fld.ref_entity:
                badge = "[FK]"
                badge_bg = (14, 116, 144, 230)
                badge_fg = (165, 243, 252, 255)
            elif fld.required:
                badge = "[REQ]"
                badge_bg = (22, 101, 52, 230)
                badge_fg = (187, 247, 208, 255)
            else:
                badge = "[OPT]"
                badge_bg = (63, 63, 70, 230)
                badge_fg = (212, 212, 216, 255)

            bx0 = x0 + 8
            by0 = ry + 4
            bx1 = bx0 + 36
            by1 = ry + row_h - 4
            draw.rounded_rectangle((bx0, by0, bx1, by1), radius=4, fill=badge_bg)
            draw.text((bx0 + 4, by0 + 3), badge, fill=badge_fg, font=font)

            # Field name
            draw.text((bx1 + 8, ry + 7), fld.name[:22], fill=(244, 244, 245, 255), font=font)

            # Canonical type on the right side
            type_label = fld.canonical_type
            if fld.canonical_type == "array" and fld.items_type:
                type_label = f"{fld.items_type}[]"
            elif fld.ref_entity:
                type_label = f"->{_to_pascal_case(fld.ref_entity)}"
            if fld.nullable and not type_label.endswith("?"):
                type_label += "?"
            type_x = max(bx1 + 110, x1 - 8 - len(type_label) * 6)
            draw.text((type_x, ry + 7), type_label[:18], fill=(167, 139, 250, 255), font=font)

    # Draw relationship connector arrows on top
    for rel in relationships:
        src_key = (rel["from_entity"], rel["from_field"].lower())
        tgt_field_key = (rel["to_entity"], rel["to_field"].lower())
        tgt_pk_key = (rel["to_entity"], "__pk__")
        if src_key not in field_anchors:
            continue
        sx0, sx1, sy = field_anchors[src_key]
        tx0, tx1, ty = field_anchors.get(tgt_field_key) or field_anchors.get(tgt_pk_key, (sx0, sx1, sy))

        if sx1 < tx0:
            start_pt = (float(sx1), float(sy))
            end_pt = (float(tx0), float(ty))
        elif tx1 < sx0:
            start_pt = (float(sx0), float(sy))
            end_pt = (float(tx1), float(ty))
        else:
            start_pt = (float(sx1), float(sy))
            end_pt = (float(tx1), float(ty))

        _draw_arrow(draw, start_pt, end_pt, color=(34, 211, 238, 220), width=2)

    buf = io.BytesIO()
    img.save(buf, format="PNG", optimize=True)
    png_bytes = buf.getvalue()

    saved_path: str | None = None
    if save_preview_path is not None:
        out_p = Path(save_preview_path)
        out_p.parent.mkdir(parents=True, exist_ok=True)
        out_p.write_bytes(png_bytes)
        saved_path = str(out_p.resolve())

    elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 2)
    return {
        "title": graph.title,
        "source_format": graph.source_format,
        "width": canvas_w,
        "height": canvas_h,
        "entity_count": num_entities,
        "field_count": total_fields,
        "relationship_count": len(relationships),
        "relationships": relationships,
        "entity_boxes": entity_boxes,
        "render_time_ms": elapsed_ms,
        "saved_preview_path": saved_path,
        "png_bytes": png_bytes,
    }
