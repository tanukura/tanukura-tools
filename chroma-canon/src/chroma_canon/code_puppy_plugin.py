"""Code Puppy & pydantic-ai-pax Plugin for Chroma Canon.

Supports BOTH:
1. Code Puppy 1.0 / `pydantic-ai-pax` native `Plugin` (`ChromaCanonPlugin`)
   - Contributes the `chroma_canon` FunctionToolset capability with `@tool(metadata={"code_mode_native": True})`
     so vision-returning tools deliver `BinaryContent(data=png_bytes, media_type="image/png")` directly to the LLM!
   - Contributes `/svg` and `/image` slash commands.
2. Code Puppy 0.0.x / `legacy_plugins` bridge (`register_callbacks.py` / `register_legacy_callbacks()`)
   - Registers all 10 tools and `/svg` & `/image` slash commands via `code_puppy.callbacks.register_callback`.
"""

from __future__ import annotations

import json
import shlex
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

from chroma_canon.raster_engine import (
    convert_image,
    create_image,
    edit_image,
    inspect_image,
    open_any_image_as_pil,
)
from chroma_canon.standards import (
    FORMAT_STANDARDS_REGISTRY,
    get_standard_spec,
    validate_against_standard,
)
from chroma_canon.svg_engine import (
    analyze_svg,
    create_svg,
    edit_svg_element,
    load_svg_string,
    optimize_svg,
)
from chroma_canon.visual_feedback import render_svg_visual_feedback, visual_diff

TOOL_NAMES: tuple[str, ...] = (
    "svg_render_feedback",
    "svg_create",
    "svg_edit",
    "svg_validate",
    "image_inspect",
    "image_create",
    "image_edit",
    "image_convert",
    "image_visual_diff",
    "image_standards_info",
)

AGENT_SYSTEM_PROMPT = (
    "You have access to Chroma Canon (`svg_*` and `image_*` tools), a standards-governed "
    "universal imaging and W3C SVG 2 visual-feedback studio. Whenever you create or modify "
    "an SVG, use `svg_create`, `svg_edit`, or `svg_render_feedback` (with `grid=True` and "
    "`show_bboxes=True`) so you receive the rendered PNG with an `(x, y)` coordinate grid "
    "and element bounding boxes. Inspect the returned visual preview to verify alignment, "
    "clipping, proportions, and text readability before finishing."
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
        "valid_xml": False,
        "valid_w3c_svg": False,
        "tool": tool_name,
        "error_type": type(exc).__name__,
        "error": msg,
        "hint": (
            "Review the error message above, fix any malformed XML/JSON or missing file paths, "
            "and retry the tool call."
        ),
    }


def _coerce_list_of_dicts(val: list[dict[str, Any]] | dict[str, Any] | str | None) -> list[dict[str, Any]]:
    if val is None:
        return []
    if isinstance(val, dict):
        return [val]
    if isinstance(val, str):
        s = val.strip()
        if not s or s.lower() in ("none", "null"):
            return []
        import ast as _ast

        for loader in (json.loads, _ast.literal_eval):
            try:
                parsed = loader(s)
                if isinstance(parsed, dict):
                    return [parsed]
                if isinstance(parsed, list):
                    return [x for x in parsed if isinstance(x, dict)]
            except Exception:  # noqa: BLE001
                continue
        return []
    if isinstance(val, (list, tuple)):
        return [x for x in val if isinstance(x, dict)]
    return []


def _compact_feedback_for_agent(fb: dict[str, Any]) -> dict[str, Any]:
    """Keep tool return under Code Puppy's 4,000-char spill threshold while preserving all actionable diagnostics."""
    compact = dict(fb)
    analysis = dict(compact.get("analysis") or {})
    elements = analysis.get("elements") or []
    compact_elements = []
    for el in elements[:24]:
        item = {
            k: el[k]
            for k in ("index", "tag", "element_id", "fill", "stroke", "text_content", "bbox", "out_of_viewbox")
            if el.get(k) not in (None, "", [], False)
        }
        compact_elements.append(item)
    analysis["elements"] = compact_elements
    if len(elements) > 24:
        analysis["elements_truncated_from"] = len(elements)
    compact["analysis"] = analysis
    return _to_json_safe(compact)


def _wrap_vision_return(
    summary_dict: dict[str, Any],
    png_bytes: bytes | None,
) -> Any:
    """Wrap tool output in `pydantic_ai.ToolReturn` with `BinaryContent` PNG attachment when available."""
    if "analysis" in summary_dict and isinstance(summary_dict["analysis"], dict):
        summary_dict = _compact_feedback_for_agent(summary_dict)
    else:
        summary_dict = _to_json_safe(summary_dict)
    if png_bytes is None:
        return summary_dict
    try:
        from pydantic_ai import BinaryContent, ToolReturn

        light_meta = {
            k: summary_dict[k]
            for k in ("ok", "valid", "format_id", "width", "height", "output_path", "preview_path")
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
# Pure tool implementations (shared across Pax Plugin, 0.0.x bridge, and tests)
# ---------------------------------------------------------------------------


def tool_svg_render_feedback(
    svg_source: str,
    width: int | float = 768,
    grid: bool = True,
    grid_divisions: int | float = 8,
    show_bboxes: bool = True,
    highlight_ids: list[str] | str | None = None,
    save_preview_path: str | None = None,
    emit_terminal_preview: bool = True,
) -> Any:
    """Render an SVG file or raw `<svg>` string to a PNG image with a `viewBox` coordinate ruler grid and element bounding boxes for visual inspection."""
    try:
        svg_text = load_svg_string(svg_source)
        fb = render_svg_visual_feedback(
            svg_text,
            width=int(round(float(width or 768))),
            grid=grid,
            grid_divisions=int(round(float(grid_divisions or 8))),
            show_bboxes=show_bboxes,
            highlight_ids=highlight_ids,
            save_preview_path=save_preview_path,
            emit_terminal_preview=emit_terminal_preview,
        )
        png_bytes = fb.pop("png_bytes")
        return _wrap_vision_return(fb, png_bytes)
    except Exception as exc:  # noqa: BLE001
        return _build_tool_error("svg_render_feedback", exc)


def tool_svg_create(
    output_path: str,
    width: int | float = 512,
    height: int | float = 512,
    viewbox: str | None = None,
    title: str | None = None,
    desc: str | None = None,
    background: str | None = None,
    elements: list[dict[str, Any]] | dict[str, Any] | str | None = None,
    raw_body: str | None = None,
    grid: bool = True,
    show_bboxes: bool = True,
) -> Any:
    """Create a W3C SVG 2 document from structured elements or raw inner markup, validate it, and return a rendered visual-feedback PNG preview."""
    try:
        svg_xml = create_svg(
            width=width,
            height=height,
            viewbox=viewbox,
            title=title,
            desc=desc,
            background=background,
            elements=elements,
            raw_body=raw_body,
            output_path=output_path,
        )
        fb = render_svg_visual_feedback(
            svg_xml,
            width=768,
            grid=grid,
            show_bboxes=show_bboxes,
        )
        png_bytes = fb.pop("png_bytes")
        fb["output_path"] = str(Path(output_path).resolve())
        return _wrap_vision_return(fb, png_bytes)
    except Exception as exc:  # noqa: BLE001
        return _build_tool_error("svg_create", exc)


def tool_svg_edit(
    source: str,
    action: str = "update",
    target_id: str | None = None,
    target_tag: str | None = None,
    attributes: dict[str, Any] | str | None = None,
    text_content: str | None = None,
    new_element: dict[str, Any] | str | None = None,
    padding: float = 8.0,
    output_path: str | None = None,
    grid: bool = True,
    show_bboxes: bool = True,
) -> Any:
    """Mutate an SVG element (`update`, `append`, `delete`, or `fit_viewbox`) and immediately return the rendered visual-feedback PNG preview."""
    try:
        updated_xml = edit_svg_element(
            source,
            target_id=target_id,
            target_tag=target_tag,
            action=action,
            attributes=attributes,
            text_content=text_content,
            new_element=new_element,
            padding=padding,
            output_path=output_path,
        )
        fb = render_svg_visual_feedback(
            updated_xml,
            width=768,
            grid=grid,
            show_bboxes=show_bboxes,
        )
        png_bytes = fb.pop("png_bytes")
        return _wrap_vision_return(fb, png_bytes)
    except Exception as exc:  # noqa: BLE001
        return _build_tool_error("svg_edit", exc)


def tool_svg_validate(
    svg_source: str,
    optimize: bool = False,
    output_path: str | None = None,
) -> dict[str, Any]:
    """Validate an SVG against W3C SVG 2 / 1.1 & XML 1.0 standards (path BNF grammar, viewBox, broken url(#id) refs, out-of-bounds geometry) and optionally optimize it."""
    try:
        report = analyze_svg(svg_source)
        result = _to_json_safe(report.model_dump())
        if optimize and report.valid_xml:
            opt = optimize_svg(svg_source, output_path=output_path)
            result["optimization"] = _to_json_safe(opt)
        return result
    except Exception as exc:  # noqa: BLE001
        return _build_tool_error("svg_validate", exc)


def tool_image_inspect(
    path: str,
    include_visual_preview: bool = True,
) -> Any:
    """Open and inspect any image file against its organizing body's specification (W3C, ISO/IEC, IETF, AOMedia, CIPA, CompuServe, Adobe, Microsoft), returning structural compliance, metadata, palette, and optional visual preview."""
    try:
        info = _to_json_safe(inspect_image(path))
        if not include_visual_preview:
            return info
        import io

        img, _ = open_any_image_as_pil(path)
        preview = img.convert("RGBA")
        preview.thumbnail((768, 768))
        buf = io.BytesIO()
        preview.save(buf, format="PNG", optimize=True)
        return _wrap_vision_return(info, buf.getvalue())
    except Exception as exc:  # noqa: BLE001
        return _build_tool_error("image_inspect", exc)


def tool_image_create(
    output_path: str,
    width: int | float = 512,
    height: int | float = 512,
    background: str = "#18181B",
    pattern: str = "solid",
    secondary_color: str = "#27272A",
    color_mode: str = "RGBA",
    title: str | None = None,
) -> dict[str, Any]:
    """Create a standards-compliant image in any registered format (`SVG`, `PNG`, `JPEG`, `WEBP`, `AVIF`, `GIF`, `TIFF`, `BMP`, `ICO`, `PDF`, `PPM`, `TGA`)."""
    try:
        return _to_json_safe(
            create_image(
                output_path,
                width=int(round(float(width or 512))),
                height=int(round(float(height or 512))),
                background=background,
                pattern=pattern,
                secondary_color=secondary_color,
                color_mode=color_mode,
                title=title,
            )
        )
    except Exception as exc:  # noqa: BLE001
        return _build_tool_error("image_create", exc)


def tool_image_edit(
    source_path: str,
    operations: list[dict[str, Any]] | dict[str, Any] | str,
    output_path: str | None = None,
    include_visual_preview: bool = True,
) -> Any:
    """Apply a sequence of image operations (`resize`, `crop`, `pad`, `rotate`, `flip`, `adjust`, `filter`, `annotate`, `strip_metadata`) to any image format."""
    try:
        ops_list = _coerce_list_of_dicts(operations)
        res = _to_json_safe(edit_image(source_path, output_path=output_path, operations=ops_list))
        if not include_visual_preview:
            return res
        import io

        img, _ = open_any_image_as_pil(res["path"])
        preview = img.convert("RGBA")
        preview.thumbnail((768, 768))
        buf = io.BytesIO()
        preview.save(buf, format="PNG", optimize=True)
        return _wrap_vision_return(res, buf.getvalue())
    except Exception as exc:  # noqa: BLE001
        return _build_tool_error("image_edit", exc)


def tool_image_convert(
    source_path: str,
    output_path: str,
    width: int | float | None = None,
    height: int | float | None = None,
    quality: int | float = 92,
    background: str = "#FFFFFF",
    svg_trace_mode: str = "vector",
) -> dict[str, Any]:
    """Translate and convert between any vector, raster, icon, or document format (`SVG` <-> `PNG`, `JPEG`, `WEBP`, `AVIF`, `GIF`, `TIFF`, `BMP`, `ICO`, `PDF`, `PPM`, `TGA`)."""
    try:
        return _to_json_safe(
            convert_image(
                source_path,
                output_path,
                width=int(round(float(width))) if width is not None else None,
                height=int(round(float(height))) if height is not None else None,
                quality=int(round(float(quality or 92))),
                background=background,
                svg_trace_mode=svg_trace_mode,
            )
        )
    except Exception as exc:  # noqa: BLE001
        return _build_tool_error("image_convert", exc)


def tool_image_visual_diff(
    image_a: str,
    image_b: str,
    output_path: str | None = None,
    threshold: int | float = 12,
) -> Any:
    """Compare two SVGs or raster images pixel-by-pixel, returning MAE, PSNR (dB), % changed pixels, and a 3-panel diff heatmap PNG."""
    try:
        res = visual_diff(
            image_a,
            image_b,
            output_path=output_path,
            threshold=int(round(float(threshold if threshold is not None else 12))),
        )
        png_bytes = res.pop("png_bytes")
        return _wrap_vision_return(res, png_bytes)
    except Exception as exc:  # noqa: BLE001
        return _build_tool_error("image_visual_diff", exc)


def tool_image_standards_info(format_id: str | None = None) -> dict[str, Any]:
    """Query the governing body, standard IDs, supported color modes, metadata containers, and structural rules for one or all supported image formats."""
    try:
        if format_id:
            spec = get_standard_spec(format_id)
            if spec is None:
                return {
                    "found": False,
                    "error": f"Unknown format '{format_id}'.",
                    "available_formats": sorted(FORMAT_STANDARDS_REGISTRY.keys()),
                }
            return _to_json_safe({"found": True, "standard": spec.to_dict()})
        return _to_json_safe(
            {
                "count": len(FORMAT_STANDARDS_REGISTRY),
                "standards": {k: v.to_dict() for k, v in FORMAT_STANDARDS_REGISTRY.items()},
            }
        )
    except Exception as exc:  # noqa: BLE001
        return _build_tool_error("image_standards_info", exc)


def register_tools_on_target(target: Any) -> dict[str, Callable[..., Any]]:
    """Register all 10 Chroma Canon tools on a `pydantic_ai.Agent` or `FunctionToolset`."""
    vision_tools = {
        "svg_render_feedback": tool_svg_render_feedback,
        "svg_create": tool_svg_create,
        "svg_edit": tool_svg_edit,
        "image_inspect": tool_image_inspect,
        "image_edit": tool_image_edit,
        "image_visual_diff": tool_image_visual_diff,
    }
    plain_tools = {
        "svg_validate": tool_svg_validate,
        "image_create": tool_image_create,
        "image_convert": tool_image_convert,
        "image_standards_info": tool_image_standards_info,
    }
    registered: dict[str, Callable[..., Any]] = {}
    for name, fn in vision_tools.items():
        decorated = target.tool_plain(name=name, metadata={"code_mode_native": True})(fn)
        registered[name] = decorated
    for name, fn in plain_tools.items():
        decorated = target.tool_plain(name=name)(fn)
        registered[name] = decorated
    return registered


# ---------------------------------------------------------------------------
# Slash Command Handlers (`/svg` and `/image`)
# ---------------------------------------------------------------------------


def handle_svg_command(args: Sequence[str]) -> str:
    """Handle `/svg [view|validate|optimize|fit] <path>` slash command in Code Puppy / Pax."""
    if not args:
        return (
            "Chroma Canon SVG Commands:\n"
            "  /svg view <path>      Render SVG with coordinate grid + bounding boxes & emit preview\n"
            "  /svg validate <path>  Validate SVG against W3C SVG 2 / 1.1 & Path BNF grammar\n"
            "  /svg optimize <path>  Optimize SVG (prune unused defs, round floats, upgrade xlink:href)\n"
            "  /svg fit <path>       Auto-fit SVG viewBox to computed content bounding box"
        )
    sub = args[0].lower()
    if len(args) < 2:
        return f"Usage: /svg {sub} <path-to-file.svg>"
    target = args[1]
    try:
        if sub == "view":
            preview_out = str(Path(target).with_suffix(".preview.png"))
            fb = render_svg_visual_feedback(
                target,
                width=768,
                grid=True,
                show_bboxes=True,
                save_preview_path=preview_out,
                emit_terminal_preview=True,
            )
            a = fb["analysis"]
            return (
                f"Rendered {target} -> {preview_out} in {fb['render_time_ms']} ms (resvg)\n"
                f"W3C SVG 2 Valid: {a['valid_w3c_svg']} | Elements: {a['total_elements']} | "
                f"ViewBox: {a['viewbox']} | Content Bounds: {a['computed_content_bbox']}"
            )
        if sub == "validate":
            rep = analyze_svg(target)
            lines = [
                f"W3C SVG 2 Validation for {target}: {'VALID' if rep.valid_w3c_svg else 'INVALID'}",
                f"Elements: {rep.total_elements} | Paths: {rep.path_count} ({rep.total_path_commands} commands) | Palette: {', '.join(rep.color_palette)}",
            ]
            for f in rep.findings:
                lines.append(f"  [{f.severity.upper()}] {f.code} ({f.clause}): {f.message}")
            return "\n".join(lines)
        if sub == "optimize":
            res = optimize_svg(target, output_path=target)
            return (
                f"Optimized {target}: {res['original_bytes']} -> {res['optimized_bytes']} bytes "
                f"(saved {res['saved_bytes']} bytes, removed unused defs: {res['removed_unused_defs']})"
            )
        if sub == "fit":
            edit_svg_element(target, action="fit_viewbox", output_path=target)
            rep = analyze_svg(target)
            return f"Auto-fitted viewBox on {target} -> {rep.viewbox}"
    except Exception as exc:  # noqa: BLE001
        return json.dumps(_build_tool_error(f"svg_{sub}", exc), indent=2)
    return f"Unknown /svg subcommand '{sub}'. Run `/svg` for help."


def handle_image_command(args: Sequence[str]) -> str:
    """Handle `/image [inspect|validate|convert|standards|diff]` slash command in Code Puppy / Pax."""
    if not args:
        return (
            "Chroma Canon Universal Image Commands:\n"
            "  /image inspect <path>         Inspect image structure, standard compliance, Exif/ICC & palette\n"
            "  /image validate <path>        Validate binary structure against organizing body standard\n"
            "  /image convert <src> <dst>    Convert between any supported vector/raster/icon/PDF formats\n"
            "  /image diff <a> <b> [out.png] Compute pixel-level PSNR/MAE diff and heatmap\n"
            "  /image standards [format]     Show organizing body & specification details"
        )
    sub = args[0].lower()
    try:
        if sub == "standards":
            fmt = args[1] if len(args) > 1 else None
            info = tool_image_standards_info(fmt)
            return json.dumps(info, indent=2)
        if sub == "inspect" and len(args) >= 2:
            info = _to_json_safe(inspect_image(args[1]))
            return json.dumps(info, indent=2)
        if sub == "validate" and len(args) >= 2:
            rep = validate_against_standard(args[1])
            return json.dumps(_to_json_safe(rep.model_dump()), indent=2)
        if sub == "convert" and len(args) >= 3:
            res = _to_json_safe(convert_image(args[1], args[2]))
            return json.dumps(res, indent=2)
        if sub == "diff" and len(args) >= 3:
            out = args[3] if len(args) >= 4 else None
            res = visual_diff(args[1], args[2], output_path=out)
            res.pop("png_bytes", None)
            return json.dumps(_to_json_safe(res), indent=2)
    except Exception as exc:  # noqa: BLE001
        return json.dumps(_build_tool_error(f"image_{sub}", exc), indent=2)
    return "Invalid `/image` arguments. Run `/image` for usage."


# ---------------------------------------------------------------------------
# Code Puppy 0.0.x Compatibility Callbacks (`register_callbacks.py` bridge)
# ---------------------------------------------------------------------------

REGISTRARS: dict[str, Callable[[Any], Any]] = {}


def _make_legacy_registrar(tool_name: str) -> Callable[[Any], Any]:
    def _reg(agent_or_toolset: Any) -> Any:
        registered = register_tools_on_target(agent_or_toolset)
        return registered[tool_name]

    return _reg


for _tname in TOOL_NAMES:
    REGISTRARS[_tname] = _make_legacy_registrar(_tname)


def register_legacy_callbacks() -> bool:
    """Register Chroma Canon with Code Puppy's `code_puppy.callbacks` system when running under Code Puppy."""
    try:
        from code_puppy.callbacks import register_callback
    except ImportError:
        return False

    def _register_tools() -> list[dict[str, Any]]:
        single_registrars: list[dict[str, Any]] = []
        vision_set = {
            "svg_render_feedback": tool_svg_render_feedback,
            "svg_create": tool_svg_create,
            "svg_edit": tool_svg_edit,
            "image_inspect": tool_image_inspect,
            "image_edit": tool_image_edit,
            "image_visual_diff": tool_image_visual_diff,
        }
        plain_set = {
            "svg_validate": tool_svg_validate,
            "image_create": tool_image_create,
            "image_convert": tool_image_convert,
            "image_standards_info": tool_image_standards_info,
        }
        for name, fn in {**vision_set, **plain_set}.items():
            is_vision = name in vision_set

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
            ("svg", "狸 W3C SVG 2 visual feedback, validation & optimization (view|validate|optimize|fit)"),
            ("image", "狸 Universal standards-governed image engine (inspect|validate|convert|diff|standards)"),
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
        if name not in ("svg", "image"):
            return None
        try:
            tokens = shlex.split(command) if command.strip() else []
        except ValueError as exc:
            _emit_info(f"Invalid command quoting: {exc}")
            return True
        rest = tokens[1:] if tokens and tokens[0].lstrip("/") == name else tokens
        if name == "svg":
            _emit_info(handle_svg_command(rest))
            return True
        _emit_info(handle_image_command(rest))
        return True

    register_callback("register_tools", _register_tools)
    register_callback("register_agent_tools", _register_agent_tools)
    register_callback("load_prompt", _load_prompt)
    register_callback("custom_command_help", _custom_help)
    register_callback("custom_command", _custom_command)
    return True


# ---------------------------------------------------------------------------
# Native Code Puppy 1.0 / `pydantic-ai-pax` Plugin (`ChromaCanonPlugin`)
# ---------------------------------------------------------------------------


def get_toolset() -> Any:
    """Return a native `pydantic_ai.toolsets.FunctionToolset` for Chroma Canon (with graceful fallback shim)."""
    try:
        from pydantic_ai.toolsets import FunctionToolset

        ft: Any = FunctionToolset(id="chroma_canon")
        register_tools_on_target(ft)
        return ft
    except ImportError:

        class _FallbackToolset:
            id = "chroma_canon"

            def __init__(self) -> None:
                self.tools: dict[str, Callable[..., Any]] = {}

            def tool_plain(self, *, name: str, metadata: dict[str, Any] | None = None) -> Callable[[ Any], Any]:
                del metadata

                def _dec(fn: Any) -> Any:
                    self.tools[name] = fn
                    return fn

                return _dec

        shim = _FallbackToolset()
        register_tools_on_target(shim)
        return shim


def build_pax_plugin_class() -> type[Any]:
    """Dynamically build the native `pydantic_ai_pax.plugins.Plugin` subclass when running in Pax / Code Puppy 1.0."""
    from pydantic_ai.capabilities import AgentCapability, Capability, Toolset
    from pydantic_ai_pax.commands import Command
    from pydantic_ai_pax.plugins import NoSettings, Plugin

    class ChromaCanonPlugin(Plugin[NoSettings, Any]):
        """Standards-governed universal imaging & W3C SVG 2 visual-feedback studio."""

        def get_capabilities(self) -> Sequence[AgentCapability[Any]]:
            ft = get_toolset()
            return (
                Capability(instructions=AGENT_SYSTEM_PROMPT),
                Toolset(
                    ft,
                    id="chroma_canon",
                    description=(
                        "Chroma Canon universal imaging & W3C SVG 2 visual-feedback studio: "
                        "create, edit, validate, convert, diff, and visually inspect SVGs and "
                        "all standard raster/vector image formats."
                    ),
                    defer_loading=False,
                ),
            )

        def get_commands(self) -> Sequence[Command]:
            return (
                Command(
                    name="svg",
                    description="W3C SVG 2 visual feedback, validation, viewBox auto-fit & optimization",
                    handler=handle_svg_command,
                ),
                Command(
                    name="image",
                    description="Standards-governed universal image inspector, converter, diff & registry",
                    handler=handle_image_command,
                ),
            )

    return ChromaCanonPlugin


def install_into_code_puppy(
    target_dir: str | Path | None = None,
    *,
    also_install_plugin_bridge: bool = False,
) -> dict[str, Any]:
    """Install Chroma Canon UC tools into `~/.code_puppy/tools/bento` (and optional plugin bridge)."""
    pkg_dir = Path(__file__).resolve().parent
    repo_src = str(pkg_dir.parent)
    workspace_root = pkg_dir.parent.parent.parent
    venv_site = str(workspace_root / ".venv" / "Lib" / "site-packages")

    if target_dir is not None:
        bento_tools_dir = Path(target_dir)
    else:
        bento_tools_dir = Path.home() / ".code_puppy" / "tools" / "bento"

    bento_tools_dir.mkdir(parents=True, exist_ok=True)

    header_imports = """from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

"""

    path_bootstrap = f"""_CHROMA_SRC = {repo_src!r}
_CHROMA_SITE = {venv_site!r}
if _CHROMA_SRC not in sys.path and Path(_CHROMA_SRC).exists():
    sys.path.insert(0, _CHROMA_SRC)
if _CHROMA_SITE not in sys.path and Path(_CHROMA_SITE).exists():
    sys.path.append(_CHROMA_SITE)
"""

    chroma_canon_uc = (
        header_imports
        + '''TOOL_META = {
    "name": "chroma_canon",
    "namespace": "bento",
    "description": (
        "All-inclusive standards-governed imaging engine & ultra-fast W3C SVG 2 visual-feedback studio "
        "(actions: standards, inspect, validate, render_svg, create_svg, edit_svg, optimize_svg, "
        "fit_viewbox, create_image, edit_image, convert, visual_diff)."
    ),
    "enabled": True,
    "version": "0.1.0",
    "author": "tanukura",
    "created_at": "2026-11-25T23:02:00",
}

'''
        + path_bootstrap
        + '''

def chroma_canon(
    action: str = "standards",
    source: str = "",
    output_path: str = "",
    second_source: str = "",
    format_id: str = "",
    width: int = 768,
    height: int = 0,
    grid: bool = True,
    show_bboxes: bool = True,
    target_id: str = "",
    target_tag: str = "",
    edit_action: str = "update",
    attributes_json: str = "",
    elements_json: str = "",
    operations_json: str = "",
    raw_body: str = "",
    title: str = "",
    background: str = "#18181B",
    pattern: str = "solid",
    svg_trace_mode: str = "vector",
    padding: float = 8.0,
) -> dict[str, Any]:
    """Run any Chroma Canon standards-governed imaging or W3C SVG 2 visual-feedback operation.

    Args:
        action: One of:
            - "standards": Query organizing body specs (W3C, ISO/IEC, IETF, AOMedia, CIPA, CompuServe, Adobe, Microsoft).
            - "inspect": Open and inspect any image file (binary standard compliance, dimensions, Exif/ICC, palette).
            - "validate": Validate an SVG or raster image against its governing specification.
            - "render_svg": Render SVG via Rust resvg-py with viewBox (x, y) coordinate grid & #id bounding boxes.
            - "create_svg": Create a W3C SVG 2 document and render its visual-feedback preview.
            - "edit_svg": Update/append/delete an SVG element or auto-fit viewBox and render visual feedback.
            - "optimize_svg": Upgrade xlink:href -> href, prune unused <defs>, round float precision.
            - "fit_viewbox": Tightly fit SVG viewBox around all graphical elements.
            - "create_image": Create a new image in any standard format (SVG, PNG, JPEG, WEBP, AVIF, GIF, TIFF, BMP, ICO, PDF, PPM, TGA).
            - "edit_image": Apply deterministic edits (resize, crop, pad, rotate, flip, adjust, filter, annotate, strip_metadata).
            - "convert": Convert between any supported vector, raster, icon, or PDF format (including raster -> SVG vector trace).
            - "visual_diff": Compare two SVGs or images pixel-by-pixel (MAE, PSNR dB, % changed, 3-panel diff heatmap PNG).
        source: Path to input image/SVG file, or raw `<svg>...</svg>` string for SVG actions.
        output_path: Destination file path for rendered preview, created image, or converted output.
        second_source: Second image/SVG path for `visual_diff`.
        format_id: Optional format ID or extension for `standards` (e.g. "SVG", "PNG", "WEBP").
        width: Target width in pixels (default 768 for SVG preview, 512 for image creation).
        height: Target height in pixels (0 = auto-preserve aspect ratio).
        grid: Overlay W3C viewBox (x, y) coordinate ruler grid on SVG visual feedback.
        show_bboxes: Overlay color-coded element bounding boxes and #id badges on SVG visual feedback.
        target_id: Target element `id` for `edit_svg`.
        target_tag: Target element tag name for `edit_svg`.
        edit_action: One of "update", "append", "delete", "fit_viewbox" for `edit_svg`.
        attributes_json: JSON object of attributes to set in `edit_svg`.
        elements_json: JSON array of declarative SVG element dicts for `create_svg` (or single dict for `edit_svg` append).
        operations_json: JSON array of edit step dicts for `edit_image`.
        raw_body: Raw inner SVG markup string for `create_svg`.
        title: Document `<title>` for `create_svg` / `create_image`.
        background: Background color hex string.
        pattern: Pattern for `create_image` ("solid", "checkerboard", "linear_gradient", "grid", "test_card").
        svg_trace_mode: Raster-to-SVG conversion mode ("vector" for scanline path tracing, "embed" for base64 <image>).
        padding: Padding in user units for `fit_viewbox`.
    """
    from chroma_canon.code_puppy_plugin import (
        _build_tool_error,
        _compact_feedback_for_agent,
        _to_json_safe,
        tool_image_standards_info,
    )
    from chroma_canon.raster_engine import convert_image, create_image, edit_image, inspect_image
    from chroma_canon.standards import validate_against_standard
    from chroma_canon.svg_engine import analyze_svg, create_svg, edit_svg_element, optimize_svg
    from chroma_canon.visual_feedback import render_svg_visual_feedback, visual_diff

    try:
        act = action.strip().lower()
        h_opt = height if height > 0 else None

        if act == "standards":
            return tool_image_standards_info(format_id or None)
        if act == "inspect":
            return _to_json_safe(inspect_image(source))
        if act == "validate":
            std_rep = validate_against_standard(source)
            res: dict[str, Any] = {"standard_validation": std_rep.model_dump()}
            if std_rep.format_id == "SVG":
                res["svg_analysis"] = analyze_svg(source).model_dump()
            return _to_json_safe(res)
        if act == "render_svg":
            fb = render_svg_visual_feedback(
                source,
                width=width,
                height=h_opt,
                grid=grid,
                show_bboxes=show_bboxes,
                save_preview_path=output_path or None,
            )
            fb.pop("png_bytes", None)
            return _compact_feedback_for_agent(fb)
        if act == "create_svg":
            elems = json.loads(elements_json) if elements_json.strip() else None
            svg_xml = create_svg(
                width=width if width != 768 else None,
                height=h_opt,
                title=title or None,
                background=background or None,
                elements=elems,
                raw_body=raw_body or None,
                output_path=output_path or None,
            )
            preview_out = f"{output_path}.preview.png" if output_path else None
            fb = render_svg_visual_feedback(
                svg_xml,
                width=768,
                grid=grid,
                show_bboxes=show_bboxes,
                save_preview_path=preview_out,
            )
            fb.pop("png_bytes", None)
            fb["output_path"] = str(Path(output_path).resolve()) if output_path else None
            return _compact_feedback_for_agent(fb)
        if act == "edit_svg":
            attrs = json.loads(attributes_json) if attributes_json.strip() else None
            new_el = json.loads(elements_json) if elements_json.strip() else None
            updated = edit_svg_element(
                source,
                target_id=target_id or None,
                target_tag=target_tag or None,
                action=edit_action,
                attributes=attrs,
                new_element=new_el,
                padding=padding,
                output_path=output_path or None,
            )
            preview_out = f"{output_path or source}.preview.png" if (output_path or not source.lstrip().startswith("<")) else None
            fb = render_svg_visual_feedback(
                updated,
                width=768,
                grid=grid,
                show_bboxes=show_bboxes,
                save_preview_path=preview_out,
            )
            fb.pop("png_bytes", None)
            return _compact_feedback_for_agent(fb)
        if act == "optimize_svg":
            return _to_json_safe(optimize_svg(source, output_path=output_path or None))
        if act == "fit_viewbox":
            updated = edit_svg_element(source, action="fit_viewbox", padding=padding, output_path=output_path or None)
            return _to_json_safe(analyze_svg(updated).model_dump())
        if act == "create_image":
            return _to_json_safe(
                create_image(
                    output_path or source,
                    width=width or 512,
                    height=height or 512,
                    background=background,
                    pattern=pattern,
                    title=title or None,
                )
            )
        if act == "edit_image":
            ops = json.loads(operations_json) if operations_json.strip() else []
            return _to_json_safe(edit_image(source, output_path=output_path or None, operations=ops))
        if act == "convert":
            return _to_json_safe(
                convert_image(
                    source,
                    output_path,
                    width=width if width != 768 else None,
                    height=h_opt,
                    background=background,
                    svg_trace_mode=svg_trace_mode,
                )
            )
        if act == "visual_diff":
            diff = visual_diff(source, second_source, output_path=output_path or None)
            diff.pop("png_bytes", None)
            return _to_json_safe(diff)
        return {"ok": False, "error": f"Unknown action {action!r}"}
    except Exception as exc:  # noqa: BLE001
        return _build_tool_error("chroma_canon", exc)
'''
    )

    svg_studio_uc = (
        header_imports
        + '''TOOL_META = {
    "name": "svg_studio",
    "namespace": "bento",
    "description": (
        "Ultra-fast W3C SVG 2 creator, Path BNF validator, analytical bounding-box solver, DOM editor, "
        "optimizer, and resvg-py visual-feedback renderer with viewBox (x, y) coordinate grid overlay."
    ),
    "enabled": True,
    "version": "0.1.0",
    "author": "tanukura",
    "created_at": "2026-11-25T23:02:00",
}

'''
        + path_bootstrap
        + '''

def svg_studio(
    action: str = "render",
    svg_source: str = "",
    output_path: str = "",
    width: int = 768,
    height: int = 0,
    grid: bool = True,
    grid_divisions: int = 8,
    show_bboxes: bool = True,
    target_id: str = "",
    target_tag: str = "",
    attributes_json: str = "",
    elements_json: str = "",
    raw_body: str = "",
    title: str = "",
    background: str = "",
    padding: float = 8.0,
) -> dict[str, Any]:
    """Create, analyze, validate, edit, optimize, or render W3C SVG 2 visual feedback with coordinate grid.

    Args:
        action: One of "render", "validate", "create", "edit", "append", "delete", "fit_viewbox", "optimize".
        svg_source: Path to `.svg` file or raw `<svg>...</svg>` XML string.
        output_path: Output `.svg` or `.png` preview path.
        width: Width in pixels (default 768 for preview, 512 for create).
        height: Height in pixels (0 = automatic from viewBox aspect ratio).
        grid: Overlay W3C viewBox (x, y) coordinate ruler grid on rendered PNG.
        grid_divisions: Number of coordinate grid subdivisions (default 8).
        show_bboxes: Overlay element bounding boxes and #id badges on rendered PNG.
        target_id: Element `id` to target for "edit", "append", or "delete".
        target_tag: Element tag name to target for "edit" or "delete".
        attributes_json: JSON dict of attributes to update on target element.
        elements_json: JSON list of element dicts for "create", or single element dict for "append".
        raw_body: Raw inner SVG markup string for "create".
        title: Accessible `<title>` text for "create".
        background: Optional background fill color for "create".
        padding: Padding around content bounding box for "fit_viewbox".
    """
    from chroma_canon.code_puppy_plugin import (
        _build_tool_error,
        _compact_feedback_for_agent,
        _to_json_safe,
    )
    from chroma_canon.svg_engine import analyze_svg, create_svg, edit_svg_element, optimize_svg
    from chroma_canon.visual_feedback import render_svg_visual_feedback

    try:
        act = action.strip().lower()
        h_opt = height if height > 0 else None

        if act == "validate":
            return _to_json_safe(analyze_svg(svg_source).model_dump())
        if act == "render":
            fb = render_svg_visual_feedback(
                svg_source,
                width=width,
                height=h_opt,
                grid=grid,
                grid_divisions=grid_divisions,
                show_bboxes=show_bboxes,
                save_preview_path=output_path or None,
            )
            fb.pop("png_bytes", None)
            return _compact_feedback_for_agent(fb)
        if act == "create":
            elems = json.loads(elements_json) if elements_json.strip() else None
            svg_out = output_path or svg_source or None
            svg_xml = create_svg(
                width=width if width != 768 else None,
                height=h_opt,
                title=title or None,
                background=background or None,
                elements=elems,
                raw_body=raw_body or None,
                output_path=svg_out,
            )
            preview_path = f"{svg_out}.preview.png" if svg_out else None
            fb = render_svg_visual_feedback(
                svg_xml,
                width=768,
                grid=grid,
                grid_divisions=grid_divisions,
                show_bboxes=show_bboxes,
                save_preview_path=preview_path,
            )
            fb.pop("png_bytes", None)
            fb["svg_path"] = str(Path(svg_out).resolve()) if svg_out else None
            return _compact_feedback_for_agent(fb)
        if act in ("edit", "update", "append", "delete", "fit_viewbox"):
            dom_action = "update" if act == "edit" else act
            attrs = json.loads(attributes_json) if attributes_json.strip() else None
            new_el = json.loads(elements_json) if elements_json.strip() else None
            updated = edit_svg_element(
                svg_source,
                target_id=target_id or None,
                target_tag=target_tag or None,
                action=dom_action,
                attributes=attrs,
                new_element=new_el,
                padding=padding,
                output_path=output_path or None,
            )
            base_file = output_path or (svg_source if not svg_source.lstrip().startswith("<") else "")
            preview_path = f"{base_file}.preview.png" if base_file else None
            fb = render_svg_visual_feedback(
                updated,
                width=768,
                grid=grid,
                grid_divisions=grid_divisions,
                show_bboxes=show_bboxes,
                save_preview_path=preview_path,
            )
            fb.pop("png_bytes", None)
            return _compact_feedback_for_agent(fb)
        if act == "optimize":
            return _to_json_safe(optimize_svg(svg_source, output_path=output_path or None))
        return {"ok": False, "error": f"Unknown svg_studio action {action!r}"}
    except Exception as exc:  # noqa: BLE001
        return _build_tool_error("svg_studio", exc)
'''
    )

    image_canon_uc = (
        header_imports
        + '''TOOL_META = {
    "name": "image_canon",
    "namespace": "bento",
    "description": (
        "Universal standards-governed image tool: inspect, validate against W3C/ISO/IETF/AOMedia/CIPA/Adobe/MS "
        "specifications, create, edit, convert across all 12 vector/raster/icon/PDF formats, trace raster to SVG, "
        "and compute pixel-level PSNR/MAE visual diffs."
    ),
    "enabled": True,
    "version": "0.1.0",
    "author": "tanukura",
    "created_at": "2026-11-25T23:02:00",
}

'''
        + path_bootstrap
        + '''

def image_canon(
    action: str = "inspect",
    source_path: str = "",
    output_path: str = "",
    second_source_path: str = "",
    format_id: str = "",
    width: int = 0,
    height: int = 0,
    quality: int = 92,
    background: str = "#FFFFFF",
    pattern: str = "solid",
    secondary_color: str = "#27272A",
    svg_trace_mode: str = "vector",
    operations_json: str = "",
) -> dict[str, Any]:
    """Open, read, validate, create, edit, convert, or diff any image format per governing standards.

    Args:
        action: One of "inspect", "validate", "standards", "create", "edit", "convert", "diff".
        source_path: Input image file path.
        output_path: Output image file path (for create, edit, convert, or diff heatmap).
        second_source_path: Second image file path for "diff".
        format_id: Format ID or extension for "standards" (e.g. "PNG", "SVG", "WEBP", "AVIF", "TIFF", "ICO").
        width: Optional width in pixels.
        height: Optional height in pixels.
        quality: Compression quality (1-100) for JPEG/WEBP/AVIF.
        background: Background color hex string.
        pattern: Pattern for "create" ("solid", "checkerboard", "linear_gradient", "grid", "test_card").
        secondary_color: Secondary pattern color for "create".
        svg_trace_mode: When converting raster -> SVG, "vector" (scanline path tracing) or "embed".
        operations_json: JSON list of edit operations for "edit".
    """
    from chroma_canon.code_puppy_plugin import _build_tool_error, _to_json_safe, tool_image_standards_info
    from chroma_canon.raster_engine import convert_image, create_image, edit_image, inspect_image
    from chroma_canon.standards import validate_against_standard
    from chroma_canon.visual_feedback import visual_diff

    try:
        act = action.strip().lower()
        if act == "standards":
            return tool_image_standards_info(format_id or None)
        if act == "inspect":
            return _to_json_safe(inspect_image(source_path))
        if act == "validate":
            return _to_json_safe(validate_against_standard(source_path).model_dump())
        if act == "create":
            target = output_path or source_path
            return _to_json_safe(
                create_image(
                    target,
                    width=width or 512,
                    height=height or 512,
                    background=background,
                    pattern=pattern,
                    secondary_color=secondary_color,
                )
            )
        if act == "edit":
            ops = json.loads(operations_json) if operations_json.strip() else []
            return _to_json_safe(edit_image(source_path, output_path=output_path or None, operations=ops))
        if act == "convert":
            return _to_json_safe(
                convert_image(
                    source_path,
                    output_path,
                    width=width if width > 0 else None,
                    height=height if height > 0 else None,
                    quality=quality,
                    background=background,
                    svg_trace_mode=svg_trace_mode,
                )
            )
        if act == "diff":
            res = visual_diff(source_path, second_source_path, output_path=output_path or None)
            res.pop("png_bytes", None)
            return _to_json_safe(res)
        return {"ok": False, "error": f"Unknown image_canon action {action!r}"}
    except Exception as exc:  # noqa: BLE001
        return _build_tool_error("image_canon", exc)
'''
    )

    written_tools: list[str] = []
    target_dirs: list[Path] = [bento_tools_dir]
    if target_dir is None:
        uc_bento_dir = Path.home() / ".code_puppy" / "plugins" / "universal_constructor" / "bento"
        uc_bento_dir.mkdir(parents=True, exist_ok=True)
        target_dirs.append(uc_bento_dir)
        # Also mirror any existing sibling tools (e.g. board_op.py, cluster_doctor.py) into uc_bento_dir
        for existing_tool in bento_tools_dir.glob("*.py"):
            if existing_tool.name not in ("chroma_canon.py", "svg_studio.py", "image_canon.py"):
                sibling_dest = uc_bento_dir / existing_tool.name
                sibling_dest.write_text(existing_tool.read_text(encoding="utf-8"), encoding="utf-8")

    for dest_dir in target_dirs:
        for filename, content in (
            ("chroma_canon.py", chroma_canon_uc),
            ("svg_studio.py", svg_studio_uc),
            ("image_canon.py", image_canon_uc),
        ):
            dest = dest_dir / filename
            dest.write_text(content, encoding="utf-8")
            written_tools.append(str(dest.resolve()))

    plugin_dir_str: str | None = None
    if also_install_plugin_bridge:
        plugins_root = Path.home() / ".code_puppy" / "plugins"
        plugin_dir = plugins_root / "chroma_canon"
        plugin_dir.mkdir(parents=True, exist_ok=True)
        init_file = plugin_dir / "__init__.py"
        reg_file = plugin_dir / "register_callbacks.py"
        bootstrap_code = (
            '"""Auto-generated Code Puppy drop-in bridge for Tanukura Chroma Canon."""\n\n'
            + header_imports
            + path_bootstrap
            + "\nfrom chroma_canon.code_puppy_plugin import register_legacy_callbacks  # noqa: E402\n\n"
            "register_legacy_callbacks()\n"
        )
        init_file.write_text('"""Chroma Canon Code Puppy Plugin."""\n', encoding="utf-8")
        reg_file.write_text(bootstrap_code, encoding="utf-8")
        plugin_dir_str = str(plugin_dir.resolve())

    return {
        "installed": True,
        "bento_tools_dir": str(bento_tools_dir.resolve()),
        "uc_tools_installed": written_tools,
        "plugin_bridge_dir": plugin_dir_str,
        "chroma_canon_src": repo_src,
    }
