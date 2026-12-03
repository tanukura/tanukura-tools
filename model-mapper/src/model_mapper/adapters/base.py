"""Base adapter protocol and registry for supported AI/LLM applications."""

from __future__ import annotations

import os
import string
from abc import ABC, abstractmethod
from pathlib import Path
from typing import Any

from model_mapper.config.models import (
    AdapterType,
    AppProfile,
    Manifest,
    MappingRule,
    PlanAction,
)

COMMON_APP_CONTAINERS = (
    "",
    "Apps",
    "AI",
    "REPOS",
    "Repos",
    "Projects",
    "Dev",
    "Tools",
    "Workspaces",
    "LLMs",
    "StableDiffusion",
    "StabilityMatrix/Data/Packages",
)


def scan_fixed_drives_for_dirs(
    folder_names: tuple[str, ...],
    extra_paths: list[Path] | None = None,
) -> list[Path]:
    """Fast shallow scan across all local fixed drives (root + common app/repo parent dirs)."""
    found: list[Path] = []
    seen: set[str] = set()

    def add_if_dir(p: Path) -> None:
        try:
            if p.is_dir():
                key = os.path.normcase(os.path.normpath(str(p)))
                if key not in seen:
                    seen.add(key)
                    found.append(p)
        except OSError:
            pass

    for p in extra_paths or []:
        add_if_dir(p)

    # Enumerate existing drive roots on Windows (C:\ .. Z:\)
    drives: list[Path] = []
    if os.name == "nt":
        import ctypes

        for letter in string.ascii_uppercase:
            root = f"{letter}:\\"
            if os.path.exists(root):
                if ctypes.windll.kernel32.GetDriveTypeW(ctypes.c_wchar_p(root)) == 3:
                    drives.append(Path(root))
    else:
        drives.append(Path.home())

    for drv in drives:
        for container in COMMON_APP_CONTAINERS:
            parent = drv / container if container else drv
            try:
                if not parent.is_dir():
                    continue
            except OSError:
                continue
            for name in folder_names:
                add_if_dir(parent / name)

    return found


class BaseAdapter(ABC):
    adapter_type: AdapterType
    display_name: str
    description: str
    category: str  # "diffusion" | "llm" | "cache" | "generic"
    default_options: dict[str, Any] = {}

    @abstractmethod
    def detect_default_paths(self) -> list[str]:
        """Return existing common install paths on this Windows machine, if any."""

    def default_rules(self, app: AppProfile, manifest: Manifest) -> list[MappingRule]:
        """Return recommended default mapping rules when adding this app."""
        return []

    def format_rule_target(
        self,
        app: AppProfile,
        rule: MappingRule,
        source_file: Path,
        source_root: Path,
    ) -> Path:
        """Compute target path for a file matched by a MappingRule."""
        base = Path(app.root_path)
        if rule.target_subpath:
            base = base / rule.target_subpath
        if rule.flatten:
            return base / source_file.name
        rel = source_file.relative_to(source_root)
        return base / rel

    def plan_adapter_actions(self, app: AppProfile, manifest: Manifest) -> list[PlanAction]:
        """Return adapter-specific config or env-var actions (e.g. extra_model_paths.yaml, HF_HOME)."""
        return []

    def execute_adapter_action(self, action: PlanAction, app: AppProfile, manifest: Manifest) -> str:
        """Execute an adapter-specific PlanAction (UPDATE_CONFIG / SET_ENV_VAR)."""
        raise NotImplementedError(f"{self.display_name} does not handle action {action.action}")

    def inspect_status(self, app: AppProfile, manifest: Manifest) -> dict[str, Any]:
        """Return adapter-specific diagnostics/metadata for UI display."""
        return {
            "root_exists": os.path.exists(app.root_path),
        }

    def suggest_category_from_path(self, rel_path: str, filename: str) -> str | None:
        """Optionally hint a vault category when ingesting from this app."""
        return None


_REGISTRY: dict[AdapterType, BaseAdapter] = {}


def register_adapter(adapter: BaseAdapter) -> BaseAdapter:
    _REGISTRY[adapter.adapter_type] = adapter
    return adapter


def get_adapter(adapter_type: AdapterType | str) -> BaseAdapter:
    key = AdapterType(adapter_type) if isinstance(adapter_type, str) else adapter_type
    return _REGISTRY[key]


def list_adapter_metadata() -> list[dict[str, Any]]:
    result = []
    for ad in _REGISTRY.values():
        result.append(
            {
                "type": ad.adapter_type.value,
                "display_name": ad.display_name,
                "description": ad.description,
                "category": ad.category,
                "default_options": ad.default_options,
                "detected_paths": ad.detect_default_paths(),
            }
        )
    return result
