"""Tests for Safetensors header classification and Node-Based One-to-Many Graph mapping."""

from __future__ import annotations

import json
import struct
from pathlib import Path

from fastapi.testclient import TestClient

from model_mapper.api.app import create_app
from model_mapper.config.models import AdapterType, AppProfile
from model_mapper.config.store import load_state, save_manifest
from model_mapper.core.graph import build_graph_state, connect_graph_edge, disconnect_graph_edge
from model_mapper.core.ntfs import inspect_path, set_readonly
from model_mapper.core.safetensors_meta import inspect_safetensors_header
from model_mapper.core.vault import init_vault


def _write_fake_safetensors(path: Path, keys: dict[str, str]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    header = {
        k: {"dtype": dt, "shape": [2, 2], "data_offsets": [0, 8]}
        for k, dt in keys.items()
    }
    raw = json.dumps(header).encode("utf-8")
    with path.open("wb") as f:
        f.write(struct.pack("<Q", len(raw)))
        f.write(raw)
        f.write(b"\x00" * 16)


def test_safetensors_header_distinguishes_diffusion_encoder_lora_vae(tmp_path: Path) -> None:
    dit = tmp_path / "z_image_turbo.safetensors"
    _write_fake_safetensors(
        dit,
        {"cap_embedder.0.weight": "BF16", "noise_refiner.0.weight": "BF16", "final_layer.weight": "BF16"},
    )
    info_dit = inspect_safetensors_header(dit)
    assert info_dit.valid
    assert info_dit.kind == "diffusion_model"
    assert info_dit.suggested_category == "diffusion_models"
    assert info_dit.dominant_dtype == "BF16"

    enc = tmp_path / "qwen_3_4b.safetensors"
    _write_fake_safetensors(
        enc,
        {"model.embed_tokens.weight": "BF16", "model.layers.0.self_attn.q_proj.weight": "BF16"},
    )
    info_enc = inspect_safetensors_header(enc)
    assert info_enc.kind == "text_encoder"
    assert info_enc.suggested_category == "encoders"

    lora = tmp_path / "my_style.safetensors"
    _write_fake_safetensors(lora, {"lora_unet_down_blocks_0.lora_down.weight": "F16"})
    assert inspect_safetensors_header(lora).suggested_category == "loras"

    vae = tmp_path / "ae.safetensors"
    _write_fake_safetensors(vae, {"encoder.conv_in.weight": "BF16", "decoder.conv_out.weight": "BF16"})
    assert inspect_safetensors_header(vae).suggested_category == "vae"


def test_node_graph_one_to_many_connect_and_disconnect(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("MODEL_MAPPER_CONFIG_DIR", str(tmp_path / "cfg"))
    vault_root = tmp_path / "vault"
    manifest = init_vault(vault_root)

    # Seed one diffusion model in vault
    dit_file = vault_root / "diffusion" / "models" / "z_image_turbo_bf16.safetensors"
    _write_fake_safetensors(dit_file, {"cap_embedder.0.weight": "BF16", "final_layer.weight": "BF16"})

    # Add TWO target apps (ComfyUI + Forge)
    comfy_dir = tmp_path / "ComfyUI"
    forge_dir = tmp_path / "Forge"
    comfy_dir.mkdir()
    forge_dir.mkdir()
    comfy_app = AppProfile(name="ComfyUI", adapter=AdapterType.COMFYUI, root_path=str(comfy_dir))
    forge_app = AppProfile(name="Forge", adapter=AdapterType.SD_WEBUI, root_path=str(forge_dir))
    manifest.apps = [comfy_app, forge_app]
    save_manifest(manifest)

    state = load_state(vault_root)
    g0 = build_graph_state(manifest, state)
    assert len(g0["models"]) == 1
    assert len(g0["apps"]) == 2
    model_id = g0["models"][0]["id"]

    # Wire ONE model -> TWO apps (One-to-Many!)
    r1 = connect_graph_edge(manifest, state, model_id, comfy_app.id, "diffusion_models", auto_sync=True)
    r2 = connect_graph_edge(manifest, state, model_id, forge_app.id, "checkpoints", auto_sync=True)
    assert r1["synced"] is True
    assert r2["synced"] is True

    # Confirm BOTH destinations are real NTFS HardLinks (same inode, 0 bytes duplicated!)
    insp1 = inspect_path(r1["target_path"], expected_source=dit_file)
    insp2 = inspect_path(r2["target_path"], expected_source=dit_file)
    assert insp1.kind == "hardlink" and insp1.matches_source and insp1.nlink == 3
    assert insp2.kind == "hardlink" and insp2.matches_source and insp2.nlink == 3

    # Verify /api/graph/state reflects both synced edges
    from model_mapper.core.bento_bridge import DEFAULT_BENTO_PORT

    client = TestClient(create_app(), base_url=f"http://127.0.0.1:{DEFAULT_BENTO_PORT}")
    gs = client.get("/api/graph/state").json()
    assert len(gs["edges"]) == 2
    assert all(e["is_synced"] for e in gs["edges"])

    # Disconnect one edge -> removes link, vault master & other app stay intact
    disc = disconnect_graph_edge(manifest, state, r1["mapping"]["id"], prune_link=True)
    assert disc["removed_link"] is True
    assert not Path(r1["target_path"]).exists()
    assert dit_file.exists()
    assert Path(r2["target_path"]).exists()

    set_readonly(dit_file, False)


def test_node_graph_family_level_and_version_level_wiring(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("MODEL_MAPPER_CONFIG_DIR", str(tmp_path / "cfg"))
    vault_root = tmp_path / "vault"
    manifest = init_vault(vault_root)

    # Seed 2 Qwen GGUF models across 2 versions
    q35_q8 = vault_root / "gguf" / "Qwen" / "Qwen3.5-4B-Q8_0.gguf"
    q35_q4 = vault_root / "gguf" / "Qwen" / "Qwen3.5-4B-Q4_K_M.gguf"
    q25_q4 = vault_root / "gguf" / "Qwen" / "Qwen2.5-7B-Q4_K_M.gguf"
    q35_q8.parent.mkdir(parents=True, exist_ok=True)
    q35_q8.write_bytes(b"q35-q8")
    q35_q4.write_bytes(b"q35-q4")
    q25_q4.write_bytes(b"q25-q4")

    lms_dir = tmp_path / "LMStudio" / "models"
    llama_dir = tmp_path / "LlamaCpp" / "models"
    lms_dir.mkdir(parents=True)
    llama_dir.mkdir(parents=True)

    lms_app = AppProfile(name="LM Studio", adapter=AdapterType.LMSTUDIO, root_path=str(lms_dir))
    llama_app = AppProfile(name="llama.cpp", adapter=AdapterType.LLAMACPP, root_path=str(llama_dir))
    manifest.apps = [lms_app, llama_app]
    save_manifest(manifest)

    state = load_state(vault_root)
    # 1. Wire at FAMILY level: family::Qwen -> LM Studio (maps all 3 Qwen models in one wire!)
    r_fam = connect_graph_edge(
        manifest, state, "family::Qwen", lms_app.id, "gguf_models", auto_sync=True, scope_level="family"
    )
    assert r_fam["synced"] is True
    assert r_fam["model_count"] == 3

    # 2. Wire at VERSION level: version::Qwen::Qwen 3.5 -> llama.cpp (maps only the 2 Qwen 3.5 models!)
    r_ver = connect_graph_edge(
        manifest, state, "version::Qwen::Qwen 3.5", llama_app.id, "models", auto_sync=True, scope_level="version"
    )
    assert r_ver["synced"] is True
    assert r_ver["model_count"] == 2

    # Graph state should aggregate into 2 clean container edges (one family edge, one version edge)!
    gs = build_graph_state(manifest, state)
    assert len(gs["edges"]) == 2
    by_level = {e["source_scope_level"]: e for e in gs["edges"]}
    assert by_level["family"]["model_count"] == 3
    assert by_level["family"]["source_node_id"] == "family::Qwen"
    assert by_level["version"]["model_count"] == 2
    assert by_level["version"]["source_node_id"] == "version::Qwen::Qwen 3.5"

    # Disconnect the entire Family wire in one call -> unlinks all 3 LM Studio links cleanly!
    disc = disconnect_graph_edge(
        manifest, state, mapping_ids=by_level["family"]["mapping_ids"], prune_link=True
    )
    assert disc["deleted_count"] == 3
    assert disc["removed_count"] == 3
    # Vault masters still exist!
    assert q35_q8.exists() and q35_q4.exists() and q25_q4.exists()

    for p in (q35_q8, q35_q4, q25_q4):
        set_readonly(p, False)
