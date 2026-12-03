"""HuggingFace Cache adapter: manages HF_HOME user env var & legacy cache migration."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

from model_mapper.adapters.base import BaseAdapter, register_adapter
from model_mapper.config.models import (
    ActionType,
    AdapterType,
    AppProfile,
    Manifest,
    PlanAction,
)
from model_mapper.core.ntfs import get_user_env_var, normalize_win_path, set_user_env_var


def _dir_size(path: Path) -> int:
    total = 0
    if not path.is_dir():
        return 0
    for dirpath, _, filenames in os.walk(path):
        for fn in filenames:
            try:
                total += os.path.getsize(os.path.join(dirpath, fn))
            except OSError:
                pass
    return total


class HuggingFaceAdapter(BaseAdapter):
    adapter_type = AdapterType.HUGGINGFACE
    display_name = "HuggingFace Cache (HF_HOME)"
    description = (
        "Points Windows user env var HF_HOME to your vault's hf_cache folder so "
        "transformers, diffusers, vLLM, and huggingface_hub all share one cache."
    )
    category = "cache"
    default_options = {
        "manage_hf_home": True,
    }

    def detect_default_paths(self) -> list[str]:
        found = []
        hf_env = get_user_env_var("HF_HOME")
        if hf_env and os.path.isdir(hf_env):
            found.append(hf_env)
        default_cache = Path.home() / ".cache" / "huggingface"
        if default_cache.is_dir():
            s = str(default_cache)
            if not any(os.path.normcase(x) == os.path.normcase(s) for x in found):
                found.append(s)
        return found

    def plan_adapter_actions(self, app: AppProfile, manifest: Manifest) -> list[PlanAction]:
        if not app.options.get("manage_hf_home", True):
            return []
        hf_rel = manifest.vault.categories.get("hf_cache", "hf_cache")
        desired = normalize_win_path(
            app.root_path if app.root_path else (Path(manifest.vault.root) / hf_rel)
        )
        current = get_user_env_var("HF_HOME")
        if current and os.path.normcase(normalize_win_path(current)) == os.path.normcase(desired):
            return [
                PlanAction(
                    action=ActionType.SKIP_UP_TO_DATE,
                    source=desired,
                    target="ENV:HF_HOME",
                    app_id=app.id,
                    owner_id=f"adapter:{app.id}:hf_home",
                    link_kind="env",
                    env_name="HF_HOME",
                    env_value=desired,
                    reason=f"HF_HOME is already set to {desired}",
                )
            ]
        return [
            PlanAction(
                action=ActionType.SET_ENV_VAR,
                source=desired,
                target="ENV:HF_HOME",
                app_id=app.id,
                owner_id=f"adapter:{app.id}:hf_home",
                link_kind="env",
                env_name="HF_HOME",
                env_value=desired,
                reason=f"Set Windows user environment variable HF_HOME={desired}",
            )
        ]

    def execute_adapter_action(self, action: PlanAction, app: AppProfile, manifest: Manifest) -> str:
        if action.action == ActionType.SET_ENV_VAR and action.env_name and action.env_value:
            Path(action.env_value).mkdir(parents=True, exist_ok=True)
            set_user_env_var(action.env_name, action.env_value)
            return f"Set {action.env_name}={action.env_value}"
        raise NotImplementedError(f"Unsupported action {action.action}")

    def inspect_status(self, app: AppProfile, manifest: Manifest) -> dict[str, Any]:
        hf_rel = manifest.vault.categories.get("hf_cache", "hf_cache")
        vault_hf = Path(manifest.vault.root) / hf_rel
        legacy = Path.home() / ".cache" / "huggingface"
        current_env = get_user_env_var("HF_HOME")
        return {
            "root_exists": os.path.isdir(app.root_path or str(vault_hf)),
            "current_hf_home": current_env,
            "vault_hf_cache": str(vault_hf),
            "legacy_cache_path": str(legacy),
            "legacy_cache_exists": legacy.is_dir(),
            "legacy_cache_bytes": _dir_size(legacy) if legacy.is_dir() else 0,
        }


register_adapter(HuggingFaceAdapter())
