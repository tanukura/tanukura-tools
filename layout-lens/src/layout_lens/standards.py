"""Canonical UI Layout, Accessibility & Terminal Display Standards Registry for Layout Lens.

Governing Standards Covered:
1. WCAG_22: W3C Web Content Accessibility Guidelines (WCAG) 2.2 AA & AAA
2. WAI_ARIA: W3C Accessible Rich Internet Applications (WAI-ARIA) 1.2 & HTML-AAM 1.0
3. HTML_LIVING: WHATWG HTML Living Standard
4. CSS_BOX_GRID: W3C CSS Box Alignment Level 3, CSS Grid Layout Level 2 & CSS Flexible Box Layout Level 1
5. ECMA_48_TUI: ECMA-48 (5th Ed.) / ISO/IEC 6429 / ANSI X3.64 & Unicode UAX #11 East Asian Width
"""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field


class LayoutStandardSpec(BaseModel):
    """Canonical specification metadata and verifiable invariants for a UI layout or accessibility standard."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    standard_id: str = Field(..., description="Canonical identifier key in LAYOUT_STANDARDS_REGISTRY")
    name: str = Field(..., description="Official title of the governing specification")
    category: str = Field(..., description="Domain category (Accessibility, Semantics, Layout, Terminal)")
    maintaining_body: str = Field(..., description="Standards organization maintaining the specification")
    standard_ids: tuple[str, ...] = Field(..., description="Official document identifiers / citations")
    spec_url: str = Field(..., description="Canonical specification URL")
    formula_or_grammar: str = Field(..., description="Core mathematical formula or formal grammar rule")
    key_thresholds: dict[str, Any] = Field(default_factory=dict, description="Normative numerical thresholds")
    invariants: tuple[str, ...] = Field(..., description="Automated rules enforced by Layout Lens")

    def to_dict(self) -> dict[str, Any]:
        """Serialize standard specification to a JSON-compatible dictionary."""
        return self.model_dump(mode="json")


class LayoutFinding(BaseModel):
    """A single standards-backed diagnostic finding from an HTML, Box, Contrast, or TUI layout audit."""

    model_config = ConfigDict(extra="forbid")

    code: str = Field(..., description="Machine-readable diagnostic code (e.g. WCAG-1.4.3-CONTRAST)")
    standard_id: str = Field(..., description="Key in LAYOUT_STANDARDS_REGISTRY (e.g. WCAG_22, WAI_ARIA)")
    clause: str = Field(..., description="Normative section or Success Criterion (e.g. WCAG 2.2 SC 1.4.3)")
    severity: Literal["error", "warning", "info"] = Field(..., description="Severity level")
    message: str = Field(..., description="Human- and agent-readable explanation of the finding")
    element_id: str | None = Field(default=None, description="Target DOM/box/TUI element or coordinate identifier")
    remediation: str | None = Field(default=None, description="Actionable fix recommendation")
    details: dict[str, Any] = Field(default_factory=dict, description="Structured metrics (bbox, ratio, coords)")


class ContrastAuditResult(BaseModel):
    """W3C WCAG 2.2 Relative Luminance & Contrast Ratio evaluation with automatic color remediation."""

    model_config = ConfigDict(extra="forbid")

    fg_input: str = Field(..., description="Original foreground color input string")
    bg_input: str = Field(..., description="Original background color input string")
    fg_hex: str = Field(..., description="Normalized 6-digit uppercase hex foreground color (#RRGGBB)")
    bg_hex: str = Field(..., description="Normalized 6-digit uppercase hex background color (#RRGGBB)")
    fg_rgb: tuple[int, int, int] = Field(..., description="8-bit sRGB channels (R, G, B) for foreground")
    bg_rgb: tuple[int, int, int] = Field(..., description="8-bit sRGB channels (R, G, B) for background")
    fg_luminance: float = Field(..., description="W3C relative luminance L in [0.0, 1.0] for foreground")
    bg_luminance: float = Field(..., description="W3C relative luminance L in [0.0, 1.0] for background")
    contrast_ratio: float = Field(..., description="W3C contrast ratio (L1 + 0.05) / (L2 + 0.05) in [1.0, 21.0]")
    font_size_px: float = Field(default=16.0, description="Font size in CSS pixels")
    bold: bool = Field(default=False, description="Whether text is bold (font-weight >= 700)")
    is_large_text: bool = Field(
        ...,
        description="True when font_size_px >= 24.0 (18pt) or (bold and font_size_px >= 18.66 / 14pt)",
    )
    required_aa_ratio: float = Field(..., description="Required WCAG 2.2 Level AA ratio (3.0 large, 4.5 normal)")
    required_aaa_ratio: float = Field(..., description="Required WCAG 2.2 Level AAA ratio (4.5 large, 7.0 normal)")
    aa_normal: bool = Field(..., description="Passes WCAG 2.2 SC 1.4.3 AA for normal text (>= 4.5:1)")
    aa_large: bool = Field(..., description="Passes WCAG 2.2 SC 1.4.3 AA for large text (>= 3.0:1)")
    aaa_normal: bool = Field(..., description="Passes WCAG 2.2 SC 1.4.6 AAA for normal text (>= 7.0:1)")
    aaa_large: bool = Field(..., description="Passes WCAG 2.2 SC 1.4.6 AAA for large text (>= 4.5:1)")
    ui_component_aa: bool = Field(..., description="Passes WCAG 2.2 SC 1.4.11 Non-text Contrast (>= 3.0:1)")
    passes_aa: bool = Field(..., description="Passes applicable WCAG 2.2 AA threshold for the given font size/weight")
    passes_aaa: bool = Field(..., description="Passes applicable WCAG 2.2 AAA threshold for the given font size/weight")
    suggested_fg_hex: str = Field(
        ...,
        description="Closest accessible foreground hex color satisfying the applicable WCAG 2.2 AA threshold",
    )
    suggested_fg_aa: str = Field(
        ...,
        description="Closest accessible foreground hex color satisfying the applicable WCAG 2.2 AA threshold",
    )
    suggested_fg_aaa: str = Field(
        ...,
        description="Closest accessible foreground hex color satisfying the applicable WCAG 2.2 AAA threshold",
    )
    suggested_aa_ratio: float = Field(
        ...,
        description="Achieved contrast ratio using suggested_fg_aa against bg_hex",
    )
    suggested_aaa_ratio: float = Field(
        ...,
        description="Achieved contrast ratio using suggested_fg_aaa against bg_hex",
    )


LAYOUT_STANDARDS_REGISTRY: dict[str, LayoutStandardSpec] = {
    "WCAG_22": LayoutStandardSpec(
        standard_id="WCAG_22",
        name="W3C Web Content Accessibility Guidelines (WCAG) 2.2",
        category="Accessibility & Visual Contrast",
        maintaining_body="W3C Accessibility Guidelines Working Group (AG WG)",
        standard_ids=(
            "W3C Recommendation WCAG 2.2 (5 October 2023)",
            "ISO/IEC 40500",
            "WCAG 2.2 SC 1.4.3 Contrast (Minimum)",
            "WCAG 2.2 SC 1.4.6 Contrast (Enhanced)",
            "WCAG 2.2 SC 1.4.11 Non-text Contrast",
            "WCAG 2.2 SC 2.5.8 Target Size (Minimum)",
        ),
        spec_url="https://www.w3.org/TR/WCAG22/",
        formula_or_grammar=(
            "L = 0.2126 * R_lin + 0.7152 * G_lin + 0.0722 * B_lin; "
            "C_lin = C_srgb / 12.92 if C_srgb <= 0.04045 else ((C_srgb + 0.055) / 1.055) ** 2.4; "
            "CR = (max(L1, L2) + 0.05) / (min(L1, L2) + 0.05)"
        ),
        key_thresholds={
            "aa_normal_ratio": 4.5,
            "aa_large_ratio": 3.0,
            "aaa_normal_ratio": 7.0,
            "aaa_large_ratio": 4.5,
            "ui_non_text_ratio": 3.0,
            "large_text_px": 24.0,
            "large_bold_text_px": 18.66,
            "min_target_size_px": 24,
        },
        invariants=(
            "SC 1.4.3: Normal text (< 24px regular, < 18.66px bold) MUST maintain contrast ratio >= 4.5:1.",
            "SC 1.4.3 / 1.4.11: Large text and interactive UI components MUST maintain contrast ratio >= 3.0:1.",
            "SC 1.4.6: Enhanced AAA contrast requires >= 7.0:1 for normal text and >= 4.5:1 for large text.",
            "SC 2.5.8: Interactive pointer targets (buttons, inputs, links) MUST be at least 24x24 CSS pixels.",
        ),
    ),
    "WAI_ARIA": LayoutStandardSpec(
        standard_id="WAI_ARIA",
        name="W3C Accessible Rich Internet Applications (WAI-ARIA) 1.2 & HTML-AAM 1.0",
        category="Accessibility Semantics & Assistive Technology Mapping",
        maintaining_body="W3C Accessible Rich Internet Applications Working Group (ARIA WG)",
        standard_ids=(
            "W3C Recommendation WAI-ARIA 1.2 (6 June 2023)",
            "W3C HTML Accessibility API Mappings (HTML-AAM) 1.0",
            "W3C Accessible Name and Description Computation 1.2",
        ),
        spec_url="https://www.w3.org/TR/wai-aria-1.2/",
        formula_or_grammar=(
            "AccessibleName(node) := aria-labelledby -> aria-label -> native-label(<label for=id> / alt / textContent) -> title"
        ),
        key_thresholds={
            "valid_landmark_roles": [
                "banner",
                "complementary",
                "contentinfo",
                "form",
                "main",
                "navigation",
                "region",
                "search",
            ],
            "max_heading_skip": 1,
        },
        invariants=(
            "Every <img> (unless role='presentation'/'none' or aria-hidden='true') MUST declare an alt attribute.",
            "Every interactive <button>, <a>, and form control (<input>, <select>, <textarea>) MUST resolve a non-empty Accessible Name.",
            "Form controls MUST be associated with an explicit <label for='id'>, wrapping <label>, aria-label, or aria-labelledby.",
            "Heading hierarchy (<h1>..<h6>) MUST NOT skip levels downward (e.g. <h1> directly to <h3>).",
            "ARIA role values MUST belong to the W3C WAI-ARIA 1.2 role taxonomy.",
        ),
    ),
    "HTML_LIVING": LayoutStandardSpec(
        standard_id="HTML_LIVING",
        name="WHATWG HTML Living Standard",
        category="Document Structure & Interactive Content Model",
        maintaining_body="Web Hypertext Application Technology Working Group (WHATWG)",
        standard_ids=(
            "WHATWG HTML Living Standard §3.2.5.2.7 Interactive Content",
            "WHATWG HTML Living Standard §4.10 Forms",
            "WHATWG HTML Living Standard §3.2.6 Global Attributes (id uniqueness)",
        ),
        spec_url="https://html.spec.whatwg.org/multipage/",
        formula_or_grammar=(
            "Unique(id) across Document; InteractiveContent(a, button, input, select, textarea, details) "
            "MUST NOT contain descendant InteractiveContent"
        ),
        key_thresholds={
            "interactive_tags": ["a", "button", "input", "select", "textarea", "details"],
        },
        invariants=(
            "Element id attributes MUST be globally unique within the document tree.",
            "Interactive controls (<button>, <a>, <input>, <select>, <textarea>) MUST NOT be nested inside another interactive control.",
            "Document SHOULD provide landmark structure (<main>, <header>, <nav>, <footer>) and a non-empty <title> or primary heading.",
        ),
    ),
    "CSS_BOX_GRID": LayoutStandardSpec(
        standard_id="CSS_BOX_GRID",
        name="W3C CSS Box Model, Box Alignment Level 3, Grid Layout Level 2 & Flexbox Level 1",
        category="Spatial Geometry, Viewport Containment & Collision Prevention",
        maintaining_body="W3C CSS Working Group (CSSWG)",
        standard_ids=(
            "W3C CSS Box Model Level 3",
            "W3C CSS Box Alignment Module Level 3",
            "W3C CSS Grid Layout Module Level 2",
            "W3C CSS Flexible Box Layout Module Level 1",
        ),
        spec_url="https://www.w3.org/TR/css-grid-2/",
        formula_or_grammar=(
            "Overlap(A, B) = max(0, min(A.x2, B.x2) - max(A.x1, B.x1)) * max(0, min(A.y2, B.y2) - max(A.y1, B.y1)); "
            "ViewportContained(B, W, H) := (0 <= B.x1) and (0 <= B.y1) and (B.x2 <= W) and (B.y2 <= H)"
        ),
        key_thresholds={
            "default_viewport_width": 1280,
            "default_viewport_height": 800,
            "max_allowed_sibling_overlap_px2": 0.0,
        },
        invariants=(
            "Sibling or peer layout boxes (unless explicitly marked allow_overlap=True) MUST NOT intersect in 2D screen space.",
            "All visible layout boxes MUST fit within [0, viewport_width] x [0, viewport_height] without horizontal or vertical clipping.",
            "Box dimensions (width, height) MUST be strictly positive for visible interactive and text elements.",
        ),
    ),
    "ECMA_48_TUI": LayoutStandardSpec(
        standard_id="ECMA_48_TUI",
        name="ECMA-48 / ISO/IEC 6429 / ANSI X3.64 Terminal Display & Unicode UAX #11 Grid Standard",
        category="Terminal UI (TUI) Character Grid, CJK/Emoji Cell Width & Box-Drawing Continuity",
        maintaining_body="Ecma International (TC 1) & Unicode Consortium",
        standard_ids=(
            "ECMA-48 (5th Edition) / ISO/IEC 6429 Control Functions for Coded Character Sets",
            "ANSI X3.64 SGR (Select Graphic Rendition)",
            "Unicode Standard Annex #11 (UAX #11) East Asian Width",
            "Unicode Block U+2500..U+257F Box Drawing",
        ),
        spec_url="https://www.ecma-international.org/publications-and-standards/standards/ecma-48/",
        formula_or_grammar=(
            "CSI := ESC '[' param* intermediate* final; "
            "CellWidth(ch) := 0 if combining(ch) else (2 if EAW(ch) in {'W', 'F'} or EmojiWide(ch) else 1); "
            "LineWidth(row) = sum(CellWidth(ch) for ch in visible_chars(row)) <= cols"
        ),
        key_thresholds={
            "default_cols": 80,
            "default_rows": 24,
            "wide_east_asian_categories": ["W", "F"],
        },
        invariants=(
            "Every terminal row's display cell width (accounting for 2-column CJK/Fullwidth/Emoji glyphs and 0-column ANSI CSI sequences) MUST NOT exceed cols.",
            "Total rendered line count MUST NOT exceed rows without explicit scroll region handling.",
            "Unicode Box-Drawing corners and junctions (┌┐└┘├┤┬┴┼╭╮╯╰╔╗╚╝) MUST connect continuously with adjacent horizontal (─═) and vertical (│║) segments.",
            "SGR foreground/background color pairs on non-whitespace cells MUST satisfy WCAG 2.2 readability contrast thresholds.",
        ),
    ),
}


def get_layout_standard_spec(standard_id: str) -> LayoutStandardSpec | None:
    """Look up a layout standard specification by ID or alias (case-insensitive)."""
    key = standard_id.strip().upper().replace("-", "_").replace(".", "_")
    if key in LAYOUT_STANDARDS_REGISTRY:
        return LAYOUT_STANDARDS_REGISTRY[key]
    aliases = {
        "WCAG": "WCAG_22",
        "WCAG22": "WCAG_22",
        "WCAG_2_2": "WCAG_22",
        "ARIA": "WAI_ARIA",
        "WAI_ARIA_12": "WAI_ARIA",
        "HTML": "HTML_LIVING",
        "WHATWG": "HTML_LIVING",
        "CSS": "CSS_BOX_GRID",
        "BOX": "CSS_BOX_GRID",
        "GRID": "CSS_BOX_GRID",
        "TUI": "ECMA_48_TUI",
        "ANSI": "ECMA_48_TUI",
        "ECMA48": "ECMA_48_TUI",
        "ECMA_48": "ECMA_48_TUI",
    }
    mapped = aliases.get(key)
    return LAYOUT_STANDARDS_REGISTRY.get(mapped) if mapped else None
