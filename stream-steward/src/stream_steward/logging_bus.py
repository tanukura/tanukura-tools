"""Thread-safe in-memory ring buffer + persistent file logger for Stream Steward."""

from __future__ import annotations

import logging
import os
import threading
from collections import deque
from datetime import UTC, datetime
from pathlib import Path
from typing import Any


def get_data_dir() -> Path:
    override = os.environ.get("STREAM_STEWARD_DATA_DIR", "").strip()
    if override:
        p = Path(override).resolve()
    elif os.name == "nt":
        base = Path(os.environ.get("APPDATA", str(Path.home() / "AppData" / "Roaming")))
        p = base / "stream-steward"
    else:
        base = Path(os.environ.get("XDG_DATA_HOME", str(Path.home() / ".local" / "share")))
        p = base / "stream-steward"
    p.mkdir(parents=True, exist_ok=True)
    return p


class _RingHandler(logging.Handler):
    def __init__(self, max_entries: int = 800) -> None:
        super().__init__()
        self._lock = threading.Lock()
        self._buf: deque[dict[str, Any]] = deque(maxlen=max_entries)
        self._next_id = 1

    def emit(self, record: logging.LogRecord) -> None:
        msg = self.format(record)
        with self._lock:
            entry = {
                "id": self._next_id,
                "timestamp": datetime.now(UTC).isoformat(),
                "level": record.levelname,
                "logger": record.name.replace("stream_steward.", ""),
                "message": msg,
            }
            self._next_id += 1
            self._buf.append(entry)

    def get_entries(self, since_id: int = 0, level: str = "ALL", limit: int = 300) -> tuple[list[dict[str, Any]], int]:
        rank = {"DEBUG": 10, "INFO": 20, "WARNING": 30, "ERROR": 40, "CRITICAL": 50}
        min_rank = rank.get(level.upper(), 0) if level.upper() != "ALL" else 0
        with self._lock:
            last_id = self._next_id - 1
            items = [e for e in self._buf if e["id"] > since_id and rank.get(e["level"], 20) >= min_rank]
        return items[-limit:], last_id

    def clear(self) -> None:
        with self._lock:
            self._buf.clear()


_ring = _RingHandler()
_configured = False
_verbose = True
_log_file: Path | None = None


def setup_logging(verbose: bool = True) -> Path:
    global _configured, _verbose, _log_file
    _verbose = verbose
    log_path = get_data_dir() / "stream-steward.log"
    _log_file = log_path
    root = logging.getLogger("stream_steward")
    root.setLevel(logging.DEBUG if verbose else logging.INFO)
    if not _configured:
        _ring.setFormatter(logging.Formatter("%(message)s"))
        root.addHandler(_ring)
        try:
            fh = logging.FileHandler(log_path, encoding="utf-8")
            fh.setFormatter(logging.Formatter("%(asctime)s [%(levelname)s] %(name)s: %(message)s"))
            root.addHandler(fh)
        except OSError:
            pass
        _configured = True
    return log_path


def get_logger(name: str = "core") -> logging.Logger:
    if not _configured:
        setup_logging(verbose=True)
    return logging.getLogger(f"stream_steward.{name}")


def set_verbose(enabled: bool) -> bool:
    global _verbose
    _verbose = enabled
    logging.getLogger("stream_steward").setLevel(logging.DEBUG if enabled else logging.INFO)
    return _verbose


def get_logs(since_id: int = 0, level: str = "ALL", limit: int = 300) -> dict[str, Any]:
    entries, last_id = _ring.get_entries(since_id=since_id, level=level, limit=limit)
    return {
        "entries": entries,
        "last_id": last_id,
        "verbose": _verbose,
        "log_file": str(_log_file or (get_data_dir() / "stream-steward.log")),
    }


def clear_logs() -> None:
    _ring.clear()
