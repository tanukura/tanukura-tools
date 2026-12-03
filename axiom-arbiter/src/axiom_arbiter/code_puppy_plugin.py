"""Code Puppy / pydantic-ai tool surface for Axiom Arbiter (6 tools, `axiom_*`)."""

from __future__ import annotations

import json
import shlex
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

from axiom_arbiter.card import render_audit_card
from axiom_arbiter.lean import compare_challenge_solution
from axiom_arbiter.numeric import SandboxError, run_numeric_check
from axiom_arbiter.pipeline import run_science_pipeline
from axiom_arbiter.premises import flag_conditional_premises
from axiom_arbiter.receipts import generate_signing_keypair
from axiom_arbiter.standards import STANDARDS_REGISTRY, get_standard_spec, list_standards

CODE_MODE_NATIVE: dict[str, Any] = {"code_mode_native": True}

TOOL_NAMES: tuple[str, ...] = (
    "axiom_compare_challenge",
    "axiom_run_numeric_check",
    "axiom_flag_conditionals",
    "axiom_verify_claim",
    "axiom_render_audit_card",
    "axiom_standards_info",
)

AGENT_SYSTEM_PROMPT = (
    "You have access to Axiom Arbiter (`axiom_*` tools), a formal + empirical claim verifier. "
    "`axiom_compare_challenge` checks a Lean 4 Solution proves the frozen Challenge statement verbatim using only "
    "propext, Classical.choice and Quot.sound (no sorry, custom axioms, native_decide or unsafe). A result is only "
    "'VERIFIED_FORMAL' when the Lean kernel actually ran; otherwise it is at most 'STATIC_ONLY_UNVERIFIED' - never "
    "report it as proven. `axiom_run_numeric_check` runs seeded deterministic numerical claims in a sandbox. "
    "`axiom_flag_conditionals` surfaces assumptions that qualify a result; always report them."
)


def _to_json_safe(value: Any) -> Any:
    try:
        from pydantic_core import to_jsonable_python

        return to_jsonable_python(value, fallback=str)
    except Exception:  # noqa: BLE001
        if isinstance(value, dict):
            return {str(k): _to_json_safe(v) for k, v in value.items()}
        if isinstance(value, (list, tuple, set)):
            return [_to_json_safe(v) for v in value]
        return str(value) if isinstance(value, Path) else value


def _build_tool_error(tool_name: str, exc: BaseException) -> dict[str, Any]:
    return {"ok": False, "success": False, "tool": tool_name, "error_type": type(exc).__name__,
            "error": str(exc).strip() or type(exc).__name__, "hint": "Check the Lean source / numeric spec and retry."}


def _author_keypair() -> dict[str, Any] | None:
    """Best-effort receipt authorship key; None when `cipher-crest[signing]` is unavailable (unsigned receipt)."""
    try:
        return generate_signing_keypair()
    except (ImportError, RuntimeError):
        return None


def _read_source(value: str) -> str:
    """Accept either inline text or a path to a file."""
    if "\n" not in value and len(value) < 1024:
        p = Path(value)
        if p.is_file():
            return p.read_text(encoding="utf-8-sig")
    return value


def _spec_obj(spec: dict[str, Any] | str) -> dict[str, Any]:
    if isinstance(spec, dict):
        return spec
    text = _read_source(spec)
    obj = json.loads(text)
    if not isinstance(obj, dict):
        raise SandboxError("numeric spec must be a JSON object")
    return obj


def axiom_compare_challenge(
    challenge_lean: str,
    solution_lean: str,
    theorem: str | None = None,
    use_lean: bool = True,
    lean_executable: str | None = None,
    lake_project: str | None = None,
) -> dict[str, Any]:
    """Compare a frozen Lean 4 Challenge with a Solution: statement identity, forbidden constructs and `#print axioms`."""
    try:
        return _to_json_safe(compare_challenge_solution(
            _read_source(challenge_lean), _read_source(solution_lean), theorem=theorem, use_lean=use_lean,
            lean_executable=lean_executable, lake_project=lake_project))
    except Exception as exc:  # noqa: BLE001
        return _build_tool_error("axiom_compare_challenge", exc)


def axiom_run_numeric_check(spec: dict[str, Any] | str) -> dict[str, Any]:
    """Run a seeded numerical claim: `{seed, trials, vars:{name:{dist,...}}, assume?, assert}` in the AST sandbox."""
    try:
        return _to_json_safe(run_numeric_check(_spec_obj(spec)))
    except Exception as exc:  # noqa: BLE001
        return _build_tool_error("axiom_run_numeric_check", exc)


def axiom_flag_conditionals(text_or_path: str) -> dict[str, Any]:
    """List assumptions / counterfactual / conjectural premises that qualify a paper's claim."""
    try:
        flags = flag_conditional_premises(_read_source(text_or_path))
        return {"ok": True, "count": len(flags), "flags": flags}
    except Exception as exc:  # noqa: BLE001
        return _build_tool_error("axiom_flag_conditionals", exc)


def _tool_return(summary: dict[str, Any], png_bytes: bytes, metadata: dict[str, Any]) -> Any:
    """Wrap a JSON-safe summary plus its audit-card PNG in `pydantic_ai.ToolReturn` (plain dict if unavailable)."""
    try:
        from pydantic_ai import BinaryContent, ToolReturn
    except ImportError:
        return summary
    return ToolReturn(
        return_value=summary,
        content=[BinaryContent(data=png_bytes, media_type="image/png")],
        metadata=metadata,
    )


def _attach_card(report: dict[str, Any], solution_text: str, save_path: str | None, *, render: bool) -> Any:
    if not render and not save_path:
        return report
    card = render_audit_card(report, solution_text=solution_text, save_path=save_path)
    png = card.pop("png_bytes")
    enriched = {**report, "audit_card": _to_json_safe(card)}
    return _tool_return(enriched, png, {"verdict": report.get("verdict"), "status": report.get("status")})


def axiom_verify_claim(
    challenge_lean: str,
    solution_lean: str,
    numeric_spec: dict[str, Any] | str | None = None,
    paper_text: str | None = None,
    theorem: str | None = None,
    paper_id: str = "",
    claim_id: str = "",
    use_lean: bool = True,
    lean_executable: str | None = None,
    lake_project: str | None = None,
    render_card: bool = True,
    save_card_path: str | None = None,
) -> Any:
    """Full pipeline: formal comparison + numeric sandbox + premise flags + audit card + ScienceVerificationReceipt."""
    try:
        sol = _read_source(solution_lean)
        run = run_science_pipeline(
            _read_source(challenge_lean),
            sol,
            numeric_spec=_spec_obj(numeric_spec) if numeric_spec is not None else None,
            paper_text=_read_source(paper_text) if paper_text else None,
            theorem=theorem,
            use_lean=use_lean,
            lean_executable=lean_executable,
            lake_project=lake_project,
            save_card_path=save_card_path,
            paper_id=paper_id,
            claim_id=claim_id,
        )
        report = _to_json_safe(
            {
                **run.report,
                "status": run.receipt["status"],
                "receipt": {"spec": run.receipt["spec"], "predicate": run.receipt["predicate"]},
                "audit_card": {k: v for k, v in run.card.items() if k != "png_bytes"},
            }
        )
        if not render_card:
            return report
        return _tool_return(report, run.png_bytes, {"verdict": report.get("verdict"), "status": report.get("status")})
    except Exception as exc:  # noqa: BLE001
        return _build_tool_error("axiom_verify_claim", exc)


def axiom_verify_tool(
    challenge_path: str,
    solution_path: str,
    numerical_script_path: str | None = None,
    seed: int = 0,
    theorem: str | None = None,
    use_mock_fallback: bool = False,
    save_audit_card_path: str | None = None,
    receipts_dir: str | None = None,
) -> Any:
    """Verify a Challenge/Solution pair from file paths (plus an optional seeded numerical script) end to end.

    Writes the 4-panel audit card to `save_audit_card_path`, signs the ScienceVerificationReceipt and, when a Bento
    `receipts_dir` is given, appends it to the signed Merkle ledger. Returns the summary plus the audit-card PNG.
    `use_mock_fallback` skips the Lean kernel, so the verdict stays at most `STATIC_ONLY_UNVERIFIED`.
    """
    try:
        challenge_text = Path(challenge_path).read_text(encoding="utf-8-sig")
        solution_text = Path(solution_path).read_text(encoding="utf-8-sig")
        script_text = Path(numerical_script_path).read_text(encoding="utf-8-sig") if numerical_script_path else None
        run = run_science_pipeline(
            challenge_text,
            solution_text,
            numerical_script=script_text,
            seed=seed,
            theorem=theorem,
            use_lean=not use_mock_fallback,
            save_card_path=save_audit_card_path,
            sign_with=_author_keypair(),
            receipts_dir=receipts_dir,
        )
        summary: dict[str, Any] = {
            "ok": True,
            "verified": run.report["verified"],
            "verdict": run.report["verdict"],
            "status": run.receipt["status"],
            "numeric": run.report["numeric"],
            "conditional_premises": run.report["conditional_premises"],
            "audit_card": {k: v for k, v in run.card.items() if k != "png_bytes"},
            "science_receipt": {
                "spec": run.receipt["spec"],
                "predicate": run.receipt["predicate"],
                "jws": run.receipt.get("jws"),
            },
        }
        if run.receipt_statement is not None:
            summary["receipt"] = run.receipt_statement
        return _tool_return(
            _to_json_safe(summary),
            run.png_bytes,
            {"verdict": run.report["verdict"], "status": run.receipt["status"], "code_mode_native": True},
        )
    except Exception as exc:  # noqa: BLE001
        return _build_tool_error("axiom_verify_tool", exc)


# Legacy Code Puppy name for the same file-path driver.
tool_axiom_verify = axiom_verify_tool


def axiom_render_audit_card(report: dict[str, Any], solution_lean: str = "", save_path: str | None = None) -> Any:
    """Render the 4-panel Proof & Verification Audit Card PNG for an existing report."""
    try:
        sol = _read_source(solution_lean) if solution_lean else ""
        return _attach_card(_to_json_safe(report), sol, save_path, render=True)
    except Exception as exc:  # noqa: BLE001
        return _build_tool_error("axiom_render_audit_card", exc)


def axiom_standards_info(standard_id: str | None = None) -> dict[str, Any]:
    """Describe the verification standards enforced by Axiom Arbiter."""
    try:
        if standard_id:
            spec = get_standard_spec(standard_id)
            if spec is None:
                return {"found": False, "error": f"Unknown standard {standard_id!r}.",
                        "available_standards": sorted(STANDARDS_REGISTRY)}
            return {"found": True, "standard": spec.to_dict()}
        return {"count": len(STANDARDS_REGISTRY), "standards": list_standards()}
    except Exception as exc:  # noqa: BLE001
        return _build_tool_error("axiom_standards_info", exc)


TOOL_FUNCTIONS: dict[str, Callable[..., Any]] = {
    "axiom_compare_challenge": axiom_compare_challenge,
    "axiom_run_numeric_check": axiom_run_numeric_check,
    "axiom_flag_conditionals": axiom_flag_conditionals,
    "axiom_verify_claim": axiom_verify_claim,
    "axiom_render_audit_card": axiom_render_audit_card,
    "axiom_standards_info": axiom_standards_info,
}


class _FallbackFunctionToolset:
    def __init__(self, *, id: str = "axiom_arbiter") -> None:
        self.id = id
        self.tools: dict[str, Any] = {}

    def tool_plain(
        self, *, name: str | None = None, metadata: dict[str, Any] | None = None
    ) -> Callable[[Callable[..., Any]], Callable[..., Any]]:
        def _decorator(fn: Callable[..., Any]) -> Callable[..., Any]:
            self.tools[name or fn.__name__] = fn
            return fn

        return _decorator


def register_tools_on_target(target: Any) -> dict[str, Callable[..., Any]]:
    """Register all 6 tools on a `pydantic_ai.Agent` or `FunctionToolset`, every one code-mode native."""
    return {name: target.tool_plain(name=name, metadata=CODE_MODE_NATIVE)(fn) for name, fn in TOOL_FUNCTIONS.items()}


def build_axiom_arbiter_toolset() -> Any:
    """Build the `FunctionToolset` exposed to Code Puppy 1.0 agents (falls back to a plain registry)."""
    try:
        from pydantic_ai.toolsets import FunctionToolset

        toolset: Any = FunctionToolset(id="axiom_arbiter")
    except ImportError:
        toolset = _FallbackFunctionToolset(id="axiom_arbiter")
    register_tools_on_target(toolset)
    return toolset


def get_toolset() -> Any:
    """Backwards-compatible alias for `build_axiom_arbiter_toolset`."""
    return build_axiom_arbiter_toolset()


def handle_axiom_command(args: Sequence[str]) -> str:
    """Handle `/axiom [standards|compare|numeric|flags]`."""
    if not args:
        return (
            "Axiom Arbiter formal + empirical verification:\n"
            "  /axiom standards [id]                      Show governing verification rules\n"
            "  /axiom compare <challenge.lean> <solution.lean> [theorem]   Challenge/Solution check\n"
            "  /axiom numeric <spec.json>                 Seeded numerical sandbox\n"
            "  /axiom flags <paper.txt|md>                List conditional premises"
        )
    sub = args[0].lower()
    if sub == "standards":
        return json.dumps(axiom_standards_info(args[1] if len(args) > 1 else None), indent=2)
    if sub == "compare" and len(args) >= 3:
        return json.dumps(axiom_compare_challenge(args[1], args[2], args[3] if len(args) > 3 else None), indent=2)
    if sub == "numeric" and len(args) >= 2:
        return json.dumps(axiom_run_numeric_check(args[1]), indent=2)
    if sub == "flags" and len(args) >= 2:
        return json.dumps(axiom_flag_conditionals(args[1]), indent=2)
    return "Invalid `/axiom` arguments. Run `/axiom` for usage."


def register_legacy_callbacks() -> bool:
    """Code Puppy 0.0.x compatibility: register tools and `/axiom` (never returns a str from `custom_command`)."""
    try:
        from code_puppy.callbacks import register_callback
    except ImportError:
        return False

    def _register_tools() -> list[dict[str, Any]]:
        def _bind(t_name: str, t_fn: Callable[..., Any]) -> Callable[[Any], Any]:
            def _reg(target: Any) -> Any:
                return target.tool_plain(name=t_name, metadata=CODE_MODE_NATIVE)(t_fn)

            return _reg

        return [{"name": name, "register_func": _bind(name, fn)} for name, fn in TOOL_FUNCTIONS.items()]

    def _emit(text: str) -> None:
        try:
            from code_puppy import messaging

            emit = getattr(messaging, "emit_info", None)
            if callable(emit):
                emit(text)
                return
        except Exception:  # noqa: BLE001
            pass
        print(text)

    def _custom_command(command: str, name: str) -> bool | None:
        if name != "axiom":
            return None
        try:
            tokens = shlex.split(command) if command.strip() else []
        except ValueError as exc:
            _emit(f"Invalid command quoting: {exc}")
            return True
        rest = tokens[1:] if tokens and tokens[0].lstrip("/") == name else tokens
        _emit(handle_axiom_command(rest))
        return True

    register_callback("register_tools", _register_tools)
    register_callback("register_agent_tools", lambda agent_name=None: list(TOOL_NAMES))
    register_callback("load_prompt", lambda: AGENT_SYSTEM_PROMPT)
    register_callback("custom_command_help", lambda: [("axiom", "狸 Lean 4 Challenge/Solution + seeded numerical claim verifier")])
    register_callback("custom_command", _custom_command)
    return True
