"""Code Puppy, `pydantic-ai`, and Universal Constructor (UC) Plugin for Layout Lens.

Exposes 6 standards-governed UI layout & accessibility tools:
1. `layout_render_heatmap`: Renders a visual layout & accessibility heatmap PNG (`BinaryContent`) for boxes, HTML, or TUI.
2. `layout_audit_html`: Audits HTML + CSS for WHATWG HTML, W3C WAI-ARIA 1.2, WCAG 2.2 contrast/target-size, box collisions & viewport overflow.
3. `layout_audit_boxes`: Audits explicit 2D UI boxes for pairwise collisions, viewport overflow, 24x24 target sizes, and WCAG 2.2 contrast.
4. `layout_audit_tui`: Audits ECMA-48 / ANSI X3.64 terminal output for CJK/emoji cell width overflow, contrast, and box-drawing continuity.
5. `layout_wcag_contrast`: Computes exact W3C WCAG 2.2 luminance, contrast ratio, AA/AAA compliance, and closest accessible hex color.
6. `layout_standards_info`: Queries the canonical `LAYOUT_STANDARDS_REGISTRY` (`WCAG_22`, `WAI_ARIA`, `HTML_LIVING`, `CSS_BOX_GRID`, `ECMA_48_TUI`).
"""

from __future__ import annotations

import json
import shlex
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any, Literal

from layout_lens.engine import (
    audit_html_accessibility_and_layout,
    audit_layout_boxes,
    audit_tui_ansi_screen,
    compute_wcag_contrast,
)
from layout_lens.standards import (
    LAYOUT_STANDARDS_REGISTRY,
    get_layout_standard_spec,
)
from layout_lens.visual_feedback import render_layout_heatmap

TOOL_NAMES: tuple[str, ...] = (
    "layout_render_heatmap",
    "layout_audit_html",
    "layout_audit_boxes",
    "layout_audit_tui",
    "layout_wcag_contrast",
    "layout_standards_info",
)

AGENT_SYSTEM_PROMPT = (
    "You have access to Layout Lens (`layout_*` tools), a standards-governed UI layout collision, "
    "viewport overflow, W3C WCAG 2.2 contrast, WAI-ARIA 1.2 accessibility, and ECMA-48 TUI audit "
    "and visual heatmap engine. Whenever you build or modify HTML/CSS, desktop UI boxes, or ANSI TUI "
    "screens, use `layout_render_heatmap`, `layout_audit_html`, `layout_audit_boxes`, or `layout_audit_tui` "
    "to detect and fix bounding-box overlaps, viewport clipping, low-contrast text, undersized (<24x24px) "
    "interactive targets, missing ARIA labels, and broken terminal box-drawing borders."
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
        "hint": "Check HTML/CSS/TUI source or JSON box list format and color codes, then retry.",
    }


def _compact_audit_for_agent(payload: dict[str, Any]) -> dict[str, Any]:
    """Keep tool return compact under Code Puppy's 4,000-char spill threshold while retaining all findings."""
    compact = dict(payload)
    if "audit" in compact and isinstance(compact["audit"], dict):
        audit_copy = dict(compact["audit"])
        if "cells" in audit_copy and isinstance(audit_copy["cells"], list) and len(audit_copy["cells"]) > 32:
            audit_copy["cells_truncated_from"] = len(audit_copy["cells"])
            audit_copy["cells"] = audit_copy["cells"][:32]
        if "boxes" in audit_copy and isinstance(audit_copy["boxes"], list) and len(audit_copy["boxes"]) > 24:
            audit_copy["boxes_truncated_from"] = len(audit_copy["boxes"])
            audit_copy["boxes"] = audit_copy["boxes"][:24]
        compact["audit"] = audit_copy
    if "cells" in compact and isinstance(compact["cells"], list) and len(compact["cells"]) > 32:
        compact["cells_truncated_from"] = len(compact["cells"])
        compact["cells"] = compact["cells"][:32]
    return _to_json_safe(compact)


def _wrap_vision_return(
    summary_dict: dict[str, Any],
    png_bytes: bytes | None,
) -> Any:
    """Wrap tool output in `pydantic_ai.ToolReturn` with `BinaryContent` PNG attachment when available."""
    summary_dict = _compact_audit_for_agent(summary_dict)
    if png_bytes is None:
        return summary_dict
    try:
        from pydantic_ai import BinaryContent, ToolReturn

        light_meta = {
            k: summary_dict[k]
            for k in ("ok", "valid", "mode", "width", "height", "preview_path")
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
# Pure Tool Implementations
# ---------------------------------------------------------------------------


def layout_render_heatmap(
    source_or_boxes: str | list[dict[str, Any]] | dict[str, Any],
    mode: Literal["boxes", "html", "tui"] | str = "boxes",
    viewport_width: int | float = 1280,
    viewport_height: int | float = 800,
    cols: int | float = 80,
    rows: int | float = 24,
    save_preview_path: str | None = None,
) -> Any:
    """Render a Visual Layout & Accessibility Heatmap PNG highlighting bounding-box collisions, viewport overflow, WCAG 2.2 contrast failures, and TUI line-wrap violations."""
    try:
        parsed_source: Any = source_or_boxes
        norm_mode = str(mode or "boxes").strip().lower()
        if norm_mode == "boxes":
            if isinstance(source_or_boxes, dict):
                parsed_source = [source_or_boxes]
            elif isinstance(source_or_boxes, str):
                s = source_or_boxes.strip()
                if s.startswith("["):
                    parsed_source = json.loads(s)
                elif s.startswith("{"):
                    parsed_source = [json.loads(s)]
                elif Path(s).is_file():
                    parsed_source = json.loads(Path(s).read_text(encoding="utf-8"))

        res = render_layout_heatmap(
            parsed_source,
            mode=norm_mode,  # type: ignore[arg-type]
            viewport_width=int(round(float(viewport_width or 1280))),
            viewport_height=int(round(float(viewport_height or 800))),
            cols=int(round(float(cols or 80))),
            rows=int(round(float(rows or 24))),
            save_preview_path=save_preview_path,
        )
        png_bytes = res.pop("png_bytes", None)
        return _wrap_vision_return(res, png_bytes)
    except Exception as exc:  # noqa: BLE001
        return _build_tool_error("layout_render_heatmap", exc)


def layout_audit_html(
    html_source: str,
    viewport_width: int | float = 1280,
    viewport_height: int | float = 800,
) -> dict[str, Any]:
    """Audit HTML & CSS against WHATWG HTML Living Standard, W3C WAI-ARIA 1.2, WCAG 2.2 contrast & 24x24px target size, sibling bounding-box collisions, and viewport overflow."""
    try:
        report = audit_html_accessibility_and_layout(
            html_source,
            viewport_width=int(round(float(viewport_width or 1280))),
            viewport_height=int(round(float(viewport_height or 800))),
        )
        return _to_json_safe(report.model_dump(mode="json"))
    except Exception as exc:  # noqa: BLE001
        return _build_tool_error("layout_audit_html", exc)


def layout_audit_boxes(
    boxes: list[dict[str, Any]] | dict[str, Any] | str,
    viewport_width: int | float = 1280,
    viewport_height: int | float = 800,
) -> dict[str, Any]:
    """Audit explicit UI layout boxes for pairwise intersections, out-of-viewport clipping, WCAG 2.2 SC 2.5.8 target size (< 24x24px), and WCAG 2.2 contrast."""
    try:
        parsed_boxes: list[dict[str, Any]]
        if isinstance(boxes, dict):
            parsed_boxes = [boxes]
        elif isinstance(boxes, str):
            s = boxes.strip()
            if s.startswith("["):
                parsed_boxes = json.loads(s)
            elif s.startswith("{"):
                parsed_boxes = [json.loads(s)]
            elif Path(s).is_file():
                parsed_boxes = json.loads(Path(s).read_text(encoding="utf-8"))
            else:
                raise ValueError("Expected a JSON list of box specifications or path to a JSON file.")
        else:
            parsed_boxes = list(boxes)

        report = audit_layout_boxes(
            parsed_boxes,
            viewport_width=int(round(float(viewport_width or 1280))),
            viewport_height=int(round(float(viewport_height or 800))),
        )
        return _to_json_safe(report.model_dump(mode="json"))
    except Exception as exc:  # noqa: BLE001
        return _build_tool_error("layout_audit_boxes", exc)


def layout_audit_tui(
    ansi_text: str,
    cols: int | float = 80,
    rows: int | float = 24,
    default_fg: str = "#E4E4E7",
    default_bg: str = "#09090B",
) -> dict[str, Any]:
    """Audit an ECMA-48 / ANSI X3.64 terminal UI screen for 2-column CJK/emoji display width overflow, row overflow, per-cell WCAG contrast, and Unicode box-drawing continuity."""
    try:
        report = audit_tui_ansi_screen(
            ansi_text,
            cols=int(round(float(cols or 80))),
            rows=int(round(float(rows or 24))),
            default_fg=default_fg,
            default_bg=default_bg,
        )
        return _compact_audit_for_agent(report.model_dump(mode="json"))
    except Exception as exc:  # noqa: BLE001
        return _build_tool_error("layout_audit_tui", exc)


def layout_wcag_contrast(
    fg_color: str,
    bg_color: str,
    font_size_px: float = 16.0,
    bold: bool = False,
) -> dict[str, Any]:
    """Compute exact W3C WCAG 2.2 relative luminance and contrast ratio (1.0..21.0), evaluate AA & AAA compliance, and suggest the closest accessible foreground hex color."""
    try:
        result = compute_wcag_contrast(
            fg_color,
            bg_color,
            font_size_px=float(font_size_px or 16.0),
            bold=bold,
        )
        return _to_json_safe(result.model_dump(mode="json"))
    except Exception as exc:  # noqa: BLE001
        return _build_tool_error("layout_wcag_contrast", exc)


def layout_standards_info(standard_id: str | None = None) -> dict[str, Any]:
    """Query governing bodies, formulas, thresholds, and invariants from `LAYOUT_STANDARDS_REGISTRY` (`WCAG_22`, `WAI_ARIA`, `HTML_LIVING`, `CSS_BOX_GRID`, `ECMA_48_TUI`)."""
    try:
        if standard_id:
            spec = get_layout_standard_spec(standard_id)
            if spec is None:
                return {
                    "found": False,
                    "error": f"Unknown layout standard '{standard_id}'.",
                    "available_standards": sorted(LAYOUT_STANDARDS_REGISTRY.keys()),
                }
            return _to_json_safe({"found": True, "standard": spec.to_dict()})
        return _to_json_safe(
            {
                "count": len(LAYOUT_STANDARDS_REGISTRY),
                "standards": {k: v.to_dict() for k, v in LAYOUT_STANDARDS_REGISTRY.items()},
            }
        )
    except Exception as exc:  # noqa: BLE001
        return _build_tool_error("layout_standards_info", exc)


# Aliases matching `tool_*` convention
tool_layout_render_heatmap = layout_render_heatmap
tool_layout_audit_html = layout_audit_html
tool_layout_audit_boxes = layout_audit_boxes
tool_layout_audit_tui = layout_audit_tui
tool_layout_wcag_contrast = layout_wcag_contrast
tool_layout_standards_info = layout_standards_info


def register_tools_on_target(target: Any) -> dict[str, Callable[..., Any]]:
    """Register all 6 Layout Lens tools on a `pydantic_ai.Agent` or `FunctionToolset`."""
    vision_tools = {
        "layout_render_heatmap": layout_render_heatmap,
    }
    plain_tools = {
        "layout_audit_html": layout_audit_html,
        "layout_audit_boxes": layout_audit_boxes,
        "layout_audit_tui": layout_audit_tui,
        "layout_wcag_contrast": layout_wcag_contrast,
        "layout_standards_info": layout_standards_info,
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
    """Lightweight fallback `FunctionToolset` when `pydantic-ai` optional dependency is not installed."""

    def __init__(self, *, id: str = "layout_lens") -> None:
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
            if metadata:
                self.tool_metadata[t_name] = dict(metadata)
            return fn

        return _decorator


def get_toolset() -> Any:
    """Create and return the `pydantic_ai.toolsets.FunctionToolset(id='layout_lens')` with all 6 tools."""
    try:
        from pydantic_ai.toolsets import FunctionToolset

        ft: Any = FunctionToolset(id="layout_lens")
    except ImportError:
        ft = _FallbackFunctionToolset(id="layout_lens")
    register_tools_on_target(ft)
    return ft


# ---------------------------------------------------------------------------
# Slash Command Handler (`/layout`)
# ---------------------------------------------------------------------------


def handle_layout_command(args: Sequence[str]) -> str:
    """Handle `/layout [standards|contrast|html|boxes|tui]` slash command in Code Puppy / Pax."""
    if not args:
        return (
            "Layout Lens Commands:\n"
            "  /layout standards [id]         Show W3C WCAG 2.2, WAI-ARIA 1.2, HTML, CSS Box & ECMA-48 TUI specs\n"
            "  /layout contrast <fg> <bg>     Compute WCAG 2.2 contrast ratio & closest accessible hex color\n"
            "  /layout html <path>            Audit HTML/CSS for accessibility, contrast, collisions & overflow\n"
            "  /layout boxes <path.json>      Audit 2D UI boxes JSON for collisions, overflow & contrast\n"
            "  /layout tui <path.ansi>        Audit ECMA-48 ANSI terminal screen for width, CJK & box corners"
        )
    sub = args[0].lower()
    if sub == "standards":
        std_id = args[1] if len(args) > 1 else None
        return json.dumps(layout_standards_info(std_id), indent=2)
    if sub == "contrast" and len(args) >= 3:
        return json.dumps(layout_wcag_contrast(args[1], args[2]), indent=2)
    if sub == "html" and len(args) >= 2:
        return json.dumps(layout_audit_html(args[1]), indent=2)
    if sub == "boxes" and len(args) >= 2:
        return json.dumps(layout_audit_boxes(args[1]), indent=2)
    if sub == "tui" and len(args) >= 2:
        return json.dumps(layout_audit_tui(args[1]), indent=2)
    return f"Invalid `/layout` arguments: {' '.join(args)}. Run `/layout` for help."


# ---------------------------------------------------------------------------
# Code Puppy 0.0.x Compatibility Callbacks (`register_callbacks.py` bridge)
# ---------------------------------------------------------------------------


def register_legacy_callbacks() -> bool:
    """Register Layout Lens with Code Puppy's `code_puppy.callbacks` system when running under Code Puppy."""
    try:
        from code_puppy.callbacks import register_callback
    except ImportError:
        return False

    def _register_tools() -> list[dict[str, Any]]:
        single_registrars: list[dict[str, Any]] = []
        all_tools: dict[str, Callable[..., Any]] = {
            "layout_render_heatmap": layout_render_heatmap,
            "layout_audit_html": layout_audit_html,
            "layout_audit_boxes": layout_audit_boxes,
            "layout_audit_tui": layout_audit_tui,
            "layout_wcag_contrast": layout_wcag_contrast,
            "layout_standards_info": layout_standards_info,
        }
        for name, fn in all_tools.items():
            is_vision = name == "layout_render_heatmap"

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
            (
                "layout",
                "狸 W3C WCAG 2.2, WAI-ARIA 1.2, CSS Box & ECMA-48 TUI layout auditor (standards|contrast|html|boxes|tui)",
            ),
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
        if name != "layout":
            return None
        try:
            tokens = shlex.split(command) if command.strip() else []
        except ValueError as exc:
            _emit_info(f"Invalid command quoting: {exc}")
            return True
        rest = tokens[1:] if tokens and tokens[0].lstrip("/") == name else tokens
        _emit_info(handle_layout_command(rest))
        return True

    register_callback("register_tools", _register_tools)
    register_callback("register_agent_tools", _register_agent_tools)
    register_callback("load_prompt", _load_prompt)
    register_callback("custom_command_help", _custom_help)
    register_callback("custom_command", _custom_command)
    return True


def build_pax_plugin_class() -> type[Any]:
    """Dynamically build the native `pydantic_ai_pax.plugins.Plugin` subclass when running in Pax / Code Puppy 1.0."""
    from pydantic_ai.capabilities import AgentCapability, Capability, Toolset
    from pydantic_ai_pax.commands import Command
    from pydantic_ai_pax.plugins import NoSettings, Plugin

    class LayoutLensPlugin(Plugin[NoSettings, Any]):
        """Standards-governed UI layout collision, WCAG 2.2 contrast, WAI-ARIA & ECMA-48 TUI visual heatmap engine."""

        def get_capabilities(self) -> Sequence[AgentCapability[Any]]:
            ft = get_toolset()
            return (
                Capability(instructions=AGENT_SYSTEM_PROMPT),
                Toolset(
                    ft,
                    id="layout_lens",
                    description=(
                        "Layout Lens UI layout & accessibility engine: audit HTML/CSS, 2D layout boxes, "
                        "WCAG 2.2 contrast, WAI-ARIA 1.2 semantics, and ECMA-48 TUI grids, and render "
                        "diagnostic collision & contrast heatmap PNGs."
                    ),
                    defer_loading=False,
                ),
            )

        def get_commands(self) -> Sequence[Command]:
            return (
                Command(
                    name="layout",
                    description="W3C WCAG 2.2, WAI-ARIA 1.2, CSS Box collision & ECMA-48 TUI layout auditor",
                    handler=handle_layout_command,
                ),
            )

    return LayoutLensPlugin


def install_into_code_puppy(
    target_dir: str | Path | None = None,
    *,
    also_install_plugin_bridge: bool | None = None,
) -> dict[str, Any]:
    """Install the `layout_lens.py` UC tool (`name='layout_lens', namespace='bento'`) into Code Puppy."""
    pkg_dir = Path(__file__).resolve().parent
    repo_src = str(pkg_dir.parent)
    workspace_root = pkg_dir.parent.parent.parent
    venv_site = str(workspace_root / ".venv" / "Lib" / "site-packages")

    if target_dir is not None:
        bento_tools_dir = Path(target_dir)
        install_bridge = bool(also_install_plugin_bridge) if also_install_plugin_bridge is not None else False
    else:
        bento_tools_dir = Path.home() / ".code_puppy" / "tools" / "bento"
        install_bridge = False if also_install_plugin_bridge is None else bool(also_install_plugin_bridge)

    bento_tools_dir.mkdir(parents=True, exist_ok=True)

    header_imports = """from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

"""

    path_bootstrap = f"""_LAYOUT_LENS_SRC = {repo_src!r}
_LAYOUT_LENS_SITE = {venv_site!r}
if _LAYOUT_LENS_SRC not in sys.path and Path(_LAYOUT_LENS_SRC).exists():
    sys.path.insert(0, _LAYOUT_LENS_SRC)
if _LAYOUT_LENS_SITE not in sys.path and Path(_LAYOUT_LENS_SITE).exists():
    sys.path.append(_LAYOUT_LENS_SITE)
"""

    layout_lens_uc = (
        header_imports
        + '''TOOL_META = {
    "name": "layout_lens",
    "namespace": "bento",
    "description": (
        "Standards-governed UI layout collision, viewport overflow, W3C WCAG 2.2 contrast auto-remediation, "
        "WAI-ARIA 1.2 accessibility, ECMA-48 TUI character grid auditor, and Pillow visual heatmap renderer "
        "(actions: standards, contrast, audit_html, audit_boxes, audit_tui, render_heatmap)."
    ),
    "enabled": True,
    "version": "0.1.0",
    "author": "tanukura",
    "created_at": "2026-11-26T00:00:00",
}

'''
        + path_bootstrap
        + '''

def layout_lens(
    action: str = "standards",
    source: str = "",
    boxes_json: str = "",
    mode: str = "boxes",
    fg_color: str = "#71717A",
    bg_color: str = "#18181B",
    font_size_px: float = 16.0,
    bold: bool = False,
    viewport_width: int = 1280,
    viewport_height: int = 800,
    cols: int = 80,
    rows: int = 24,
    standard_id: str = "",
    output_path: str = "",
) -> dict[str, Any]:
    """Run any Layout Lens UI geometry, accessibility, contrast, TUI, or visual heatmap audit.

    Args:
        action: One of:
            - "standards": Query LAYOUT_STANDARDS_REGISTRY (WCAG_22, WAI_ARIA, HTML_LIVING, CSS_BOX_GRID, ECMA_48_TUI).
            - "contrast": Compute W3C WCAG 2.2 relative luminance, contrast ratio, AA/AAA status, and closest accessible hex color.
            - "audit_html": Audit HTML & CSS for WAI-ARIA 1.2, WHATWG HTML, WCAG 2.2 contrast/target-size, sibling collisions & overflow.
            - "audit_boxes": Audit explicit 2D UI boxes for pairwise collisions, viewport clipping, 24x24 target sizes & contrast.
            - "audit_tui": Audit ECMA-48 ANSI terminal output for CJK/emoji cell width overflow, contrast & box-drawing continuity.
            - "render_heatmap": Render a diagnostic PNG heatmap highlighting collisions in red hatch and overflow/WCAG issues in amber.
        source: HTML string/file path, ANSI string/file path, or JSON boxes string/file path.
        boxes_json: Optional JSON array string of UI box dicts for "audit_boxes" or "render_heatmap".
        mode: Heatmap mode for "render_heatmap" ("boxes", "html", or "tui").
        fg_color: Foreground CSS color for "contrast".
        bg_color: Background CSS color for "contrast".
        font_size_px: Font size in CSS pixels for "contrast".
        bold: Whether text is bold for "contrast".
        viewport_width: Viewport width in pixels (default 1280).
        viewport_height: Viewport height in pixels (default 800).
        cols: Terminal width in columns for TUI audits (default 80).
        rows: Terminal height in rows for TUI audits (default 24).
        standard_id: Optional standard ID for "standards" (e.g. "WCAG_22", "WAI_ARIA", "ECMA_48_TUI").
        output_path: Optional file path to save the rendered heatmap PNG.
    """
    from layout_lens.code_puppy_plugin import (
        _build_tool_error,
        _compact_audit_for_agent,
        layout_audit_boxes,
        layout_audit_html,
        layout_audit_tui,
        layout_standards_info,
        layout_wcag_contrast,
    )
    from layout_lens.visual_feedback import render_layout_heatmap

    try:
        act = action.strip().lower()
        if act == "standards":
            return layout_standards_info(standard_id or None)
        if act == "contrast":
            return layout_wcag_contrast(fg_color, bg_color, font_size_px=font_size_px, bold=bold)
        if act == "audit_html":
            return layout_audit_html(source, viewport_width=viewport_width, viewport_height=viewport_height)
        if act == "audit_boxes":
            payload = boxes_json or source
            return layout_audit_boxes(payload, viewport_width=viewport_width, viewport_height=viewport_height)
        if act == "audit_tui":
            return layout_audit_tui(source, cols=cols, rows=rows)
        if act == "render_heatmap":
            raw_input: Any = boxes_json or source
            norm_mode = mode.strip().lower()
            if norm_mode == "boxes" and isinstance(raw_input, str):
                s = raw_input.strip()
                if s.startswith("["):
                    raw_input = json.loads(s)
                elif Path(s).is_file():
                    raw_input = json.loads(Path(s).read_text(encoding="utf-8"))
            res = render_layout_heatmap(
                raw_input,
                mode=norm_mode,  # type: ignore[arg-type]
                viewport_width=viewport_width,
                viewport_height=viewport_height,
                cols=cols,
                rows=rows,
                save_preview_path=output_path or None,
            )
            res.pop("png_bytes", None)
            return _compact_audit_for_agent(res)
        return {"ok": False, "error": f"Unknown layout_lens action {action!r}"}
    except Exception as exc:  # noqa: BLE001
        return _build_tool_error("layout_lens", exc)
'''
    )

    written_tools: list[str] = []
    target_dirs: list[Path] = [bento_tools_dir]
    if target_dir is None:
        uc_bento_dir = Path.home() / ".code_puppy" / "plugins" / "universal_constructor" / "bento"
        uc_bento_dir.mkdir(parents=True, exist_ok=True)
        target_dirs.append(uc_bento_dir)

    for dest_dir in target_dirs:
        dest = dest_dir / "layout_lens.py"
        dest.write_text(layout_lens_uc, encoding="utf-8")
        written_tools.append(str(dest.resolve()))

    plugin_dir_str: str | None = None
    if install_bridge:
        plugins_root = Path.home() / ".code_puppy" / "plugins"
        plugin_dir = plugins_root / "layout_lens"
        plugin_dir.mkdir(parents=True, exist_ok=True)
        init_file = plugin_dir / "__init__.py"
        reg_file = plugin_dir / "register_callbacks.py"
        bootstrap_code = (
            '"""Auto-generated Code Puppy drop-in bridge for Tanukura Layout Lens."""\n\n'
            + header_imports
            + path_bootstrap
            + "\nfrom layout_lens.code_puppy_plugin import register_legacy_callbacks  # noqa: E402\n\n"
            "register_legacy_callbacks()\n"
        )
        init_file.write_text('"""Layout Lens Code Puppy Plugin."""\n', encoding="utf-8")
        reg_file.write_text(bootstrap_code, encoding="utf-8")
        plugin_dir_str = str(plugin_dir.resolve())

    return {
        "installed": True,
        "bento_tools_dir": str(bento_tools_dir.resolve()),
        "uc_tools_installed": written_tools,
        "plugin_bridge_dir": plugin_dir_str,
        "layout_lens_src": repo_src,
    }
