"""Pydantic schemas for the model-mapper declarative manifest, state, and plans."""

from __future__ import annotations

from datetime import UTC, datetime
from enum import StrEnum
from typing import Any
from uuid import uuid4

from pydantic import BaseModel, Field


def new_id(prefix: str = "") -> str:
    short = uuid4().hex[:8]
    return f"{prefix}-{short}" if prefix else short


class LinkStrategy(StrEnum):
    AUTO = "auto"
    HARDLINK = "hardlink"
    SYMLINK = "symlink"
    JUNCTION = "junction"


class RuleMode(StrEnum):
    FILES = "files"
    FOLDER_JUNCTION = "folder_junction"


class AdapterType(StrEnum):
    COMFYUI = "comfyui"
    LMSTUDIO = "lmstudio"
    LLAMACPP = "llamacpp"
    OLLAMA = "ollama"
    HUGGINGFACE = "huggingface"
    SD_WEBUI = "sd_webui"
    VLLM = "vllm"
    SGLANG = "sglang"
    OOBABOOGA = "oobabooga"
    KOBOLDCPP = "koboldcpp"
    JAN = "jan"
    GPT4ALL = "gpt4all"
    INVOKEAI = "invokeai"
    FOOOCUS = "fooocus"
    TABBYAPI = "tabbyapi"
    DOCKER_MR = "docker_mr"
    UNSLOTH = "unsloth"
    MLX_LM = "mlx_lm"
    CUSTOM = "custom"


DEFAULT_VAULT_CATEGORIES: dict[str, str] = {
    "llm_safetensors": "llm/safetensors",
    "gguf": "gguf",
    "multimodal": "multimodal",
    "audio": "audio",
    "hf_cache": "hf_cache",
    "diffusion_models": "diffusion/models",
    "diffusion_flux": "diffusion/flux",
    "diffusion_sdxl": "diffusion/sdxl",
    "diffusion_sd15": "diffusion/sd15",
    "diffusion_video": "diffusion/video",
    "loras": "loras",
    "vae": "vae",
    "encoders": "encoders",
    "controlnet": "controlnet",
    "upscalers": "upscalers",
    "embeddings": "embeddings",
}

MODEL_EXTENSIONS: set[str] = {
    ".gguf",
    ".safetensors",
    ".ckpt",
    ".pt",
    ".pth",
    ".bin",
    ".onnx",
    ".sft",
    ".ggml",
}


class VaultConfig(BaseModel):
    root: str
    protect_readonly: bool = True
    default_link_strategy: LinkStrategy = LinkStrategy.AUTO
    categories: dict[str, str] = Field(default_factory=lambda: dict(DEFAULT_VAULT_CATEGORIES))


class AppProfile(BaseModel):
    id: str = Field(default_factory=lambda: new_id("app"))
    name: str
    adapter: AdapterType
    root_path: str
    enabled: bool = True
    strategy_override: LinkStrategy | None = None
    options: dict[str, Any] = Field(default_factory=dict)


class MappingRule(BaseModel):
    id: str = Field(default_factory=lambda: new_id("rule"))
    name: str = ""
    app_id: str
    source_category: str = ""
    source_subpath: str = ""
    glob: str = "**/*"
    exclude_globs: list[str] = Field(default_factory=list)
    mode: RuleMode = RuleMode.FILES
    target_subpath: str = ""
    flatten: bool = False
    link_mode: LinkStrategy = LinkStrategy.AUTO
    enabled: bool = True


class ExplicitMapping(BaseModel):
    id: str = Field(default_factory=lambda: new_id("map"))
    app_id: str | None = None
    source: str  # Relative to vault root, or absolute path inside vault
    target: str  # Absolute destination path, or relative to app root if app_id is set
    link_mode: LinkStrategy = LinkStrategy.AUTO
    enabled: bool = True
    note: str = ""
    graph_group_id: str | None = None  # e.g. "family::Qwen" | "version::Qwen::Qwen 3.5" | "variant::..."
    graph_scope_level: str | None = None  # "family" | "version" | "variant" | "quant"


class Manifest(BaseModel):
    version: int = 1
    vault: VaultConfig
    apps: list[AppProfile] = Field(default_factory=list)
    rules: list[MappingRule] = Field(default_factory=list)
    mappings: list[ExplicitMapping] = Field(default_factory=list)


class ManagedEntry(BaseModel):
    target: str
    source: str
    link_kind: str  # hardlink | symlink | dir_symlink | junction | config
    owner_id: str  # rule id, mapping id, or adapter id
    app_id: str | None = None
    file_index: str | None = None  # "<dev>:<ino>" for hardlinks
    updated_at: str = Field(
        default_factory=lambda: datetime.now(UTC).isoformat()
    )


class ManagedState(BaseModel):
    version: int = 1
    entries: dict[str, ManagedEntry] = Field(default_factory=dict)  # normalized lower target -> entry
    last_sync_at: str | None = None
    reclaimed_bytes: int = 0
    deduplicated_count: int = 0


class UserSettings(BaseModel):
    active_vault: str | None = None
    recent_vaults: list[str] = Field(default_factory=list)
    window_width: int = 1360
    window_height: int = 860


class ActionType(StrEnum):
    CREATE_HARDLINK = "create_hardlink"
    CREATE_SYMLINK = "create_symlink"
    CREATE_DIR_SYMLINK = "create_dir_symlink"
    CREATE_JUNCTION = "create_junction"
    UPDATE_CONFIG = "update_config"
    SET_ENV_VAR = "set_env_var"
    SKIP_UP_TO_DATE = "skip_up_to_date"
    PRUNE_STALE = "prune_stale"
    REPAIR_LINK = "repair_link"
    CONFLICT = "conflict"
    MISSING_SOURCE = "missing_source"
    ERROR = "error"


class PlanAction(BaseModel):
    id: str = Field(default_factory=lambda: new_id("act"))
    action: ActionType
    source: str = ""
    target: str
    app_id: str | None = None
    owner_id: str = ""
    link_kind: str = ""
    reason: str = ""
    size_bytes: int = 0
    config_preview: str | None = None
    env_name: str | None = None
    env_value: str | None = None


class SyncPlan(BaseModel):
    vault_root: str
    generated_at: str = Field(default_factory=lambda: datetime.now(UTC).isoformat())
    actions: list[PlanAction] = Field(default_factory=list)
    summary: dict[str, int] = Field(default_factory=dict)


class ActionResult(BaseModel):
    action_id: str
    action: ActionType
    target: str
    success: bool
    message: str = ""


class SyncResult(BaseModel):
    executed_at: str = Field(default_factory=lambda: datetime.now(UTC).isoformat())
    dry_run: bool = False
    restore_point_id: str | None = None
    results: list[ActionResult] = Field(default_factory=list)
    succeeded: int = 0
    failed: int = 0
    skipped: int = 0
