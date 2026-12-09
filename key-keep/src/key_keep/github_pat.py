"""Org-isolated GitHub Fine-Grained PAT management & Git credential router for key-keep.

Enforces least-privilege, per-organization GitHub token isolation:
- Pre-fills official GitHub Fine-Grained PAT creation URLs without ``Administration`` access
  so repository deletion, visibility flips, and branch-ruleset tampering require web login.
- Verifies tokens live against ``api.github.com`` (rejecting classic ``delete_repo`` scopes and
  probing that ``Administration`` access is disabled) before writing to the OS vault.
- Routes ``git credential`` HTTPS requests by repository path (``github.com/<org>/<repo>``)
  strictly to ``GITHUB_PAT_<ORG>`` with zero cross-org token sharing.
"""

from __future__ import annotations

import json
import re
import subprocess
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from .metadata import CredentialPolicyStore
from .store import SecretStore

DEFAULT_MANAGED_ORGS: tuple[str, ...] = ("storyarch-ai", "tanukura", "fablforge")
GITHUB_PAT_KEY_PREFIX = "GITHUB_PAT_"
GITHUB_FINE_GRAINED_NEW_URL = "https://github.com/settings/personal-access-tokens/new"
GITHUB_API_BASE = "https://api.github.com"

_ORG_SLUG_RE = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9-]{0,37}[A-Za-z0-9])?$")
_ORG_ALIASES: dict[str, str] = {
    "storyarch": "storyarch-ai",
    "story-arch": "storyarch-ai",
    "storyarch.ai": "storyarch-ai",
    "storyarch_ai": "storyarch-ai",
    "storyarch-ai": "storyarch-ai",
    "tanukura": "tanukura",
    "fablforge": "fablforge",
    "fabl-forge": "fablforge",
    "fabl_forge": "fablforge",
    "fabl forge": "fablforge",
}
_WORKSPACE_DIR_TO_ORG: dict[str, str] = {
    "storyarch": "storyarch-ai",
    "tanukura": "tanukura",
    "fabl-forge": "fablforge",
    "fabl-forge-teach": "fablforge",
    "fablforge": "fablforge",
}
_FORBIDDEN_CLASSIC_SCOPES: frozenset[str] = frozenset(
    {"delete_repo", "admin:org", "admin:enterprise", "site_admin"}
)

# Safe daily engineering permissions for Fine-Grained PATs.
# Intentionally omits `administration` and `organization_*` so destructive actions
# (deleting repos, flipping private repos public, altering branch protections) fail closed (HTTP 403).
NO_DELETE_REPO_PERMISSIONS: tuple[tuple[str, str], ...] = (
    ("contents", "write"),
    ("pull_requests", "write"),
    ("issues", "write"),
    ("workflows", "write"),
    ("actions", "write"),
    ("commit_statuses", "write"),
    ("metadata", "read"),
)


@dataclass(frozen=True)
class GitHubOrgPatVerification:
    """Redacted live verification report for an org-scoped GitHub PAT."""

    ok: bool
    org: str
    vault_key: str
    login: str = ""
    fine_grained: bool = False
    org_access_ok: bool = False
    no_delete_verified: bool = False
    admin_endpoint_blocked: bool | None = None
    sample_repo: str = ""
    error: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "org": self.org,
            "vault_key": self.vault_key,
            "login": self.login,
            "fine_grained": self.fine_grained,
            "org_access_ok": self.org_access_ok,
            "no_delete_verified": self.no_delete_verified,
            "admin_endpoint_blocked": self.admin_endpoint_blocked,
            "sample_repo": self.sample_repo,
            "error": self.error,
        }


def normalize_github_org(org: str) -> str:
    """Normalize friendly org names/aliases to a canonical GitHub organization slug."""
    raw = org.strip().lower()
    if not raw:
        raise ValueError("GitHub organization slug cannot be empty")
    mapped = _ORG_ALIASES.get(raw, raw)
    if not _ORG_SLUG_RE.match(mapped):
        raise ValueError(f"Invalid GitHub organization slug: {org!r}")
    return mapped


def make_github_org_pat_key(org: str) -> str:
    """Build deterministic key-keep vault key name for a GitHub org (e.g. GITHUB_PAT_STORYARCH_AI)."""
    clean_org = normalize_github_org(org)
    suffix = re.sub(r"[^A-Z0-9]+", "_", clean_org.upper()).strip("_")
    return f"{GITHUB_PAT_KEY_PREFIX}{suffix}"


def build_fine_grained_pat_url(
    org: str,
    *,
    expires_in: int = 90,
    token_name: str | None = None,
) -> str:
    """Build a 1-click GitHub Fine-Grained PAT creation URL with zero repo-deletion privileges."""
    clean_org = normalize_github_org(org)
    if not (1 <= expires_in <= 366):
        raise ValueError("expires_in must be between 1 and 366 days")
    display_name = (token_name or f"Tanukura-{clean_org}-no-delete").strip()[:40]
    description = (
        f"Org-scoped fine-grained PAT for {clean_org} "
        "(stored in Tanukura key-keep OS vault; no repo delete / no Administration access)"
    )
    params: list[tuple[str, str]] = [
        ("name", display_name),
        ("description", description),
        ("target_name", clean_org),
        ("expires_in", str(expires_in)),
        *NO_DELETE_REPO_PERMISSIONS,
    ]
    return f"{GITHUB_FINE_GRAINED_NEW_URL}?{urllib.parse.urlencode(params)}"


def _github_api_get(
    path: str,
    token: str,
    *,
    api_base: str = GITHUB_API_BASE,
    timeout_s: float = 15.0,
) -> tuple[int, dict[str, str], Any]:
    url = f"{api_base.rstrip('/')}/{path.lstrip('/')}"
    req = urllib.request.Request(
        url,
        method="GET",
        headers={
            "Authorization": f"Bearer {token}",
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
            "User-Agent": "Tanukura-KeyKeep/0.1",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout_s) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
            headers = {k.lower(): v for k, v in resp.headers.items()}
            payload = json.loads(raw) if raw.strip() else None
            return resp.status, headers, payload
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8", errors="replace") if exc.fp else ""
        headers = {k.lower(): v for k, v in exc.headers.items()} if exc.headers else {}
        try:
            payload = json.loads(raw) if raw.strip() else {"message": str(exc)}
        except json.JSONDecodeError:
            payload = {"message": raw or str(exc)}
        return exc.code, headers, payload


def verify_github_org_pat(
    org: str,
    token: str,
    *,
    require_fine_grained: bool = True,
    require_no_admin: bool = True,
    api_base: str = GITHUB_API_BASE,
) -> GitHubOrgPatVerification:
    """Verify a GitHub token works for ``org`` and carries zero repo-deletion permissions."""
    clean_org = normalize_github_org(org)
    vault_key = make_github_org_pat_key(clean_org)
    clean_token = token.strip()
    if not clean_token:
        return GitHubOrgPatVerification(
            ok=False,
            org=clean_org,
            vault_key=vault_key,
            error="Token cannot be empty",
        )

    is_fine_grained = clean_token.startswith("github_pat_")
    if require_fine_grained and not is_fine_grained:
        return GitHubOrgPatVerification(
            ok=False,
            org=clean_org,
            vault_key=vault_key,
            fine_grained=False,
            error=(
                "Expected a Fine-Grained Personal Access Token starting with 'github_pat_'. "
                "Classic tokens are rejected to enforce single-org isolation and prevent delete_repo."
            ),
        )

    status_user, headers_user, body_user = _github_api_get("user", clean_token, api_base=api_base)
    if status_user != 200 or not isinstance(body_user, dict):
        msg = body_user.get("message", f"HTTP {status_user}") if isinstance(body_user, dict) else f"HTTP {status_user}"
        return GitHubOrgPatVerification(
            ok=False,
            org=clean_org,
            vault_key=vault_key,
            fine_grained=is_fine_grained,
            error=f"GitHub authentication failed: {msg}",
        )

    login = str(body_user.get("login") or "")
    raw_scopes = headers_user.get("x-oauth-scopes", "")
    scopes = {s.strip() for s in raw_scopes.split(",") if s.strip()}
    bad_scopes = sorted(scopes & _FORBIDDEN_CLASSIC_SCOPES)
    if bad_scopes:
        return GitHubOrgPatVerification(
            ok=False,
            org=clean_org,
            vault_key=vault_key,
            login=login,
            fine_grained=is_fine_grained,
            error=f"Token carries forbidden destructive OAuth scope(s): {', '.join(bad_scopes)}",
        )

    status_repos, _, body_repos = _github_api_get(
        f"orgs/{clean_org}/repos?type=all&per_page=1",
        clean_token,
        api_base=api_base,
    )
    if status_repos != 200 or not isinstance(body_repos, list):
        msg = body_repos.get("message", f"HTTP {status_repos}") if isinstance(body_repos, dict) else f"HTTP {status_repos}"
        return GitHubOrgPatVerification(
            ok=False,
            org=clean_org,
            vault_key=vault_key,
            login=login,
            fine_grained=is_fine_grained,
            org_access_ok=False,
            error=f"Token cannot access organization '{clean_org}' repositories: {msg}",
        )

    if not body_repos:
        return GitHubOrgPatVerification(
            ok=False,
            org=clean_org,
            vault_key=vault_key,
            login=login,
            fine_grained=is_fine_grained,
            org_access_ok=False,
            error=(
                f"Token returned 0 accessible repositories in '{clean_org}'. "
                "Under 'Repository access' on GitHub, select 'All repositories' (instead of 'Public repositories') and regenerate."
            ),
        )

    sample_repo = ""
    admin_blocked: bool | None = None
    if body_repos and isinstance(body_repos[0], dict):
        sample_repo = str(body_repos[0].get("full_name") or "")
        if sample_repo:
            # GET /repos/{owner}/{repo}/keys requires `Administration: read/write` on fine-grained PATs.
            # HTTP 403 proves `Administration` is `No access`, guaranteeing DELETE /repos/... is blocked.
            st_keys, _, _ = _github_api_get(f"repos/{sample_repo}/keys", clean_token, api_base=api_base)
            admin_blocked = st_keys == 403
            if require_no_admin and st_keys == 200:
                return GitHubOrgPatVerification(
                    ok=False,
                    org=clean_org,
                    vault_key=vault_key,
                    login=login,
                    fine_grained=is_fine_grained,
                    org_access_ok=True,
                    no_delete_verified=False,
                    admin_endpoint_blocked=False,
                    sample_repo=sample_repo,
                    error=(
                        f"Token has Repository Administration access on '{sample_repo}'. "
                        "Set 'Administration' to 'No access' so repository deletion requires GitHub web login."
                    ),
                )

    no_delete_ok = (not bad_scopes) and (admin_blocked is not False) and (is_fine_grained or not require_fine_grained)
    return GitHubOrgPatVerification(
        ok=True,
        org=clean_org,
        vault_key=vault_key,
        login=login,
        fine_grained=is_fine_grained,
        org_access_ok=True,
        no_delete_verified=no_delete_ok,
        admin_endpoint_blocked=admin_blocked,
        sample_repo=sample_repo,
    )


def enroll_github_org_pat(
    org: str,
    token: str,
    *,
    store: SecretStore,
    policy_store: CredentialPolicyStore | None = None,
    expires_in_days: int = 90,
    share_globally: bool = False,
    verify: bool = True,
    require_fine_grained: bool = True,
    require_no_admin: bool = True,
    api_base: str = GITHUB_API_BASE,
) -> dict[str, Any]:
    """Verify and store an org-scoped GitHub PAT in key-keep with tenant isolation policy."""
    clean_org = normalize_github_org(org)
    vault_key = make_github_org_pat_key(clean_org)

    verification: GitHubOrgPatVerification | None = None
    if verify:
        verification = verify_github_org_pat(
            clean_org,
            token,
            require_fine_grained=require_fine_grained,
            require_no_admin=require_no_admin,
            api_base=api_base,
        )
        if not verification.ok:
            return {
                "ok": False,
                "org": clean_org,
                "vault_key": vault_key,
                "stored": False,
                "verification": verification.to_dict(),
                "error": verification.error,
            }

    res = store.set(vault_key, token.strip(), share_globally=share_globally)
    if not res.ok:
        return {
            "ok": False,
            "org": clean_org,
            "vault_key": vault_key,
            "stored": False,
            "backends": list(res.backends),
            "error": res.error,
        }

    policy_eval: dict[str, Any] | None = None
    if policy_store is not None:
        exp_date = (datetime.now(UTC).date() + timedelta(days=expires_in_days)).isoformat()
        pol = policy_store.upsert(
            vault_key,
            rotation_interval_days=expires_in_days,
            expires_at=exp_date,
            mark_rotated=True,
            scope_type="owner",
            owner_id=clean_org,
            ai_access="deploy_with_approval",
            allowed_actions=["verify", "status", "git_fetch", "git_push", "gh_cli"],
            require_human_approval=True,
        )
        policy_eval = pol.evaluate()

    return {
        "ok": True,
        "org": clean_org,
        "vault_key": vault_key,
        "stored": True,
        "backends": list(res.backends),
        "verification": verification.to_dict() if verification else None,
        "policy": policy_eval,
    }


def parse_git_credential_input(raw_stdin: str) -> dict[str, str]:
    """Parse ``key=value`` lines from ``git credential`` stdin."""
    fields: dict[str, str] = {}
    for line in raw_stdin.splitlines():
        if not line.strip():
            break
        if "=" in line:
            k, v = line.split("=", 1)
            fields[k.strip()] = v.strip()
    return fields


def extract_github_owner_from_path_or_url(path_or_url: str) -> str | None:
    """Extract the ``<owner>`` segment from a GitHub path or remote URL."""
    clean = path_or_url.strip()
    if not clean:
        return None
    if "://" in clean:
        parsed = urllib.parse.urlparse(clean)
        if parsed.hostname and parsed.hostname.lower() != "github.com":
            return None
        clean = parsed.path
    elif clean.startswith("git@github.com:"):
        clean = clean.split(":", 1)[1]

    clean = clean.lstrip("/")
    if not clean:
        return None
    owner = clean.split("/", 1)[0].strip()
    if owner.endswith(".git") and "/" not in clean:
        return None
    if not _ORG_SLUG_RE.match(owner):
        return None
    return owner.lower()


def handle_git_credential_request(
    operation: str,
    raw_stdin: str,
    *,
    store: SecretStore,
) -> str:
    """Handle Git's ``git-credential`` protocol (``get`` / ``store`` / ``erase``) strictly from vault.

    Never writes plaintext credentials on ``store`` and never deletes vault entries on ``erase``.
    Matches ``https://github.com/<org>/<repo>`` to ``GITHUB_PAT_<ORG>`` in ``store``.
    """
    if operation != "get":
        return ""

    fields = parse_git_credential_input(raw_stdin)
    protocol = fields.get("protocol", "").lower()
    host = fields.get("host", "").lower()
    raw_url = fields.get("url", "")

    if raw_url and (not protocol or not host):
        parsed = urllib.parse.urlparse(raw_url)
        protocol = protocol or (parsed.scheme or "").lower()
        host = host or (parsed.hostname or "").lower()

    if protocol != "https" or host != "github.com":
        return ""

    raw_path = fields.get("path", "") or raw_url
    owner = extract_github_owner_from_path_or_url(raw_path)
    if not owner:
        return ""

    vault_key = make_github_org_pat_key(owner)
    token = store.get(vault_key)
    if not token:
        return ""

    return (
        "protocol=https\n"
        "host=github.com\n"
        "username=x-access-token\n"
        f"password={token}\n\n"
    )


def detect_github_org_from_cwd(cwd: Path | None = None) -> str | None:
    """Infer target GitHub org from ``git remote get-url origin`` or workspace directory name."""
    base = (cwd or Path.cwd()).resolve()
    try:
        proc = subprocess.run(
            ["git", "-C", str(base), "remote", "get-url", "origin"],
            capture_output=True,
            text=True,
            timeout=3.0,
            check=False,
        )
        if proc.returncode == 0 and proc.stdout.strip():
            owner = extract_github_owner_from_path_or_url(proc.stdout.strip())
            if owner:
                return normalize_github_org(owner)
    except OSError:
        pass

    for part in reversed(base.parts):
        mapped = _WORKSPACE_DIR_TO_ORG.get(part.lower())
        if mapped:
            return mapped
    return None


def github_org_pat_status(
    orgs: tuple[str, ...] | list[str] = DEFAULT_MANAGED_ORGS,
    *,
    store: SecretStore,
    policy_store: CredentialPolicyStore | None = None,
    verify_live: bool = False,
    api_base: str = GITHUB_API_BASE,
) -> list[dict[str, Any]]:
    """Return redacted vault presence, policy, and optional live GitHub check for each org."""
    rows: list[dict[str, Any]] = []
    for raw_org in orgs:
        clean_org = normalize_github_org(raw_org)
        vault_key = make_github_org_pat_key(clean_org)
        lookup = store.lookup(vault_key)
        pol = policy_store.get(vault_key) if policy_store is not None else None
        row: dict[str, Any] = {
            "org": clean_org,
            "vault_key": vault_key,
            "present": lookup.found,
            "source": lookup.source,
            "policy": pol.evaluate() if pol is not None else None,
        }
        if verify_live and lookup.value:
            ver = verify_github_org_pat(
                clean_org,
                lookup.value,
                require_fine_grained=False,
                require_no_admin=False,
                api_base=api_base,
            )
            row["live_verification"] = ver.to_dict()
        rows.append(row)
    return rows
