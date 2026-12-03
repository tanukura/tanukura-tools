"""First-class application adapters for LLM and diffusion tools."""

from model_mapper.adapters.base import BaseAdapter, get_adapter, list_adapter_metadata
from model_mapper.adapters import (
    comfyui,
    custom,
    gguf_runners,
    huggingface,
    ollama,
    opensource_apps,
    sd_webui,
)

__all__ = [
    "BaseAdapter",
    "get_adapter",
    "list_adapter_metadata",
    "comfyui",
    "custom",
    "gguf_runners",
    "huggingface",
    "ollama",
    "opensource_apps",
    "sd_webui",
]
