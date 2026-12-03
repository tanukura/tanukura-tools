"""Tests verifying web-weaver uses key-keep credentials with zero duplicated vault code."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

import key_keep
from key_keep.aead import delete_aead_store, read_aead_store, write_aead_store
from key_keep.metadata import CredentialPolicyStore
from key_keep.store import KeyringVault
from key_keep.workflow import (
    MissingCredentialError,
    check_keys,
    ensure_secret,
    ephemeral_env,
)
from web_weaver import vault as ww_vault


def test_credentials_deduplicated_and_wired_to_key_keep() -> None:
    """Verify no local credentials/ package remains and web_weaver imports KeyringVault from key_keep."""
    src_root = Path(__file__).resolve().parent.parent / "src"
    assert not (src_root / "web_weaver" / "credentials").exists()
    assert not (src_root / "savage_web" / "credentials").exists()
    assert not (src_root / "savage_web.egg-info").exists()
    assert ww_vault.KeyringVault is key_keep.KeyringVault


def test_aead_roundtrip_and_aad_integrity(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("KEY_KEEP_MASTER_KEY", "test-master-secret")
    assert write_aead_store(tmp_path, "web-weaver", "CF_API_TOKEN", "tok-12345")
    assert read_aead_store(tmp_path, "web-weaver", "CF_API_TOKEN") == "tok-12345"
    # Wrong service fails AAD check and returns None
    assert read_aead_store(tmp_path, "other-service", "CF_API_TOKEN") is None
    # Secret must not appear in plaintext in vault.enc.json
    raw_text = (tmp_path / "vault.enc.json").read_text(encoding="utf-8")
    assert "tok-12345" not in raw_text
    assert delete_aead_store(tmp_path, "web-weaver", "CF_API_TOKEN")
    assert read_aead_store(tmp_path, "web-weaver", "CF_API_TOKEN") is None


def test_vault_set_get_delete_and_check_keys(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SAVAGE_VAULT_MASTER_KEY", "vault-test-key")
    monkeypatch.delenv("CF_API_TOKEN", raising=False)
    monkeypatch.delenv("GITHUB_TOKEN", raising=False)

    vault = KeyringVault(
        service="savage-web-test",
        os_secrets_dir=tmp_path / "os_secrets",
        shared_vault_dir=tmp_path / "shared_vault",
        use_os_native=False,
        allow_env=False,
    )

    before = check_keys(["CF_API_TOKEN", "GITHUB_TOKEN"], store=vault)
    assert not before.all_present
    assert before.missing_keys == ["CF_API_TOKEN", "GITHUB_TOKEN"]

    res = vault.set("CF_API_TOKEN", "cf-secret-xyz")
    assert res.ok
    assert vault.get("CF_API_TOKEN") == "cf-secret-xyz"

    mid = check_keys(["CF_API_TOKEN", "GITHUB_TOKEN"], store=vault)
    assert not mid.all_present
    assert mid.missing_keys == ["GITHUB_TOKEN"]

    assert vault.delete("CF_API_TOKEN")
    assert vault.get("CF_API_TOKEN") is None


def test_ensure_secret_prompts_when_missing_and_stores(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("SAVAGE_VAULT_MASTER_KEY", "prompt-test-key")
    vault = KeyringVault(
        service="savage-web-test",
        os_secrets_dir=tmp_path / "os_secrets",
        shared_vault_dir=tmp_path / "shared_vault",
        use_os_native=False,
        allow_env=False,
    )

    with pytest.raises(MissingCredentialError) as exc:
        ensure_secret("CF_API_TOKEN", store=vault, prompt_if_missing=False)
    assert exc.value.missing_keys == ["CF_API_TOKEN"]

    val = ensure_secret(
        "CF_API_TOKEN",
        store=vault,
        prompt_if_missing=True,
        prompt_fn=lambda k: f"entered-{k}",
    )
    assert val == "entered-CF_API_TOKEN"
    assert vault.get("CF_API_TOKEN") == "entered-CF_API_TOKEN"


def test_ephemeral_env_injects_and_cleans_up(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("SAVAGE_VAULT_MASTER_KEY", "ephemeral-test-key")
    monkeypatch.delenv("TEST_EPHEMERAL_KEY", raising=False)
    vault = KeyringVault(
        service="savage-web-test",
        os_secrets_dir=tmp_path / "os_secrets",
        shared_vault_dir=tmp_path / "shared_vault",
        use_os_native=False,
        allow_env=False,
    )
    vault.set("TEST_EPHEMERAL_KEY", "ephemeral-val-999")

    with ephemeral_env(["TEST_EPHEMERAL_KEY"], store=vault, mutate_os_environ=True) as env_map:
        assert env_map["TEST_EPHEMERAL_KEY"] == "ephemeral-val-999"
        assert os.environ["TEST_EPHEMERAL_KEY"] == "ephemeral-val-999"

    assert "TEST_EPHEMERAL_KEY" not in os.environ


def test_credential_policy_expiration_and_auto_rotate(tmp_path: Path) -> None:
    from datetime import date

    store = CredentialPolicyStore(tmp_path / "credential_policies.json")
    pol = store.upsert(
        "CF_API_TOKEN",
        rotation_interval_days=90,
        auto_rotate=True,
        mark_rotated=True,
        today=date(2026, 11, 20),
    )
    eval_ok = pol.evaluate(today=date(2026, 11, 20))
    assert eval_ok["expires_at"] == "2027-02-18"
    assert eval_ok["days_remaining"] == 90
    assert eval_ok["expiration_status"] == "ok"
    assert eval_ok["auto_rotate"] is True

    eval_soon = pol.evaluate(today=date(2027, 2, 10))
    assert eval_soon["expiration_status"] == "expiring_soon"
    assert eval_soon["rotation_due"] is True

    pol2 = store.upsert("CF_API_TOKEN", expires_at="2027-06-01", auto_rotate=False)
    eval_custom = pol2.evaluate(today=date(2026, 11, 20))
    assert eval_custom["expires_at"] == "2027-06-01"
    assert eval_custom["auto_rotate"] is False

    pol3 = store.upsert("CF_API_TOKEN", clear_expiry=True)
    assert pol3.evaluate()["expiration_status"] == "unset"


def test_ai_governance_blocks_cross_tenant_and_cross_asset(tmp_path: Path) -> None:
    from web_weaver.contracts import authorize_ai_credential_use

    store = CredentialPolicyStore(tmp_path / "credential_policies.json")
    pol = store.upsert(
        "fabl-forge__fabl-forge-web__CF_API_TOKEN",
        scope_type="asset",
        owner_id="fabl-forge",
        asset_id="fabl-forge-web",
        ai_access="deploy_with_approval",
        allowed_actions=["verify", "status", "plan", "dry_run", "deploy"],
        require_human_approval=True,
    )

    # Same tenant + same asset + read/plan allowed
    ok = authorize_ai_credential_use(
        pol, target_owner_id="fabl-forge", target_asset_id="fabl-forge-web", action="dry_run"
    )
    assert ok.allowed is True

    # Cross-tenant blocked
    bad_tenant = authorize_ai_credential_use(
        pol, target_owner_id="tanukura", target_asset_id="fabl-forge-web", action="status"
    )
    assert bad_tenant.allowed is False
    assert "Tenant boundary violation" in bad_tenant.reason

    # Cross-asset blocked even within same tenant
    bad_asset = authorize_ai_credential_use(
        pol, target_owner_id="fabl-forge", target_asset_id="other-site", action="status"
    )
    assert bad_asset.allowed is False
    assert "Asset boundary violation" in bad_asset.reason

    # Mutating action requires human approval
    needs_approval = authorize_ai_credential_use(
        pol,
        target_owner_id="fabl-forge",
        target_asset_id="fabl-forge-web",
        action="deploy",
        human_approved=False,
    )
    assert needs_approval.allowed is False
    assert needs_approval.requires_approval is True

    approved = authorize_ai_credential_use(
        pol,
        target_owner_id="fabl-forge",
        target_asset_id="fabl-forge-web",
        action="deploy",
        human_approved=True,
    )
    assert approved.allowed is True
