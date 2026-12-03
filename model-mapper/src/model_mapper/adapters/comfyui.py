"""ComfyUI adapter: non-destructive extra_model_paths.yaml management + custom-node overrides."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

import yaml

from model_mapper.adapters.base import BaseAdapter, register_adapter, scan_fixed_drives_for_dirs
from model_mapper.config.models import (
    ActionType,
    AdapterType,
    AppProfile,
    Manifest,
    PlanAction,
)

DEFAULT_COMFY_MAPPING = {
    "checkpoints": ["diffusion_sdxl", "diffusion_sd15"],
    "diffusion_models": ["diffusion_models", "diffusion_flux", "diffusion_video"],
    "unet": ["diffusion_models", "diffusion_flux", "diffusion_video"],
    "text_encoders": ["encoders"],
    "clip": ["encoders"],
    "vae": ["vae"],
    "loras": ["loras"],
    "controlnet": ["controlnet"],
    "upscale_models": ["upscalers"],
    "embeddings": ["embeddings"],
}


def build_comfy_section(manifest: Manifest, app: AppProfile) -> dict[str, Any]:
    vault_root = Path(manifest.vault.root).resolve()
    base_path = str(vault_root).replace("\\", "/")
    if not base_path.endswith("/"):
        base_path += "/"

    categories = manifest.vault.categories
    custom_map: dict[str, list[str]] = app.options.get("category_map") or DEFAULT_COMFY_MAPPING

    section: dict[str, Any] = {
        "base_path": base_path,
        "is_default": bool(app.options.get("is_default", False)),
    }

    for comfy_key, vault_cats in custom_map.items():
        paths: list[str] = []
        for vc in vault_cats:
            rel = categories.get(vc)
            if rel:
                norm = rel.replace("\\", "/").strip("/") + "/"
                if norm not in paths:
                    paths.append(norm)
        if not paths:
            continue
        if len(paths) == 1:
            section[comfy_key] = paths[0]
        else:
            section[comfy_key] = "\n".join(paths)

    return section


def render_extra_model_paths(existing_yaml: str | None, section_name: str, section_data: dict[str, Any]) -> str:
    """Merge our managed section into existing extra_model_paths.yaml without clobbering user sections."""
    parsed: dict[str, Any] = {}
    if existing_yaml and existing_yaml.strip():
        loaded = yaml.safe_load(existing_yaml)
        if isinstance(loaded, dict):
            parsed = loaded

    parsed[section_name] = section_data

    # Custom YAML formatting so multiline strings (like diffusion_models) use clean block scalar `|`
    class _LiteralStr(str):
        pass

    def _literal_representer(dumper: yaml.SafeDumper, data: _LiteralStr) -> yaml.ScalarNode:
        return dumper.represent_scalar("tag:yaml.org,2002:str", str(data), style="|")

    class _ComfyDumper(yaml.SafeDumper):
        pass

    _ComfyDumper.add_representer(_LiteralStr, _literal_representer)

    def _convert(obj: Any) -> Any:
        if isinstance(obj, dict):
            return {k: _convert(v) for k, v in obj.items()}
        if isinstance(obj, str) and "\n" in obj:
            return _LiteralStr(obj)
        return obj

    header = (
        "# Managed section by model-mapper (other sections are preserved untouched)\n"
    )
    body = yaml.dump(
        _convert(parsed),
        Dumper=_ComfyDumper,
        sort_keys=False,
        allow_unicode=True,
        default_flow_style=False,
    )
    return header + body


class ComfyUIAdapter(BaseAdapter):
    adapter_type = AdapterType.COMFYUI
    display_name = "ComfyUI"
    description = (
        "Maps your central vault via extra_model_paths.yaml (non-destructive merge) "
        "plus individual NTFS links for custom nodes with hardcoded paths."
    )
    category = "diffusion"
    default_options = {
        "use_extra_model_paths": True,
        "section_name": "model_mapper_vault",
        "is_default": False,
    }

    def detect_default_paths(self) -> list[str]:
        candidates = scan_fixed_drives_for_dirs(
            folder_names=("ComfyUI", "ComfyUI_windows_portable/ComfyUI"),
            extra_paths=[
                Path.home() / "ComfyUI",
                Path.home() / "Documents" / "ComfyUI",
                Path.home() / "AppData/Local/Programs/@comfyorgcomfyui-electron/resources/ComfyUI",
            ],
        )
        scored: list[tuple[int, str]] = []
        for c in candidates:
            has_main = (c / "main.py").exists()
            has_extra = (c / "extra_model_paths.yaml").exists() or (c / "extra_model_paths.yaml.example").exists()
            has_models = (c / "models").is_dir()
            if not (has_main or has_extra or has_models):
                continue
            # Prefer real full ComfyUI installs (main.py + models/) over stub Documents folders
            score = (4 if has_main else 0) + (2 if has_extra else 0) + (1 if has_models else 0)
            scored.append((score, str(c)))
        scored.sort(key=lambda t: (-t[0], t[1].lower()))
        return [p for _, p in scored]

    def plan_adapter_actions(self, app: AppProfile, manifest: Manifest) -> list[PlanAction]:
        if not app.options.get("use_extra_model_paths", True):
            return []

        config_path = Path(app.root_path) / "extra_model_paths.yaml"
        section_name = str(app.options.get("section_name") or "model_mapper_vault")
        section_data = build_comfy_section(manifest, app)

        existing_text = config_path.read_text(encoding="utf-8") if config_path.exists() else None
        rendered = render_extra_model_paths(existing_text, section_name, section_data)

        if existing_text is not None:
            try:
                existing_parsed = yaml.safe_load(existing_text) or {}
                if isinstance(existing_parsed, dict) and existing_parsed.get(section_name) == section_data:
                    return [
                        PlanAction(
                            action=ActionType.SKIP_UP_TO_DATE,
                            source=manifest.vault.root,
                            target=str(config_path),
                            app_id=app.id,
                            owner_id=f"adapter:{app.id}:extra_model_paths",
                            link_kind="config",
                            reason="ComfyUI extra_model_paths.yaml section is already up to date",
                            config_preview=rendered,
                        )
                    ]
            except yaml.YAMLError:
                pass

        return [
            PlanAction(
                action=ActionType.UPDATE_CONFIG,
                source=manifest.vault.root,
                target=str(config_path),
                app_id=app.id,
                owner_id=f"adapter:{app.id}:extra_model_paths",
                link_kind="config",
                reason=f"Update section '{section_name}' in ComfyUI extra_model_paths.yaml",
                config_preview=rendered,
            )
        ]

    def execute_adapter_action(self, action: PlanAction, app: AppProfile, manifest: Manifest) -> str:
        if action.action != ActionType.UPDATE_CONFIG:
            raise NotImplementedError(f"Unsupported action {action.action}")
        target = Path(action.target)
        target.parent.mkdir(parents=True, exist_ok=True)
        content = action.config_preview or ""
        target.write_text(content, encoding="utf-8")
        return f"Updated {target}"

    def inspect_status(self, app: AppProfile, manifest: Manifest) -> dict[str, Any]:
        cfg = Path(app.root_path) / "extra_model_paths.yaml"
        section_name = str(app.options.get("section_name") or "model_mapper_vault")
        preview = render_extra_model_paths(
            cfg.read_text(encoding="utf-8") if cfg.exists() else None,
            section_name,
            build_comfy_section(manifest, app),
        )
        return {
            "root_exists": os.path.isdir(app.root_path),
            "extra_model_paths_exists": cfg.exists(),
            "extra_model_paths_path": str(cfg),
            "config_preview": preview,
        }

    def suggest_category_from_path(self, rel_path: str, filename: str) -> str | None:
        low = rel_path.replace("\\", "/").lower()
        if "/loras/" in f"/{low}/":
            return "loras"
        if "/vae/" in f"/{low}/":
            return "vae"
        if "/controlnet/" in f"/{low}/":
            return "controlnet"
        if "/clip/" in f"/{low}/" or "/text_encoders/" in f"/{low}/":
            return "encoders"
        if "/upscale_models/" in f"/{low}/":
            return "upscalers"
        if "/embeddings/" in f"/{low}/":
            return "embeddings"
        if "/unet/" in f"/{low}/" or "/diffusion_models/" in f"/{low}/":
            if "wan" in filename.lower() or "hunyuan" in filename.lower() or "ltx" in filename.lower():
                return "diffusion_video"
            return "diffusion_flux"
        if "/checkpoints/" in f"/{low}/":
            if "sd15" in filename.lower() or "v1-5" in filename.lower():
                return "diffusion_sd15"
            return "diffusion_sdxl"
        return None


register_adapter(ComfyUIAdapter())
