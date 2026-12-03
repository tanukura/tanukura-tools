"""Thread-safe SQLite WAL store for Stream Steward streams, drift reports, sync runs, and settings."""

from __future__ import annotations

import sqlite3
import threading
from pathlib import Path
from typing import Any

from stream_steward.logging_bus import get_data_dir
from stream_steward.models import DriftReport, StewardSettings, SyncPipelineRun, TrackedStream, utc_now_iso


class StewardStore:
    def __init__(self, db_path: str | Path | None = None) -> None:
        self.db_path = Path(db_path) if db_path else (get_data_dir() / "state.db")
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
                CREATE TABLE IF NOT EXISTS kv (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS streams (
                    id TEXT PRIMARY KEY,
                    payload TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS drift_reports (
                    id TEXT PRIMARY KEY,
                    stream_id TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    payload TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS sync_runs (
                    id TEXT PRIMARY KEY,
                    stream_id TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    payload TEXT NOT NULL
                );
                """
            )
            if conn.execute("SELECT 1 FROM kv WHERE key='settings'").fetchone() is None:
                conn.execute(
                    "INSERT INTO kv(key, value) VALUES('settings', ?)",
                    (StewardSettings().model_dump_json(),),
                )

    def get_settings(self) -> StewardSettings:
        with self._lock, self._connect() as conn:
            row = conn.execute("SELECT value FROM kv WHERE key='settings'").fetchone()
            return StewardSettings.model_validate_json(row["value"]) if row else StewardSettings()

    def patch_settings(self, patch: dict[str, Any]) -> StewardSettings:
        with self._lock, self._connect() as conn:
            cur = self.get_settings().model_dump()
            for k, v in patch.items():
                if v is not None and k in cur:
                    cur[k] = v
            updated = StewardSettings.model_validate(cur)
            conn.execute(
                "INSERT OR REPLACE INTO kv(key, value) VALUES('settings', ?)",
                (updated.model_dump_json(),),
            )
            return updated

    def list_streams(self) -> list[TrackedStream]:
        with self._lock, self._connect() as conn:
            rows = conn.execute("SELECT payload FROM streams ORDER BY id").fetchall()
            items = [TrackedStream.model_validate_json(r["payload"]) for r in rows]
            items.sort(key=lambda s: s.name.lower())
            return items

    def get_stream(self, stream_id: str) -> TrackedStream | None:
        with self._lock, self._connect() as conn:
            row = conn.execute("SELECT payload FROM streams WHERE id=?", (stream_id,)).fetchone()
            return TrackedStream.model_validate_json(row["payload"]) if row else None

    def upsert_stream(self, stream: TrackedStream) -> TrackedStream:
        stream.updated_at = utc_now_iso()
        with self._lock, self._connect() as conn:
            conn.execute(
                "INSERT OR REPLACE INTO streams(id, payload) VALUES(?, ?)",
                (stream.id, stream.model_dump_json()),
            )
        return stream

    def delete_stream(self, stream_id: str) -> bool:
        with self._lock, self._connect() as conn:
            cur = conn.execute("DELETE FROM streams WHERE id=?", (stream_id,))
            return cur.rowcount > 0

    def record_report(self, report: DriftReport) -> DriftReport:
        with self._lock, self._connect() as conn:
            conn.execute(
                "INSERT OR REPLACE INTO drift_reports(id, stream_id, created_at, payload) VALUES(?, ?, ?, ?)",
                (report.id, report.stream_id, report.created_at, report.model_dump_json()),
            )
        return report

    def list_reports(self, stream_id: str | None = None, limit: int = 100) -> list[DriftReport]:
        with self._lock, self._connect() as conn:
            if stream_id:
                rows = conn.execute(
                    "SELECT payload FROM drift_reports WHERE stream_id=? ORDER BY created_at DESC LIMIT ?",
                    (stream_id, limit),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT payload FROM drift_reports ORDER BY created_at DESC LIMIT ?",
                    (limit,),
                ).fetchall()
            return [DriftReport.model_validate_json(r["payload"]) for r in rows]

    def record_sync_run(self, run: SyncPipelineRun) -> SyncPipelineRun:
        with self._lock, self._connect() as conn:
            conn.execute(
                "INSERT OR REPLACE INTO sync_runs(id, stream_id, created_at, payload) VALUES(?, ?, ?, ?)",
                (run.id, run.stream_id, run.created_at, run.model_dump_json()),
            )
        return run

    def list_sync_runs(self, stream_id: str | None = None, limit: int = 100) -> list[SyncPipelineRun]:
        with self._lock, self._connect() as conn:
            if stream_id:
                rows = conn.execute(
                    "SELECT payload FROM sync_runs WHERE stream_id=? ORDER BY created_at DESC LIMIT ?",
                    (stream_id, limit),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT payload FROM sync_runs ORDER BY created_at DESC LIMIT ?",
                    (limit,),
                ).fetchall()
            return [SyncPipelineRun.model_validate_json(r["payload"]) for r in rows]
