"""Integration tests for the FastAPI REST API."""

from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from model_mapper.api.app import create_app
from model_mapper.core.bento_bridge import DEFAULT_BENTO_PORT, auth_headers
from model_mapper.core.ntfs import set_readonly


def test_api_full_lifecycle(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("MODEL_MAPPER_CONFIG_DIR", str(tmp_path / "cfg"))
    client = TestClient(create_app(), base_url=f"http://127.0.0.1:{DEFAULT_BENTO_PORT}")

    assert client.get("/api/health").status_code == 200

    # 1. Initialize vault
    vault_dir = tmp_path / "vault"
    r = client.post(
        "/api/vault/init",
        json={"root": str(vault_dir), "create_categories": True},
        headers=auth_headers(),
    )
    assert r.status_code == 200
    assert (vault_dir / "model-mapper.yaml").exists()

    # Drop a model in vault
    gguf = vault_dir / "gguf" / "demo.gguf"
    gguf.write_bytes(b"demo-gguf-content")

    # 2. List adapters & create LM Studio app
    ads = client.get("/api/adapters").json()["adapters"]
    assert len(ads) >= 18

    lms_dir = tmp_path / "lmstudio_models"
    r_app = client.post(
        "/api/apps",
        json={
            "name": "LM Studio",
            "adapter": "lmstudio",
            "root_path": str(lms_dir),
            "add_default_rules": True,
        },
        headers=auth_headers(),
    )
    assert r_app.status_code == 200
    assert len(r_app.json()["created_rules"]) == 1

    # 3. Preview & Execute sync
    plan = client.post("/api/sync/plan", json={"include_prune": True}, headers=auth_headers()).json()
    assert len(plan["actions"]) == 1
    assert plan["actions"][0]["action"] == "create_hardlink"

    exec_res = client.post(
        "/api/sync/execute",
        json={"dry_run": False, "prune": True, "replace_conflicts": False},
        headers=auth_headers(),
    ).json()
    assert exec_res["result"]["succeeded"] == 1
    assert exec_res["result"]["failed"] == 0
    assert (lms_dir / "local" / "demo" / "demo.gguf").exists()

    # 4. Vault stats: 1 app = centralized (0 saved, full linked footprint); 2nd app sharing same model = real savings!
    stats = client.get("/api/vault/stats").json()["stats"]
    assert stats["total_models"] == 1
    assert stats["active_links"] == 1
    assert stats["saved_bytes"] == 0
    assert stats["duplication_avoided_bytes"] == 0
    assert stats["reclaimed_bytes"] == 0
    assert stats["linked_footprint_bytes"] == len(b"demo-gguf-content")

    # Add a 2nd app sharing the exact same GGUF -> now duplication_avoided_bytes == len(content)!
    llama_dir = tmp_path / "llamacpp_models"
    r_app2 = client.post(
        "/api/apps",
        json={
            "name": "llama.cpp",
            "adapter": "llamacpp",
            "root_path": str(llama_dir),
            "add_default_rules": True,
        },
        headers=auth_headers(),
    )
    assert r_app2.status_code == 200
    exec_res2 = client.post(
        "/api/sync/execute",
        json={"dry_run": False, "prune": True, "replace_conflicts": False},
        headers=auth_headers(),
    ).json()
    assert exec_res2["result"]["succeeded"] == 1
    stats2 = client.get("/api/vault/stats").json()["stats"]
    assert stats2["duplication_avoided_bytes"] == len(b"demo-gguf-content")
    assert stats2["saved_bytes"] == len(b"demo-gguf-content")
    assert stats2["linked_footprint_bytes"] == 2 * len(b"demo-gguf-content")

    # Deduplicating a duplicate external file via ingest tracks true reclaimed_bytes
    dup_src = tmp_path / "external_dup" / "demo_copy.gguf"
    dup_src.parent.mkdir(parents=True)
    dup_src.write_bytes(b"demo-gguf-content")
    ing = client.post(
        "/api/ingest/execute",
        json={
            "items": [
                {
                    "source_path": str(dup_src),
                    "vault_category": "gguf",
                    "link_back": True,
                    "record_mapping": False,
                }
            ]
        },
        headers=auth_headers(),
    ).json()
    assert ing["results"][0]["deduplicated"] is True
    stats3 = client.get("/api/vault/stats").json()["stats"]
    assert stats3["reclaimed_bytes"] == len(b"demo-gguf-content")
    assert stats3["deduplicated_count"] == 1
    assert stats3["saved_bytes"] >= 2 * len(b"demo-gguf-content")

    # 5. Doctor endpoint
    doc = client.get("/api/doctor").json()
    assert doc["vault_root"] == str(vault_dir.resolve())
    assert len(doc["checks"]) >= 3

    # 6. Auto-organize plan endpoint accepts GET (as called by frontend)
    loose = vault_dir / "loose-qwen3-4b-q4_k_m.gguf"
    loose.write_bytes(b"loose-gguf")
    org_plan = client.get("/api/vault/organize/plan")
    assert org_plan.status_code == 200
    assert len(org_plan.json()["moves"]) == 1

    # Cleanup read-only
    set_readonly(gguf, False)
    set_readonly(loose, False)
