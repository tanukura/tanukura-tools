"""Tests for org-isolated GitHub Fine-Grained PAT management & git-credential routing."""

from __future__ import annotations

import urllib.parse
from pathlib import Path
from typing import Any

import pytest

from key_keep.github_pat import (
    build_fine_grained_pat_url,
    detect_github_org_from_cwd,
    enroll_github_org_pat,
    extract_github_owner_from_path_or_url,
    handle_git_credential_request,
    make_github_org_pat_key,
    normalize_github_org,
    verify_github_org_pat,
)
from key_keep.metadata import CredentialPolicyStore
from key_keep.store import StoreResult


class _MemoryVault:
    def __init__(self) -> None:
        self.data: dict[str, str] = {}

    def set(self, key: str, value: str, *, share_globally: bool = True) -> StoreResult:
        self.data[key] = value
        return StoreResult(ok=True, key=key, backends=("memory",))

    def get(self, key: str) -> str | None:
        return self.data.get(key)

    def delete(self, key: str) -> bool:
        return self.data.pop(key, None) is not None


def test_org_normalization_and_vault_keys() -> None:
    assert normalize_github_org("storyarch-ai") == "storyarch-ai"
    assert normalize_github_org("StoryArch.ai") == "storyarch-ai"
    assert normalize_github_org("tanukura") == "tanukura"
    assert normalize_github_org("Fabl Forge") == "fablforge"
    assert normalize_github_org("fabl-forge") == "fablforge"

    assert make_github_org_pat_key("storyarch-ai") == "GITHUB_PAT_STORYARCH_AI"
    assert make_github_org_pat_key("tanukura") == "GITHUB_PAT_TANUKURA"
    assert make_github_org_pat_key("fabl forge") == "GITHUB_PAT_FABLFORGE"


def test_build_fine_grained_pat_url_omits_administration_and_delete() -> None:
    for org in ("storyarch-ai", "tanukura", "fablforge"):
        url = build_fine_grained_pat_url(org, expires_in=90)
        parsed = urllib.parse.urlparse(url)
        qs = urllib.parse.parse_qs(parsed.query)
        assert parsed.scheme == "https"
        assert parsed.netloc == "github.com"
        assert parsed.path == "/settings/personal-access-tokens/new"
        assert qs["target_name"] == [org]
        assert qs["expires_in"] == ["90"]
        assert qs["contents"] == ["write"]
        assert qs["pull_requests"] == ["write"]
        assert qs["metadata"] == ["read"]
        # Critical no-delete invariant: never request Administration or org admin permissions.
        assert "administration" not in qs
        assert "organization_administration" not in qs
        assert "delete_repo" not in url


def test_verify_github_org_pat_enforces_fine_grained_and_no_admin(monkeypatch: pytest.MonkeyPatch) -> None:
    # 1. Rejects classic ghp_ / gho_ prefix by default
    classic = verify_github_org_pat("storyarch-ai", "ghp_classicToken123")
    assert not classic.ok
    assert "github_pat_" in (classic.error or "")

    # 2. Rejects fine-grained token if /keys endpoint returns 200 (meaning Administration permission is enabled)
    def _mock_with_admin(path: str, token: str, **_: Any) -> tuple[int, dict[str, str], Any]:
        if path == "user":
            return 200, {}, {"login": "savagenights"}
        if path.startswith("orgs/storyarch-ai/repos"):
            return 200, {}, [{"full_name": "storyarch-ai/storyarch-web"}]
        if path == "repos/storyarch-ai/storyarch-web/keys":
            return 200, {}, []
        return 404, {}, {}

    monkeypatch.setattr("key_keep.github_pat._github_api_get", _mock_with_admin)
    has_admin = verify_github_org_pat("storyarch-ai", "github_pat_testAdminEnabled")
    assert not has_admin.ok
    assert has_admin.admin_endpoint_blocked is False
    assert "Administration" in (has_admin.error or "")

    # 3. Accepts fine-grained token when /keys returns 403 (proving Administration is 'No access')
    def _mock_no_admin(path: str, token: str, **_: Any) -> tuple[int, dict[str, str], Any]:
        if path == "user":
            return 200, {}, {"login": "savagenights"}
        if path.startswith("orgs/storyarch-ai/repos"):
            return 200, {}, [{"full_name": "storyarch-ai/storyarch-web"}]
        if path == "repos/storyarch-ai/storyarch-web/keys":
            return 403, {}, {"message": "Resource not accessible by personal access token"}
        return 404, {}, {}

    monkeypatch.setattr("key_keep.github_pat._github_api_get", _mock_no_admin)
    safe = verify_github_org_pat("storyarch-ai", "github_pat_testNoDeleteSafe")
    assert safe.ok
    assert safe.no_delete_verified is True
    assert safe.admin_endpoint_blocked is True
    assert safe.login == "savagenights"


def test_git_credential_per_org_isolation_and_read_only_vault() -> None:
    vault = _MemoryVault()
    vault.set("GITHUB_PAT_STORYARCH_AI", "github_pat_story_secret")
    vault.set("GITHUB_PAT_TANUKURA", "github_pat_tanukura_secret")
    vault.set("GITHUB_PAT_FABLFORGE", "github_pat_fablforge_secret")

    out_story = handle_git_credential_request(
        "get",
        "protocol=https\nhost=github.com\npath=storyarch-ai/storyarch-web.git\n\n",
        store=vault,  # type: ignore[arg-type]
    )
    assert "username=x-access-token\npassword=github_pat_story_secret\n" in out_story

    out_tanukura = handle_git_credential_request(
        "get",
        "protocol=https\nhost=github.com\npath=tanukura/tanukura-tools.git\n\n",
        store=vault,  # type: ignore[arg-type]
    )
    assert "password=github_pat_tanukura_secret\n" in out_tanukura

    out_fabl = handle_git_credential_request(
        "get",
        "protocol=https\nhost=github.com\npath=fablforge/fabl-flow.git\n\n",
        store=vault,  # type: ignore[arg-type]
    )
    assert "password=github_pat_fablforge_secret\n" in out_fabl

    # Unknown org fails closed (no cross-org token leak)
    out_other = handle_git_credential_request(
        "get",
        "protocol=https\nhost=github.com\npath=some-other-org/repo.git\n\n",
        store=vault,  # type: ignore[arg-type]
    )
    assert out_other == ""

    # Non-HTTPS fails closed
    out_http = handle_git_credential_request(
        "get",
        "protocol=http\nhost=github.com\npath=storyarch-ai/storyarch-web.git\n\n",
        store=vault,  # type: ignore[arg-type]
    )
    assert out_http == ""

    # erase & store are strict no-ops so Git cannot mutate or wipe vault secrets
    assert handle_git_credential_request("erase", "protocol=https\nhost=github.com\npath=storyarch-ai/x\n", store=vault) == ""  # type: ignore[arg-type]
    assert vault.get("GITHUB_PAT_STORYARCH_AI") == "github_pat_story_secret"


def test_enroll_records_owner_scoped_policy(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def _mock_ok(path: str, token: str, **_: Any) -> tuple[int, dict[str, str], Any]:
        if path == "user":
            return 200, {}, {"login": "savagenights"}
        if path.startswith("orgs/tanukura/repos"):
            return 200, {}, [{"full_name": "tanukura/tanukura-tools"}]
        if path == "repos/tanukura/tanukura-tools/keys":
            return 403, {}, {}
        return 404, {}, {}

    monkeypatch.setattr("key_keep.github_pat._github_api_get", _mock_ok)
    vault = _MemoryVault()
    pstore = CredentialPolicyStore(tmp_path / "policies.json")
    res = enroll_github_org_pat(
        "tanukura",
        "github_pat_tanukuraValid123",
        store=vault,  # type: ignore[arg-type]
        policy_store=pstore,
        expires_in_days=90,
    )
    assert res["ok"] is True
    assert res["vault_key"] == "GITHUB_PAT_TANUKURA"
    pol = pstore.get("GITHUB_PAT_TANUKURA")
    assert pol is not None
    assert pol.scope_type == "owner"
    assert pol.owner_id == "tanukura"
    assert pol.cross_tenant_allowed is False


def test_extract_owner_and_workspace_detection(tmp_path: Path) -> None:
    assert extract_github_owner_from_path_or_url("https://github.com/storyarch-ai/storyarch-web.git") == "storyarch-ai"
    assert extract_github_owner_from_path_or_url("git@github.com:fablforge/fabl-flow.git") == "fablforge"
    sub = tmp_path / "STORYARCH" / "novel-noder" / "repo"
    sub.mkdir(parents=True)
    assert detect_github_org_from_cwd(sub) == "storyarch-ai"
