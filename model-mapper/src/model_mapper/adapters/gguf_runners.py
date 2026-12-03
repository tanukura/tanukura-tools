"""Adapters for LM Studio and llama.cpp / koboldcpp / GGUF runners."""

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


class LMStudioAdapter(BaseAdapter):
    adapter_type = AdapterType.LMSTUDIO
    display_name = "LM Studio"
    description = (
        "Maps GGUF models into LM Studio's required <publisher>/<repo>/<file>.gguf "
        "directory hierarchy so LM Studio automatically discovers them."
    )
    category = "llm"
    default_options = {
        "default_publisher": "local",
    }

    def detect_default_paths(self) -> list[str]:
        candidates = [
            Path.home() / ".lmstudio" / "models",
            Path.home() / ".cache" / "lm-studio" / "models",
        ]
        return [str(c) for c in candidates if c.is_dir()]

    def default_rules(self, app: AppProfile, manifest: Manifest) -> list[MappingRule]:
        return [
            MappingRule(
                name="GGUF Models -> LM Studio",
                app_id=app.id,
                source_category="gguf",
                glob="**/*.gguf",
                mode=RuleMode.FILES,
                target_subpath="",
                flatten=False,
                link_mode=LinkStrategy.AUTO,
            )
        ]

    def format_rule_target(
        self,
        app: AppProfile,
        rule: MappingRule,
        source_file: Path,
        source_root: Path,
    ) -> Path:
        """
        LM Studio requires at least 2 parent folders under `models/`:
          models/<publisher>/<repo>/<file>.gguf
        - If vault file is already `gguf/<publisher>/<repo>/<file>.gguf` -> preserve directly
        - If vault file is `gguf/<repo>/<file>.gguf` -> `<default_publisher>/<repo>/<file>.gguf`
        - If vault file is `gguf/<file>.gguf` -> `<default_publisher>/<stem>/<file>.gguf`
        """
        base = Path(app.root_path)
        if rule.target_subpath:
            base = base / rule.target_subpath

        default_pub = str(app.options.get("default_publisher") or "local")
        rel = source_file.relative_to(source_root)
        parts = rel.parts

        if len(parts) >= 3:
            return base / rel
        if len(parts) == 2:
            repo_dir, fname = parts[0], parts[1]
            return base / default_pub / repo_dir / fname
        # Single file directly under gguf/
        stem_folder = source_file.stem
        return base / default_pub / stem_folder / source_file.name

    def suggest_category_from_path(self, rel_path: str, filename: str) -> str | None:
        if filename.lower().endswith(".gguf"):
            return "gguf"
        return None


class LlamaCppAdapter(BaseAdapter):
    adapter_type = AdapterType.LLAMACPP
    display_name = "llama.cpp / GGUF Runner"
    description = (
        "Maps GGUF weights into any local runner directory (llama.cpp, koboldcpp, "
        "text-generation-webui, Jan, GPT4All)."
    )
    category = "llm"
    default_options = {
        "flatten": False,
    }

    def detect_default_paths(self) -> list[str]:
        candidates = scan_fixed_drives_for_dirs(
            folder_names=("llama.cpp/models", "llama.cpp", "koboldcpp/models", "koboldcpp"),
            extra_paths=[
                Path.home() / "llama.cpp" / "models",
                Path.home() / "koboldcpp" / "models",
            ],
        )
        return [str(c) for c in candidates]

    def default_rules(self, app: AppProfile, manifest: Manifest) -> list[MappingRule]:
        return [
            MappingRule(
                name="GGUF Models -> Runner",
                app_id=app.id,
                source_category="gguf",
                glob="**/*.gguf",
                mode=RuleMode.FILES,
                target_subpath="",
                flatten=bool(app.options.get("flatten", False)),
                link_mode=LinkStrategy.AUTO,
            )
        ]

    def suggest_category_from_path(self, rel_path: str, filename: str) -> str | None:
        if filename.lower().endswith(".gguf"):
            return "gguf"
        return None


register_adapter(LMStudioAdapter())
register_adapter(LlamaCppAdapter())
