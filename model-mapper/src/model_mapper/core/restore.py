"""Restore Points: automatic & manual snapshots of app configs, env vars, links, and moves with one-click revert."""

from __future__ import annotations

import json
import ntpath
import os
import shutil
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import uuid4

from pydantic import BaseModel, Field

from model_mapper.config.models import Manifest
from model_mapper.config.store import (
    MANIFEST_FILENAME,
    STATE_FILENAME,
    get_manifest_path,
    get_state_path,
)
from model_mapper.core.logging_bus import get_logger
from model_mapper.core.ntfs import (
    create_hardlink,
    create_junction,
    create_symlink,
    delete_user_env_var,
    get_user_env_var,
    is_readonly,
    normalize_win_path,
    remove_link_safely,
    set_readonly,
    set_user_env_var,
)

BACKUPS_DIRNAME = ".model-mapper-backups"
MAX_AUTO_RESTORE_POINTS = 30


class ConfigBackupEntry(BaseModel):
    target_path: str
    existed_before: bool
    backup_filename: str | None = None  # relative inside snapshot's files/ dir
    app_id: str | None = None


class EnvBackupEntry(BaseModel):
    name: str
    previous_value: str | None = None
    new_value: str | None = None


class UndoOperation(BaseModel):
    op: str  # remove_link | recreate_link | move_back
    target: str
    source: str = ""
    link_kind: str = ""
    is_bundle: bool = False
    note: str = ""


class RestorePoint(BaseModel):
    id: str
    created_at: str
    label: str
    trigger: str  # sync | organize | centralize | env | manual
    vault_root: str
    has_manifest_backup: bool = False
    has_state_backup: bool = False
    config_backups: list[ConfigBackupEntry] = Field(default_factory=list)
    env_backups: list[EnvBackupEntry] = Field(default_factory=list)
    undo_ops: list[UndoOperation] = Field(default_factory=list)
    reverted_at: str | None = None


def get_backups_root(vault_root: str | Path) -> Path:
    p = Path(vault_root).resolve() / BACKUPS_DIRNAME
    p.mkdir(parents=True, exist_ok=True)
    return p


def _new_snapshot_id(trigger: str) -> str:
    ts = datetime.now(UTC).strftime("%Y%m%d-%H%M%S")
    return f"{ts}-{trigger}-{uuid4().hex[:6]}"


def _collect_known_app_configs(manifest: Manifest) -> list[tuple[str, str | None]]:
    """Collect paths of app config files managed by adapters (e.g. ComfyUI extra_model_paths.yaml)."""
    paths: list[tuple[str, str | None]] = []
    for app in manifest.apps:
        if app.adapter.value == "comfyui" and app.root_path:
            cfg = str(Path(app.root_path) / "extra_model_paths.yaml")
            paths.append((cfg, app.id))
    return paths


def create_restore_point(
    vault_root: str | Path,
    trigger: str,
    label: str,
    manifest: Manifest | None = None,
    config_paths: list[tuple[str, str | None]] | None = None,
    env_vars: list[str] | None = None,
) -> RestorePoint:
    """Capture a lightweight restore point BEFORE mutating configs, env vars, links, or vault paths."""
    log = get_logger("restore")
    vroot = Path(vault_root).resolve()
    snap_id = _new_snapshot_id(trigger)
    snap_dir = get_backups_root(vroot) / snap_id
    files_dir = snap_dir / "files"
    files_dir.mkdir(parents=True, exist_ok=True)

    # 1. Backup manifest & state
    has_manifest = False
    m_path = get_manifest_path(vroot)
    if m_path.is_file():
        shutil.copy2(m_path, snap_dir / MANIFEST_FILENAME)
        has_manifest = True

    has_state = False
    s_path = get_state_path(vroot)
    if s_path.is_file():
        shutil.copy2(s_path, snap_dir / STATE_FILENAME)
        has_state = True

    # 2. Backup target app config files (explicitly passed + known adapter configs for manual snapshots)
    all_cfg_targets: list[tuple[str, str | None]] = list(config_paths or [])
    if trigger == "manual" and manifest is not None:
        all_cfg_targets.extend(_collect_known_app_configs(manifest))

    seen_cfgs: set[str] = set()
    config_backups: list[ConfigBackupEntry] = []
    for idx, (cfg_path, app_id) in enumerate(all_cfg_targets):
        norm = normalize_win_path(cfg_path)
        key = os.path.normcase(norm)
        if key in seen_cfgs:
            continue
        seen_cfgs.add(key)
        p = Path(norm)
        if p.is_file():
            bak_name = f"cfg_{idx}_{p.name}.bak"
            shutil.copy2(p, files_dir / bak_name)
            config_backups.append(
                ConfigBackupEntry(
                    target_path=norm,
                    existed_before=True,
                    backup_filename=bak_name,
                    app_id=app_id,
                )
            )
        else:
            config_backups.append(
                ConfigBackupEntry(
                    target_path=norm,
                    existed_before=False,
                    backup_filename=None,
                    app_id=app_id,
                )
            )

    # 3. Backup Windows User Environment Variables
    env_names = list(dict.fromkeys(env_vars or ["HF_HOME", "OLLAMA_MODELS"]))
    env_backups = [
        EnvBackupEntry(name=name, previous_value=get_user_env_var(name))
        for name in env_names
    ]

    rp = RestorePoint(
        id=snap_id,
        created_at=datetime.now(UTC).isoformat(),
        label=label,
        trigger=trigger,
        vault_root=str(vroot),
        has_manifest_backup=has_manifest,
        has_state_backup=has_state,
        config_backups=config_backups,
        env_backups=env_backups,
    )
    save_restore_point(rp)
    _prune_old_auto_snapshots(vroot)
    log.info(
        "Created restore point %s (%s): %d config(s), %d env var(s)",
        rp.id,
        rp.label,
        len(rp.config_backups),
        len(rp.env_backups),
    )
    return rp


def save_restore_point(rp: RestorePoint) -> None:
    snap_dir = get_backups_root(rp.vault_root) / rp.id
    snap_dir.mkdir(parents=True, exist_ok=True)
    (snap_dir / "snapshot.json").write_text(
        json.dumps(rp.model_dump(mode="json"), indent=2),
        encoding="utf-8",
    )


def _prune_old_auto_snapshots(vault_root: Path) -> None:
    rps = list_restore_points(vault_root)
    autos = [r for r in rps if r.trigger != "manual"]
    for old in autos[MAX_AUTO_RESTORE_POINTS:]:
        delete_restore_point(vault_root, old.id)


def list_restore_points(vault_root: str | Path) -> list[RestorePoint]:
    root = get_backups_root(vault_root)
    out: list[RestorePoint] = []
    if not root.is_dir():
        return out
    for entry in root.iterdir():
        if not entry.is_dir():
            continue
        meta = entry / "snapshot.json"
        if not meta.is_file():
            continue
        try:
            data = json.loads(meta.read_text(encoding="utf-8"))
            out.append(RestorePoint.model_validate(data))
        except Exception:
            continue
    out.sort(key=lambda r: r.created_at, reverse=True)
    return out


def _resolve_snap_dir(vault_root: str | Path, snap_id: str) -> Path | None:
    if (
        not snap_id
        or "\x00" in snap_id
        or "/" in snap_id
        or "\\" in snap_id
        or ntpath.splitdrive(snap_id)[0]
        or ":" in snap_id
        or snap_id in (".", "..")
    ):
        return None
    backups_root = get_backups_root(vault_root).resolve()
    try:
        snap_dir = (backups_root / snap_id).resolve()
    except (OSError, ValueError):
        return None
    if not snap_dir.is_relative_to(backups_root) or snap_dir == backups_root:
        return None
    return snap_dir


def get_restore_point(vault_root: str | Path, snap_id: str) -> RestorePoint | None:
    snap_dir = _resolve_snap_dir(vault_root, snap_id)
    if snap_dir is None:
        return None
    meta = snap_dir / "snapshot.json"
    if not meta.is_file():
        return None
    try:
        return RestorePoint.model_validate(json.loads(meta.read_text(encoding="utf-8")))
    except Exception:
        return None


def get_restore_point_details(vault_root: str | Path, snap_id: str) -> dict[str, Any] | None:
    snap_dir = _resolve_snap_dir(vault_root, snap_id)
    if snap_dir is None:
        return None
    rp = get_restore_point(vault_root, snap_id)
    if not rp:
        return None
    files_dir = (snap_dir / "files").resolve()

    config_previews: list[dict[str, Any]] = []
    for cb in rp.config_backups:
        before_text = None
        if cb.existed_before and cb.backup_filename:
            try:
                bf = (files_dir / cb.backup_filename).resolve()
            except (OSError, ValueError):
                bf = None
            if bf is not None and bf.is_relative_to(files_dir) and bf.is_file():
                before_text = bf.read_text(encoding="utf-8", errors="replace")
        current_text = None
        tp = Path(cb.target_path)
        if tp.is_file():
            current_text = tp.read_text(encoding="utf-8", errors="replace")
        config_previews.append(
            {
                "target_path": cb.target_path,
                "existed_before": cb.existed_before,
                "before_content": before_text,
                "current_content": current_text,
            }
        )

    return {
        "restore_point": rp.model_dump(mode="json"),
        "config_previews": config_previews,
    }


def delete_restore_point(vault_root: str | Path, snap_id: str) -> bool:
    snap_dir = _resolve_snap_dir(vault_root, snap_id)
    if snap_dir is None or not snap_dir.is_dir():
        return False
    shutil.rmtree(snap_dir, ignore_errors=True)
    return True


def revert_restore_point(
    vault_root: str | Path,
    snap_id: str,
    dry_run: bool = False,
) -> dict[str, Any]:
    """Revert configs, env vars, links, moves, manifest, and state to the given RestorePoint."""
    log = get_logger("restore")
    vroot = Path(vault_root).resolve()
    rp = get_restore_point(vroot, snap_id)
    if not rp:
        raise FileNotFoundError(f"Restore point not found: {snap_id}")

    snap_dir = get_backups_root(vroot) / snap_id
    files_dir = snap_dir / "files"
    actions: list[dict[str, Any]] = []

    log.info("Reverting restore point %s (%s, dry_run=%s)", rp.id, rp.label, dry_run)

    # 1. Revert app config files (e.g. ComfyUI extra_model_paths.yaml)
    for cb in rp.config_backups:
        target = Path(cb.target_path)
        if cb.existed_before and cb.backup_filename:
            bak_file = files_dir / cb.backup_filename
            msg = f"Restore original config file: {cb.target_path}"
            if dry_run:
                actions.append({"kind": "config", "target": cb.target_path, "success": True, "message": f"[dry-run] {msg}"})
            else:
                try:
                    target.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(bak_file, target)
                    log.info(msg)
                    actions.append({"kind": "config", "target": cb.target_path, "success": True, "message": msg})
                except Exception as exc:
                    log.error("Failed restoring config %s: %s", cb.target_path, exc)
                    actions.append({"kind": "config", "target": cb.target_path, "success": False, "message": str(exc)})
        else:
            msg = f"Remove newly created config file: {cb.target_path}"
            if dry_run:
                actions.append({"kind": "config", "target": cb.target_path, "success": True, "message": f"[dry-run] {msg}"})
            else:
                try:
                    if target.is_file():
                        target.unlink()
                    log.info(msg)
                    actions.append({"kind": "config", "target": cb.target_path, "success": True, "message": msg})
                except Exception as exc:
                    log.error("Failed removing config %s: %s", cb.target_path, exc)
                    actions.append({"kind": "config", "target": cb.target_path, "success": False, "message": str(exc)})

    # 2. Revert environment variables (only those that changed or were captured for an env/sync action)
    for eb in rp.env_backups:
        current_val = get_user_env_var(eb.name)
        if current_val == eb.previous_value:
            continue
        if eb.previous_value is None:
            msg = f"Unset user env var {eb.name} (was not set before)"
        else:
            msg = f"Restore user env var {eb.name}={eb.previous_value}"
        if dry_run:
            actions.append({"kind": "env", "target": f"ENV:{eb.name}", "success": True, "message": f"[dry-run] {msg}"})
        else:
            try:
                if eb.previous_value is None:
                    delete_user_env_var(eb.name)
                else:
                    set_user_env_var(eb.name, eb.previous_value)
                log.info(msg)
                actions.append({"kind": "env", "target": f"ENV:{eb.name}", "success": True, "message": msg})
            except Exception as exc:
                log.error("Failed restoring env %s: %s", eb.name, exc)
                actions.append({"kind": "env", "target": f"ENV:{eb.name}", "success": False, "message": str(exc)})

    # 3. Execute recorded undo operations in reverse order (links created/pruned, vault moves)
    for op in reversed(rp.undo_ops):
        if op.op == "remove_link":
            msg = f"Remove link created by operation: {op.target}"
            if dry_run:
                actions.append({"kind": "link", "target": op.target, "success": True, "message": f"[dry-run] {msg}"})
            else:
                try:
                    remove_link_safely(op.target, preserve_source_readonly=op.source or None)
                    log.info(msg)
                    actions.append({"kind": "link", "target": op.target, "success": True, "message": msg})
                except Exception as exc:
                    log.error("Failed removing link %s: %s", op.target, exc)
                    actions.append({"kind": "link", "target": op.target, "success": False, "message": str(exc)})

        elif op.op == "recreate_link":
            msg = f"Restore previously pruned {op.link_kind}: {op.target} -> {op.source}"
            if dry_run:
                actions.append({"kind": "link", "target": op.target, "success": True, "message": f"[dry-run] {msg}"})
            else:
                try:
                    if not os.path.exists(op.source):
                        raise FileNotFoundError(f"Vault source missing: {op.source}")
                    if op.link_kind == "hardlink":
                        create_hardlink(op.source, op.target)
                    elif op.link_kind == "junction":
                        create_junction(op.source, op.target)
                    elif op.link_kind == "dir_symlink":
                        create_symlink(op.source, op.target, is_dir=True)
                    else:
                        create_symlink(op.source, op.target, is_dir=False)
                    log.info(msg)
                    actions.append({"kind": "link", "target": op.target, "success": True, "message": msg})
                except Exception as exc:
                    log.error("Failed recreating link %s: %s", op.target, exc)
                    actions.append({"kind": "link", "target": op.target, "success": False, "message": str(exc)})

        elif op.op == "move_back":
            msg = f"Move back: {op.source} -> {op.target}"
            if dry_run:
                actions.append({"kind": "move", "target": op.target, "success": True, "message": f"[dry-run] {msg}"})
            else:
                try:
                    src = Path(op.source)
                    dst = Path(op.target)
                    if not src.exists():
                        raise FileNotFoundError(f"Cannot move back; source missing: {src}")
                    # If a link/junction was placed at dst, remove ONLY the link first
                    if os.path.lexists(str(dst)):
                        remove_link_safely(dst, preserve_source_readonly=src)
                    dst.parent.mkdir(parents=True, exist_ok=True)
                    was_ro = is_readonly(src) if src.is_file() else False
                    if was_ro:
                        set_readonly(src, False)
                    if os.path.splitdrive(str(src))[0].upper() == os.path.splitdrive(str(dst))[0].upper():
                        os.replace(src, dst)
                    else:
                        if src.is_dir():
                            shutil.copytree(src, dst)
                            for dp, _, fns in os.walk(src):
                                for fn in fns:
                                    set_readonly(os.path.join(dp, fn), False)
                            shutil.rmtree(src)
                        else:
                            shutil.copy2(src, dst)
                            src.unlink()
                    if was_ro and dst.is_file():
                        set_readonly(dst, True)
                    log.info(msg)
                    actions.append({"kind": "move", "target": op.target, "success": True, "message": msg})
                except Exception as exc:
                    log.error("Failed moving back %s -> %s: %s", op.source, op.target, exc)
                    actions.append({"kind": "move", "target": op.target, "success": False, "message": str(exc)})

    # 4. Restore manifest & state files
    if rp.has_manifest_backup and (snap_dir / MANIFEST_FILENAME).is_file():
        msg = "Restore model-mapper.yaml manifest"
        if dry_run:
            actions.append({"kind": "manifest", "target": str(get_manifest_path(vroot)), "success": True, "message": f"[dry-run] {msg}"})
        else:
            shutil.copy2(snap_dir / MANIFEST_FILENAME, get_manifest_path(vroot))
            log.info(msg)
            actions.append({"kind": "manifest", "target": str(get_manifest_path(vroot)), "success": True, "message": msg})

    if rp.has_state_backup and (snap_dir / STATE_FILENAME).is_file():
        msg = "Restore .model-mapper-state.json managed link state"
        if dry_run:
            actions.append({"kind": "state", "target": str(get_state_path(vroot)), "success": True, "message": f"[dry-run] {msg}"})
        else:
            shutil.copy2(snap_dir / STATE_FILENAME, get_state_path(vroot))
            log.info(msg)
            actions.append({"kind": "state", "target": str(get_state_path(vroot)), "success": True, "message": msg})

    succeeded = sum(1 for a in actions if a["success"])
    failed = sum(1 for a in actions if not a["success"])

    if not dry_run:
        rp.reverted_at = datetime.now(UTC).isoformat()
        save_restore_point(rp)

    return {
        "restore_point_id": rp.id,
        "label": rp.label,
        "dry_run": dry_run,
        "actions": actions,
        "succeeded": succeeded,
        "failed": failed,
    }
