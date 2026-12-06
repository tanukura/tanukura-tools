"""Tests for Android Keystore & iOS Keychain encrypted storage backends in `key-keep`."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

import pytest

from key_keep import (
    KeyringVault,
    android_keystore_available,
    describe_platform_storage,
    detect_platform_family,
    ios_keychain_available,
    is_android,
    is_ios,
    register_mobile_backend,
)
from key_keep.backends import (
    default_os_secrets_dir,
    default_shared_vault_dir,
)
from key_keep.mobile import (
    android_keystore_delete,
    android_keystore_get,
    android_keystore_list_keys,
    android_keystore_set,
)


class _InMemoryMobileBackend:
    """In-memory mock matching `MobileKeystoreBackend` protocol (simulates Swift/Kotlin host bridge)."""

    def __init__(self) -> None:
        self._data: dict[tuple[str, str], str] = {}

    def get(self, service: str, key: str) -> str | None:
        return self._data.get((service, key))

    def set(self, service: str, key: str, value: str) -> bool:
        self._data[(service, key)] = value
        return True

    def delete(self, service: str, key: str) -> bool:
        return self._data.pop((service, key), None) is not None

    def list_keys(self, service: str) -> list[str]:
        return sorted(k for (svc, k) in self._data if svc == service)


def _clear_mobile_env(monkeypatch: pytest.MonkeyPatch) -> None:
    for var in (
        "ANDROID_ROOT",
        "ANDROID_DATA",
        "ANDROID_PRIVATE",
        "TERMUX_VERSION",
        "PREFIX",
        "KEY_KEEP_ANDROID_FILES_DIR",
        "KEY_KEEP_ANDROID_BRIDGE_CMD",
        "IOS_SIMULATOR",
        "PYTO_APP",
        "KEY_KEEP_IOS_APP_SUPPORT_DIR",
        "KEY_KEEP_IOS_APP_GROUP_DIR",
        "KEY_KEEP_HOME",
        "SAVAGE_VAULT_HOME",
    ):
        monkeypatch.delenv(var, raising=False)


def test_android_platform_detection_and_private_storage_paths(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _clear_mobile_env(monkeypatch)
    monkeypatch.setattr(sys, "platform", "android")
    app_files = tmp_path / "data_data_app_files"
    monkeypatch.setenv("KEY_KEEP_ANDROID_FILES_DIR", str(app_files))

    assert is_android() is True
    assert is_ios() is False
    assert detect_platform_family() == "android"

    os_dir = default_os_secrets_dir("tanukura-mobile")
    shared_dir = default_shared_vault_dir()
    assert os_dir == app_files / "tanukura-mobile" / "secrets"
    assert os_dir.is_dir()
    assert shared_dir == app_files / "key-keep-shared" / "secrets"

    desc = describe_platform_storage("tanukura-mobile")
    assert desc["platform_family"] == "android"
    assert "Android" in str(desc["native_backend"])
    assert "FBE" in str(desc["threat_model"]) or "TEE" in str(desc["threat_model"])


def test_ios_platform_detection_app_support_and_app_group_paths(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _clear_mobile_env(monkeypatch)
    monkeypatch.setattr(sys, "platform", "ios")
    app_support = tmp_path / "Library" / "Application Support"
    app_group = tmp_path / "GroupContainer"
    monkeypatch.setenv("KEY_KEEP_IOS_APP_SUPPORT_DIR", str(app_support))
    monkeypatch.setenv("KEY_KEEP_IOS_APP_GROUP_DIR", str(app_group))

    assert is_ios() is True
    assert is_android() is False
    assert detect_platform_family() == "ios"

    os_dir = default_os_secrets_dir("tanukura-ios")
    shared_dir = default_shared_vault_dir()
    assert os_dir == app_support / "tanukura-ios" / "secrets"
    assert "Documents" not in os_dir.parts
    assert shared_dir == app_group / "key-keep"

    desc = describe_platform_storage("tanukura-ios")
    assert desc["platform_family"] == "ios"
    assert "iOS" in str(desc["native_backend"])
    assert "Secure Enclave" in str(desc["threat_model"])


@pytest.mark.parametrize(
    ("target", "expected_backend_name"),
    [
        ("android", "android-keystore"),
        ("ios", "ios-keychain"),
    ],
)
def test_registered_mobile_host_bridge_full_vault_crud(
    target: str,
    expected_backend_name: str,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _clear_mobile_env(monkeypatch)
    monkeypatch.setattr(sys, "platform", target)
    monkeypatch.setenv("KEY_KEEP_MASTER_KEY", f"{target}-test-master-key")
    if target == "android":
        monkeypatch.setenv("KEY_KEEP_ANDROID_FILES_DIR", str(tmp_path / "android_priv"))
    else:
        monkeypatch.setenv("KEY_KEEP_IOS_APP_SUPPORT_DIR", str(tmp_path / "ios_app_support"))

    bridge = _InMemoryMobileBackend()
    register_mobile_backend(target, bridge)  # type: ignore[arg-type]
    try:
        if target == "android":
            assert android_keystore_available() is True
        else:
            assert ios_keychain_available() is True

        vault = KeyringVault(
            service=f"tanukura-{target}",
            use_os_native=True,
            use_systemd_creds=False,
            use_shared_vault=False,
            allow_env=False,
            os_secrets_dir=tmp_path / "os_vault",
            shared_vault_dir=tmp_path / "shared_vault",
        )
        res = vault.set("MOBILE_API_TOKEN", "mob_secret_987654", share_globally=False)
        assert res.ok is True
        assert expected_backend_name in res.backends

        lookup = vault.lookup("MOBILE_API_TOKEN")
        assert lookup.found is True
        assert lookup.value == "mob_secret_987654"
        assert lookup.source == f"{expected_backend_name}:tanukura-{target}"
        assert "MOBILE_API_TOKEN" in vault.list_keys()

        desc = vault.describe()
        assert desc["platform_family"] == target
        assert desc["mobile_keystore_available"] is True

        assert vault.delete("MOBILE_API_TOKEN") is True
        assert vault.lookup("MOBILE_API_TOKEN").found is False
        assert bridge.get(f"tanukura-{target}", "MOBILE_API_TOKEN") is None
    finally:
        register_mobile_backend(target, None)  # type: ignore[arg-type]


def test_android_stdin_json_bridge_command_roundtrip(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Verify `KEY_KEEP_ANDROID_BRIDGE_CMD` passes secrets strictly on stdin (never argv)."""
    _clear_mobile_env(monkeypatch)
    monkeypatch.setattr(sys, "platform", "android")
    db_path = tmp_path / "bridge_store.json"
    bridge_script = tmp_path / "fake_android_bridge.py"
    bridge_script.write_text(
        "import json, sys\n"
        "from pathlib import Path\n"
        f"db = Path({str(db_path)!r})\n"
        "data = json.loads(db.read_text('utf-8')) if db.exists() else {}\n"
        "req = json.loads(sys.stdin.read())\n"
        "op, svc, key = req.get('op'), req.get('service', ''), req.get('key', '')\n"
        "k = f'{svc}:{key}'\n"
        "if op == 'set':\n"
        "    data[k] = req['value']\n"
        "    db.write_text(json.dumps(data), 'utf-8')\n"
        "    print(json.dumps({'ok': True}))\n"
        "elif op == 'get':\n"
        "    val = data.get(k)\n"
        "    print(json.dumps({'ok': val is not None, 'value': val}))\n"
        "elif op == 'delete':\n"
        "    ok = data.pop(k, None) is not None\n"
        "    db.write_text(json.dumps(data), 'utf-8')\n"
        "    print(json.dumps({'ok': ok}))\n"
        "elif op == 'list':\n"
        "    pref = f'{svc}:'\n"
        "    keys = [x[len(pref):] for x in data if x.startswith(pref)]\n"
        "    print(json.dumps({'ok': True, 'keys': keys}))\n",
        encoding="utf-8",
    )
    py_exe = str(Path(sys.executable)).replace("\\", "/")
    sc_path = str(bridge_script).replace("\\", "/")
    monkeypatch.setenv("KEY_KEEP_ANDROID_BRIDGE_CMD", f'"{py_exe}" "{sc_path}"')

    assert android_keystore_available() is True
    assert android_keystore_set("svc-a", "OAUTH_GITHUB", "gho_mobile_token_123") is True
    assert android_keystore_get("svc-a", "OAUTH_GITHUB") == "gho_mobile_token_123"
    assert android_keystore_list_keys("svc-a") == ["OAUTH_GITHUB"]
    assert android_keystore_delete("svc-a", "OAUTH_GITHUB") is True
    assert android_keystore_get("svc-a", "OAUTH_GITHUB") is None


def test_android_jni_aes_gcm_keystore_blob_and_aad_integrity(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Exercise the AndroidKeyStore JNI AES-256-GCM sealing/unsealing path with a mocked JNI runtime."""
    _clear_mobile_env(monkeypatch)
    monkeypatch.setattr(sys, "platform", "android")
    monkeypatch.setenv("KEY_KEEP_ANDROID_FILES_DIR", str(tmp_path / "apk_files"))

    # Minimal deterministic mock of AndroidKeyStore + AES/GCM/NoPadding with real AAD check
    keystore_keys: dict[str, bytes] = {}

    class _FakeKeyStore:
        @classmethod
        def getInstance(cls, provider: str) -> _FakeKeyStore:
            assert provider == "AndroidKeyStore"
            return cls()

        def load(self, _param: Any) -> None:
            pass

        def containsAlias(self, alias: str) -> bool:
            return alias in keystore_keys

        def getKey(self, alias: str, _pw: Any) -> bytes:
            return keystore_keys[alias]

    class _FakeSpecBuilder:
        def __init__(self, alias: str, _purposes: int) -> None:
            self.alias = alias

        def setBlockModes(self, _mode: Any) -> None:
            pass

        def setEncryptionPaddings(self, _pad: Any) -> None:
            pass

        def setKeySize(self, _bits: int) -> None:
            pass

        def build(self) -> str:
            return self.alias

    class _FakeKeyGen:
        def __init__(self) -> None:
            self.alias = ""

        @classmethod
        def getInstance(cls, _alg: str, _prov: str) -> _FakeKeyGen:
            return cls()

        def init(self, alias: str) -> None:
            self.alias = alias

        def generateKey(self) -> bytes:
            keystore_keys[self.alias] = b"hw-bound-aes256-key"
            return keystore_keys[self.alias]

    class _FakeCipher:
        ENCRYPT_MODE = 1
        DECRYPT_MODE = 2

        def __init__(self) -> None:
            self._mode = 0
            self._aad = b""
            self._iv = b"0123456789ab"

        @classmethod
        def getInstance(cls, transform: str) -> _FakeCipher:
            assert transform == "AES/GCM/NoPadding"
            return cls()

        def init(self, mode: int, _key: Any, spec: Any = None) -> None:
            self._mode = mode
            if spec is not None:
                self._iv = spec[1]

        def getIV(self) -> bytes:
            return self._iv

        def updateAAD(self, aad: bytes) -> None:
            self._aad = bytes(aad)

        def doFinal(self, data: bytes) -> bytes:
            if self._mode == self.ENCRYPT_MODE:
                return self._aad + b"::" + data
            prefix = self._aad + b"::"
            if not data.startswith(prefix):
                raise RuntimeError("AEADBadTagException")
            return data[len(prefix) :]

    class _FakeKeyProps:
        PURPOSE_ENCRYPT = 1
        PURPOSE_DECRYPT = 2
        BLOCK_MODE_GCM = "GCM"
        ENCRYPTION_PADDING_NONE = "NoPadding"
        KEY_ALGORITHM_AES = "AES"

    fake_jni = {
        "KeyStore": _FakeKeyStore,
        "KeyGenerator": _FakeKeyGen,
        "Cipher": _FakeCipher,
        "GCMParameterSpec": lambda bits, iv: (bits, iv),
        "KeyProperties": _FakeKeyProps,
        "KeyGenParameterSpecBuilder": _FakeSpecBuilder,
    }
    monkeypatch.setattr("key_keep.mobile._load_android_jni_classes", lambda: fake_jni)

    assert android_keystore_set("tanukura-apk", "API_KEY", "secret-from-tee") is True
    assert android_keystore_get("tanukura-apk", "API_KEY") == "secret-from-tee"
    assert android_keystore_list_keys("tanukura-apk") == ["API_KEY"]

    # Verify blob on disk contains NO plaintext secret
    blob_dir = tmp_path / "apk_files" / "tanukura-apk" / "no_backup" / "android_keystore_blobs"
    blobs = list(blob_dir.glob("*.ks.json"))
    assert len(blobs) == 1
    raw_disk = blobs[0].read_text(encoding="utf-8")
    assert "secret-from-tee" not in raw_disk
    assert json.loads(raw_disk)["alg"] == "AndroidKeyStore-AES-256-GCM"

    assert android_keystore_delete("tanukura-apk", "API_KEY") is True
    assert android_keystore_get("tanukura-apk", "API_KEY") is None
