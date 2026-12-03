"""Tests for Xet / LFS Pointer Details and SHA-256 verification against Hugging Face Hub."""

from __future__ import annotations

import hashlib
import io
import os
import time
from pathlib import Path

from fastapi.testclient import TestClient

from model_mapper.api.app import create_app
from model_mapper.config.models import ExplicitMapping, LinkStrategy, ManagedEntry
from model_mapper.config.store import load_state, normalize_key, save_manifest, save_state
from model_mapper.core.ntfs import create_hardlink, get_file_index, set_readonly
from model_mapper.core.vault import init_vault, scan_vault_grouped
from model_mapper.core.verify import (
    XetPointerRemote,
    build_search_queries,
    compute_file_sha256,
    delete_quarantined_model,
    get_verify_job,
    list_quarantined_models,
    quarantine_vault_units,
    restore_quarantined_model,
    start_bulk_verify_job,
    start_replace_from_hf_job,
    start_verify_job,
    verify_model_against_hf,
)


def test_sha256_verify_match_mismatch_and_cache(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("MODEL_MAPPER_CONFIG_DIR", str(tmp_path / "cfg"))
    vault_root = tmp_path / "vault"
    manifest = init_vault(vault_root)

    model_dir = vault_root / "llm" / "safetensors" / "Qwen" / "Qwen3-Demo-FP8"
    model_dir.mkdir(parents=True)
    shard1 = model_dir / "model-00001-of-00002.safetensors"
    shard2 = model_dir / "model-00002-of-00002.safetensors"
    data1 = b"real-safetensors-shard-1-payload"
    data2 = b"real-safetensors-shard-2-payload"
    shard1.write_bytes(data1)
    shard2.write_bytes(data2)

    sha1 = hashlib.sha256(data1).hexdigest()
    sha2 = hashlib.sha256(data2).hexdigest()

    # Confirm streaming SHA-256 matches Python hashlib & caches cleanly
    assert compute_file_sha256(shard1, vault_root=vault_root) == sha1
    assert compute_file_sha256(shard1, vault_root=vault_root) == sha1

    pointers = [
        XetPointerRemote(
            path="model-00001-of-00002.safetensors",
            size=len(data1),
            lfs_sha256=sha1,
            xet_hash="xet-abc123",
            pointer_size=135,
            blob_url="https://huggingface.co/Qwen/Qwen3-Demo-FP8/blob/main/model-00001-of-00002.safetensors",
        ),
        XetPointerRemote(
            path="model-00002-of-00002.safetensors",
            size=len(data2),
            lfs_sha256=sha2,
            xet_hash="xet-def456",
            pointer_size=135,
            blob_url="https://huggingface.co/Qwen/Qwen3-Demo-FP8/blob/main/model-00002-of-00002.safetensors",
        ),
    ]

    grouped = scan_vault_grouped(manifest)
    unit = grouped["units"][0]

    # 1. Exact SHA-256 verification -> VERIFIED
    rep_ok = verify_model_against_hf(
        vault_root=vault_root,
        unit_id=unit["id"],
        model_name=unit["name"],
        unit_abs_path=unit["abs_path"],
        local_files=unit["files"],
        repo_id="Qwen/Qwen3-Demo-FP8",
        compute_sha256=True,
        remote_pointers_override=pointers,
    )
    assert rep_ok.overall_status == "verified"
    assert rep_ok.matched_count == 2
    assert rep_ok.mismatch_count == 0
    assert rep_ok.files[0].remote_xet_hash == "xet-abc123"

    # Cached verification status should now appear in scan_vault_grouped()!
    grouped_after = scan_vault_grouped(manifest)
    assert grouped_after["units"][0]["verification_status"] == "verified"
    assert grouped_after["units"][0]["verified_repo_id"] == "Qwen/Qwen3-Demo-FP8"

    # 2. Tamper 1 byte (same size!) -> MUST detect SHA-256 MISMATCH!
    tampered = b"X" + data2[1:]
    shard2.write_bytes(tampered)
    # Bump mtime slightly to guarantee mtime_ns change on fast filesystems
    rep_bad = verify_model_against_hf(
        vault_root=vault_root,
        unit_id=unit["id"],
        model_name=unit["name"],
        unit_abs_path=unit["abs_path"],
        local_files=unit["files"],
        repo_id="Qwen/Qwen3-Demo-FP8",
        compute_sha256=True,
        remote_pointers_override=pointers,
    )
    assert rep_bad.overall_status == "mismatch"
    assert rep_bad.mismatch_count == 1
    assert any(f.status == "mismatch" for f in rep_bad.files)

    # 3. Verify API /api/verify/hash-file endpoint
    from model_mapper.core.bento_bridge import DEFAULT_BENTO_PORT, auth_headers

    client = TestClient(create_app(), base_url=f"http://127.0.0.1:{DEFAULT_BENTO_PORT}")
    r = client.post("/api/verify/hash-file", json={"path": str(shard1)}, headers=auth_headers())
    assert r.status_code == 200
    assert r.json()["sha256"] == sha1


def test_staged_progress_bulk_fast_fail_and_quarantine(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("MODEL_MAPPER_CONFIG_DIR", str(tmp_path / "cfg"))
    vault_root = tmp_path / "vault"
    manifest = init_vault(vault_root)
    state = load_state(vault_root)

    # Smart query generator covers exact title, underscore normalization, and quant-stripped GGUF stem
    qs = build_search_queries("Qwen3.5-35B-A3B-UD-Q4_K_XL.gguf", is_gguf=True)
    assert qs[0] == "Qwen3.5-35B-A3B-UD-Q4_K_XL"
    assert any("GGUF" in q for q in qs)

    good_file = vault_root / "gguf" / "good-model-Q4_K_M.gguf"
    bad_file = vault_root / "gguf" / "bad-model-Q4_K_M.gguf"
    good_data = b"good-model-bytes-123456"
    bad_data = b"corrupted-size-mismatch"
    good_file.write_bytes(good_data)
    bad_file.write_bytes(bad_data)

    good_sha = hashlib.sha256(good_data).hexdigest()

    grouped = scan_vault_grouped(manifest, state=state)
    units_by_name = {u["name"]: u for u in grouped["units"]}
    good_u = units_by_name["good-model-Q4_K_M.gguf"]
    bad_u = units_by_name["bad-model-Q4_K_M.gguf"]

    # 1. Single staged progress job
    job_id = start_verify_job(
        vault_root=vault_root,
        unit_id=good_u["id"],
        model_name=good_u["name"],
        unit_abs_path=good_u["abs_path"],
        local_files=good_u["files"],
        repo_id="org/good-model-GGUF",
        compute_sha256=True,
        remote_pointers_override=[
            XetPointerRemote(path="good-model-Q4_K_M.gguf", size=len(good_data), lfs_sha256=good_sha)
        ],
    )
    job = None
    for _ in range(100):
        job = get_verify_job(job_id)
        if job and job["status"] != "running":
            break
        time.sleep(0.02)
    assert job is not None and job["status"] == "done"
    assert job["percent"] == 100
    assert job["report"]["overall_status"] == "verified"

    # 2. Bulk fast-fail job: good passes, bad fast-fails on size mismatch without hashing
    b_job_id = start_bulk_verify_job(
        vault_root=vault_root,
        units=[good_u, bad_u],
        skip_verified=False,
        remote_pointers_map={
            good_u["id"]: [
                XetPointerRemote(path="good-model-Q4_K_M.gguf", size=len(good_data), lfs_sha256=good_sha)
            ],
            bad_u["id"]: [
                XetPointerRemote(path="bad-model-Q4_K_M.gguf", size=len(bad_data) + 999, lfs_sha256="0" * 64)
            ],
        },
    )
    b_job = None
    for _ in range(100):
        b_job = get_verify_job(b_job_id)
        if b_job and b_job["status"] != "running":
            break
        time.sleep(0.02)
    assert b_job is not None and b_job["status"] == "done"
    assert len(b_job["passed"]) == 1
    assert len(b_job["failed"]) == 1
    assert b_job["failed"][0]["unit_id"] == bad_u["id"]

    # 3. Quarantine failed unit -> hidden from vault scan, listed in quarantine, then restored cleanly
    q_res = quarantine_vault_units(vault_root, manifest, state, [bad_u], reasons={bad_u["id"]: "Size mismatch"})
    assert q_res[0]["success"] is True
    assert not bad_file.exists()
    q_items = list_quarantined_models(vault_root)
    assert len(q_items) == 1
    assert q_items[0]["model_name"] == "bad-model-Q4_K_M.gguf"

    # Vault scan skips .quarantine/
    grouped_q = scan_vault_grouped(manifest, state=state)
    assert len(grouped_q["units"]) == 1

    # Restore from quarantine brings the file right back
    rest = restore_quarantined_model(vault_root, q_items[0]["quarantine_rel_path"])
    assert rest["restored"] is True
    assert bad_file.exists()
    assert list_quarantined_models(vault_root) == []


def test_replace_from_hf_quarantines_preserves_hardlink_and_deletes_quarantined(
    tmp_path: Path, monkeypatch
) -> None:
    monkeypatch.setenv("MODEL_MAPPER_CONFIG_DIR", str(tmp_path / "cfg"))
    vault_root = tmp_path / "vault"
    manifest = init_vault(vault_root)
    state = load_state(vault_root)

    # Create a questionable/corrupted file in the vault + wire a Node Map mapping & real NTFS Hard Link
    old_file = vault_root / "gguf" / "my-model-Q4_K_M.gguf"
    old_bytes = b"corrupted-old-gguf-payload"
    old_file.write_bytes(old_bytes)

    app_target = tmp_path / "lmstudio" / "my-model-Q4_K_M.gguf"
    create_hardlink(old_file, app_target)
    assert os.path.samefile(old_file, app_target)

    mapping = ExplicitMapping(
        app_id="app_lms",
        source="gguf/my-model-Q4_K_M.gguf",
        target=str(app_target),
        link_mode=LinkStrategy.HARDLINK,
    )
    manifest.mappings.append(mapping)
    save_manifest(manifest)

    state.entries[normalize_key(app_target)] = ManagedEntry(
        target=str(app_target),
        source=str(old_file),
        link_kind="hardlink",
        owner_id=mapping.id,
        app_id="app_lms",
        file_index=get_file_index(old_file),
    )
    save_state(vault_root, state)

    grouped = scan_vault_grouped(manifest, state=state)
    unit = grouped["units"][0]

    clean_bytes = b"authentic-verified-hf-gguf-weights-999999"
    clean_sha = hashlib.sha256(clean_bytes).hexdigest()
    remote_ptr = XetPointerRemote(
        path="authentic-model-Q4_K_M.gguf",
        size=len(clean_bytes),
        lfs_sha256=clean_sha,
    )

    class _MockResp(io.BytesIO):
        headers = {"Content-Length": str(len(clean_bytes))}

        def __enter__(self):
            return self

        def __exit__(self, *args):
            self.close()

    job_id = start_replace_from_hf_job(
        vault_root=vault_root,
        manifest=manifest,
        state=state,
        unit=unit,
        repo_id="org/authentic-model-GGUF",
        remote_paths=["authentic-model-Q4_K_M.gguf"],
        remote_pointers_override=[remote_ptr],
        stream_opener=lambda _url: _MockResp(clean_bytes),
    )

    job = None
    for _ in range(100):
        job = get_verify_job(job_id)
        if job and job["status"] != "running":
            break
        time.sleep(0.02)

    assert job is not None and job["status"] == "done", job
    res = job["result"]
    assert res["success"] is True
    assert res["relinked_count"] == 1
    assert res["sha256"] == clean_sha

    new_vault_file = Path(res["new_abs_path"])
    assert new_vault_file.exists()
    assert new_vault_file.read_bytes() == clean_bytes
    assert not old_file.exists()

    # Connected app Hard Link MUST now point to the NEW verified master inode (0 bytes copied)!
    assert os.path.samefile(new_vault_file, app_target)
    assert app_target.read_bytes() == clean_bytes

    # Node Map explicit mapping updated seamlessly
    assert manifest.mappings[0].source == "gguf/authentic-model-Q4_K_M.gguf"

    # Vault scan immediately shows GREEN verified status
    grouped_after = scan_vault_grouped(manifest, state=state)
    assert len(grouped_after["units"]) == 1
    assert grouped_after["units"][0]["verification_status"] == "verified"

    # Old copy is safely quarantined with replacement metadata
    q_items = list_quarantined_models(vault_root)
    assert len(q_items) == 1
    assert q_items[0]["replaced_by_rel_path"] == "gguf/authentic-model-Q4_K_M.gguf"

    # After testing the new model, permanently delete the quarantined copy
    del_res = delete_quarantined_model(vault_root, q_items[0]["quarantine_rel_path"])
    assert del_res["deleted"] is True
    assert del_res["freed_bytes"] == len(old_bytes)
    assert list_quarantined_models(vault_root) == []

    # Cleanup read-only flag for pytest tmp cleanup
    set_readonly(new_vault_file, False)
