"""Unit tests for all first-class application adapters."""

from __future__ import annotations

import json
from pathlib import Path

import yaml

from model_mapper.adapters import get_adapter
from model_mapper.adapters.comfyui import build_comfy_section, render_extra_model_paths
from model_mapper.adapters.ollama import import_gguf_to_ollama, inspect_ollama_models
from model_mapper.config.models import AdapterType, AppProfile, MappingRule, RuleMode
from model_mapper.core.vault import init_vault


def test_comfyui_non_destructive_yaml_merge(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("MODEL_MAPPER_CONFIG_DIR", str(tmp_path / "cfg"))
    manifest = init_vault(tmp_path / "vault")
    app = AppProfile(name="ComfyUI", adapter=AdapterType.COMFYUI, root_path=str(tmp_path / "comfy"))

    existing = """
my_custom_section:
  base_path: C:/OldModels/
  checkpoints: ckpts/
"""
    section = build_comfy_section(manifest, app)
    rendered = render_extra_model_paths(existing, "model_mapper_vault", section)
    parsed = yaml.safe_load(rendered)

    assert "my_custom_section" in parsed
    assert parsed["my_custom_section"]["base_path"] == "C:/OldModels/"
    assert "model_mapper_vault" in parsed
    assert "diffusion/flux/" in parsed["model_mapper_vault"]["diffusion_models"]
    assert "diffusion/video/" in parsed["model_mapper_vault"]["diffusion_models"]


def test_lmstudio_publisher_repo_layout(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("MODEL_MAPPER_CONFIG_DIR", str(tmp_path / "cfg"))
    init_vault(tmp_path / "vault")
    lm_root = tmp_path / "lmstudio" / "models"
    app = AppProfile(
        name="LM Studio",
        adapter=AdapterType.LMSTUDIO,
        root_path=str(lm_root),
        options={"default_publisher": "local"},
    )
    adapter = get_adapter(AdapterType.LMSTUDIO)
    rule = MappingRule(app_id=app.id, source_category="gguf", glob="**/*.gguf", mode=RuleMode.FILES)
    src_root = tmp_path / "vault" / "gguf"

    # 1. Flat file in gguf/ -> local/<stem>/<file>.gguf
    flat_dst = adapter.format_rule_target(app, rule, src_root / "llama3-8b.gguf", src_root)
    assert flat_dst == lm_root / "local" / "llama3-8b" / "llama3-8b.gguf"

    # 2. Single subfolder gguf/<repo>/<file>.gguf -> local/<repo>/<file>.gguf
    repo_dst = adapter.format_rule_target(app, rule, src_root / "Qwen2.5-7B" / "q4.gguf", src_root)
    assert repo_dst == lm_root / "local" / "Qwen2.5-7B" / "q4.gguf"

    # 3. Full gguf/<publisher>/<repo>/<file>.gguf -> preserved as-is
    full_dst = adapter.format_rule_target(
        app, rule, src_root / "bartowski" / "Llama-3.1-8B-GGUF" / "q4_k_m.gguf", src_root
    )
    assert full_dst == lm_root / "bartowski" / "Llama-3.1-8B-GGUF" / "q4_k_m.gguf"


def test_ollama_blob_inspection_and_modelfile(tmp_path: Path) -> None:
    ollama_root = tmp_path / "ollama_models"
    blob_dir = ollama_root / "blobs"
    man_dir = ollama_root / "manifests" / "registry.ollama.ai" / "library" / "qwen2.5"
    blob_dir.mkdir(parents=True)
    man_dir.mkdir(parents=True)

    digest = "sha256:abcdef123456"
    blob_file = blob_dir / "sha256-abcdef123456"
    blob_file.write_bytes(b"fake-gguf-blob")

    (man_dir / "7b").write_text(
        json.dumps(
            {
                "layers": [
                    {
                        "mediaType": "application/vnd.ollama.image.model",
                        "digest": digest,
                        "size": 14,
                    }
                ]
            }
        ),
        encoding="utf-8",
    )

    discovered = inspect_ollama_models(ollama_root)
    assert len(discovered) == 1
    assert discovered[0]["model_name"] == "qwen2.5:7b"
    assert discovered[0]["suggested_filename"] == "qwen2.5-7b.gguf"
    assert discovered[0]["blob_exists"] is True

    vault_gguf = tmp_path / "vault" / "gguf" / "my-model.gguf"
    vault_gguf.parent.mkdir(parents=True)
    vault_gguf.write_bytes(b"gguf")
    res = import_gguf_to_ollama(vault_gguf, "my-local:q4", tmp_path / "vault", execute=False)
    assert Path(res["modelfile_path"]).exists()
    assert "FROM " in res["modelfile_content"]
    assert "ollama create" in res["command"]


def test_sd_webui_default_rules(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("MODEL_MAPPER_CONFIG_DIR", str(tmp_path / "cfg"))
    manifest = init_vault(tmp_path / "vault")
    adapter = get_adapter(AdapterType.SD_WEBUI)

    forge_app = AppProfile(
        name="Forge",
        adapter=AdapterType.SD_WEBUI,
        root_path=str(tmp_path / "forge"),
        options={"variant": "forge"},
    )
    rules = adapter.default_rules(forge_app, manifest)
    assert len(rules) >= 6
    assert any(r.target_subpath == "models/Lora" and r.mode == RuleMode.FOLDER_JUNCTION for r in rules)
