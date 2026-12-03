"""Tests for vault ingestion / adoption and SHA-256 duplicate collapsing."""

from __future__ import annotations

from pathlib import Path

from model_mapper.config.store import load_manifest, load_state
from model_mapper.core.ingest import IngestItemRequest, execute_ingest, scan_for_ingest
from model_mapper.core.ntfs import inspect_path, set_readonly
from model_mapper.core.vault import init_vault


def test_ingest_move_link_back_and_deduplicate(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("MODEL_MAPPER_CONFIG_DIR", str(tmp_path / "cfg"))
    vault_root = tmp_path / "vault"
    manifest = init_vault(vault_root)

    # Simulate two apps having duplicate copies of the exact same model + one unique GGUF
    app_a = tmp_path / "apps" / "app_a" / "models" / "loras"
    app_b = tmp_path / "apps" / "app_b" / "models" / "Lora"
    app_a.mkdir(parents=True)
    app_b.mkdir(parents=True)

    payload = b"identical-lora-weights-" * 200
    file_a = app_a / "anime_style.safetensors"
    file_b = app_b / "anime_style_copy.safetensors"
    gguf_a = app_a / "mistral-7b.gguf"
    file_a.write_bytes(payload)
    file_b.write_bytes(payload)
    gguf_a.write_bytes(b"unique-gguf-data")

    candidates = scan_for_ingest(tmp_path / "apps", manifest)
    assert len(candidates) == 3

    by_name = {c.name: c for c in candidates}
    assert by_name["mistral-7b.gguf"].suggested_category == "gguf"
    assert by_name["anime_style.safetensors"].suggested_category == "loras"
    # Exactly one of the two identical lora files should be flagged as duplicate_of the other
    dup_flags = [by_name["anime_style.safetensors"].duplicate_of, by_name["anime_style_copy.safetensors"].duplicate_of]
    assert sum(1 for d in dup_flags if d is not None) == 1

    state = load_state(vault_root)
    reqs = [
        IngestItemRequest(
            source_path=c.path,
            vault_category=c.suggested_category,
            link_back=True,
            record_mapping=True,
        )
        for c in candidates
    ]
    results = execute_ingest(reqs, manifest, state)
    assert all(r.success for r in results)
    assert sum(1 for r in results if r.deduplicated) == 1

    # Only ONE master copy of the duplicate lora should exist in vault/loras!
    vault_loras = list((vault_root / "loras").glob("*.safetensors"))
    assert len(vault_loras) == 1
    master_lora = vault_loras[0]

    # Both app_a and app_b paths must now be hardlinks pointing to the SAME master file
    insp_a = inspect_path(file_a, expected_source=master_lora)
    insp_b = inspect_path(file_b, expected_source=master_lora)
    assert insp_a.kind == "hardlink" and insp_a.matches_source
    assert insp_b.kind == "hardlink" and insp_b.matches_source

    # Manifest should have recorded the explicit mappings
    reloaded = load_manifest(vault_root)
    assert len(reloaded.mappings) == 3

    # Clear read-only for cleanup
    for p in vault_root.rglob("*"):
        if p.is_file():
            set_readonly(p, False)
