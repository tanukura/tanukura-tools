"""Stable Diffusion WebUI adapter (Forge, AUTOMATIC1111, SwarmUI)."""

from __future__ import annotations

from pathlib import Path

from model_mapper.adapters.base import BaseAdapter, register_adapter, scan_fixed_drives_for_dirs
from model_mapper.config.models import (
    AdapterType,
    AppProfile,
    LinkStrategy,
    Manifest,
    MappingRule,
    RuleMode,
)


class SDWebUIAdapter(BaseAdapter):
    adapter_type = AdapterType.SD_WEBUI
    display_name = "SD WebUI (Forge / A1111 / SwarmUI)"
    description = (
        "Pre-configured rules mapping checkpoints, Flux, LoRAs, VAE, ControlNet, "
        "text encoders, upscalers, and embeddings into Forge, A1111, or SwarmUI."
    )
    category = "diffusion"
    default_options = {
        "variant": "forge",  # forge | a1111 | swarmui
    }

    def detect_default_paths(self) -> list[str]:
        candidates = scan_fixed_drives_for_dirs(
            folder_names=(
                "Forge",
                "stable-diffusion-webui-forge",
                "stable-diffusion-webui",
                "SwarmUI",
            ),
            extra_paths=[Path.home() / "SwarmUI"],
        )
        return [str(c) for c in candidates]

    def default_rules(self, app: AppProfile, manifest: Manifest) -> list[MappingRule]:
        variant = str(app.options.get("variant") or "forge").lower()
        if variant == "swarmui":
            presets = [
                ("SDXL Checkpoints", "diffusion_sdxl", "Models/Stable-Diffusion", RuleMode.FILES),
                ("Flux Diffusion", "diffusion_flux", "Models/diffusion_models", RuleMode.FILES),
                ("LoRAs", "loras", "Models/Lora", RuleMode.FOLDER_JUNCTION),
                ("VAE", "vae", "Models/VAE", RuleMode.FOLDER_JUNCTION),
                ("Text Encoders", "encoders", "Models/clip", RuleMode.FOLDER_JUNCTION),
                ("ControlNet", "controlnet", "Models/controlnet", RuleMode.FOLDER_JUNCTION),
                ("Embeddings", "embeddings", "Models/Embeddings", RuleMode.FOLDER_JUNCTION),
            ]
        else:
            # Forge & A1111 layout
            presets = [
                ("SDXL Checkpoints", "diffusion_sdxl", "models/Stable-diffusion", RuleMode.FILES),
                ("Flux Models", "diffusion_flux", "models/Stable-diffusion", RuleMode.FILES),
                ("LoRAs", "loras", "models/Lora", RuleMode.FOLDER_JUNCTION),
                ("VAE", "vae", "models/VAE", RuleMode.FOLDER_JUNCTION),
                ("Text Encoders", "encoders", "models/text_encoder", RuleMode.FOLDER_JUNCTION),
                ("ControlNet", "controlnet", "models/ControlNet", RuleMode.FOLDER_JUNCTION),
                ("Upscalers", "upscalers", "models/ESRGAN", RuleMode.FOLDER_JUNCTION),
                ("Embeddings", "embeddings", "embeddings", RuleMode.FOLDER_JUNCTION),
            ]

        rules: list[MappingRule] = []
        for label, cat, target_sub, mode in presets:
            if cat not in manifest.vault.categories:
                continue
            rules.append(
                MappingRule(
                    name=f"{label} -> {app.name}",
                    app_id=app.id,
                    source_category=cat,
                    glob="**/*" if mode == RuleMode.FILES else "*",
                    mode=mode,
                    target_subpath=target_sub,
                    link_mode=LinkStrategy.JUNCTION if mode == RuleMode.FOLDER_JUNCTION else LinkStrategy.AUTO,
                )
            )
        return rules

    def suggest_category_from_path(self, rel_path: str, filename: str) -> str | None:
        low = rel_path.replace("\\", "/").lower()
        if "/lora/" in f"/{low}/":
            return "loras"
        if "/vae/" in f"/{low}/":
            return "vae"
        if "/controlnet/" in f"/{low}/":
            return "controlnet"
        if "/text_encoder/" in f"/{low}/" or "/clip/" in f"/{low}/":
            return "encoders"
        if "/esrgan/" in f"/{low}/" or "/upscale" in f"/{low}/":
            return "upscalers"
        if "/embeddings/" in f"/{low}/":
            return "embeddings"
        if "/stable-diffusion/" in f"/{low}/":
            if "flux" in filename.lower():
                return "diffusion_flux"
            return "diffusion_sdxl"
        return None


register_adapter(SDWebUIAdapter())
