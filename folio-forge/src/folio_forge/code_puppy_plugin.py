"""Code Puppy, pydantic-ai FunctionToolset, and Universal Constructor (UC) Plugin for Folio Forge.

Exposes 7 agentic document engineering tools:
- `folio_render_contact_sheet`
- `folio_create`
- `folio_inspect`
- `folio_validate`
- `folio_convert`
- `folio_redline_diff`
- `folio_standards_info`
"""

from __future__ import annotations

import json
import shlex
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

from folio_forge.engine import (
    convert_document,
    create_document,
    inspect_document,
    redline_diff,
)
from folio_forge.standards import (
    DOCUMENT_STANDARDS_REGISTRY,
    get_standard_spec,
    validate_document_standard,
)
from folio_forge.visual_feedback import render_document_contact_sheet

TOOL_NAMES: tuple[str, ...] = (
    "folio_render_contact_sheet",
    "folio_create",
    "folio_inspect",
    "folio_validate",
    "folio_convert",
    "folio_redline_diff",
    "folio_standards_info",
)

AGENT_SYSTEM_PROMPT = (
    "You have access to Folio Forge (`folio_*` tools), a standards-governed universal "
    "document studio and multi-page visual contact-sheet verifier supporting PDF (ISO 32000-2), "
    "DOCX/XLSX/PPTX (ISO/IEC 29500 / ECMA-376), ODT (ISO/IEC 26300), EPUB (W3C EPUB 3.3), "
    "and MARKDOWN (IETF RFC 7763 / GFM). Whenever you create or convert a document, use "
    "`folio_render_contact_sheet` or `folio_create` to visually inspect pagination, table "
    "margins, right-margin overflows, and orphan headings."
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
        "hint": "Check the document path, format, and section structure, then retry.",
    }


def _coerce_sections(val: list[dict[str, Any]] | dict[str, Any] | str | None) -> list[dict[str, Any]] | None:
    if val is None:
        return None
    if isinstance(val, dict):
        return [val]
    if isinstance(val, str):
        s = val.strip()
        if not s or s.lower() in ("none", "null"):
            return None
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
        return [{"heading": "Content", "level": 1, "paragraphs": [s]}]
    if isinstance(val, (list, tuple)):
        return [x for x in val if isinstance(x, dict)]
    return None


def _wrap_vision_return(
    summary_dict: dict[str, Any],
    png_bytes: bytes | None,
) -> Any:
    """Wrap tool output in `pydantic_ai.ToolReturn` with `BinaryContent` PNG attachment when available."""
    summary_dict = _to_json_safe(summary_dict)
    if png_bytes is None:
        return summary_dict
    try:
        from pydantic_ai import BinaryContent, ToolReturn

        light_meta = {
            k: summary_dict[k]
            for k in ("ok", "valid", "format_id", "path", "output_path", "page_count")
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


def folio_render_contact_sheet(
    source_path: str,
    max_pages: int | float = 4,
    page_width: int | float = 420,
    page_height: int | float = 594,
    save_preview_path: str | None = None,
) -> Any:
    """Paginate a document and render a Multi-Page Visual Contact-Sheet PNG with margin guides, overflow badges, and orphan-heading warnings."""
    try:
        res = render_document_contact_sheet(
            source_path,
            max_pages=max(1, int(round(float(max_pages or 4)))),
            page_width=max(64, int(round(float(page_width or 420)))),
            page_height=max(64, int(round(float(page_height or 594)))),
            save_preview_path=save_preview_path,
        )
        png_bytes = res.pop("png_bytes")
        return _wrap_vision_return(res, png_bytes)
    except Exception as exc:  # noqa: BLE001
        return _build_tool_error("folio_render_contact_sheet", exc)


def folio_create(
    output_path: str,
    title: str = "Untitled Document",
    author: str = "Tanukura",
    sections: list[dict[str, Any]] | dict[str, Any] | str | None = None,
    include_contact_sheet: bool = True,
) -> Any:
    """Create a standards-compliant document (.docx, .xlsx, .pptx, .odt, .epub, .pdf, or .md) and optionally return a rendered multi-page contact sheet."""
    try:
        created = create_document(
            output_path,
            title=title,
            author=author,
            sections=_coerce_sections(sections),
        )
        if not include_contact_sheet:
            return _to_json_safe(created)
        sheet = render_document_contact_sheet(output_path)
        png_bytes = sheet.pop("png_bytes")
        created["contact_sheet"] = sheet
        return _wrap_vision_return(created, png_bytes)
    except Exception as exc:  # noqa: BLE001
        return _build_tool_error("folio_create", exc)


def folio_inspect(source_path: str) -> dict[str, Any]:
    """Inspect a document against its governing specification, extracting headings, paragraphs, tables, metadata, pagination, and structural warnings."""
    try:
        return _to_json_safe(inspect_document(source_path).model_dump())
    except Exception as exc:  # noqa: BLE001
        return _build_tool_error("folio_inspect", exc)


def folio_validate(source_path: str, format_hint: str | None = None) -> dict[str, Any]:
    """Validate a document against its organizing body's specification (ISO 32000-2, ISO/IEC 29500, ISO/IEC 26300, W3C EPUB 3.3, RFC 7763)."""
    try:
        return _to_json_safe(validate_document_standard(source_path, format_hint=format_hint).model_dump())
    except Exception as exc:  # noqa: BLE001
        return _build_tool_error("folio_validate", exc)


def folio_convert(source_path: str, output_path: str) -> dict[str, Any]:
    """Convert structured sections, headings, paragraphs, and tables between any supported document formats (.md, .docx, .xlsx, .pptx, .odt, .epub, .pdf)."""
    try:
        return _to_json_safe(convert_document(source_path, output_path))
    except Exception as exc:  # noqa: BLE001
        return _build_tool_error("folio_convert", exc)


def folio_redline_diff(doc_a: str, doc_b: str) -> dict[str, Any]:
    """Compare two documents (even across formats, e.g. .md vs .docx) paragraph-by-paragraph and section-by-section, returning similarity and unified redline markup."""
    try:
        return _to_json_safe(redline_diff(doc_a, doc_b).model_dump())
    except Exception as exc:  # noqa: BLE001
        return _build_tool_error("folio_redline_diff", exc)


def folio_standards_info(format_id: str | None = None) -> dict[str, Any]:
    """Query governing bodies, standard IDs, MIME types, container types, and structural compliance rules for one or all 7 supported document formats."""
    try:
        if format_id:
            spec = get_standard_spec(format_id)
            if spec is None:
                return {
                    "found": False,
                    "error": f"Unknown document format '{format_id}'.",
                    "available_formats": sorted(DOCUMENT_STANDARDS_REGISTRY.keys()),
                }
            return _to_json_safe({"found": True, "standard": spec.to_dict()})
        return _to_json_safe(
            {
                "count": len(DOCUMENT_STANDARDS_REGISTRY),
                "standards": {k: v.to_dict() for k, v in DOCUMENT_STANDARDS_REGISTRY.items()},
            }
        )
    except Exception as exc:  # noqa: BLE001
        return _build_tool_error("folio_standards_info", exc)


# Provide `tool_folio_*` aliases for symmetry
tool_folio_render_contact_sheet = folio_render_contact_sheet
tool_folio_create = folio_create
tool_folio_inspect = folio_inspect
tool_folio_validate = folio_validate
tool_folio_convert = folio_convert
tool_folio_redline_diff = folio_redline_diff
tool_folio_standards_info = folio_standards_info


def register_tools_on_target(target: Any) -> dict[str, Callable[..., Any]]:
    """Register all 7 Folio Forge tools on a `pydantic_ai.Agent` or `FunctionToolset`."""
    vision_tools = {
        "folio_render_contact_sheet": folio_render_contact_sheet,
        "folio_create": folio_create,
    }
    plain_tools = {
        "folio_inspect": folio_inspect,
        "folio_validate": folio_validate,
        "folio_convert": folio_convert,
        "folio_redline_diff": folio_redline_diff,
        "folio_standards_info": folio_standards_info,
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
    """Lightweight fallback `FunctionToolset` when `pydantic_ai` is not installed in the environment."""

    def __init__(self, *, id: str = "folio_forge") -> None:
        self.id = id
        self.tools: dict[str, Callable[..., Any]] = {}
        self.metadata: dict[str, dict[str, Any]] = {}

    def tool_plain(
        self,
        name: str | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> Callable[[Callable[..., Any]], Callable[..., Any]]:
        def _decorator(fn: Callable[..., Any]) -> Callable[..., Any]:
            tname = name or fn.__name__
            self.tools[tname] = fn
            if metadata:
                self.metadata[tname] = dict(metadata)
            return fn

        return _decorator


def get_toolset() -> Any:
    """Return a `pydantic_ai.toolsets.FunctionToolset(id="folio_forge")` with all 7 tools registered."""
    try:
        from pydantic_ai.toolsets import FunctionToolset

        ft: Any = FunctionToolset(id="folio_forge")
    except ImportError:
        ft = _FallbackFunctionToolset(id="folio_forge")
    register_tools_on_target(ft)
    return ft


def handle_folio_command(args: Sequence[str]) -> str:
    """Handle `/folio [standards|validate|inspect|convert|redline|sheet]` slash command."""
    if not args:
        return (
            "Folio Forge Document Commands:\n"
            "  /folio standards [format]       Show governing body & specification rules\n"
            "  /folio validate <path>          Validate document against governing standard\n"
            "  /folio inspect <path>           Extract headings, paragraphs, tables & layout warnings\n"
            "  /folio convert <src> <dst>      Convert between .md, .docx, .xlsx, .pptx, .odt, .epub, .pdf\n"
            "  /folio redline <a> <b>          Cross-format clause-by-clause redline diff\n"
            "  /folio sheet <path> [out.png]   Render multi-page visual contact-sheet PNG"
        )
    sub = args[0].lower()
    if sub == "standards":
        fmt = args[1] if len(args) > 1 else None
        return json.dumps(folio_standards_info(fmt), indent=2)
    if sub == "validate" and len(args) >= 2:
        return json.dumps(folio_validate(args[1]), indent=2)
    if sub == "inspect" and len(args) >= 2:
        return json.dumps(folio_inspect(args[1]), indent=2)
    if sub == "convert" and len(args) >= 3:
        return json.dumps(folio_convert(args[1], args[2]), indent=2)
    if sub == "redline" and len(args) >= 3:
        return json.dumps(folio_redline_diff(args[1], args[2]), indent=2)
    if sub == "sheet" and len(args) >= 2:
        out = args[2] if len(args) >= 3 else str(Path(args[1]).with_suffix(".sheet.png"))
        res = render_document_contact_sheet(args[1], save_preview_path=out)
        res.pop("png_bytes", None)
        return json.dumps(res, indent=2)
    return "Invalid `/folio` arguments. Run `/folio` for usage."


def register_legacy_callbacks() -> bool:
    """Register Folio Forge with Code Puppy's `code_puppy.callbacks` system when available."""
    try:
        from code_puppy.callbacks import register_callback
    except ImportError:
        return False

    def _register_tools() -> list[dict[str, Any]]:
        single_registrars: list[dict[str, Any]] = []
        all_map = {
            "folio_render_contact_sheet": (folio_render_contact_sheet, True),
            "folio_create": (folio_create, True),
            "folio_inspect": (folio_inspect, False),
            "folio_validate": (folio_validate, False),
            "folio_convert": (folio_convert, False),
            "folio_redline_diff": (folio_redline_diff, False),
            "folio_standards_info": (folio_standards_info, False),
        }
        for name, (fn, is_vision) in all_map.items():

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
                "folio",
                "狸 Standards-governed universal document studio & contact-sheet verifier",
            )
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
        if name != "folio":
            return None
        try:
            tokens = shlex.split(command) if command.strip() else []
        except ValueError as exc:
            _emit_info(f"Invalid command quoting: {exc}")
            return True
        rest = tokens[1:] if tokens and tokens[0].lstrip("/") == "folio" else tokens
        _emit_info(handle_folio_command(rest))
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
    """Generate and install `folio_forge.py` Universal Constructor (UC) tool in namespace `bento`."""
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

    path_bootstrap = f"""_FOLIO_SRC = {repo_src!r}
_FOLIO_SITE = {venv_site!r}
if _FOLIO_SRC not in sys.path and Path(_FOLIO_SRC).exists():
    sys.path.insert(0, _FOLIO_SRC)
if _FOLIO_SITE not in sys.path and Path(_FOLIO_SITE).exists():
    sys.path.append(_FOLIO_SITE)
"""

    folio_forge_uc = (
        header_imports
        + '''TOOL_META = {
    "name": "folio_forge",
    "namespace": "bento",
    "description": (
        "Standards-governed universal document studio & multi-page visual contact-sheet layout verifier "
        "across PDF (ISO 32000-2), DOCX/XLSX/PPTX (ISO/IEC 29500 / ECMA-376), ODT (ISO/IEC 26300), "
        "EPUB (W3C EPUB 3.3), and MARKDOWN (RFC 7763 / GFM). Actions: standards, validate, inspect, "
        "create, convert, redline_diff, render_contact_sheet."
    ),
    "enabled": True,
    "version": "0.1.0",
    "author": "tanukura",
    "created_at": "2026-11-26T00:00:00",
}

'''
        + path_bootstrap
        + '''

def folio_forge(
    action: str = "standards",
    source_path: str = "",
    output_path: str = "",
    second_source_path: str = "",
    format_id: str = "",
    title: str = "Untitled Document",
    author: str = "Tanukura",
    sections_json: str = "",
    max_pages: int = 4,
    page_width: int = 420,
    page_height: int = 594,
) -> dict[str, Any]:
    """Run any Folio Forge standards-governed document or visual contact-sheet operation.

    Args:
        action: One of "standards", "validate", "inspect", "create", "convert", "redline_diff", "render_contact_sheet".
        source_path: Input document path (.pdf, .docx, .xlsx, .pptx, .odt, .epub, .md).
        output_path: Destination document path or contact-sheet PNG preview path.
        second_source_path: Second document path for `redline_diff`.
        format_id: Optional format ID or extension for `standards` / `validate`.
        title: Document title for `create`.
        author: Document author for `create`.
        sections_json: JSON array of section dicts `[{"heading": "...", "level": 1, "paragraphs": [...], "table": [...]}]` for `create`.
        max_pages: Maximum pages to render on contact sheet (default 4).
        page_width: Page width in pixels on contact sheet (default 420).
        page_height: Page height in pixels on contact sheet (default 594).
    """
    from folio_forge.code_puppy_plugin import _build_tool_error, _coerce_sections, _to_json_safe, folio_standards_info
    from folio_forge.engine import convert_document, create_document, inspect_document, redline_diff
    from folio_forge.standards import validate_document_standard
    from folio_forge.visual_feedback import render_document_contact_sheet

    try:
        act = action.strip().lower()
        if act == "standards":
            return folio_standards_info(format_id or None)
        if act == "validate":
            return _to_json_safe(validate_document_standard(source_path, format_hint=format_id or None).model_dump())
        if act == "inspect":
            return _to_json_safe(inspect_document(source_path).model_dump())
        if act == "create":
            sections = _coerce_sections(sections_json) if sections_json.strip() else None
            target = output_path or source_path
            return _to_json_safe(create_document(target, title=title, author=author, sections=sections))
        if act == "convert":
            return _to_json_safe(convert_document(source_path, output_path))
        if act in ("redline_diff", "redline", "diff"):
            return _to_json_safe(redline_diff(source_path, second_source_path).model_dump())
        if act in ("render_contact_sheet", "contact_sheet", "sheet"):
            res = render_document_contact_sheet(
                source_path,
                max_pages=max_pages,
                page_width=page_width,
                page_height=page_height,
                save_preview_path=output_path or None,
            )
            res.pop("png_bytes", None)
            return _to_json_safe(res)
        return {"ok": False, "error": f"Unknown folio_forge action {action!r}"}
    except Exception as exc:  # noqa: BLE001
        return _build_tool_error("folio_forge", exc)
'''
    )

    dest_file = bento_tools_dir / "folio_forge.py"
    dest_file.write_text(folio_forge_uc, encoding="utf-8")
    written_tools = [str(dest_file.resolve())]

    if target_dir is None:
        uc_bento_dir = Path.home() / ".code_puppy" / "plugins" / "universal_constructor" / "bento"
        uc_bento_dir.mkdir(parents=True, exist_ok=True)
        uc_dest = uc_bento_dir / "folio_forge.py"
        uc_dest.write_text(folio_forge_uc, encoding="utf-8")
        written_tools.append(str(uc_dest.resolve()))

    plugin_dir_str: str | None = None
    if also_install_plugin_bridge and target_dir is None:
        plugins_root = Path.home() / ".code_puppy" / "plugins"
        plugin_dir = plugins_root / "folio_forge"
        plugin_dir.mkdir(parents=True, exist_ok=True)
        init_file = plugin_dir / "__init__.py"
        reg_file = plugin_dir / "register_callbacks.py"
        bootstrap_code = (
            '"""Auto-generated Code Puppy drop-in bridge for Tanukura Folio Forge."""\n\n'
            + header_imports
            + path_bootstrap
            + "\nfrom folio_forge.code_puppy_plugin import register_legacy_callbacks  # noqa: E402\n\n"
            "register_legacy_callbacks()\n"
        )
        init_file.write_text('"""Folio Forge Code Puppy Plugin."""\n', encoding="utf-8")
        reg_file.write_text(bootstrap_code, encoding="utf-8")
        plugin_dir_str = str(plugin_dir.resolve())

    return {
        "installed": True,
        "bento_tools_dir": str(bento_tools_dir.resolve()),
        "uc_tools_installed": written_tools,
        "plugin_bridge_dir": plugin_dir_str,
        "folio_forge_src": repo_src,
    }


__all__ = [
    "AGENT_SYSTEM_PROMPT",
    "TOOL_NAMES",
    "folio_convert",
    "folio_create",
    "folio_inspect",
    "folio_redline_diff",
    "folio_render_contact_sheet",
    "folio_standards_info",
    "folio_validate",
    "get_toolset",
    "handle_folio_command",
    "install_into_code_puppy",
    "register_legacy_callbacks",
    "register_tools_on_target",
]
