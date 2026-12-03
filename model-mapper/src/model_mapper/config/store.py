"""Persistence for user settings, vault manifest (YAML), and managed state (JSON)."""

from __future__ import annotations

import json
import os
from pathlib import Path

import yaml

from model_mapper.config.models import (
    DEFAULT_VAULT_CATEGORIES,
    ManagedState,
    Manifest,
    UserSettings,
    VaultConfig,
)

MANIFEST_FILENAME = "model-mapper.yaml"
STATE_FILENAME = ".model-mapper-state.json"


def get_app_data_dir() -> Path:
    override = os.environ.get("MODEL_MAPPER_CONFIG_DIR")
    if override:
        base = Path(override)
    else:
        appdata = os.environ.get("APPDATA")
        if appdata:
            base = Path(appdata) / "model-mapper"
        else:
            base = Path.home() / ".config" / "model-mapper"
    base.mkdir(parents=True, exist_ok=True)
    return base


def get_settings_path() -> Path:
    return get_app_data_dir() / "settings.json"


def load_settings() -> UserSettings:
    path = get_settings_path()
    if not path.exists():
        return UserSettings()
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return UserSettings.model_validate(data)
    except Exception:
        return UserSettings()


def save_settings(settings: UserSettings) -> None:
    path = get_settings_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(settings.model_dump(mode="json"), indent=2),
        encoding="utf-8",
    )


def set_active_vault(vault_root: str | Path) -> UserSettings:
    norm = str(Path(vault_root).resolve())
    settings = load_settings()
    settings.active_vault = norm
    recent = [v for v in settings.recent_vaults if v.lower() != norm.lower()]
    recent.insert(0, norm)
    settings.recent_vaults = recent[:10]
    save_settings(settings)
    return settings


def get_manifest_path(vault_root: str | Path) -> Path:
    return Path(vault_root) / MANIFEST_FILENAME


def get_state_path(vault_root: str | Path) -> Path:
    return Path(vault_root) / STATE_FILENAME


def load_manifest(vault_root: str | Path) -> Manifest:
    root = Path(vault_root).resolve()
    manifest_path = get_manifest_path(root)
    if not manifest_path.exists():
        return Manifest(
            vault=VaultConfig(root=str(root), categories=dict(DEFAULT_VAULT_CATEGORIES))
        )
    raw = yaml.safe_load(manifest_path.read_text(encoding="utf-8")) or {}
    manifest = Manifest.model_validate(raw)
    # Keep vault.root synced with actual loaded directory if moved
    manifest.vault.root = str(root)
    return manifest


def save_manifest(manifest: Manifest) -> Path:
    root = Path(manifest.vault.root).resolve()
    root.mkdir(parents=True, exist_ok=True)
    manifest.vault.root = str(root)
    manifest_path = get_manifest_path(root)
    data = manifest.model_dump(mode="json")
    manifest_path.write_text(
        yaml.safe_dump(data, sort_keys=False, allow_unicode=True, default_flow_style=False),
        encoding="utf-8",
    )
    return manifest_path


def load_state(vault_root: str | Path) -> ManagedState:
    state_path = get_state_path(vault_root)
    if not state_path.exists():
        return ManagedState()
    try:
        raw = json.loads(state_path.read_text(encoding="utf-8"))
        return ManagedState.model_validate(raw)
    except Exception:
        return ManagedState()


def save_state(vault_root: str | Path, state: ManagedState) -> Path:
    state_path = get_state_path(vault_root)
    state_path.parent.mkdir(parents=True, exist_ok=True)
    state_path.write_text(
        json.dumps(state.model_dump(mode="json"), indent=2),
        encoding="utf-8",
    )
    return state_path


def normalize_key(path: str | Path) -> str:
    return os.path.normcase(os.path.normpath(os.path.abspath(str(path))))
