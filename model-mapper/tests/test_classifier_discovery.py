"""Tests for model family/variant/quant classification, vault grouping/organization, and PC discovery."""

from __future__ import annotations

import json
from pathlib import Path

from model_mapper.config.store import load_state
from model_mapper.core.discovery import (
    CentralizeItemRequest,
    centralize_models,
    scan_computer_for_models,
)
from model_mapper.core.ntfs import inspect_path, is_junction, set_readonly
from model_mapper.core.vault import (
    execute_vault_organization,
    init_vault,
    plan_vault_organization,
    scan_vault_grouped,
)


def _create_hf_bundle(folder: Path, shards: int, config: dict | None = None, payload: bytes = b"shard-data") -> None:
    folder.mkdir(parents=True, exist_ok=True)
    if config is not None:
        (folder / "config.json").write_text(json.dumps(config), encoding="utf-8")
    for i in range(1, shards + 1):
        (folder / f"model-{i:05d}-of-{shards:05d}.safetensors").write_bytes(payload + bytes([i]))


def test_grouped_vault_families_variants_quants_and_organization(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("MODEL_MAPPER_CONFIG_DIR", str(tmp_path / "cfg"))
    vault_root = tmp_path / "vault"
    manifest = init_vault(vault_root)

    # Recreate exact layout from user screenshot: loose sharded HF repos in vault root!
    _create_hf_bundle(
        vault_root / "gpt-oss-120b",
        shards=4,
        config={"model_type": "gpt_oss", "quantization_config": {"quant_method": "mxfp4"}},
    )
    _create_hf_bundle(
        vault_root / "Qwen3-4B-Instruct-2507",
        shards=3,
        config={"model_type": "qwen3", "torch_dtype": "bfloat16"},
    )
    _create_hf_bundle(
        vault_root / "Qwen3-Coder-30B-A3B-FP8",
        shards=4,
        config={"model_type": "qwen3", "quantization_config": {"quant_method": "fp8"}},
    )
    # Plus a GGUF variant in the same Qwen3 family
    (vault_root / "gguf" / "Qwen3-8B-Q4_K_M.gguf").write_bytes(b"gguf-bytes-qwen3")

    grouped = scan_vault_grouped(manifest)
    # 4 logical model variants (NOT 12 flat shard rows!)
    assert len(grouped["units"]) == 4
    assert grouped["unorganized_count"] == 3

    by_family = {f["family"]: f for f in grouped["families"]}
    assert "Qwen" in by_family
    assert "GPT-OSS" in by_family
    # Alphabetical family ordering: GPT-OSS comes before Qwen
    fam_names = [f["family"] for f in grouped["families"]]
    assert fam_names == sorted(fam_names, key=str.lower)

    assert by_family["Qwen"]["variant_count"] == 3
    # Quants ordered GREATEST -> LEAST: BF16 > FP8 > Q4_K_M
    assert by_family["Qwen"]["quants"] == ["BF16", "FP8", "Q4_K_M"]

    gpt_variant = by_family["GPT-OSS"]["variants"][0]
    assert gpt_variant["quant"] == "MXFP4"
    assert gpt_variant["quant_source"] == "config.json"
    assert gpt_variant["shard_count"] == 4
    assert gpt_variant["is_bundle"] is True

    # Plan & execute auto-organization of the 3 loose root bundles
    moves = plan_vault_organization(manifest)
    assert len(moves) == 3
    state = load_state(vault_root)
    org_res = execute_vault_organization(manifest, state)
    assert all(r["success"] for r in org_res)
    assert (vault_root / "llm" / "safetensors" / "GPT-OSS" / "gpt-oss-120b").is_dir()
    assert (vault_root / "llm" / "safetensors" / "Qwen" / "Qwen3-Coder-30B-A3B-FP8").is_dir()

    grouped_after = scan_vault_grouped(manifest)
    assert grouped_after["unorganized_count"] == 0


def test_unified_qwen_versions_variant_buckets_and_canonical_quant_order(tmp_path: Path, monkeypatch) -> None:
    from model_mapper.core.classifier import QUANT_ORDER, quant_rank

    # Verify canonical greatest-to-least quant precision order strictly increases in rank
    ranks = [quant_rank(q) for q in QUANT_ORDER]
    assert ranks == sorted(ranks)
    assert quant_rank("FP32") < quant_rank("BF16") < quant_rank("FP16") < quant_rank("FP8")
    assert quant_rank("FP8") < quant_rank("Q8_0") < quant_rank("Q6_K") < quant_rank("NVFP4") < quant_rank("MXFP4")
    assert quant_rank("MXFP4") < quant_rank("Q4_K_M") < quant_rank("AWQ") < quant_rank("BitNet b1.58") < quant_rank("IQ1_S")

    monkeypatch.setenv("MODEL_MAPPER_CONFIG_DIR", str(tmp_path / "cfg"))
    vault_root = tmp_path / "vault"
    manifest = init_vault(vault_root)

    # Scattered Qwen versions + multi-quant variants + Gemma4 should collapse cleanly
    _create_hf_bundle(vault_root / "llm" / "safetensors" / "Qwen" / "Qwen2.5-14B-BF16", shards=1, config={"model_type": "qwen2", "torch_dtype": "bfloat16"})
    _create_hf_bundle(vault_root / "llm" / "safetensors" / "Qwen" / "Qwen3-5-Moe-FP8", shards=1, config={"model_type": "qwen3_5_moe", "quantization_config": {"quant_method": "fp8"}})
    (vault_root / "gguf" / "Qwen" / "Qwen3.5-4B-Q4_K_M.gguf").parent.mkdir(parents=True, exist_ok=True)
    (vault_root / "gguf" / "Qwen" / "Qwen3.5-4B-Q4_K_M.gguf").write_bytes(b"q4")
    (vault_root / "gguf" / "Qwen" / "Qwen3.5-4B-Q8_0.gguf").write_bytes(b"q8")
    _create_hf_bundle(vault_root / "llm" / "safetensors" / "Gemma" / "Gemma4-Unified", shards=1, config={"model_type": "gemma4", "torch_dtype": "bfloat16"})

    grouped = scan_vault_grouped(manifest)
    fam_names = [f["family"] for f in grouped["families"]]
    assert fam_names == ["Gemma", "Qwen"]  # Strictly alphabetical, NO fragmented Qwen3-5 / Qwen2.5 / Qwen!

    qwen = grouped["families"][1]
    ver_names = [v["model_version"] for v in qwen["versions"]]
    assert ver_names == ["Qwen 2.5", "Qwen 3.5"]

    q35 = qwen["versions"][1]
    vb_map = {vb["variant_group"]: vb for vb in q35["variant_groups"]}
    assert "Qwen3.5-4B" in vb_map
    # Under Qwen3.5-4B, Q8_0 MUST come before Q4_K_M (greatest -> least)!
    assert [it["quant"] for it in vb_map["Qwen3.5-4B"]["items"]] == ["Q8_0", "Q4_K_M"]


def test_discovery_duplicate_flagging_projection_and_bundle_centralization(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("MODEL_MAPPER_CONFIG_DIR", str(tmp_path / "cfg"))
    vault_root = tmp_path / "vault"
    manifest = init_vault(vault_root)

    # Seed one existing HF model in vault
    existing_payload = b"existing-qwen-weights-" * 50
    _create_hf_bundle(
        vault_root / "llm" / "safetensors" / "Qwen3" / "Qwen3-4B-Instruct-2507",
        shards=2,
        config={"model_type": "qwen3", "torch_dtype": "bfloat16"},
        payload=existing_payload,
    )

    # External scattered location has:
    #  1) Exact duplicate of vault's Qwen3-4B-Instruct-2507
    #  2) Brand-new sharded model Llama-3.1-8B-Instruct-FP8
    #  3) Brand-new GGUF file DeepSeek-R1-Distill-Qwen-14B-Q6_K.gguf
    ext_root = tmp_path / "external_pc"
    dup_qwen = ext_root / "old_downloads" / "Qwen3-4B-Instruct-2507"
    _create_hf_bundle(
        dup_qwen,
        shards=2,
        config={"model_type": "qwen3", "torch_dtype": "bfloat16"},
        payload=existing_payload,
    )
    new_llama = ext_root / "hf_downloads" / "Llama-3.1-8B-Instruct-FP8"
    _create_hf_bundle(
        new_llama,
        shards=2,
        config={"model_type": "llama", "quantization_config": {"quant_method": "fp8"}},
        payload=b"llama-unique-weights-" * 50,
    )
    new_gguf = ext_root / "lmstudio" / "DeepSeek-R1-14B-Q6_K.gguf"
    new_gguf.parent.mkdir(parents=True, exist_ok=True)
    new_gguf.write_bytes(b"deepseek-gguf-unique-" * 50)

    report = scan_computer_for_models(
        manifest=manifest,
        mode="custom",
        custom_dirs=[str(ext_root)],
        min_size_mb=0.0,
    )

    assert report.summary["total_discovered"] == 3
    assert report.summary["duplicate_count"] == 1
    assert report.summary["new_count"] == 2
    assert len(report.origins) == 1
    assert len(report.projections) >= 1

    by_name = {i.name: i for i in report.items}
    assert by_name["Qwen3-4B-Instruct-2507"].review_status == "duplicate_vault"
    assert by_name["Llama-3.1-8B-Instruct-FP8"].review_status == "new"
    assert by_name["Llama-3.1-8B-Instruct-FP8"].quant == "FP8"
    assert by_name["DeepSeek-R1-14B-Q6_K.gguf"].quant == "Q6_K"
    assert by_name["DeepSeek-R1-14B-Q6_K.gguf"].family == "DeepSeek"

    # Centralize all 3 items
    state = load_state(vault_root)
    reqs = [
        CentralizeItemRequest(
            path=it.path,
            is_bundle=it.is_bundle,
            vault_category=it.suggested_category,
            target_rel_path=it.suggested_vault_rel,
            action="pull_and_link",
            duplicate_of=it.duplicate_of,
        )
        for it in report.items
    ]
    res = centralize_models(reqs, manifest, state)
    assert all(r.success for r in res)
    assert sum(1 for r in res if r.deduplicated) == 1

    # Duplicate folder is now a Junction pointing to vault master!
    assert is_junction(dup_qwen)
    # New Llama folder moved into structured vault and replaced with Junction!
    vault_llama = vault_root / "llm" / "safetensors" / "Llama" / "Llama-3.1-8B-Instruct-FP8"
    assert vault_llama.is_dir()
    assert is_junction(new_llama)
    # New GGUF moved into structured gguf/DeepSeek/ and hardlinked back!
    vault_gguf = vault_root / "gguf" / "DeepSeek" / "DeepSeek-R1-14B-Q6_K.gguf"
    assert vault_gguf.is_file()
    insp = inspect_path(new_gguf, expected_source=vault_gguf)
    assert insp.kind == "hardlink" and insp.matches_source

    # Clean read-only flags for pytest teardown
    for p in vault_root.rglob("*"):
        if p.is_file():
            set_readonly(p, False)


def test_hf_taxonomy_readme_frontmatter_moe_and_logs_api(tmp_path: Path, monkeypatch) -> None:
    from fastapi.testclient import TestClient

    from model_mapper.api.app import create_app

    monkeypatch.setenv("MODEL_MAPPER_CONFIG_DIR", str(tmp_path / "cfg"))
    vault_root = tmp_path / "vault"
    manifest = init_vault(vault_root)

    # Create an HF model folder with full README.md YAML frontmatter + MoE config.json
    model_dir = vault_root / "llm" / "safetensors" / "Qwen3" / "Qwen3-Coder-30B-A3B-FP8"
    _create_hf_bundle(
        model_dir,
        shards=2,
        config={
            "model_type": "qwen3_moe",
            "architectures": ["Qwen3MoeForCausalLM"],
            "num_experts": 128,
            "quantization_config": {"quant_method": "fp8"},
        },
    )
    (model_dir / "README.md").write_text(
        """---
pipeline_tag: text-generation
library_name: transformers
license: apache-2.0
language:
  - en
  - zh
base_model: Qwen/Qwen3-Coder-30B-A3B-Instruct
base_model_relation: quantized
---
# Model Card
""",
        encoding="utf-8",
    )

    grouped = scan_vault_grouped(manifest)
    u = grouped["units"][0]
    assert u["task"] == "text-generation"
    assert u["task_domain"] == "Natural Language Processing"
    assert "Transformers" in u["libraries"]
    assert "Safetensors" in u["libraries"]
    assert u["model_tree"] == "Quantizations"
    assert u["license"] == "apache-2.0"
    assert set(u["languages"]) == {"English", "Chinese"}
    assert "Mixture of Experts" in u["misc_tags"]
    assert "8-bit precision" in u["misc_tags"]
    assert "vLLM" in u["compatible_apps"]

    # Verify taxonomy & verbose logging endpoints
    from model_mapper.core.bento_bridge import DEFAULT_BENTO_PORT, auth_headers

    client = TestClient(create_app(), base_url=f"http://127.0.0.1:{DEFAULT_BENTO_PORT}")
    tax = client.get("/api/taxonomy").json()
    assert "Multimodal" in tax["task_domains"]
    assert "Transformers" in tax["libraries"]

    logs_res = client.get("/api/logs").json()
    assert logs_res["verbose"] is True
    assert len(logs_res["entries"]) >= 1

    toggled = client.post("/api/logs/verbose", json={"verbose": False}, headers=auth_headers()).json()
    assert toggled["verbose"] is False
    client.post("/api/logs/verbose", json={"verbose": True}, headers=auth_headers())


def test_discovery_notes_real_app_installations(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("MODEL_MAPPER_CONFIG_DIR", str(tmp_path / "cfg"))
    vault_root = tmp_path / "vault"
    manifest = init_vault(vault_root)

    # Simulate a real ComfyUI install in a custom REPOS folder with a checkpoint inside
    comfy_dir = tmp_path / "REPOS" / "ComfyUI"
    (comfy_dir / "models" / "checkpoints").mkdir(parents=True)
    (comfy_dir / "main.py").write_text("# comfy entry", encoding="utf-8")
    (comfy_dir / "extra_model_paths.yaml.example").write_text("# example", encoding="utf-8")
    (comfy_dir / "models" / "checkpoints" / "sdxl-base.safetensors").write_bytes(b"sdxl-weights")

    report = scan_computer_for_models(
        manifest=manifest,
        mode="custom",
        custom_dirs=[str(tmp_path / "REPOS")],
        min_size_mb=0.0,
    )
    assert len(report.discovered_apps) == 1
    app_d = report.discovered_apps[0]
    assert app_d.adapter == "comfyui"
    assert app_d.root_path.lower().endswith("comfyui")
    assert app_d.model_count == 1
    assert app_d.already_configured is False
    assert report.items[0].detected_app_name == "ComfyUI"
