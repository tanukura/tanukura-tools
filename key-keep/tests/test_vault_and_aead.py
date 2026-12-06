"""Tests for stdlib-only isolation, AEAD vault, OS store abstraction, and AI governance."""

from __future__ import annotations

import ast
import hashlib
import hmac
import json
import os
import sys
from datetime import date
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from key_keep import (
    CredentialPolicyStore,
    KeyringVault,
    MissingCredentialError,
    active_cipher_info,
    authorize_ai_credential_use,
    check_keys,
    ensure_secret,
    ephemeral_env,
    validate_key_name,
)
from key_keep.aead import (
    aead_decrypt,
    aead_encrypt,
    delete_aead_store,
    get_master_key,
    list_aead_keys,
    read_aead_store,
    write_aead_store,
)


def test_package_has_zero_required_third_party_dependencies() -> None:
    """Verify every module imports only stdlib/relative, except optional `cryptography` in aead.py."""
    pkg_dir = Path(__file__).resolve().parent.parent / "src" / "key_keep"
    stdlib = sys.stdlib_module_names
    for py_file in pkg_dir.glob("*.py"):
        tree = ast.parse(py_file.read_text(encoding="utf-8"), filename=str(py_file))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    top = alias.name.split(".")[0]
                    assert top in stdlib or top == "key_keep", (
                        f"Non-stdlib import {alias.name} in {py_file.name}"
                    )
            elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
                top = node.module.split(".")[0]
                if py_file.name == "aead.py" and top == "cryptography":
                    continue
                assert top in stdlib or top == "key_keep", (
                    f"Non-stdlib import {node.module} in {py_file.name}"
                )


def test_validate_key_name_is_api_agnostic_and_safe() -> None:
    assert validate_key_name("  OPENAI_API_KEY ") == "OPENAI_API_KEY"
    assert validate_key_name("stripe.live/secret:v2") == "stripe.live/secret:v2"
    for bad in ("", "   ", "../escape", "/abs/path", "has spaces", "bad;cmd"):
        with pytest.raises(ValueError):
            validate_key_name(bad)


def test_aead_roundtrip_aad_tamper_and_key_listing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("SAVAGE_VAULT_MASTER_KEY", "test-master-secret")
    assert write_aead_store(tmp_path, "my-app", "ANY_VENDOR_KEY", "sec-abc-999")
    assert write_aead_store(tmp_path, "my-app", "WEBHOOK_SECRET", "whsec-111")
    assert list_aead_keys(tmp_path, "my-app") == ["ANY_VENDOR_KEY", "WEBHOOK_SECRET"]
    assert read_aead_store(tmp_path, "my-app", "ANY_VENDOR_KEY") == "sec-abc-999"
    # AAD prevents cross-service decryption
    assert read_aead_store(tmp_path, "other-app", "ANY_VENDOR_KEY") is None

    raw = (tmp_path / "vault.enc.json").read_text(encoding="utf-8")
    assert "sec-abc-999" not in raw
    assert "whsec-111" not in raw

    assert delete_aead_store(tmp_path, "my-app", "ANY_VENDOR_KEY")
    assert read_aead_store(tmp_path, "my-app", "ANY_VENDOR_KEY") is None
    assert list_aead_keys(tmp_path, "my-app") == ["WEBHOOK_SECRET"]


def test_vault_crud_prompt_and_ephemeral_env_mapping(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("SAVAGE_VAULT_MASTER_KEY", "vault-test-key")
    monkeypatch.delenv("STRIPE_KEY", raising=False)
    monkeypatch.delenv("CUSTOM_API_TOKEN", raising=False)

    vault = KeyringVault(
        service="agnostic-app",
        os_secrets_dir=tmp_path / "os_secrets",
        shared_vault_dir=tmp_path / "shared_vault",
        use_os_native=False,
        allow_env=False,
    )

    before = check_keys(["STRIPE_KEY", "CUSTOM_API_TOKEN"], store=vault)
    assert not before.all_present
    assert before.missing_keys == ["STRIPE_KEY", "CUSTOM_API_TOKEN"]

    with pytest.raises(MissingCredentialError):
        ensure_secret("STRIPE_KEY", store=vault, prompt_if_missing=False)

    val = ensure_secret(
        "STRIPE_KEY",
        store=vault,
        prompt_if_missing=True,
        prompt_fn=lambda k: f"sk_test_{k}",
    )
    assert val == "sk_test_STRIPE_KEY"
    assert vault.list_keys() == ["STRIPE_KEY"]

    with ephemeral_env(
        ["STRIPE_KEY"],
        store=vault,
        env_map={"STRIPE_KEY": "HOSTED_PAYMENT_KEY"},
        mutate_os_environ=True,
    ) as injected:
        assert injected == {"HOSTED_PAYMENT_KEY": "sk_test_STRIPE_KEY"}
        assert os.environ["HOSTED_PAYMENT_KEY"] == "sk_test_STRIPE_KEY"

    assert "HOSTED_PAYMENT_KEY" not in os.environ
    assert vault.delete("STRIPE_KEY")
    assert not vault.exists("STRIPE_KEY")


def test_policy_and_ai_governance_enforcement(tmp_path: Path) -> None:
    store = CredentialPolicyStore(tmp_path / "policies.json")
    pol = store.upsert(
        "tenant-a__web__CUSTOM_API_KEY",
        rotation_interval_days=30,
        mark_rotated=True,
        scope_type="asset",
        owner_id="tenant-a",
        asset_id="web",
        ai_access="deploy_with_approval",
        allowed_actions=["status", "push_https", "exec"],
        require_human_approval=True,
        today=date(2026, 11, 21),
    )
    assert pol.evaluate(today=date(2026, 11, 21))["days_remaining"] == 30

    assert authorize_ai_credential_use(
        pol, target_owner_id="tenant-a", target_asset_id="web", action="status"
    ).allowed
    assert not authorize_ai_credential_use(
        pol, target_owner_id="tenant-b", target_asset_id="web", action="status"
    ).allowed
    needs_hum = authorize_ai_credential_use(
        pol, target_owner_id="tenant-a", target_asset_id="web", action="push_https", human_approved=False
    )
    assert not needs_hum.allowed and needs_hum.requires_approval
    assert authorize_ai_credential_use(
        pol, target_owner_id="tenant-a", target_asset_id="web", action="push_https", human_approved=True
    ).allowed


def test_vetted_chacha20_hkdf_fallback_and_legacy_pbkdf2_decrypt(tmp_path: Path) -> None:
    master = hashlib.sha256(b"high-entropy-master").digest()

    # 1. Vetted ChaCha20-Poly1305 + HKDF-SHA256 when cryptography is present
    info = active_cipher_info()
    assert info["vetted_aead"] is True
    assert info["kdf"] == "hkdf-sha256"
    rec_v2 = aead_encrypt(master, "chacha-secret", "svc:K1")
    assert rec_v2["alg"] == "chacha20-poly1305"
    assert rec_v2["kdf"] == "hkdf-sha256"
    assert aead_decrypt(master, rec_v2, "svc:K1") == "chacha-secret"
    assert aead_decrypt(master, rec_v2, "wrong:K1") is None

    # 2. Strict default rejects missing cryptography; explicit require_vetted_aead=False permits stdlib fallback
    from key_keep.aead import MissingCryptoBackendError

    with patch("key_keep.aead._load_chacha20_poly1305", return_value=None):
        with pytest.raises(MissingCryptoBackendError):
            aead_encrypt(master, "stdlib-secret", "svc:K2")
        rec_fb = aead_encrypt(master, "stdlib-secret", "svc:K2", require_vetted_aead=False)
        assert rec_fb["alg"] == "hmac-sha256-ctr"
        assert rec_fb["kdf"] == "hkdf-sha256"
        assert aead_decrypt(master, rec_fb, "svc:K2") == "stdlib-secret"

    # 3. Legacy v1 PBKDF2 record still decrypts transparently
    import base64
    from key_keep.aead import LEGACY_PBKDF2_ITERATIONS, _keystream

    salt = b"0123456789abcdef"
    nonce = b"fedcba9876543210"
    derived = hashlib.pbkdf2_hmac("sha256", master, salt, LEGACY_PBKDF2_ITERATIONS, dklen=64)
    pt = b"legacy-val"
    ct = bytes(a ^ b for a, b in zip(pt, _keystream(derived[:32], nonce, len(pt))))
    tag = hmac.new(derived[32:], b"svc:LEG" + nonce + ct, hashlib.sha256).hexdigest()
    legacy_rec = {
        "s": base64.b64encode(salt).decode("ascii"),
        "n": base64.b64encode(nonce).decode("ascii"),
        "c": base64.b64encode(ct).decode("ascii"),
        "t": tag,
    }
    assert aead_decrypt(master, legacy_rec, "svc:LEG") == "legacy-val"


def test_env_does_not_override_stored_key_and_master_key_file_policy(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    for ci_var in ("CI", "GITHUB_ACTIONS", "GITLAB_CI", "BUILDKITE", "CIRCLECI"):
        monkeypatch.delenv(ci_var, raising=False)
    monkeypatch.delenv("KEY_KEEP_MASTER_KEY", raising=False)
    monkeypatch.delenv("SAVAGE_VAULT_MASTER_KEY", raising=False)

    # Default fail-closed: no .master.key fallback
    with pytest.raises(RuntimeError):
        get_master_key(tmp_path / "strict")

    monkeypatch.setenv("SAVAGE_VAULT_MASTER_KEY", "vault-env-master")
    monkeypatch.setenv("MY_API_KEY", "hijacked-env-value")

    # Outside CI, allow_env=None resolves to False (and defaults are fail-closed)
    vault_strict = KeyringVault(
        service="env-test",
        os_secrets_dir=tmp_path / "os_secrets",
        shared_vault_dir=tmp_path / "shared_vault",
        use_os_native=False,
        use_systemd_creds=False,
    )
    assert vault_strict.allow_master_key_file is False
    assert vault_strict.require_vetted_aead is True
    assert vault_strict.effective_allow_env is False
    assert vault_strict.get("MY_API_KEY") is None  # Env ignored locally!

    # Inside CI, allow_env=None auto-enables env fallback with vault_first precedence
    monkeypatch.setenv("CI", "true")
    vault_ci = KeyringVault(
        service="env-test",
        os_secrets_dir=tmp_path / "os_secrets",
        shared_vault_dir=tmp_path / "shared_vault",
        use_os_native=False,
        use_systemd_creds=False,
    )
    assert vault_ci.effective_allow_env is True
    assert vault_ci.lookup("MY_API_KEY").source == "process-env"
    assert vault_ci.get("MY_API_KEY") == "hijacked-env-value"

    # Explicit allow_env=False (--no-env) overrides CI auto-detection
    vault_no_env = KeyringVault(
        service="env-test",
        os_secrets_dir=tmp_path / "os_secrets",
        shared_vault_dir=tmp_path / "shared_vault",
        use_os_native=False,
        use_systemd_creds=False,
        allow_env=False,
    )
    assert vault_no_env.effective_allow_env is False
    assert vault_no_env.get("MY_API_KEY") is None

    vault_strict.set("MY_API_KEY", "stored-vault-value")
    # Even inside CI or with allow_env=True (vault_first), stored vault wins over env
    assert vault_ci.get("MY_API_KEY") == "stored-vault-value"
    assert vault_ci.lookup("MY_API_KEY").source == "os-encrypted-vault:env-test"

    vault_opt_in = KeyringVault(
        service="env-test",
        os_secrets_dir=tmp_path / "os_secrets",
        shared_vault_dir=tmp_path / "shared_vault",
        use_os_native=False,
        use_systemd_creds=False,
        allow_env=True,
    )
    assert vault_opt_in.get("MY_API_KEY") == "stored-vault-value"
    assert vault_opt_in.lookup("MY_API_KEY").source == "os-encrypted-vault:env-test"


def test_systemd_creds_backend_integration(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from key_keep import backends

    monkeypatch.setenv("SAVAGE_VAULT_MASTER_KEY", "sc-test-master")
    creds_dir = tmp_path / "credstore.encrypted"
    stored_blobs: dict[str, str] = {}

    def fake_sc_run(cmd, **kwargs):
        proc = MagicMock()
        if cmd[1] == "encrypt":
            name_arg = next(c for c in cmd if c.startswith("--name=")).split("=", 1)[1]
            stored_blobs[name_arg] = kwargs["input"]
            if cmd[-1] != "-":
                Path(cmd[-1]).write_bytes(b"SYSTEMD-CRED-BLOB")
            proc.returncode = 0
            proc.stdout = ""
        elif cmd[1] == "decrypt":
            name_arg = next(c for c in cmd if c.startswith("--name=")).split("=", 1)[1]
            proc.returncode = 0 if name_arg in stored_blobs else 1
            proc.stdout = stored_blobs.get(name_arg, "")
        return proc

    with patch.object(backends.sys, "platform", "linux"), patch.object(
        backends.shutil, "which", side_effect=lambda name: "/usr/bin/systemd-creds" if name == "systemd-creds" else None
    ), patch.object(backends.subprocess, "run", side_effect=fake_sc_run):
        assert backends.systemd_creds_available()
        vault = KeyringVault(
            service="vps-app",
            os_secrets_dir=tmp_path / "os_secrets",
            shared_vault_dir=tmp_path / "shared_vault",
            systemd_creds_dir=creds_dir,
            use_os_native=False,
            use_systemd_creds=True,
            use_shared_vault=False,
        )
        res = vault.set("PROD_DB_URL", "postgres://db.internal/app", share_globally=False)
        assert res.ok
        assert any(b.startswith("systemd-creds") for b in res.backends)
        assert (creds_dir / "vps-app__PROD_DB_URL.cred").is_file()
        assert json.loads((tmp_path / "os_secrets" / "vault.enc.json").read_text())["vps-app"]["PROD_DB_URL"]["alg"] == "chacha20-poly1305"
        assert vault.list_keys() == ["PROD_DB_URL"]

        # Verify decryption goes straight through systemd-creds
        lookup = vault.lookup("PROD_DB_URL")
        assert lookup.value == "postgres://db.internal/app"
        assert lookup.source == "systemd-creds:vps-app"
        assert vault.delete("PROD_DB_URL")
        assert not (creds_dir / "vps-app__PROD_DB_URL.cred").exists()


def test_missing_cryptography_raises_explicit_error_on_chacha_vault_read(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    from key_keep import cli
    from key_keep.aead import MissingCryptoBackendError

    monkeypatch.setenv("KEY_KEEP_MASTER_KEY", "chacha-read-test")
    vault = KeyringVault(
        service="chacha-app",
        os_secrets_dir=tmp_path / "os_secrets",
        shared_vault_dir=tmp_path / "shared_vault",
        use_os_native=False,
        use_systemd_creds=False,
        use_shared_vault=False,
    )
    res = vault.set("GITHUB_APP_KEY", "pem-secret-body", share_globally=False)
    assert res.ok

    with patch("key_keep.aead._load_chacha20_poly1305", return_value=None):
        with pytest.raises(MissingCryptoBackendError, match="cryptography"):
            vault.lookup("GITHUB_APP_KEY")
        with pytest.raises(MissingCryptoBackendError, match="cryptography"):
            vault.get("GITHUB_APP_KEY")

        with patch("key_keep.store.default_os_secrets_dir", return_value=tmp_path / "os_secrets"), patch(
            "key_keep.store.default_shared_vault_dir", return_value=tmp_path / "shared_vault"
        ):
            code = cli.main(
                [
                    "--service",
                    "chacha-app",
                    "--no-native",
                    "check",
                    "--keys",
                    "GITHUB_APP_KEY",
                ]
            )
            assert code == 2
            payload = json.loads(capsys.readouterr().out)
            assert payload["error_type"] == "MissingCryptoBackendError"


def test_systemd_creds_rootless_systemd_255_vs_256_and_strict_no_master_key_fallback(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from key_keep import backends

    monkeypatch.delenv("KEY_KEEP_MASTER_KEY", raising=False)
    monkeypatch.delenv("SAVAGE_VAULT_MASTER_KEY", raising=False)
    creds_dir = tmp_path / "credstore.encrypted"

    # Case A: systemd 255 unprivileged (uid=1000) -> Permission denied, usable=False, set fails loudly (no .master.key)
    def fake_run_255(cmd, **kwargs):
        proc = MagicMock()
        if "--version" in cmd:
            proc.returncode = 0
            proc.stdout = "systemd 255 (255.4-1ubuntu8.4)"
            proc.stderr = ""
        elif "encrypt" in cmd:
            proc.returncode = 1
            proc.stdout = ""
            proc.stderr = "Failed to determine local credential host secret: Permission denied."
        else:
            proc.returncode = 1
            proc.stdout = ""
            proc.stderr = ""
        return proc

    with patch.object(backends.sys, "platform", "linux"), patch.object(
        backends, "_is_unprivileged_user", return_value=True
    ), patch.object(
        backends.shutil, "which", side_effect=lambda name: "/usr/bin/systemd-creds" if name == "systemd-creds" else None
    ), patch.object(backends.subprocess, "run", side_effect=fake_run_255):
        probe = backends.probe_systemd_creds()
        assert probe["available"] is True
        assert probe["usable"] is False
        assert probe["version"] == 255
        assert probe["user_mode"] is False
        assert "Permission denied" in str(probe["error"])
        assert backends.systemd_creds_available() is False

        desc = backends.describe_platform_storage(
            service="rootless-app",
            os_secrets_dir=tmp_path / "os_secrets",
            shared_vault_dir=tmp_path / "shared_vault",
            systemd_creds_dir=creds_dir,
        )
        assert desc["systemd_creds_usable"] is False
        assert "systemd-creds unusable" in str(desc["native_backend"])

        vault = KeyringVault(
            service="rootless-app",
            os_secrets_dir=tmp_path / "os_secrets",
            shared_vault_dir=tmp_path / "shared_vault",
            systemd_creds_dir=creds_dir,
            use_os_native=False,
            use_systemd_creds=True,
            use_shared_vault=False,
        )
        res = vault.set("SERVICE_KEY", "secret-val", share_globally=False)
        assert res.ok is False
        assert res.error is not None
        assert "Permission denied" in res.error or ".master.key" in res.error
        assert not (tmp_path / "os_secrets" / ".master.key").exists()

    # Case B: systemd 256 unprivileged (uid=1000) -> auto passes --user, probe usable=True, roundtrip works
    seen_cmds: list[list[str]] = []
    blobs: dict[str, str] = {}

    def fake_run_256(cmd, **kwargs):
        seen_cmds.append(list(cmd))
        proc = MagicMock()
        if "--version" in cmd:
            proc.returncode = 0
            proc.stdout = "systemd 256 (256.7)"
            proc.stderr = ""
        elif "encrypt" in cmd:
            name_arg = next(c for c in cmd if c.startswith("--name=")).split("=", 1)[1]
            assert "--user" in cmd
            blobs[name_arg] = kwargs["input"]
            if cmd[-1] != "-":
                Path(cmd[-1]).write_bytes(b"SYSTEMD-USER-CRED")
            proc.returncode = 0
            proc.stdout = "ENCRYPTED"
            proc.stderr = ""
        elif "decrypt" in cmd:
            name_arg = next(c for c in cmd if c.startswith("--name=")).split("=", 1)[1]
            assert "--user" in cmd
            proc.returncode = 0 if name_arg in blobs else 1
            proc.stdout = blobs.get(name_arg, "")
            proc.stderr = ""
        return proc

    with patch.object(backends.sys, "platform", "linux"), patch.object(
        backends, "_is_unprivileged_user", return_value=True
    ), patch.object(
        backends.shutil, "which", side_effect=lambda name: "/usr/bin/systemd-creds" if name == "systemd-creds" else None
    ), patch.object(backends.subprocess, "run", side_effect=fake_run_256):
        probe = backends.probe_systemd_creds()
        assert probe["usable"] is True
        assert probe["user_mode"] is True
        assert probe["version"] == 256

        vault = KeyringVault(
            service="rootless-app",
            os_secrets_dir=tmp_path / "os_secrets",
            shared_vault_dir=tmp_path / "shared_vault",
            systemd_creds_dir=creds_dir,
            use_os_native=False,
            use_systemd_creds=True,
            use_shared_vault=False,
        )
        res = vault.set("SERVICE_KEY", "secret-val", share_globally=False)
        assert res.ok is True
        assert res.backends == ("systemd-creds:auto",)
        assert vault.get("SERVICE_KEY") == "secret-val"
        assert not (tmp_path / "os_secrets" / ".master.key").exists()


def test_keyring_vault_aead_fallback_services_os_and_shared_dirs(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("KEY_KEEP_MASTER_KEY", "fallback-aead-master")
    os_dir = tmp_path / "os_secrets"
    shared_dir = tmp_path / "shared_vault"

    # Write secret strictly under legacy service without global sharing
    legacy_vault = KeyringVault(
        service="savage-keys",
        os_secrets_dir=os_dir,
        shared_vault_dir=shared_dir,
        use_os_native=False,
        use_systemd_creds=False,
        allow_env=False,
    )
    res = legacy_vault.set("LEGACY_AEAD_KEY", "legacy-secret-1", share_globally=False)
    assert res.ok

    modern_vault = KeyringVault(
        service="key-keep",
        fallback_services=("savage-keys", "savage-vault:global"),
        os_secrets_dir=os_dir,
        shared_vault_dir=shared_dir,
        use_os_native=False,
        use_systemd_creds=False,
        allow_env=False,
    )
    hit = modern_vault.lookup("LEGACY_AEAD_KEY")
    assert hit.value == "legacy-secret-1"
    assert hit.source == "os-encrypted-vault:savage-keys"
    assert modern_vault.get("LEGACY_AEAD_KEY") == "legacy-secret-1"
    assert "LEGACY_AEAD_KEY" in modern_vault.list_keys()

    # Primary service value takes precedence over fallback service value
    assert modern_vault.set("LEGACY_AEAD_KEY", "primary-secret-2", share_globally=False).ok
    hit_primary = modern_vault.lookup("LEGACY_AEAD_KEY")
    assert hit_primary.value == "primary-secret-2"
    assert hit_primary.source == "os-encrypted-vault:key-keep"

    # Shared vault also discovers entries stored under primary & fallback service names
    assert write_aead_store(shared_dir, "savage-keys", "SHARED_LEGACY_ONLY", "shared-legacy-val")
    assert write_aead_store(shared_dir, "savage-keys", "SHARED_PRECEDENCE", "from-fallback")
    assert write_aead_store(shared_dir, "key-keep", "SHARED_PRECEDENCE", "from-primary")

    assert modern_vault.lookup("SHARED_LEGACY_ONLY").value == "shared-legacy-val"
    assert modern_vault.lookup("SHARED_LEGACY_ONLY").source == "shared-aead-vault:savage-keys"
    assert modern_vault.lookup("SHARED_PRECEDENCE").value == "from-primary"
    assert modern_vault.lookup("SHARED_PRECEDENCE").source == "shared-aead-vault:key-keep"
    keys = modern_vault.list_keys()
    assert {"LEGACY_AEAD_KEY", "SHARED_LEGACY_ONLY", "SHARED_PRECEDENCE"}.issubset(keys)


def test_keyring_vault_aead_fallback_per_service_default_os_dir(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("KEY_KEEP_MASTER_KEY", "per-app-os-dir-master")
    monkeypatch.setenv("APPDATA", str(tmp_path / "appdata"))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "xdg"))
    monkeypatch.setenv("KEY_KEEP_HOME", str(tmp_path / "shared_home"))

    legacy = KeyringVault(
        service="savage-keys",
        use_os_native=False,
        use_systemd_creds=False,
        allow_env=False,
    )
    assert legacy.set("PER_APP_KEY", "per-app-secret", share_globally=False).ok

    modern = KeyringVault(
        service="key-keep",
        use_os_native=False,
        use_systemd_creds=False,
        allow_env=False,
    )
    hit = modern.lookup("PER_APP_KEY")
    assert hit.value == "per-app-secret"
    assert hit.source == "os-encrypted-vault:savage-keys"
    assert "PER_APP_KEY" in modern.list_keys()


def test_code_puppy_v1_keyring_service_isolation_and_redaction(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from key_keep.redaction import redact_text

    monkeypatch.setenv("KEY_KEEP_MASTER_KEY", "cp-v1-test-master-key")
    vault = KeyringVault(
        service="code-puppy-v1",
        os_secrets_dir=tmp_path / "os_secrets",
        shared_vault_dir=tmp_path / "shared",
        use_os_native=False,
        use_systemd_creds=False,
        allow_env=False,
    )
    secret_val = "sk-cpv1-secret-token-42"
    res = vault.set("OPENAI_API_KEY", secret_val, share_globally=False)
    assert res.ok is True
    assert secret_val not in str(res)
    assert vault.get("OPENAI_API_KEY") == secret_val

    # Other service must not read code-puppy-v1 entry when share_globally=False
    other_vault = KeyringVault(
        service="other-service",
        os_secrets_dir=tmp_path / "os_secrets",
        shared_vault_dir=tmp_path / "shared",
        use_os_native=False,
        use_systemd_creds=False,
        allow_env=False,
    )
    assert other_vault.get("OPENAI_API_KEY") is None

    # Redaction strips the brokered secret completely
    redacted = redact_text(f"Bearer {secret_val}", secrets=[secret_val])
    assert secret_val not in redacted
