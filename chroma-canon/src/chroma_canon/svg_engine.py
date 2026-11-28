"""W3C SVG 1.1 / SVG 2 Engine: Creation, Path BNF Grammar Parser, Geometric Bounding-Box
Analyzer, Structural/Security Validator, Programmatic DOM Editor, and Optimizer.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from xml.etree import ElementTree as ET

from pydantic import BaseModel, Field

from chroma_canon.standards import StandardFinding

SVG_NS = "http://www.w3.org/2000/svg"
XLINK_NS = "http://www.w3.org/1999/xlink"
ET.register_namespace("", SVG_NS)
ET.register_namespace("xlink", XLINK_NS)

# W3C SVG 2 Section 9.3.9 Path Data BNF command arity (number of float args per command tuple)
PATH_COMMAND_ARITY: dict[str, int] = {
    "M": 2,
    "m": 2,
    "L": 2,
    "l": 2,
    "H": 1,
    "h": 1,
    "V": 1,
    "v": 1,
    "C": 6,
    "c": 6,
    "S": 4,
    "s": 4,
    "Q": 4,
    "q": 4,
    "T": 2,
    "t": 2,
    "A": 7,
    "a": 7,
    "Z": 0,
    "z": 0,
}

_PATH_TOKEN_RE = re.compile(
    r"([MmLlHhVvCcSsQqTtAaZz])|([+-]?(?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?)"
)
_URL_REF_RE = re.compile(r"url\(\s*['\"]?#([^'\")\s]+)['\"]?\s*\)")
_NUMBER_UNIT_RE = re.compile(r"^\s*([+-]?(?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?)\s*([a-zA-Z%]*)\s*$")
_STYLE_COLOR_PROP_RE = re.compile(r"\b(fill|stroke|stop-color|flood-color|lighting-color)\s*:\s*([^;]+)", re.I)

GRAPHICAL_TAGS = frozenset(
    {"path", "rect", "circle", "ellipse", "line", "polyline", "polygon", "text", "image", "use"}
)
CONTAINER_TAGS = frozenset({"svg", "g", "defs", "symbol", "clipPath", "mask", "pattern", "marker", "a", "switch"})


@dataclass(frozen=True)
class BoundingBox:
    """2D axis-aligned bounding box in SVG user/viewBox coordinates."""

    min_x: float
    min_y: float
    max_x: float
    max_y: float

    @property
    def width(self) -> float:
        return max(0.0, self.max_x - self.min_x)

    @property
    def height(self) -> float:
        return max(0.0, self.max_y - self.min_y)

    def union(self, other: BoundingBox) -> BoundingBox:
        return BoundingBox(
            min_x=min(self.min_x, other.min_x),
            min_y=min(self.min_y, other.min_y),
            max_x=max(self.max_x, other.max_x),
            max_y=max(self.max_y, other.max_y),
        )

    def to_dict(self) -> dict[str, float]:
        return {
            "min_x": round(self.min_x, 3),
            "min_y": round(self.min_y, 3),
            "max_x": round(self.max_x, 3),
            "max_y": round(self.max_y, 3),
            "width": round(self.width, 3),
            "height": round(self.height, 3),
        }


class SvgElementSummary(BaseModel):
    """Analyzed metadata and computed bounding box for an individual SVG element."""

    index: int
    tag: str
    element_id: str | None = None
    classes: list[str] = Field(default_factory=list)
    fill: str | None = None
    stroke: str | None = None
    text_content: str | None = None
    bbox: dict[str, float] | None = None
    out_of_viewbox: bool = False
    attributes: dict[str, str] = Field(default_factory=dict)


class SvgAnalysisReport(BaseModel):
    """Complete semantic, structural, and geometric analysis of a W3C SVG document."""

    valid_xml: bool
    valid_w3c_svg: bool
    governing_standard: str = "W3C SVG 2 / SVG 1.1 (Second Edition)"
    xmlns: str = ""
    width: str | None = None
    height: str | None = None
    viewbox: tuple[float, float, float, float] | None = None
    computed_content_bbox: dict[str, float] | None = None
    total_elements: int = 0
    element_counts_by_tag: dict[str, int] = Field(default_factory=dict)
    defined_ids: list[str] = Field(default_factory=list)
    referenced_ids: list[str] = Field(default_factory=list)
    unresolved_references: list[str] = Field(default_factory=list)
    unused_defs_ids: list[str] = Field(default_factory=list)
    color_palette: list[str] = Field(default_factory=list)
    font_families: list[str] = Field(default_factory=list)
    text_elements: list[str] = Field(default_factory=list)
    has_title: bool = False
    has_desc: bool = False
    path_count: int = 0
    total_path_commands: int = 0
    elements: list[SvgElementSummary] = Field(default_factory=list)
    findings: list[StandardFinding] = Field(default_factory=list)


def _local_name(tag: str) -> str:
    if tag.startswith("{") and "}" in tag:
        return tag.split("}", 1)[1]
    return tag


def _parse_number(val: str | None, default: float = 0.0) -> float:
    if not val:
        return default
    m = _NUMBER_UNIT_RE.match(val)
    if not m:
        return default
    try:
        return float(m.group(1))
    except ValueError:
        return default


def parse_viewbox(viewbox_str: str | None) -> tuple[float, float, float, float] | None:
    """Parse W3C SVG viewBox='min-x min-y width height'."""
    if not viewbox_str:
        return None
    parts = re.split(r"[\s,]+", viewbox_str.strip())
    if len(parts) != 4:
        return None
    try:
        vals = (float(parts[0]), float(parts[1]), float(parts[2]), float(parts[3]))
    except ValueError:
        return None
    return vals


def parse_and_validate_path_d(d_attr: str) -> tuple[list[tuple[str, list[float]]], list[str], BoundingBox | None]:
    """Parse W3C SVG `<path d='...'>` data, validate command parameter arity, and compute 2D bounding box."""
    commands: list[tuple[str, list[float]]] = []
    errors: list[str] = []
    if not d_attr or not d_attr.strip():
        return commands, ["Empty path data attribute 'd'."], None

    tokens = _PATH_TOKEN_RE.findall(d_attr)
    if not tokens:
        return commands, ["Path 'd' contains no recognizable W3C SVG path commands."], None

    current_cmd: str | None = None
    current_nums: list[float] = []

    def _flush() -> None:
        nonlocal current_cmd, current_nums
        if current_cmd is None:
            return
        arity = PATH_COMMAND_ARITY[current_cmd]
        if arity == 0:
            if current_nums:
                errors.append(f"Command '{current_cmd}' takes 0 arguments, got {len(current_nums)}.")
            commands.append((current_cmd, []))
        else:
            if len(current_nums) == 0 or len(current_nums) % arity != 0:
                errors.append(
                    f"Command '{current_cmd}' requires multiples of {arity} numbers, got {len(current_nums)}."
                )
            for i in range(0, len(current_nums) - (len(current_nums) % arity), arity):
                cmd_char = current_cmd
                if i > 0 and current_cmd == "M":
                    cmd_char = "L"
                elif i > 0 and current_cmd == "m":
                    cmd_char = "l"
                commands.append((cmd_char, current_nums[i : i + arity]))
        current_nums = []

    for cmd_tok, num_tok in tokens:
        if cmd_tok:
            _flush()
            current_cmd = cmd_tok
        elif num_tok:
            if current_cmd is None:
                errors.append(f"Path data must start with a move command ('M' or 'm'), found number '{num_tok}'.")
                continue
            current_nums.append(float(num_tok))

    _flush()

    if commands and commands[0][0] not in ("M", "m"):
        errors.append(f"W3C SVG 2 Sec 9.3.3 requires path data to begin with a moveto ('M' or 'm'), found '{commands[0][0]}'.")

    # Compute analytical control-point / endpoint bounding box
    xs: list[float] = []
    ys: list[float] = []
    cx, cy = 0.0, 0.0
    start_x, start_y = 0.0, 0.0

    for cmd, args in commands:
        if cmd == "M":
            cx, cy = args[0], args[1]
            start_x, start_y = cx, cy
            xs.append(cx)
            ys.append(cy)
        elif cmd == "m":
            cx += args[0]
            cy += args[1]
            start_x, start_y = cx, cy
            xs.append(cx)
            ys.append(cy)
        elif cmd == "L" or cmd == "T":
            cx, cy = args[0], args[1]
            xs.append(cx)
            ys.append(cy)
        elif cmd == "l" or cmd == "t":
            cx += args[0]
            cy += args[1]
            xs.append(cx)
            ys.append(cy)
        elif cmd == "H":
            cx = args[0]
            xs.append(cx)
            ys.append(cy)
        elif cmd == "h":
            cx += args[0]
            xs.append(cx)
            ys.append(cy)
        elif cmd == "V":
            cy = args[0]
            xs.append(cx)
            ys.append(cy)
        elif cmd == "v":
            cy += args[0]
            xs.append(cx)
            ys.append(cy)
        elif cmd == "C":
            xs.extend([args[0], args[2], args[4]])
            ys.extend([args[1], args[3], args[5]])
            cx, cy = args[4], args[5]
        elif cmd == "c":
            xs.extend([cx + args[0], cx + args[2], cx + args[4]])
            ys.extend([cy + args[1], cy + args[3], cy + args[5]])
            cx += args[4]
            cy += args[5]
        elif cmd in ("S", "Q"):
            xs.extend([args[0], args[2]])
            ys.extend([args[1], args[3]])
            cx, cy = args[2], args[3]
        elif cmd in ("s", "q"):
            xs.extend([cx + args[0], cx + args[2]])
            ys.extend([cy + args[1], cy + args[3]])
            cx += args[2]
            cy += args[3]
        elif cmd == "A":
            rx, ry = abs(args[0]), abs(args[1])
            nx, ny = args[5], args[6]
            xs.extend([cx, nx, min(cx, nx) - rx, max(cx, nx) + rx])
            ys.extend([cy, ny, min(cy, ny) - ry, max(cy, ny) + ry])
            cx, cy = nx, ny
        elif cmd == "a":
            rx, ry = abs(args[0]), abs(args[1])
            nx, ny = cx + args[5], cy + args[6]
            xs.extend([cx, nx, min(cx, nx) - rx, max(cx, nx) + rx])
            ys.extend([cy, ny, min(cy, ny) - ry, max(cy, ny) + ry])
            cx, cy = nx, ny
        elif cmd in ("Z", "z"):
            cx, cy = start_x, start_y

    bbox = BoundingBox(min(xs), min(ys), max(xs), max(ys)) if xs and ys else None
    return commands, errors, bbox


def _parse_points_bbox(points_str: str) -> BoundingBox | None:
    nums = [float(x) for x in re.findall(r"[+-]?(?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?", points_str)]
    if len(nums) < 2:
        return None
    xs = nums[0::2]
    ys = nums[1::2]
    if not xs or not ys:
        return None
    return BoundingBox(min(xs), min(ys), max(xs), max(ys))


def _parse_translate_offset(transform_str: str | None) -> tuple[float, float]:
    """Extract cumulative translate(tx, ty) offset from a transform attribute."""
    if not transform_str:
        return 0.0, 0.0
    tx_total, ty_total = 0.0, 0.0
    for match in re.finditer(r"translate\(\s*([+-]?(?:\d+\.?\d*|\.\d+))(?:\s*[\s,]\s*([+-]?(?:\d+\.?\d*|\.\d+)))?\s*\)", transform_str):
        tx_total += float(match.group(1))
        if match.group(2) is not None:
            ty_total += float(match.group(2))
    return tx_total, ty_total


def compute_element_bbox(elem: ET.Element, parent_offset: tuple[float, float] = (0.0, 0.0)) -> BoundingBox | None:
    """Compute approximate 2D bounding box of an SVG graphical element in user coordinates."""
    local = _local_name(elem.tag)
    tx, ty = _parse_translate_offset(elem.attrib.get("transform"))
    ox, oy = parent_offset[0] + tx, parent_offset[1] + ty
    stroke_pad = _parse_number(elem.attrib.get("stroke-width"), 0.0) / 2.0

    bbox: BoundingBox | None = None
    if local == "rect":
        x = _parse_number(elem.attrib.get("x"), 0.0)
        y = _parse_number(elem.attrib.get("y"), 0.0)
        w = _parse_number(elem.attrib.get("width"), 0.0)
        h = _parse_number(elem.attrib.get("height"), 0.0)
        if w > 0 and h > 0:
            bbox = BoundingBox(x, y, x + w, y + h)
    elif local == "circle":
        cx = _parse_number(elem.attrib.get("cx"), 0.0)
        cy = _parse_number(elem.attrib.get("cy"), 0.0)
        r = _parse_number(elem.attrib.get("r"), 0.0)
        if r > 0:
            bbox = BoundingBox(cx - r, cy - r, cx + r, cy + r)
    elif local == "ellipse":
        cx = _parse_number(elem.attrib.get("cx"), 0.0)
        cy = _parse_number(elem.attrib.get("cy"), 0.0)
        rx = _parse_number(elem.attrib.get("rx"), 0.0)
        ry = _parse_number(elem.attrib.get("ry"), 0.0)
        if rx > 0 and ry > 0:
            bbox = BoundingBox(cx - rx, cy - ry, cx + rx, cy + ry)
    elif local == "line":
        x1 = _parse_number(elem.attrib.get("x1"), 0.0)
        y1 = _parse_number(elem.attrib.get("y1"), 0.0)
        x2 = _parse_number(elem.attrib.get("x2"), 0.0)
        y2 = _parse_number(elem.attrib.get("y2"), 0.0)
        bbox = BoundingBox(min(x1, x2), min(y1, y2), max(x1, x2), max(y1, y2))
    elif local in ("polyline", "polygon"):
        bbox = _parse_points_bbox(elem.attrib.get("points", ""))
    elif local == "path":
        _, _, bbox = parse_and_validate_path_d(elem.attrib.get("d", ""))
    elif local == "text":
        x = _parse_number(elem.attrib.get("x"), 0.0)
        y = _parse_number(elem.attrib.get("y"), 0.0)
        font_size = _parse_number(elem.attrib.get("font-size"), 16.0)
        text = "".join(elem.itertext()).strip()
        if not text:
            return None
        # CJK glyphs are approximately 1.0em wide; ASCII glyphs ~0.58em
        est_width = max(
            font_size * 0.6,
            sum(font_size * (1.0 if ord(ch) > 0x2E80 else 0.58) for ch in text),
        )
        anchor = elem.attrib.get("text-anchor", "start").strip()
        if anchor == "middle":
            x_min, x_max = x - est_width / 2.0, x + est_width / 2.0
        elif anchor == "end":
            x_min, x_max = x - est_width, x
        else:
            x_min, x_max = x, x + est_width

        dom_baseline = (
            elem.attrib.get("dominant-baseline") or elem.attrib.get("alignment-baseline") or "auto"
        ).strip().lower()
        if dom_baseline in ("central", "middle", "mathematical"):
            y_min, y_max = y - font_size * 0.5, y + font_size * 0.5
        elif dom_baseline in ("hanging", "text-before-edge", "top"):
            y_min, y_max = y, y + font_size
        else:
            y_min, y_max = y - font_size * 0.85, y + font_size * 0.25
        bbox = BoundingBox(x_min, y_min, x_max, y_max)
    elif local in ("image", "use"):
        x = _parse_number(elem.attrib.get("x"), 0.0)
        y = _parse_number(elem.attrib.get("y"), 0.0)
        w = _parse_number(elem.attrib.get("width"), 0.0)
        h = _parse_number(elem.attrib.get("height"), 0.0)
        if w > 0 and h > 0:
            bbox = BoundingBox(x, y, x + w, y + h)

    if bbox is None:
        return None
    return BoundingBox(
        min_x=bbox.min_x + ox - stroke_pad,
        min_y=bbox.min_y + oy - stroke_pad,
        max_x=bbox.max_x + ox + stroke_pad,
        max_y=bbox.max_y + oy + stroke_pad,
    )


_XML_COMMENT_RE = re.compile(r"<!--(.*?)-->", re.DOTALL)
_BARE_AMP_RE = re.compile(r"&(?!(?:[a-zA-Z][a-zA-Z0-9]*|#\d+|#x[0-9a-fA-F]+);)")
_ILLEGAL_XML_CTRL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f]")
_MARKDOWN_FENCE_RE = re.compile(r"^\s*```(?:xml|svg|html)?\s*\n?(.*?)\n?\s*```\s*$", re.DOTALL | re.IGNORECASE)
_XML_DECL_RE = re.compile(r"<\?xml\b[^>]*\?>", re.IGNORECASE)
_DOCTYPE_RE = re.compile(r"<!DOCTYPE\b[^>]*>", re.IGNORECASE)
_UNQUOTED_ATTR_RE = re.compile(r'(\s[a-zA-Z_:][\w:.-]*\s*=\s*)([^\s"\'=<>`]+)')


class SvgXmlParseError(ValueError):
    """Descriptive XML parse error with offending line, column, snippet, and caret pointer."""


def _sanitize_comment_match(match: re.Match[str]) -> str:
    body = match.group(1)
    # W3C XML 1.0 Sec 2.5: '--' MUST NOT occur within comments, and comment cannot end with '--->'
    while "--" in body:
        body = body.replace("--", "—")
    if body.endswith("-"):
        body = body + " "
    if body.startswith("-"):
        body = " " + body
    return f"<!--{body}-->"


def sanitize_svg_xml_text(xml_text: str, *, is_fragment: bool = False) -> str:
    """Sanitize LLM-generated SVG/XML text against common W3C XML 1.0 lexical traps (`--` in comments, bare `&`, markdown fences)."""
    if not isinstance(xml_text, str):
        xml_text = str(xml_text)
    cleaned = xml_text.strip()
    fence_m = _MARKDOWN_FENCE_RE.match(cleaned)
    if fence_m:
        cleaned = fence_m.group(1).strip()

    cleaned = _ILLEGAL_XML_CTRL_RE.sub("", cleaned)

    # Close any unclosed trailing '<!--' comment
    last_open = cleaned.rfind("<!--")
    if last_open != -1 and cleaned.find("-->", last_open + 4) == -1:
        cleaned = cleaned + " -->"

    cleaned = _XML_COMMENT_RE.sub(_sanitize_comment_match, cleaned)
    cleaned = _BARE_AMP_RE.sub("&amp;", cleaned)

    if is_fragment:
        cleaned = _XML_DECL_RE.sub("", cleaned)
        cleaned = _DOCTYPE_RE.sub("", cleaned)
    else:
        # If an <?xml ...?> declaration appears after leading comments/whitespace, hoist or strip it
        decl_m = _XML_DECL_RE.search(cleaned)
        if decl_m and decl_m.start() > 0:
            cleaned = _XML_DECL_RE.sub("", cleaned).lstrip()

    return cleaned


def _format_xml_parse_diagnostic(xml_text: str, exc: ET.ParseError) -> str:
    lineno, col = getattr(exc, "position", (1, 0))
    lines = xml_text.splitlines()
    snippet = ""
    if 1 <= lineno <= len(lines):
        offending = lines[lineno - 1]
        caret_pos = max(0, min(len(offending), int(col)))
        caret = " " * caret_pos + "^"
        snippet = f"\n  Line {lineno}: {offending}\n  {' ' * (len(str(lineno)) + 7)}{caret}"
    return (
        f"Malformed SVG/XML ({exc}).{snippet}\n"
        "  Hint: Ensure all tags are balanced, attribute values are quoted, and special characters ('<', '&') inside text are escaped."
    )


def parse_xml_tolerant(xml_text: str, *, is_fragment: bool = False) -> ET.Element:
    """Parse XML with automatic comment/entity sanitization and second-chance attribute quoting."""
    sanitized = sanitize_svg_xml_text(xml_text, is_fragment=is_fragment)
    try:
        return ET.fromstring(sanitized)
    except ET.ParseError as first_err:
        # Second-chance recovery: strip comments entirely and quote unquoted attributes inside tags
        no_comments = _XML_COMMENT_RE.sub("", sanitized)
        repaired = _UNQUOTED_ATTR_RE.sub(r'\1"\2"', no_comments)
        try:
            return ET.fromstring(repaired)
        except ET.ParseError:
            raise SvgXmlParseError(_format_xml_parse_diagnostic(sanitized, first_err)) from first_err


def load_svg_string(source: str | Path) -> str:
    """Accept either a raw `<svg>...</svg>` string or a file path to an SVG file, applying XML 1.0 comment/entity sanitization."""
    if isinstance(source, Path):
        return sanitize_svg_xml_text(source.read_text(encoding="utf-8"), is_fragment=False)
    stripped = str(source).lstrip()
    if stripped.startswith("<") or stripped.startswith("```"):
        return sanitize_svg_xml_text(str(source), is_fragment=False)
    try:
        path = Path(source)
        if path.is_file():
            return sanitize_svg_xml_text(path.read_text(encoding="utf-8"), is_fragment=False)
    except OSError:
        pass
    return sanitize_svg_xml_text(str(source), is_fragment=False)


def analyze_svg(source: str | Path) -> SvgAnalysisReport:
    """Perform full W3C SVG 2 / SVG 1.1 semantic, structural, reference, security, and geometry analysis."""
    svg_text = load_svg_string(source)
    findings: list[StandardFinding] = []

    if "<!ENTITY" in svg_text.upper():
        findings.append(
            StandardFinding(
                severity="error",
                code="SVG_XXE_ENTITY_FORBIDDEN",
                clause="W3C SVG Security & OWASP XML External Entity Prevention",
                message="SVG document contains <!ENTITY> declarations which pose an XXE security risk.",
            )
        )

    try:
        root = ET.fromstring(svg_text)
    except ET.ParseError as exc:
        findings.append(
            StandardFinding(
                severity="error",
                code="SVG_XML_MALFORMED",
                clause="W3C XML 1.0 (Fifth Edition)",
                message=f"XML parse failure: {exc}",
            )
        )
        return SvgAnalysisReport(valid_xml=False, valid_w3c_svg=False, findings=findings)

    root_tag = _local_name(root.tag)
    xmlns = root.tag[1:].split("}", 1)[0] if root.tag.startswith("{") else ""

    if root_tag != "svg":
        findings.append(
            StandardFinding(
                severity="error",
                code="SVG_ROOT_NOT_SVG",
                clause="W3C SVG 2 Sec 5.1.2",
                message=f"Root element must be <svg>, found <{root_tag}>.",
            )
        )

    if xmlns != SVG_NS:
        findings.append(
            StandardFinding(
                severity="warning",
                code="SVG_MISSING_XMLNS",
                clause="W3C SVG 2 Sec 5.1.3",
                message=f"Root <svg> should declare xmlns='{SVG_NS}'.",
            )
        )

    vb_str = root.attrib.get("viewBox")
    viewbox = parse_viewbox(vb_str)
    if vb_str is None:
        findings.append(
            StandardFinding(
                severity="warning",
                code="SVG_MISSING_VIEWBOX",
                clause="W3C SVG 2 Sec 8.2",
                message="Root <svg> is missing a viewBox attribute ('min-x min-y width height').",
            )
        )
    elif viewbox is None or viewbox[2] <= 0 or viewbox[3] <= 0:
        findings.append(
            StandardFinding(
                severity="error",
                code="SVG_INVALID_VIEWBOX",
                clause="W3C SVG 2 Sec 8.2",
                message=f"Invalid viewBox='{vb_str}': width and height must be positive numbers.",
            )
        )

    counts: dict[str, int] = {}
    defined_ids: list[str] = []
    seen_ids: set[str] = set()
    defs_ids: set[str] = set()
    referenced_ids: set[str] = set()
    colors: set[str] = set()
    fonts: set[str] = set()
    texts: list[str] = []
    elements_summary: list[SvgElementSummary] = []
    overall_bbox: BoundingBox | None = None
    has_title = False
    has_desc = False
    path_count = 0
    total_path_commands = 0

    def _walk(node: ET.Element, in_defs: bool, parent_offset: tuple[float, float], idx_counter: list[int]) -> None:
        nonlocal overall_bbox, has_title, has_desc, path_count, total_path_commands
        local = _local_name(node.tag)
        counts[local] = counts.get(local, 0) + 1
        current_idx = idx_counter[0]
        idx_counter[0] += 1

        if local == "title" and (node.text or "").strip():
            has_title = True
        elif local == "desc" and (node.text or "").strip():
            has_desc = True
        elif local == "script":
            findings.append(
                StandardFinding(
                    severity="warning",
                    code="SVG_SCRIPT_ELEMENT",
                    clause="W3C SVG 2 Integration / Static Security Profile",
                    message="SVG contains an executable <script> element.",
                )
            )

        elem_id = node.attrib.get("id")
        if elem_id:
            if elem_id in seen_ids:
                findings.append(
                    StandardFinding(
                        severity="error",
                        code="SVG_DUPLICATE_ID",
                        clause="W3C XML 1.0 Sec 3.3.1 (ID uniqueness)",
                        message=f"Duplicate id='{elem_id}' on <{local}> violates XML 1.0 uniqueness.",
                    )
                )
            seen_ids.add(elem_id)
            defined_ids.append(elem_id)
            if in_defs:
                defs_ids.add(elem_id)

        # Check attributes for references, colors, fonts, inline event handlers, and xlink deprecation
        if "attrs" in node.attrib or "attributes" in node.attrib:
            findings.append(
                StandardFinding(
                    severity="error",
                    code="SVG_SERIALIZED_ATTRS_DICT",
                    clause="W3C SVG 2 Element Attributes",
                    message=f"Element <{local}> has a literal 'attrs' attribute string instead of unpacked SVG attributes.",
                )
            )
        if local == "text" and not "".join(node.itertext()).strip():
            findings.append(
                StandardFinding(
                    severity="warning",
                    code="SVG_EMPTY_TEXT_ELEMENT",
                    clause="W3C SVG 2 Sec 11 (Text)",
                    message=f"Element <text{f' id={elem_id!r}' if elem_id else ''}> has empty text content and will render nothing.",
                )
            )
        for attr_key, attr_val in node.attrib.items():
            attr_local = _local_name(attr_key)
            if attr_local.lower().startswith("on"):
                findings.append(
                    StandardFinding(
                        severity="warning",
                        code="SVG_INLINE_EVENT_HANDLER",
                        clause="W3C SVG 2 Security Profile",
                        message=f"Element <{local}> uses inline event handler '{attr_local}'.",
                    )
                )
            if attr_key == f"{{{XLINK_NS}}}href":
                findings.append(
                    StandardFinding(
                        severity="info",
                        code="SVG2_DEPRECATED_XLINK_HREF",
                        clause="W3C SVG 2 Appendix N (Deprecated xlink:href)",
                        message=f"Element <{local}> uses deprecated 'xlink:href'; W3C SVG 2 standardizes plain 'href'.",
                    )
                )
            if attr_local == "href" and attr_val.startswith("#"):
                referenced_ids.add(attr_val[1:])
            for ref_match in _URL_REF_RE.finditer(attr_val):
                referenced_ids.add(ref_match.group(1))
            if attr_local in ("fill", "stroke", "stop-color", "flood-color") and not attr_val.startswith("url("):
                if attr_val.lower() not in ("none", "transparent", "inherit", "currentcolor"):
                    colors.add(attr_val.strip())
            if attr_local == "font-family":
                fonts.add(attr_val.strip())
            if attr_local == "style":
                for prop_m in _STYLE_COLOR_PROP_RE.finditer(attr_val):
                    cval = prop_m.group(2).strip()
                    if not cval.startswith("url(") and cval.lower() not in ("none", "transparent", "inherit"):
                        colors.add(cval)

        if local == "path":
            path_count += 1
            d_val = node.attrib.get("d", "")
            cmds, path_errs, _ = parse_and_validate_path_d(d_val)
            total_path_commands += len(cmds)
            for perr in path_errs:
                findings.append(
                    StandardFinding(
                        severity="error",
                        code="SVG_INVALID_PATH_DATA",
                        clause="W3C SVG 2 Sec 9.3.9 (Path data BNF grammar)",
                        message=f"<{local}{f' id={elem_id!r}' if elem_id else ''}>: {perr}",
                    )
                )

        if local == "text":
            t_str = "".join(node.itertext()).strip()
            if t_str:
                texts.append(t_str)

        elem_bbox: BoundingBox | None = None
        out_of_vb = False
        if not in_defs and local in GRAPHICAL_TAGS:
            elem_bbox = compute_element_bbox(node, parent_offset)
            if elem_bbox is not None:
                overall_bbox = elem_bbox if overall_bbox is None else overall_bbox.union(elem_bbox)
                if viewbox is not None and viewbox[2] > 0 and viewbox[3] > 0:
                    vb_min_x, vb_min_y, vb_w, vb_h = viewbox
                    vb_max_x, vb_max_y = vb_min_x + vb_w, vb_min_y + vb_h
                    tol = max(vb_w, vb_h) * 0.02
                    if (
                        elem_bbox.min_x < vb_min_x - tol
                        or elem_bbox.min_y < vb_min_y - tol
                        or elem_bbox.max_x > vb_max_x + tol
                        or elem_bbox.max_y > vb_max_y + tol
                    ):
                        out_of_vb = True
                        findings.append(
                            StandardFinding(
                                severity="warning",
                                code="SVG_ELEMENT_OUTSIDE_VIEWBOX",
                                clause="W3C SVG 2 Sec 8.2 (Viewport clipping)",
                                message=(
                                    f"Element <{local}{f' id={elem_id!r}' if elem_id else ''}> "
                                    f"bounds ({elem_bbox.min_x:.1f}, {elem_bbox.min_y:.1f})..({elem_bbox.max_x:.1f}, {elem_bbox.max_y:.1f}) "
                                    f"extend outside viewBox ({vb_min_x:.1f}, {vb_min_y:.1f}, {vb_w:.1f}, {vb_h:.1f})."
                                ),
                            )
                        )

        if local != "svg":
            classes = [c for c in node.attrib.get("class", "").split() if c]
            elements_summary.append(
                SvgElementSummary(
                    index=current_idx,
                    tag=local,
                    element_id=elem_id,
                    classes=classes,
                    fill=node.attrib.get("fill"),
                    stroke=node.attrib.get("stroke"),
                    text_content="".join(node.itertext()).strip() if local == "text" else None,
                    bbox=elem_bbox.to_dict() if elem_bbox else None,
                    out_of_viewbox=out_of_vb,
                    attributes={_local_name(k): v for k, v in node.attrib.items()},
                )
            )

        tx, ty = _parse_translate_offset(node.attrib.get("transform"))
        next_offset = (parent_offset[0] + tx, parent_offset[1] + ty)
        next_in_defs = in_defs or local in ("defs", "clipPath", "mask", "pattern", "marker", "symbol")
        for child in node:
            _walk(child, next_in_defs, next_offset, idx_counter)

    _walk(root, False, (0.0, 0.0), [0])

    unresolved = sorted(referenced_ids - seen_ids)
    for bad_ref in unresolved:
        findings.append(
            StandardFinding(
                severity="error",
                code="SVG_BROKEN_URL_REFERENCE",
                clause="W3C SVG 2 Sec 14.1 (IRI / URL References)",
                message=f"Broken internal reference to '#{bad_ref}' (no element has id='{bad_ref}').",
            )
        )

    unused_defs = sorted(defs_ids - referenced_ids)
    if not has_title:
        findings.append(
            StandardFinding(
                severity="info",
                code="SVG_ACCESSIBILITY_MISSING_TITLE",
                clause="W3C SVG Accessibility API Mappings (SVG-AAM)",
                message="Adding a top-level <title> element improves accessibility and semantic indexing.",
            )
        )

    has_errors = any(f.severity == "error" for f in findings)
    return SvgAnalysisReport(
        valid_xml=True,
        valid_w3c_svg=not has_errors,
        xmlns=xmlns,
        width=root.attrib.get("width"),
        height=root.attrib.get("height"),
        viewbox=viewbox,
        computed_content_bbox=overall_bbox.to_dict() if overall_bbox else None,
        total_elements=sum(counts.values()),
        element_counts_by_tag=counts,
        defined_ids=defined_ids,
        referenced_ids=sorted(referenced_ids),
        unresolved_references=unresolved,
        unused_defs_ids=unused_defs,
        color_palette=sorted(colors),
        font_families=sorted(fonts),
        text_elements=texts,
        has_title=has_title,
        has_desc=has_desc,
        path_count=path_count,
        total_path_commands=total_path_commands,
        elements=elements_summary,
        findings=findings,
    )


def _clean_opt_str(val: str | None) -> str | None:
    if val is None:
        return None
    s = str(val).strip()
    if not s or s.lower() in ("none", "null"):
        return None
    return s


def _unpack_element_spec(spec: dict[str, Any]) -> tuple[str, str | None, list[dict[str, Any]], dict[str, str]]:
    """Normalize an LLM-provided element dict, unpacking nested `attrs`/`attributes` and `content`/`text`."""
    import ast as _ast

    tag = _local_name(str(spec.get("tag", "rect")).strip())
    text_val = None
    for t_key in ("text", "content", "text_content", "inner_text", "value"):
        if spec.get(t_key) is not None and str(spec.get(t_key)) != "":
            text_val = str(spec[t_key])
            break

    children_raw = spec.get("children") or []
    children = [c for c in children_raw if isinstance(c, dict)]
    # Graphics primitives like <rect> or <circle> cannot contain child <rect> elements
    if tag in ("rect", "circle", "ellipse", "line", "polyline", "polygon", "path"):
        children = [c for c in children if _local_name(str(c.get("tag", ""))) in ("title", "desc", "metadata", "animate", "animateTransform", "set")]

    attrs: dict[str, str] = {}
    for nested_key in ("attrs", "attributes"):
        nested = spec.get(nested_key)
        if isinstance(nested, str) and nested.strip().startswith("{"):
            try:
                nested = _ast.literal_eval(nested)
            except Exception:  # noqa: BLE001
                nested = None
        if isinstance(nested, dict):
            for nk, nv in nested.items():
                if nv is not None and str(nk) != "xmlns":
                    attrs[str(nk)] = str(nv)

    skip_keys = {"tag", "text", "content", "text_content", "inner_text", "value", "children", "attrs", "attributes", "xmlns"}
    for k, v in spec.items():
        if k in skip_keys or v is None:
            continue
        attr_name = str(k).replace("_", "-") if k not in ("viewBox", "preserveAspectRatio", "gradientUnits", "gradientTransform", "patternUnits", "clipPathUnits", "filterUnits", "markerWidth", "markerHeight", "refX", "refY", "stdDeviation", "baseFrequency", "numOctaves") else str(k)
        attrs[attr_name] = str(v)

    return tag, text_val, children, attrs


def _coerce_dict_arg(val: dict[str, Any] | str | None) -> dict[str, Any] | None:
    if val is None:
        return None
    if isinstance(val, dict):
        return val
    if isinstance(val, str):
        s = val.strip()
        if not s or s.lower() in ("none", "null"):
            return None
        import ast as _ast
        import json as _json

        for loader in (_json.loads, _ast.literal_eval):
            try:
                parsed = loader(s)
                if isinstance(parsed, dict):
                    return parsed
            except Exception:  # noqa: BLE001
                continue
    return None


def _coerce_elements_arg(
    elements: list[dict[str, Any]] | dict[str, Any] | str | None,
) -> tuple[list[dict[str, Any]], str | None]:
    """Coerce `elements` from a list of dicts, single dict, JSON string, or accidental raw XML string."""
    if elements is None:
        return [], None
    if isinstance(elements, dict):
        return [elements], None
    if isinstance(elements, str):
        s = elements.strip()
        if not s or s.lower() in ("none", "null"):
            return [], None
        if s.startswith("<") or s.startswith("```"):
            return [], s
        import ast as _ast
        import json as _json

        for loader in (_json.loads, _ast.literal_eval):
            try:
                parsed = loader(s)
                if isinstance(parsed, dict):
                    return [parsed], None
                if isinstance(parsed, list):
                    return [x for x in parsed if isinstance(x, dict)], None
            except Exception:  # noqa: BLE001
                continue
        return [], None
    if isinstance(elements, (list, tuple)):
        return [x for x in elements if isinstance(x, dict)], None
    return [], None


def create_svg(
    width: int | float | None = None,
    height: int | float | None = None,
    viewbox: str | None = None,
    title: str | None = None,
    desc: str | None = None,
    background: str | None = None,
    elements: list[dict[str, Any]] | dict[str, Any] | str | None = None,
    raw_body: str | None = None,
    output_path: str | Path | None = None,
) -> str:
    """Create a standards-compliant W3C SVG 2 document from structured elements and/or raw inner markup."""
    title = _clean_opt_str(title)
    desc = _clean_opt_str(desc)
    background = _clean_opt_str(background)
    viewbox = _clean_opt_str(viewbox)

    coerced_elements, xml_from_elements = _coerce_elements_arg(elements)
    if xml_from_elements and not (raw_body and raw_body.strip()):
        raw_body = xml_from_elements

    # Check if the LLM passed a root {"tag": "svg", ...} inside `elements`
    normalized_elements: list[dict[str, Any]] = []
    for item in coerced_elements:
        if not isinstance(item, dict):
            continue
        tag, _txt, children, attrs = _unpack_element_spec(item)
        if tag == "svg":
            if viewbox is None and "viewBox" in attrs:
                viewbox = attrs["viewBox"]
            if (width is None or width == 512) and "width" in attrs:
                width = _parse_number(attrs["width"], 512)
            if (height is None or height == 512) and "height" in attrs:
                height = _parse_number(attrs["height"], 512)
            normalized_elements.extend(children)
        else:
            normalized_elements.append(item)

    vb_parsed = parse_viewbox(viewbox)
    if vb_parsed is not None:
        # If width/height were left at default 512 while a non-512 viewBox was provided, match the viewBox aspect/size
        if width is None or (width == 512 and height in (None, 512) and (vb_parsed[2] != 512 or vb_parsed[3] != 512)):
            width = int(vb_parsed[2]) if vb_parsed[2] == int(vb_parsed[2]) else vb_parsed[2]
            height = int(vb_parsed[3]) if vb_parsed[3] == int(vb_parsed[3]) else vb_parsed[3]

    w_final = width if width is not None else 512
    h_final = height if height is not None else 512
    vb = viewbox or f"0 0 {w_final} {h_final}"
    vb_parsed = parse_viewbox(vb) or (0.0, 0.0, float(w_final), float(h_final))

    root = ET.Element(
        f"{{{SVG_NS}}}svg",
        {
            "width": str(w_final),
            "height": str(h_final),
            "viewBox": vb,
            "fill": "none",
        },
    )
    if title:
        t_el = ET.SubElement(root, f"{{{SVG_NS}}}title")
        t_el.text = title
    if desc:
        d_el = ET.SubElement(root, f"{{{SVG_NS}}}desc")
        d_el.text = desc

    if background:
        ET.SubElement(
            root,
            f"{{{SVG_NS}}}rect",
            {
                "id": "background",
                "x": str(vb_parsed[0]),
                "y": str(vb_parsed[1]),
                "width": str(vb_parsed[2]),
                "height": str(vb_parsed[3]),
                "fill": background,
            },
        )

    for item in normalized_elements:
        _append_declarative_element(root, item)

    if raw_body and raw_body.strip():
        body_clean = sanitize_svg_xml_text(raw_body, is_fragment=True)
        if body_clean:
            if body_clean.startswith("<svg"):
                parsed_root = parse_xml_tolerant(body_clean, is_fragment=False)
                if viewbox is None and "viewBox" in parsed_root.attrib:
                    root.set("viewBox", parsed_root.attrib["viewBox"])
                for child in list(parsed_root):
                    root.append(child)
            else:
                wrapped = f'<g xmlns="{SVG_NS}" xmlns:xlink="{XLINK_NS}">{body_clean}</g>'
                parsed_group = parse_xml_tolerant(wrapped, is_fragment=True)
                for child in list(parsed_group):
                    if _local_name(child.tag) == "svg":
                        if viewbox is None and "viewBox" in child.attrib:
                            root.set("viewBox", child.attrib["viewBox"])
                        for grandchild in list(child):
                            root.append(grandchild)
                    else:
                        root.append(child)

    ET.indent(root, space="  ")
    svg_xml = ET.tostring(root, encoding="unicode", xml_declaration=False)

    if output_path is not None:
        out = Path(output_path)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(svg_xml + "\n", encoding="utf-8")
    return svg_xml


def _append_declarative_element(parent: ET.Element, spec: dict[str, Any]) -> ET.Element | None:
    tag, text, children, attrs = _unpack_element_spec(spec)
    if tag == "defs" and not children and not text:
        return None
    if tag == "rect" and not attrs and not children:
        return None
    elem = ET.SubElement(parent, f"{{{SVG_NS}}}{tag}", attrs)
    if text is not None:
        elem.text = str(text)
    for child in children:
        _append_declarative_element(elem, child)
    return elem


def edit_svg_element(
    source: str | Path,
    *,
    target_id: str | None = None,
    target_tag: str | None = None,
    action: str = "update",  # "update" | "delete" | "append" | "fit_viewbox"
    attributes: dict[str, Any] | str | None = None,
    text_content: str | None = None,
    new_element: dict[str, Any] | str | None = None,
    padding: float = 8.0,
    output_path: str | Path | None = None,
) -> str:
    """Programmatically mutate an SVG document without regex corruption."""
    svg_text = load_svg_string(source)
    root = parse_xml_tolerant(svg_text, is_fragment=False)
    target_id = _clean_opt_str(target_id)
    target_tag = _clean_opt_str(target_tag)
    act = (action or "update").strip().lower()
    if act == "edit":
        act = "update"
    attrs_dict = _coerce_dict_arg(attributes)

    if act == "fit_viewbox":
        report = analyze_svg(svg_text)
        if report.computed_content_bbox:
            b = report.computed_content_bbox
            min_x = round(b["min_x"] - padding, 2)
            min_y = round(b["min_y"] - padding, 2)
            w = round(max(1.0, b["width"] + 2 * padding), 2)
            h = round(max(1.0, b["height"] + 2 * padding), 2)
            root.set("viewBox", f"{min_x} {min_y} {w} {h}")
            root.set("width", str(w))
            root.set("height", str(h))
    elif act == "append":
        if new_element is None:
            raise ValueError("new_element dictionary or XML snippet is required when action='append'.")
        target_parent = root
        if target_id:
            found = next((el for el in root.iter() if el.attrib.get("id") == target_id), None)
            if found is None:
                raise KeyError(f"No SVG element found with id='{target_id}'.")
            target_parent = found
        if isinstance(new_element, str) and new_element.lstrip().startswith("<"):
            frag = sanitize_svg_xml_text(new_element, is_fragment=True)
            wrapped = f'<g xmlns="{SVG_NS}" xmlns:xlink="{XLINK_NS}">{frag}</g>'
            parsed_grp = parse_xml_tolerant(wrapped, is_fragment=True)
            for child in list(parsed_grp):
                target_parent.append(child)
        else:
            coerced_new = _coerce_dict_arg(new_element)
            if coerced_new is None:
                raise ValueError("new_element must be a dict, JSON object string, or XML element snippet.")
            _append_declarative_element(target_parent, coerced_new)
    elif act == "delete":
        removed = 0
        for parent in root.iter():
            for child in list(parent):
                match_id = target_id is not None and child.attrib.get("id") == target_id
                match_tag = target_tag is not None and _local_name(child.tag) == target_tag
                if match_id or match_tag:
                    parent.remove(child)
                    removed += 1
        if removed == 0:
            raise KeyError(f"No matching element found to delete (id={target_id!r}, tag={target_tag!r}).")
    elif act == "update":
        matched = 0
        for el in root.iter():
            match_id = target_id is not None and el.attrib.get("id") == target_id
            match_tag = target_tag is not None and _local_name(el.tag) == target_tag
            match_root = target_id is None and target_tag is None and el is root
            if match_id or match_tag or match_root:
                matched += 1
                for k, v in (attrs_dict or {}).items():
                    attr_name = str(k)
                    if v is None:
                        el.attrib.pop(attr_name, None)
                    else:
                        el.set(attr_name, str(v))
                if text_content is not None:
                    el.text = text_content
        if matched == 0:
            raise KeyError(f"No matching element found to update (id={target_id!r}, tag={target_tag!r}).")
    else:
        raise ValueError(f"Unsupported SVG edit action: {action!r}")

    ET.indent(root, space="  ")
    updated_xml = ET.tostring(root, encoding="unicode", xml_declaration=False)
    out = output_path or (source if isinstance(source, Path) or (isinstance(source, str) and not source.lstrip().startswith("<") and Path(source).is_file()) else None)
    if out is not None:
        Path(out).write_text(updated_xml + "\n", encoding="utf-8")
    return updated_xml


def optimize_svg(
    source: str | Path,
    *,
    precision: int = 2,
    remove_unused_defs: bool = True,
    minify: bool = False,
    output_path: str | Path | None = None,
) -> dict[str, Any]:
    """Optimize an SVG document: upgrade xlink:href -> href, round floats, prune unused defs, and format/minify."""
    svg_text = load_svg_string(source)
    original_bytes = len(svg_text.encode("utf-8"))
    report = analyze_svg(svg_text)
    root = parse_xml_tolerant(svg_text, is_fragment=False)

    if remove_unused_defs and report.unused_defs_ids:
        unused = set(report.unused_defs_ids)
        for parent in root.iter():
            if _local_name(parent.tag) == "defs":
                for child in list(parent):
                    if child.attrib.get("id") in unused:
                        parent.remove(child)

    float_re = re.compile(r"[+-]?(?:\d+\.\d+|\.\d+)(?:[eE][+-]?\d+)?")

    def _round_match(m: re.Match[str]) -> str:
        val = round(float(m.group(0)), precision)
        if math.isfinite(val) and val == int(val):
            return str(int(val))
        return f"{val:.{precision}f}".rstrip("0").rstrip(".")

    for el in root.iter():
        # Upgrade deprecated xlink:href to SVG 2 href
        xlink_key = f"{{{XLINK_NS}}}href"
        if xlink_key in el.attrib:
            val = el.attrib.pop(xlink_key)
            if "href" not in el.attrib:
                el.set("href", val)
        for k, v in list(el.attrib.items()):
            local_k = _local_name(k)
            if local_k in ("d", "points", "viewBox", "x", "y", "cx", "cy", "r", "rx", "ry", "width", "height", "x1", "y1", "x2", "y2"):
                el.set(k, float_re.sub(_round_match, v))

    if not minify:
        ET.indent(root, space="  ")
    optimized_xml = ET.tostring(root, encoding="unicode", xml_declaration=False)
    if minify:
        optimized_xml = re.sub(r">\s+<", "><", optimized_xml).strip()

    optimized_bytes = len(optimized_xml.encode("utf-8"))
    if output_path is not None:
        Path(output_path).write_text(optimized_xml + ("\n" if not minify else ""), encoding="utf-8")

    return {
        "svg": optimized_xml,
        "original_bytes": original_bytes,
        "optimized_bytes": optimized_bytes,
        "saved_bytes": original_bytes - optimized_bytes,
        "removed_unused_defs": report.unused_defs_ids if remove_unused_defs else [],
    }
