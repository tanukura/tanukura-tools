"""API-agnostic CLI for OS key storage, governance, hosted sync, and scaffolding."""

from __future__ import annotations

import argparse
import getpass
import json
import os
import shlex
import subprocess
import sys
import webbrowser
from pathlib import Path
from typing import Any

from .aead import VaultError
from .containers import (
    build_systemd_quadlet_secret_lines,
    mount_keys_to_container,
    mount_keys_to_kubernetes,
    verify_rootless_service_ready,
)
from .github_pat import (
    DEFAULT_MANAGED_ORGS,
    build_fine_grained_pat_url,
    detect_github_org_from_cwd,
    enroll_github_org_pat,
    github_org_pat_status,
    handle_git_credential_request,
    make_github_org_pat_key,
    normalize_github_org,
)
from .github_pat_web import run_local_pat_enrollment_server, run_local_repo_bootstrap_server
from .governance import GovernanceViolationError, authorize_ai_credential_use
from .manifest import KeyManifest
from .metadata import CredentialPolicyStore
from .oauth import (
    OAUTH_PROVIDERS,
    DeviceAuthorization,
    OAuthError,
    delete_oauth_token,
    list_oauth_connections,
    login_device_flow,
    login_pkce_flow,
    oauth_status,
    refresh_oauth_token,
    resolve_oauth_provider,
)
from .profiles import BankAccountRecord, BankAddress, FinancialVault, PIIProfileRecord
from .scaffold import scaffold_project
from .store import DEFAULT_SERVICE, KeyringVault
from .transport import (
    deliver_via_https,
    deliver_via_stdin_command,
    run_with_ephemeral_env,
)
from .web_intake import WebIntakeItem, resolve_intake_item, run_web_secret_intake
from .workflow import MissingCredentialError, check_keys


def _bento_scoped_dirs() -> tuple[Path | None, Path | None]:
    """Inside a Bento deployment (`BENTO_HOME` set) all runtime state, the vault included, lives there.

    `bento` exports `BENTO_HOME` for every cartridge it spawns, so the CLI must resolve the same
    vault directories the SDK uses under that home instead of the ambient user profile.
    """
    home = os.environ.get("BENTO_HOME", "").strip()
    if not home:
        return None, None
    base = Path(home).expanduser()
    return base / "kk_os", base / "kk_shared"


def _default_policy_path(service: str) -> Path:
    vault = KeyringVault(service=service)
    return vault._resolved_os_dir / "credential_policies.json"


def _emit_json(obj: Any) -> None:
    print(json.dumps(obj, indent=2, default=str))


def _resolve_keys_list(explicit_keys: list[str], manifest_path: Path | None) -> list[str]:
    if explicit_keys:
        return list(explicit_keys)
    if manifest_path is not None:
        return KeyManifest.load(manifest_path).required_keys if manifest_path.is_file() else []
    for fname in ("key-keep.json", "savage-keys.json"):
        target = Path.cwd() / fname
        if target.is_file():
            return KeyManifest.load(target).required_keys
    return []


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="key-keep",
        description="API-agnostic OS credential vault, hosted transport, and project scaffolder.",
    )
    parser.add_argument(
        "--service",
        default=DEFAULT_SERVICE,
        help=f"Service namespace in OS keystore & AEAD vault (default: {DEFAULT_SERVICE})",
    )
    parser.add_argument(
        "--no-native",
        action="store_true",
        help="Skip OS native credential manager and use systemd-creds / AEAD vault directly",
    )
    env_grp = parser.add_mutually_exclusive_group()
    env_grp.add_argument(
        "--allow-env",
        dest="allow_env",
        action="store_true",
        default=None,
        help="Allow process environment variables as a vault_first fallback lookup source",
    )
    env_grp.add_argument(
        "--no-env",
        dest="allow_env",
        action="store_false",
        help="Disable process environment variable fallback even in CI environments",
    )

    mk_grp = parser.add_mutually_exclusive_group()
    mk_grp.add_argument(
        "--no-master-key-file",
        dest="allow_master_key_file",
        action="store_false",
        default=False,
        help="Refuse co-located .master.key fallback (default)",
    )
    mk_grp.add_argument(
        "--allow-master-key-file",
        dest="allow_master_key_file",
        action="store_true",
        help="Allow co-located .master.key fallback for unprivileged local dev only",
    )

    aead_grp = parser.add_mutually_exclusive_group()
    aead_grp.add_argument(
        "--require-vetted-aead",
        dest="require_vetted_aead",
        action="store_true",
        default=True,
        help="Require ChaCha20-Poly1305 via `cryptography` (default)",
    )
    aead_grp.add_argument(
        "--allow-stdlib-aead",
        dest="require_vetted_aead",
        action="store_false",
        help="Permit stdlib HMAC/SHA-256 fallback if `cryptography` is absent",
    )

    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("backends", help="Describe active OS keyring & AEAD vault backends")

    sub.add_parser("list", help="List stored key names (never prints secret values)")

    p_check = sub.add_parser("check", help="Verify required keys exist without exposing values")
    p_check.add_argument("--keys", nargs="*", default=[])
    p_check.add_argument("--manifest", type=Path, default=None)

    p_set = sub.add_parser("set", help="Store any secret key via hidden prompt, --stdin, or --web")
    p_set.add_argument("key")
    p_set.add_argument("--stdin", action="store_true", help="Read secret value from stdin")
    p_set.add_argument("--web", action="store_true", help="Open 127.0.0.1 browser vault card instead of terminal prompt")
    p_set.add_argument("--create-url", default="", help="Optional token generation page URL shown on --web card")
    p_set.add_argument("--no-share", action="store_true", help="Do not mirror into shared vault")

    p_web = sub.add_parser(
        "web-enroll",
        help="Launch ephemeral 127.0.0.1 browser UI to mint & vault 1..N secrets (auto-closes when done)",
    )
    p_web.add_argument("--keys", nargs="*", default=[], help="Vault key names to collect (e.g. OPENAI_API_KEY CF_API_TOKEN)")
    p_web.add_argument("--manifest", type=Path, default=None, help="Optional key-keep.json manifest of required keys")
    p_web.add_argument(
        "--github-orgs",
        nargs="*",
        default=[],
        help="GitHub org slugs to include as pre-filled no-delete Fine-Grained PAT cards",
    )
    p_web.add_argument(
        "--create-url",
        action="append",
        default=[],
        dest="create_urls",
        help="Custom token creation link mapping KEY=https://...",
    )
    p_web.add_argument("--expires-days", type=int, default=90, help="Default expiration days recorded in policy (default: 90)")
    p_web.add_argument("--share", action="store_true", help="Also mirror secrets into shared vault")
    p_web.add_argument("--no-verify-github", action="store_true", help="Skip live api.github.com verification for GITHUB_PAT_* keys")
    p_web.add_argument("--no-browser", action="store_true", help="Do not auto-open browser tab")
    p_web.add_argument("--timeout", type=float, default=900.0, help="Max wait seconds before closing loopback server")

    p_del = sub.add_parser("delete", help="Delete a stored key")
    p_del.add_argument("key")

    p_pol = sub.add_parser("policy", help="Set expiration, rotation, or AI governance policy")
    p_pol.add_argument("key")
    p_pol.add_argument("--rotation-days", type=int, default=None)
    p_pol.add_argument("--expires-at", default=None)
    p_pol.add_argument("--auto-rotate", action="store_true", default=None)
    p_pol.add_argument("--mark-rotated", action="store_true")
    p_pol.add_argument("--scope", choices=("global", "owner", "asset"), default=None)
    p_pol.add_argument("--owner", default=None)
    p_pol.add_argument("--asset", default=None)
    p_pol.add_argument(
        "--ai-access",
        choices=("deny", "read_only", "plan_and_dry_run", "deploy_with_approval", "autonomous"),
        default=None,
    )
    p_pol.add_argument("--allowed-action", action="append", default=None)
    p_pol.add_argument("--no-human-approval", action="store_true")

    p_auth = sub.add_parser("authorize", help="Evaluate AI governance boundary for a key")
    p_auth.add_argument("key")
    p_auth.add_argument("--action", required=True)
    p_auth.add_argument("--owner", default=None)
    p_auth.add_argument("--asset", default=None)
    p_auth.add_argument("--human-approved", action="store_true")

    p_exec = sub.add_parser("exec", help="Run a command with keys injected strictly into child memory")
    p_exec.add_argument("--keys", nargs="*", default=[])
    p_exec.add_argument("--manifest", type=Path, default=None)
    p_exec.add_argument("cmd", nargs=argparse.REMAINDER)

    p_https = sub.add_parser(
        "push-https",
        help="Securely push keys from OS keystore to a hosted HTTPS endpoint",
    )
    p_https.add_argument("--url", required=True)
    p_https.add_argument("--keys", nargs="*", default=[])
    p_https.add_argument("--manifest", type=Path, default=None)
    p_https.add_argument("--bearer-key", default=None, help="Key name containing bearer auth token")
    p_https.add_argument("--sign-key", default=None, help="Key name containing HMAC signing secret")
    p_https.add_argument("--seal-key", default=None, help="Key name containing AEAD envelope secret")
    p_https.add_argument("--allow-insecure-local", action="store_true")

    p_stdin = sub.add_parser(
        "push-stdin",
        help="Pipe key(s) cleanly over stdin to any host CLI (gh, gcloud, wrangler, fly, etc.)",
    )
    p_stdin.add_argument("--cmd", required=True, help="Target command string (executed without shell interpolation)")
    p_stdin.add_argument("--keys", nargs="*", default=[])
    p_stdin.add_argument("--key", default=None, help="Single key convenience alias")
    p_stdin.add_argument("--manifest", type=Path, default=None)
    p_stdin.add_argument("--format", choices=("raw", "dotenv", "json"), default="raw")

    p_scaf = sub.add_parser("scaffold", help="Scaffold key-keep into any web/app repository")
    p_scaf.add_argument("target_dir", type=Path)
    p_scaf.add_argument("--app", default=None)
    p_scaf.add_argument("--keys", nargs="*", default=[])
    p_scaf.add_argument("--mode", choices=("dependency", "embed"), default="dependency")
    p_scaf.add_argument("--bridge", default="keys_bridge.py")
    p_scaf.add_argument("--overwrite", action="store_true")

    p_mc = sub.add_parser(
        "mount-container",
        help="Mount OS keystore secrets into a Podman, Docker, or nerdctl container",
    )
    p_mc.add_argument("--runtime", default="podman", help="podman, docker, or nerdctl")
    p_mc.add_argument("--image", required=True)
    p_mc.add_argument("--keys", nargs="*", default=[])
    p_mc.add_argument("--manifest", type=Path, default=None)
    p_mc.add_argument(
        "--mode",
        choices=("bind-mount", "podman-secret", "docker-secret"),
        default="bind-mount",
    )
    p_mc.add_argument("--mount-path", default="/run/secrets")
    p_mc.add_argument("--prefix", default="")
    p_mc.add_argument("--staging-parent", type=Path, default=None)
    p_mc.add_argument("cmd", nargs=argparse.REMAINDER)

    p_k8s = sub.add_parser(
        "mount-k8s",
        help="Apply OS keystore secrets as a Kubernetes Secret via kubectl stdin",
    )
    p_k8s.add_argument("--secret-name", required=True)
    p_k8s.add_argument("--namespace", default="default")
    p_k8s.add_argument("--keys", nargs="*", default=[])
    p_k8s.add_argument("--manifest", type=Path, default=None)
    p_k8s.add_argument("--kubectl", default="kubectl")
    p_k8s.add_argument("--context", default=None)
    p_k8s.add_argument("--dry-run", action="store_true")

    sub.add_parser(
        "service-ready",
        help="Verify rootless systemd-creds / Podman / ChaCha20-Poly1305 readiness for the active user",
    )
    p_quad = sub.add_parser(
        "quadlet-secrets",
        help="Emit Podman Quadlet Secret= lines (key=target_path pairs, no secret values)",
    )
    p_quad.add_argument("--map", dest="mappings", action="append", required=True, help="KEY=/container/path")
    p_quad.add_argument("--prefix", default="")
    p_quad.add_argument("--mode", default="0400")

    p_bank = sub.add_parser(
        "bank",
        help="Store & inspect encrypted bank account details (ACH/Wire routing, account, bank name/address, SWIFT/BIC)",
    )
    bank_sub = p_bank.add_subparsers(dest="bank_command", required=True)
    p_bank_set = bank_sub.add_parser("set", help="Store encrypted bank account via hidden prompt or --stdin JSON")
    p_bank_set.add_argument("account_id")
    p_bank_set.add_argument("--label", default="")
    p_bank_set.add_argument("--type", dest="institution_type", default="bank")
    p_bank_set.add_argument("--currency", default="USD")
    p_bank_set.add_argument("--stdin", action="store_true", help="Read JSON bank payload from stdin")
    p_bank_set.add_argument("--share", action="store_true", help="Also mirror into shared vault")

    bank_sub.add_parser("list", help="List stored bank accounts (masked summaries only; never open-text)")

    p_bank_show = bank_sub.add_parser("show", help="Show masked summary for a bank account")
    p_bank_show.add_argument("account_id")
    p_bank_show.add_argument("--reveal", action="store_true", help="Decrypt open-text fields (requires --human-approved)")
    p_bank_show.add_argument("--human-approved", action="store_true", help="Confirm explicit human authorization")

    p_bank_del = bank_sub.add_parser("delete", help="Delete an encrypted bank account")
    p_bank_del.add_argument("account_id")

    p_pii = sub.add_parser(
        "pii",
        help="Store & inspect encrypted owner/business PII profiles (masked by default)",
    )
    pii_sub = p_pii.add_subparsers(dest="pii_command", required=True)
    p_pii_set = pii_sub.add_parser("set", help="Store encrypted PII profile via hidden prompt or --stdin JSON")
    p_pii_set.add_argument("profile_id")
    p_pii_set.add_argument("--type", dest="profile_type", choices=("individual", "business"), default="individual")
    p_pii_set.add_argument("--stdin", action="store_true", help="Read JSON PII payload from stdin")
    p_pii_set.add_argument("--share", action="store_true", help="Also mirror into shared vault")

    pii_sub.add_parser("list", help="List stored PII profiles (masked summaries only; never open-text)")

    p_pii_show = pii_sub.add_parser("show", help="Show masked summary for a PII profile")
    p_pii_show.add_argument("profile_id")
    p_pii_show.add_argument("--reveal", action="store_true", help="Decrypt open-text fields (requires --human-approved)")
    p_pii_show.add_argument("--human-approved", action="store_true", help="Confirm explicit human authorization")

    p_pii_del = pii_sub.add_parser("delete", help="Delete an encrypted PII profile")
    p_pii_del.add_argument("profile_id")

    p_oauth = sub.add_parser(
        "oauth",
        help="OAuth 2.0 Device Flow (RFC 8628) & Loopback PKCE (RFC 7636) into OS vault",
    )
    oauth_sub = p_oauth.add_subparsers(dest="oauth_command", required=True)
    oauth_sub.add_parser("providers", help="List built-in OAuth 2.0 provider presets")

    p_oauth_login = oauth_sub.add_parser(
        "login",
        help="Run human-in-the-loop OAuth 2.0 Device Flow or Loopback PKCE and store token in vault",
    )
    p_oauth_login.add_argument("provider", help="Provider preset (github, microsoft, google, cloudflare, linear) or custom ID")
    p_oauth_login.add_argument("--client-id", required=True, help="OAuth application client_id")
    p_oauth_login.add_argument(
        "--flow",
        choices=("auto", "device", "pkce"),
        default="auto",
        help="OAuth flow to use (default: auto from provider preset)",
    )
    p_oauth_login.add_argument("--scopes", nargs="*", default=[], help="Requested OAuth scopes (space-separated)")
    p_oauth_login.add_argument("--device-url", default="", help="Override/custom RFC 8628 device authorization endpoint")
    p_oauth_login.add_argument("--auth-url", default="", help="Override/custom RFC 7636 authorization endpoint")
    p_oauth_login.add_argument("--token-url", default="", help="Override/custom OAuth token endpoint")
    p_oauth_login.add_argument(
        "--client-secret-stdin",
        action="store_true",
        help="Read optional PKCE client_secret from stdin (never pass secrets in CLI args)",
    )
    p_oauth_login.add_argument("--no-browser", action="store_true", help="Do not auto-open the system browser")
    p_oauth_login.add_argument("--no-clipboard", action="store_true", help="Do not copy RFC 8628 user code to clipboard")
    p_oauth_login.add_argument("--share", action="store_true", help="Also mirror encrypted token bundle into shared vault")
    p_oauth_login.add_argument("--timeout", type=float, default=300.0, help="Max wait seconds for user approval (default: 300)")
    p_oauth_login.add_argument(
        "--allow-localhost",
        action="store_true",
        help="Allow http://localhost or http://127.0.0.1 OAuth endpoints (local testing only)",
    )

    p_oauth_status = oauth_sub.add_parser(
        "status",
        help="Show redacted metadata for one or all stored OAuth connections (never prints raw tokens)",
    )
    p_oauth_status.add_argument("provider", nargs="?", default="", help="Optional provider ID (omit to list all)")

    p_oauth_refresh = oauth_sub.add_parser("refresh", help="Refresh an existing stored OAuth token silently")
    p_oauth_refresh.add_argument("provider")
    p_oauth_refresh.add_argument("--client-id", default="", help="Override stored client_id")
    p_oauth_refresh.add_argument("--token-url", default="", help="Override stored token_url")
    p_oauth_refresh.add_argument("--client-secret-stdin", action="store_true", help="Read optional client_secret from stdin")
    p_oauth_refresh.add_argument("--share", action="store_true", help="Also mirror refreshed token bundle into shared vault")
    p_oauth_refresh.add_argument("--allow-localhost", action="store_true", help="Allow localhost token endpoint")

    p_oauth_logout = oauth_sub.add_parser("logout", help="Delete a stored OAuth token bundle from the vault")
    p_oauth_logout.add_argument("provider")

    p_git_cred = sub.add_parser(
        "git-credential",
        help="Git credential helper routing github.com/<org>/<repo> strictly to GITHUB_PAT_<ORG>",
    )
    p_git_cred.add_argument("operation", choices=("get", "store", "erase"))

    p_ghpat = sub.add_parser(
        "github-pat",
        help="Manage org-isolated, no-delete GitHub Fine-Grained PATs in the OS vault",
    )
    ghpat_sub = p_ghpat.add_subparsers(dest="ghpat_command", required=True)

    p_ghpat_urls = ghpat_sub.add_parser(
        "urls",
        help="Generate 1-click pre-filled GitHub Fine-Grained PAT creation URLs (no repo delete)",
    )
    p_ghpat_urls.add_argument(
        "--orgs",
        nargs="+",
        default=list(DEFAULT_MANAGED_ORGS),
        help="Target GitHub organizations (default: storyarch-ai tanukura fablforge)",
    )
    p_ghpat_urls.add_argument(
        "--expires-days",
        type=int,
        default=90,
        help="Token expiration in days (1..366, default: 90)",
    )
    p_ghpat_urls.add_argument(
        "--open",
        action="store_true",
        help="Open each pre-filled token creation page in the system browser",
    )

    p_ghpat_enroll = ghpat_sub.add_parser(
        "enroll",
        help="Verify (no-delete / single-org) and store Fine-Grained PAT(s) via hidden prompt or --stdin",
    )
    p_ghpat_enroll.add_argument(
        "org",
        nargs="?",
        default="",
        help="Single GitHub org slug (omit to enroll all --orgs interactively)",
    )
    p_ghpat_enroll.add_argument(
        "--orgs",
        nargs="+",
        default=list(DEFAULT_MANAGED_ORGS),
        help="Organizations to enroll when positional org is omitted",
    )
    p_ghpat_enroll.add_argument("--expires-days", type=int, default=90)
    p_ghpat_enroll.add_argument("--stdin", action="store_true", help="Read single-org token from stdin")
    p_ghpat_enroll.add_argument("--open", action="store_true", help="Open pre-filled GitHub creation page before prompting")
    p_ghpat_enroll.add_argument("--share", action="store_true", help="Also mirror into shared vault (default: false)")
    p_ghpat_enroll.add_argument("--no-verify", action="store_true", help="Skip live GitHub API verification")
    p_ghpat_enroll.add_argument("--allow-classic", action="store_true", help="Allow non-github_pat_ prefix if no delete_repo scope")
    p_ghpat_enroll.add_argument("--allow-admin", action="store_true", help="Allow Administration repository permission")

    p_ghpat_status = ghpat_sub.add_parser(
        "status",
        help="Show redacted vault status & policy for per-org GitHub PATs (never prints tokens)",
    )
    p_ghpat_status.add_argument(
        "--orgs",
        nargs="+",
        default=list(DEFAULT_MANAGED_ORGS),
    )
    p_ghpat_status.add_argument(
        "--verify",
        action="store_true",
        help="Probe api.github.com live to confirm org access and no-delete enforcement",
    )

    p_ghpat_gh = ghpat_sub.add_parser(
        "gh",
        help="Run `gh` CLI with GH_TOKEN injected ephemerally for the current or specified org",
    )
    p_ghpat_gh.add_argument("--org", default="", help="Explicit GitHub org (auto-detected from git remote / workspace if omitted)")
    p_ghpat_gh.add_argument("gh_args", nargs=argparse.REMAINDER, help="Arguments passed directly to `gh`")

    p_ghpat_web = ghpat_sub.add_parser(
        "enroll-web",
        help="Launch ephemeral 127.0.0.1 browser vault UI to enroll per-org GitHub PATs",
    )
    p_ghpat_web.add_argument("--orgs", nargs="+", default=list(DEFAULT_MANAGED_ORGS))
    p_ghpat_web.add_argument("--expires-days", type=int, default=90)
    p_ghpat_web.add_argument("--no-browser", action="store_true", help="Do not auto-open browser tab")
    p_ghpat_web.add_argument("--timeout", type=float, default=900.0)

    p_ghpat_boot = ghpat_sub.add_parser(
        "bootstrap-repos",
        help="Launch 1-shot 127.0.0.1 RAM-only UI to create & harden org repos without storing an admin token",
    )
    p_ghpat_boot.add_argument("--org", required=True, help="Target GitHub organization slug")
    p_ghpat_boot.add_argument(
        "--repos",
        nargs="+",
        required=True,
        help="Repository names (or name:description pairs) to create and harden",
    )
    p_ghpat_boot.add_argument("--public", action="store_true", help="Create as public instead of private (default: private)")
    p_ghpat_boot.add_argument("--no-browser", action="store_true", help="Do not auto-open browser tab")
    p_ghpat_boot.add_argument("--timeout", type=float, default=900.0)

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    os_dir, shared_dir = _bento_scoped_dirs()
    vault = KeyringVault(
        service=args.service,
        use_os_native=not args.no_native,
        allow_env=args.allow_env,
        allow_master_key_file=args.allow_master_key_file,
        require_vetted_aead=args.require_vetted_aead,
        os_secrets_dir=os_dir,
        shared_vault_dir=shared_dir,
    )

    if args.command == "backends":
        _emit_json(vault.describe())
        return 0

    if args.command == "service-ready":
        status = verify_rootless_service_ready(store=vault)
        _emit_json(status)
        return 0 if status["ready"] else 1

    if args.command == "quadlet-secrets":
        mapping: dict[str, str] = {}
        for item in args.mappings:
            if "=" not in item:
                _emit_json({"ok": False, "error": f"Invalid --map '{item}'; expected KEY=/target/path"})
                return 2
            k, v = item.split("=", 1)
            mapping[k.strip()] = v.strip()
        lines = build_systemd_quadlet_secret_lines(
            mapping,
            prefix=args.prefix,
            mode=int(args.mode, 8),
        )
        print("\n".join(lines))
        return 0

    if args.command == "list":
        _emit_json({"service": vault.service, "keys": vault.list_keys()})
        return 0

    if args.command == "check":
        keys = _resolve_keys_list(args.keys, args.manifest)
        try:
            report = check_keys(keys, store=vault)
        except VaultError as exc:
            _emit_json({"ok": False, "error": str(exc), "error_type": type(exc).__name__})
            return 2
        _emit_json(
            {
                "all_present": report.all_present,
                "missing_keys": report.missing_keys,
                "statuses": [
                    {"key": s.key, "present": s.present, "source": s.source}
                    for s in report.statuses
                ],
            }
        )
        return 0 if report.all_present else 1

    if args.command == "set":
        if args.web:
            pstore = CredentialPolicyStore(_default_policy_path(vault.service))
            item = resolve_intake_item(args.key, custom_url=args.create_url)
            summary = run_web_secret_intake(
                [item],
                store=vault,
                policy_store=pstore,
                share_globally=not args.no_share,
            )
            _emit_json(summary)
            return 0 if summary.get("ok") else 1
        if args.stdin:
            secret_val = sys.stdin.read().strip()
        else:
            secret_val = getpass.getpass(f"Enter secret value for '{args.key}' (hidden): ").strip()
        res = vault.set(args.key, secret_val, share_globally=not args.no_share)
        _emit_json(
            {
                "ok": res.ok,
                "key": res.key,
                "backends": list(res.backends),
                "error": res.error,
            }
        )
        return 0 if res.ok else 1

    if args.command == "web-enroll":
        pstore = CredentialPolicyStore(_default_policy_path(vault.service))
        url_overrides: dict[str, str] = {}
        for pair in args.create_urls:
            if "=" not in pair:
                _emit_json({"ok": False, "error": f"Invalid --create-url '{pair}'; expected KEY=https://..."})
                return 2
            k, u = pair.split("=", 1)
            url_overrides[k.strip()] = u.strip()

        raw_keys = _resolve_keys_list(args.keys, args.manifest)
        for org_raw in args.github_orgs:
            gh_key = make_github_org_pat_key(org_raw)
            if gh_key not in raw_keys:
                raw_keys.append(gh_key)

        if not raw_keys:
            _emit_json({"ok": False, "error": "Pass --keys, --github-orgs, or --manifest to web-enroll"})
            return 2

        try:
            items: list[WebIntakeItem] = [
                resolve_intake_item(
                    k,
                    custom_url=url_overrides.get(k, ""),
                    expires_in_days=args.expires_days,
                )
                for k in raw_keys
            ]
        except ValueError as exc:
            _emit_json({"ok": False, "error": str(exc)})
            return 2

        summary = run_web_secret_intake(
            items,
            store=vault,
            policy_store=pstore,
            share_globally=args.share,
            verify_github=not args.no_verify_github,
            open_browser=not args.no_browser,
            timeout_s=args.timeout,
        )
        _emit_json(summary)
        return 0 if summary.get("ok") else 1

    if args.command == "delete":
        ok = vault.delete(args.key)
        _emit_json({"ok": ok, "key": args.key})
        return 0 if ok else 1

    if args.command == "policy":
        pstore = CredentialPolicyStore(_default_policy_path(vault.service))
        pol = pstore.upsert(
            args.key,
            rotation_interval_days=args.rotation_days,
            expires_at=args.expires_at,
            auto_rotate=args.auto_rotate,
            mark_rotated=args.mark_rotated,
            scope_type=args.scope,
            owner_id=args.owner,
            asset_id=args.asset,
            ai_access=args.ai_access,
            allowed_actions=args.allowed_action,
            require_human_approval=False if args.no_human_approval else None,
        )
        _emit_json(pol.evaluate())
        return 0

    if args.command == "authorize":
        pstore = CredentialPolicyStore(_default_policy_path(vault.service))
        pol = pstore.get(args.key)
        dec = authorize_ai_credential_use(
            pol,
            target_owner_id=args.owner,
            target_asset_id=args.asset,
            action=args.action,
            human_approved=args.human_approved,
        )
        _emit_json(
            {
                "allowed": dec.allowed,
                "requires_approval": dec.requires_approval,
                "reason": dec.reason,
                "key": dec.key,
                "action": dec.action,
            }
        )
        return 0 if dec.allowed else 1

    if args.command == "exec":
        cmd = list(args.cmd)
        if cmd and cmd[0] == "--":
            cmd = cmd[1:]
        keys = _resolve_keys_list(args.keys, args.manifest)
        try:
            res = run_with_ephemeral_env(cmd, keys, store=vault)
        except MissingCredentialError as exc:
            _emit_json({"ok": False, "error": str(exc), "missing_keys": exc.missing_keys})
            return 1
        _emit_json(
            {
                "ok": res.ok,
                "transport": res.transport,
                "keys_delivered": list(res.keys_delivered),
                "status_code": res.status_code,
                "output": res.output,
                "error": res.error,
            }
        )
        return 0 if res.ok else (res.status_code or 1)

    if args.command == "push-https":
        keys = _resolve_keys_list(args.keys, args.manifest)
        sign_sec = vault.get(args.sign_key) if args.sign_key else None
        seal_sec = vault.get(args.seal_key) if args.seal_key else None
        try:
            res = deliver_via_https(
                args.url,
                keys,
                store=vault,
                bearer_token_key=args.bearer_key,
                signing_secret=sign_sec,
                seal_secret=seal_sec,
                allow_insecure_local=args.allow_insecure_local,
            )
        except MissingCredentialError as exc:
            _emit_json({"ok": False, "error": str(exc), "missing_keys": exc.missing_keys})
            return 1
        _emit_json(
            {
                "ok": res.ok,
                "transport": res.transport,
                "keys_delivered": list(res.keys_delivered),
                "target": res.target,
                "status_code": res.status_code,
                "output": res.output,
                "error": res.error,
            }
        )
        return 0 if res.ok else 1

    if args.command == "push-stdin":
        keys = [args.key] if args.key else _resolve_keys_list(args.keys, args.manifest)
        cmd_parts = shlex.split(args.cmd, posix=False)
        try:
            res = deliver_via_stdin_command(cmd_parts, keys, store=vault, format_mode=args.format)
        except MissingCredentialError as exc:
            _emit_json({"ok": False, "error": str(exc), "missing_keys": exc.missing_keys})
            return 1
        _emit_json(
            {
                "ok": res.ok,
                "transport": res.transport,
                "keys_delivered": list(res.keys_delivered),
                "status_code": res.status_code,
                "output": res.output,
                "error": res.error,
            }
        )
        return 0 if res.ok else (res.status_code or 1)

    if args.command == "scaffold":
        res = scaffold_project(
            args.target_dir,
            app_name=args.app,
            service=args.service if args.service != DEFAULT_SERVICE else (args.app or None),
            keys=tuple(args.keys),
            mode=args.mode,
            bridge_subpath=args.bridge,
            overwrite=args.overwrite,
        )
        _emit_json(
            {
                "ok": True,
                "target_dir": str(res.target_dir),
                "mode": res.mode,
                "files_written": [str(p) for p in res.files_written],
            }
        )
        return 0

    if args.command == "mount-container":
        c_cmd = list(args.cmd)
        if c_cmd and c_cmd[0] == "--":
            c_cmd = c_cmd[1:]
        keys = _resolve_keys_list(args.keys, args.manifest)
        try:
            res = mount_keys_to_container(
                args.runtime,
                args.image,
                keys,
                store=vault,
                container_command=c_cmd,
                container_mount_path=args.mount_path,
                mode=args.mode,
                secret_prefix=args.prefix,
                staging_parent=args.staging_parent,
            )
        except MissingCredentialError as exc:
            _emit_json({"ok": False, "error": str(exc), "missing_keys": exc.missing_keys})
            return 1
        _emit_json(
            {
                "ok": res.ok,
                "transport": res.transport,
                "keys_delivered": list(res.keys_delivered),
                "target": res.target,
                "status_code": res.status_code,
                "output": res.output,
                "error": res.error,
            }
        )
        return 0 if res.ok else (res.status_code or 1)

    if args.command == "mount-k8s":
        keys = _resolve_keys_list(args.keys, args.manifest)
        try:
            res = mount_keys_to_kubernetes(
                args.secret_name,
                keys,
                store=vault,
                namespace=args.namespace,
                kubectl_bin=args.kubectl,
                context=args.context,
                dry_run=args.dry_run,
            )
        except MissingCredentialError as exc:
            _emit_json({"ok": False, "error": str(exc), "missing_keys": exc.missing_keys})
            return 1
        _emit_json(
            {
                "ok": res.ok,
                "transport": res.transport,
                "keys_delivered": list(res.keys_delivered),
                "target": res.target,
                "status_code": res.status_code,
                "output": res.output,
                "error": res.error,
            }
        )
        return 0 if res.ok else (res.status_code or 1)

    if args.command == "bank":
        fv = FinancialVault(vault)
        if args.bank_command == "set":
            if args.stdin:
                raw_payload = json.loads(sys.stdin.read() or "{}")
                if not isinstance(raw_payload, dict):
                    _emit_json({"ok": False, "error": "Expected JSON object on stdin"})
                    return 2
                raw_payload.setdefault("account_id", args.account_id)
                if args.label:
                    raw_payload.setdefault("account_label", args.label)
                if args.institution_type:
                    raw_payload.setdefault("institution_type", args.institution_type)
                if args.currency:
                    raw_payload.setdefault("currency", args.currency)
                rec = BankAccountRecord.from_dict(raw_payload)
            else:
                bank_name = getpass.getpass("Bank name (hidden): ")
                addr_line1 = getpass.getpass("Bank address line 1 (hidden): ")
                addr_city = getpass.getpass("Bank city (hidden): ")
                addr_state = getpass.getpass("Bank state/region (hidden): ")
                addr_zip = getpass.getpass("Bank postal code (hidden): ")
                ach = getpass.getpass("ACH routing number (9 digits, hidden, optional): ")
                wire = getpass.getpass("Wire routing number (9 digits, hidden, optional): ")
                acct_num = getpass.getpass("Bank account number (hidden): ")
                swift = getpass.getpass("SWIFT/BIC code (hidden, optional): ")
                holder = getpass.getpass("Account holder name (hidden, optional): ")
                rec = BankAccountRecord(
                    account_id=args.account_id,
                    account_label=args.label or args.account_id,
                    institution_type=args.institution_type,
                    bank_name=bank_name,
                    bank_address=BankAddress(
                        line1=addr_line1,
                        city=addr_city,
                        state=addr_state,
                        postal_code=addr_zip,
                    ),
                    ach_routing_number=ach or None,
                    wire_routing_number=wire or None,
                    account_number=acct_num,
                    swift_bic=swift or None,
                    account_holder_name=holder or None,
                    currency=args.currency,
                )
            _emit_json(fv.set_bank_account(rec, share_globally=args.share))
            return 0
        if args.bank_command == "list":
            _emit_json({"service": vault.service, "bank_accounts": fv.list_bank_accounts_masked()})
            return 0
        if args.bank_command == "show":
            if args.reveal:
                try:
                    rec = fv.reveal_bank_account(
                        args.account_id,
                        human_approved=args.human_approved,
                        bypass_ai_policy_for_human_cli=args.human_approved,
                    )
                except (GovernanceViolationError, KeyError) as exc:
                    _emit_json({"ok": False, "error": str(exc)})
                    return 1
                _emit_json({"ok": True, "revealed": True, "account": rec.to_dict()})
                return 0
            summary = fv.get_bank_account_masked(args.account_id)
            if summary is None:
                _emit_json({"ok": False, "error": f"Bank account '{args.account_id}' not found"})
                return 1
            _emit_json({"ok": True, "revealed": False, "summary": summary})
            return 0
        if args.bank_command == "delete":
            ok = fv.delete_bank_account(args.account_id)
            _emit_json({"ok": ok, "account_id": args.account_id})
            return 0 if ok else 1

    if args.command == "pii":
        fv = FinancialVault(vault)
        if args.pii_command == "set":
            if args.stdin:
                raw_payload = json.loads(sys.stdin.read() or "{}")
                if not isinstance(raw_payload, dict):
                    _emit_json({"ok": False, "error": "Expected JSON object on stdin"})
                    return 2
                raw_payload.setdefault("profile_id", args.profile_id)
                raw_payload.setdefault("profile_type", args.profile_type)
                rec = PIIProfileRecord.from_dict(raw_payload)
            else:
                rec = PIIProfileRecord(
                    profile_id=args.profile_id,
                    profile_type=args.profile_type,
                    full_legal_name=getpass.getpass("Full legal name (hidden, optional): ") or None,
                    business_name=getpass.getpass("Business/LLC name (hidden, optional): ") or None,
                    email=getpass.getpass("Email (hidden, optional): ") or None,
                    phone=getpass.getpass("Phone (hidden, optional): ") or None,
                    physical_address=getpass.getpass("Physical address (hidden, optional): ") or None,
                    mailing_address=getpass.getpass("Mailing address (hidden, optional): ") or None,
                    date_of_birth=getpass.getpass("Date of birth YYYY-MM-DD (hidden, optional): ") or None,
                    ssn_or_ein=getpass.getpass("SSN or EIN (hidden, optional): ") or None,
                    gov_id_type=getpass.getpass("Gov ID type (hidden, optional): ") or None,
                    gov_id_number=getpass.getpass("Gov ID number (hidden, optional): ") or None,
                )
            _emit_json(fv.set_pii_profile(rec, share_globally=args.share))
            return 0
        if args.pii_command == "list":
            _emit_json({"service": vault.service, "pii_profiles": fv.list_pii_profiles_masked()})
            return 0
        if args.pii_command == "show":
            if args.reveal:
                try:
                    rec = fv.reveal_pii_profile(
                        args.profile_id,
                        human_approved=args.human_approved,
                        bypass_ai_policy_for_human_cli=args.human_approved,
                    )
                except (GovernanceViolationError, KeyError) as exc:
                    _emit_json({"ok": False, "error": str(exc)})
                    return 1
                _emit_json({"ok": True, "revealed": True, "profile": rec.to_dict()})
                return 0
            summary = fv.get_pii_profile_masked(args.profile_id)
            if summary is None:
                _emit_json({"ok": False, "error": f"PII profile '{args.profile_id}' not found"})
                return 1
            _emit_json({"ok": True, "revealed": False, "summary": summary})
            return 0
        if args.pii_command == "delete":
            ok = fv.delete_pii_profile(args.profile_id)
            _emit_json({"ok": ok, "profile_id": args.profile_id})
            return 0 if ok else 1

    if args.command == "oauth":
        try:
            if args.oauth_command == "providers":
                _emit_json(
                    {
                        "ok": True,
                        "providers": [spec.to_dict() for spec in OAUTH_PROVIDERS.values()],
                    }
                )
                return 0
            if args.oauth_command == "status":
                if args.provider:
                    _emit_json(oauth_status(args.provider, store=vault).to_dict())
                else:
                    _emit_json({"ok": True, "service": vault.service, "connections": list_oauth_connections(store=vault)})
                return 0
            if args.oauth_command == "logout":
                ok = delete_oauth_token(args.provider, store=vault)
                _emit_json({"ok": ok, "provider": args.provider})
                return 0 if ok else 1
            if args.oauth_command == "refresh":
                c_secret = sys.stdin.read().strip() if args.client_secret_stdin else ""
                st = refresh_oauth_token(
                    args.provider,
                    store=vault,
                    client_id=args.client_id,
                    client_secret=c_secret,
                    token_url=args.token_url,
                    share_globally=args.share,
                    allow_localhost=args.allow_localhost,
                )
                _emit_json(st.to_dict())
                return 0
            if args.oauth_command == "login":
                spec = resolve_oauth_provider(
                    args.provider,
                    device_url=args.device_url,
                    auth_url=args.auth_url,
                    token_url=args.token_url,
                )
                flow = spec.default_flow if args.flow == "auto" else args.flow
                if flow == "device":

                    def _print_device_prompt(auth: DeviceAuthorization) -> None:
                        clip_note = " (copied to clipboard)" if auth.copied_to_clipboard else ""
                        print(f"! One-time code ({auth.user_code}){clip_note}", file=sys.stderr)
                        target_url = auth.verification_uri_complete or auth.verification_uri
                        print(f"Open this URL in your browser to authorize {auth.provider}: {target_url}", file=sys.stderr)

                    st = login_device_flow(
                        args.provider,
                        args.client_id,
                        store=vault,
                        scopes=args.scopes,
                        device_url=args.device_url,
                        token_url=args.token_url,
                        open_browser=not args.no_browser,
                        copy_clipboard=not args.no_clipboard,
                        share_globally=args.share,
                        allow_localhost=args.allow_localhost,
                        timeout_s=args.timeout,
                        on_user_code=_print_device_prompt,
                    )
                else:
                    c_secret = sys.stdin.read().strip() if args.client_secret_stdin else ""

                    def _print_pkce_prompt(url: str) -> None:
                        print(f"Open this URL in your browser to authorize {spec.id}: {url}", file=sys.stderr)

                    st = login_pkce_flow(
                        args.provider,
                        args.client_id,
                        store=vault,
                        scopes=args.scopes,
                        auth_url=args.auth_url,
                        token_url=args.token_url,
                        client_secret=c_secret,
                        open_browser=not args.no_browser,
                        share_globally=args.share,
                        allow_localhost=args.allow_localhost,
                        timeout_s=args.timeout,
                        on_authorize_url=_print_pkce_prompt,
                    )
                _emit_json(st.to_dict())
                return 0
        except (OAuthError, ValueError) as exc:
            _emit_json({"ok": False, "error": str(exc)})
            return 1

    if args.command == "git-credential":
        strict_vault = KeyringVault(
            service=args.service,
            use_os_native=not args.no_native,
            allow_env=False,
            allow_master_key_file=args.allow_master_key_file,
            require_vetted_aead=args.require_vetted_aead,
            os_secrets_dir=os_dir,
            shared_vault_dir=shared_dir,
        )
        raw_in = sys.stdin.read() if args.operation == "get" else ""
        out = handle_git_credential_request(args.operation, raw_in, store=strict_vault)
        if out:
            sys.stdout.write(out)
            sys.stdout.flush()
        return 0

    if args.command == "github-pat":
        pstore = CredentialPolicyStore(_default_policy_path(vault.service))
        try:
            if args.ghpat_command == "urls":
                entries: list[dict[str, Any]] = []
                for raw_org in args.orgs:
                    clean_org = normalize_github_org(raw_org)
                    url = build_fine_grained_pat_url(clean_org, expires_in=args.expires_days)
                    if args.open:
                        webbrowser.open(url)
                    entries.append(
                        {
                            "org": clean_org,
                            "vault_key": make_github_org_pat_key(clean_org),
                            "expires_in_days": args.expires_days,
                            "delete_repo_allowed": False,
                            "administration_permission": "none",
                            "create_url": url,
                        }
                    )
                _emit_json({"ok": True, "tokens": entries})
                return 0

            if args.ghpat_command == "status":
                rows = github_org_pat_status(
                    args.orgs,
                    store=vault,
                    policy_store=pstore,
                    verify_live=args.verify,
                )
                _emit_json({"ok": True, "service": vault.service, "orgs": rows})
                return 0

            if args.ghpat_command == "enroll":
                if args.stdin and not args.org:
                    _emit_json({"ok": False, "error": "--stdin requires a single target org argument"})
                    return 2
                targets = [args.org] if args.org else list(args.orgs)
                results: list[dict[str, Any]] = []
                all_ok = True
                for raw_org in targets:
                    clean_org = normalize_github_org(raw_org)
                    url = build_fine_grained_pat_url(clean_org, expires_in=args.expires_days)
                    if args.open:
                        print(f"Opening GitHub Fine-Grained PAT page for '{clean_org}'...", file=sys.stderr)
                        webbrowser.open(url)
                    if args.stdin:
                        tok = sys.stdin.read().strip()
                        res = enroll_github_org_pat(
                            clean_org,
                            tok,
                            store=vault,
                            policy_store=pstore,
                            expires_in_days=args.expires_days,
                            share_globally=args.share,
                            verify=not args.no_verify,
                            require_fine_grained=not args.allow_classic,
                            require_no_admin=not args.allow_admin,
                        )
                    else:
                        print(
                            f"\n[{clean_org}] Pre-filled No-Delete URL:\n  {url}\n"
                            "  -> On GitHub: set 'Repository access' to 'All repositories', then click 'Generate token'.",
                            file=sys.stderr,
                        )
                        res = {"ok": False, "org": clean_org}
                        while True:
                            tok = getpass.getpass(
                                f"Paste github_pat_... for '{clean_org}' (hidden, right-click to paste, Enter to skip): "
                            ).strip()
                            if not tok and not args.org:
                                res = {"org": clean_org, "skipped": True, "ok": True}
                                break
                            res = enroll_github_org_pat(
                                clean_org,
                                tok,
                                store=vault,
                                policy_store=pstore,
                                expires_in_days=args.expires_days,
                                share_globally=args.share,
                                verify=not args.no_verify,
                                require_fine_grained=not args.allow_classic,
                                require_no_admin=not args.allow_admin,
                            )
                            if res.get("ok"):
                                print(
                                    f"  [OK] Stored {res['vault_key']} (no_delete_verified=True)",
                                    file=sys.stderr,
                                )
                                break
                            print(f"  [!] Verification failed: {res.get('error')}", file=sys.stderr)
                            if args.org:
                                break
                            retry = input("  Try pasting again for this org? [Y/n]: ").strip().lower()
                            if retry == "n":
                                break
                    if not res.get("ok"):
                        all_ok = False
                    results.append(res)
                _emit_json({"ok": all_ok, "results": results})
                return 0 if all_ok else 1

            if args.ghpat_command == "gh":
                target_org = normalize_github_org(args.org) if args.org else detect_github_org_from_cwd()
                if not target_org:
                    print(
                        "key-keep: could not infer GitHub org from git remote or workspace path; pass --org <org>.",
                        file=sys.stderr,
                    )
                    return 2
                vkey = make_github_org_pat_key(target_org)
                tok = vault.get(vkey)
                if not tok:
                    print(
                        f"key-keep: missing vault key '{vkey}' for org '{target_org}'. "
                        f"Run: key-keep github-pat enroll {target_org}",
                        file=sys.stderr,
                    )
                    return 1
                gh_cmd = list(args.gh_args)
                if gh_cmd and gh_cmd[0] == "--":
                    gh_cmd = gh_cmd[1:]
                child_env = dict(os.environ)
                child_env["GH_TOKEN"] = tok
                child_env["GITHUB_TOKEN"] = tok
                proc = subprocess.run(["gh", *gh_cmd], env=child_env, check=False)
                return proc.returncode

            if args.ghpat_command == "enroll-web":
                summary = run_local_pat_enrollment_server(
                    orgs=args.orgs,
                    store=vault,
                    policy_store=pstore,
                    expires_in_days=args.expires_days,
                    open_browser=not args.no_browser,
                    timeout_s=args.timeout,
                )
                _emit_json(summary)
                return 0 if summary.get("ok") else 1

            if args.ghpat_command == "bootstrap-repos":
                repo_specs: list[tuple[str, str]] = []
                for spec in args.repos:
                    if ":" in spec:
                        rname, rdesc = spec.split(":", 1)
                        repo_specs.append((rname.strip(), rdesc.strip()))
                    else:
                        repo_specs.append((spec.strip(), ""))
                report = run_local_repo_bootstrap_server(
                    args.org,
                    repo_specs,
                    private=not args.public,
                    open_browser=not args.no_browser,
                    timeout_s=args.timeout,
                )
                _emit_json(report)
                return 0 if report.get("ok") else 1
        except ValueError as exc:
            _emit_json({"ok": False, "error": str(exc)})
            return 1

    return 1


def main_gh_org(argv: list[str] | None = None) -> int:
    """Convenience entry point (`gh-org`) injecting the active org's PAT from key-keep into `gh`."""
    raw = list(sys.argv[1:] if argv is None else argv)
    if raw and raw[0] == "--org" and len(raw) >= 2:
        return main(["github-pat", "gh", "--org", raw[1], "--", *raw[2:]])
    if raw and raw[0].startswith("--org="):
        org_val = raw[0].split("=", 1)[1]
        return main(["github-pat", "gh", "--org", org_val, "--", *raw[1:]])
    return main(["github-pat", "gh", "--", *raw])


if __name__ == "__main__":
    raise SystemExit(main())
