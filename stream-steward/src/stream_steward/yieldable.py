"""Checkpointed Auto-Yield binding (Playbook 08 section 7) for stream-steward.

Long jobs are expressed as ordered stages and run through `run_yieldable`: on `cluster.busy` the job checkpoints
atomically and yields in <=250 ms, then resumes from the checkpoint on `cluster.idle` with zero lost stages and a
bit-identical result. Without the Bento SDK installed the helpers fail open and simply run to completion.
"""

from __future__ import annotations

import os
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

CARTRIDGE_ID = "stream-steward"

try:  # fail-open: the cartridge must keep working standalone (snap-off parity)
    from tanukura_bento.autoyield import YIELD_SLO_MS, CheckpointedJob, CheckpointStore, YieldController

    SDK_AVAILABLE = True
except ImportError:  # pragma: no cover - exercised only without the SDK installed
    SDK_AVAILABLE = False
    YIELD_SLO_MS = 250.0

CONTROLLER: Any = YieldController() if SDK_AVAILABLE else None


def data_dir() -> Path:
    env = os.environ.get("CARTRIDGE_DATA_DIR")
    if env:
        return Path(env)
    try:
        from tanukura_bento.manifest import get_bento_home

        return get_bento_home() / "cartridges" / CARTRIDGE_ID / "data"
    except ImportError:  # pragma: no cover
        return Path.home() / ".tanukura" / CARTRIDGE_ID


def sync_from_state(busy: bool) -> None:
    """Drive preemption from the cartridge's own load detector (`True` = interactive traffic present)."""
    if CONTROLLER is None:
        return
    CONTROLLER.signal_busy() if busy else CONTROLLER.signal_idle()


# public-api: https://tanukura.dev/bento/autoyield#on_bento_event
def on_bento_event(topic: str) -> None:
    """Feed `cluster.busy` / `cluster.idle` bus events into the controller."""
    if CONTROLLER is not None:
        CONTROLLER.handle_event(topic)


# public-api: https://tanukura.dev/bento/autoyield#run_yieldable
def run_yieldable(job_id: str, stages: Sequence[Callable[..., dict[str, Any]]], *, initial_state: dict[str, Any] | None = None) -> Any:
    """Run `stages` with checkpoint/yield semantics (or straight through when the SDK is absent)."""
    if not SDK_AVAILABLE:
        state = dict(initial_state or {})
        for stage in stages:
            state = stage(state, None)
        return {"completed": True, "state": state, "stage": len(stages)}
    job = CheckpointedJob(job_id, stages, CheckpointStore(data_dir() / "checkpoints"), initial_state=initial_state)
    return job.run(CONTROLLER)
