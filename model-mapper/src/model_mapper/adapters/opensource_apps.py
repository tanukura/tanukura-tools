"""Additional open-source AI/LLM/Diffusion application adapters."""

from __future__ import annotations

import os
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


class VLLMAdapter(BaseAdapter):
    adapter_type = AdapterType.VLLM
    display_name = "vLLM"
    description = "Maps HuggingFace Safetensors, FP8, AWQ, GPTQ, and MXFP4 LLM directories for vLLM serving."
    category = "llm"

    def detect_default_paths(self) -> list[str]:
        candidates = scan_fixed_drives_for_dirs(("vllm/models", "vllm"))
        return [str(c) for c in candidates]

    def default_rules(self, app: AppProfile, manifest: Manifest) -> list[MappingRule]:
        return [
            MappingRule(
                name="LLM Safetensors -> vLLM",
                app_id=app.id,
                source_category="llm_safetensors",
                mode=RuleMode.FOLDER_JUNCTION,
                target_subpath="safetensors",
                link_mode=LinkStrategy.JUNCTION,
            ),
        ]


class SGLangAdapter(BaseAdapter):
    adapter_type = AdapterType.SGLANG
    display_name = "SGLang"
    description = "Maps HuggingFace Safetensors & MoE LLM bundles for SGLang high-throughput serving."
    category = "llm"

    def detect_default_paths(self) -> list[str]:
        candidates = scan_fixed_drives_for_dirs(("sglang/models", "sglang"))
        return [str(c) for c in candidates]

    def default_rules(self, app: AppProfile, manifest: Manifest) -> list[MappingRule]:
        return [
            MappingRule(
                name="LLM Safetensors -> SGLang",
                app_id=app.id,
                source_category="llm_safetensors",
                mode=RuleMode.FOLDER_JUNCTION,
                target_subpath="safetensors",
                link_mode=LinkStrategy.JUNCTION,
            ),
        ]


class OobaboogaAdapter(BaseAdapter):
    adapter_type = AdapterType.OOBABOOGA
    display_name = "text-generation-webui (oobabooga)"
    description = "Maps GGUF weights and HuggingFace Safetensors repos into oobabooga's models directory."
    category = "llm"

    def detect_default_paths(self) -> list[str]:
        candidates = scan_fixed_drives_for_dirs(
            ("text-generation-webui", "oobabooga"),
            extra_paths=[Path.home() / "text-generation-webui"],
        )
        return [str(c) for c in candidates]

    def default_rules(self, app: AppProfile, manifest: Manifest) -> list[MappingRule]:
        return [
            MappingRule(
                name="GGUF -> oobabooga",
                app_id=app.id,
                source_category="gguf",
                glob="**/*.gguf",
                mode=RuleMode.FILES,
                target_subpath="user_data/models",
                flatten=True,
                link_mode=LinkStrategy.AUTO,
            ),
            MappingRule(
                name="LLM Safetensors -> oobabooga",
                app_id=app.id,
                source_category="llm_safetensors",
                mode=RuleMode.FOLDER_JUNCTION,
                target_subpath="user_data/models/safetensors",
                link_mode=LinkStrategy.JUNCTION,
            ),
        ]


class KoboldCppAdapter(BaseAdapter):
    adapter_type = AdapterType.KOBOLDCPP
    display_name = "KoboldCpp"
    description = "Maps GGUF weights for KoboldCpp local LLM & story generation."
    category = "llm"

    def detect_default_paths(self) -> list[str]:
        candidates = scan_fixed_drives_for_dirs(
            ("koboldcpp/models", "koboldcpp"),
            extra_paths=[Path.home() / "koboldcpp"],
        )
        return [str(c) for c in candidates]

    def default_rules(self, app: AppProfile, manifest: Manifest) -> list[MappingRule]:
        return [
            MappingRule(
                name="GGUF -> KoboldCpp",
                app_id=app.id,
                source_category="gguf",
                glob="**/*.gguf",
                mode=RuleMode.FILES,
                target_subpath="",
                flatten=True,
                link_mode=LinkStrategy.AUTO,
            )
        ]


class JanAdapter(BaseAdapter):
    adapter_type = AdapterType.JAN
    display_name = "Jan"
    description = "Maps GGUF models into Jan's local models directory."
    category = "llm"

    def detect_default_paths(self) -> list[str]:
        candidates = [
            Path.home() / "jan" / "models",
            Path(os.environ.get("APPDATA", "")) / "Jan" / "data" / "models",
        ]
        return [str(c) for c in candidates if str(c) and c.is_dir()]

    def default_rules(self, app: AppProfile, manifest: Manifest) -> list[MappingRule]:
        return [
            MappingRule(
                name="GGUF -> Jan",
                app_id=app.id,
                source_category="gguf",
                glob="**/*.gguf",
                mode=RuleMode.FILES,
                target_subpath="",
                link_mode=LinkStrategy.AUTO,
            )
        ]


class GPT4AllAdapter(BaseAdapter):
    adapter_type = AdapterType.GPT4ALL
    display_name = "GPT4All"
    description = "Maps GGUF models into GPT4All's local models directory."
    category = "llm"

    def detect_default_paths(self) -> list[str]:
        local_app = os.environ.get("LOCALAPPDATA", "")
        candidates = [
            Path(local_app) / "nomic.ai" / "GPT4All" if local_app else Path("__none__"),
        ]
        return [str(c) for c in candidates if c.is_dir()]

    def default_rules(self, app: AppProfile, manifest: Manifest) -> list[MappingRule]:
        return [
            MappingRule(
                name="GGUF -> GPT4All",
                app_id=app.id,
                source_category="gguf",
                glob="**/*.gguf",
                mode=RuleMode.FILES,
                target_subpath="",
                flatten=True,
                link_mode=LinkStrategy.AUTO,
            )
        ]


class InvokeAIAdapter(BaseAdapter):
    adapter_type = AdapterType.INVOKEAI
    display_name = "InvokeAI"
    description = "Maps SDXL/Flux checkpoints, LoRAs, VAE, and ControlNet folders for InvokeAI."
    category = "diffusion"

    def detect_default_paths(self) -> list[str]:
        candidates = scan_fixed_drives_for_dirs(
            ("InvokeAI", "invokeai"),
            extra_paths=[Path.home() / "invokeai"],
        )
        return [str(c) for c in candidates]

    def default_rules(self, app: AppProfile, manifest: Manifest) -> list[MappingRule]:
        return [
            MappingRule(
                name="SDXL -> InvokeAI",
                app_id=app.id,
                source_category="diffusion_sdxl",
                glob="**/*",
                mode=RuleMode.FILES,
                target_subpath="models/sdxl/main",
                link_mode=LinkStrategy.AUTO,
            ),
            MappingRule(
                name="LoRAs -> InvokeAI",
                app_id=app.id,
                source_category="loras",
                mode=RuleMode.FOLDER_JUNCTION,
                target_subpath="models/any/lora",
                link_mode=LinkStrategy.JUNCTION,
            ),
            MappingRule(
                name="VAE -> InvokeAI",
                app_id=app.id,
                source_category="vae",
                mode=RuleMode.FOLDER_JUNCTION,
                target_subpath="models/any/vae",
                link_mode=LinkStrategy.JUNCTION,
            ),
        ]


class FooocusAdapter(BaseAdapter):
    adapter_type = AdapterType.FOOOCUS
    display_name = "Fooocus"
    description = "Maps SDXL checkpoints, LoRAs, VAE, ControlNet, and Upscalers into Fooocus."
    category = "diffusion"

    def detect_default_paths(self) -> list[str]:
        candidates = scan_fixed_drives_for_dirs(
            ("Fooocus", "Fooocus_win64/Fooocus"),
            extra_paths=[Path.home() / "Fooocus"],
        )
        return [str(c) for c in candidates]

    def default_rules(self, app: AppProfile, manifest: Manifest) -> list[MappingRule]:
        return [
            MappingRule(
                name="SDXL Checkpoints -> Fooocus",
                app_id=app.id,
                source_category="diffusion_sdxl",
                glob="**/*",
                mode=RuleMode.FILES,
                target_subpath="models/checkpoints",
                link_mode=LinkStrategy.AUTO,
            ),
            MappingRule(
                name="LoRAs -> Fooocus",
                app_id=app.id,
                source_category="loras",
                mode=RuleMode.FOLDER_JUNCTION,
                target_subpath="models/loras",
                link_mode=LinkStrategy.JUNCTION,
            ),
            MappingRule(
                name="VAE -> Fooocus",
                app_id=app.id,
                source_category="vae",
                mode=RuleMode.FOLDER_JUNCTION,
                target_subpath="models/vae",
                link_mode=LinkStrategy.JUNCTION,
            ),
            MappingRule(
                name="Upscalers -> Fooocus",
                app_id=app.id,
                source_category="upscalers",
                mode=RuleMode.FOLDER_JUNCTION,
                target_subpath="models/upscale_models",
                link_mode=LinkStrategy.JUNCTION,
            ),
        ]


class TabbyAPIAdapter(BaseAdapter):
    adapter_type = AdapterType.TABBYAPI
    display_name = "TabbyAPI / ExLlamaV2"
    description = "Maps EXL2 / HuggingFace Safetensors LLM repositories into TabbyAPI's models folder."
    category = "llm"

    def detect_default_paths(self) -> list[str]:
        candidates = scan_fixed_drives_for_dirs(("tabbyAPI", "TabbyAPI", "exllamav2"))
        return [str(c) for c in candidates]

    def default_rules(self, app: AppProfile, manifest: Manifest) -> list[MappingRule]:
        return [
            MappingRule(
                name="LLM Safetensors -> TabbyAPI",
                app_id=app.id,
                source_category="llm_safetensors",
                mode=RuleMode.FOLDER_JUNCTION,
                target_subpath="models/vault",
                link_mode=LinkStrategy.JUNCTION,
            )
        ]


class DockerModelRunnerAdapter(BaseAdapter):
    adapter_type = AdapterType.DOCKER_MR
    display_name = "Docker Model Runner"
    description = "Maps GGUF and HuggingFace models into a bind-mounted directory for Docker Model Runner & containers."
    category = "llm"

    def detect_default_paths(self) -> list[str]:
        candidates = [Path.home() / ".docker" / "models"]
        return [str(c) for c in candidates if c.is_dir()]

    def default_rules(self, app: AppProfile, manifest: Manifest) -> list[MappingRule]:
        return [
            MappingRule(
                name="GGUF -> Docker Model Runner",
                app_id=app.id,
                source_category="gguf",
                glob="**/*.gguf",
                mode=RuleMode.FILES,
                target_subpath="gguf",
                link_mode=LinkStrategy.AUTO,
            )
        ]


class UnslothAdapter(BaseAdapter):
    adapter_type = AdapterType.UNSLOTH
    display_name = "Unsloth Desktop"
    description = "Maps base & finetuned Safetensors/GGUF models for Unsloth finetuning and export workflows."
    category = "llm"

    def detect_default_paths(self) -> list[str]:
        candidates = scan_fixed_drives_for_dirs(("unsloth", "Unsloth"), extra_paths=[Path.home() / ".unsloth"])
        return [str(c) for c in candidates]

    def default_rules(self, app: AppProfile, manifest: Manifest) -> list[MappingRule]:
        return [
            MappingRule(
                name="LLM Safetensors -> Unsloth",
                app_id=app.id,
                source_category="llm_safetensors",
                mode=RuleMode.FOLDER_JUNCTION,
                target_subpath="models",
                link_mode=LinkStrategy.JUNCTION,
            )
        ]


class MLXLMAdapter(BaseAdapter):
    adapter_type = AdapterType.MLX_LM
    display_name = "MLX LM"
    description = "Maps MLX / HuggingFace Safetensors models for MLX-LM workflows."
    category = "llm"

    def detect_default_paths(self) -> list[str]:
        candidates = [Path.home() / ".cache" / "mlx-lm"]
        return [str(c) for c in candidates if c.is_dir()]

    def default_rules(self, app: AppProfile, manifest: Manifest) -> list[MappingRule]:
        return [
            MappingRule(
                name="LLM Safetensors -> MLX LM",
                app_id=app.id,
                source_category="llm_safetensors",
                mode=RuleMode.FOLDER_JUNCTION,
                target_subpath="models",
                link_mode=LinkStrategy.JUNCTION,
            )
        ]


for _adapter in (
    VLLMAdapter(),
    SGLangAdapter(),
    OobaboogaAdapter(),
    KoboldCppAdapter(),
    JanAdapter(),
    GPT4AllAdapter(),
    InvokeAIAdapter(),
    FooocusAdapter(),
    TabbyAPIAdapter(),
    DockerModelRunnerAdapter(),
    UnslothAdapter(),
    MLXLMAdapter(),
):
    register_adapter(_adapter)
