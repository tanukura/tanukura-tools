"""Generic / custom app profile adapter."""

from __future__ import annotations

from model_mapper.adapters.base import BaseAdapter, register_adapter
from model_mapper.config.models import AdapterType


class CustomAppAdapter(BaseAdapter):
    adapter_type = AdapterType.CUSTOM
    display_name = "Custom Application"
    description = (
        "Map vault folders, glob patterns, or individual models into any arbitrary "
        "application directory (vLLM, InvokeAI, Fooocus, custom Python scripts, etc.)."
    )
    category = "generic"
    default_options = {}

    def detect_default_paths(self) -> list[str]:
        return []


register_adapter(CustomAppAdapter())
