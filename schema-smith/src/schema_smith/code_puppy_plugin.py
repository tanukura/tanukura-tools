"""Code Puppy & pydantic-ai Plugin for Schema Smith.

Provides:
- 6 agentic tools (`schema_validate`, `schema_translate`, `schema_diff`, `schema_sql_query_plan`,
  `schema_render_diagram`, `schema_standards_info`)
- `get_toolset()` returning `pydantic_ai.toolsets.FunctionToolset(id="schema_smith")`
- `install_into_code_puppy(target_dir=None)` generating `schema_smith.py` Universal Constructor (UC) tool
  (`"name": "schema_smith", "namespace": "bento"`)
- Code Puppy 0.0.x `register_legacy_callbacks()` and `/schema` slash command handler
"""

from __future__ import annotations

import json
import shlex
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

from schema_smith.engine import (
    analyze_sql_query_plan,
    diff_schemas,
    translate_schema,
)
from schema_smith.standards import (
    SCHEMA_STANDARDS_REGISTRY,
    get_standard_spec,
    validate_schema,
)
from schema_smith.visual_feedback import render_schema_er_diagram

TOOL_NAMES: tuple[str, ...] = (
    "schema_validate",
    "schema_translate",
    "schema_diff",
    "schema_sql_query_plan",
    "schema_render_diagram",
    "schema_standards_info",
)

AGENT_SYSTEM_PROMPT = (
    "You have access to Schema Smith (`schema_*` tools), a standards-governed schema validation, "
    "cross-format translation, semantic drift diffing, SQLite `EXPLAIN QUERY PLAN` full-table-scan analyzer, "
    "and Entity-Relationship (ER) visual-feedback studio covering JSON Schema 2020-12, OpenAPI 3.1.0, "
    "Pydantic v2, ISO/IEC 9075 SQL DDL, Protobuf proto3, TypeScript/Zod, and RFC 4180 CSV."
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
        "hint": "Check schema syntax, file path, and format_id/target_format, then retry.",
    }


def _coerce_str_list(val: list[str] | str | None) -> list[str] | None:
    if val is None:
        return None
    if isinstance(val, str):
        s = val.strip()
        if not s:
            return []
        if s.startswith("["):
            try:
                parsed = json.loads(s)
                if isinstance(parsed, list):
                    return [str(x) for x in parsed]
            except Exception:  # noqa: BLE001
                pass
        return [s]
    if isinstance(val, (list, tuple)):
        return [str(x) for x in val]
    return None


def _wrap_vision_return(summary_dict: dict[str, Any], png_bytes: bytes | None) -> Any:
    """Wrap tool output in `pydantic_ai.ToolReturn` with `BinaryContent` PNG attachment when available."""
    summary_dict = _to_json_safe(summary_dict)
    if png_bytes is None:
        return summary_dict
    try:
        from pydantic_ai import BinaryContent, ToolReturn

        light_meta = {
            k: summary_dict[k]
            for k in ("ok", "valid", "format_id", "entity_count", "width", "height", "preview_path")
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


def tool_schema_validate(
    source: str,
    format_id: str | None = None,
    sample_queries: list[str] | str | None = None,
) -> dict[str, Any]:
    """Validate a schema file or raw string against its governing standard (`JSON_SCHEMA`, `OPENAPI`, `PYDANTIC`, `SQL_DDL`, `PROTOBUF`, `TYPESCRIPT`, `CSV`)."""
    try:
        report = validate_schema(source, format_id=format_id, sample_queries=_coerce_str_list(sample_queries))
        return _to_json_safe(report.model_dump())
    except Exception as exc:  # noqa: BLE001
        return _build_tool_error("schema_validate", exc)


def tool_schema_translate(
    source: str,
    target_format: str,
    source_format: str | None = None,
    output_path: str | None = None,
) -> dict[str, Any]:
    """Translate any schema between `PYDANTIC`, `JSON_SCHEMA`, `OPENAPI`, `SQL_DDL`, `PROTOBUF`, `TYPESCRIPT`, and `CSV`."""
    try:
        return _to_json_safe(
            translate_schema(
                source,
                target_format,
                source_format=source_format,
                output_path=output_path,
            )
        )
    except Exception as exc:  # noqa: BLE001
        return _build_tool_error("schema_translate", exc)


def tool_schema_diff(
    old_source: str,
    new_source: str,
    old_format: str | None = None,
    new_format: str | None = None,
) -> dict[str, Any]:
    """Detect breaking vs non-breaking changes and semantic drift across any two schema formats (e.g. comparing SQL DDL against Pydantic v2 or OpenAPI 3.1)."""
    try:
        report = diff_schemas(
            old_source,
            new_source,
            old_format=old_format,
            new_format=new_format,
        )
        return _to_json_safe(report.model_dump())
    except Exception as exc:  # noqa: BLE001
        return _build_tool_error("schema_diff", exc)


def tool_schema_sql_query_plan(
    ddl_sql: str,
    queries: list[str] | str,
) -> dict[str, Any]:
    """Execute SQL DDL in an in-memory SQLite database, run `EXPLAIN QUERY PLAN` on each query, detect full-table scans (`SCAN`), and recommend exact `CREATE INDEX` statements."""
    try:
        return _to_json_safe(analyze_sql_query_plan(ddl_sql, _coerce_str_list(queries) or []))
    except Exception as exc:  # noqa: BLE001
        return _build_tool_error("schema_sql_query_plan", exc)


def tool_schema_render_diagram(
    source: str,
    source_format: str | None = None,
    width: int | float = 960,
    save_preview_path: str | None = None,
) -> Any:
    """Render an Entity-Relationship (ER) & Type Contract Diagram PNG from any schema format with entity cards, field types, `[PK]`/`[REQ]`/`[OPT]`/`[FK]` badges, and foreign-key connector arrows."""
    try:
        fb = render_schema_er_diagram(
            source,
            source_format=source_format,
            width=int(round(float(width or 960))),
            save_preview_path=save_preview_path,
        )
        png_bytes = fb.pop("png_bytes")
        return _wrap_vision_return(fb, png_bytes)
    except Exception as exc:  # noqa: BLE001
        return _build_tool_error("schema_render_diagram", exc)


def tool_schema_standards_info(format_id: str | None = None) -> dict[str, Any]:
    """Query the governing body, standard ID, structural rules, and translation targets for one or all 7 supported schema formats."""
    try:
        if format_id:
            spec = get_standard_spec(format_id)
            if spec is None:
                return {
                    "found": False,
                    "error": f"Unknown schema format '{format_id}'.",
                    "available_formats": sorted(SCHEMA_STANDARDS_REGISTRY.keys()),
                }
            return _to_json_safe({"found": True, "standard": spec.to_dict()})
        return _to_json_safe(
            {
                "count": len(SCHEMA_STANDARDS_REGISTRY),
                "standards": {k: v.to_dict() for k, v in SCHEMA_STANDARDS_REGISTRY.items()},
            }
        )
    except Exception as exc:  # noqa: BLE001
        return _build_tool_error("schema_standards_info", exc)


# Public aliases matching tool names
schema_validate = tool_schema_validate
schema_translate = tool_schema_translate
schema_diff = tool_schema_diff
schema_sql_query_plan = tool_schema_sql_query_plan
schema_render_diagram = tool_schema_render_diagram
schema_standards_info = tool_schema_standards_info


def register_tools_on_target(target: Any) -> dict[str, Callable[..., Any]]:
    """Register all 6 Schema Smith tools on a `pydantic_ai.Agent` or `FunctionToolset`."""
    vision_tools = {
        "schema_render_diagram": tool_schema_render_diagram,
    }
    plain_tools = {
        "schema_validate": tool_schema_validate,
        "schema_translate": tool_schema_translate,
        "schema_diff": tool_schema_diff,
        "schema_sql_query_plan": tool_schema_sql_query_plan,
        "schema_standards_info": tool_schema_standards_info,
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
    """Lightweight `FunctionToolset` compatibility shim when `pydantic_ai` is not installed in the active environment."""

    def __init__(self, *, id: str = "schema_smith") -> None:
        self.id = id
        self.tools: dict[str, Callable[..., Any]] = {}
        self.metadata: dict[str, dict[str, Any] | None] = {}

    def tool_plain(
        self,
        *,
        name: str,
        metadata: dict[str, Any] | None = None,
    ) -> Callable[[Callable[..., Any]], Callable[..., Any]]:
        def _decorator(fn: Callable[..., Any]) -> Callable[..., Any]:
            self.tools[name] = fn
            self.metadata[name] = metadata
            return fn

        return _decorator


def get_toolset() -> Any:
    """Return a configured `pydantic_ai.toolsets.FunctionToolset(id="schema_smith")` with all 6 Schema Smith tools."""
    try:
        from pydantic_ai.toolsets import FunctionToolset

        ft: Any = FunctionToolset(id="schema_smith")
    except ImportError:
        ft = _FallbackFunctionToolset(id="schema_smith")
    register_tools_on_target(ft)
    return ft


# ---------------------------------------------------------------------------
# Slash Command Handler (`/schema`)
# ---------------------------------------------------------------------------


def handle_schema_command(args: Sequence[str]) -> str:
    """Handle `/schema [validate|translate|diff|plan|diagram|standards]` slash command in Code Puppy."""
    if not args:
        return (
            "Schema Smith Commands:\n"
            "  /schema validate <path> [format]           Validate schema against its governing standard\n"
            "  /schema translate <src> <target_fmt> [out] Translate between PYDANTIC, JSON_SCHEMA, OPENAPI, SQL_DDL, PROTOBUF, TYPESCRIPT, CSV\n"
            "  /schema diff <old> <new>                   Cross-format breaking-change & drift analyzer\n"
            "  /schema plan <ddl.sql> <query>             Run SQLite EXPLAIN QUERY PLAN & index recommender\n"
            "  /schema diagram <src> [out.png]            Render Pillow Entity-Relationship (ER) diagram PNG\n"
            "  /schema standards [format]                 List governing bodies & structural rules"
        )
    sub = args[0].lower()
    if sub == "standards":
        fmt = args[1] if len(args) > 1 else None
        return json.dumps(tool_schema_standards_info(fmt), indent=2)
    if sub == "validate" and len(args) >= 2:
        fmt = args[2] if len(args) >= 3 else None
        return json.dumps(tool_schema_validate(args[1], format_id=fmt), indent=2)
    if sub == "translate" and len(args) >= 3:
        out = args[3] if len(args) >= 4 else None
        return json.dumps(tool_schema_translate(args[1], args[2], output_path=out), indent=2)
    if sub == "diff" and len(args) >= 3:
        return json.dumps(tool_schema_diff(args[1], args[2]), indent=2)
    if sub == "plan" and len(args) >= 3:
        return json.dumps(tool_schema_sql_query_plan(args[1], list(args[2:])), indent=2)
    if sub == "diagram" and len(args) >= 2:
        out = args[2] if len(args) >= 3 else str(Path(args[1]).with_suffix(".er.png"))
        fb = render_schema_er_diagram(args[1], save_preview_path=out)
        fb.pop("png_bytes", None)
        return json.dumps(fb, indent=2)
    return "Invalid `/schema` arguments. Run `/schema` for usage."


# ---------------------------------------------------------------------------
# Code Puppy 0.0.x Compatibility Callbacks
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
    """Register Schema Smith with Code Puppy's `code_puppy.callbacks` system when available."""
    try:
        from code_puppy.callbacks import register_callback
    except ImportError:
        return False

    def _register_tools() -> list[dict[str, Any]]:
        all_tools = {
            "schema_validate": (tool_schema_validate, False),
            "schema_translate": (tool_schema_translate, False),
            "schema_diff": (tool_schema_diff, False),
            "schema_sql_query_plan": (tool_schema_sql_query_plan, False),
            "schema_render_diagram": (tool_schema_render_diagram, True),
            "schema_standards_info": (tool_schema_standards_info, False),
        }
        entries: list[dict[str, Any]] = []
        for name, (fn, is_vision) in all_tools.items():

            def _bind(t_name: str, t_fn: Callable[..., Any], native: bool) -> Callable[[Any], Any]:
                def _register_one(target: Any) -> Any:
                    if native:
                        return target.tool_plain(name=t_name, metadata={"code_mode_native": True})(t_fn)
                    return target.tool_plain(name=t_name)(t_fn)

                return _register_one

            entries.append({"name": name, "register_func": _bind(name, fn, is_vision)})
        return entries

    def _register_agent_tools(agent_name: str | None = None) -> list[str]:
        del agent_name
        return list(TOOL_NAMES)

    def _load_prompt() -> str:
        return AGENT_SYSTEM_PROMPT

    def _custom_help() -> list[tuple[str, str]]:
        return [
            (
                "schema",
                "狸 Standards-governed schema validation, translation, diffing, SQL query plan & ER diagram studio",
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
        if name != "schema":
            return None
        try:
            tokens = shlex.split(command) if command.strip() else []
        except ValueError as exc:
            _emit_info(f"Invalid command quoting: {exc}")
            return True
        rest = tokens[1:] if tokens and tokens[0].lstrip("/") == "schema" else tokens
        _emit_info(handle_schema_command(rest))
        return True

    register_callback("register_tools", _register_tools)
    register_callback("register_agent_tools", _register_agent_tools)
    register_callback("load_prompt", _load_prompt)
    register_callback("custom_command_help", _custom_help)
    register_callback("custom_command", _custom_command)
    return True


def install_into_code_puppy(target_dir: str | Path | None = None) -> dict[str, Any]:
    """Install the `schema_smith.py` Universal Constructor (UC) tool into `~/.code_puppy/tools/bento`."""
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
    "name": "schema_smith",
    "namespace": "bento",
    "description": (
        "Standards-governed schema validator, cross-format translator, semantic drift differ, "
        "SQLite EXPLAIN QUERY PLAN analyzer, and ER diagram visual-feedback engine "
        "(actions: standards, validate, translate, diff, query_plan, diagram)."
    ),
    "enabled": True,
    "version": "0.1.0",
    "author": "tanukura",
    "created_at": "2026-11-26T00:00:00",
}}

_SCHEMA_SMITH_SRC = {repo_src!r}
_SCHEMA_SMITH_SITE = {venv_site!r}
if _SCHEMA_SMITH_SRC not in sys.path and Path(_SCHEMA_SMITH_SRC).exists():
    sys.path.insert(0, _SCHEMA_SMITH_SRC)
if _SCHEMA_SMITH_SITE not in sys.path and Path(_SCHEMA_SMITH_SITE).exists():
    sys.path.append(_SCHEMA_SMITH_SITE)


def schema_smith(
    action: str = "standards",
    source: str = "",
    second_source: str = "",
    format_id: str = "",
    target_format: str = "PYDANTIC",
    output_path: str = "",
    queries: list[str] | None = None,
    width: int = 960,
) -> dict[str, Any]:
    """Execute any Schema Smith validation, translation, diff, SQL query plan, or ER diagram action."""
    from schema_smith.code_puppy_plugin import (
        _build_tool_error,
        _to_json_safe,
        tool_schema_diff,
        tool_schema_sql_query_plan,
        tool_schema_standards_info,
        tool_schema_translate,
        tool_schema_validate,
    )
    from schema_smith.visual_feedback import render_schema_er_diagram

    try:
        act = action.strip().lower()
        if act == "standards":
            return tool_schema_standards_info(format_id or None)
        if act == "validate":
            return tool_schema_validate(source, format_id=format_id or None, sample_queries=queries)
        if act == "translate":
            return tool_schema_translate(
                source,
                target_format=target_format,
                source_format=format_id or None,
                output_path=output_path or None,
            )
        if act == "diff":
            return tool_schema_diff(
                source,
                second_source,
                old_format=format_id or None,
                new_format=target_format if target_format and target_format != "PYDANTIC" else None,
            )
        if act in ("query_plan", "plan"):
            return tool_schema_sql_query_plan(source, queries or [])
        if act in ("diagram", "er_diagram"):
            fb = render_schema_er_diagram(
                source,
                source_format=format_id or None,
                width=width,
                save_preview_path=output_path or None,
            )
            fb["png_byte_length"] = len(fb.pop("png_bytes", b""))
            return _to_json_safe(fb)
        return {{"ok": False, "error": f"Unknown schema_smith action '{{action}}'."}}
    except Exception as exc:  # noqa: BLE001
        return _build_tool_error("schema_smith", exc)
'''

    uc_file = bento_tools_dir / "schema_smith.py"
    uc_file.write_text(uc_code, encoding="utf-8")
    if target_dir is None:
        uc_bento_dir = Path.home() / ".code_puppy" / "plugins" / "universal_constructor" / "bento"
        uc_bento_dir.mkdir(parents=True, exist_ok=True)
        (uc_bento_dir / "schema_smith.py").write_text(uc_code, encoding="utf-8")
    return {
        "installed": True,
        "tool_name": "bento.schema_smith",
        "uc_tool_path": str(uc_file.resolve()),
        "target_dir": str(bento_tools_dir.resolve()),
    }
