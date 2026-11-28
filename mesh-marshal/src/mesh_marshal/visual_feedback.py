"""Software 3D Orthographic & Isometric Normal-Shaded 4-Panel Contact-Sheet Rasterizer.

Renders any 3D mesh (`.obj`, `.stl`, `.gltf`, `.glb`, `.3mf`, `.usda`) into a 4-panel PNG contact sheet:
1. Top-Left     (`FRONT - XY`)                  : Orthographic front projection with coordinate grid, origin crosshairs & bbox dimensions.
2. Top-Right    (`RIGHT - ZY`)                  : Orthographic side projection with depth ruler.
3. Bottom-Left  (`TOP - XZ`)                    : Orthographic top-down footprint projection.
4. Bottom-Right (`ISOMETRIC 3D + NORMAL SHADING`): Painter's-algorithm Z-sorted triangle rasterizer colored by face normal
                                                  `(nx, ny, nz) -> RGB` with crisp wireframe edges, highlighting any non-manifold
                                                  or boundary defect edges in bright red, plus a telemetry HUD overlay bar.
"""

from __future__ import annotations

import io
import math
import time
from pathlib import Path
from typing import Any

from PIL import Image, ImageDraw, ImageFont

from mesh_marshal.engine import (
    MeshData,
    Vec3,
    analyze_mesh_topology,
    load_mesh,
)


def _clamp_int(val: float, lo: int = 0, hi: int = 255) -> int:
    return max(lo, min(hi, int(round(val))))


def _normal_to_rgb(nx: float, ny: float, nz: float, *, isometric_tint: bool = True) -> tuple[int, int, int]:
    """Map unit normal `(nx, ny, nz)` in `[-1, 1]^3` to an RGB color with key-light shading."""
    # Directional key light from (+0.45, +0.75, +0.48)
    lx, ly, lz = 0.45, 0.75, 0.48
    dot = max(-0.4, nx * lx + ny * ly + nz * lz)
    shade = 0.78 + 0.28 * dot

    if isometric_tint:
        r = _clamp_int(((nx * 0.5 + 0.5) * 205 + 38) * shade, 28, 252)
        g = _clamp_int(((ny * 0.5 + 0.5) * 205 + 38) * shade, 28, 252)
        b = _clamp_int(((nz * 0.5 + 0.5) * 205 + 38) * shade, 28, 252)
        return (r, g, b)

    # Subtle CAD slate-cyan shading for orthographic views
    base_luma = 0.55 + 0.35 * dot
    return (
        _clamp_int(42 * base_luma, 20, 120),
        _clamp_int(148 * base_luma, 45, 210),
        _clamp_int(186 * base_luma, 60, 235),
    )


def _project_iso(pt: Vec3) -> Vec3:
    """Rotate 3D point `(x, y, z)` into true isometric camera space `(x_cam, y_cam, z_depth)`."""
    yaw = math.radians(45.0)
    pitch = math.radians(35.2643897)  # arcsin(1 / sqrt(3))
    cy, sy = math.cos(yaw), math.sin(yaw)
    cp, sp = math.cos(pitch), math.sin(pitch)

    x, y, z = pt
    x1 = x * cy - z * sy
    z1 = x * sy + z * cy
    y2 = y * cp - z1 * sp
    z2 = y * sp + z1 * cp
    return (x1, y2, z2)


def _draw_orthographic_panel(
    draw: ImageDraw.ImageDraw,
    mesh: MeshData,
    face_normals: list[Vec3],
    defect_set: set[tuple[int, int]],
    panel_rect: tuple[int, int, int, int],
    *,
    title: str,
    axis_labels: tuple[str, str],
    coord_fn: Any,
    center_3d: Vec3,
    scale_px: float,
    show_depth_ruler: bool = False,
) -> None:
    x0, y0, x1, y1 = panel_rect
    pw = x1 - x0
    ph = y1 - y0
    cx_px = x0 + pw * 0.5
    cy_px = y0 + ph * 0.54

    # Panel background & border
    draw.rectangle([x0, y0, x1, y1], fill=(14, 15, 20), outline=(39, 39, 46), width=1)

    # Coordinate grid
    grid_step = max(24, int(round(min(pw, ph) / 8)))
    for gx in range(int(cx_px) % grid_step, pw, grid_step):
        px = x0 + gx
        if x0 + 4 < px < x1 - 4:
            draw.line([(px, y0 + 26), (px, y1 - 6)], fill=(24, 26, 34), width=1)
    for gy in range(int(cy_px - y0) % grid_step, ph, grid_step):
        py = y0 + gy
        if y0 + 26 < py < y1 - 6:
            draw.line([(x0 + 4, py), (x1 - 4, py)], fill=(24, 26, 34), width=1)

    # Origin (0, 0, 0) crosshairs projected into this view
    ox_3d, oy_3d, _ = coord_fn((0.0 - center_3d[0], 0.0 - center_3d[1], 0.0 - center_3d[2]))
    orig_px = cx_px + ox_3d * scale_px
    orig_py = cy_px - oy_3d * scale_px
    if x0 + 8 <= orig_px <= x1 - 8:
        draw.line([(orig_px, y0 + 26), (orig_px, y1 - 8)], fill=(45, 55, 72), width=1)
    if y0 + 26 <= orig_py <= y1 - 8:
        draw.line([(x0 + 8, orig_py), (x1 - 8, orig_py)], fill=(45, 55, 72), width=1)
    if x0 + 8 <= orig_px <= x1 - 8 and y0 + 26 <= orig_py <= y1 - 8:
        draw.ellipse([orig_px - 3, orig_py - 3, orig_px + 3, orig_py + 3], outline=(34, 211, 238), width=1)

    # Depth ruler on Right-ZY view
    if show_depth_ruler:
        ruler_y = y1 - 18
        draw.line([(x0 + 24, ruler_y), (x1 - 24, ruler_y)], fill=(82, 92, 112), width=1)
        ticks = 5
        for t_idx in range(ticks + 1):
            frac = t_idx / ticks
            tx = int(round(x0 + 24 + frac * (pw - 48)))
            draw.line([(tx, ruler_y - 4), (tx, ruler_y + 4)], fill=(34, 211, 238), width=1)
            world_u = (tx - cx_px) / max(scale_px, 1e-6)
            draw.text((tx - 10, ruler_y - 15), f"{world_u:+.1f}", fill=(148, 163, 184))

    # Project vertices
    proj_pts: list[tuple[float, float, float]] = []
    min_u, max_u = float("inf"), float("-inf")
    min_v, max_v = float("inf"), float("-inf")
    min_px, max_px = float("inf"), float("-inf")
    min_py, max_py = float("inf"), float("-inf")

    for vx, vy, vz in mesh.vertices:
        u, v, depth = coord_fn((vx - center_3d[0], vy - center_3d[1], vz - center_3d[2]))
        sx = cx_px + u * scale_px
        sy = cy_px - v * scale_px
        proj_pts.append((sx, sy, depth))
        min_u, max_u = min(min_u, u), max(max_u, u)
        min_v, max_v = min(min_v, v), max(max_v, v)
        min_px, max_px = min(min_px, sx), max(max_px, sx)
        min_py, max_py = min(min_py, sy), max(max_py, sy)

    # Sort triangles back-to-front by average depth
    tri_records: list[tuple[float, int, tuple[int, int, int]]] = []
    for f_idx, (i0, i1, i2) in enumerate(mesh.faces):
        z_avg = (proj_pts[i0][2] + proj_pts[i1][2] + proj_pts[i2][2]) / 3.0
        tri_records.append((z_avg, f_idx, (i0, i1, i2)))
    tri_records.sort(key=lambda item: item[0])

    for _, f_idx, (i0, i1, i2) in tri_records:
        p0 = (proj_pts[i0][0], proj_pts[i0][1])
        p1 = (proj_pts[i1][0], proj_pts[i1][1])
        p2 = (proj_pts[i2][0], proj_pts[i2][1])
        nx, ny, nz = face_normals[f_idx]
        fill_rgb = _normal_to_rgb(nx, ny, nz, isometric_tint=False)
        draw.polygon([p0, p1, p2], fill=fill_rgb, outline=(125, 211, 252))

    # Bounding-box callout frame & dimension labels
    if proj_pts and math.isfinite(min_px) and math.isfinite(max_px):
        bx0 = max(x0 + 8, int(round(min_px)))
        by0 = max(y0 + 28, int(round(min_py)))
        bx1 = min(x1 - 8, int(round(max_px)))
        by1 = min(y1 - 8, int(round(max_py)))
        if bx1 > bx0 and by1 > by0:
            draw.rectangle([bx0, by0, bx1, by1], outline=(167, 139, 250), width=1)
        du = max_u - min_u
        dv = max_v - min_v
        dim_label = f"d{axis_labels[0]}={du:.2f}  d{axis_labels[1]}={dv:.2f}"
        draw.text((x0 + 12, y1 - 32 if show_depth_ruler else y1 - 18), dim_label, fill=(196, 181, 253))

    # Highlight non-manifold / boundary defect edges in bright red
    for u_idx, v_idx in defect_set:
        if 0 <= u_idx < len(proj_pts) and 0 <= v_idx < len(proj_pts):
            pa = (proj_pts[u_idx][0], proj_pts[u_idx][1])
            pb = (proj_pts[v_idx][0], proj_pts[v_idx][1])
            draw.line([pa, pb], fill=(255, 48, 64), width=3)

    # Panel title header bar
    draw.rectangle([x0, y0, x1, y0 + 24], fill=(22, 24, 32), outline=(39, 39, 46), width=1)
    draw.text((x0 + 10, y0 + 5), title, fill=(244, 244, 245))
    draw.text((x1 - 74, y0 + 5), f"[{axis_labels[0]} / {axis_labels[1]}]", fill=(34, 211, 238))


def _draw_isometric_panel(
    draw: ImageDraw.ImageDraw,
    mesh: MeshData,
    face_normals: list[Vec3],
    defect_set: set[tuple[int, int]],
    panel_rect: tuple[int, int, int, int],
    *,
    center_3d: Vec3,
    half_extent: float,
    scale_px: float,
) -> None:
    x0, y0, x1, y1 = panel_rect
    pw = x1 - x0
    ph = y1 - y0
    cx_px = x0 + pw * 0.5
    cy_px = y0 + ph * 0.55

    draw.rectangle([x0, y0, x1, y1], fill=(12, 13, 18), outline=(39, 39, 46), width=1)

    # Draw isometric floor grid at y = -half_extent
    grid_div = 4
    floor_y = -half_extent
    for g in range(-grid_div, grid_div + 1):
        t = (g / grid_div) * half_extent * 1.15
        p_a = _project_iso((-half_extent * 1.15, floor_y, t))
        p_b = _project_iso((half_extent * 1.15, floor_y, t))
        draw.line(
            [
                (cx_px + p_a[0] * scale_px, cy_px - p_a[1] * scale_px),
                (cx_px + p_b[0] * scale_px, cy_px - p_b[1] * scale_px),
            ],
            fill=(26, 30, 40),
            width=1,
        )
        p_c = _project_iso((t, floor_y, -half_extent * 1.15))
        p_d = _project_iso((t, floor_y, half_extent * 1.15))
        draw.line(
            [
                (cx_px + p_c[0] * scale_px, cy_px - p_c[1] * scale_px),
                (cx_px + p_d[0] * scale_px, cy_px - p_d[1] * scale_px),
            ],
            fill=(26, 30, 40),
            width=1,
        )

    # Project all mesh vertices into isometric space
    proj_pts: list[tuple[float, float, float]] = []
    for vx, vy, vz in mesh.vertices:
        u, v, depth = _project_iso((vx - center_3d[0], vy - center_3d[1], vz - center_3d[2]))
        sx = cx_px + u * scale_px
        sy = cy_px - v * scale_px
        proj_pts.append((sx, sy, depth))

    # Painter's algorithm Z-sorted triangles
    tri_records: list[tuple[float, int, tuple[int, int, int]]] = []
    for f_idx, (i0, i1, i2) in enumerate(mesh.faces):
        z_avg = (proj_pts[i0][2] + proj_pts[i1][2] + proj_pts[i2][2]) / 3.0
        tri_records.append((z_avg, f_idx, (i0, i1, i2)))
    tri_records.sort(key=lambda item: item[0])

    for _, f_idx, (i0, i1, i2) in tri_records:
        p0 = (proj_pts[i0][0], proj_pts[i0][1])
        p1 = (proj_pts[i1][0], proj_pts[i1][1])
        p2 = (proj_pts[i2][0], proj_pts[i2][1])
        nx, ny, nz = face_normals[f_idx]
        rgb = _normal_to_rgb(nx, ny, nz, isometric_tint=True)
        draw.polygon([p0, p1, p2], fill=rgb, outline=(18, 20, 28))
        draw.line([p0, p1, p2, p0], fill=(228, 228, 235), width=1)

    # Highlight non-manifold / boundary defect edges in bright red on top
    for u_idx, v_idx in defect_set:
        if 0 <= u_idx < len(proj_pts) and 0 <= v_idx < len(proj_pts):
            pa = (proj_pts[u_idx][0], proj_pts[u_idx][1])
            pb = (proj_pts[v_idx][0], proj_pts[v_idx][1])
            draw.line([pa, pb], fill=(255, 48, 64), width=3)

    # 3D Axis triad gizmo in bottom-left of isometric panel
    giz_ox = x0 + 38
    giz_oy = y1 - 28
    giz_len = 22.0
    for axis_vec, color, label in (
        ((1.0, 0.0, 0.0), (248, 113, 113), "+X"),
        ((0.0, 1.0, 0.0), (74, 222, 128), "+Y"),
        ((0.0, 0.0, 1.0), (56, 189, 248), "+Z"),
    ):
        ax_u, ax_v, _ = _project_iso(axis_vec)
        ex = giz_ox + ax_u * giz_len
        ey = giz_oy - ax_v * giz_len
        draw.line([(giz_ox, giz_oy), (ex, ey)], fill=color, width=2)
        draw.text((ex + 2, ey - 6), label, fill=color)

    # Normal legend pill in bottom-right of isometric panel
    legend_text = "Normal RGB: X->R  Y->G  Z->B"
    if defect_set:
        legend_text = f"DEFECT EDGES ({len(defect_set)}) IN RED"
        draw.text((x1 - 195, y1 - 18), legend_text, fill=(255, 82, 96))
    else:
        draw.text((x1 - 185, y1 - 18), legend_text, fill=(161, 161, 170))

    # Panel title header bar
    draw.rectangle([x0, y0, x1, y0 + 24], fill=(22, 24, 32), outline=(39, 39, 46), width=1)
    draw.text((x0 + 10, y0 + 5), "ISOMETRIC 3D + NORMAL SHADING", fill=(244, 244, 245))
    draw.text((x1 - 88, y0 + 5), "[PAINTER Z]", fill=(167, 139, 250))


def render_mesh_contact_sheet(
    source_path: str | Path | MeshData,
    *,
    width: int = 960,
    height: int = 720,
    save_preview_path: str | Path | None = None,
) -> dict[str, Any]:
    """Render a 4-panel orthographic + normal-shaded isometric 3D contact sheet PNG and return topology diagnostics."""
    t0 = time.perf_counter()
    if isinstance(source_path, MeshData):
        mesh = source_path
    else:
        mesh = load_mesh(source_path)

    topo = analyze_mesh_topology(source_path)
    face_normals = mesh.compute_face_normals()
    defect_set = {tuple(sorted((u, v))) for u, v in topo.defect_edges}

    w = max(480, int(width))
    h = max(360, int(height))
    hud_h = 48
    avail_h = h - hud_h
    half_w = w // 2
    half_h = avail_h // 2

    # Compute common center and uniform scale so all 3 orthographic panels share consistent scale
    cx = 0.5 * (topo.bbox_min[0] + topo.bbox_max[0])
    cy = 0.5 * (topo.bbox_min[1] + topo.bbox_max[1])
    cz = 0.5 * (topo.bbox_min[2] + topo.bbox_max[2])
    center_3d: Vec3 = (cx, cy, cz)

    max_dim = max(topo.dimensions[0], topo.dimensions[1], topo.dimensions[2], 1e-4)
    half_extent = max_dim * 0.5
    panel_min_span = min(half_w, half_h - 32)
    ortho_scale = (panel_min_span * 0.62) / max_dim
    iso_scale = (panel_min_span * 0.54) / max_dim

    img = Image.new("RGBA", (w, h), (9, 9, 11, 255))
    draw = ImageDraw.Draw(img)
    _ = ImageFont.load_default()

    # 1. Top-Left: FRONT - XY (+X right, +Y up, +Z depth)
    _draw_orthographic_panel(
        draw,
        mesh,
        face_normals,
        defect_set,
        (0, 0, half_w, half_h),
        title="FRONT - XY",
        axis_labels=("X", "Y"),
        coord_fn=lambda p: (p[0], p[1], p[2]),
        center_3d=center_3d,
        scale_px=ortho_scale,
    )

    # 2. Top-Right: RIGHT - ZY (-Z right, +Y up, +X depth) with depth ruler
    _draw_orthographic_panel(
        draw,
        mesh,
        face_normals,
        defect_set,
        (half_w, 0, w - 1, half_h),
        title="RIGHT - ZY",
        axis_labels=("Z", "Y"),
        coord_fn=lambda p: (-p[2], p[1], p[0]),
        center_3d=center_3d,
        scale_px=ortho_scale,
        show_depth_ruler=True,
    )

    # 3. Bottom-Left: TOP - XZ (+X right, -Z up on screen so +Z is forward/down, +Y depth)
    _draw_orthographic_panel(
        draw,
        mesh,
        face_normals,
        defect_set,
        (0, half_h, half_w, avail_h),
        title="TOP - XZ",
        axis_labels=("X", "Z"),
        coord_fn=lambda p: (p[0], -p[2], p[1]),
        center_3d=center_3d,
        scale_px=ortho_scale,
    )

    # 4. Bottom-Right: ISOMETRIC 3D + NORMAL SHADING
    _draw_isometric_panel(
        draw,
        mesh,
        face_normals,
        defect_set,
        (half_w, half_h, w - 1, avail_h),
        center_3d=center_3d,
        half_extent=half_extent,
        scale_px=iso_scale,
    )

    # Bottom Telemetry HUD Overlay Bar
    draw.rectangle([0, avail_h, w - 1, h - 1], fill=(9, 9, 11), outline=(39, 39, 46), width=1)
    if topo.is_watertight and topo.is_manifold and topo.consistent_normals:
        status_label = "WATERTIGHT MANIFOLD"
        status_color = (16, 185, 129)
    elif topo.is_manifold and not topo.is_watertight:
        status_label = f"OPEN MANIFOLD (BOUNDARY={topo.boundary_edge_count})"
        status_color = (245, 158, 11)
    else:
        status_label = (
            f"TOPOLOGY DEFECT (NON-MANIFOLD={topo.non_manifold_edge_count}, BOUNDARY={topo.boundary_edge_count})"
        )
        status_color = (239, 68, 68)

    line1 = (
        f"MESH MARSHAL  |  {mesh.name} ({topo.format_id or 'MESH'})  |  "
        f"Vertices: {topo.vertex_count}  Triangles: {topo.triangle_count}  "
        f"Edges: {topo.edge_count}  Euler(V-E+F): {topo.euler_characteristic}"
    )
    dx, dy, dz = topo.dimensions
    line2 = (
        f"Volume: {topo.volume:.4f}  Area: {topo.surface_area:.4f}  "
        f"BBox: ({topo.bbox_min[0]:.2f},{topo.bbox_min[1]:.2f},{topo.bbox_min[2]:.2f}).."
        f"({topo.bbox_max[0]:.2f},{topo.bbox_max[1]:.2f},{topo.bbox_max[2]:.2f}) "
        f"[{dx:.2f} x {dy:.2f} x {dz:.2f}]"
    )
    draw.text((12, avail_h + 7), line1, fill=(244, 244, 245))
    draw.text((12, avail_h + 25), line2, fill=(161, 161, 170))
    draw.text((w - min(340, len(status_label) * 6 + 24), avail_h + 7), status_label, fill=status_color)

    buf = io.BytesIO()
    img.save(buf, format="PNG", optimize=True)
    png_bytes = buf.getvalue()

    saved_path_str: str | None = None
    if save_preview_path is not None:
        out_p = Path(save_preview_path)
        out_p.parent.mkdir(parents=True, exist_ok=True)
        out_p.write_bytes(png_bytes)
        saved_path_str = str(out_p.resolve())

    elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 2)
    return {
        "width": w,
        "height": h,
        "render_time_ms": elapsed_ms,
        "saved_preview_path": saved_path_str,
        "panels": [
            "FRONT - XY",
            "RIGHT - ZY",
            "TOP - XZ",
            "ISOMETRIC 3D + NORMAL SHADING",
        ],
        "topology": topo.model_dump(),
        "png_bytes": png_bytes,
    }
