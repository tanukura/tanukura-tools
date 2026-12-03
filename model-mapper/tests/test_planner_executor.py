"""End-to-end tests for declarative sync planning, execution, conflicts, and safe pruning."""

from __future__ import annotations

from pathlib import Path

from model_mapper.config.models import (
    ActionType,
    AdapterType,
    AppProfile,
    ExplicitMapping,
    LinkStrategy,
    MappingRule,
    RuleMode,
)
from model_mapper.config.store import load_state
from model_mapper.core.executor import execute_sync_plan
from model_mapper.core.ntfs import is_readonly, set_readonly
from model_mapper.core.planner import build_sync_plan
from model_mapper.core.vault import init_vault


def test_declarative_sync_idempotency_conflict_and_prune(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("MODEL_MAPPER_CONFIG_DIR", str(tmp_path / "cfg"))
    vault_root = tmp_path / "vault"
    manifest = init_vault(vault_root)

    # Seed models in vault
    gguf_file = vault_root / "gguf" / "qwen2.5-7b.gguf"
    gguf_file.write_bytes(b"gguf-content")
    lora_file = vault_root / "loras" / "style.safetensors"
    lora_file.write_bytes(b"lora-content")
    flux_file = vault_root / "diffusion" / "flux" / "flux1-dev.safetensors"
    flux_file.write_bytes(b"flux-content")

    # Configure apps: llama.cpp (file glob) + Forge (junction) + ComfyUI (extra_model_paths + explicit pin)
    llama_dir = tmp_path / "apps" / "llamacpp" / "models"
    forge_dir = tmp_path / "apps" / "forge"
    comfy_dir = tmp_path / "apps" / "comfyui"
    comfy_dir.mkdir(parents=True)

    llama_app = AppProfile(name="llama.cpp", adapter=AdapterType.LLAMACPP, root_path=str(llama_dir))
    forge_app = AppProfile(name="Forge", adapter=AdapterType.SD_WEBUI, root_path=str(forge_dir))
    comfy_app = AppProfile(name="ComfyUI", adapter=AdapterType.COMFYUI, root_path=str(comfy_dir))
    manifest.apps = [llama_app, forge_app, comfy_app]

    manifest.rules = [
        MappingRule(
            name="GGUF -> llama.cpp",
            app_id=llama_app.id,
            source_category="gguf",
            glob="**/*.gguf",
            mode=RuleMode.FILES,
        ),
        MappingRule(
            name="LoRAs Junction -> Forge",
            app_id=forge_app.id,
            source_category="loras",
            mode=RuleMode.FOLDER_JUNCTION,
            target_subpath="models/Lora",
            link_mode=LinkStrategy.JUNCTION,
        ),
    ]
    explicit_target = comfy_dir / "models" / "unet" / "flux1-dev.safetensors"
    manifest.mappings = [
        ExplicitMapping(
            app_id=comfy_app.id,
            source="diffusion/flux/flux1-dev.safetensors",
            target=str(explicit_target),
        )
    ]

    # Create an unmanaged file in llama_dir to verify prune never touches unmanaged files
    llama_dir.mkdir(parents=True)
    unmanaged = llama_dir / "my-own-file.txt"
    unmanaged.write_text("do not delete", encoding="utf-8")

    # 1. Initial Plan + Execute
    state = load_state(vault_root)
    plan1 = build_sync_plan(manifest, state)
    actions_by_type = {a.action for a in plan1.actions}
    assert ActionType.CREATE_HARDLINK in actions_by_type
    assert ActionType.CREATE_JUNCTION in actions_by_type
    assert ActionType.UPDATE_CONFIG in actions_by_type

    res1 = execute_sync_plan(manifest, state, plan1)
    assert res1.failed == 0
    assert (llama_dir / "qwen2.5-7b.gguf").exists()
    assert (forge_dir / "models" / "Lora" / "style.safetensors").exists()
    assert explicit_target.exists()
    assert (comfy_dir / "extra_model_paths.yaml").exists()
    assert is_readonly(gguf_file)
    assert is_readonly(flux_file)

    # 2. Idempotency check: second plan should have everything SKIP_UP_TO_DATE
    state2 = load_state(vault_root)
    plan2 = build_sync_plan(manifest, state2)
    assert all(a.action == ActionType.SKIP_UP_TO_DATE for a in plan2.actions)

    # 3. Conflict preservation: add an unmanaged real file where a new explicit mapping wants to go
    conflict_src = vault_root / "vae" / "ae.safetensors"
    conflict_src.write_bytes(b"real-vae")
    conflict_dst = comfy_dir / "models" / "vae" / "ae.safetensors"
    conflict_dst.parent.mkdir(parents=True, exist_ok=True)
    conflict_dst.write_bytes(b"user-unmanaged-copy")

    manifest.mappings.append(
        ExplicitMapping(
            app_id=comfy_app.id,
            source="vae/ae.safetensors",
            target=str(conflict_dst),
        )
    )
    plan_conflict = build_sync_plan(manifest, state2)
    conflict_actions = [a for a in plan_conflict.actions if a.action == ActionType.CONFLICT]
    assert len(conflict_actions) == 1
    execute_sync_plan(manifest, state2, plan_conflict, replace_conflicts=False)
    # Unmanaged file must remain untouched!
    assert conflict_dst.read_bytes() == b"user-unmanaged-copy"

    # 4. Safe Prune: remove the explicit flux mapping -> should prune ONLY the managed link
    manifest.mappings = []
    plan_prune = build_sync_plan(manifest, state2, include_prune=True)
    prune_targets = [a.target for a in plan_prune.actions if a.action == ActionType.PRUNE_STALE]
    assert str(explicit_target) in prune_targets

    res_prune = execute_sync_plan(manifest, state2, plan_prune, prune=True)
    assert res_prune.failed == 0
    assert not explicit_target.exists()
    # Master file in vault and unmanaged user file MUST still exist!
    assert flux_file.exists()
    assert unmanaged.exists()

    # Clear read-only before tmp_path cleanup
    for p in (gguf_file, lora_file, flux_file, conflict_src):
        set_readonly(p, False)
