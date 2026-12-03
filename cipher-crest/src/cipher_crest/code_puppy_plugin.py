"""Code Puppy & pydantic-ai Plugin and Universal Constructor (UC) Toolset for Cipher Crest."""

from __future__ import annotations

import json
import shlex
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

from cipher_crest.engine import (
    compute_artifact_digests,
    generate_and_audit_sbom,
    inspect_and_verify_jwt,
    inspect_jwk,
    inspect_openssh_pubkey,
    inspect_pem_artifact,
)
from cipher_crest.standards import (
    CRYPTO_STANDARDS_REGISTRY,
    get_standard_spec,
    list_standards,
)
from cipher_crest.visual_feedback import render_security_crest_card

TOOL_NAMES: tuple[str, ...] = (
    "cipher_inspect_jwt",
    "cipher_inspect_jwk",
    "cipher_inspect_ssh_key",
    "cipher_inspect_pem",
    "cipher_hash_artifact",
    "cipher_audit_or_generate_sbom",
    "cipher_standards_info",
)

AGENT_SYSTEM_PROMPT = (
    "You have access to Cipher Crest (`cipher_*` tools), a standards-governed cryptographic "
    "envelope inspector, RFC 7515/7519/8725 JWT & RFC 7517/7638 JWK validator, OpenSSH & X.509 "
    "PEM auditor, NIST FIPS 180-4/202 & W3C SRI digest engine, and ISO/IEC 5962 SPDX 2.3 & "
    "ECMA-424 CycloneDX SBOM auditor. All private key material ('d', 'p', 'q', 'k', PRIVATE KEY "
    "PEM blocks) is automatically redacted before reaching your context."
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
        "hint": "Check input token/key/file format and parameters, then retry.",
    }


def _attach_visual_card(
    report_dict: dict[str, Any],
    *,
    title: str,
    render_card: bool = False,
    save_preview_path: str | None = None,
) -> Any:
    """Optionally render a Pillow Security Crest Card PNG and wrap with pydantic-ai ToolReturn/BinaryContent."""
    safe_report = _to_json_safe(report_dict)
    if not render_card and not save_preview_path:
        return safe_report
    card = render_security_crest_card(
        safe_report,
        title=title,
        save_preview_path=save_preview_path,
    )
    png_bytes = card.pop("png_bytes")
    enriched = dict(safe_report)
    enriched["visual_audit_card"] = _to_json_safe(card)
    try:
        from pydantic_ai import BinaryContent, ToolReturn

        light_meta = {
            k: enriched[k]
            for k in ("ok", "valid", "standard_id", "algorithm", "key_type")
            if k in enriched
        }
        return ToolReturn(
            return_value=enriched,
            content=[BinaryContent(data=png_bytes, media_type="image/png")],
            metadata=light_meta,
        )
    except ImportError:
        return enriched


# ---------------------------------------------------------------------------
# 7 Core Agent Tools
# ---------------------------------------------------------------------------


def cipher_inspect_jwt(
    token: str,
    hmac_secret: str | None = None,
    expected_issuer: str | None = None,
    expected_audience: str | None = None,
    current_timestamp: int | float | None = None,
    render_card: bool = False,
    save_preview_path: str | None = None,
) -> Any:
    """Inspect and validate an RFC 7515/7519 JWT/JWS against RFC 8725 Best Current Practices and optionally verify HMAC-SHA256/384/512 signatures."""
    try:
        ts_int = int(current_timestamp) if current_timestamp is not None else None
        rep = inspect_and_verify_jwt(
            token,
            hmac_secret=hmac_secret,
            expected_issuer=expected_issuer,
            expected_audience=expected_audience,
            current_timestamp=ts_int,
        )
        return _attach_visual_card(
            rep.model_dump(),
            title="JWT / JWS Security Audit",
            render_card=render_card,
            save_preview_path=save_preview_path,
        )
    except Exception as exc:  # noqa: BLE001
        return _build_tool_error("cipher_inspect_jwt", exc)


def cipher_inspect_jwk(
    jwk_source: str | dict[str, Any],
    render_card: bool = False,
    save_preview_path: str | None = None,
) -> Any:
    """Validate an RFC 7517 JWK or JWK Set, compute deterministic RFC 7638 SHA-256 thumbprints, and redact private key parameters."""
    try:
        rep = inspect_jwk(jwk_source)
        return _attach_visual_card(
            rep.model_dump(),
            title="JWK & RFC 7638 Thumbprint Audit",
            render_card=render_card,
            save_preview_path=save_preview_path,
        )
    except Exception as exc:  # noqa: BLE001
        return _build_tool_error("cipher_inspect_jwk", exc)


def cipher_inspect_ssh_key(
    pubkey_line_or_path: str,
    render_card: bool = False,
    save_preview_path: str | None = None,
) -> Any:
    """Inspect an RFC 4253 / RFC 8709 OpenSSH public key, verify inner wire-format fields, and compute SHA256:<base64> fingerprint."""
    try:
        rep = inspect_openssh_pubkey(pubkey_line_or_path)
        return _attach_visual_card(
            rep.model_dump(),
            title="OpenSSH Wire-Format Key Audit",
            render_card=render_card,
            save_preview_path=save_preview_path,
        )
    except Exception as exc:  # noqa: BLE001
        return _build_tool_error("cipher_inspect_ssh_key", exc)


def cipher_inspect_pem(
    pem_source: str,
    render_card: bool = False,
    save_preview_path: str | None = None,
) -> Any:
    """Validate RFC 7468 PEM encapsulation boundaries, immediately redact PRIVATE KEY blocks, and verify X.509 / SubjectPublicKeyInfo ASN.1 DER framing."""
    try:
        rep_dict = inspect_pem_artifact(pem_source)
        return _attach_visual_card(
            rep_dict,
            title="X.509 / RFC 7468 PEM Audit",
            render_card=render_card,
            save_preview_path=save_preview_path,
        )
    except Exception as exc:  # noqa: BLE001
        return _build_tool_error("cipher_inspect_pem", exc)


def cipher_hash_artifact(
    source_path_or_text: str,
    verify_expected: str | None = None,
    render_card: bool = False,
    save_preview_path: str | None = None,
) -> Any:
    """Compute NIST FIPS 180-4 (SHA-256/384/512), FIPS 202 (SHA3-256/512), BLAKE2b, and W3C Subresource Integrity (SRI) digests and verify integrity."""
    try:
        rep = compute_artifact_digests(source_path_or_text, verify_expected=verify_expected)
        return _attach_visual_card(
            rep.model_dump(),
            title="FIPS & W3C SRI Digest Manifest",
            render_card=render_card,
            save_preview_path=save_preview_path,
        )
    except Exception as exc:  # noqa: BLE001
        return _build_tool_error("cipher_hash_artifact", exc)


def cipher_audit_or_generate_sbom(
    project_dir_or_sbom: str,
    format_id: str = "CYCLONEDX",
    output_path: str | None = None,
    include_full_document: bool = False,
    render_card: bool = False,
    save_preview_path: str | None = None,
) -> Any:
    """Audit an existing SPDX 2.3 (ISO/IEC 5962) or CycloneDX 1.5 (ECMA-424) SBOM, or generate and audit one from a project directory."""
    try:
        rep = generate_and_audit_sbom(
            project_dir_or_sbom,
            format_id=format_id,
            output_path=output_path,
        )
        dumped = rep.model_dump()
        if not include_full_document:
            dumped.pop("sbom_document", None)
        return _attach_visual_card(
            dumped,
            title=f"{rep.standard_id} SBOM Compliance Audit",
            render_card=render_card,
            save_preview_path=save_preview_path,
        )
    except Exception as exc:  # noqa: BLE001
        return _build_tool_error("cipher_audit_or_generate_sbom", exc)


def cipher_standards_info(standard_id: str | None = None) -> dict[str, Any]:
    """Query governing bodies, RFC/ISO/FIPS specifications, supported algorithms, and forbidden constructs for one or all 7 Cipher Crest standards."""
    try:
        if standard_id:
            spec = get_standard_spec(standard_id)
            if spec is None:
                return {
                    "found": False,
                    "error": f"Unknown standard {standard_id!r}.",
                    "available_standards": sorted(CRYPTO_STANDARDS_REGISTRY.keys()),
                }
            return _to_json_safe({"found": True, "standard": spec.to_dict()})
        return _to_json_safe(
            {
                "count": len(CRYPTO_STANDARDS_REGISTRY),
                "standards": list_standards(),
            }
        )
    except Exception as exc:  # noqa: BLE001
        return _build_tool_error("cipher_standards_info", exc)


TOOL_FUNCTIONS: dict[str, Callable[..., Any]] = {
    "cipher_inspect_jwt": cipher_inspect_jwt,
    "cipher_inspect_jwk": cipher_inspect_jwk,
    "cipher_inspect_ssh_key": cipher_inspect_ssh_key,
    "cipher_inspect_pem": cipher_inspect_pem,
    "cipher_hash_artifact": cipher_hash_artifact,
    "cipher_audit_or_generate_sbom": cipher_audit_or_generate_sbom,
    "cipher_standards_info": cipher_standards_info,
}


class _FallbackFunctionToolset:
    """Lightweight fallback FunctionToolset when `pydantic_ai` is not installed in the current environment."""

    def __init__(self, *, id: str = "cipher_crest") -> None:
        self.id = id
        self.tools: dict[str, Callable[..., Any]] = {}

    def tool_plain(
        self,
        *,
        name: str | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> Callable[[Callable[..., Any]], Callable[..., Any]]:
        del metadata

        def _decorator(fn: Callable[..., Any]) -> Callable[..., Any]:
            t_name = name or fn.__name__
            self.tools[t_name] = fn
            return fn

        return _decorator


def register_tools_on_target(target: Any) -> dict[str, Callable[..., Any]]:
    """Register all 7 Cipher Crest tools on a `pydantic_ai.Agent` or `FunctionToolset`."""
    registered: dict[str, Callable[..., Any]] = {}
    for name, fn in TOOL_FUNCTIONS.items():
        if name != "cipher_standards_info":
            decorated = target.tool_plain(name=name, metadata={"code_mode_native": True})(fn)
        else:
            decorated = target.tool_plain(name=name)(fn)
        registered[name] = decorated
    return registered


def get_toolset() -> Any:
    """Return a `pydantic_ai.toolsets.FunctionToolset(id='cipher_crest')` pre-loaded with all 7 Cipher Crest tools."""
    try:
        from pydantic_ai.toolsets import FunctionToolset

        ft: Any = FunctionToolset(id="cipher_crest")
    except ImportError:
        ft = _FallbackFunctionToolset(id="cipher_crest")
    register_tools_on_target(ft)
    return ft


# ---------------------------------------------------------------------------
# Slash Command Handler (`/cipher`)
# ---------------------------------------------------------------------------


def handle_cipher_command(args: Sequence[str]) -> str:
    """Handle `/cipher [standards|jwt|jwk|ssh|pem|hash|sbom]` slash command."""
    if not args:
        return (
            "Cipher Crest Cryptographic & SBOM Commands:\n"
            "  /cipher standards [id]         List governing IETF/ISO/NIST/ECMA specifications\n"
            "  /cipher jwt <token>            Inspect & validate RFC 7515/7519/8725 JWT\n"
            "  /cipher jwk <path-or-json>     Inspect JWK/JWKS, compute RFC 7638 thumbprint & redact secrets\n"
            "  /cipher ssh <path-or-line>     Inspect OpenSSH wire format & compute SHA256:<base64> fingerprint\n"
            "  /cipher pem <path>             Inspect RFC 7468 PEM / X.509 DER & block private keys\n"
            "  /cipher hash <path> [expected] Compute NIST FIPS 180-4/202, BLAKE2b & W3C SRI digests\n"
            "  /cipher sbom <dir-or-file>     Generate or audit CycloneDX 1.5 / SPDX 2.3 SBOM"
        )
    sub = args[0].lower()
    if sub == "standards":
        std_id = args[1] if len(args) > 1 else None
        return json.dumps(cipher_standards_info(std_id), indent=2)
    if sub == "jwt" and len(args) >= 2:
        return json.dumps(inspect_and_verify_jwt(args[1]).model_dump(), indent=2)
    if sub == "jwk" and len(args) >= 2:
        return json.dumps(inspect_jwk(args[1]).model_dump(), indent=2)
    if sub == "ssh" and len(args) >= 2:
        return json.dumps(inspect_openssh_pubkey(" ".join(args[1:])).model_dump(), indent=2)
    if sub == "pem" and len(args) >= 2:
        return json.dumps(inspect_pem_artifact(args[1]), indent=2)
    if sub == "hash" and len(args) >= 2:
        exp = args[2] if len(args) >= 3 else None
        return json.dumps(compute_artifact_digests(args[1], verify_expected=exp).model_dump(), indent=2)
    if sub == "sbom" and len(args) >= 2:
        fmt = args[2] if len(args) >= 3 else "CYCLONEDX"
        rep = generate_and_audit_sbom(args[1], format_id=fmt).model_dump()
        rep.pop("sbom_document", None)
        return json.dumps(rep, indent=2)
    return "Invalid `/cipher` arguments. Run `/cipher` for usage."


# ---------------------------------------------------------------------------
# Code Puppy 0.0.x Compatibility Callbacks
# ---------------------------------------------------------------------------


def register_legacy_callbacks() -> bool:
    """Register Cipher Crest tools and `/cipher` command with `code_puppy.callbacks`."""
    try:
        from code_puppy.callbacks import register_callback
    except ImportError:
        return False

    def _register_tools() -> list[dict[str, Any]]:
        items: list[dict[str, Any]] = []
        for name, fn in TOOL_FUNCTIONS.items():
            is_native = name != "cipher_standards_info"

            def _bind(t_name: str, t_fn: Callable[..., Any], native: bool) -> Callable[[Any], Any]:
                def _reg(target: Any) -> Any:
                    if native:
                        return target.tool_plain(name=t_name, metadata={"code_mode_native": True})(t_fn)
                    return target.tool_plain(name=t_name)(t_fn)

                return _reg

            items.append({"name": name, "register_func": _bind(name, fn, is_native)})
        return items

    def _register_agent_tools(agent_name: str | None = None) -> list[str]:
        del agent_name
        return list(TOOL_NAMES)

    def _load_prompt() -> str:
        return AGENT_SYSTEM_PROMPT

    def _custom_help() -> list[tuple[str, str]]:
        return [
            (
                "cipher",
                "狸 Standards-governed JWT/JWK/SSH/PEM inspector, FIPS/SRI hasher & SBOM auditor",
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
        if name != "cipher":
            return None
        try:
            tokens = shlex.split(command) if command.strip() else []
        except ValueError as exc:
            _emit_info(f"Invalid command quoting: {exc}")
            return True
        rest = tokens[1:] if tokens and tokens[0].lstrip("/") == name else tokens
        _emit_info(handle_cipher_command(rest))
        return True

    register_callback("register_tools", _register_tools)
    register_callback("register_agent_tools", _register_agent_tools)
    register_callback("load_prompt", _load_prompt)
    register_callback("custom_command_help", _custom_help)
    register_callback("custom_command", _custom_command)
    return True


# ---------------------------------------------------------------------------
# Universal Constructor (UC) Installer (`cipher_crest.py` in `bento` namespace)
# ---------------------------------------------------------------------------


def install_into_code_puppy(
    target_dir: str | Path | None = None,
    *,
    also_install_plugin_bridge: bool = False,
) -> dict[str, Any]:
    """Generate and install the `cipher_crest.py` Universal Constructor tool (`namespace: 'bento'`)."""
    pkg_dir = Path(__file__).resolve().parent
    repo_src = str(pkg_dir.parent)
    workspace_root = pkg_dir.parent.parent.parent
    venv_site = str(workspace_root / ".venv" / "Lib" / "site-packages")

    if target_dir is not None:
        bento_tools_dir = Path(target_dir)
    else:
        bento_tools_dir = Path.home() / ".code_puppy" / "tools" / "bento"

    bento_tools_dir.mkdir(parents=True, exist_ok=True)

    uc_source = f'''from __future__ import annotations

import sys
from pathlib import Path
from typing import Any

TOOL_META = {{
    "name": "cipher_crest",
    "namespace": "bento",
    "description": (
        "Standards-governed cryptographic envelope inspector (RFC 7515/7519/8725 JWT, RFC 7517/7638 JWK "
        "thumbprints with automatic private-key redaction, RFC 4253/8709 OpenSSH wire-format fingerprints, "
        "RFC 5280/7468 X.509 PEM auditor, NIST FIPS 180-4/202 & W3C SRI hash manifest engine, and "
        "ISO/IEC 5962 SPDX 2.3 & ECMA-424 CycloneDX 1.5 SBOM generator/auditor)."
    ),
    "enabled": True,
    "version": "0.1.0",
    "author": "tanukura",
    "created_at": "2026-11-26T00:00:00",
}}

_CIPHER_SRC = {repo_src!r}
_CIPHER_SITE = {venv_site!r}
if _CIPHER_SRC not in sys.path and Path(_CIPHER_SRC).exists():
    sys.path.insert(0, _CIPHER_SRC)
if _CIPHER_SITE not in sys.path and Path(_CIPHER_SITE).exists():
    sys.path.append(_CIPHER_SITE)


def cipher_crest(
    action: str = "standards",
    source: str = "",
    hmac_secret: str = "",
    expected_issuer: str = "",
    expected_audience: str = "",
    verify_expected: str = "",
    format_id: str = "CYCLONEDX",
    output_path: str = "",
    card_output_path: str = "",
) -> dict[str, Any]:
    """Run any Cipher Crest cryptographic envelope, key, digest, or SBOM operation.

    Args:
        action: One of "standards", "jwt", "jwk", "ssh", "pem", "hash", "sbom", "card".
        source: JWT token, JWK/JWKS JSON or path, OpenSSH pubkey line or path, PEM text or path, artifact path, or project dir.
        hmac_secret: Optional HMAC secret for verifying HS256/HS384/HS512 JWT signatures.
        expected_issuer: Optional expected 'iss' claim for JWT verification.
        expected_audience: Optional expected 'aud' claim for JWT verification.
        verify_expected: Optional expected hex digest or W3C SRI string ('sha384-...') for artifact verification.
        format_id: Standard ID for 'standards' or SBOM format ('CYCLONEDX' or 'SPDX') for 'sbom'.
        output_path: Optional output path for generated SBOM JSON.
        card_output_path: Optional PNG output path to render a visual Security Crest Audit Card.
    """
    from cipher_crest.code_puppy_plugin import _build_tool_error, _to_json_safe, cipher_standards_info
    from cipher_crest.engine import (
        compute_artifact_digests,
        generate_and_audit_sbom,
        inspect_and_verify_jwt,
        inspect_jwk,
        inspect_openssh_pubkey,
        inspect_pem_artifact,
    )
    from cipher_crest.visual_feedback import render_security_crest_card

    try:
        act = action.strip().lower()
        result: dict[str, Any]
        if act == "standards":
            return cipher_standards_info(source or (format_id if format_id != "CYCLONEDX" else None))
        elif act == "jwt":
            result = inspect_and_verify_jwt(
                source,
                hmac_secret=hmac_secret or None,
                expected_issuer=expected_issuer or None,
                expected_audience=expected_audience or None,
            ).model_dump()
        elif act == "jwk":
            result = inspect_jwk(source).model_dump()
        elif act == "ssh":
            result = inspect_openssh_pubkey(source).model_dump()
        elif act == "pem":
            result = inspect_pem_artifact(source)
        elif act == "hash":
            result = compute_artifact_digests(source, verify_expected=verify_expected or None).model_dump()
        elif act == "sbom":
            rep = generate_and_audit_sbom(
                source or ".",
                format_id=format_id or "CYCLONEDX",
                output_path=output_path or None,
            ).model_dump()
            rep.pop("sbom_document", None)
            result = rep
        else:
            return {{"ok": False, "error": f"Unknown cipher_crest action {{action!r}}"}}

        if card_output_path:
            card = render_security_crest_card(result, title=f"Cipher Crest {{act.upper()}} Audit", save_preview_path=card_output_path)
            card.pop("png_bytes", None)
            result["visual_audit_card"] = card
        return _to_json_safe(result)
    except Exception as exc:  # noqa: BLE001
        return _build_tool_error("cipher_crest", exc)
'''

    written_files: list[str] = []
    dest_file = bento_tools_dir / "cipher_crest.py"
    dest_file.write_text(uc_source, encoding="utf-8")
    written_files.append(str(dest_file.resolve()))

    if target_dir is None:
        uc_bento_dir = Path.home() / ".code_puppy" / "plugins" / "universal_constructor" / "bento"
        uc_bento_dir.mkdir(parents=True, exist_ok=True)
        mirror_file = uc_bento_dir / "cipher_crest.py"
        mirror_file.write_text(uc_source, encoding="utf-8")
        written_files.append(str(mirror_file.resolve()))

    plugin_dir_str: str | None = None
    if also_install_plugin_bridge and target_dir is None:
        plugin_dir = Path.home() / ".code_puppy" / "plugins" / "cipher_crest"
        plugin_dir.mkdir(parents=True, exist_ok=True)
        (plugin_dir / "__init__.py").write_text('"""Cipher Crest Code Puppy Plugin."""\n', encoding="utf-8")
        (plugin_dir / "register_callbacks.py").write_text(
            '"""Auto-generated Code Puppy plugin bridge for Cipher Crest."""\n'
            f"import sys\nif {repo_src!r} not in sys.path:\n    sys.path.insert(0, {repo_src!r})\n"
            "from cipher_crest.code_puppy_plugin import register_legacy_callbacks\nregister_legacy_callbacks()\n",
            encoding="utf-8",
        )
        plugin_dir_str = str(plugin_dir.resolve())

    return {
        "installed": True,
        "tool_name": "cipher_crest",
        "namespace": "bento",
        "bento_tools_dir": str(bento_tools_dir.resolve()),
        "uc_tools_installed": written_files,
        "plugin_bridge_dir": plugin_dir_str,
    }
