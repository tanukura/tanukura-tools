"""In-memory ring-buffer & file logger with live Verbose (DEBUG) toggle for model-mapper."""

from __future__ import annotations

import logging
import threading
from collections import deque
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from model_mapper.config.store import get_app_data_dir

_LOCK = threading.Lock()
_BUFFER: deque[dict[str, Any]] = deque(maxlen=2500)
_NEXT_ID = 1
_VERBOSE = True  # Default to verbose DEBUG logging so every scan/link/sync step is inspectable
_INITIALIZED = False
_LOG_FILE: Path | None = None


class _MemoryRingHandler(logging.Handler):
    def emit(self, record: logging.LogRecord) -> None:
        global _NEXT_ID
        try:
            msg = self.format(record)
        except Exception:
            msg = record.getMessage()
        with _LOCK:
            entry = {
                "id": _NEXT_ID,
                "timestamp": datetime.fromtimestamp(record.created, tz=UTC).isoformat(),
                "level": record.levelname,
                "logger": record.name.replace("model_mapper.", ""),
                "message": msg,
            }
            _NEXT_ID += 1
            _BUFFER.append(entry)


def setup_logging(verbose: bool = True) -> logging.Logger:
    global _INITIALIZED, _VERBOSE, _LOG_FILE
    root_logger = logging.getLogger("model_mapper")
    _VERBOSE = verbose
    root_logger.setLevel(logging.DEBUG if verbose else logging.INFO)

    if _INITIALIZED:
        return root_logger

    ring = _MemoryRingHandler()
    ring.setFormatter(logging.Formatter("%(message)s"))
    root_logger.addHandler(ring)

    try:
        log_dir = get_app_data_dir()
        _LOG_FILE = log_dir / "model-mapper.log"
        fh = logging.FileHandler(_LOG_FILE, encoding="utf-8")
        fh.setFormatter(
            logging.Formatter("%(asctime)s [%(levelname)s] %(name)s: %(message)s")
        )
        root_logger.addHandler(fh)
    except OSError:
        _LOG_FILE = None

    root_logger.propagate = False
    _INITIALIZED = True
    root_logger.info("model-mapper logging initialized (verbose=%s)", verbose)
    return root_logger


def get_logger(name: str) -> logging.Logger:
    if not _INITIALIZED:
        setup_logging(_VERBOSE)
    if not name.startswith("model_mapper"):
        name = f"model_mapper.{name}"
    return logging.getLogger(name)


# public-api: https://tanukura.dev/bento/logging#is_verbose
def is_verbose() -> bool:
    return _VERBOSE


def set_verbose(enabled: bool) -> bool:
    global _VERBOSE
    if not _INITIALIZED:
        setup_logging(enabled)
    _VERBOSE = enabled
    root_logger = logging.getLogger("model_mapper")
    root_logger.setLevel(logging.DEBUG if enabled else logging.INFO)
    root_logger.info("Verbose logging %s", "ENABLED (DEBUG)" if enabled else "DISABLED (INFO)")
    return _VERBOSE


def get_logs(since_id: int = 0, level: str = "ALL", limit: int = 500) -> dict[str, Any]:
    if not _INITIALIZED:
        setup_logging(_VERBOSE)
    lvl = level.upper()
    with _LOCK:
        items = [e for e in _BUFFER if e["id"] > since_id]
        if lvl != "ALL":
            order = {"DEBUG": 10, "INFO": 20, "WARNING": 30, "ERROR": 40, "CRITICAL": 50}
            min_lvl = order.get(lvl, 0)
            items = [e for e in items if order.get(e["level"], 0) >= min_lvl]
        if limit > 0 and len(items) > limit:
            items = items[-limit:]
        last_id = _BUFFER[-1]["id"] if _BUFFER else since_id
    return {
        "entries": items,
        "last_id": last_id,
        "verbose": _VERBOSE,
        "log_file": str(_LOG_FILE) if _LOG_FILE else "",
    }


def clear_logs() -> None:
    with _LOCK:
        _BUFFER.clear()
    get_logger("system").info("Log buffer cleared.")
