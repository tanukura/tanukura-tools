"""Windows NTFS link primitives, inspection, attributes, Developer Mode, and env vars."""

from __future__ import annotations

import ctypes
import os
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

IS_WINDOWS = sys.platform == "win32"

FILE_ATTRIBUTE_READONLY = 0x1
INVALID_FILE_ATTRIBUTES = 0xFFFFFFFF

if IS_WINDOWS:
    import _winapi
    import winreg


class PrivilegeError(PermissionError):
    """Raised when Windows symlink creation requires Developer Mode or elevation."""


@dataclass
class PathInspection:
    path: str
    exists: bool
    is_broken_link: bool = False
    kind: str = "missing"  # missing | file | dir | hardlink | symlink | dir_symlink | junction | broken_link
    link_target: str | None = None
    matches_source: bool = False
    file_index: str | None = None
    nlink: int = 0
    is_readonly: bool = False
    size_bytes: int = 0


def normalize_win_path(p: str | Path) -> str:
    s = str(p)
    if s.startswith("\\\\?\\"):
        s = s[4:]
    return os.path.normpath(os.path.abspath(s))


def get_drive(path: str | Path) -> str:
    drive, _ = os.path.splitdrive(os.path.abspath(str(path)))
    return drive.upper()


def is_same_drive(path_a: str | Path, path_b: str | Path) -> bool:
    da = get_drive(path_a)
    db = get_drive(path_b)
    return bool(da) and da == db


def get_volume_filesystem(path: str | Path) -> str:
    if not IS_WINDOWS:
        return "POSIX"
    drive = get_drive(path)
    if not drive:
        return "UNKNOWN"
    root = f"{drive}\\"
    fs_name_buf = ctypes.create_unicode_buffer(261)
    vol_name_buf = ctypes.create_unicode_buffer(261)
    res = ctypes.windll.kernel32.GetVolumeInformationW(
        ctypes.c_wchar_p(root),
        vol_name_buf,
        261,
        None,
        None,
        None,
        fs_name_buf,
        261,
    )
    if res == 0:
        return "UNKNOWN"
    return fs_name_buf.value or "UNKNOWN"


def is_developer_mode_enabled() -> bool:
    if not IS_WINDOWS:
        return True
    try:
        with winreg.OpenKey(
            winreg.HKEY_LOCAL_MACHINE,
            r"SOFTWARE\Microsoft\Windows\CurrentVersion\AppModelUnlock",
        ) as key:
            val, _ = winreg.QueryValueEx(key, "AllowDevelopmentWithoutDevLicense")
            return bool(val == 1)
    except OSError:
        return False


def is_admin() -> bool:
    if not IS_WINDOWS:
        return os.geteuid() == 0  # type: ignore[attr-defined]
    try:
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:
        return False


def can_create_symlinks() -> bool:
    return is_developer_mode_enabled() or is_admin()


def get_file_index(path: str | Path) -> str | None:
    try:
        st = os.stat(str(path), follow_symlinks=True)
        return f"{st.st_dev}:{st.st_ino}"
    except OSError:
        return None


def is_readonly(path: str | Path) -> bool:
    p = str(path)
    if not IS_WINDOWS:
        try:
            return not os.access(p, os.W_OK)
        except OSError:
            return False
    attrs = ctypes.windll.kernel32.GetFileAttributesW(ctypes.c_wchar_p(p))
    if attrs == INVALID_FILE_ATTRIBUTES:
        return False
    return bool(attrs & FILE_ATTRIBUTE_READONLY)


def set_readonly(path: str | Path, readonly: bool) -> bool:
    p = str(path)
    if not os.path.exists(p):
        return False
    if not IS_WINDOWS:
        mode = os.stat(p).st_mode
        new_mode = mode & ~0o222 if readonly else mode | 0o200
        os.chmod(p, new_mode)
        return True
    attrs = ctypes.windll.kernel32.GetFileAttributesW(ctypes.c_wchar_p(p))
    if attrs == INVALID_FILE_ATTRIBUTES:
        return False
    new_attrs = (attrs | FILE_ATTRIBUTE_READONLY) if readonly else (attrs & ~FILE_ATTRIBUTE_READONLY)
    if new_attrs == attrs:
        return True
    return bool(ctypes.windll.kernel32.SetFileAttributesW(ctypes.c_wchar_p(p), new_attrs))


def is_junction(path: str | Path) -> bool:
    p = str(path)
    if hasattr(os.path, "isjunction"):
        return os.path.isjunction(p)
    return False


def read_link_target(path: str | Path) -> str | None:
    try:
        raw = os.readlink(str(path))
        if raw.startswith("\\\\?\\"):
            raw = raw[4:]
        if not os.path.isabs(raw):
            raw = os.path.normpath(os.path.join(os.path.dirname(str(path)), raw))
        return os.path.normpath(raw)
    except OSError:
        return None


def inspect_path(target: str | Path, expected_source: str | Path | None = None) -> PathInspection:
    t_str = str(target)
    t_norm = normalize_win_path(t_str)
    src_norm = normalize_win_path(expected_source) if expected_source else None

    is_junc = is_junction(t_str)
    is_sym = os.path.islink(t_str)

    if is_junc or is_sym:
        link_target = read_link_target(t_str)
        exists_target = os.path.exists(t_str)
        if not exists_target:
            return PathInspection(
                path=t_norm,
                exists=True,
                is_broken_link=True,
                kind="broken_link",
                link_target=link_target,
                matches_source=False,
            )
        if is_junc:
            kind = "junction"
        elif os.path.isdir(t_str):
            kind = "dir_symlink"
        else:
            kind = "symlink"

        matches = False
        if src_norm and link_target:
            matches = os.path.normcase(normalize_win_path(link_target)) == os.path.normcase(src_norm)
        elif src_norm:
            try:
                matches = os.path.samefile(t_str, src_norm)
            except OSError:
                matches = False

        st = os.stat(t_str, follow_symlinks=True)
        return PathInspection(
            path=t_norm,
            exists=True,
            is_broken_link=False,
            kind=kind,
            link_target=link_target,
            matches_source=matches,
            file_index=f"{st.st_dev}:{st.st_ino}",
            nlink=st.st_nlink,
            is_readonly=is_readonly(t_str),
            size_bytes=st.st_size if os.path.isfile(t_str) else 0,
        )

    if not os.path.lexists(t_str):
        return PathInspection(path=t_norm, exists=False, kind="missing")

    try:
        st = os.stat(t_str, follow_symlinks=False)
    except OSError:
        return PathInspection(path=t_norm, exists=False, kind="missing")

    if os.path.isdir(t_str):
        return PathInspection(
            path=t_norm,
            exists=True,
            kind="dir",
            file_index=f"{st.st_dev}:{st.st_ino}",
            nlink=st.st_nlink,
            is_readonly=is_readonly(t_str),
        )

    matches = False
    kind = "file"
    if src_norm and os.path.exists(src_norm):
        try:
            if os.path.samefile(t_str, src_norm):
                if os.path.normcase(t_norm) != os.path.normcase(src_norm):
                    kind = "hardlink"
                matches = True
        except OSError:
            pass
    elif st.st_nlink >= 2:
        kind = "hardlink"

    return PathInspection(
        path=t_norm,
        exists=True,
        kind=kind,
        matches_source=matches,
        file_index=f"{st.st_dev}:{st.st_ino}",
        nlink=st.st_nlink,
        is_readonly=is_readonly(t_str),
        size_bytes=st.st_size,
    )


def create_hardlink(source: str | Path, target: str | Path) -> None:
    src = normalize_win_path(source)
    dst = normalize_win_path(target)
    if not os.path.isfile(src):
        raise FileNotFoundError(f"Hard link source must be an existing file: {src}")
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    os.link(src, dst)


def create_symlink(source: str | Path, target: str | Path, is_dir: bool | None = None) -> None:
    src = normalize_win_path(source)
    dst = normalize_win_path(target)
    if is_dir is None:
        is_dir = os.path.isdir(src)
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    try:
        os.symlink(src, dst, target_is_directory=is_dir)
    except OSError as exc:
        if getattr(exc, "winerror", None) == 1314:
            raise PrivilegeError(
                "Windows requires Developer Mode (System -> For developers) or Administrator "
                "privileges to create Symbolic Links across drives."
            ) from exc
        raise


def create_junction(source: str | Path, target: str | Path) -> None:
    src = normalize_win_path(source)
    dst = normalize_win_path(target)
    if not os.path.isdir(src):
        raise FileNotFoundError(f"Junction source must be an existing directory: {src}")
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    if IS_WINDOWS:
        # _winapi.CreateJunction(src_path, dst_path) creates a junction at dst_path pointing to src_path
        _winapi.CreateJunction(src, dst)
    else:
        os.symlink(src, dst, target_is_directory=True)


def remove_link_safely(target: str | Path, preserve_source_readonly: str | Path | None = None) -> None:
    """Remove a hardlink, symlink, or junction without ever deleting target directory contents."""
    dst = normalize_win_path(target)
    if not os.path.lexists(dst):
        return

    # Junction or directory symlink: os.rmdir removes only the reparse point!
    if is_junction(dst) or (os.path.islink(dst) and os.path.isdir(dst)):
        os.rmdir(dst)
        return

    if os.path.islink(dst):
        os.unlink(dst)
        return

    # Regular file or hardlink. On NTFS, ReadOnly lives on the shared MFT record,
    # so temporarily clear it to unlink, then restore it on the vault master.
    was_ro = is_readonly(dst)
    if was_ro:
        set_readonly(dst, False)
    try:
        os.unlink(dst)
    finally:
        if was_ro and preserve_source_readonly and os.path.exists(str(preserve_source_readonly)):
            set_readonly(preserve_source_readonly, True)


def get_user_env_var(name: str) -> str | None:
    if not IS_WINDOWS:
        return os.environ.get(name)
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Environment") as key:
            val, _ = winreg.QueryValueEx(key, name)
            return str(val)
    except OSError:
        return os.environ.get(name)


def set_user_env_var(name: str, value: str) -> None:
    os.environ[name] = value
    if not IS_WINDOWS:
        return
    with winreg.OpenKey(
        winreg.HKEY_CURRENT_USER,
        r"Environment",
        0,
        winreg.KEY_SET_VALUE,
    ) as key:
        winreg.SetValueEx(key, name, 0, winreg.REG_SZ, value)
    # Broadcast WM_SETTINGCHANGE so Windows Explorer and new shells pick it up immediately
    HWND_BROADCAST = 0xFFFF
    WM_SETTINGCHANGE = 0x001A
    SMTO_ABORTIFHUNG = 0x0002
    ctypes.windll.user32.SendMessageTimeoutW(
        HWND_BROADCAST,
        WM_SETTINGCHANGE,
        0,
        ctypes.c_wchar_p("Environment"),
        SMTO_ABORTIFHUNG,
        2000,
        None,
    )


def delete_user_env_var(name: str) -> None:
    os.environ.pop(name, None)
    if not IS_WINDOWS:
        return
    try:
        with winreg.OpenKey(
            winreg.HKEY_CURRENT_USER,
            r"Environment",
            0,
            winreg.KEY_SET_VALUE,
        ) as key:
            winreg.DeleteValue(key, name)
    except FileNotFoundError:
        return
    HWND_BROADCAST = 0xFFFF
    WM_SETTINGCHANGE = 0x001A
    SMTO_ABORTIFHUNG = 0x0002
    ctypes.windll.user32.SendMessageTimeoutW(
        HWND_BROADCAST,
        WM_SETTINGCHANGE,
        0,
        ctypes.c_wchar_p("Environment"),
        SMTO_ABORTIFHUNG,
        2000,
        None,
    )


def open_in_explorer(path: str | Path) -> None:
    if not IS_WINDOWS:
        return
    p = normalize_win_path(path)
    if os.path.isfile(p):
        subprocess.Popen(["explorer.exe", f"/select,{p}"])
    elif os.path.isdir(p):
        subprocess.Popen(["explorer.exe", p])
    elif os.path.isdir(os.path.dirname(p)):
        subprocess.Popen(["explorer.exe", os.path.dirname(p)])


def open_windows_dev_settings() -> None:
    if IS_WINDOWS:
        os.startfile("ms-settings:developers")  # type: ignore[attr-defined]
