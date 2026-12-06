"""Mobile OS-native encrypted credential backends (Android Keystore TEE/StrongBox & iOS Keychain).

Zero required third-party dependencies:
- **iOS (PEP 730 / BeeWare / Pyto / Pythonista / embedded CPython):**
  Uses Apple's native ``Security.framework`` & ``CoreFoundation.framework`` directly via ``ctypes``
  (``SecItemAdd``, ``SecItemCopyMatching``, ``SecItemUpdate``, ``SecItemDelete``) with
  ``kSecAttrAccessibleAfterFirstUnlockThisDeviceOnly`` (hardware-encrypted by Secure Enclave /
  iOS Data Protection and excluded from unencrypted backups).
- **Android (PEP 738 / Chaquopy / Kivy-p4a / BeeWare / Termux):**
  1. In-process host bridge via ``register_mobile_backend("android", ...)`` (Kotlin/Flutter/RN).
  2. Stdin-JSON helper command via ``KEY_KEEP_ANDROID_BRIDGE_CMD`` (secrets travel strictly on stdin).
  3. In-process Android JNI (Chaquopy ``java`` or Kivy ``jnius``) using hardware-backed
     ``AndroidKeyStore`` AES-256-GCM keys (API 23+ TEE/StrongBox) sealing atomic ``0o600`` blobs
     inside app-private ``no_backup`` internal storage (never external/SD storage).
- **App-private encrypted vault fallback:**
  Both Android (FBE-protected internal storage) and iOS (``Library/Application Support``, never
  iCloud-synced ``Documents``) keep AEAD vault files inside strict ``0o700`` app-private sandboxes.
"""

from __future__ import annotations

import base64
import ctypes
import hashlib
import importlib
import json
import os
import platform
import re
import shlex
import subprocess
import sys
from pathlib import Path
from typing import Any, Literal, Protocol, runtime_checkable

_ERR_SEC_SUCCESS = 0
_ERR_SEC_DUPLICATE_ITEM = -25299
_ERR_SEC_ITEM_NOT_FOUND = -25300
_CF_STRING_ENCODING_UTF8 = 0x08000100

_ANDROID_KEY_ALIAS_PREFIX = "tanukura.key_keep.aes256gcm."
_ANDROID_GCM_IV_BYTES = 12
_ANDROID_GCM_TAG_BITS = 128


@runtime_checkable
class MobileKeystoreBackend(Protocol):
    """Protocol for custom Swift/ObjC/Kotlin/Flutter/RN mobile keystore host bridges."""

    def get(self, service: str, key: str) -> str | None: ...
    def set(self, service: str, key: str, value: str) -> bool: ...
    def delete(self, service: str, key: str) -> bool: ...
    def list_keys(self, service: str) -> list[str]: ...


_REGISTERED_MOBILE_BACKENDS: dict[str, MobileKeystoreBackend] = {}


def register_mobile_backend(
    target: Literal["android", "ios"],
    backend: MobileKeystoreBackend | None,
) -> None:
    """Register (or clear with ``None``) an in-process native host bridge for Android or iOS."""
    key = target.strip().lower()
    if key not in ("android", "ios"):
        raise ValueError(f"Unsupported mobile backend target {target!r}; expected 'android' or 'ios'.")
    if backend is None:
        _REGISTERED_MOBILE_BACKENDS.pop(key, None)
    else:
        _REGISTERED_MOBILE_BACKENDS[key] = backend


def get_registered_mobile_backend(target: Literal["android", "ios"]) -> MobileKeystoreBackend | None:
    """Return the registered custom host bridge for ``target``, if any."""
    return _REGISTERED_MOBILE_BACKENDS.get(target.strip().lower())


def is_android() -> bool:
    """Return True when running on Android (PEP 738, Chaquopy, BeeWare, Kivy, or Termux)."""
    if sys.platform == "android" or hasattr(sys, "getandroidapilevel"):
        return True
    return bool(
        os.environ.get("ANDROID_ROOT")
        or os.environ.get("ANDROID_DATA")
        or os.environ.get("ANDROID_PRIVATE")
        or os.environ.get("TERMUX_VERSION")
        or os.environ.get("KEY_KEEP_ANDROID_FILES_DIR")
    )


def is_ios() -> bool:
    """Return True when running on iOS / iPadOS (PEP 730, BeeWare, Pyto, Pythonista, Simulator)."""
    if sys.platform == "ios":
        return True
    if (
        os.environ.get("IOS_SIMULATOR")
        or os.environ.get("PYTO_APP")
        or os.environ.get("KEY_KEEP_IOS_APP_SUPPORT_DIR")
        or os.environ.get("KEY_KEEP_IOS_APP_GROUP_DIR")
    ):
        return True
    return sys.platform == "darwin" and platform.machine().startswith(("iPhone", "iPad", "iPod"))


def detect_platform_family() -> str:
    """Return canonical platform family: ``android``, ``ios``, ``windows``, ``macos``, or ``linux``."""
    if is_ios():
        return "ios"
    if is_android():
        return "android"
    if sys.platform == "win32":
        return "windows"
    if sys.platform == "darwin":
        return "macos"
    return "linux"


def _ensure_private_dir(target: Path) -> Path:
    target.mkdir(parents=True, exist_ok=True)
    if os.name == "posix":
        try:
            os.chmod(target, 0o700)
        except OSError:
            pass
    return target


def default_android_secrets_dir(app_name: str = "key-keep") -> Path:
    """Return Android app-private FBE-protected directory (never external/SD storage)."""
    clean_app = (app_name or "key-keep").strip() or "key-keep"
    explicit = (os.environ.get("KEY_KEEP_ANDROID_FILES_DIR") or "").strip()
    if explicit:
        root = Path(explicit).expanduser()
    elif (os.environ.get("ANDROID_PRIVATE") or "").strip():
        root = Path(os.environ["ANDROID_PRIVATE"]).expanduser()
    elif (os.environ.get("TERMUX_VERSION") or "").strip() and (os.environ.get("PREFIX") or "").strip():
        # Inside Termux's Android app-private sandbox (/data/data/com.termux/files/usr/var/lib)
        root = Path(os.environ["PREFIX"]).expanduser() / "var" / "lib"
    else:
        xdg = (os.environ.get("XDG_CONFIG_HOME") or "").strip()
        root = Path(xdg).expanduser() if xdg else Path.home() / ".local" / "share"
    return _ensure_private_dir(root / clean_app / "secrets")


def default_ios_secrets_dir(app_name: str = "key-keep") -> Path:
    """Return iOS sandboxed ``Library/Application Support`` directory (excluded from Files/iCloud Drive)."""
    clean_app = (app_name or "key-keep").strip() or "key-keep"
    explicit = (os.environ.get("KEY_KEEP_IOS_APP_SUPPORT_DIR") or "").strip()
    if explicit:
        root = Path(explicit).expanduser()
    else:
        root = Path.home() / "Library" / "Application Support"
    return _ensure_private_dir(root / clean_app / "secrets")


def default_mobile_shared_vault_dir() -> Path | None:
    """Return app-private (or iOS App Group) shared vault directory on mobile platforms."""
    if is_ios():
        app_group = (os.environ.get("KEY_KEEP_IOS_APP_GROUP_DIR") or "").strip()
        if app_group:
            return _ensure_private_dir(Path(app_group).expanduser() / "key-keep")
        return default_ios_secrets_dir("key-keep-shared")
    if is_android():
        return default_android_secrets_dir("key-keep-shared")
    return None


def _entry_slug(service: str, key: str) -> str:
    safe = re.sub(r"[^A-Za-z0-9._-]", "_", f"{service.strip()}__{key.strip()}")
    digest = hashlib.sha256(f"{service}\x00{key}".encode()).hexdigest()[:12]
    return f"{safe[:80]}_{digest}"


# ---------------------------------------------------------------------------
# iOS Native Keychain (`Security.framework` + `CoreFoundation.framework` via ctypes)
# ---------------------------------------------------------------------------


class _IOSSecurityBridge:
    """Minimal ctypes binding to Apple's ``Security.framework`` & ``CoreFoundation.framework``."""

    def __init__(self) -> None:
        self._cf = ctypes.CDLL("/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation")
        self._sec = ctypes.CDLL("/System/Library/Frameworks/Security.framework/Security")

        c_vp = ctypes.c_void_p
        c_idx = ctypes.c_ssize_t

        self._cf.CFRelease.argtypes = [c_vp]
        self._cf.CFRelease.restype = None

        self._cf.CFStringCreateWithCString.argtypes = [c_vp, ctypes.c_char_p, ctypes.c_uint32]
        self._cf.CFStringCreateWithCString.restype = c_vp

        self._cf.CFStringGetLength.argtypes = [c_vp]
        self._cf.CFStringGetLength.restype = c_idx
        self._cf.CFStringGetMaximumSizeForEncoding.argtypes = [c_idx, ctypes.c_uint32]
        self._cf.CFStringGetMaximumSizeForEncoding.restype = c_idx
        self._cf.CFStringGetCString.argtypes = [c_vp, ctypes.c_char_p, c_idx, ctypes.c_uint32]
        self._cf.CFStringGetCString.restype = ctypes.c_bool

        self._cf.CFDataCreate.argtypes = [c_vp, ctypes.c_char_p, c_idx]
        self._cf.CFDataCreate.restype = c_vp
        self._cf.CFDataGetLength.argtypes = [c_vp]
        self._cf.CFDataGetLength.restype = c_idx
        self._cf.CFDataGetBytePtr.argtypes = [c_vp]
        self._cf.CFDataGetBytePtr.restype = ctypes.POINTER(ctypes.c_ubyte)

        self._cf.CFDictionaryCreateMutable.argtypes = [c_vp, c_idx, c_vp, c_vp]
        self._cf.CFDictionaryCreateMutable.restype = c_vp
        self._cf.CFDictionarySetValue.argtypes = [c_vp, c_vp, c_vp]
        self._cf.CFDictionarySetValue.restype = None
        self._cf.CFDictionaryGetValue.argtypes = [c_vp, c_vp]
        self._cf.CFDictionaryGetValue.restype = c_vp

        self._cf.CFArrayGetCount.argtypes = [c_vp]
        self._cf.CFArrayGetCount.restype = c_idx
        self._cf.CFArrayGetValueAtIndex.argtypes = [c_vp, c_idx]
        self._cf.CFArrayGetValueAtIndex.restype = c_vp

        self._sec.SecItemAdd.argtypes = [c_vp, ctypes.POINTER(c_vp)]
        self._sec.SecItemAdd.restype = ctypes.c_int32
        self._sec.SecItemCopyMatching.argtypes = [c_vp, ctypes.POINTER(c_vp)]
        self._sec.SecItemCopyMatching.restype = ctypes.c_int32
        self._sec.SecItemUpdate.argtypes = [c_vp, c_vp]
        self._sec.SecItemUpdate.restype = ctypes.c_int32
        self._sec.SecItemDelete.argtypes = [c_vp]
        self._sec.SecItemDelete.restype = ctypes.c_int32

        self.kCFTypeDictionaryKeyCallBacks = c_vp.in_dll(self._cf, "kCFTypeDictionaryKeyCallBacks")
        self.kCFTypeDictionaryValueCallBacks = c_vp.in_dll(self._cf, "kCFTypeDictionaryValueCallBacks")
        self.kCFBooleanTrue = c_vp.in_dll(self._cf, "kCFBooleanTrue").value

        self.kSecClass = self._sym("kSecClass")
        self.kSecClassGenericPassword = self._sym("kSecClassGenericPassword")
        self.kSecAttrService = self._sym("kSecAttrService")
        self.kSecAttrAccount = self._sym("kSecAttrAccount")
        self.kSecAttrAccessible = self._sym("kSecAttrAccessible")
        self.kSecAttrAccessibleAfterFirstUnlockThisDeviceOnly = self._sym(
            "kSecAttrAccessibleAfterFirstUnlockThisDeviceOnly"
        )
        self.kSecValueData = self._sym("kSecValueData")
        self.kSecReturnData = self._sym("kSecReturnData")
        self.kSecReturnAttributes = self._sym("kSecReturnAttributes")
        self.kSecMatchLimit = self._sym("kSecMatchLimit")
        self.kSecMatchLimitOne = self._sym("kSecMatchLimitOne")
        self.kSecMatchLimitAll = self._sym("kSecMatchLimitAll")

    def _sym(self, name: str) -> int:
        val = ctypes.c_void_p.in_dll(self._sec, name).value
        if not val:
            raise OSError(f"Missing Security.framework symbol {name}")
        return int(val)

    def _cf_str(self, text: str) -> int:
        return int(self._cf.CFStringCreateWithCString(None, text.encode("utf-8"), _CF_STRING_ENCODING_UTF8))

    def _cf_data(self, raw: bytes) -> int:
        return int(self._cf.CFDataCreate(None, raw, len(raw)))

    def _py_str(self, cf_str_ref: int) -> str:
        length = int(self._cf.CFStringGetLength(cf_str_ref))
        max_size = int(self._cf.CFStringGetMaximumSizeForEncoding(length, _CF_STRING_ENCODING_UTF8)) + 1
        buf = ctypes.create_string_buffer(max_size)
        if not self._cf.CFStringGetCString(cf_str_ref, buf, max_size, _CF_STRING_ENCODING_UTF8):
            return ""
        return buf.value.decode("utf-8", errors="replace")

    def _py_bytes(self, cf_data_ref: int) -> bytes:
        length = int(self._cf.CFDataGetLength(cf_data_ref))
        if length <= 0:
            return b""
        ptr = self._cf.CFDataGetBytePtr(cf_data_ref)
        return bytes(ptr[:length])

    def _new_dict(self) -> int:
        return int(
            self._cf.CFDictionaryCreateMutable(
                None,
                0,
                ctypes.byref(self.kCFTypeDictionaryKeyCallBacks),
                ctypes.byref(self.kCFTypeDictionaryValueCallBacks),
            )
        )

    def get(self, service: str, key: str) -> str | None:
        owned: list[int] = []
        result = ctypes.c_void_p()
        try:
            q = self._new_dict()
            owned.append(q)
            s_ref = self._cf_str(service)
            a_ref = self._cf_str(key)
            owned.extend([s_ref, a_ref])
            self._cf.CFDictionarySetValue(q, self.kSecClass, self.kSecClassGenericPassword)
            self._cf.CFDictionarySetValue(q, self.kSecAttrService, s_ref)
            self._cf.CFDictionarySetValue(q, self.kSecAttrAccount, a_ref)
            self._cf.CFDictionarySetValue(q, self.kSecReturnData, self.kCFBooleanTrue)
            self._cf.CFDictionarySetValue(q, self.kSecMatchLimit, self.kSecMatchLimitOne)
            status = int(self._sec.SecItemCopyMatching(q, ctypes.byref(result)))
            if status != _ERR_SEC_SUCCESS or not result.value:
                return None
            owned.append(int(result.value))
            val = self._py_bytes(int(result.value)).decode("utf-8", errors="replace")
            return val or None
        finally:
            for ref in reversed(owned):
                if ref:
                    self._cf.CFRelease(ref)

    def set(self, service: str, key: str, value: str) -> bool:
        owned: list[int] = []
        try:
            q = self._new_dict()
            s_ref = self._cf_str(service)
            a_ref = self._cf_str(key)
            d_ref = self._cf_data(value.encode("utf-8"))
            owned.extend([q, s_ref, a_ref, d_ref])
            self._cf.CFDictionarySetValue(q, self.kSecClass, self.kSecClassGenericPassword)
            self._cf.CFDictionarySetValue(q, self.kSecAttrService, s_ref)
            self._cf.CFDictionarySetValue(q, self.kSecAttrAccount, a_ref)
            self._cf.CFDictionarySetValue(
                q,
                self.kSecAttrAccessible,
                self.kSecAttrAccessibleAfterFirstUnlockThisDeviceOnly,
            )
            self._cf.CFDictionarySetValue(q, self.kSecValueData, d_ref)
            status = int(self._sec.SecItemAdd(q, None))
            if status == _ERR_SEC_SUCCESS:
                return True
            if status == _ERR_SEC_DUPLICATE_ITEM:
                match = self._new_dict()
                upd = self._new_dict()
                owned.extend([match, upd])
                self._cf.CFDictionarySetValue(match, self.kSecClass, self.kSecClassGenericPassword)
                self._cf.CFDictionarySetValue(match, self.kSecAttrService, s_ref)
                self._cf.CFDictionarySetValue(match, self.kSecAttrAccount, a_ref)
                self._cf.CFDictionarySetValue(upd, self.kSecValueData, d_ref)
                self._cf.CFDictionarySetValue(
                    upd,
                    self.kSecAttrAccessible,
                    self.kSecAttrAccessibleAfterFirstUnlockThisDeviceOnly,
                )
                return int(self._sec.SecItemUpdate(match, upd)) == _ERR_SEC_SUCCESS
            return False
        finally:
            for ref in reversed(owned):
                if ref:
                    self._cf.CFRelease(ref)

    def delete(self, service: str, key: str) -> bool:
        owned: list[int] = []
        try:
            q = self._new_dict()
            s_ref = self._cf_str(service)
            a_ref = self._cf_str(key)
            owned.extend([q, s_ref, a_ref])
            self._cf.CFDictionarySetValue(q, self.kSecClass, self.kSecClassGenericPassword)
            self._cf.CFDictionarySetValue(q, self.kSecAttrService, s_ref)
            self._cf.CFDictionarySetValue(q, self.kSecAttrAccount, a_ref)
            status = int(self._sec.SecItemDelete(q))
            return status == _ERR_SEC_SUCCESS
        finally:
            for ref in reversed(owned):
                if ref:
                    self._cf.CFRelease(ref)

    def list_keys(self, service: str) -> list[str]:
        owned: list[int] = []
        result = ctypes.c_void_p()
        try:
            q = self._new_dict()
            s_ref = self._cf_str(service)
            owned.extend([q, s_ref])
            self._cf.CFDictionarySetValue(q, self.kSecClass, self.kSecClassGenericPassword)
            self._cf.CFDictionarySetValue(q, self.kSecAttrService, s_ref)
            self._cf.CFDictionarySetValue(q, self.kSecReturnAttributes, self.kCFBooleanTrue)
            self._cf.CFDictionarySetValue(q, self.kSecMatchLimit, self.kSecMatchLimitAll)
            status = int(self._sec.SecItemCopyMatching(q, ctypes.byref(result)))
            if status != _ERR_SEC_SUCCESS or not result.value:
                return []
            arr_ref = int(result.value)
            owned.append(arr_ref)
            count = int(self._cf.CFArrayGetCount(arr_ref))
            keys: set[str] = set()
            for idx in range(count):
                item_dict = int(self._cf.CFArrayGetValueAtIndex(arr_ref, idx) or 0)
                if not item_dict:
                    continue
                acct_ref = int(self._cf.CFDictionaryGetValue(item_dict, self.kSecAttrAccount) or 0)
                if acct_ref:
                    k = self._py_str(acct_ref).strip()
                    if k:
                        keys.add(k)
            return sorted(keys)
        finally:
            for ref in reversed(owned):
                if ref:
                    self._cf.CFRelease(ref)


_IOS_BRIDGE_CACHE: _IOSSecurityBridge | Literal[False] | None = None


def _get_ios_security_bridge() -> _IOSSecurityBridge | None:
    global _IOS_BRIDGE_CACHE
    if not is_ios():
        return None
    if _IOS_BRIDGE_CACHE is False:
        return None
    if _IOS_BRIDGE_CACHE is None:
        try:
            _IOS_BRIDGE_CACHE = _IOSSecurityBridge()
        except OSError:
            _IOS_BRIDGE_CACHE = False
            return None
    return _IOS_BRIDGE_CACHE


def ios_keychain_available() -> bool:
    """Return True when iOS Keychain is reachable (host bridge or native Security.framework)."""
    if get_registered_mobile_backend("ios") is not None:
        return True
    return _get_ios_security_bridge() is not None


def ios_keychain_get(service: str, key: str) -> str | None:
    """Read a generic password from iOS Keychain."""
    custom = get_registered_mobile_backend("ios")
    if custom is not None:
        return custom.get(service, key)
    bridge = _get_ios_security_bridge()
    return bridge.get(service, key) if bridge is not None else None


def ios_keychain_set(service: str, key: str, value: str) -> bool:
    """Write or update a generic password in iOS Keychain."""
    custom = get_registered_mobile_backend("ios")
    if custom is not None:
        return bool(custom.set(service, key, value))
    bridge = _get_ios_security_bridge()
    return bridge.set(service, key, value) if bridge is not None else False


def ios_keychain_delete(service: str, key: str) -> bool:
    """Delete a generic password from iOS Keychain."""
    custom = get_registered_mobile_backend("ios")
    if custom is not None:
        return bool(custom.delete(service, key))
    bridge = _get_ios_security_bridge()
    return bridge.delete(service, key) if bridge is not None else False


def ios_keychain_list_keys(service: str) -> list[str]:
    """List key names stored in iOS Keychain for ``service`` (never reads secret data)."""
    custom = get_registered_mobile_backend("ios")
    if custom is not None:
        return sorted(str(k) for k in custom.list_keys(service) if k)
    bridge = _get_ios_security_bridge()
    return bridge.list_keys(service) if bridge is not None else []


# ---------------------------------------------------------------------------
# Android Native Keystore (`AndroidKeyStore` TEE/StrongBox + Bridge Command + Host Adapter)
# ---------------------------------------------------------------------------


def _android_bridge_cmd() -> list[str] | None:
    raw = (os.environ.get("KEY_KEEP_ANDROID_BRIDGE_CMD") or "").strip()
    if not raw:
        return None
    return shlex.split(raw)


def _call_android_bridge_cmd(payload: dict[str, Any]) -> dict[str, Any] | None:
    cmd = _android_bridge_cmd()
    if not cmd:
        return None
    try:
        proc = subprocess.run(
            cmd,
            input=json.dumps(payload, separators=(",", ":")),
            capture_output=True,
            text=True,
            timeout=10.0,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if proc.returncode != 0:
        return None
    try:
        parsed = json.loads((proc.stdout or "").strip() or "{}")
    except ValueError:
        return None
    return parsed if isinstance(parsed, dict) else None


def _android_keystore_blob_dir(service: str) -> Path:
    base = default_android_secrets_dir(service).parent
    return _ensure_private_dir(base / "no_backup" / "android_keystore_blobs")


def _load_android_jni_classes() -> dict[str, Any] | None:
    """Lazily resolve Android Keystore JNI classes (Chaquopy ``java`` or Kivy ``jnius``)."""
    if not is_android():
        return None
    try:
        java_mod = importlib.import_module("java")

        return {
            "KeyStore": java_mod.jclass("java.security.KeyStore"),
            "KeyGenerator": java_mod.jclass("javax.crypto.KeyGenerator"),
            "Cipher": java_mod.jclass("javax.crypto.Cipher"),
            "GCMParameterSpec": java_mod.jclass("javax.crypto.spec.GCMParameterSpec"),
            "KeyProperties": java_mod.jclass("android.security.keystore.KeyProperties"),
            "KeyGenParameterSpecBuilder": java_mod.jclass("android.security.keystore.KeyGenParameterSpec$Builder"),
        }
    except (ImportError, AttributeError, OSError, RuntimeError):
        java_mod = None
    try:
        jnius_mod = importlib.import_module("jnius")
        autoclass = jnius_mod.autoclass

        return {
            "KeyStore": autoclass("java.security.KeyStore"),
            "KeyGenerator": autoclass("javax.crypto.KeyGenerator"),
            "Cipher": autoclass("javax.crypto.Cipher"),
            "GCMParameterSpec": autoclass("javax.crypto.spec.GCMParameterSpec"),
            "KeyProperties": autoclass("android.security.keystore.KeyProperties"),
            "KeyGenParameterSpecBuilder": autoclass("android.security.keystore.KeyGenParameterSpec$Builder"),
        }
    except (ImportError, AttributeError, OSError, RuntimeError):
        return None


def _get_or_create_android_aes_key(jni: dict[str, Any], service: str) -> Any:
    alias = _ANDROID_KEY_ALIAS_PREFIX + re.sub(r"[^A-Za-z0-9._-]", "_", service.strip() or "key-keep")
    ks = jni["KeyStore"].getInstance("AndroidKeyStore")
    ks.load(None)
    if ks.containsAlias(alias):
        return ks.getKey(alias, None)

    kp = jni["KeyProperties"]
    purposes = int(kp.PURPOSE_ENCRYPT) | int(kp.PURPOSE_DECRYPT)
    builder = jni["KeyGenParameterSpecBuilder"](alias, purposes)
    builder.setBlockModes(kp.BLOCK_MODE_GCM)
    builder.setEncryptionPaddings(kp.ENCRYPTION_PADDING_NONE)
    builder.setKeySize(256)
    spec = builder.build()

    kgen = jni["KeyGenerator"].getInstance(kp.KEY_ALGORITHM_AES, "AndroidKeyStore")
    kgen.init(spec)
    return kgen.generateKey()


def android_keystore_available() -> bool:
    """Return True when Android hardware-backed Keystore or a native Android bridge is available."""
    if get_registered_mobile_backend("android") is not None:
        return True
    if _android_bridge_cmd() is not None:
        return True
    return _load_android_jni_classes() is not None


def android_keystore_set(service: str, key: str, value: str) -> bool:
    """Encrypt and store ``value`` via Android Keystore (TEE/StrongBox) or registered bridge."""
    custom = get_registered_mobile_backend("android")
    if custom is not None:
        return bool(custom.set(service, key, value))
    if _android_bridge_cmd() is not None:
        resp = _call_android_bridge_cmd({"op": "set", "service": service, "key": key, "value": value})
        return bool(resp and resp.get("ok"))

    jni = _load_android_jni_classes()
    if jni is None:
        return False
    try:
        secret_key = _get_or_create_android_aes_key(jni, service)
        cipher = jni["Cipher"].getInstance("AES/GCM/NoPadding")
        cipher.init(int(jni["Cipher"].ENCRYPT_MODE), secret_key)
        iv = bytes(cipher.getIV())
        aad = f"{service}\x00{key}".encode()
        cipher.updateAAD(aad)
        ct = bytes(cipher.doFinal(value.encode("utf-8")))

        blob_dir = _android_keystore_blob_dir(service)
        slug = _entry_slug(service, key)
        out_path = blob_dir / f"{slug}.ks.json"
        tmp_path = blob_dir / f"{slug}.ks.tmp"
        doc = {
            "v": 1,
            "alg": "AndroidKeyStore-AES-256-GCM",
            "service": service,
            "key": key,
            "iv_b64": base64.b64encode(iv).decode("ascii"),
            "ct_b64": base64.b64encode(ct).decode("ascii"),
        }
        tmp_path.write_text(json.dumps(doc, separators=(",", ":")), encoding="utf-8")
        try:
            os.chmod(tmp_path, 0o600)
        except OSError:
            pass
        os.replace(tmp_path, out_path)
        return True
    except (OSError, RuntimeError, ValueError, TypeError, AttributeError):
        return False


def android_keystore_get(service: str, key: str) -> str | None:
    """Decrypt ``key`` via Android Keystore (TEE/StrongBox) or registered bridge."""
    custom = get_registered_mobile_backend("android")
    if custom is not None:
        return custom.get(service, key)
    if _android_bridge_cmd() is not None:
        resp = _call_android_bridge_cmd({"op": "get", "service": service, "key": key})
        if resp and resp.get("ok") and isinstance(resp.get("value"), str) and resp["value"]:
            return resp["value"]
        return None

    jni = _load_android_jni_classes()
    if jni is None:
        return None
    blob_path = _android_keystore_blob_dir(service) / f"{_entry_slug(service, key)}.ks.json"
    if not blob_path.is_file():
        return None
    try:
        doc = json.loads(blob_path.read_text(encoding="utf-8"))
        iv = base64.b64decode(doc["iv_b64"])
        ct = base64.b64decode(doc["ct_b64"])
        if len(iv) != _ANDROID_GCM_IV_BYTES:
            return None
        secret_key = _get_or_create_android_aes_key(jni, service)
        cipher = jni["Cipher"].getInstance("AES/GCM/NoPadding")
        spec = jni["GCMParameterSpec"](_ANDROID_GCM_TAG_BITS, iv)
        cipher.init(int(jni["Cipher"].DECRYPT_MODE), secret_key, spec)
        cipher.updateAAD(f"{service}\x00{key}".encode())
        pt = bytes(cipher.doFinal(ct)).decode("utf-8")
        return pt or None
    except (OSError, RuntimeError, ValueError, KeyError, TypeError, AttributeError):
        return None


def android_keystore_delete(service: str, key: str) -> bool:
    """Delete an encrypted Android Keystore entry."""
    custom = get_registered_mobile_backend("android")
    if custom is not None:
        return bool(custom.delete(service, key))
    if _android_bridge_cmd() is not None:
        resp = _call_android_bridge_cmd({"op": "delete", "service": service, "key": key})
        return bool(resp and resp.get("ok"))

    if not is_android():
        return False
    blob_path = _android_keystore_blob_dir(service) / f"{_entry_slug(service, key)}.ks.json"
    if blob_path.is_file():
        blob_path.unlink(missing_ok=True)
        return True
    return False


def android_keystore_list_keys(service: str) -> list[str]:
    """List key names stored in Android Keystore for ``service`` (never decrypts values)."""
    custom = get_registered_mobile_backend("android")
    if custom is not None:
        return sorted(str(k) for k in custom.list_keys(service) if k)
    if _android_bridge_cmd() is not None:
        resp = _call_android_bridge_cmd({"op": "list", "service": service})
        if resp and resp.get("ok") and isinstance(resp.get("keys"), list):
            return sorted(str(k) for k in resp["keys"] if k)
        return []

    if not is_android():
        return []
    blob_dir = _android_keystore_blob_dir(service)
    if not blob_dir.is_dir():
        return []
    keys: set[str] = set()
    for p in blob_dir.glob("*.ks.json"):
        try:
            doc = json.loads(p.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            doc = None
        if isinstance(doc, dict) and doc.get("service") == service and isinstance(doc.get("key"), str) and doc["key"]:
            keys.add(doc["key"])
    return sorted(keys)


__all__ = [
    "MobileKeystoreBackend",
    "android_keystore_available",
    "android_keystore_delete",
    "android_keystore_get",
    "android_keystore_list_keys",
    "android_keystore_set",
    "default_android_secrets_dir",
    "default_ios_secrets_dir",
    "default_mobile_shared_vault_dir",
    "detect_platform_family",
    "get_registered_mobile_backend",
    "ios_keychain_available",
    "ios_keychain_delete",
    "ios_keychain_get",
    "ios_keychain_list_keys",
    "ios_keychain_set",
    "is_android",
    "is_ios",
    "register_mobile_backend",
]
