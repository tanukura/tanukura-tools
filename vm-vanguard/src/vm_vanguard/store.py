"""Durable SQLite WAL state store for Tanukura VM Vanguard (`vm-vanguard`).

Persists named persistent VMs, ephemeral execution audit history, single-binary Kubernetes
configs, and model-memory reclamation snapshots across process exits and host reboots.
"""

from __future__ import annotations

import os
import sqlite3
import threading
from pathlib import Path

from vm_vanguard.contracts import VmExecutionReport, VmRecord, utc_now_iso
from vm_vanguard.ontology import VmLifecycleClass, VmPowerState


def get_vm_vanguard_home() -> Path:
    """Return local state directory for VM Vanguard (zero cloud dependency, cross-platform)."""
    override = os.environ.get("TANUKURA_VM_VANGUARD_HOME", "").strip()
    if override:
        p = Path(override).resolve()
    elif os.name == "nt":
        base = Path(os.environ.get("APPDATA", str(Path.home() / "AppData" / "Roaming")))
        p = base / "tanukura" / "vm-vanguard"
    else:
        base = Path(os.environ.get("XDG_DATA_HOME", str(Path.home() / ".local" / "share")))
        p = base / "tanukura" / "vm-vanguard"
    p.mkdir(parents=True, exist_ok=True)
    return p


class VmVanguardStore:
    """Thread-safe SQLite WAL persistence layer for microVMs and execution telemetry."""

    def __init__(self, db_path: str | Path | None = None) -> None:
        self.db_path = Path(db_path) if db_path else (get_vm_vanguard_home() / "vm_vanguard.db")
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._init_schema()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path), timeout=20.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        return conn

    def _init_schema(self) -> None:
        with self._lock, self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS vms (
                    vm_id TEXT PRIMARY KEY,
                    name TEXT NOT NULL,
                    lifecycle TEXT NOT NULL,
                    archetype TEXT NOT NULL,
                    state TEXT NOT NULL,
                    owner_bento TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    payload TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS execution_audit (
                    seq INTEGER PRIMARY KEY AUTOINCREMENT,
                    vm_id TEXT NOT NULL,
                    lifecycle TEXT NOT NULL,
                    exit_code INTEGER NOT NULL,
                    duration_ms REAL NOT NULL,
                    timestamp TEXT NOT NULL,
                    payload TEXT NOT NULL
                );
                """
            )

    def upsert_vm(self, record: VmRecord) -> VmRecord:
        record.updated_at = utc_now_iso()
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                INSERT OR REPLACE INTO vms(vm_id, name, lifecycle, archetype, state, owner_bento, updated_at, payload)
                VALUES(?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    record.vm_id,
                    record.name,
                    record.lifecycle.value,
                    record.archetype.value,
                    record.state.value,
                    record.owner_bento,
                    record.updated_at,
                    record.model_dump_json(),
                ),
            )
        return record

    def get_vm(self, vm_id_or_name: str) -> VmRecord | None:
        key = vm_id_or_name.strip().lower()
        with self._lock, self._connect() as conn:
            row = conn.execute(
                "SELECT payload FROM vms WHERE vm_id = ? OR LOWER(name) = ? LIMIT 1",
                (key, key),
            ).fetchone()
        if row is None:
            return None
        return VmRecord.model_validate_json(row["payload"])

    def list_vms(
        self,
        *,
        include_destroyed: bool = False,
        lifecycle: VmLifecycleClass | None = None,
    ) -> list[VmRecord]:
        with self._lock, self._connect() as conn:
            rows = conn.execute("SELECT payload FROM vms ORDER BY updated_at DESC").fetchall()
        records = [VmRecord.model_validate_json(r["payload"]) for r in rows]
        if not include_destroyed:
            records = [r for r in records if r.state != VmPowerState.DESTROYED]
        if lifecycle is not None:
            records = [r for r in records if r.lifecycle == lifecycle]
        return records

    def delete_vm_record(self, vm_id: str) -> bool:
        with self._lock, self._connect() as conn:
            return conn.execute("DELETE FROM vms WHERE vm_id = ?", (vm_id,)).rowcount > 0

    def record_execution(self, report: VmExecutionReport, keep_last: int = 500) -> None:
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                INSERT INTO execution_audit(vm_id, lifecycle, exit_code, duration_ms, timestamp, payload)
                VALUES(?, ?, ?, ?, ?, ?)
                """,
                (
                    report.vm_id,
                    report.lifecycle.value,
                    report.exit_code,
                    report.duration_ms,
                    report.timestamp,
                    report.model_dump_json(),
                ),
            )
            conn.execute(
                "DELETE FROM execution_audit WHERE seq NOT IN (SELECT seq FROM execution_audit ORDER BY seq DESC LIMIT ?)",
                (keep_last,),
            )

    def list_executions(self, limit: int = 50) -> list[VmExecutionReport]:
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                "SELECT payload FROM execution_audit ORDER BY seq DESC LIMIT ?",
                (max(1, min(500, limit)),),
            ).fetchall()
        return [VmExecutionReport.model_validate_json(r["payload"]) for r in rows]
