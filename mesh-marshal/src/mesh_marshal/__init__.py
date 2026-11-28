"""Mesh Marshal — Standards-Governed 3D Mesh, CAD & Hardware Spatial Validator & 4-View Orthographic Studio."""

from __future__ import annotations

from mesh_marshal.code_puppy_plugin import (
    TOOL_NAMES,
    get_toolset,
    install_into_code_puppy,
    mesh_analyze_topology,
    mesh_convert,
    mesh_create_primitive,
    mesh_render_views,
    mesh_standards_info,
    mesh_validate,
)
from mesh_marshal.engine import (
    MeshData,
    MeshTopologyReport,
    analyze_mesh_topology,
    build_primitive_mesh_data,
    convert_mesh,
    create_primitive_mesh,
    load_mesh,
    save_mesh,
)
from mesh_marshal.standards import (
    SPATIAL_STANDARDS_REGISTRY,
    SpatialFinding,
    SpatialStandardSpec,
    SpatialValidationReport,
    detect_spatial_format,
    get_standard_spec,
    validate_against_standard,
)
from mesh_marshal.visual_feedback import render_mesh_contact_sheet

__version__ = "0.1.0"

__all__ = [
    "__version__",
    "MeshData",
    "MeshTopologyReport",
    "SPATIAL_STANDARDS_REGISTRY",
    "SpatialFinding",
    "SpatialStandardSpec",
    "SpatialValidationReport",
    "TOOL_NAMES",
    "analyze_mesh_topology",
    "build_primitive_mesh_data",
    "convert_mesh",
    "create_primitive_mesh",
    "detect_spatial_format",
    "get_standard_spec",
    "get_toolset",
    "install_into_code_puppy",
    "load_mesh",
    "mesh_analyze_topology",
    "mesh_convert",
    "mesh_create_primitive",
    "mesh_render_views",
    "mesh_standards_info",
    "mesh_validate",
    "render_mesh_contact_sheet",
    "save_mesh",
    "validate_against_standard",
]
