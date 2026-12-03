"""Code Puppy, Universal Constructor & pydantic-ai Toolset for Mesh Marshal.

Exposes 6 agentic tools:
1. `mesh_render_views`     — Renders a 4-panel orthographic (`FRONT-XY`, `RIGHT-ZY`, `TOP-XZ`) + normal-shaded isometric 3D contact sheet PNG.
2. `mesh_create_primitive` — Generates clean watertight manifold 3D meshes (`cube`, `pyramid`, `cylinder`, `octahedron`, `grid`) and returns the 4-view visual preview.
3. `mesh_analyze_topology` — Computes 3D bounding box, volume, surface area, Euler V-E+F, boundary edges, and non-manifold edges.
4. `mesh_validate`         — Validates `.gltf`, `.glb`, `.obj`, `.stl`, `.3mf`, `.usda`, `.step`/`.stp`, and `.gbr` against their organizing body specs.
5. `mesh_convert`          — Converts across `.obj`, `.stl`, `.gltf`, `.glb`, `.3mf`, and `.usda` while validating output compliance.
6. `mesh_standards_info`   — Queries organizing body, standard IDs, coordinate system, and structural rules for any supported 3D/CAD/PCB format.
"""

from __future__ import annotations

import json
import shlex
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

from mesh_marshal.engine import (
    analyze_mesh_topology,
    convert_mesh,
    create_primitive_mesh,
)
from mesh_marshal.standards import (
    SPATIAL_STANDARDS_REGISTRY,
    get_standard_spec,
    validate_against_standard,
)
from mesh_marshal.visual_feedback import render_mesh_contact_sheet

TOOL_NAMES: tuple[str, ...] = (
    "mesh_render_views",
    "mesh_create_primitive",
    "mesh_analyze_topology",
    "mesh_validate",
    "mesh_convert",
    "mesh_standards_info",
)

AGENT_SYSTEM_PROMPT = (
    "You have access to Mesh Marshal (`mesh_*` tools), a standards-governed 3D mesh, CAD, and hardware "
    "spatial validation and visual-feedback studio. Whenever you create, convert, or inspect a 3D mesh "
    "(`.obj`, `.stl`, `.gltf`, `.glb`, `.3mf`, `.usda`), use `mesh_render_views` or `mesh_create_primitive` "
    "to inspect the 4-panel orthographic + normal-shaded isometric contact sheet PNG and verify manifold "
    "watertightness, orientation, and bounding-box dimensions."
)


def _to_json_safe(value: Any) -> Any:
    """Normalize any tool return payload into pure JSON-safe primitives for Pydantic & pydantic-ai contract stability."""
    try:
        from pydantic_core import to_jsonable_python

        return to_jsonable_python(value, fallback=str)
    except Exception:  # noqa: BLE001
        if isinstance(value, dict):
            return {str(k): _to_json_safe(v) for k, v in value.items()}
        if isinstance(value, (list, tuple, set)):
            return [_to_json_safe(v) for v in value]
        if isinstance(value, Path):
            return str(value)
        if hasattr(value, "model_dump"):
            return _to_json_safe(value.model_dump(mode="json"))
        return value


def _build_tool_error(tool_name: str, exc: BaseException) -> dict[str, Any]:
    """Build a contract-stable, LLM-actionable error response so pydantic-ai never aborts the agent turn."""
    msg = str(exc).strip() or type(exc).__name__
    return {
        "ok": False,
        "success": False,
        "valid": False,
        "tool": tool_name,
        "error_type": type(exc).__name__,
        "error": msg,
        "hint": "Check the 3D mesh/CAD/Gerber path, primitive name, and format parameters, then retry.",
    }


def _compact_topology_for_agent(payload: dict[str, Any]) -> dict[str, Any]:
    """Keep defect_edges list compact for LLM context efficiency."""
    out = dict(payload)
    topo = out.get("topology")
    if isinstance(topo, dict):
        topo_copy = dict(topo)
        defects = topo_copy.get("defect_edges") or []
        if len(defects) > 32:
            topo_copy["defect_edges"] = defects[:32]
            topo_copy["defect_edges_truncated_from"] = len(defects)
        out["topology"] = topo_copy
    return _to_json_safe(out)


def _wrap_vision_return(summary_dict: dict[str, Any], png_bytes: bytes | None) -> Any:
    """Wrap tool output in `pydantic_ai.ToolReturn` with `BinaryContent(media_type='image/png')` when available."""
    summary_dict = _compact_topology_for_agent(summary_dict)
    if png_bytes is None:
        return summary_dict
    try:
        from pydantic_ai import BinaryContent, ToolReturn

        light_meta = {
            k: summary_dict[k]
            for k in ("ok", "valid", "format_id", "path", "output_path", "width", "height")
            if k in summary_dict
        }
        return ToolReturn(
            return_value=summary_dict,
            content=[BinaryContent(data=png_bytes, media_type="image/png")],
            metadata=light_meta,
        )
    except ImportError:
        fallback = dict(summary_dict)
        fallback["png_byte_length"] = len(png_bytes)
        return fallback


# ---------------------------------------------------------------------------
# Pure Tool Functions
# ---------------------------------------------------------------------------


def mesh_render_views(
    source_path: str,
    width: int | float = 960,
    height: int | float = 720,
    save_preview_path: str | None = None,
) -> Any:
    """Render a 3D mesh (`.obj`, `.stl`, `.gltf`, `.glb`, `.3mf`, `.usda`) into a 4-panel orthographic + normal-shaded isometric PNG contact sheet with topology telemetry."""
    try:
        fb = render_mesh_contact_sheet(
            source_path,
            width=int(round(float(width or 960))),
            height=int(round(float(height or 720))),
            save_preview_path=save_preview_path,
        )
        png_bytes = fb.pop("png_bytes")
        return _wrap_vision_return(fb, png_bytes)
    except Exception as exc:  # noqa: BLE001
        return _build_tool_error("mesh_render_views", exc)


def mesh_create_primitive(
    output_path: str,
    primitive: str = "cube",
    size: float = 2.0,
    segments: int | float = 16,
    ascii_stl: bool = False,
    include_visual_preview: bool = True,
) -> Any:
    """Create a watertight manifold 3D primitive (`cube`, `pyramid`, `cylinder`, `octahedron`, or `grid`) in `.obj`, `.stl`, `.gltf`, `.glb`, `.3mf`, or `.usda` and return its 4-panel contact sheet preview."""
    try:
        created = create_primitive_mesh(
            output_path,
            primitive=primitive,
            size=float(size or 2.0),
            segments=max(3, int(round(float(segments or 16)))),
            ascii_stl=ascii_stl,
        )
        if not include_visual_preview:
            return _compact_topology_for_agent(created)
        fb = render_mesh_contact_sheet(output_path)
        png_bytes = fb.pop("png_bytes")
        created["contact_sheet"] = {
            "width": fb["width"],
            "height": fb["height"],
            "panels": fb["panels"],
            "render_time_ms": fb["render_time_ms"],
        }
        return _wrap_vision_return(created, png_bytes)
    except Exception as exc:  # noqa: BLE001
        return _build_tool_error("mesh_create_primitive", exc)


def mesh_analyze_topology(source_path: str) -> dict[str, Any]:
    """Compute vertex/triangle/edge counts, 3D bounding box, surface area, signed volume, Euler characteristic V-E+F, watertight/manifold edge health, and normal consistency."""
    try:
        report = analyze_mesh_topology(source_path)
        data = report.model_dump()
        if len(data.get("defect_edges", [])) > 32:
            total = len(data["defect_edges"])
            data["defect_edges"] = data["defect_edges"][:32]
            data["defect_edges_truncated_from"] = total
        return _to_json_safe(data)
    except Exception as exc:  # noqa: BLE001
        return _build_tool_error("mesh_analyze_topology", exc)


def mesh_validate(
    source_path: str,
    format_id: str | None = None,
) -> dict[str, Any]:
    """Validate any 3D mesh, CAD, or PCB manufacturing file (`GLTF`/`GLB`, `OBJ`, `STL`, `THREE_MF`, `USD`, `STEP`, `GERBER`) against its governing specification."""
    try:
        report = validate_against_standard(source_path, format_id=format_id)
        return _to_json_safe(report.model_dump())
    except Exception as exc:  # noqa: BLE001
        return _build_tool_error("mesh_validate", exc)


def mesh_convert(
    source_path: str,
    output_path: str,
    ascii_stl: bool = False,
) -> dict[str, Any]:
    """Translate between `.obj`, `.stl` (binary or ASCII), `.gltf`, `.glb`, `.3mf`, and `.usda` while verifying governing standard compliance."""
    try:
        res = convert_mesh(source_path, output_path, ascii_stl=ascii_stl)
        return _compact_topology_for_agent(res)
    except Exception as exc:  # noqa: BLE001
        return _build_tool_error("mesh_convert", exc)


def mesh_standards_info(format_id: str | None = None) -> dict[str, Any]:
    """Query organizing body, standard IDs, coordinate system, and validation rules for one or all 7 spatial/CAD/PCB formats."""
    try:
        if format_id:
            spec = get_standard_spec(format_id)
            if spec is None:
                return {
                    "found": False,
                    "error": f"Unknown spatial format '{format_id}'.",
                    "available_formats": sorted(SPATIAL_STANDARDS_REGISTRY.keys()),
                }
            return _to_json_safe({"found": True, "standard": spec.to_dict()})
        return _to_json_safe(
            {
                "count": len(SPATIAL_STANDARDS_REGISTRY),
                "standards": {k: v.to_dict() for k, v in SPATIAL_STANDARDS_REGISTRY.items()},
            }
        )
    except Exception as exc:  # noqa: BLE001
        return _build_tool_error("mesh_standards_info", exc)


def register_tools_on_target(target: Any) -> dict[str, Callable[..., Any]]:
    """Register all 6 Mesh Marshal tools on a `pydantic_ai.Agent` or `FunctionToolset`."""
    vision_tools = {
        "mesh_render_views": mesh_render_views,
        "mesh_create_primitive": mesh_create_primitive,
    }
    plain_tools = {
        "mesh_analyze_topology": mesh_analyze_topology,
        "mesh_validate": mesh_validate,
        "mesh_convert": mesh_convert,
        "mesh_standards_info": mesh_standards_info,
    }
    registered: dict[str, Callable[..., Any]] = {}
    for name, fn in vision_tools.items():
        decorated = target.tool_plain(name=name, metadata={"code_mode_native": True})(fn)
        registered[name] = decorated
    for name, fn in plain_tools.items():
        decorated = target.tool_plain(name=name)(fn)
        registered[name] = decorated
    return registered


class _FallbackFunctionToolset:
    """Lightweight FunctionToolset shim when `pydantic_ai` is not installed in the current environment."""

    def __init__(self, *, id: str = "mesh_marshal") -> None:
        self.id = id
        self.tools: dict[str, Callable[..., Any]] = {}
        self.tool_metadata: dict[str, dict[str, Any]] = {}

    def tool_plain(
        self,
        *,
        name: str | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> Callable[[Callable[..., Any]], Callable[..., Any]]:
        def _decorator(fn: Callable[..., Any]) -> Callable[..., Any]:
            t_name = name or fn.__name__
            self.tools[t_name] = fn
            if metadata is not None:
                self.tool_metadata[t_name] = dict(metadata)
            return fn

        return _decorator


def get_toolset() -> Any:
    """Return a `pydantic_ai.toolsets.FunctionToolset(id='mesh_marshal')` with all 6 spatial tools registered."""
    try:
        from pydantic_ai.toolsets import FunctionToolset

        ft: Any = FunctionToolset(id="mesh_marshal")
    except ImportError:
        ft = _FallbackFunctionToolset(id="mesh_marshal")
    register_tools_on_target(ft)
    return ft


def handle_mesh_command(args: Sequence[str]) -> str:
    """Handle `/mesh [render|topology|validate|create|convert|standards]` slash command."""
    if not args:
        return (
            "Mesh Marshal 3D & CAD Commands:\n"
            "  /mesh render <path> [out.png]     Render 4-panel orthographic + normal-shaded isometric contact sheet\n"
            "  /mesh topology <path>             Compute manifold/watertightness, Euler V-E+F, volume & 3D bbox\n"
            "  /mesh validate <path>             Validate GLTF/GLB, OBJ, STL, 3MF, USDA, STEP, or Gerber RS-274X\n"
            "  /mesh create <prim> <out_path>    Create watertight primitive (cube, pyramid, cylinder, octahedron, grid)\n"
            "  /mesh convert <src> <dst>         Convert between .obj, .stl, .gltf, .glb, .3mf, and .usda\n"
            "  /mesh standards [format_id]       Inspect governing body specifications"
        )
    sub = args[0].lower()
    if sub == "standards":
        fmt = args[1] if len(args) > 1 else None
        return json.dumps(mesh_standards_info(fmt), indent=2)
    if sub == "validate" and len(args) >= 2:
        return json.dumps(mesh_validate(args[1]), indent=2)
    if sub == "topology" and len(args) >= 2:
        return json.dumps(mesh_analyze_topology(args[1]), indent=2)
    if sub == "render" and len(args) >= 2:
        out_png = args[2] if len(args) >= 3 else str(Path(args[1]).with_suffix(".contact_sheet.png"))
        fb = render_mesh_contact_sheet(args[1], save_preview_path=out_png)
        fb.pop("png_bytes", None)
        return json.dumps(_compact_topology_for_agent(fb), indent=2)
    if sub == "create" and len(args) >= 3:
        res = create_primitive_mesh(args[2], primitive=args[1])
        return json.dumps(_compact_topology_for_agent(res), indent=2)
    if sub == "convert" and len(args) >= 3:
        res = convert_mesh(args[1], args[2])
        return json.dumps(_compact_topology_for_agent(res), indent=2)
    return "Invalid `/mesh` arguments. Run `/mesh` for usage."


def register_legacy_callbacks() -> bool:
    """Register Mesh Marshal tools and `/mesh` slash command with Code Puppy's callback system."""
    try:
        from code_puppy.callbacks import register_callback
    except ImportError:
        return False

    def _register_tools() -> list[dict[str, Any]]:
        single_registrars: list[dict[str, Any]] = []
        all_fns = {
            "mesh_render_views": (mesh_render_views, True),
            "mesh_create_primitive": (mesh_create_primitive, True),
            "mesh_analyze_topology": (mesh_analyze_topology, False),
            "mesh_validate": (mesh_validate, False),
            "mesh_convert": (mesh_convert, False),
            "mesh_standards_info": (mesh_standards_info, False),
        }
        for name, (fn, is_vision) in all_fns.items():

            def _bind(t_name: str, t_fn: Callable[..., Any], native: bool) -> Callable[[Any], Any]:
                def _register_one(target: Any) -> Any:
                    if native:
                        return target.tool_plain(name=t_name, metadata={"code_mode_native": True})(t_fn)
                    return target.tool_plain(name=t_name)(t_fn)

                return _register_one

            single_registrars.append({"name": name, "register_func": _bind(name, fn, is_vision)})
        return single_registrars

    def _register_agent_tools(agent_name: str | None = None) -> list[str]:
        del agent_name
        return list(TOOL_NAMES)

    def _load_prompt() -> str:
        return AGENT_SYSTEM_PROMPT

    def _custom_help() -> list[tuple[str, str]]:
        return [
            ("mesh", "狸 3D mesh, CAD & Gerber validator + 4-view orthographic studio"),
        ]

    def _emit_info(text: str) -> None:
        try:
            from code_puppy import messaging

            emit = getattr(messaging, "emit_info", None)
            if callable(emit):
                emit(text)
                return
        except Exception:
            pass
        print(text)

    def _custom_command(command: str, name: str) -> bool | None:
        if name != "mesh":
            return None
        try:
            tokens = shlex.split(command) if command.strip() else []
        except ValueError as exc:
            _emit_info(f"Invalid command quoting: {exc}")
            return True
        rest = tokens[1:] if tokens and tokens[0].lstrip("/") == name else tokens
        _emit_info(handle_mesh_command(rest))
        return True

    register_callback("register_tools", _register_tools)
    register_callback("register_agent_tools", _register_agent_tools)
    register_callback("load_prompt", _load_prompt)
    register_callback("custom_command_help", _custom_help)
    register_callback("custom_command", _custom_command)
    return True


def install_into_code_puppy(
    target_dir: str | Path | None = None,
    *,
    also_install_plugin_bridge: bool = False,
) -> dict[str, Any]:
    """Generate the `mesh_marshal.py` Universal Constructor (`bento` namespace) tool for Code Puppy."""
    pkg_dir = Path(__file__).resolve().parent
    repo_src = str(pkg_dir.parent)
    workspace_root = pkg_dir.parent.parent.parent
    venv_site = str(workspace_root / ".venv" / "Lib" / "site-packages")

    if target_dir is not None:
        bento_tools_dir = Path(target_dir)
    else:
        bento_tools_dir = Path.home() / ".code_puppy" / "tools" / "bento"

    bento_tools_dir.mkdir(parents=True, exist_ok=True)

    uc_code = f'''from __future__ import annotations

import sys
from pathlib import Path
from typing import Any

TOOL_META = {{
    "name": "mesh_marshal",
    "namespace": "bento",
    "description": (
        "Standards-governed 3D mesh, CAD & hardware spatial validator, manifold topology analyzer, "
        "any-to-any converter (.obj, .stl, .gltf, .glb, .3mf, .usda), and 4-panel orthographic + "
        "normal-shaded isometric contact-sheet renderer (actions: standards, validate, topology, "
        "create_primitive, convert, render_views)."
    ),
    "enabled": True,
    "version": "0.1.0",
    "author": "tanukura",
    "created_at": "2026-11-26T07:00:00",
}}

_MESH_SRC = {repo_src!r}
_MESH_SITE = {venv_site!r}
if _MESH_SRC not in sys.path and Path(_MESH_SRC).exists():
    sys.path.insert(0, _MESH_SRC)
if _MESH_SITE not in sys.path and Path(_MESH_SITE).exists():
    sys.path.append(_MESH_SITE)


def mesh_marshal(
    action: str = "standards",
    source_path: str = "",
    output_path: str = "",
    format_id: str = "",
    primitive: str = "cube",
    size: float = 2.0,
    segments: int = 16,
    ascii_stl: bool = False,
    width: int = 960,
    height: int = 720,
) -> dict[str, Any]:
    """Run any Mesh Marshal 3D mesh, CAD, PCB Gerber, or 4-view orthographic visual-feedback operation.

    Args:
        action: One of "standards", "validate", "topology", "create_primitive", "convert", "render_views".
        source_path: Path to input 3D mesh, CAD (.step/.stp), or Gerber (.gbr) file.
        output_path: Output path for created mesh, converted mesh, or rendered 4-panel PNG contact sheet.
        format_id: Optional format ID ("GLTF", "GLB", "OBJ", "STL", "THREE_MF", "USD", "STEP", "GERBER").
        primitive: Primitive shape for "create_primitive" ("cube", "pyramid", "cylinder", "octahedron", "grid").
        size: Characteristic spatial size for "create_primitive" (default 2.0).
        segments: Radial or grid subdivision count for "create_primitive" (default 16).
        ascii_stl: Emit ASCII STL instead of binary STL when saving `.stl`.
        width: Contact sheet PNG width in pixels (default 960).
        height: Contact sheet PNG height in pixels (default 720).
    """
    from mesh_marshal.code_puppy_plugin import (
        _build_tool_error,
        _compact_topology_for_agent,
        mesh_analyze_topology,
        mesh_convert,
        mesh_standards_info,
        mesh_validate,
    )
    from mesh_marshal.engine import create_primitive_mesh
    from mesh_marshal.visual_feedback import render_mesh_contact_sheet

    try:
        act = action.strip().lower()
        if act == "standards":
            return mesh_standards_info(format_id or None)
        if act == "validate":
            return mesh_validate(source_path, format_id=format_id or None)
        if act == "topology":
            return mesh_analyze_topology(source_path)
        if act in ("create", "create_primitive"):
            target = output_path or source_path
            res = create_primitive_mesh(
                target,
                primitive=primitive,
                size=size,
                segments=segments,
                ascii_stl=ascii_stl,
            )
            return _compact_topology_for_agent(res)
        if act == "convert":
            return mesh_convert(source_path, output_path, ascii_stl=ascii_stl)
        if act in ("render", "render_views"):
            fb = render_mesh_contact_sheet(
                source_path,
                width=width,
                height=height,
                save_preview_path=output_path or None,
            )
            fb.pop("png_bytes", None)
            return _compact_topology_for_agent(fb)
        return {{"ok": False, "error": f"Unknown mesh_marshal action {{action!r}}"}}
    except Exception as exc:  # noqa: BLE001
        return _build_tool_error("mesh_marshal", exc)
'''

    dest_file = bento_tools_dir / "mesh_marshal.py"
    dest_file.write_text(uc_code, encoding="utf-8")
    written_tools = [str(dest_file.resolve())]

    if target_dir is None:
        uc_bento_dir = Path.home() / ".code_puppy" / "plugins" / "universal_constructor" / "bento"
        uc_bento_dir.mkdir(parents=True, exist_ok=True)
        mirror_file = uc_bento_dir / "mesh_marshal.py"
        mirror_file.write_text(uc_code, encoding="utf-8")
        written_tools.append(str(mirror_file.resolve()))

    plugin_dir_str: str | None = None
    if also_install_plugin_bridge and target_dir is None:
        plugin_dir = Path.home() / ".code_puppy" / "plugins" / "mesh_marshal"
        plugin_dir.mkdir(parents=True, exist_ok=True)
        (plugin_dir / "__init__.py").write_text('"""Mesh Marshal Code Puppy Plugin."""\n', encoding="utf-8")
        (plugin_dir / "register_callbacks.py").write_text(
            f'"""Auto-generated Code Puppy bridge for Mesh Marshal."""\n'
            f"import sys\nfrom pathlib import Path\n"
            f"_SRC = {repo_src!r}\n"
            f"if _SRC not in sys.path and Path(_SRC).exists():\n"
            f"    sys.path.insert(0, _SRC)\n"
            f"from mesh_marshal.code_puppy_plugin import register_legacy_callbacks\n"
            f"register_legacy_callbacks()\n",
            encoding="utf-8",
        )
        plugin_dir_str = str(plugin_dir.resolve())

    return {
        "installed": True,
        "bento_tools_dir": str(bento_tools_dir.resolve()),
        "uc_tools_installed": written_tools,
        "plugin_bridge_dir": plugin_dir_str,
        "mesh_marshal_src": repo_src,
    }
