"""Unit tests for `tanukura-sandbox` durability, graceful shutdown, and orphan reaping."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

from tanukura_sandbox.runner import (
    PodmanBackend,
    cleanup_orphans,
    run_sandbox,
    to_wsl_path,
)


def test_to_wsl_path_conversion() -> None:
    assert to_wsl_path(r"F:\REPOS\hyperflare-recipes") == "/mnt/f/REPOS/hyperflare-recipes"
    assert to_wsl_path(r"C:\Users\savag\code") == "/mnt/c/Users/savag/code"
    assert to_wsl_path("/already/posix") == "/already/posix"


def test_run_sandbox_timeout_triggers_graceful_stop_and_cleans_lease(
    tmp_path: Path, monkeypatch: object
) -> None:
    """When a sandbox command times out, `podman stop --time <grace>` is called and the active lease is removed."""
    monkeypatch.setenv("TANUKURA_SANDBOX_STATE_DIR", str(tmp_path / "sbx_state"))  # type: ignore[attr-defined]
    be = PodmanBackend(mode="native", argv_prefix=("podman",), version="podman 5.4.0")

    recorded_cmds: list[list[str]] = []

    class _FakePopen:
        def __init__(self, cmd: list[str], **_kwargs: object) -> None:
            recorded_cmds.append(cmd)
            self.returncode = 124
            self._calls = 0

        def communicate(self, timeout: float | None = None) -> tuple[str, str]:
            self._calls += 1
            if self._calls == 1:
                raise subprocess.TimeoutExpired(cmd="podman", timeout=timeout or 1.0)
            return ("", "gracefully stopped")

    def _fake_run(cmd: list[str], **_kwargs: object) -> subprocess.CompletedProcess[str]:
        recorded_cmds.append(cmd)
        return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")

    monkeypatch.setattr(subprocess, "Popen", _FakePopen)  # type: ignore[attr-defined]
    monkeypatch.setattr(subprocess, "run", _fake_run)  # type: ignore[attr-defined]

    res = run_sandbox(
        ["sleep", "60"],
        backend=be,
        timeout_s=0.5,
        grace_s=7,
        label="grace-test",
    )

    assert res.timed_out is True
    assert res.graceful_shutdown is True
    assert res.returncode == 124
    # Must have issued `podman stop --ignore --time 7 <name>`
    assert any(c[:5] == ["podman", "stop", "--ignore", "--time", "7"] for c in recorded_cmds)
    # Active lease must be cleaned up, and durable last_run.json must exist
    active_dir = tmp_path / "sbx_state" / "active"
    assert not list(active_dir.glob("*.json"))
    last_run = json.loads((tmp_path / "sbx_state" / "last_run.json").read_text(encoding="utf-8"))
    assert last_run["timed_out"] is True
    assert last_run["graceful_shutdown"] is True


def test_cleanup_orphans_reaps_dead_owner_lease_and_container(
    tmp_path: Path, monkeypatch: object
) -> None:
    """Stale leases with dead owner PIDs trigger `podman stop --time` and get removed cleanly."""
    state_dir = tmp_path / "sbx_state"
    active_dir = state_dir / "active"
    active_dir.mkdir(parents=True)
    monkeypatch.setenv("TANUKURA_SANDBOX_STATE_DIR", str(state_dir))  # type: ignore[attr-defined]

    stale_lease = active_dir / "deadbeef.json"
    stale_lease.write_text(
        json.dumps({"run_id": "deadbeef", "container_name": "tanukura-sbx-old-999999", "owner_pid": 999999}),
        encoding="utf-8",
    )

    be = PodmanBackend(mode="native", argv_prefix=("podman",), version="podman 5.4.0")
    stopped: list[str] = []

    def _fake_run(cmd: list[str], **_kwargs: object) -> subprocess.CompletedProcess[str]:
        if "stop" in cmd:
            stopped.append(cmd[-1])
            return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")
        if "ps" in cmd:
            return subprocess.CompletedProcess(cmd, 0, stdout="[]", stderr="")
        return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")

    monkeypatch.setattr(subprocess, "run", _fake_run)  # type: ignore[attr-defined]
    monkeypatch.setattr("tanukura_sandbox.runner._pid_is_alive", lambda _pid: False)  # type: ignore[attr-defined]

    rep = cleanup_orphans(be, grace_s=5)
    assert rep["ok"] is True
    assert "tanukura-sbx-old-999999" in stopped
    assert "deadbeef.json" in rep["reaped_leases"]
    assert not stale_lease.exists()
