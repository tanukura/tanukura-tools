"""Unit and FastAPI integration tests for Stream Steward's 3-stage pipeline + Tanukura Bento Suite."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

from fastapi.testclient import TestClient
from tanukura_bento import BENTO_PORTS, BentoEventBus, BentoRegistry, auth_headers

from stream_steward.api import DEFAULT_PORT, create_app
from stream_steward.db import StewardStore


def _git(repo_dir: Path, *args: str) -> str:
    res = subprocess.run(["git", "-C", str(repo_dir), *args], check=True, capture_output=True, text=True)
    return res.stdout.strip()


def _init_upstream_and_wrapper(tmp_path: Path) -> tuple[Path, Path, str, str, str]:
    up = tmp_path / "upstream_repo"
    up.mkdir(parents=True, exist_ok=True)
    _git(up, "init", "-b", "main")
    _git(up, "config", "user.email", "test@tanukura.dev")
    _git(up, "config", "user.name", "Test")
    (up / "src" / "api").mkdir(parents=True)
    (up / "internal").mkdir(parents=True)
    (up / "src" / "api" / "client.py").write_text("def connect(host: str) -> None:\n    pass\n", encoding="utf-8")
    (up / "internal" / "notes.txt").write_text("v1\n", encoding="utf-8")
    _git(up, "add", "-A")
    _git(up, "commit", "-m", "initial")
    sha1 = _git(up, "rev-parse", "HEAD")

    # Commit 2: internal-only change -> should be NO_OP (zero-token early exit!)
    (up / "internal" / "notes.txt").write_text("v2 internal refactor\n", encoding="utf-8")
    _git(up, "add", "-A")
    _git(up, "commit", "-m", "chore: internal note tweak")
    sha2 = _git(up, "rev-parse", "HEAD")

    # Commit 3: breaking signature change on public surface src/api/client.py -> BREAKING!
    (up / "src" / "api" / "client.py").write_text(
        "def connect(host: str, port: int) -> None:\n    pass\n", encoding="utf-8"
    )
    _git(up, "add", "-A")
    _git(up, "commit", "-m", "feat!: require port argument on connect")
    sha3 = _git(up, "rev-parse", "HEAD")

    wrap = tmp_path / "wrapper_repo"
    wrap.mkdir(parents=True, exist_ok=True)
    _git(wrap, "init", "-b", "main")
    _git(wrap, "config", "user.email", "test@tanukura.dev")
    _git(wrap, "config", "user.name", "Test")
    (wrap / "README.md").write_text("# Wrapper\n", encoding="utf-8")
    _git(wrap, "add", "-A")
    _git(wrap, "commit", "-m", "init wrapper")

    return up, wrap, sha1, sha2, sha3


def test_stream_steward_3_stage_pipeline_and_bento_events(tmp_path: Path) -> None:
    up, wrap, sha1, sha2, sha3 = _init_upstream_and_wrapper(tmp_path)

    store = StewardStore(db_path=tmp_path / "steward.db")
    reg = BentoRegistry(registry_path=tmp_path / "registry.json")
    bus = BentoEventBus(db_path=tmp_path / "events.db", registry=reg)
    app = create_app(store=store, registry=reg, event_bus=bus, register_bento=False)
    client = TestClient(app, base_url=f"http://127.0.0.1:{DEFAULT_PORT}")

    # 1. Verify Bento manifest mounted from tanukura-bento-suite
    m = client.get("/api/bento/manifest").json()
    assert m["app_id"] == "stream-steward"
    assert m["port"] == BENTO_PORTS["stream-steward"]

    # 2. Register stream & scaffold .upstream-sync.json + WRAPPER_MANIFEST.md
    client.post(
        "/api/streams",
        json={
            "id": "stream_demo",
            "name": "Demo Upstream -> Wrapper",
            "upstream_local_path": str(up),
            "wrapper_local_path": str(wrap),
            "pinned_sha": sha1,
            "public_surface_globs": ["src/api/**"],
            "test_cmd": "python -c \"print('parity ok')\"",
        },
        headers=auth_headers(),
    ).raise_for_status()

    scaff = client.post("/api/streams/stream_demo/scaffold-contract", headers=auth_headers()).json()
    assert (wrap / ".upstream-sync.json").is_file()
    assert (wrap / "WRAPPER_MANIFEST.md").is_file()
    assert len(scaff["created"]) == 2

    # 3. Stage 1+2 against sha1 -> sha3 detects BREAKING on src/api/client.py & emits Bento event
    res = client.post("/api/streams/stream_demo/analyze", headers=auth_headers()).json()
    rep = res["report"]
    assert rep["base_sha"] == sha1
    assert rep["head_sha"] == sha3
    assert rep["commits_behind"] == 2
    assert "src/api/client.py" in rep["surface_hits"]
    assert rep["classification"] == "BREAKING"
    assert "WRAPPER_MANIFEST.md" in rep["triage_prompt"]
    assert "connect(host: str, port: int)" in rep["implementation_prompt"]

    events, _ = bus.list_events(topic_pattern="stream.drift_detected")
    assert len(events) == 1
    assert events[0].payload["classification"] == "BREAKING"

    # 4. Stage 3 dry-run plan
    dry = client.post(
        "/api/streams/stream_demo/plan-sync",
        json={"dry_run": True},
        headers=auth_headers(),
    ).json()
    assert dry["status"] == "dry_run"
    assert dry["branch_name"].startswith("sync/upstream-")

    # 5. Stage 3 isolated worktree execution (commits .upstream-sync.json, runs test_cmd, cleans up worktree!)
    real_run = client.post(
        "/api/streams/stream_demo/plan-sync",
        json={"dry_run": False},
        headers=auth_headers(),
    ).json()
    assert real_run["status"] == "verified"
    assert real_run["tests_passed"] is True
    assert not Path(real_run["worktree_path"]).exists()  # worktree cleaned up cleanly!

    # Verify branch preserved in wrapper repo with updated .upstream-sync.json
    branches = _git(wrap, "branch", "--list", real_run["branch_name"])
    assert real_run["branch_name"] in branches
    synced_json = json.loads(_git(wrap, "show", f"{real_run['branch_name']}:.upstream-sync.json"))
    assert synced_json["last_synced_sha"] == sha3

    sync_events, _ = bus.list_events(topic_pattern="stream.sync_completed")
    assert len(sync_events) == 1
    assert sync_events[0].payload["tests_passed"] is True


def test_zero_token_noop_when_only_internal_files_change(tmp_path: Path) -> None:
    up, wrap, sha1, sha2, _ = _init_upstream_and_wrapper(tmp_path)
    # Reset upstream HEAD back to sha2 (only internal/notes.txt changed since sha1)
    _git(up, "reset", "--hard", sha2)

    store = StewardStore(db_path=tmp_path / "noop.db")
    reg = BentoRegistry(registry_path=tmp_path / "registry.json")
    bus = BentoEventBus(db_path=tmp_path / "events.db", registry=reg)
    app = create_app(store=store, registry=reg, event_bus=bus, register_bento=False)
    client = TestClient(app, base_url=f"http://127.0.0.1:{DEFAULT_PORT}")

    client.post(
        "/api/streams",
        json={
            "id": "stream_noop",
            "name": "No-Op Stream",
            "upstream_local_path": str(up),
            "wrapper_local_path": str(wrap),
            "pinned_sha": sha1,
            "public_surface_globs": ["src/api/**"],
        },
        headers=auth_headers(),
    ).raise_for_status()

    res = client.post("/api/streams/stream_noop/analyze", headers=auth_headers()).json()
    assert res["report"]["classification"] == "NO_OP"
    assert res["report"]["surface_hits"] == []
    assert res["report"]["triage_prompt"] == ""  # zero LLM tokens spent!
