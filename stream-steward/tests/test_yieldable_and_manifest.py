"""Auto-Yield binding and signed manifest for stream-steward."""

from __future__ import annotations

import json
import threading
import time
from pathlib import Path

import pytest

from stream_steward import yieldable

pytest.importorskip("tanukura_bento")
ROOT = Path(__file__).resolve().parents[1]


def _stage(i: int):
    def stage(state: dict, ctx) -> dict:
        time.sleep(0.02)
        state.setdefault("done", []).append(i)
        return state

    return stage


@pytest.fixture(autouse=True)
def _data(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("CARTRIDGE_DATA_DIR", str(tmp_path))
    yieldable.CONTROLLER.signal_idle()


def test_yield_then_resume_loses_no_stages() -> None:
    stages = [_stage(i) for i in range(8)]
    threading.Timer(0.05, yieldable.sync_from_state, args=(True,)).start()
    first = yieldable.run_yieldable("job-1", stages)
    assert not first.completed and first.yield_latency_ms <= yieldable.YIELD_SLO_MS
    yieldable.on_bento_event("cluster.idle.v1")
    final = yieldable.run_yieldable("job-1", stages)
    assert final.completed and final.state["done"] == list(range(8)) and final.resumed_from_stage == first.stage


def test_event_topics_drive_controller() -> None:
    yieldable.on_bento_event("cluster.busy")
    assert yieldable.CONTROLLER.should_yield()
    yieldable.on_bento_event("cluster.idle")
    assert not yieldable.CONTROLLER.should_yield()


def test_manifest_is_valid_and_signature_binds_manifest_digest() -> None:
    import hashlib

    pytest.importorskip("cryptography", reason="Ed25519 verification needs the bento suite's cryptography dependency")
    from tanukura_bento.policy.cel_engine import _load_cipher_crest_engine
    from tanukura_spec.manifest import CartridgeManifest

    manifest_bytes = (ROOT / "cartridge.yaml").read_bytes()
    m = CartridgeManifest.from_yaml(manifest_bytes.decode("utf-8"))
    assert m.metadata.id == yieldable.CARTRIDGE_ID and m.lifecycle.status in {"experimental", "active", "certified"}
    sig = json.loads((ROOT / "cartridge.sig").read_text(encoding="utf-8"))
    ver = _load_cipher_crest_engine().verify_jws_eddsa(sig["jws"], sig["public_jwk"])
    assert ver["valid"] and ver["payload"]["manifest_sha256"] == hashlib.sha256(manifest_bytes).hexdigest()
    assert (ROOT / "sbom.cdx.json").is_file() and (ROOT / "evals" / "golden.yaml").is_file()
