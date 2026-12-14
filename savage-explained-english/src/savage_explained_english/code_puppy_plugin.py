"""Code Puppy, `pydantic-ai`, and Universal Constructor (UC) Plugin for Savage Explained English (SEE).

Exposes 5 tools for auditing and applying the 80/20 SEE standard:
1. `see_audit_text`: Audits inline copy (plain text, HTML, Markdown, JS/TS, Python messages).
2. `see_audit_path`: Audits a file or directory using project `see-glossary.json` or a preset.
3. `see_when_to_use`: Advises whether SEE applies to a surface/file and returns a tailored checklist.
4. `see_rules_info`: Queries `SEE_STANDARDS_REGISTRY` and `SEE_PROFILES`.
5. `see_init_glossary`: Creates a starter `see-glossary.json` and `AGENTS.md` SEE block.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from savage_explained_english.engine import advise_when_to_use, audit_path, audit_text
from savage_explained_english.glossary import build_preset_glossary, load_glossary, render_agents_section
from savage_explained_english.standards import SEE_PROFILES, SEE_STANDARDS_REGISTRY, get_standard_spec

TOOL_NAMES: tuple[str, ...] = (
    "see_audit_text",
    "see_audit_path",
    "see_when_to_use",
    "see_rules_info",
    "see_init_glossary",
)

AGENT_SYSTEM_PROMPT = (
    "You have access to Savage Explained English (`see_*` tools), which enforces the 80/20 split "
    "(80% ASD-STE100 precision + 20% plain human explanation). Before editing website copy, UI labels, "
    "onboarding text, error messages, or user docs, call `see_when_to_use` to confirm the right profile, "
    "then audit your changes with `see_audit_path` or `see_audit_text`. Never apply SEE to creative fiction, "
    "verbatim legal clauses, or internal code identifiers."
)


def _compact_report(data: dict[str, Any], max_findings: int = 25) -> dict[str, Any]:
    """Keep tool return compact under Code Puppy's 4,000-char spill threshold."""
    out = dict(data)
    findings = out.get("findings")
    if isinstance(findings, list) and len(findings) > max_findings:
        out["findings_truncated_from"] = len(findings)
        out["findings"] = findings[:max_findings]
    return out


def _build_tool_error(tool_name: str, exc: BaseException) -> dict[str, Any]:
    msg = str(exc).strip() or type(exc).__name__
    return {
        "ok": False,
        "passed": False,
        "tool": tool_name,
        "error_type": type(exc).__name__,
        "error": msg,
        "hint": "Check the target path, profile (web|app_ui|errors|docs|email), or glossary path and retry.",
    }


def see_audit_text(
    text: str,
    format_hint: str = "text",
    profile: str | None = None,
    preset: str | None = None,
    glossary_path: str | None = None,
    min_score: int = 80,
) -> dict[str, Any]:
    """Audit inline copy against Savage Explained English (SEE 80/20)."""
    try:
        glossary = load_glossary(glossary_path=glossary_path, preset=preset)
        report = audit_text(
            text,
            format_hint=format_hint,  # type: ignore[arg-type]
            profile=profile,
            glossary=glossary,
            min_score=min_score,
        )
        return _compact_report(report.model_dump(mode="json"))
    except Exception as exc:  # noqa: BLE001
        return _build_tool_error("see_audit_text", exc)


def see_audit_path(
    target: str,
    profile: str | None = None,
    preset: str | None = None,
    glossary_path: str | None = None,
    min_score: int = 80,
) -> dict[str, Any]:
    """Audit a file or directory against Savage Explained English (SEE 80/20)."""
    try:
        report = audit_path(
            target,
            profile=profile,
            glossary_path=glossary_path,
            preset=preset,
            min_score=min_score,
        )
        return _compact_report(report.model_dump(mode="json"))
    except Exception as exc:  # noqa: BLE001
        return _build_tool_error("see_audit_path", exc)


def see_when_to_use(context: str) -> dict[str, Any]:
    """Advise whether Savage Explained English (SEE) applies to a task or file."""
    try:
        return {"ok": True, **advise_when_to_use(context).model_dump(mode="json")}
    except Exception as exc:  # noqa: BLE001
        return _build_tool_error("see_when_to_use", exc)


def see_rules_info(standard_id: str | None = None) -> dict[str, Any]:
    """Query the SEE standards and profile registry."""
    try:
        if standard_id:
            spec = get_standard_spec(standard_id)
            if spec is None:
                return {"ok": False, "error": f"Unknown SEE standard: {standard_id}"}
            return {"ok": True, "standard": spec.to_dict()}
        return {
            "ok": True,
            "standards": {k: v.to_dict() for k, v in SEE_STANDARDS_REGISTRY.items()},
            "profiles": {k: v.to_dict() for k, v in SEE_PROFILES.items()},
        }
    except Exception as exc:  # noqa: BLE001
        return _build_tool_error("see_rules_info", exc)


def see_init_glossary(
    directory: str,
    preset: str = "default",
    project_name: str | None = None,
    force: bool = False,
) -> dict[str, Any]:
    """Write a starter `see-glossary.json` into `directory` and return an `AGENTS.md` snippet."""
    try:
        target_dir = Path(directory).resolve()
        target_dir.mkdir(parents=True, exist_ok=True)
        out_file = target_dir / "see-glossary.json"
        if out_file.exists() and not force:
            return {"ok": False, "error": f"Glossary already exists: {out_file} (pass force=True to overwrite)"}
        glossary = build_preset_glossary(preset=preset, project_name=project_name)
        out_file.write_text(glossary.to_json(), encoding="utf-8")
        return {
            "ok": True,
            "glossary_path": str(out_file),
            "agents_snippet": render_agents_section(glossary),
        }
    except Exception as exc:  # noqa: BLE001
        return _build_tool_error("see_init_glossary", exc)


def install_into_code_puppy(target_dir: Path | None = None) -> dict[str, Any]:
    """Install the Universal Constructor wrapper for `savage_explained_english` into Code Puppy."""
    repo_src = str(Path(__file__).resolve().parents[1])
    dest_dir = (
        Path(target_dir)
        if target_dir is not None
        else Path.home() / ".code_puppy" / "plugins" / "universal_constructor" / "bento"
    )
    dest_dir.mkdir(parents=True, exist_ok=True)
    dest_file = dest_dir / "savage_explained_english.py"

    wrapper_code = f'''"""Auto-generated Code Puppy Universal Constructor tool for Savage Explained English (SEE)."""

from __future__ import annotations

import sys
from typing import Any

_SEE_SRC = {repo_src!r}
if _SEE_SRC not in sys.path:
    sys.path.insert(0, _SEE_SRC)


def savage_explained_english(
    action: str,
    target: str = "",
    profile: str = "",
    preset: str = "",
    format_hint: str = "text",
    glossary_path: str = "",
    standard_id: str = "",
    min_score: int = 80,
) -> dict[str, Any]:
    """Savage Explained English (SEE) 80/20 copy auditor & applicability advisor.

    Actions:
      - "audit_path": Audit a file or directory (`target`, optional `profile`, `preset`, `glossary_path`).
      - "audit_text": Audit inline text (`target` as text, `format_hint`, optional `profile`, `preset`).
      - "when": Advise whether SEE applies to a task or file (`target` as context description).
      - "rules": Show SEE standards and profiles (optional `standard_id`).
      - "init": Create `see-glossary.json` in `target` directory (optional `preset`).
    """
    from savage_explained_english.code_puppy_plugin import (
        see_audit_path,
        see_audit_text,
        see_init_glossary,
        see_rules_info,
        see_when_to_use,
    )

    act = action.strip().lower()
    if act == "audit_path":
        return see_audit_path(
            target,
            profile=profile or None,
            preset=preset or None,
            glossary_path=glossary_path or None,
            min_score=min_score,
        )
    if act == "audit_text":
        return see_audit_text(
            target,
            format_hint=format_hint or "text",
            profile=profile or None,
            preset=preset or None,
            glossary_path=glossary_path or None,
            min_score=min_score,
        )
    if act == "when":
        return see_when_to_use(target)
    if act == "rules":
        return see_rules_info(standard_id or None)
    if act == "init":
        return see_init_glossary(target or ".", preset=preset or "default")
    return {{"ok": False, "error": f"Unknown action {{action!r}}. Use audit_path, audit_text, when, rules, or init."}}
'''
    dest_file.write_text(wrapper_code, encoding="utf-8")
    return {
        "installed": True,
        "uc_tool_path": str(dest_file.resolve()),
        "src_path": repo_src,
    }
