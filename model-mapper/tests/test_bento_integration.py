"""Tests for Tanukura Bento Suite SDK wiring inside model-mapper."""

from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from model_mapper.api.app import create_app
from model_mapper.core.bento_bridge import BENTO_AVAILABLE, DEFAULT_BENTO_PORT


def test_model_mapper_bento_events_and_benchmark_inbox(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("MODEL_MAPPER_CONFIG_DIR", str(tmp_path / "cfg"))

    if BENTO_AVAILABLE:
        from tanukura_bento import BENTO_PORTS, BentoEventBus, BentoRegistry, auth_headers

        reg = BentoRegistry(registry_path=tmp_path / "registry.json")
        bus = BentoEventBus(db_path=tmp_path / "events.db", registry=reg)
        app = create_app(register_bento=False, bento_registry=reg, bento_event_bus=bus)
        client = TestClient(app, base_url=f"http://127.0.0.1:{DEFAULT_BENTO_PORT}")

        man = client.get("/api/bento/manifest").json()
        assert man["app_id"] == "model-mapper"
        assert man["port"] == BENTO_PORTS["model-mapper"]
        assert "model.verified" in man["event_topics"]
        assert "benchmark.*" in man["event_subscriptions"]

        # Receive live benchmark.recorded event pushed by pr-proctor
        r_ev = client.post(
            "/api/bento/events",
            json={
                "topic": "benchmark.recorded",
                "source_app": "pr-proctor",
                "payload": {
                    "model": "qwen3-coder-30b-q4",
                    "avg_decode_tps": 64.5,
                    "peak_decode_tps": 72.1,
                    "avg_prefill_tps": 810.0,
                },
            },
            headers=auth_headers(),
        )
        assert r_ev.status_code == 200
        bm = client.get("/api/bento/benchmarks").json()["benchmarks"]
        assert bm["qwen3-coder-30b-q4"]["avg_decode_tps"] == 64.5

        # Init vault + sync emits model.linked on shared BentoEventBus
        vault_dir = tmp_path / "vault"
        client.post(
            "/api/vault/init",
            json={"root": str(vault_dir), "create_categories": True},
            headers=auth_headers(),
        ).raise_for_status()
        (vault_dir / "gguf" / "demo.gguf").write_bytes(b"demo-model")
        lms_dir = tmp_path / "lms"
        client.post(
            "/api/apps",
            json={"name": "LM Studio", "adapter": "lmstudio", "root_path": str(lms_dir), "add_default_rules": True},
            headers=auth_headers(),
        ).raise_for_status()
        client.post(
            "/api/sync/execute",
            json={"dry_run": False, "prune": True},
            headers=auth_headers(),
        ).raise_for_status()

        evts, _ = bus.list_events(topic_pattern="model.linked")
        assert len(evts) == 1
        assert evts[0].payload["succeeded"] == 1
    else:
        app = create_app(register_bento=False)
        client = TestClient(app, base_url=f"http://127.0.0.1:{DEFAULT_BENTO_PORT}")
        assert client.get("/api/health").status_code == 200
        assert client.get("/api/bento/benchmarks").json()["benchmarks"] == {}
