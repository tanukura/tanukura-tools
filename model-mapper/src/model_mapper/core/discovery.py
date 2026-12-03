"""Computer-wide model discovery, review flagging, drive-space projection, and centralization."""

from __future__ import annotations

import ctypes
import hashlib
import os
import shutil
import string
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field

from model_mapper.config.models import (
    DEFAULT_VAULT_CATEGORIES,
    MODEL_EXTENSIONS,
    ExplicitMapping,
    LinkStrategy,
    ManagedEntry,
    ManagedState,
    Manifest,
)
from model_mapper.config.store import normalize_key, save_manifest, save_state
from model_mapper.core.classifier import classify_model
from model_mapper.core.ingest import IngestItemRequest, execute_ingest
from model_mapper.core.logging_bus import get_logger
from model_mapper.core.ntfs import (
    IS_WINDOWS,
    create_junction,
    get_drive,
    get_volume_filesystem,
    inspect_path,
    is_same_drive,
    normalize_win_path,
    set_readonly,
)
from model_mapper.core.vault import _is_hf_bundle_dir, scan_vault_grouped

SKIP_DIR_NAMES = {
    "windows",
    "program files",
    "program files (x86)",
    "programdata",
    "$recycle.bin",
    "system volume information",
    "recovery",
    "perflogs",
    "msocache",
    "intel",
    "amd",
    "nvidia",
    "node_modules",
    ".git",
    ".svn",
    ".hg",
    ".venv",
    "venv",
    "__pycache__",
    "site-packages",
    "winsxs",
    "temp",
    "tmp",
    "cache2",
    "code cache",
    "gpucache",
    "crashdumps",
    "steamapps",
    "epic games",
    "xboxgames",
    "windowsapps",
}

SKIP_APPDATA_SUBS = {
    "microsoft",
    "google",
    "mozilla",
    "discord",
    "slack",
    "spotify",
    "nvidia corporation",
    "packages",
    "temp",
    "squirreltemp",
    "code",
    "npm-cache",
    "pip",
    "uv",
    "cargo",
    "rustup",
    "bun",
    "tanukura",
}

SMART_SCAN_TOP_NAMES = {
    "models",
    "ai",
    "llm",
    "llms",
    "comfyui",
    "apps",
    "forge",
    "webui",
    "stable-diffusion-webui",
    "stable-diffusion-webui-forge",
    "swarmui",
    "stabilitymatrix",
    "ollama",
    "lmstudio",
    "llama.cpp",
    "koboldcpp",
    "huggingface",
    "diffusion",
    "checkpoints",
    "gguf",
}


class DriveInfo(BaseModel):
    drive: str
    root: str
    label: str = ""
    filesystem: str = "NTFS"
    total_bytes: int
    used_bytes: int
    free_bytes: int
    used_pct: float
    is_vault_drive: bool = False


class DiscoveredModel(BaseModel):
    id: str
    path: str
    name: str
    drive: str
    is_bundle: bool = False
    model_format: str = "safetensors"
    shard_count: int = 1
    size_bytes: int = 0
    family: str = "Other"
    variant: str = ""
    param_size: str = ""
    quant: str = ""
    quant_source: str = ""
    architecture: str = ""
    task: str = "text-generation"
    task_label: str = "Text Generation"
    task_domain: str = "Natural Language Processing"
    libraries: list[str] = Field(default_factory=list)
    model_tree: str = "Base"
    license: str = ""
    languages: list[str] = Field(default_factory=list)
    misc_tags: list[str] = Field(default_factory=list)
    compatible_apps: list[str] = Field(default_factory=list)
    suggested_category: str = "llm_safetensors"
    suggested_vault_rel: str = ""
    review_status: str = "new"  # new | duplicate_vault | duplicate_scan | already_linked
    duplicate_of: str | None = None
    fingerprint: str = ""
    source_hint: str = ""
    detected_app_name: str = ""
    detected_app_adapter: str = ""
    detected_app_root: str = ""
    selected_action: str = "pull_and_link"  # pull_and_link | move_only | skip


class DiscoveredApp(BaseModel):
    adapter: str
    name: str
    root_path: str
    drive: str
    reason: str = ""
    model_count: int = 0
    total_bytes: int = 0
    already_configured: bool = False


class DriveOriginSummary(BaseModel):
    drive: str
    model_count: int
    duplicate_count: int
    total_bytes: int
    unique_bytes: int
    duplicate_bytes: int


class DriveSpaceProjection(BaseModel):
    drive: str
    label: str = ""
    is_vault_drive: bool = False
    total_bytes: int
    used_before: int
    free_before: int
    used_after: int
    free_after: int
    delta_bytes: int
    freed_bytes: int
    incoming_bytes: int
    used_before_pct: float
    used_after_pct: float
    will_overflow: bool = False


class DiscoveryReport(BaseModel):
    vault_root: str
    vault_drive: str
    scanned_paths: list[str] = Field(default_factory=list)
    drives: list[DriveInfo] = Field(default_factory=list)
    items: list[DiscoveredModel] = Field(default_factory=list)
    discovered_apps: list[DiscoveredApp] = Field(default_factory=list)
    origins: list[DriveOriginSummary] = Field(default_factory=list)
    projections: list[DriveSpaceProjection] = Field(default_factory=list)
    summary: dict[str, Any] = Field(default_factory=dict)
    categories: list[str] = Field(default_factory=list)


class CentralizeItemRequest(BaseModel):
    path: str
    is_bundle: bool = False
    vault_category: str = "llm_safetensors"
    target_rel_path: str = ""
    action: str = "pull_and_link"  # pull_and_link | move_only | skip
    duplicate_of: str | None = None


class CentralizeItemResult(BaseModel):
    source_path: str
    vault_path: str
    is_bundle: bool = False
    deduplicated: bool = False
    linked_back: bool = False
    link_kind: str = ""
    freed_bytes: int = 0
    success: bool = True
    message: str = ""


def _get_volume_label(root: str) -> str:
    if not IS_WINDOWS:
        return ""
    vol_buf = ctypes.create_unicode_buffer(261)
    res = ctypes.windll.kernel32.GetVolumeInformationW(
        ctypes.c_wchar_p(root),
        vol_buf,
        261,
        None,
        None,
        None,
        None,
        0,
    )
    return vol_buf.value if res else ""


def list_system_drives(vault_root: str | None = None) -> list[DriveInfo]:
    vault_drive = get_drive(vault_root) if vault_root else ""
    drives: list[DriveInfo] = []

    if IS_WINDOWS:
        DRIVE_FIXED = 3
        for letter in string.ascii_uppercase:
            root = f"{letter}:\\"
            if not os.path.exists(root):
                continue
            dtype = ctypes.windll.kernel32.GetDriveTypeW(ctypes.c_wchar_p(root))
            if dtype != DRIVE_FIXED:
                continue
            try:
                usage = shutil.disk_usage(root)
            except OSError:
                continue
            drive_code = f"{letter}:"
            used_pct = round((usage.used / usage.total) * 100.0, 1) if usage.total else 0.0
            drives.append(
                DriveInfo(
                    drive=drive_code,
                    root=root,
                    label=_get_volume_label(root),
                    filesystem=get_volume_filesystem(root),
                    total_bytes=usage.total,
                    used_bytes=usage.used,
                    free_bytes=usage.free,
                    used_pct=used_pct,
                    is_vault_drive=(drive_code.upper() == vault_drive.upper()),
                )
            )
    else:
        usage = shutil.disk_usage("/")
        drives.append(
            DriveInfo(
                drive="/",
                root="/",
                label="Root",
                filesystem="POSIX",
                total_bytes=usage.total,
                used_bytes=usage.used,
                free_bytes=usage.free,
                used_pct=round((usage.used / usage.total) * 100.0, 1) if usage.total else 0.0,
                is_vault_drive=True,
            )
        )

    return drives


def _file_fingerprint(path: Path, chunk: int = 512 * 1024) -> str:
    size = path.stat().st_size
    h = hashlib.sha256()
    h.update(f"file:{size}:".encode())
    with path.open("rb") as f:
        h.update(f.read(chunk))
        if size > chunk:
            f.seek(max(0, size - chunk))
            h.update(f.read(chunk))
    return h.hexdigest()


def _bundle_fingerprint(dir_path: Path) -> str:
    """Fast deterministic fingerprint for a sharded HF model directory."""
    weight_files: list[tuple[str, int, Path]] = []
    for dp, _, fns in os.walk(dir_path):
        for fn in fns:
            ext = os.path.splitext(fn)[1].lower()
            if ext in MODEL_EXTENSIONS:
                fp = Path(dp) / fn
                try:
                    weight_files.append((fn.lower(), fp.stat().st_size, fp))
                except OSError:
                    pass
    weight_files.sort(key=lambda t: (t[0], t[1]))
    h = hashlib.sha256()
    h.update(f"bundle:{len(weight_files)}:".encode())
    for name, sz, _ in weight_files:
        h.update(f"{name}={sz};".encode())
    # Sample first & last 256KB of first weight file to confirm actual weights match
    if weight_files:
        p0 = weight_files[0][2]
        sz0 = weight_files[0][1]
        chunk = 256 * 1024
        try:
            with p0.open("rb") as f:
                h.update(f.read(chunk))
                if sz0 > chunk:
                    f.seek(max(0, sz0 - chunk))
                    h.update(f.read(chunk))
        except OSError:
            pass
    return h.hexdigest()


def _collect_smart_scan_roots(manifest: Manifest) -> list[Path]:
    """Identify high-signal AI/LLM model directories across all fixed drives."""
    candidates: list[Path] = []
    home = Path.home()

    # Standard user AI directories
    for p in (
        home / ".lmstudio" / "models",
        home / ".cache" / "lm-studio" / "models",
        home / ".ollama" / "models",
        home / ".cache" / "huggingface",
        home / "Documents",
        home / "Downloads",
        home / "ComfyUI",
        home / "SwarmUI",
        home / "Models",
        home / "AI",
        home / "LLMs",
    ):
        if p.is_dir():
            candidates.append(p)

    # Configured apps
    for app in manifest.apps:
        if app.root_path and os.path.isdir(app.root_path):
            candidates.append(Path(app.root_path))

    # Top-level AI/Models directories on every fixed drive
    for drv in list_system_drives(manifest.vault.root):
        root_p = Path(drv.root)
        try:
            for entry in os.scandir(root_p):
                if not entry.is_dir(follow_symlinks=False):
                    continue
                low = entry.name.lower()
                if low in SMART_SCAN_TOP_NAMES or any(tok in low for tok in ("model", "comfy", "llama", "ollama", "diffusion", "llm", "ai")):
                    if low not in SKIP_DIR_NAMES:
                        candidates.append(Path(entry.path))
        except OSError:
            continue

    # Deduplicate overlapping paths (if parent is already in list, drop child)
    vault_norm = os.path.normcase(normalize_win_path(manifest.vault.root))
    unique: list[Path] = []
    for p in sorted(candidates, key=lambda x: len(str(x))):
        norm = os.path.normcase(normalize_win_path(p))
        if norm == vault_norm or norm.startswith(vault_norm + os.sep):
            continue
        if any(norm == os.path.normcase(normalize_win_path(u)) or norm.startswith(os.path.normcase(normalize_win_path(u)) + os.sep) for u in unique):
            continue
        unique.append(p)
    return unique


def _should_skip_dir(full_path: str, name: str) -> bool:
    low = name.lower()
    if low in SKIP_DIR_NAMES:
        return True
    norm_low = full_path.replace("\\", "/").strip("/").lower()
    if "/appdata/" in norm_low:
        parts = norm_low.split("/appdata/", 1)[1].split("/")
        # Only skip directly at AppData/<Local|Roaming|LocalLow>/<skipped_vendor>
        if len(parts) == 2 and parts[1] in SKIP_APPDATA_SUBS:
            return True
    return False


def _detect_app_signature(dir_path: Path, filenames: list[str], dirnames: list[str]) -> tuple[str, str, str] | None:
    """Identify real AI/LLM app installations encountered during discovery scan."""
    fl = {f.lower() for f in filenames}
    dl = {d.lower() for d in dirnames}
    name_low = dir_path.name.lower()
    path_low = str(dir_path).replace("\\", "/").lower()

    # ComfyUI
    if (
        ("main.py" in fl and ("comfy" in dl or "extra_model_paths.yaml.example" in fl or "extra_model_paths.yaml" in fl))
        or ("extra_model_paths.yaml.example" in fl and "models" in dl)
    ):
        return ("comfyui", "ComfyUI", "Detected ComfyUI installation (main.py / extra_model_paths)")

    # SD WebUI (Forge / A1111 / SwarmUI)
    if "webui.py" in fl and "models" in dl:
        if "forge" in name_low or "modules_forge" in dl:
            return ("sd_webui", "SD WebUI Forge", "Detected Stable Diffusion WebUI Forge (webui.py + modules_forge)")
        return ("sd_webui", "SD WebUI (A1111)", "Detected Stable Diffusion WebUI (webui.py + models/)")
    if "swarmui" in name_low and "models" in dl:
        return ("sd_webui", "SwarmUI", "Detected SwarmUI installation")

    # Ollama models store
    if "manifests" in dl and "blobs" in dl:
        return ("ollama", "Ollama", "Detected Ollama models directory (manifests/ + blobs/)")

    # LM Studio models directory
    if path_low.endswith("/.lmstudio/models") or path_low.endswith("/lm-studio/models"):
        return ("lmstudio", "LM Studio", "Detected LM Studio models directory")

    # llama.cpp / koboldcpp
    if "koboldcpp.exe" in fl:
        return ("koboldcpp", "KoboldCpp", "Detected KoboldCpp executable")
    if any(exe in fl for exe in ("llama-server.exe", "llama-cli.exe")):
        return ("llamacpp", "llama.cpp", "Detected llama.cpp runner executable")

    # oobabooga text-generation-webui
    if "server.py" in fl and ("user_data" in dl or "modules" in dl) and ("text-generation-webui" in name_low or "oobabooga" in name_low):
        return ("oobabooga", "oobabooga WebUI", "Detected text-generation-webui installation")

    # Fooocus
    if "entry_with_update.py" in fl and "models" in dl:
        return ("fooocus", "Fooocus", "Detected Fooocus installation")

    # InvokeAI
    if "invokeai.yaml" in fl and "models" in dl:
        return ("invokeai", "InvokeAI", "Detected InvokeAI installation")

    # TabbyAPI
    if "start.bat" in fl and "models" in dl and "tabby" in name_low:
        return ("tabbyapi", "TabbyAPI", "Detected TabbyAPI installation")

    # Jan
    if path_low.endswith("/jan/models") or path_low.endswith("/jan/data/models"):
        return ("jan", "Jan", "Detected Jan models directory")

    # GPT4All
    if path_low.endswith("/nomic.ai/gpt4all"):
        return ("gpt4all", "GPT4All", "Detected GPT4All models directory")

    # HuggingFace hub cache
    if name_low == "hub" and any(d.startswith("models--") for d in dl):
        return ("huggingface", "HuggingFace Cache", "Detected HuggingFace hub cache (models--*)")

    return None


def _dir_size(path: Path) -> tuple[int, int]:
    total = 0
    weight_count = 0
    for dp, _, fns in os.walk(path):
        for fn in fns:
            fp = os.path.join(dp, fn)
            try:
                total += os.path.getsize(fp)
            except OSError:
                pass
            if os.path.splitext(fn)[1].lower() in MODEL_EXTENSIONS:
                weight_count += 1
    return total, weight_count


def compute_discovery_analytics(
    items: list[DiscoveredModel],
    manifest: Manifest,
    drives: list[DriveInfo] | None = None,
) -> tuple[list[DriveOriginSummary], list[DriveSpaceProjection], dict[str, Any]]:
    vault_drive = get_drive(manifest.vault.root)
    all_drives = drives if drives is not None else list_system_drives(manifest.vault.root)

    # 1. Source Drive Origin breakdown (all discovered items except already_linked)
    origin_map: dict[str, DriveOriginSummary] = {}
    for item in items:
        if item.review_status == "already_linked":
            continue
        d = item.drive or "UNKNOWN"
        cur = origin_map.get(d)
        if not cur:
            cur = DriveOriginSummary(
                drive=d,
                model_count=0,
                duplicate_count=0,
                total_bytes=0,
                unique_bytes=0,
                duplicate_bytes=0,
            )
            origin_map[d] = cur
        cur.model_count += 1
        cur.total_bytes += item.size_bytes
        if item.review_status in ("duplicate_vault", "duplicate_scan"):
            cur.duplicate_count += 1
            cur.duplicate_bytes += item.size_bytes
        else:
            cur.unique_bytes += item.size_bytes

    origins = sorted(origin_map.values(), key=lambda o: (-o.total_bytes, o.drive))

    # 2. Drive Space Projection ("Before vs After" if approved items are pulled into Vault)
    freed_by_drive: dict[str, int] = {}
    incoming_to_vault = 0
    seen_approved_fps: set[str] = set()
    dup_reclaimable = 0
    approved_count = 0

    for item in items:
        if item.selected_action == "skip" or item.review_status == "already_linked":
            continue
        approved_count += 1
        is_dup_vault = item.review_status == "duplicate_vault"
        is_dup_among_approved = bool(item.fingerprint) and item.fingerprint in seen_approved_fps

        if is_dup_vault or is_dup_among_approved:
            # Pulling/deduplicating this item deletes redundant copy and replaces with link -> 0 added to vault, full size freed on source drive!
            freed_by_drive[item.drive] = freed_by_drive.get(item.drive, 0) + item.size_bytes
            dup_reclaimable += item.size_bytes
        else:
            if item.fingerprint:
                seen_approved_fps.add(item.fingerprint)
            if item.drive.upper() != vault_drive.upper():
                # Moving from another drive onto vault drive
                freed_by_drive[item.drive] = freed_by_drive.get(item.drive, 0) + item.size_bytes
                incoming_to_vault += item.size_bytes
            # Same-drive unique move is 0 net disk delta (rename/hardlink on same NTFS volume)

    # Build projection for every drive that is either the vault drive OR has discovered models
    relevant_drives = {vault_drive.upper()} | {o.drive.upper() for o in origins}
    projections: list[DriveSpaceProjection] = []
    for drv in all_drives:
        if drv.drive.upper() not in relevant_drives:
            continue
        freed = freed_by_drive.get(drv.drive, 0)
        incoming = incoming_to_vault if drv.drive.upper() == vault_drive.upper() else 0
        delta = incoming - freed
        used_after = max(0, drv.used_bytes + delta)
        free_after = max(0, drv.total_bytes - used_after)
        will_overflow = (drv.used_bytes + delta) > drv.total_bytes
        used_after_pct = round((used_after / drv.total_bytes) * 100.0, 1) if drv.total_bytes else 0.0
        projections.append(
            DriveSpaceProjection(
                drive=drv.drive,
                label=drv.label,
                is_vault_drive=(drv.drive.upper() == vault_drive.upper()),
                total_bytes=drv.total_bytes,
                used_before=drv.used_bytes,
                free_before=drv.free_bytes,
                used_after=used_after,
                free_after=free_after,
                delta_bytes=delta,
                freed_bytes=freed,
                incoming_bytes=incoming,
                used_before_pct=drv.used_pct,
                used_after_pct=min(100.0, used_after_pct),
                will_overflow=will_overflow,
            )
        )

    projections.sort(key=lambda p: (not p.is_vault_drive, p.drive))

    total_freed_other = sum(
        v for k, v in freed_by_drive.items() if k.upper() != vault_drive.upper()
    )
    summary = {
        "total_discovered": len([i for i in items if i.review_status != "already_linked"]),
        "new_count": len([i for i in items if i.review_status == "new"]),
        "duplicate_count": len([i for i in items if i.review_status in ("duplicate_vault", "duplicate_scan")]),
        "already_linked_count": len([i for i in items if i.review_status == "already_linked"]),
        "approved_count": approved_count,
        "total_discovered_bytes": sum(i.size_bytes for i in items if i.review_status != "already_linked"),
        "duplicate_reclaimable_bytes": dup_reclaimable,
        "net_vault_addition_bytes": incoming_to_vault - freed_by_drive.get(vault_drive, 0),
        "total_freed_other_drives_bytes": total_freed_other,
        "vault_overflow": any(p.will_overflow for p in projections),
    }
    return origins, projections, summary


def scan_computer_for_models(
    manifest: Manifest,
    mode: str = "smart",  # smart | drives | custom
    drives: list[str] | None = None,
    custom_dirs: list[str] | None = None,
    min_size_mb: float = 10.0,
) -> DiscoveryReport:
    """Scan drives or folders across the computer for models, flagging duplicates & drive impact."""
    log = get_logger("discovery")
    vault_root = Path(manifest.vault.root).resolve()
    vault_norm = os.path.normcase(normalize_win_path(vault_root))
    min_bytes = int(max(0.0, min_size_mb) * 1024 * 1024)
    effective_cats = {**DEFAULT_VAULT_CATEGORIES, **manifest.vault.categories}

    if mode == "custom" and custom_dirs:
        roots = [Path(d).resolve() for d in custom_dirs if os.path.isdir(d)]
    elif mode == "drives" and drives:
        roots = [Path(f"{d.rstrip(':\\')}:\\") for d in drives if os.path.exists(f"{d.rstrip(':\\')}:\\")]
    else:
        roots = _collect_smart_scan_roots(manifest)

    log.info("Starting discovery scan (mode=%s, min_size=%.1fMB, roots=%d)", mode, min_size_mb, len(roots))
    for r in roots:
        log.debug("Scan root queued: %s", r)

    # Index existing vault models (both bundles and single files) for duplicate detection
    vault_grouped = scan_vault_grouped(manifest)
    vault_bundle_fps: dict[str, str] = {}
    vault_file_by_size: dict[int, list[str]] = {}
    vault_inodes: set[str] = set()
    vault_file_fp_cache: dict[str, str] = {}

    for u in vault_grouped["units"]:
        u_path = Path(u["abs_path"])
        if u["is_bundle"] and u_path.is_dir():
            fp = _bundle_fingerprint(u_path)
            vault_bundle_fps[fp] = u["abs_path"]
        for f in u.get("files", []):
            vault_file_by_size.setdefault(int(f["size_bytes"]), []).append(f["abs_path"])
            if f.get("file_index"):
                vault_inodes.add(f["file_index"])

    discovered: list[DiscoveredModel] = []
    seen_scan_fps: dict[str, str] = {}
    visited_paths: set[str] = set()
    detected_apps_map: dict[str, DiscoveredApp] = {}
    configured_roots = {
        os.path.normcase(normalize_win_path(a.root_path))
        for a in manifest.apps
        if a.root_path
    }

    def register_detected_app(adapter: str, name: str, app_root: Path, reason: str) -> None:
        norm_root = normalize_win_path(app_root)
        key = os.path.normcase(norm_root)
        if key == vault_norm or key.startswith(vault_norm + os.sep):
            return
        if key not in detected_apps_map:
            detected_apps_map[key] = DiscoveredApp(
                adapter=adapter,
                name=name,
                root_path=norm_root,
                drive=get_drive(norm_root),
                reason=reason,
                already_configured=(key in configured_roots),
            )
            log.info("Discovered app installation: %s (%s) at %s", name, adapter, norm_root)

    for scan_root in roots:
        if not scan_root.is_dir():
            continue

        for dirpath, dirnames, filenames in os.walk(scan_root):
            norm_dp = os.path.normcase(normalize_win_path(dirpath))
            # Never walk inside the active vault itself
            if norm_dp == vault_norm or norm_dp.startswith(vault_norm + os.sep):
                dirnames[:] = []
                continue
            if norm_dp in visited_paths:
                dirnames[:] = []
                continue
            visited_paths.add(norm_dp)

            # Check if this directory is a real AI application installation
            p_dir = Path(dirpath)
            app_sig = _detect_app_signature(p_dir, filenames, dirnames)
            if app_sig is not None:
                register_detected_app(app_sig[0], app_sig[1], p_dir, app_sig[2])

            # Prune OS/junk dirs and existing junctions/symlinks
            kept_dirs = []
            for d in dirnames:
                full_d = os.path.join(dirpath, d)
                if _should_skip_dir(full_d, d):
                    continue
                insp_d = inspect_path(full_d)
                if insp_d.kind in ("junction", "dir_symlink"):
                    # If it already points into the vault, skip silently
                    continue
                kept_dirs.append(d)
            dirnames[:] = kept_dirs
            # 1. Check if directory itself is an HF / sharded model bundle
            if _is_hf_bundle_dir(p_dir, filenames):
                dirnames[:] = []
                total_b, weight_cnt = _dir_size(p_dir)
                if total_b < min_bytes:
                    continue
                norm_abs = normalize_win_path(p_dir)
                bfp = _bundle_fingerprint(p_dir)
                parsed = classify_model(p_dir.name, norm_abs, "hf_bundle", effective_cats, config_dir=p_dir)

                status = "new"
                dup_of: str | None = None
                if bfp in vault_bundle_fps:
                    status = "duplicate_vault"
                    dup_of = vault_bundle_fps[bfp]
                elif bfp in seen_scan_fps:
                    status = "duplicate_scan"
                    dup_of = seen_scan_fps[bfp]
                else:
                    seen_scan_fps[bfp] = norm_abs

                discovered.append(
                    DiscoveredModel(
                        id=normalize_key(norm_abs),
                        path=norm_abs,
                        name=p_dir.name,
                        drive=get_drive(norm_abs),
                        is_bundle=True,
                        model_format="hf_bundle",
                        shard_count=max(weight_cnt, 1),
                        size_bytes=total_b,
                        family=parsed.family,
                        variant=parsed.variant,
                        param_size=parsed.param_size,
                        quant=parsed.quant,
                        quant_source=parsed.quant_source,
                        architecture=parsed.architecture,
                        task=parsed.task,
                        task_label=parsed.task_label,
                        task_domain=parsed.task_domain,
                        libraries=parsed.libraries,
                        model_tree=parsed.model_tree,
                        license=parsed.license,
                        languages=parsed.languages,
                        misc_tags=parsed.misc_tags,
                        compatible_apps=parsed.compatible_apps,
                        suggested_category=parsed.suggested_category,
                        suggested_vault_rel=parsed.organized_rel_path,
                        review_status=status,
                        duplicate_of=dup_of,
                        fingerprint=bfp,
                        source_hint=str(scan_root),
                        selected_action="pull_and_link",
                    )
                )
                continue

            # 2. Check standalone model files (ignoring sharded safetensors that weren't in a bundle? Handle normally)
            for fname in filenames:
                ext = os.path.splitext(fname)[1].lower()
                if ext not in MODEL_EXTENSIONS:
                    continue
                fp = p_dir / fname
                try:
                    st = fp.stat()
                except OSError:
                    continue
                if st.st_size < min_bytes:
                    continue

                norm_abs = normalize_win_path(fp)
                insp = inspect_path(fp)
                fmt = (
                    "gguf"
                    if ext in (".gguf", ".ggml")
                    else "checkpoint"
                    if ext in (".ckpt", ".pt", ".pth", ".bin")
                    else "onnx"
                    if ext == ".onnx"
                    else "safetensors"
                )
                parsed = classify_model(fname, norm_abs, fmt, effective_cats, file_path=fp)

                # Already linked into vault?
                if insp.kind in ("symlink", "broken_link") or (
                    insp.file_index and insp.file_index in vault_inodes
                ):
                    discovered.append(
                        DiscoveredModel(
                            id=normalize_key(norm_abs),
                            path=norm_abs,
                            name=fname,
                            drive=get_drive(norm_abs),
                            is_bundle=False,
                            model_format=fmt,
                            shard_count=1,
                            size_bytes=st.st_size,
                            family=parsed.family,
                            variant=parsed.variant,
                            param_size=parsed.param_size,
                            quant=parsed.quant,
                            quant_source=parsed.quant_source,
                            task=parsed.task,
                            task_label=parsed.task_label,
                            task_domain=parsed.task_domain,
                            libraries=parsed.libraries,
                            model_tree=parsed.model_tree,
                            license=parsed.license,
                            languages=parsed.languages,
                            misc_tags=parsed.misc_tags,
                            compatible_apps=parsed.compatible_apps,
                            suggested_category=parsed.suggested_category,
                            suggested_vault_rel=parsed.organized_rel_path,
                            review_status="already_linked",
                            source_hint=str(scan_root),
                            selected_action="skip",
                        )
                    )
                    continue

                ffp = _file_fingerprint(fp)
                status = "new"
                dup_of = None
                for v_abs in vault_file_by_size.get(st.st_size, []):
                    if v_abs not in vault_file_fp_cache:
                        try:
                            vault_file_fp_cache[v_abs] = _file_fingerprint(Path(v_abs))
                        except OSError:
                            continue
                    if vault_file_fp_cache.get(v_abs) == ffp:
                        status = "duplicate_vault"
                        dup_of = v_abs
                        break

                if dup_of is None:
                    if ffp in seen_scan_fps:
                        status = "duplicate_scan"
                        dup_of = seen_scan_fps[ffp]
                    else:
                        seen_scan_fps[ffp] = norm_abs

                discovered.append(
                    DiscoveredModel(
                        id=normalize_key(norm_abs),
                        path=norm_abs,
                        name=fname,
                        drive=get_drive(norm_abs),
                        is_bundle=False,
                        model_format=fmt,
                        shard_count=1,
                        size_bytes=st.st_size,
                        family=parsed.family,
                        variant=parsed.variant,
                        param_size=parsed.param_size,
                        quant=parsed.quant,
                        quant_source=parsed.quant_source,
                        task=parsed.task,
                        task_label=parsed.task_label,
                        task_domain=parsed.task_domain,
                        libraries=parsed.libraries,
                        model_tree=parsed.model_tree,
                        license=parsed.license,
                        languages=parsed.languages,
                        misc_tags=parsed.misc_tags,
                        compatible_apps=parsed.compatible_apps,
                        suggested_category=parsed.suggested_category,
                        suggested_vault_rel=parsed.organized_rel_path,
                        review_status=status,
                        duplicate_of=dup_of,
                        fingerprint=ffp,
                        source_hint=str(scan_root),
                        selected_action="pull_and_link",
                    )
                )

    # Also inspect parent directories of every discovered model (catches apps when scanning a subfolder)
    for item in discovered:
        cur = Path(item.path).parent
        for _ in range(5):
            if not cur or cur == cur.parent:
                break
            try:
                entries = list(os.scandir(cur))
                fns = [e.name for e in entries if e.is_file(follow_symlinks=False)]
                dns = [e.name for e in entries if e.is_dir(follow_symlinks=False)]
                sig = _detect_app_signature(cur, fns, dns)
                if sig is not None:
                    register_detected_app(sig[0], sig[1], cur, sig[2])
                    break
            except OSError:
                break
            cur = cur.parent

    # Match each discovered model to its enclosing discovered app and accumulate counts/bytes
    sorted_apps = sorted(detected_apps_map.values(), key=lambda a: -len(a.root_path))
    for item in discovered:
        item_norm = os.path.normcase(item.path)
        for app_d in sorted_apps:
            app_norm = os.path.normcase(app_d.root_path)
            if item_norm.startswith(app_norm + os.sep):
                item.detected_app_name = app_d.name
                item.detected_app_adapter = app_d.adapter
                item.detected_app_root = app_d.root_path
                app_d.model_count += 1
                app_d.total_bytes += item.size_bytes
                break

    discovered_apps = sorted(
        detected_apps_map.values(),
        key=lambda a: (a.already_configured, -a.model_count, -a.total_bytes, a.name.lower()),
    )

    discovered.sort(key=lambda d: (d.review_status == "already_linked", -d.size_bytes, d.name.lower()))
    sys_drives = list_system_drives(manifest.vault.root)
    origins, projections, summary = compute_discovery_analytics(discovered, manifest, drives=sys_drives)
    log.info(
        "Discovery complete: %d flagged (%d new, %d dup, %d linked), %d app(s) detected, reclaimable=%d bytes",
        summary["total_discovered"],
        summary["new_count"],
        summary["duplicate_count"],
        summary["already_linked_count"],
        len(discovered_apps),
        summary["duplicate_reclaimable_bytes"],
    )

    return DiscoveryReport(
        vault_root=str(vault_root),
        vault_drive=get_drive(vault_root),
        scanned_paths=[str(r) for r in roots],
        drives=sys_drives,
        items=discovered,
        discovered_apps=discovered_apps,
        origins=origins,
        projections=projections,
        summary=summary,
        categories=list(effective_cats.keys()),
    )


def _safe_move_directory(src: Path, dst: Path) -> None:
    dst.parent.mkdir(parents=True, exist_ok=True)
    if is_same_drive(src, dst):
        os.replace(src, dst)
        return
    # Cross-drive safe directory move: copytree -> verify file counts & total bytes -> rmtree src
    src_size, _ = _dir_size(src)
    tmp_dst = dst.with_name(dst.name + ".mmtmp")
    if tmp_dst.exists():
        shutil.rmtree(tmp_dst)
    shutil.copytree(src, tmp_dst)
    dst_size, _ = _dir_size(tmp_dst)
    if dst_size != src_size:
        shutil.rmtree(tmp_dst, ignore_errors=True)
        raise OSError(f"Size verification failed copying directory {src} ({dst_size} != {src_size})")
    os.replace(tmp_dst, dst)
    # Clear any read-only flags inside src before deleting
    for dp, _, fns in os.walk(src):
        for fn in fns:
            set_readonly(os.path.join(dp, fn), False)
    shutil.rmtree(src)


def centralize_models(
    items: list[CentralizeItemRequest],
    manifest: Manifest,
    state: ManagedState,
) -> list[CentralizeItemResult]:
    """Pull approved models (both sharded HF directories & single files) into the structured vault."""
    vault_root = Path(manifest.vault.root).resolve()
    effective_cats = {**DEFAULT_VAULT_CATEGORIES, **manifest.vault.categories}
    manifest_dirty = False
    state_dirty = False

    # Ensure new default categories exist in manifest
    for k, v in DEFAULT_VAULT_CATEGORIES.items():
        if k not in manifest.vault.categories:
            manifest.vault.categories[k] = v
            manifest_dirty = True

    # Track vault bundle fingerprints dynamically so multiple scan duplicates collapse cleanly
    vault_grouped = scan_vault_grouped(manifest)
    bundle_fps: dict[str, Path] = {}
    for u in vault_grouped["units"]:
        up = Path(u["abs_path"])
        if u["is_bundle"] and up.is_dir():
            bundle_fps[_bundle_fingerprint(up)] = up

    approved_items = [r for r in items if r.action != "skip"]
    rp = None
    if approved_items:
        from model_mapper.core.restore import (
            UndoOperation,
            create_restore_point,
            save_restore_point,
        )

        rp = create_restore_point(
            vault_root=vault_root,
            trigger="centralize",
            label=f"Before Centralize ({len(approved_items)} model{'s' if len(approved_items) != 1 else ''})",
            manifest=manifest,
        )

    results: list[CentralizeItemResult] = []

    for req in items:
        if req.action == "skip":
            continue
        src = Path(req.path).resolve()
        link_back = req.action == "pull_and_link"

        if not req.is_bundle:
            # Delegate single files to the SHA-256 deduplicating ingest engine
            target_subfolder = ""
            if req.target_rel_path:
                cat_rel = effective_cats.get(req.vault_category, req.vault_category).rstrip("/")
                rel_clean = req.target_rel_path.replace("\\", "/")
                if rel_clean.lower().startswith(cat_rel.lower() + "/"):
                    inner = rel_clean[len(cat_rel) + 1 :]
                    parent_sub = str(Path(inner).parent).replace("\\", "/")
                    if parent_sub not in (".", ""):
                        target_subfolder = parent_sub
            src_size = src.stat().st_size if src.is_file() else 0
            ing_res = execute_ingest(
                [
                    IngestItemRequest(
                        source_path=str(src),
                        vault_category=req.vault_category,
                        subfolder=target_subfolder,
                        link_back=link_back,
                        record_mapping=link_back,
                    )
                ],
                manifest,
                state,
            )
            r0 = ing_res[0]
            if rp is not None and r0.success and not r0.deduplicated and r0.vault_path:
                rp.undo_ops.append(
                    UndoOperation(
                        op="move_back",
                        source=r0.vault_path,
                        target=r0.source_path,
                        is_bundle=False,
                        note=f"Move centralized file back to {r0.source_path}",
                    )
                )
            results.append(
                CentralizeItemResult(
                    source_path=r0.source_path,
                    vault_path=r0.vault_path,
                    is_bundle=False,
                    deduplicated=r0.deduplicated,
                    linked_back=r0.linked_back,
                    link_kind=r0.link_kind,
                    freed_bytes=src_size if (r0.success and (r0.deduplicated or not is_same_drive(src, vault_root))) else 0,
                    success=r0.success,
                    message=r0.message,
                )
            )
            continue

        # Handle sharded/HF directory bundle
        if not src.is_dir():
            results.append(
                CentralizeItemResult(
                    source_path=str(src),
                    vault_path="",
                    is_bundle=True,
                    success=False,
                    message=f"Model folder not found: {src}",
                )
            )
            continue

        try:
            src_size, _ = _dir_size(src)
            bfp = _bundle_fingerprint(src)
            existing_master = bundle_fps.get(bfp)
            deduped = False

            if existing_master is not None and existing_master.is_dir():
                vault_dst = existing_master
                deduped = True
                # Clear read-only before removing duplicate directory
                for dp, _, fns in os.walk(src):
                    for fn in fns:
                        set_readonly(os.path.join(dp, fn), False)
                shutil.rmtree(src)
                state.reclaimed_bytes += src_size
                state.deduplicated_count += 1
                state_dirty = True
            else:
                if req.target_rel_path:
                    vault_dst = vault_root / req.target_rel_path
                else:
                    parsed = classify_model(src.name, str(src), "hf_bundle", effective_cats, config_dir=src)
                    vault_dst = vault_root / parsed.organized_rel_path
                if vault_dst.exists():
                    idx = 1
                    base_name = vault_dst.name
                    while vault_dst.exists():
                        vault_dst = vault_dst.with_name(f"{base_name}_{idx}")
                        idx += 1
                _safe_move_directory(src, vault_dst)
                bundle_fps[bfp] = vault_dst

            if manifest.vault.protect_readonly:
                for dp, _, fns in os.walk(vault_dst):
                    for fn in fns:
                        if os.path.splitext(fn)[1].lower() in MODEL_EXTENSIONS:
                            set_readonly(os.path.join(dp, fn), True)

            linked_back = False
            link_kind = ""
            if link_back:
                # NTFS Directory Junction works across drives with NO admin rights!
                create_junction(vault_dst, src)
                linked_back = True
                link_kind = "junction"

                rel_vault = vault_dst.relative_to(vault_root).as_posix()
                already = any(
                    os.path.normcase(normalize_win_path(m.target)) == os.path.normcase(str(src))
                    for m in manifest.mappings
                )
                owner_id = f"centralize:{rel_vault}"
                if not already:
                    mapping = ExplicitMapping(
                        source=rel_vault,
                        target=str(src),
                        link_mode=LinkStrategy.JUNCTION,
                        note="Centralized model folder (junction)",
                    )
                    manifest.mappings.append(mapping)
                    owner_id = mapping.id
                    manifest_dirty = True

                state.entries[normalize_key(src)] = ManagedEntry(
                    target=str(src),
                    source=str(vault_dst),
                    link_kind="junction",
                    owner_id=owner_id,
                )
                state_dirty = True

            msg = (
                f"Deduplicated folder against {vault_dst.name}"
                if deduped
                else f"Moved folder to {vault_dst.relative_to(vault_root).as_posix()}"
            )
            if linked_back:
                msg += " & placed Junction back"

            if rp is not None and not deduped:
                rp.undo_ops.append(
                    UndoOperation(
                        op="move_back",
                        source=normalize_win_path(vault_dst),
                        target=normalize_win_path(src),
                        is_bundle=True,
                        note=f"Move centralized folder back to {src}",
                    )
                )
            results.append(
                CentralizeItemResult(
                    source_path=str(src),
                    vault_path=str(vault_dst),
                    is_bundle=True,
                    deduplicated=deduped,
                    linked_back=linked_back,
                    link_kind=link_kind,
                    freed_bytes=src_size if (deduped or not is_same_drive(src, vault_root)) else 0,
                    success=True,
                    message=msg,
                )
            )
        except Exception as exc:
            results.append(
                CentralizeItemResult(
                    source_path=str(src),
                    vault_path="",
                    is_bundle=True,
                    success=False,
                    message=str(exc),
                )
            )

    if manifest_dirty:
        save_manifest(manifest)
    if state_dirty:
        save_state(manifest.vault.root, state)
    if rp is not None:
        save_restore_point(rp)

    return results
