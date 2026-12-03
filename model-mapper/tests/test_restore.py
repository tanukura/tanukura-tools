"""Tests for automatic & manual Restore Points and one-click revert (configs, links, moves)."""

from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from model_mapper.api.app import create_app
from model_mapper.config.models import AdapterType, AppProfile, ExplicitMapping
from model_mapper.config.store import load_state, save_manifest
from model_mapper.core.executor import execute_sync_plan
from model_mapper.core.ntfs import set_readonly
from model_mapper.core.planner import build_sync_plan
from model_mapper.core.restore import (
    get_restore_point_details,
    list_restore_points,
    revert_restore_point,
)
from model_mapper.core.vault import execute_vault_organization, init_vault


def test_sync_restore_point_reverts_comfyui_config_and_links(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("MODEL_MAPPER_CONFIG_DIR", str(tmp_path / "cfg"))
    vault_root = tmp_path / "vault"
    manifest = init_vault(vault_root)

    # Seed a vault model
    flux = vault_root / "diffusion" / "flux" / "flux1-dev.safetensors"
    flux.write_bytes(b"flux-master-bytes")

    # Seed an existing ComfyUI extra_model_paths.yaml with custom user content
    comfy_dir = tmp_path / "ComfyUI"
    comfy_dir.mkdir(parents=True)
    cfg_path = comfy_dir / "extra_model_paths.yaml"
    original_yaml = "user_custom:\n  base_path: C:/MyOldModels/\n  checkpoints: ckpts/\n"
    cfg_path.write_text(original_yaml, encoding="utf-8")

    comfy_app = AppProfile(name="ComfyUI", adapter=AdapterType.COMFYUI, root_path=str(comfy_dir))
    manifest.apps.append(comfy_app)
    pinned_link = comfy_dir / "models" / "unet" / "flux1-dev.safetensors"
    manifest.mappings.append(
        ExplicitMapping(
            app_id=comfy_app.id,
            source="diffusion/flux/flux1-dev.safetensors",
            target=str(pinned_link),
        )
    )
    save_manifest(manifest)

    # Execute sync -> modifies extra_model_paths.yaml + creates hardlink + creates auto Restore Point!
    state = load_state(vault_root)
    plan = build_sync_plan(manifest, state)
    sync_res = execute_sync_plan(manifest, state, plan)
    assert sync_res.failed == 0
    assert sync_res.restore_point_id is not None
    assert "model_mapper_vault" in cfg_path.read_text(encoding="utf-8")
    assert pinned_link.exists()

    # Verify snapshot details expose original config content
    details = get_restore_point_details(vault_root, sync_res.restore_point_id)
    assert details is not None
    assert len(details["config_previews"]) == 1
    assert details["config_previews"][0]["before_content"] == original_yaml

    # Dry-run revert does not change disk
    preview = revert_restore_point(vault_root, sync_res.restore_point_id, dry_run=True)
    assert preview["failed"] == 0
    assert "model_mapper_vault" in cfg_path.read_text(encoding="utf-8")

    # Actual revert restores EXACT original extra_model_paths.yaml AND removes created hardlink
    rev = revert_restore_point(vault_root, sync_res.restore_point_id, dry_run=False)
    assert rev["failed"] == 0
    assert cfg_path.read_text(encoding="utf-8") == original_yaml
    assert not pinned_link.exists()
    # Master vault file MUST still exist untouched!
    assert flux.exists()
    assert flux.read_bytes() == b"flux-master-bytes"

    set_readonly(flux, False)


def test_organize_restore_point_moves_model_back_and_api_routes(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("MODEL_MAPPER_CONFIG_DIR", str(tmp_path / "cfg"))
    vault_root = tmp_path / "vault"
    manifest = init_vault(vault_root)

    loose = vault_root / "Qwen3-4B-Q4_K_M.gguf"
    loose.write_bytes(b"qwen3-gguf-data")

    state = load_state(vault_root)
    res = execute_vault_organization(manifest, state)
    assert res[0]["success"] is True
    assert not loose.exists()
    organized = vault_root / "gguf" / "Qwen" / "Qwen3-4B-Q4_K_M.gguf"
    assert organized.exists()

    rps = list_restore_points(vault_root)
    assert len(rps) == 1
    assert rps[0].trigger == "organize"

    # Revert via FastAPI endpoint
    from model_mapper.core.bento_bridge import DEFAULT_BENTO_PORT, auth_headers

    client = TestClient(create_app(), base_url=f"http://127.0.0.1:{DEFAULT_BENTO_PORT}")
    r_list = client.get("/api/restore-points")
    assert r_list.status_code == 200
    assert len(r_list.json()["restore_points"]) == 1

    r_rev = client.post(
        f"/api/restore-points/{rps[0].id}/revert",
        json={"dry_run": False},
        headers=auth_headers(),
    )
    assert r_rev.status_code == 200
    assert r_rev.json()["failed"] == 0
    assert loose.exists()
    assert not organized.exists()

    # Manual restore point via API
    r_man = client.post("/api/restore-points", json={"label": "Manual Checkpoint"}, headers=auth_headers())
    assert r_man.status_code == 200
    assert r_man.json()["restore_point"]["trigger"] == "manual"

    set_readonly(loose, False)
