"""Chroma Canon — Standards-Governed Universal Imaging & Agentic SVG Studio."""

from __future__ import annotations

from chroma_canon.code_puppy_plugin import (
    TOOL_NAMES,
    build_pax_plugin_class,
    get_toolset,
    install_into_code_puppy,
    register_legacy_callbacks,
    register_tools_on_target,
)
from chroma_canon.raster_engine import (
    convert_image,
    create_image,
    edit_image,
    inspect_image,
    open_any_image_as_pil,
    render_svg_to_png_bytes,
    trace_raster_to_svg,
)
from chroma_canon.standards import (
    FORMAT_STANDARDS_REGISTRY,
    FormatStandardSpec,
    StandardFinding,
    StandardValidationReport,
    detect_format_from_bytes,
    get_standard_spec,
    validate_against_standard,
)
from chroma_canon.svg_engine import (
    BoundingBox,
    SvgAnalysisReport,
    SvgElementSummary,
    analyze_svg,
    create_svg,
    edit_svg_element,
    optimize_svg,
    parse_and_validate_path_d,
    parse_viewbox,
)
from chroma_canon.visual_feedback import (
    emit_inline_terminal_png,
    render_svg_visual_feedback,
    visual_diff,
)

__version__ = "0.1.0"

__all__ = [
    "BoundingBox",
    "FORMAT_STANDARDS_REGISTRY",
    "FormatStandardSpec",
    "StandardFinding",
    "StandardValidationReport",
    "SvgAnalysisReport",
    "SvgElementSummary",
    "TOOL_NAMES",
    "__version__",
    "analyze_svg",
    "build_pax_plugin_class",
    "convert_image",
    "create_image",
    "create_svg",
    "detect_format_from_bytes",
    "edit_image",
    "edit_svg_element",
    "emit_inline_terminal_png",
    "get_standard_spec",
    "get_toolset",
    "inspect_image",
    "install_into_code_puppy",
    "open_any_image_as_pil",
    "optimize_svg",
    "parse_and_validate_path_d",
    "parse_viewbox",
    "register_legacy_callbacks",
    "register_tools_on_target",
    "render_svg_to_png_bytes",
    "render_svg_visual_feedback",
    "trace_raster_to_svg",
    "validate_against_standard",
    "visual_diff",
]
