"""Diagnostics & safety checks (Doctor): Developer Mode, NTFS compatibility, drift, env vars."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field

from model_mapper.config.models import ManagedState, Manifest
from model_mapper.core.ntfs import (
    can_create_symlinks,
    get_drive,
    get_user_env_var,
    get_volume_filesystem,
    inspect_path,
    is_admin,
    is_developer_mode_enabled,
    is_same_drive,
)
from model_mapper.core.vault import scan_vault_models


class DiagnosticCheck(BaseModel):
    id: str
    title: str
    status: str  # "ok" | "warning" | "error" | "info"
    summary: str
    details: str = ""
    action_hint: str = ""
    meta: dict[str, Any] = Field(default_factory=dict)


class DoctorReport(BaseModel):
    developer_mode: bool
    is_admin: bool
    can_create_symlinks: bool
    vault_root: str | None = None
    vault_drive: str = ""
    vault_filesystem: str = ""
    hf_home: str | None = None
    ollama_models: str | None = None
    checks: list[DiagnosticCheck] = Field(default_factory=list)
    broken_links: list[dict[str, Any]] = Field(default_factory=list)
    drifted_links: list[dict[str, Any]] = Field(default_factory=list)
    unprotected_files: list[str] = Field(default_factory=list)


def run_doctor(manifest: Manifest | None, state: ManagedState | None) -> DoctorReport:
    dev_mode = is_developer_mode_enabled()
    admin = is_admin()
    can_sym = can_create_symlinks()
    hf_home = get_user_env_var("HF_HOME")
    ollama_models = get_user_env_var("OLLAMA_MODELS")

    checks: list[DiagnosticCheck] = []
    broken_links: list[dict[str, Any]] = []
    drifted_links: list[dict[str, Any]] = []
    unprotected_files: list[str] = []

    # 1. Windows Developer Mode & Symlink Capability
    if dev_mode:
        checks.append(
            DiagnosticCheck(
                id="windows_dev_mode",
                title="Windows Developer Mode",
                status="ok",
                summary="Enabled — cross-drive Symbolic Links work without Administrator prompts.",
            )
        )
    elif admin:
        checks.append(
            DiagnosticCheck(
                id="windows_dev_mode",
                title="Windows Developer Mode",
                status="info",
                summary="Disabled, but running with Administrator privileges.",
                details="Enabling Developer Mode lets model-mapper create cross-drive symlinks as a standard user.",
                action_hint="open_dev_settings",
            )
        )
    else:
        checks.append(
            DiagnosticCheck(
                id="windows_dev_mode",
                title="Windows Developer Mode",
                status="warning",
                summary="Disabled — same-drive Hard Links & cross-drive Folder Junctions work, but cross-drive file Symlinks require Developer Mode.",
                details="Turn on System -> For developers -> Developer Mode in Windows Settings.",
                action_hint="open_dev_settings",
            )
        )

    vault_root = manifest.vault.root if manifest else None
    vault_drive = get_drive(vault_root) if vault_root else ""
    vault_fs = get_volume_filesystem(vault_root) if vault_root else ""

    if manifest:
        # 2. Vault location & NTFS check
        if not os.path.isdir(manifest.vault.root):
            checks.append(
                DiagnosticCheck(
                    id="vault_exists",
                    title="Model Vault Directory",
                    status="error",
                    summary=f"Vault path does not exist: {manifest.vault.root}",
                    action_hint="init_vault",
                )
            )
        elif vault_fs.upper() != "NTFS" and os.name == "nt":
            checks.append(
                DiagnosticCheck(
                    id="vault_filesystem",
                    title="Vault Filesystem",
                    status="error",
                    summary=f"Vault drive {vault_drive} is formatted as {vault_fs}, not NTFS.",
                    details="Hard Links, Symbolic Links, and Directory Junctions require an NTFS volume.",
                )
            )
        else:
            checks.append(
                DiagnosticCheck(
                    id="vault_filesystem",
                    title="Vault Drive & Filesystem",
                    status="ok",
                    summary=f"{manifest.vault.root} ({vault_drive} {vault_fs})",
                )
            )

        # 3. Cross-drive compatibility per configured app
        cross_drive_apps = []
        for app in manifest.apps:
            if not app.enabled or not app.root_path:
                continue
            app_drive = get_drive(app.root_path)
            app_fs = get_volume_filesystem(app.root_path)
            same = is_same_drive(manifest.vault.root, app.root_path)
            if not same:
                cross_drive_apps.append(f"{app.name} ({app_drive})")
            if app_fs.upper() not in ("NTFS", "POSIX", "UNKNOWN"):
                checks.append(
                    DiagnosticCheck(
                        id=f"app_fs_{app.id}",
                        title=f"{app.name} Filesystem",
                        status="warning",
                        summary=f"App drive {app_drive} uses {app_fs} instead of NTFS.",
                    )
                )

        if cross_drive_apps and not can_sym:
            checks.append(
                DiagnosticCheck(
                    id="cross_drive_symlinks",
                    title="Cross-Drive App Mappings",
                    status="warning",
                    summary=f"{len(cross_drive_apps)} app(s) are on a different drive than the vault ({', '.join(cross_drive_apps)}).",
                    details="Folder Junctions work cross-drive without Developer Mode, but per-file cross-drive Symlinks need Developer Mode enabled.",
                    action_hint="open_dev_settings",
                )
            )
        elif manifest.apps:
            checks.append(
                DiagnosticCheck(
                    id="app_drive_matrix",
                    title="App Drive Compatibility",
                    status="ok",
                    summary=f"All {len([a for a in manifest.apps if a.enabled])} enabled app(s) are ready for linking.",
                )
            )

        # 4. Read-Only Vault Master File Protection
        models = scan_vault_models(manifest)
        for m in models:
            if not m.is_readonly:
                unprotected_files.append(m.abs_path)
        if manifest.vault.protect_readonly:
            if unprotected_files:
                checks.append(
                    DiagnosticCheck(
                        id="readonly_protection",
                        title="Master File Read-Only Protection",
                        status="warning",
                        summary=f"{len(unprotected_files)} vault model(s) are currently writable.",
                        details="Marking vault masters Read-Only prevents apps from corrupting shared weights through Hard Links.",
                        action_hint="enforce_readonly",
                    )
                )
            else:
                checks.append(
                    DiagnosticCheck(
                        id="readonly_protection",
                        title="Master File Read-Only Protection",
                        status="ok",
                        summary=f"All {len(models)} vault model(s) are Read-Only protected.",
                    )
                )

        # 5. Inspect Managed State for Broken Links or Drift
        if state:
            for entry in state.entries.values():
                if entry.link_kind in ("config", "env"):
                    continue
                insp = inspect_path(entry.target, expected_source=entry.source)
                if insp.is_broken_link or not insp.exists:
                    broken_links.append(
                        {
                            "target": entry.target,
                            "source": entry.source,
                            "link_kind": entry.link_kind,
                            "app_id": entry.app_id,
                            "reason": "Broken link" if insp.is_broken_link else "Target missing",
                        }
                    )
                elif not insp.matches_source:
                    drifted_links.append(
                        {
                            "target": entry.target,
                            "source": entry.source,
                            "actual_kind": insp.kind,
                            "actual_target": insp.link_target,
                            "app_id": entry.app_id,
                            "reason": f"Target is now a {insp.kind} that does not match vault source",
                        }
                    )

            if broken_links:
                checks.append(
                    DiagnosticCheck(
                        id="broken_links",
                        title="Broken / Missing Managed Links",
                        status="error",
                        summary=f"{len(broken_links)} managed link(s) are broken or missing.",
                        details="Run Sync to repair or prune stale links.",
                        action_hint="run_sync",
                    )
                )
            if drifted_links:
                checks.append(
                    DiagnosticCheck(
                        id="drifted_links",
                        title="Drifted Links",
                        status="warning",
                        summary=f"{len(drifted_links)} managed target(s) were replaced or modified outside model-mapper.",
                        action_hint="run_sync",
                    )
                )
            if not broken_links and not drifted_links:
                checks.append(
                    DiagnosticCheck(
                        id="link_health",
                        title="Managed Link Integrity",
                        status="ok",
                        summary=f"All {len([e for e in state.entries.values() if e.link_kind not in ('config', 'env')])} managed link(s) are healthy.",
                    )
                )

        # 6. HF_HOME check
        vault_hf = str((Path(manifest.vault.root) / manifest.vault.categories.get("hf_cache", "hf_cache")).resolve())
        if hf_home and os.path.normcase(hf_home) == os.path.normcase(vault_hf):
            checks.append(
                DiagnosticCheck(
                    id="hf_home",
                    title="HuggingFace Shared Cache (HF_HOME)",
                    status="ok",
                    summary=f"HF_HOME points to vault cache: {hf_home}",
                )
            )
        else:
            checks.append(
                DiagnosticCheck(
                    id="hf_home",
                    title="HuggingFace Shared Cache (HF_HOME)",
                    status="info",
                    summary=f"HF_HOME is currently {hf_home or 'not set'} (vault path: {vault_hf}).",
                    details="Pointing HF_HOME to your vault prevents duplicate HuggingFace downloads in C:\\Users\\...\\.cache.",
                    action_hint="set_hf_home",
                    meta={"recommended": vault_hf},
                )
            )

    return DoctorReport(
        developer_mode=dev_mode,
        is_admin=admin,
        can_create_symlinks=can_sym,
        vault_root=vault_root,
        vault_drive=vault_drive,
        vault_filesystem=vault_fs,
        hf_home=hf_home,
        ollama_models=ollama_models,
        checks=checks,
        broken_links=broken_links,
        drifted_links=drifted_links,
        unprotected_files=unprotected_files,
    )
