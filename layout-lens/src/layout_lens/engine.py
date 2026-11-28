"""Core Standards-Governed Layout, Accessibility, Contrast & TUI Audit Engine for Layout Lens.

Implements:
1. `compute_wcag_contrast`: W3C WCAG 2.2 relative luminance, contrast ratio (1..21), AA/AAA pass/fail,
   and automatic closest-accessible foreground hex color solver.
2. `audit_layout_boxes`: 2D spatial bounding-box collision detector, viewport clipping/overflow analyzer,
   WCAG 2.2 SC 2.5.8 target size (>= 24x24px) validator, and per-box contrast auditor.
3. `audit_html_accessibility_and_layout`: Pure-Python HTML + CSS parser validating WHATWG HTML Living Standard,
   W3C WAI-ARIA 1.2 semantics, WCAG 2.2 contrast & target sizes, sibling box collisions, and viewport overflow.
4. `audit_tui_ansi_screen`: ECMA-48 / ANSI X3.64 SGR parser, Unicode UAX #11 East Asian Width CJK/emoji cell-grid
   calculator, line-wrap/row overflow detector, cell contrast checker, and Unicode box-drawing continuity verifier.
"""

from __future__ import annotations

import math
import re
import unicodedata
from html.parser import HTMLParser
from pathlib import Path
from typing import Any

from PIL import ImageColor
from pydantic import BaseModel, ConfigDict, Field

from layout_lens.standards import ContrastAuditResult, LayoutFinding

# ---------------------------------------------------------------------------
# Color Parsing & W3C WCAG 2.2 Relative Luminance / Contrast Engine
# ---------------------------------------------------------------------------

_NAMED_CSS_COLORS: dict[str, str] = {
    "black": "#000000",
    "white": "#FFFFFF",
    "red": "#FF0000",
    "green": "#008000",
    "blue": "#0000FF",
    "yellow": "#FFFF00",
    "cyan": "#00FFFF",
    "magenta": "#FF00FF",
    "gray": "#808080",
    "grey": "#808080",
    "darkgray": "#A9A9A9",
    "darkgrey": "#A9A9A9",
    "lightgray": "#D3D3D3",
    "lightgrey": "#D3D3D3",
    "dimgray": "#696969",
    "dimgrey": "#696969",
    "silver": "#C0C0C0",
    "whitesmoke": "#F5F5F5",
    "orange": "#FFA500",
    "purple": "#800080",
    "navy": "#000080",
    "teal": "#008080",
    "maroon": "#800000",
    "olive": "#808000",
    "lime": "#00FF00",
    "aqua": "#00FFFF",
    "fuchsia": "#FF00FF",
    "coral": "#FF7F50",
    "crimson": "#DC143C",
    "gold": "#FFD700",
    "indigo": "#4B0082",
    "ivory": "#FFFFF0",
    "khaki": "#F0E68C",
    "lavender": "#E6E6FA",
    "pink": "#FFC0CB",
    "plum": "#DDA0DD",
    "salmon": "#FA8072",
    "skyblue": "#87CEEB",
    "slateblue": "#6A5ACD",
    "slategray": "#708090",
    "slategrey": "#708090",
    "tan": "#D2B48C",
    "tomato": "#FF6347",
    "turquoise": "#40E0D0",
    "violet": "#EE82EE",
    "wheat": "#F5DEB3",
    "transparent": "#FFFFFF",
}

_RGB_FUNC_RE = re.compile(
    r"^rgba?\(\s*([0-9.]+%?)\s*[, ]\s*([0-9.]+%?)\s*[, ]\s*([0-9.]+%?)(?:\s*[,/]\s*[0-9.]+%?)?\s*\)$",
    re.IGNORECASE,
)


def parse_css_color(color_str: str) -> tuple[int, int, int]:
    """Parse any CSS hex (`#rgb`, `#rrggbb`), `rgb()`, `rgba()`, or named color into an `(R, G, B)` 8-bit tuple."""
    raw = (color_str or "").strip()
    if not raw:
        raise ValueError("Empty color string.")

    lower = raw.lower()
    if lower in _NAMED_CSS_COLORS:
        raw = _NAMED_CSS_COLORS[lower]

    if raw.startswith("#"):
        hex_part = raw[1:]
        if len(hex_part) == 3:
            r = int(hex_part[0] * 2, 16)
            g = int(hex_part[1] * 2, 16)
            b = int(hex_part[2] * 2, 16)
            return (r, g, b)
        if len(hex_part) == 4:
            r = int(hex_part[0] * 2, 16)
            g = int(hex_part[1] * 2, 16)
            b = int(hex_part[2] * 2, 16)
            return (r, g, b)
        if len(hex_part) in (6, 8):
            r = int(hex_part[0:2], 16)
            g = int(hex_part[2:4], 16)
            b = int(hex_part[4:6], 16)
            return (r, g, b)
        raise ValueError(f"Invalid hex color format: {color_str!r}")

    m = _RGB_FUNC_RE.match(raw)
    if m:
        channels: list[int] = []
        for token in m.groups():
            if token.endswith("%"):
                pct = float(token[:-1])
                val = round((pct / 100.0) * 255.0)
            else:
                val = round(float(token))
            channels.append(max(0, min(255, val)))
        return (channels[0], channels[1], channels[2])

    try:
        rgb = ImageColor.getrgb(raw)
        return (int(rgb[0]), int(rgb[1]), int(rgb[2]))
    except Exception as exc:
        raise ValueError(f"Unsupported CSS color {color_str!r}: {exc}") from exc


def rgb_to_hex(rgb: tuple[int, int, int]) -> str:
    """Format an `(R, G, B)` tuple as uppercase `#RRGGBB`."""
    r, g, b = (max(0, min(255, int(c))) for c in rgb)
    return f"#{r:02X}{g:02X}{b:02X}"


def relative_luminance(rgb: tuple[int, int, int]) -> float:
    """Compute exact W3C WCAG 2.2 relative luminance `L = 0.2126*R + 0.7152*G + 0.0722*B`."""

    def _linearize(channel_8bit: int) -> float:
        c = max(0, min(255, channel_8bit)) / 255.0
        if c <= 0.04045:
            return c / 12.92
        return ((c + 0.055) / 1.055) ** 2.4

    r_lin = _linearize(rgb[0])
    g_lin = _linearize(rgb[1])
    b_lin = _linearize(rgb[2])
    return 0.2126 * r_lin + 0.7152 * g_lin + 0.0722 * b_lin


def contrast_ratio_from_luminance(lum1: float, lum2: float) -> float:
    """Compute W3C contrast ratio `(L_lighter + 0.05) / (L_darker + 0.05)` in `[1.0, 21.0]`."""
    lighter = max(lum1, lum2)
    darker = min(lum1, lum2)
    return (lighter + 0.05) / (darker + 0.05)


def _solve_closest_accessible_fg(
    fg_rgb: tuple[int, int, int],
    bg_rgb: tuple[int, int, int],
    target_ratio: float,
) -> tuple[str, float]:
    """Find the closest foreground hex color to `fg_rgb` that satisfies `target_ratio` against `bg_rgb`."""
    bg_lum = relative_luminance(bg_rgb)
    fg_lum = relative_luminance(fg_rgb)
    current_ratio = contrast_ratio_from_luminance(fg_lum, bg_lum)
    if current_ratio >= target_ratio:
        return rgb_to_hex(fg_rgb), round(current_ratio, 2)

    candidates: list[tuple[float, tuple[int, int, int], float]] = []
    # Search along trajectories toward pure black (0, 0, 0) and pure white (255, 255, 255)
    for anchor in ((0, 0, 0), (255, 255, 255)):
        best_for_anchor: tuple[float, tuple[int, int, int], float] | None = None
        for step in range(1, 257):
            t = step / 256.0
            cand = (
                round(fg_rgb[0] + (anchor[0] - fg_rgb[0]) * t),
                round(fg_rgb[1] + (anchor[1] - fg_rgb[1]) * t),
                round(fg_rgb[2] + (anchor[2] - fg_rgb[2]) * t),
            )
            c_lum = relative_luminance(cand)
            c_ratio = contrast_ratio_from_luminance(c_lum, bg_lum)
            if round(c_ratio, 2) >= target_ratio and c_ratio >= target_ratio:
                dist = math.sqrt(sum((cand[i] - fg_rgb[i]) ** 2 for i in range(3)))
                best_for_anchor = (dist, cand, round(c_ratio, 2))
                break
        if best_for_anchor is not None:
            candidates.append(best_for_anchor)

    if candidates:
        candidates.sort(key=lambda item: item[0])
        _, chosen_rgb, achieved_ratio = candidates[0]
        return rgb_to_hex(chosen_rgb), achieved_ratio

    # Fallback: pick pure black or pure white whichever has higher contrast against bg
    black_ratio = contrast_ratio_from_luminance(0.0, bg_lum)
    white_ratio = contrast_ratio_from_luminance(1.0, bg_lum)
    if black_ratio >= white_ratio:
        return "#000000", round(black_ratio, 2)
    return "#FFFFFF", round(white_ratio, 2)


def compute_wcag_contrast(
    fg_color: str,
    bg_color: str,
    *,
    font_size_px: float = 16.0,
    bold: bool = False,
) -> ContrastAuditResult:
    """Compute W3C WCAG 2.2 relative luminance, contrast ratio, AA/AAA compliance, and auto-remediated hex color."""
    fg_rgb = parse_css_color(fg_color)
    bg_rgb = parse_css_color(bg_color)
    fg_hex = rgb_to_hex(fg_rgb)
    bg_hex = rgb_to_hex(bg_rgb)

    fg_lum = relative_luminance(fg_rgb)
    bg_lum = relative_luminance(bg_rgb)
    raw_ratio = contrast_ratio_from_luminance(fg_lum, bg_lum)
    ratio = round(raw_ratio, 2)

    is_large_text = (font_size_px >= 24.0) or (bold and font_size_px >= 18.66)
    required_aa = 3.0 if is_large_text else 4.5
    required_aaa = 4.5 if is_large_text else 7.0

    aa_normal = ratio >= 4.5
    aa_large = ratio >= 3.0
    aaa_normal = ratio >= 7.0
    aaa_large = ratio >= 4.5
    ui_component_aa = ratio >= 3.0

    passes_aa = ratio >= required_aa
    passes_aaa = ratio >= required_aaa

    suggested_fg_aa, suggested_aa_ratio = _solve_closest_accessible_fg(fg_rgb, bg_rgb, required_aa)
    suggested_fg_aaa, suggested_aaa_ratio = _solve_closest_accessible_fg(fg_rgb, bg_rgb, required_aaa)

    return ContrastAuditResult(
        fg_input=fg_color,
        bg_input=bg_color,
        fg_hex=fg_hex,
        bg_hex=bg_hex,
        fg_rgb=fg_rgb,
        bg_rgb=bg_rgb,
        fg_luminance=round(fg_lum, 6),
        bg_luminance=round(bg_lum, 6),
        contrast_ratio=ratio,
        font_size_px=font_size_px,
        bold=bold,
        is_large_text=is_large_text,
        required_aa_ratio=required_aa,
        required_aaa_ratio=required_aaa,
        aa_normal=aa_normal,
        aa_large=aa_large,
        aaa_normal=aaa_normal,
        aaa_large=aaa_large,
        ui_component_aa=ui_component_aa,
        passes_aa=passes_aa,
        passes_aaa=passes_aaa,
        suggested_fg_hex=suggested_fg_aa,
        suggested_fg_aa=suggested_fg_aa,
        suggested_fg_aaa=suggested_fg_aaa,
        suggested_aa_ratio=suggested_aa_ratio,
        suggested_aaa_ratio=suggested_aaa_ratio,
    )


# ---------------------------------------------------------------------------
# Box Model & Layout Audit Data Structures
# ---------------------------------------------------------------------------

_INTERACTIVE_ROLES = {
    "button",
    "link",
    "input",
    "checkbox",
    "radio",
    "switch",
    "tab",
    "menuitem",
    "combobox",
    "slider",
    "textbox",
    "searchbox",
    "spinbutton",
    "option",
}

_INTERACTIVE_TAGS = {"a", "button", "input", "select", "textarea", "summary"}


class BoxSpec(BaseModel):
    """Normalized 2D bounding box and style specification for a UI element."""

    model_config = ConfigDict(extra="forbid")

    id: str = Field(..., description="Unique box or DOM element identifier")
    role: str = Field(default="generic", description="ARIA or UI role (e.g. button, heading, container)")
    tag: str = Field(default="div", description="HTML or widget tag name")
    x: float = Field(..., description="Left X coordinate in CSS pixels")
    y: float = Field(..., description="Top Y coordinate in CSS pixels")
    width: float = Field(..., description="Box width in CSS pixels")
    height: float = Field(..., description="Box height in CSS pixels")
    fg: str | None = Field(default=None, description="Foreground / text color")
    bg: str | None = Field(default=None, description="Background fill color")
    font_size: float = Field(default=16.0, description="Font size in CSS pixels")
    bold: bool = Field(default=False, description="Whether text is bold")
    text: str = Field(default="", description="Visible text label inside the box")
    allow_overlap: bool = Field(default=False, description="Whether this box is allowed to overlap siblings")
    interactive: bool | None = Field(default=None, description="Explicit interactive target override")
    parent_id: str | None = Field(default=None, description="Optional parent container ID")
    z_index: int = Field(default=0, description="Stacking order")

    @property
    def x2(self) -> float:
        return self.x + self.width

    @property
    def y2(self) -> float:
        return self.y + self.height

    @property
    def area(self) -> float:
        return max(0.0, self.width) * max(0.0, self.height)

    @property
    def is_interactive(self) -> bool:
        if self.interactive is not None:
            return self.interactive
        return self.role.lower() in _INTERACTIVE_ROLES or self.tag.lower() in _INTERACTIVE_TAGS


class BoxCollision(BaseModel):
    """Intersection metrics between two colliding sibling/peer UI boxes."""

    model_config = ConfigDict(extra="forbid")

    box_a_id: str
    box_b_id: str
    intersection_rect: tuple[float, float, float, float] = Field(
        ...,
        description="(x, y, width, height) of the overlapping region in pixels",
    )
    intersection_area: float = Field(..., description="Overlapping area in square pixels")
    overlap_ratio_a: float = Field(..., description="Fraction of box_a covered by the collision [0..1]")
    overlap_ratio_b: float = Field(..., description="Fraction of box_b covered by the collision [0..1]")


class ViewportOverflow(BaseModel):
    """Viewport clipping / overflow metrics for a UI box extending outside `[0, W] x [0, H]`."""

    model_config = ConfigDict(extra="forbid")

    box_id: str
    box_rect: tuple[float, float, float, float]
    viewport_width: int
    viewport_height: int
    overflow_left: float = 0.0
    overflow_top: float = 0.0
    overflow_right: float = 0.0
    overflow_bottom: float = 0.0
    directions: list[str] = Field(default_factory=list)


class LayoutAuditReport(BaseModel):
    """Comprehensive layout, collision, viewport, WCAG 2.2 contrast, and WAI-ARIA audit report."""

    model_config = ConfigDict(extra="forbid")

    passed: bool = Field(..., description="True when zero error-severity findings exist")
    source_type: str = Field(..., description="'boxes' or 'html'")
    viewport_width: int
    viewport_height: int
    total_boxes: int
    collision_count: int
    overflow_count: int
    contrast_failure_count: int
    target_size_violation_count: int
    aria_html_issue_count: int
    error_count: int
    warning_count: int
    boxes: list[BoxSpec] = Field(default_factory=list)
    collisions: list[BoxCollision] = Field(default_factory=list)
    overflows: list[ViewportOverflow] = Field(default_factory=list)
    contrast_results: dict[str, ContrastAuditResult] = Field(default_factory=dict)
    findings: list[LayoutFinding] = Field(default_factory=list)


def _coerce_box_spec(raw: dict[str, Any] | BoxSpec, index: int) -> BoxSpec:
    if isinstance(raw, BoxSpec):
        return raw
    d = dict(raw)
    box_id = str(d.get("id") or d.get("element_id") or f"box_{index}")
    role = str(d.get("role") or d.get("tag") or "generic")
    tag = str(d.get("tag") or d.get("role") or "div")
    x = float(d.get("x", d.get("left", 0.0)))
    y = float(d.get("y", d.get("top", 0.0)))
    width = float(d.get("width", d.get("w", 0.0)))
    height = float(d.get("height", d.get("h", 0.0)))
    fg = d.get("fg") or d.get("color") or d.get("foreground")
    bg = d.get("bg") or d.get("background") or d.get("background_color")
    font_size = float(d.get("font_size", d.get("font_size_px", 16.0)))
    bold = bool(d.get("bold", False))
    text = str(d.get("text") or d.get("label") or "")
    allow_overlap = bool(d.get("allow_overlap", False))
    interactive = d.get("interactive")
    parent_id = d.get("parent_id")
    z_index = int(d.get("z_index", 0))
    return BoxSpec(
        id=box_id,
        role=role,
        tag=tag,
        x=x,
        y=y,
        width=width,
        height=height,
        fg=str(fg) if fg is not None else None,
        bg=str(bg) if bg is not None else None,
        font_size=font_size,
        bold=bold,
        text=text,
        allow_overlap=allow_overlap,
        interactive=bool(interactive) if interactive is not None else None,
        parent_id=str(parent_id) if parent_id is not None else None,
        z_index=z_index,
    )


def _build_ancestor_map(boxes: list[BoxSpec]) -> dict[str, set[str]]:
    parent_of = {b.id: b.parent_id for b in boxes if b.parent_id}
    ancestors: dict[str, set[str]] = {}
    for b in boxes:
        anc: set[str] = set()
        curr = parent_of.get(b.id)
        visited: set[str] = set()
        while curr and curr not in visited:
            anc.add(curr)
            visited.add(curr)
            curr = parent_of.get(curr)
        ancestors[b.id] = anc
    return ancestors


def audit_layout_boxes(
    boxes: list[dict[str, Any] | BoxSpec],
    *,
    viewport_width: int = 1280,
    viewport_height: int = 800,
    extra_findings: list[LayoutFinding] | None = None,
    source_type: str = "boxes",
) -> LayoutAuditReport:
    """Audit explicit UI layout boxes for pairwise collisions, viewport overflow, target sizes, and WCAG 2.2 contrast."""
    norm_boxes = [_coerce_box_spec(b, idx) for idx, b in enumerate(boxes)]
    ancestors = _build_ancestor_map(norm_boxes)

    findings: list[LayoutFinding] = list(extra_findings or [])
    collisions: list[BoxCollision] = []
    overflows: list[ViewportOverflow] = []
    contrast_results: dict[str, ContrastAuditResult] = {}

    contrast_failures = 0
    target_size_violations = 0

    # 1. Per-box audits: viewport containment, WCAG 2.5.8 target size, and WCAG 1.4.3 contrast
    for box in norm_boxes:
        ov_left = max(0.0, -box.x)
        ov_top = max(0.0, -box.y)
        ov_right = max(0.0, box.x2 - viewport_width)
        ov_bottom = max(0.0, box.y2 - viewport_height)
        dirs: list[str] = []
        if ov_left > 0:
            dirs.append("left")
        if ov_top > 0:
            dirs.append("top")
        if ov_right > 0:
            dirs.append("right")
        if ov_bottom > 0:
            dirs.append("bottom")

        if dirs:
            ov = ViewportOverflow(
                box_id=box.id,
                box_rect=(box.x, box.y, box.width, box.height),
                viewport_width=viewport_width,
                viewport_height=viewport_height,
                overflow_left=round(ov_left, 2),
                overflow_top=round(ov_top, 2),
                overflow_right=round(ov_right, 2),
                overflow_bottom=round(ov_bottom, 2),
                directions=dirs,
            )
            overflows.append(ov)
            findings.append(
                LayoutFinding(
                    code="CSS-VIEWPORT-OVERFLOW",
                    standard_id="CSS_BOX_GRID",
                    clause="W3C CSS Box Model Level 3 / Viewport Containment",
                    severity="error",
                    element_id=box.id,
                    message=(
                        f"Element '{box.id}' ({box.x:.1f}, {box.y:.1f}, {box.width:.1f}x{box.height:.1f}) "
                        f"overflows {viewport_width}x{viewport_height} viewport on {', '.join(dirs)}."
                    ),
                    remediation=(
                        f"Constrain '{box.id}' coordinates and dimensions so x >= 0, y >= 0, "
                        f"x + width <= {viewport_width}, and y + height <= {viewport_height}."
                    ),
                    details=ov.model_dump(mode="json"),
                )
            )

        # WCAG 2.2 SC 2.5.8 Target Size (Minimum): >= 24x24 CSS px for interactive elements
        if box.is_interactive and (box.width < 24.0 or box.height < 24.0):
            target_size_violations += 1
            findings.append(
                LayoutFinding(
                    code="WCAG-2.5.8-TARGET-SIZE",
                    standard_id="WCAG_22",
                    clause="WCAG 2.2 SC 2.5.8 Target Size (Minimum)",
                    severity="error",
                    element_id=box.id,
                    message=(
                        f"Interactive target '{box.id}' (role='{box.role}') measures "
                        f"{box.width:.1f}x{box.height:.1f}px, below the 24x24px WCAG 2.2 minimum."
                    ),
                    remediation=f"Increase '{box.id}' width and height (or padding/min-width/min-height) to at least 24x24 CSS px.",
                    details={"width": box.width, "height": box.height, "min_required_px": 24},
                )
            )

        # WCAG 2.2 SC 1.4.3 Contrast (Minimum)
        if box.fg and box.bg:
            try:
                c_res = compute_wcag_contrast(
                    box.fg,
                    box.bg,
                    font_size_px=box.font_size,
                    bold=box.bold,
                )
                contrast_results[box.id] = c_res
                if not c_res.passes_aa:
                    contrast_failures += 1
                    findings.append(
                        LayoutFinding(
                            code="WCAG-1.4.3-CONTRAST",
                            standard_id="WCAG_22",
                            clause="WCAG 2.2 SC 1.4.3 Contrast (Minimum)",
                            severity="error",
                            element_id=box.id,
                            message=(
                                f"Element '{box.id}' foreground {c_res.fg_hex} on background {c_res.bg_hex} "
                                f"has contrast ratio {c_res.contrast_ratio:.2f}:1 "
                                f"(requires >= {c_res.required_aa_ratio:.1f}:1 for WCAG 2.2 AA)."
                            ),
                            remediation=(
                                f"Change foreground color of '{box.id}' to {c_res.suggested_fg_hex} "
                                f"to achieve {c_res.suggested_aa_ratio:.2f}:1 contrast."
                            ),
                            details=c_res.model_dump(mode="json"),
                        )
                    )
            except ValueError as exc:
                findings.append(
                    LayoutFinding(
                        code="CSS-INVALID-COLOR",
                        standard_id="CSS_BOX_GRID",
                        clause="W3C CSS Color Module Level 4",
                        severity="warning",
                        element_id=box.id,
                        message=f"Could not parse color on '{box.id}': {exc}",
                    )
                )

    # 2. Pairwise bounding-box collision detection
    n = len(norm_boxes)
    for i in range(n):
        a = norm_boxes[i]
        if a.allow_overlap or a.width <= 0 or a.height <= 0:
            continue
        for j in range(i + 1, n):
            b = norm_boxes[j]
            if b.allow_overlap or b.width <= 0 or b.height <= 0:
                continue
            # Skip parent-child container nesting relationships
            if a.id in ancestors.get(b.id, set()) or b.id in ancestors.get(a.id, set()):
                continue
            # If both boxes have explicit parent_ids in an HTML tree, only compare siblings sharing the same parent
            # unless one of them is positioned at root or neither has a parent_id
            if (
                source_type == "html"
                and a.parent_id is not None
                and b.parent_id is not None
                and a.parent_id != b.parent_id
            ):
                continue

            ix1 = max(a.x, b.x)
            iy1 = max(a.y, b.y)
            ix2 = min(a.x2, b.x2)
            iy2 = min(a.y2, b.y2)
            iw = ix2 - ix1
            ih = iy2 - iy1
            if iw > 0.5 and ih > 0.5:
                i_area = round(iw * ih, 2)
                ratio_a = round(i_area / a.area, 4) if a.area > 0 else 0.0
                ratio_b = round(i_area / b.area, 4) if b.area > 0 else 0.0
                col = BoxCollision(
                    box_a_id=a.id,
                    box_b_id=b.id,
                    intersection_rect=(round(ix1, 2), round(iy1, 2), round(iw, 2), round(ih, 2)),
                    intersection_area=i_area,
                    overlap_ratio_a=ratio_a,
                    overlap_ratio_b=ratio_b,
                )
                collisions.append(col)
                findings.append(
                    LayoutFinding(
                        code="CSS-BOX-COLLISION",
                        standard_id="CSS_BOX_GRID",
                        clause="W3C CSS Box Alignment Level 3 / Non-Overlapping Sibling Invariant",
                        severity="error",
                        element_id=f"{a.id}<->{b.id}",
                        message=(
                            f"Bounding-box collision between '{a.id}' and '{b.id}': "
                            f"intersection rect ({ix1:.1f}, {iy1:.1f}, {iw:.1f}x{ih:.1f}) = {i_area:.1f} px²."
                        ),
                        remediation=(
                            f"Reposition '{b.id}' (e.g. x >= {a.x2:.1f} or y >= {a.y2:.1f}) or use CSS Flex/Grid gap "
                            "so sibling bounding boxes do not overlap."
                        ),
                        details=col.model_dump(mode="json"),
                    )
                )

    aria_html_issues = sum(
        1 for f in findings if f.standard_id in ("WAI_ARIA", "HTML_LIVING")
    )
    error_count = sum(1 for f in findings if f.severity == "error")
    warning_count = sum(1 for f in findings if f.severity == "warning")

    return LayoutAuditReport(
        passed=(error_count == 0),
        source_type=source_type,
        viewport_width=viewport_width,
        viewport_height=viewport_height,
        total_boxes=len(norm_boxes),
        collision_count=len(collisions),
        overflow_count=len(overflows),
        contrast_failure_count=contrast_failures,
        target_size_violation_count=target_size_violations,
        aria_html_issue_count=aria_html_issues,
        error_count=error_count,
        warning_count=warning_count,
        boxes=norm_boxes,
        collisions=collisions,
        overflows=overflows,
        contrast_results=contrast_results,
        findings=findings,
    )


# ---------------------------------------------------------------------------
# HTML Living Standard, WAI-ARIA 1.2 & CSS Box Layout Parser + Auditor
# ---------------------------------------------------------------------------

_VOID_HTML_TAGS = {
    "area",
    "base",
    "br",
    "col",
    "embed",
    "hr",
    "img",
    "input",
    "link",
    "meta",
    "param",
    "source",
    "track",
    "wbr",
}

_VALID_WAI_ARIA_ROLES = {
    "alert",
    "alertdialog",
    "application",
    "article",
    "banner",
    "blockquote",
    "button",
    "caption",
    "cell",
    "checkbox",
    "code",
    "columnheader",
    "combobox",
    "command",
    "complementary",
    "composite",
    "contentinfo",
    "definition",
    "deletion",
    "dialog",
    "directory",
    "document",
    "emphasis",
    "feed",
    "figure",
    "form",
    "generic",
    "grid",
    "gridcell",
    "group",
    "heading",
    "img",
    "input",
    "insertion",
    "landmark",
    "link",
    "list",
    "listbox",
    "listitem",
    "log",
    "main",
    "marquee",
    "math",
    "meter",
    "menu",
    "menubar",
    "menuitem",
    "menuitemcheckbox",
    "menuitemradio",
    "navigation",
    "none",
    "note",
    "option",
    "paragraph",
    "presentation",
    "progressbar",
    "radio",
    "radiogroup",
    "range",
    "region",
    "roletype",
    "row",
    "rowgroup",
    "rowheader",
    "scrollbar",
    "search",
    "searchbox",
    "section",
    "sectionhead",
    "select",
    "separator",
    "slider",
    "spinbutton",
    "status",
    "strong",
    "structure",
    "subscript",
    "superscript",
    "switch",
    "tab",
    "table",
    "tablist",
    "tabpanel",
    "term",
    "textbox",
    "time",
    "timer",
    "toolbar",
    "tooltip",
    "tree",
    "treegrid",
    "treeitem",
    "widget",
    "window",
}

_CSS_RULE_RE = re.compile(r"([^{]+)\{([^}]*)\}", re.DOTALL)


def _parse_px_value(val: str | None, default: float | None = None) -> float | None:
    if val is None:
        return default
    s = val.strip().lower()
    if not s or s == "auto":
        return default
    if s.endswith("rem") or s.endswith("em"):
        try:
            num = float(s.rstrip("rem").strip())
            return num * 16.0
        except ValueError:
            return default
    if s.endswith("pt"):
        try:
            num = float(s[:-2].strip())
            return num * (4.0 / 3.0)
        except ValueError:
            return default
    if s.endswith("px"):
        s = s[:-2].strip()
    try:
        return float(s)
    except ValueError:
        return default


def _parse_style_declarations(css_text: str) -> dict[str, str]:
    props: dict[str, str] = {}
    for part in css_text.split(";"):
        if ":" not in part:
            continue
        k, v = part.split(":", 1)
        k_clean = k.strip().lower()
        v_clean = v.strip()
        if k_clean and v_clean:
            props[k_clean] = v_clean
    return props


class _DomNode:
    """Internal lightweight DOM node for HTML & WAI-ARIA structural and box layout analysis."""

    def __init__(
        self,
        tag: str,
        attrs: dict[str, str],
        parent: _DomNode | None,
        order_index: int,
    ) -> None:
        self.tag = tag.lower()
        self.attrs = attrs
        self.parent = parent
        self.order_index = order_index
        self.children: list[_DomNode] = []
        self.text_parts: list[str] = []
        self.computed_style: dict[str, str] = {}

    @property
    def element_id(self) -> str:
        raw_id = self.attrs.get("id")
        if raw_id:
            return raw_id
        return f"{self.tag}_{self.order_index}"

    @property
    def classes(self) -> list[str]:
        cls_str = self.attrs.get("class", "")
        return [c.strip() for c in cls_str.split() if c.strip()]

    def full_text(self) -> str:
        own = " ".join(t.strip() for t in self.text_parts if t.strip())
        child_texts = [c.full_text() for c in self.children]
        combined = " ".join(p for p in [own, *child_texts] if p)
        return " ".join(combined.split())


class _HtmlDomBuilder(HTMLParser):
    """Build a `_DomNode` tree and collect `<style>` blocks using Python's stdlib `HTMLParser`."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.root = _DomNode("document", {}, None, 0)
        self.stack: list[_DomNode] = [self.root]
        self.all_nodes: list[_DomNode] = []
        self.style_blocks: list[str] = []
        self._counter = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self._counter += 1
        attr_dict = {k.lower(): (v if v is not None else "") for k, v in attrs}
        parent = self.stack[-1]
        node = _DomNode(tag, attr_dict, parent, self._counter)
        parent.children.append(node)
        self.all_nodes.append(node)
        if tag.lower() not in _VOID_HTML_TAGS:
            self.stack.append(node)

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self._counter += 1
        attr_dict = {k.lower(): (v if v is not None else "") for k, v in attrs}
        parent = self.stack[-1]
        node = _DomNode(tag, attr_dict, parent, self._counter)
        parent.children.append(node)
        self.all_nodes.append(node)

    def handle_endtag(self, tag: str) -> None:
        t_low = tag.lower()
        if t_low in _VOID_HTML_TAGS:
            return
        for idx in range(len(self.stack) - 1, 0, -1):
            if self.stack[idx].tag == t_low:
                if t_low == "style":
                    self.style_blocks.append("".join(self.stack[idx].text_parts))
                del self.stack[idx:]
                break

    def handle_data(self, data: str) -> None:
        if self.stack:
            self.stack[-1].text_parts.append(data)


def _load_html_text(html_source: str | Path) -> str:
    if isinstance(html_source, Path):
        return html_source.read_text(encoding="utf-8")
    s = str(html_source)
    if "<" not in s and Path(s).is_file():
        return Path(s).read_text(encoding="utf-8")
    return s


def audit_html_accessibility_and_layout(
    html_source: str | Path,
    *,
    viewport_width: int = 1280,
    viewport_height: int = 800,
) -> LayoutAuditReport:
    """Parse HTML & CSS, validate WHATWG HTML + W3C WAI-ARIA 1.2 + WCAG 2.2, and audit 2D box collisions & overflow."""
    html_text = _load_html_text(html_source)
    parser = _HtmlDomBuilder()
    parser.feed(html_text)
    parser.close()

    # 1. Parse <style> CSS rules (selector -> declarations)
    stylesheet_rules: list[tuple[str, dict[str, str]]] = []
    for block in parser.style_blocks:
        clean_block = re.sub(r"/\*.*?\*/", "", block, flags=re.DOTALL)
        for m in _CSS_RULE_RE.finditer(clean_block):
            selectors_raw, body_raw = m.group(1), m.group(2)
            decls = _parse_style_declarations(body_raw)
            for sel in selectors_raw.split(","):
                sel_clean = sel.strip()
                if sel_clean:
                    stylesheet_rules.append((sel_clean, decls))

    # Map nodes by id for aria-labelledby and <label for="..."> resolution
    id_counts: dict[str, list[_DomNode]] = {}
    label_for_map: dict[str, str] = {}

    for node in parser.all_nodes:
        raw_id = node.attrs.get("id", "").strip()
        if raw_id:
            id_counts.setdefault(raw_id, []).append(node)
        if node.tag == "label":
            target_for = node.attrs.get("for", "").strip()
            if target_for:
                label_for_map[target_for] = node.full_text()

    # Compute cascaded styles for each node
    for node in parser.all_nodes:
        style: dict[str, str] = {}
        # Inherit text color, background-color, font-size, font-weight from parent
        if node.parent and node.parent.computed_style:
            for inherited_prop in ("color", "background-color", "font-size", "font-weight"):
                if inherited_prop in node.parent.computed_style:
                    style[inherited_prop] = node.parent.computed_style[inherited_prop]

        # Apply tag, .class, and #id rules from <style>
        for sel, decls in stylesheet_rules:
            if sel == node.tag:
                style.update(decls)
            elif sel.startswith(".") and sel[1:] in node.classes:
                style.update(decls)
            elif sel.startswith("#") and sel[1:] == node.attrs.get("id"):
                style.update(decls)

        # Apply inline style="..."
        inline_css = node.attrs.get("style", "")
        if inline_css:
            style.update(_parse_style_declarations(inline_css))

        if "background" in style and "background-color" not in style:
            bg_token = style["background"].split()[0]
            style["background-color"] = bg_token

        node.computed_style = style

    findings: list[LayoutFinding] = []

    # 2. WHATWG HTML Living Standard: Duplicate IDs
    for dup_id, nodes_with_id in id_counts.items():
        if len(nodes_with_id) > 1:
            findings.append(
                LayoutFinding(
                    code="HTML-DUPLICATE-ID",
                    standard_id="HTML_LIVING",
                    clause="WHATWG HTML Living Standard §3.2.6 Global Attributes (id)",
                    severity="error",
                    element_id=dup_id,
                    message=f"Duplicate id='{dup_id}' appears {len(nodes_with_id)} times in the document.",
                    remediation=f"Assign globally unique id attributes to each element currently sharing id='{dup_id}'.",
                    details={"id": dup_id, "occurrences": len(nodes_with_id)},
                )
            )

    # 3. Walk nodes for WAI-ARIA 1.2 & WHATWG Interactive Nesting / Heading Hierarchy rules
    last_heading_level = 0
    non_visual_tags = {"head", "title", "meta", "link", "script", "style", "noscript", "template"}

    def _has_NonVisualAncestor(n: _DomNode) -> bool:
        curr: _DomNode | None = n
        while curr is not None:
            if curr.tag in non_visual_tags:
                return True
            if curr.computed_style.get("display", "").lower() == "none":
                return True
            curr = curr.parent
        return False

    def _resolve_accessible_name(n: _DomNode) -> str:
        aria_labelledby = n.attrs.get("aria-labelledby", "").strip()
        if aria_labelledby:
            parts: list[str] = []
            for ref_id in aria_labelledby.split():
                for target_node in id_counts.get(ref_id, []):
                    txt = target_node.full_text()
                    if txt:
                        parts.append(txt)
            if parts:
                return " ".join(parts)

        aria_label = n.attrs.get("aria-label", "").strip()
        if aria_label:
            return aria_label

        raw_id = n.attrs.get("id", "").strip()
        if raw_id and raw_id in label_for_map and label_for_map[raw_id]:
            return label_for_map[raw_id]

        # Check wrapping <label>
        anc = n.parent
        while anc is not None:
            if anc.tag == "label":
                lbl_txt = anc.full_text()
                if lbl_txt:
                    return lbl_txt
            anc = anc.parent

        if n.tag == "img":
            return n.attrs.get("alt", "").strip()

        if n.tag == "input":
            inp_type = n.attrs.get("type", "text").lower()
            if inp_type in ("submit", "button", "reset"):
                val = n.attrs.get("value", "").strip()
                if val:
                    return val

        # Check descendant <img alt="...">
        for child in n.children:
            if child.tag == "img" and child.attrs.get("alt", "").strip():
                return child.attrs["alt"].strip()

        txt_content = n.full_text()
        if txt_content:
            return txt_content

        return n.attrs.get("title", "").strip()

    for node in parser.all_nodes:
        if _has_NonVisualAncestor(node):
            continue

        # Validate explicit ARIA role
        explicit_role = node.attrs.get("role", "").strip().lower()
        if explicit_role and explicit_role not in _VALID_WAI_ARIA_ROLES:
            findings.append(
                LayoutFinding(
                    code="ARIA-INVALID-ROLE",
                    standard_id="WAI_ARIA",
                    clause="W3C WAI-ARIA 1.2 §5.4 Definition of Roles",
                    severity="error",
                    element_id=node.element_id,
                    message=f"Element '<{node.tag}>' (#{node.element_id}) specifies unknown ARIA role='{explicit_role}'.",
                    remediation="Use a valid W3C WAI-ARIA 1.2 role (e.g. 'button', 'navigation', 'main', 'dialog', 'region').",
                    details={"role": explicit_role},
                )
            )

        # WHATWG Interactive element nesting check
        if node.tag in _INTERACTIVE_TAGS or explicit_role in ("button", "link"):
            anc = node.parent
            while anc is not None and anc.tag != "document":
                anc_role = anc.attrs.get("role", "").strip().lower()
                if anc.tag in _INTERACTIVE_TAGS or anc_role in ("button", "link"):
                    findings.append(
                        LayoutFinding(
                            code="HTML-NESTED-INTERACTIVE",
                            standard_id="HTML_LIVING",
                            clause="WHATWG HTML Living Standard §3.2.5.2.7 Interactive Content",
                            severity="error",
                            element_id=node.element_id,
                            message=(
                                f"Interactive element '<{node.tag}>' (#{node.element_id}) is illegally nested inside "
                                f"interactive ancestor '<{anc.tag}>' (#{anc.element_id})."
                            ),
                            remediation="Unnest interactive controls so buttons, links, and form inputs are siblings rather than descendants.",
                            details={"child_tag": node.tag, "ancestor_tag": anc.tag, "ancestor_id": anc.element_id},
                        )
                    )
                    break
                anc = anc.parent

        # WAI-ARIA 1.2: <img> alt attribute check
        if node.tag == "img":
            is_decorative = (
                explicit_role in ("presentation", "none")
                or node.attrs.get("aria-hidden", "").strip().lower() == "true"
            )
            if not is_decorative and "alt" not in node.attrs:
                findings.append(
                    LayoutFinding(
                        code="ARIA-IMG-MISSING-ALT",
                        standard_id="WAI_ARIA",
                        clause="W3C WCAG 2.2 SC 1.1.1 / WAI-ARIA 1.2 Accessible Name",
                        severity="error",
                        element_id=node.element_id,
                        message=f"Image '<img id=\"{node.element_id}\">' is missing a required 'alt' attribute.",
                        remediation="Add a descriptive alt='...' attribute (or alt='' / role='presentation' if purely decorative).",
                        details={"src": node.attrs.get("src", "")},
                    )
                )

        # WAI-ARIA 1.2: Form controls (<input>, <select>, <textarea>) accessible label check
        if node.tag in ("input", "select", "textarea"):
            inp_type = node.attrs.get("type", "text").strip().lower()
            if inp_type != "hidden":
                acc_name = _resolve_accessible_name(node)
                if not acc_name:
                    findings.append(
                        LayoutFinding(
                            code="ARIA-FORM-UNLABELED",
                            standard_id="WAI_ARIA",
                            clause="W3C WAI-ARIA 1.2 / WCAG 2.2 SC 1.3.1 & 4.1.2 Name, Role, Value",
                            severity="error",
                            element_id=node.element_id,
                            message=f"Form control '<{node.tag}>' (#{node.element_id}) has no associated <label>, aria-label, or aria-labelledby.",
                            remediation=f"Associate a <label for=\"{node.element_id}\"> or add aria-label=\"...\" to '<{node.tag}>'.",
                            details={"tag": node.tag, "type": inp_type},
                        )
                    )

        # WAI-ARIA 1.2: Interactive <button> and <a> accessible name check
        if node.tag in ("button", "a") or explicit_role in ("button", "link"):
            acc_name = _resolve_accessible_name(node)
            if not acc_name:
                findings.append(
                    LayoutFinding(
                        code="ARIA-CONTROL-NO-NAME",
                        standard_id="WAI_ARIA",
                        clause="W3C WAI-ARIA 1.2 / WCAG 2.2 SC 4.1.2 Name, Role, Value",
                        severity="error",
                        element_id=node.element_id,
                        message=f"Interactive control '<{node.tag}>' (#{node.element_id}) has no accessible name or text content.",
                        remediation=f"Provide visible text content or an aria-label attribute on '<{node.tag} id=\"{node.element_id}\">'.",
                        details={"tag": node.tag, "role": explicit_role or node.tag},
                    )
                )

        # WAI-ARIA 1.2 / WCAG 2.2: Heading hierarchy (<h1>..<h6>)
        if node.tag in ("h1", "h2", "h3", "h4", "h5", "h6"):
            level = int(node.tag[1])
            if last_heading_level > 0 and level > last_heading_level + 1:
                findings.append(
                    LayoutFinding(
                        code="ARIA-HEADING-SKIP",
                        standard_id="WAI_ARIA",
                        clause="W3C WAI-ARIA 1.2 / WCAG 2.2 SC 1.3.1 Heading Hierarchy",
                        severity="warning",
                        element_id=node.element_id,
                        message=(
                            f"Skipped heading level: '<{node.tag}>' (#{node.element_id}) follows '<h{last_heading_level}>' "
                            f"without an intermediate '<h{last_heading_level + 1}>'."
                        ),
                        remediation=f"Use '<h{last_heading_level + 1}>' instead of '<{node.tag}>' to preserve sequential heading hierarchy.",
                        details={"previous_level": last_heading_level, "current_level": level},
                    )
                )
            last_heading_level = level

    # 4. Compute 2D layout boxes for visual/styled HTML elements
    layout_boxes: list[BoxSpec] = []
    visual_container_tags = {
        "div",
        "section",
        "main",
        "header",
        "footer",
        "nav",
        "aside",
        "article",
        "form",
        "p",
        "h1",
        "h2",
        "h3",
        "h4",
        "h5",
        "h6",
        "button",
        "a",
        "input",
        "select",
        "textarea",
        "img",
        "span",
        "label",
        "ul",
        "li",
    }

    def _layout_subtree(
        node: _DomNode,
        origin_x: float,
        origin_y: float,
        avail_w: float,
        parent_box_id: str | None,
        parent_bg: str,
        parent_fg: str,
    ) -> float:
        """Recursively compute bounding boxes for DOM nodes, returning consumed vertical height."""
        if node.tag in non_visual_tags:
            return 0.0
        st = node.computed_style
        if st.get("display", "").lower() == "none":
            return 0.0

        is_root_wrapper = node.tag in ("document", "html", "body")
        bg_color = st.get("background-color") or parent_bg
        fg_color = st.get("color") or parent_fg

        if is_root_wrapper:
            cursor_y = origin_y
            for child in node.children:
                consumed = _layout_subtree(child, origin_x, cursor_y, avail_w, parent_box_id, bg_color, fg_color)
                cursor_y += consumed
            return cursor_y - origin_y

        if node.tag not in visual_container_tags and not node.attrs.get("id") and not st:
            cursor_y = origin_y
            for child in node.children:
                consumed = _layout_subtree(child, origin_x, cursor_y, avail_w, parent_box_id, bg_color, fg_color)
                cursor_y += consumed
            return cursor_y - origin_y

        font_size = _parse_px_value(st.get("font-size"), None)
        if font_size is None:
            heading_sizes = {"h1": 32.0, "h2": 24.0, "h3": 20.0, "h4": 18.0, "h5": 16.0, "h6": 14.0}
            font_size = heading_sizes.get(node.tag, 16.0)

        fw = st.get("font-weight", "").strip().lower()
        is_bold = fw in ("bold", "bolder", "700", "800", "900") or node.tag in ("h1", "h2", "h3", "h4", "h5", "h6", "strong", "b")

        pad = _parse_px_value(st.get("padding"), 0.0) or 0.0
        explicit_x = _parse_px_value(st.get("left", st.get("x")), None)
        explicit_y = _parse_px_value(st.get("top", st.get("y")), None)
        pos_mode = st.get("position", "static").strip().lower()

        if explicit_x is not None:
            box_x = explicit_x if pos_mode in ("fixed", "absolute") and parent_box_id is None else origin_x + explicit_x
            if pos_mode in ("absolute", "fixed"):
                box_x = explicit_x
        else:
            box_x = origin_x

        if explicit_y is not None:
            box_y = explicit_y if pos_mode in ("fixed", "absolute") else origin_y + explicit_y
        else:
            box_y = origin_y

        own_text = " ".join(t.strip() for t in node.text_parts if t.strip())
        full_txt = node.full_text()

        # Default intrinsic width & height by element category
        if node.tag in ("button", "a", "input", "select", "textarea"):
            default_w = max(80.0, len(full_txt or "control") * (font_size * 0.6) + 24.0)
            default_h = max(32.0, font_size + 16.0)
        elif node.tag == "img":
            default_w = _parse_px_value(node.attrs.get("width"), 120.0) or 120.0
            default_h = _parse_px_value(node.attrs.get("height"), 80.0) or 80.0
        elif node.tag in ("span", "label"):
            default_w = max(48.0, len(full_txt or "text") * (font_size * 0.6) + 8.0)
            default_h = max(24.0, font_size + 8.0)
        else:
            default_w = min(avail_w, max(160.0, len(own_text) * (font_size * 0.6) + 32.0)) if own_text else avail_w
            default_h = max(36.0, font_size + 20.0 + pad * 2)

        box_w = _parse_px_value(st.get("width"), _parse_px_value(node.attrs.get("width"), default_w)) or default_w
        box_h = _parse_px_value(st.get("height"), _parse_px_value(node.attrs.get("height"), default_h)) or default_h

        role = node.attrs.get("role", "").strip().lower()
        if not role:
            implicit_roles = {
                "button": "button",
                "a": "link",
                "input": "input",
                "select": "combobox",
                "textarea": "textbox",
                "img": "img",
                "nav": "navigation",
                "main": "main",
                "header": "banner",
                "footer": "contentinfo",
                "aside": "complementary",
                "form": "form",
                "h1": "heading",
                "h2": "heading",
                "h3": "heading",
                "h4": "heading",
                "h5": "heading",
                "h6": "heading",
            }
            role = implicit_roles.get(node.tag, "generic")

        # Record a BoxSpec for this element
        has_styled_colors = ("color" in st) or ("background-color" in st) or bool(own_text) or (node.tag in _INTERACTIVE_TAGS)
        box_spec = BoxSpec(
            id=node.element_id,
            role=role,
            tag=node.tag,
            x=round(box_x, 2),
            y=round(box_y, 2),
            width=round(box_w, 2),
            height=round(box_h, 2),
            fg=fg_color if has_styled_colors else None,
            bg=bg_color if has_styled_colors else None,
            font_size=font_size,
            bold=is_bold,
            text=(own_text or full_txt)[:80],
            allow_overlap=False,
            interactive=(node.tag in _INTERACTIVE_TAGS or role in _INTERACTIVE_ROLES),
            parent_id=parent_box_id,
        )
        layout_boxes.append(box_spec)

        # Layout children inside this element
        child_cursor_y = box_y + pad + (font_size + 8.0 if own_text and node.children else 0.0)
        for child in node.children:
            consumed = _layout_subtree(
                child,
                box_x + pad,
                child_cursor_y,
                max(64.0, box_w - pad * 2),
                box_spec.id,
                bg_color,
                fg_color,
            )
            child_cursor_y += consumed

        # If container did not specify an explicit height, expand height to wrap flow children
        if "height" not in st and "height" not in node.attrs and node.children:
            computed_children_h = (child_cursor_y - box_y) + pad
            if computed_children_h > box_spec.height:
                box_spec.height = round(computed_children_h, 2)

        if pos_mode in ("absolute", "fixed") or explicit_y is not None:
            return 0.0
        return box_spec.height + 8.0

    _layout_subtree(
        parser.root,
        origin_x=0.0,
        origin_y=0.0,
        avail_w=float(viewport_width),
        parent_box_id=None,
        parent_bg="#FFFFFF",
        parent_fg="#111827",
    )

    return audit_layout_boxes(
        layout_boxes,
        viewport_width=viewport_width,
        viewport_height=viewport_height,
        extra_findings=findings,
        source_type="html",
    )


# ---------------------------------------------------------------------------
# ECMA-48 / ANSI X3.64 Terminal UI (TUI) Screen Grid & Box-Drawing Auditor
# ---------------------------------------------------------------------------

_ANSI_16_PALETTE: dict[int, str] = {
    30: "#18181B",
    31: "#EF4444",
    32: "#22C55E",
    33: "#EAB308",
    34: "#3B82F6",
    35: "#A855F7",
    36: "#06B6D4",
    37: "#E4E4E7",
    90: "#71717A",
    91: "#F87171",
    92: "#4ADE80",
    93: "#FACC15",
    94: "#60A5FA",
    95: "#C084FC",
    96: "#22D3EE",
    97: "#FFFFFF",
}

_ANSI_BG_16_PALETTE: dict[int, str] = {code + 10: hex_val for code, hex_val in _ANSI_16_PALETTE.items()}

# Box-drawing character connection masks: subset of {"U", "D", "L", "R"}
_BOX_DRAWING_CONNECTIONS: dict[str, set[str]] = {
    "─": {"L", "R"},
    "━": {"L", "R"},
    "═": {"L", "R"},
    "╌": {"L", "R"},
    "╍": {"L", "R"},
    "│": {"U", "D"},
    "┃": {"U", "D"},
    "║": {"U", "D"},
    "╎": {"U", "D"},
    "╏": {"U", "D"},
    "┌": {"D", "R"},
    "┍": {"D", "R"},
    "┎": {"D", "R"},
    "┏": {"D", "R"},
    "╭": {"D", "R"},
    "╔": {"D", "R"},
    "╒": {"D", "R"},
    "╓": {"D", "R"},
    "┐": {"D", "L"},
    "┑": {"D", "L"},
    "┒": {"D", "L"},
    "┓": {"D", "L"},
    "╮": {"D", "L"},
    "╗": {"D", "L"},
    "╕": {"D", "L"},
    "╖": {"D", "L"},
    "└": {"U", "R"},
    "┕": {"U", "R"},
    "┖": {"U", "R"},
    "┗": {"U", "R"},
    "╰": {"U", "R"},
    "╚": {"U", "R"},
    "╘": {"U", "R"},
    "╙": {"U", "R"},
    "┘": {"U", "L"},
    "┙": {"U", "L"},
    "┚": {"U", "L"},
    "┛": {"U", "L"},
    "╯": {"U", "L"},
    "╝": {"U", "L"},
    "╛": {"U", "L"},
    "╜": {"U", "L"},
    "├": {"U", "D", "R"},
    "┝": {"U", "D", "R"},
    "┠": {"U", "D", "R"},
    "┣": {"U", "D", "R"},
    "╠": {"U", "D", "R"},
    "╞": {"U", "D", "R"},
    "╟": {"U", "D", "R"},
    "┤": {"U", "D", "L"},
    "┥": {"U", "D", "L"},
    "┨": {"U", "D", "L"},
    "┫": {"U", "D", "L"},
    "╣": {"U", "D", "L"},
    "╡": {"U", "D", "L"},
    "╢": {"U", "D", "L"},
    "┬": {"D", "L", "R"},
    "┳": {"D", "L", "R"},
    "╦": {"D", "L", "R"},
    "╤": {"D", "L", "R"},
    "╥": {"D", "L", "R"},
    "┴": {"U", "L", "R"},
    "┻": {"U", "L", "R"},
    "╩": {"U", "L", "R"},
    "╧": {"U", "L", "R"},
    "╨": {"U", "L", "R"},
    "┼": {"U", "D", "L", "R"},
    "╋": {"U", "D", "L", "R"},
    "╬": {"U", "D", "L", "R"},
    "╪": {"U", "D", "L", "R"},
    "╫": {"U", "D", "L", "R"},
}

_BOX_CORNERS_AND_JUNCTIONS = {
    ch for ch, dirs in _BOX_DRAWING_CONNECTIONS.items() if dirs not in ({"L", "R"}, {"U", "D"})
}

_CSI_OR_OSC_RE = re.compile(r"\x1b\[([0-9;:]*)([A-Za-z])|\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)")


def _xterm_256_to_hex(index: int) -> str:
    idx = max(0, min(255, index))
    if idx < 8:
        return _ANSI_16_PALETTE[30 + idx]
    if idx < 16:
        return _ANSI_16_PALETTE[90 + (idx - 8)]
    if idx < 232:
        cube_idx = idx - 16
        r_i = cube_idx // 36
        g_i = (cube_idx % 36) // 6
        b_i = cube_idx % 6
        levels = (0, 95, 135, 175, 215, 255)
        return rgb_to_hex((levels[r_i], levels[g_i], levels[b_i]))
    gray = 8 + (idx - 232) * 10
    return rgb_to_hex((gray, gray, gray))


def char_display_width(ch: str) -> int:
    """Compute terminal column width (0, 1, or 2) per Unicode UAX #11 East Asian Width & Emoji rules."""
    if not ch or ch in ("\r", "\n"):
        return 0
    cp = ord(ch)
    if cp < 32 or cp == 0x7F:
        return 0
    if unicodedata.combining(ch) or unicodedata.category(ch) in ("Mn", "Me", "Cf"):
        return 0
    eaw = unicodedata.east_asian_width(ch)
    if eaw in ("W", "F"):
        return 2
    if (0x1F300 <= cp <= 0x1FAFF) or (0x2600 <= cp <= 0x27BF):
        return 2
    return 1


class TuiCell(BaseModel):
    """Single rendered character cell in an ECMA-48 terminal display grid."""

    model_config = ConfigDict(extra="forbid")

    col: int = Field(..., description="0-based terminal column index")
    row: int = Field(..., description="0-based terminal row index")
    char: str = Field(..., description="Unicode character occupying this cell")
    width: int = Field(default=1, description="Display cell width (1 for ASCII/Box, 2 for wide CJK/Emoji)")
    fg: str = Field(..., description="Resolved foreground hex color (#RRGGBB)")
    bg: str = Field(..., description="Resolved background hex color (#RRGGBB)")
    bold: bool = Field(default=False, description="SGR bold attribute active")
    contrast_ratio: float = Field(..., description="WCAG 2.2 contrast ratio between fg and bg")
    low_contrast: bool = Field(default=False, description="True if visible character violates WCAG contrast")
    overflow: bool = Field(default=False, description="True if cell extends past terminal cols or rows")


class TuiLineMetric(BaseModel):
    """Per-row metrics for a terminal screen line."""

    model_config = ConfigDict(extra="forbid")

    row: int
    display_width: int
    char_count: int
    wide_char_count: int
    overflow_cols: int


class TuiAuditReport(BaseModel):
    """ECMA-48 / ANSI X3.64 Terminal Display & Box-Drawing Audit Report."""

    model_config = ConfigDict(extra="forbid")

    passed: bool
    cols: int
    rows: int
    rendered_rows: int
    max_line_width: int
    overflow_line_count: int
    row_overflow_count: int
    wide_char_count: int
    broken_box_corner_count: int
    low_contrast_cell_count: int
    error_count: int
    warning_count: int
    line_metrics: list[TuiLineMetric] = Field(default_factory=list)
    broken_box_cells: list[dict[str, Any]] = Field(default_factory=list)
    low_contrast_cells: list[dict[str, Any]] = Field(default_factory=list)
    cells: list[TuiCell] = Field(default_factory=list)
    findings: list[LayoutFinding] = Field(default_factory=list)


def _load_ansi_text(ansi_text: str | Path) -> str:
    if isinstance(ansi_text, Path):
        return ansi_text.read_text(encoding="utf-8")
    s = str(ansi_text)
    if "\n" not in s and "\x1b" not in s and Path(s).is_file():
        return Path(s).read_text(encoding="utf-8")
    return s


def audit_tui_ansi_screen(
    ansi_text: str | Path,
    *,
    cols: int = 80,
    rows: int = 24,
    default_fg: str = "#E4E4E7",
    default_bg: str = "#09090B",
) -> TuiAuditReport:
    """Parse an ECMA-48 ANSI terminal screen, compute exact CJK/emoji cell coordinates, and audit overflow, contrast & box-drawing continuity."""
    raw_text = _load_ansi_text(ansi_text)
    lines = raw_text.splitlines()

    curr_fg = rgb_to_hex(parse_css_color(default_fg))
    curr_bg = rgb_to_hex(parse_css_color(default_bg))
    base_fg = curr_fg
    base_bg = curr_bg
    curr_bold = False
    reverse_video = False

    cells: list[TuiCell] = []
    grid_map: dict[tuple[int, int], TuiCell] = {}
    line_metrics: list[TuiLineMetric] = []
    findings: list[LayoutFinding] = []
    low_contrast_cells: list[dict[str, Any]] = []
    broken_box_cells: list[dict[str, Any]] = []

    contrast_cache: dict[tuple[str, str], float] = {}
    total_wide_chars = 0
    overflow_lines = 0
    max_width_seen = 0

    def _apply_sgr(params_str: str) -> None:
        nonlocal curr_fg, curr_bg, curr_bold, reverse_video
        if not params_str:
            tokens = [0]
        else:
            tokens = [int(p) if p.isdigit() else 0 for p in params_str.replace(":", ";").split(";")]
        idx = 0
        while idx < len(tokens):
            code = tokens[idx]
            if code == 0:
                curr_fg = base_fg
                curr_bg = base_bg
                curr_bold = False
                reverse_video = False
            elif code == 1:
                curr_bold = True
            elif code == 2:
                curr_bold = False
            elif code == 7:
                reverse_video = True
            elif code == 22:
                curr_bold = False
            elif code == 27:
                reverse_video = False
            elif code == 39:
                curr_fg = base_fg
            elif code == 49:
                curr_bg = base_bg
            elif code in _ANSI_16_PALETTE:
                curr_fg = _ANSI_16_PALETTE[code]
            elif code in _ANSI_BG_16_PALETTE:
                curr_bg = _ANSI_BG_16_PALETTE[code]
            elif code in (38, 48) and idx + 1 < len(tokens):
                mode = tokens[idx + 1]
                if mode == 5 and idx + 2 < len(tokens):
                    hex_c = _xterm_256_to_hex(tokens[idx + 2])
                    if code == 38:
                        curr_fg = hex_c
                    else:
                        curr_bg = hex_c
                    idx += 2
                elif mode == 2 and idx + 4 < len(tokens):
                    r = max(0, min(255, tokens[idx + 2]))
                    g = max(0, min(255, tokens[idx + 3]))
                    b = max(0, min(255, tokens[idx + 4]))
                    hex_c = rgb_to_hex((r, g, b))
                    if code == 38:
                        curr_fg = hex_c
                    else:
                        curr_bg = hex_c
                    idx += 4
            idx += 1

    for row_idx, line in enumerate(lines):
        col_idx = 0
        line_chars = 0
        line_wide = 0
        pos = 0
        for m in _CSI_OR_OSC_RE.finditer(line):
            segment = line[pos : m.start()]
            for ch in segment:
                if ch == "\t":
                    spaces = 8 - (col_idx % 8)
                    col_idx += spaces
                    continue
                w = char_display_width(ch)
                if w == 0:
                    continue
                if w == 2:
                    line_wide += 1
                    total_wide_chars += 1
                line_chars += 1

                eff_fg = curr_bg if reverse_video else curr_fg
                eff_bg = curr_fg if reverse_video else curr_bg
                pair = (eff_fg, eff_bg)
                if pair not in contrast_cache:
                    fg_l = relative_luminance(parse_css_color(eff_fg))
                    bg_l = relative_luminance(parse_css_color(eff_bg))
                    contrast_cache[pair] = round(contrast_ratio_from_luminance(fg_l, bg_l), 2)
                c_ratio = contrast_cache[pair]

                is_visible_glyph = not ch.isspace()
                req_ratio = 3.0 if (curr_bold or ch in _BOX_DRAWING_CONNECTIONS) else 4.5
                is_low_contrast = is_visible_glyph and (c_ratio < req_ratio)
                is_overflow = (col_idx + w > cols) or (row_idx >= rows)

                cell = TuiCell(
                    col=col_idx,
                    row=row_idx,
                    char=ch,
                    width=w,
                    fg=eff_fg,
                    bg=eff_bg,
                    bold=curr_bold,
                    contrast_ratio=c_ratio,
                    low_contrast=is_low_contrast,
                    overflow=is_overflow,
                )
                cells.append(cell)
                grid_map[(col_idx, row_idx)] = cell
                if is_low_contrast:
                    low_contrast_cells.append(
                        {
                            "col": col_idx,
                            "row": row_idx,
                            "char": ch,
                            "fg": eff_fg,
                            "bg": eff_bg,
                            "contrast_ratio": c_ratio,
                            "required_ratio": req_ratio,
                        }
                    )
                col_idx += w

            params_str, final_cmd = m.group(1), m.group(2)
            if final_cmd == "m":
                _apply_sgr(params_str or "")
            pos = m.end()

        # Process remaining trailing segment after last escape sequence
        tail = line[pos:]
        for ch in tail:
            if ch == "\t":
                spaces = 8 - (col_idx % 8)
                col_idx += spaces
                continue
            w = char_display_width(ch)
            if w == 0:
                continue
            if w == 2:
                line_wide += 1
                total_wide_chars += 1
            line_chars += 1

            eff_fg = curr_bg if reverse_video else curr_fg
            eff_bg = curr_fg if reverse_video else curr_bg
            pair = (eff_fg, eff_bg)
            if pair not in contrast_cache:
                fg_l = relative_luminance(parse_css_color(eff_fg))
                bg_l = relative_luminance(parse_css_color(eff_bg))
                contrast_cache[pair] = round(contrast_ratio_from_luminance(fg_l, bg_l), 2)
            c_ratio = contrast_cache[pair]

            is_visible_glyph = not ch.isspace()
            req_ratio = 3.0 if (curr_bold or ch in _BOX_DRAWING_CONNECTIONS) else 4.5
            is_low_contrast = is_visible_glyph and (c_ratio < req_ratio)
            is_overflow = (col_idx + w > cols) or (row_idx >= rows)

            cell = TuiCell(
                col=col_idx,
                row=row_idx,
                char=ch,
                width=w,
                fg=eff_fg,
                bg=eff_bg,
                bold=curr_bold,
                contrast_ratio=c_ratio,
                low_contrast=is_low_contrast,
                overflow=is_overflow,
            )
            cells.append(cell)
            grid_map[(col_idx, row_idx)] = cell
            if is_low_contrast:
                low_contrast_cells.append(
                    {
                        "col": col_idx,
                        "row": row_idx,
                        "char": ch,
                        "fg": eff_fg,
                        "bg": eff_bg,
                        "contrast_ratio": c_ratio,
                        "required_ratio": req_ratio,
                    }
                )
            col_idx += w

        ov_cols = max(0, col_idx - cols)
        max_width_seen = max(max_width_seen, col_idx)
        line_metrics.append(
            TuiLineMetric(
                row=row_idx,
                display_width=col_idx,
                char_count=line_chars,
                wide_char_count=line_wide,
                overflow_cols=ov_cols,
            )
        )
        if ov_cols > 0:
            overflow_lines += 1
            findings.append(
                LayoutFinding(
                    code="TUI-LINE-OVERFLOW",
                    standard_id="ECMA_48_TUI",
                    clause="ECMA-48 / Unicode UAX #11 Display Column Width",
                    severity="error",
                    element_id=f"row_{row_idx}",
                    message=(
                        f"Terminal row {row_idx} reaches display width {col_idx} columns "
                        f"(exceeds {cols}-column viewport by {ov_cols} columns; wide chars={line_wide})."
                    ),
                    remediation=f"Truncate or wrap row {row_idx} accounting for 2-column CJK/emoji widths so display_width <= {cols}.",
                    details={"row": row_idx, "display_width": col_idx, "cols": cols, "overflow_cols": ov_cols},
                )
            )

    # Check total rows overflow
    rendered_rows = len(lines)
    row_overflow = max(0, rendered_rows - rows)
    if row_overflow > 0:
        findings.append(
            LayoutFinding(
                code="TUI-ROW-OVERFLOW",
                standard_id="ECMA_48_TUI",
                clause="ECMA-48 Terminal Viewport Height",
                severity="error",
                element_id="screen_rows",
                message=f"Terminal output renders {rendered_rows} rows, exceeding {rows}-row viewport by {row_overflow} rows.",
                remediation=f"Constrain TUI frame height to at most {rows} lines.",
                details={"rendered_rows": rendered_rows, "rows": rows, "row_overflow": row_overflow},
            )
        )

    # Report low-contrast cell groups
    if low_contrast_cells:
        first_lc = low_contrast_cells[0]
        findings.append(
            LayoutFinding(
                code="TUI-CELL-CONTRAST",
                standard_id="WCAG_22",
                clause="WCAG 2.2 SC 1.4.3 / ECMA-48 SGR Readability",
                severity="error",
                element_id=f"cell_{first_lc['col']}_{first_lc['row']}",
                message=(
                    f"{len(low_contrast_cells)} terminal cells violate WCAG 2.2 contrast "
                    f"(e.g. char '{first_lc['char']}' at ({first_lc['col']}, {first_lc['row']}) "
                    f"fg={first_lc['fg']} on bg={first_lc['bg']} has ratio {first_lc['contrast_ratio']}:1)."
                ),
                remediation="Select SGR foreground and background color codes with contrast ratio >= 4.5:1.",
                details={"count": len(low_contrast_cells), "sample": low_contrast_cells[:10]},
            )
        )

    # Verify Unicode Box-Drawing corner and junction continuity
    opposite_dir = {"U": "D", "D": "U", "L": "R", "R": "L"}
    dir_offsets = {"U": (0, -1), "D": (0, 1), "L": (-1, 0), "R": (1, 0)}

    for cell in cells:
        if cell.char not in _BOX_CORNERS_AND_JUNCTIONS:
            continue
        req_dirs = _BOX_DRAWING_CONNECTIONS[cell.char]
        missing_dirs: list[str] = []
        for d in sorted(req_dirs):
            dx, dy = dir_offsets[d]
            neighbor = grid_map.get((cell.col + dx, cell.row + dy))
            if neighbor is None or neighbor.char not in _BOX_DRAWING_CONNECTIONS:
                missing_dirs.append(d)
            else:
                neighbor_dirs = _BOX_DRAWING_CONNECTIONS[neighbor.char]
                if opposite_dir[d] not in neighbor_dirs:
                    missing_dirs.append(d)
        if missing_dirs:
            broken_info = {
                "col": cell.col,
                "row": cell.row,
                "char": cell.char,
                "missing_connections": missing_dirs,
            }
            broken_box_cells.append(broken_info)
            findings.append(
                LayoutFinding(
                    code="TUI-BOX-CONTINUITY",
                    standard_id="ECMA_48_TUI",
                    clause="Unicode Box Drawing U+2500..U+257F Grid Continuity",
                    severity="error",
                    element_id=f"cell_{cell.col}_{cell.row}",
                    message=(
                        f"Broken box-drawing corner/junction '{cell.char}' at (col={cell.col}, row={cell.row}): "
                        f"missing connecting box segment(s) in direction(s) {', '.join(missing_dirs)}."
                    ),
                    remediation=(
                        f"Align box border at (col={cell.col}, row={cell.row}) so '{cell.char}' connects "
                        "continuously with adjacent horizontal/vertical border glyphs."
                    ),
                    details=broken_info,
                )
            )

    error_count = sum(1 for f in findings if f.severity == "error")
    warning_count = sum(1 for f in findings if f.severity == "warning")

    return TuiAuditReport(
        passed=(error_count == 0),
        cols=cols,
        rows=rows,
        rendered_rows=rendered_rows,
        max_line_width=max_width_seen,
        overflow_line_count=overflow_lines,
        row_overflow_count=row_overflow,
        wide_char_count=total_wide_chars,
        broken_box_corner_count=len(broken_box_cells),
        low_contrast_cell_count=len(low_contrast_cells),
        error_count=error_count,
        warning_count=warning_count,
        line_metrics=line_metrics,
        broken_box_cells=broken_box_cells,
        low_contrast_cells=low_contrast_cells,
        cells=cells,
        findings=findings,
    )
