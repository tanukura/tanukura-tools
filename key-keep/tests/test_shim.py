"""Backwards-compatibility shim tests for `savage_keys` -> `key_keep`."""

from __future__ import annotations

import hashlib
import os
import subprocess
import sys
from pathlib import Path
from unittest.mock import patch

import key_keep
import pytest
import savage_keys
import savage_keys.aead as shim_aead
from key_keep import KeyringVault, aead as real_aead
from key_keep.transport import seal_payload, unseal_payload

_KEY_KEEP_SRC = str(Path(__file__).resolve().parent.parent / "src")


def _subprocess_env() -> dict[str, str]:
    env = dict(os.environ)
    existing = env.get("PYTHONPATH", "")
    env["PYTHONPATH"] = f"{_KEY_KEEP_SRC}{os.pathsep}{existing}" if existing else _KEY_KEEP_SRC
    return env


def test_savage_keys_shim_aliases_key_keep() -> None:
    assert savage_keys.KeyringVault is key_keep.KeyringVault
    assert savage_keys.DEFAULT_SERVICE == "key-keep"
    assert "savage-keys" in key_keep.KeyringVault.fallback_services
    assert shim_aead is real_aead

    master = hashlib.sha256(b"shim-test-master").digest()
    with patch("savage_keys.aead._load_chacha20_poly1305", return_value=None):
        rec = real_aead.aead_encrypt(master, "ok", "svc:K", require_vetted_aead=False)
        assert rec["alg"] == "hmac-sha256-ctr"


def test_savage_keys_lazy_submodule_resolution_in_fresh_process(tmp_path: Path) -> None:
    code = (
        "import savage_keys; "
        "a = savage_keys.aead; "
        "s = savage_keys.store; "
        "assert a.validate_key_name('MY_KEY') == 'MY_KEY'; "
        "import key_keep.aead, key_keep.store; "
        "assert a is key_keep.aead; "
        "assert s is key_keep.store; "
        "print('LAZY_SUBMOD_OK')"
    )
    proc = subprocess.run(
        [sys.executable, "-c", code],
        cwd=tmp_path,
        env=_subprocess_env(),
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr
    assert "LAZY_SUBMOD_OK" in proc.stdout

    with pytest.raises(AttributeError):
        _ = savage_keys.definitely_missing_submodule


@pytest.mark.parametrize(
    "module_name",
    ["key_keep", "key_keep.cli", "savage_keys", "savage_keys.cli"],
)
def test_key_keep_and_savage_keys_cli_module_entrypoints(tmp_path: Path, module_name: str) -> None:
    proc = subprocess.run(
        [sys.executable, "-m", module_name, "--help"],
        cwd=tmp_path,
        env=_subprocess_env(),
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr
    assert "usage: key-keep" in proc.stdout


def test_savage_keys_legacy_aead_fallback_lookup_and_list_keys(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("KEY_KEEP_MASTER_KEY", "shim-fallback-master")
    os_dir = tmp_path / "os"
    shared_dir = tmp_path / "sh"

    legacy = KeyringVault(
        service="savage-keys",
        os_secrets_dir=os_dir,
        shared_vault_dir=shared_dir,
        use_os_native=False,
        allow_env=False,
    )
    assert legacy.set("SHIM_LEGACY_TOKEN", "shim-secret", share_globally=False).ok

    modern = KeyringVault(
        service="key-keep",
        os_secrets_dir=os_dir,
        shared_vault_dir=shared_dir,
        use_os_native=False,
        allow_env=False,
    )
    assert modern.get("SHIM_LEGACY_TOKEN") == "shim-secret"
    assert modern.list_keys() == ["SHIM_LEGACY_TOKEN"]


def test_unseal_payload_accepts_legacy_savage_keys_aead_v1() -> None:
    # Legacy format unsealing
    modern = seal_payload({"API_KEY": "val-1"}, "shared-secret")
    assert modern["format"] == "key-keep-aead-v1"
    assert unseal_payload(modern, "shared-secret") == {"API_KEY": "val-1"}

    legacy_sealed = seal_payload({"API_KEY": "val-2"}, "shared-secret", context="savage-keys:hosted-v1")
    legacy_sealed["format"] = "savage-keys-aead-v1"
    assert unseal_payload(legacy_sealed, "shared-secret") == {"API_KEY": "val-2"}
