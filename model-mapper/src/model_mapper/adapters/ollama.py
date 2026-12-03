"""Ollama adapter: inspect/adopt Ollama GGUF blobs, Modelfile import bridge, and OLLAMA_MODELS."""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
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


def inspect_ollama_models(models_root: str | Path) -> list[dict[str, Any]]:
    """
    Parse Ollama's manifests/ and blobs/ directories to discover installed models
    and locate their underlying GGUF weight blob (application/vnd.ollama.image.model).
    """
    root = Path(models_root)
    manifests_dir = root / "manifests"
    blobs_dir = root / "blobs"
    if not manifests_dir.is_dir():
        return []

    discovered: list[dict[str, Any]] = []
    for manifest_file in manifests_dir.rglob("*"):
        if not manifest_file.is_file():
            continue
        try:
            data = json.loads(manifest_file.read_text(encoding="utf-8"))
        except Exception:
            continue
        layers = data.get("layers")
        if not isinstance(layers, list):
            continue

        model_layer = None
        for layer in layers:
            if isinstance(layer, dict) and layer.get("mediaType") == "application/vnd.ollama.image.model":
                model_layer = layer
                break
        if not model_layer:
            continue

        digest = str(model_layer.get("digest", ""))
        blob_name = digest.replace(":", "-")
        blob_path = blobs_dir / blob_name
        rel_parts = manifest_file.relative_to(manifests_dir).parts
        # Typical layout: registry.ollama.ai / library / llama3 / latest
        if len(rel_parts) >= 3:
            model_name = f"{rel_parts[-2]}:{rel_parts[-1]}"
            if rel_parts[-3] != "library":
                model_name = f"{rel_parts[-3]}/{model_name}"
        else:
            model_name = "/".join(rel_parts)

        safe_filename = re.sub(r"[^a-zA-Z0-9._-]+", "-", model_name).strip("-") + ".gguf"
        discovered.append(
            {
                "model_name": model_name,
                "suggested_filename": safe_filename,
                "digest": digest,
                "blob_path": str(blob_path),
                "blob_exists": blob_path.exists(),
                "size_bytes": int(model_layer.get("size") or (blob_path.stat().st_size if blob_path.exists() else 0)),
                "manifest_path": str(manifest_file),
            }
        )

    discovered.sort(key=lambda x: x["model_name"].lower())
    return discovered


def generate_modelfile(gguf_path: str | Path, template: str | None = None, system: str | None = None) -> str:
    lines = [f'FROM "{normalize_win_path(gguf_path)}"']
    if system:
        lines.append(f'SYSTEM """{system}"""')
    if template:
        lines.append(f'TEMPLATE """{template}"""')
    return "\n".join(lines) + "\n"


def import_gguf_to_ollama(
    gguf_path: str | Path,
    model_name: str,
    vault_root: str | Path,
    execute: bool = False,
) -> dict[str, Any]:
    """Generate a Modelfile for a vault GGUF and optionally invoke `ollama create`."""
    safe_name = re.sub(r"[^a-zA-Z0-9._-]+", "-", model_name)
    modelfile_dir = Path(vault_root) / ".ollama-modelfiles"
    modelfile_dir.mkdir(parents=True, exist_ok=True)
    modelfile_path = modelfile_dir / f"{safe_name}.Modelfile"
    content = generate_modelfile(gguf_path)
    modelfile_path.write_text(content, encoding="utf-8")

    result: dict[str, Any] = {
        "model_name": model_name,
        "modelfile_path": str(modelfile_path),
        "modelfile_content": content,
        "command": f'ollama create "{model_name}" -f "{modelfile_path}"',
        "executed": False,
        "success": True,
        "output": "",
    }

    if execute:
        ollama_bin = shutil.which("ollama")
        if not ollama_bin:
            result["success"] = False
            result["output"] = "ollama executable not found on PATH."
            return result
        proc = subprocess.run(
            [ollama_bin, "create", model_name, "-f", str(modelfile_path)],
            capture_output=True,
            text=True,
            timeout=600,
        )
        result["executed"] = True
        result["success"] = proc.returncode == 0
        result["output"] = (proc.stdout + "\n" + proc.stderr).strip()

    return result


class OllamaAdapter(BaseAdapter):
    adapter_type = AdapterType.OLLAMA
    display_name = "Ollama"
    description = (
        "Inspects Ollama blobs/manifests to link or adopt GGUFs into your vault without "
        "duplication, generates Modelfiles to register vault GGUFs, and optionally manages OLLAMA_MODELS."
    )
    category = "llm"
    default_options = {
        "manage_ollama_models_env": False,
    }

    def detect_default_paths(self) -> list[str]:
        candidates = []
        env_val = get_user_env_var("OLLAMA_MODELS")
        if env_val:
            candidates.append(Path(env_val))
        candidates.append(Path.home() / ".ollama" / "models")
        found = []
        seen = set()
        for c in candidates:
            norm = os.path.normcase(str(c))
            if norm not in seen and c.is_dir():
                seen.add(norm)
                found.append(str(c))
        return found

    def plan_adapter_actions(self, app: AppProfile, manifest: Manifest) -> list[PlanAction]:
        if not app.options.get("manage_ollama_models_env", False):
            return []
        desired = normalize_win_path(app.root_path)
        current = get_user_env_var("OLLAMA_MODELS")
        if current and os.path.normcase(normalize_win_path(current)) == os.path.normcase(desired):
            return [
                PlanAction(
                    action=ActionType.SKIP_UP_TO_DATE,
                    source=desired,
                    target="ENV:OLLAMA_MODELS",
                    app_id=app.id,
                    owner_id=f"adapter:{app.id}:ollama_models_env",
                    link_kind="env",
                    env_name="OLLAMA_MODELS",
                    env_value=desired,
                    reason="OLLAMA_MODELS already matches configured path",
                )
            ]
        return [
            PlanAction(
                action=ActionType.SET_ENV_VAR,
                source=desired,
                target="ENV:OLLAMA_MODELS",
                app_id=app.id,
                owner_id=f"adapter:{app.id}:ollama_models_env",
                link_kind="env",
                env_name="OLLAMA_MODELS",
                env_value=desired,
                reason=f"Set Windows user environment variable OLLAMA_MODELS={desired}",
            )
        ]

    def execute_adapter_action(self, action: PlanAction, app: AppProfile, manifest: Manifest) -> str:
        if action.action == ActionType.SET_ENV_VAR and action.env_name and action.env_value:
            Path(action.env_value).mkdir(parents=True, exist_ok=True)
            set_user_env_var(action.env_name, action.env_value)
            return f"Set {action.env_name}={action.env_value}"
        raise NotImplementedError(f"Unsupported action {action.action}")

    def inspect_status(self, app: AppProfile, manifest: Manifest) -> dict[str, Any]:
        models = inspect_ollama_models(app.root_path)
        return {
            "root_exists": os.path.isdir(app.root_path),
            "ollama_cli_found": shutil.which("ollama") is not None,
            "ollama_models_env": get_user_env_var("OLLAMA_MODELS"),
            "discovered_models": models,
        }


register_adapter(OllamaAdapter())
