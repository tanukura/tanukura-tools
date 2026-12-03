"""Fail-open Tanukura Bento Suite integration for model-mapper.

If `tanukura-bento-suite` is installed in the environment, model-mapper automatically:
- Registers on localhost Bento discovery (`registry.json`, default port 8761)
- Exposes `/api/bento/manifest`, `/api/bento/peers`, and `/api/bento/events`
- Publishes `model.verified`, `model.linked`, and `model.quarantined` to the shared SQLite WAL event bus
- Receives live `benchmark.recorded` events from `pr-proctor` to annotate vault models with tok/s speeds

If `tanukura-bento-suite` is not installed, model-mapper degrades cleanly with zero errors.
"""

from __future__ import annotations

import hmac
import os
import secrets
import tempfile
import threading
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from fastapi import APIRouter, FastAPI, Header, HTTPException, status

from model_mapper import __version__
from model_mapper.core.logging_bus import get_logger

log = get_logger("bento")

try:
    from tanukura_bento import (
        BENTO_PORTS,
        TOKEN_HEADER,
        BentoAppManifest,
        BentoEvent,
        BentoEventBus,
        BentoRegistry,
        auth_headers,
        bento_lifespan,
        create_bento_router,
        get_bento_token,
        require_bento_token,
        verify_bento_token,
    )

    BENTO_AVAILABLE = True
    DEFAULT_BENTO_PORT = int(BENTO_PORTS.get("model-mapper", 8761))
except ImportError:  # pragma: no cover - standalone fallback when Bento SDK is absent
    BENTO_AVAILABLE = False
    DEFAULT_BENTO_PORT = 8761
    BentoAppManifest = Any  # type: ignore[misc, assignment]
    BentoEvent = Any  # type: ignore[misc, assignment]
    BentoEventBus = Any  # type: ignore[misc, assignment]
    BentoRegistry = Any  # type: ignore[misc, assignment]
    bento_lifespan = None  # type: ignore[assignment]
    create_bento_router = None  # type: ignore[assignment]

    TOKEN_HEADER = "X-Bento-Token"
    TOKEN_ENV = "BENTO_TOKEN"
    TOKEN_FILENAME = "auth.token"
    _MIN_TOKEN_BYTES = 32
    _TOKEN_CACHE: dict[str, str] = {}

    def _get_bento_home() -> Path:
        override = os.environ.get("TANUKURA_BENTO_HOME", "").strip()
        if override:
            p = Path(override).resolve()
        elif os.name == "nt":
            base = Path(os.environ.get("APPDATA", str(Path.home() / "AppData" / "Roaming")))
            p = base / "tanukura" / "bento"
        else:
            base = Path(os.environ.get("XDG_DATA_HOME", str(Path.home() / ".local" / "share")))
            p = base / "tanukura" / "bento"
        p.mkdir(parents=True, exist_ok=True)
        return p

    def _read_token(path: Path) -> str:
        try:
            return path.read_text(encoding="utf-8").strip()
        except (FileNotFoundError, PermissionError, OSError):
            return ""

    def _create_token(path: Path) -> str:
        token = secrets.token_urlsafe(_MIN_TOKEN_BYTES)
        path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp_name = tempfile.mkstemp(prefix=".auth-", dir=str(path.parent))
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                fh.write(token + "\n")
            os.chmod(tmp_name, 0o600)
            os.replace(tmp_name, path)
        except OSError:
            Path(tmp_name).unlink(missing_ok=True)
            raise
        return _read_token(path) or token

    def get_bento_token() -> str:
        env_token = os.environ.get(TOKEN_ENV, "").strip()
        if env_token:
            return env_token
        path = _get_bento_home() / TOKEN_FILENAME
        key = str(path)
        cached = _TOKEN_CACHE.get(key)
        if cached:
            return cached
        token = _read_token(path)
        if not token:
            token = _create_token(path)
        _TOKEN_CACHE[key] = token
        return token

    def verify_bento_token(candidate: str | None) -> bool:
        if not candidate or not candidate.strip():
            return False
        return hmac.compare_digest(candidate.strip(), get_bento_token())

    def require_bento_token(
        x_bento_token: str | None = Header(default=None, alias=TOKEN_HEADER),
    ) -> None:
        if not verify_bento_token(x_bento_token):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"missing or invalid {TOKEN_HEADER}",
            )

    def auth_headers() -> dict[str, str]:
        return {TOKEN_HEADER: get_bento_token()}


_ACTIVE_LOCK = threading.Lock()
_ACTIVE_RUNTIME: ModelMapperBentoRuntime | None = None


def set_active_bento(runtime: ModelMapperBentoRuntime | None) -> None:
    global _ACTIVE_RUNTIME
    with _ACTIVE_LOCK:
        _ACTIVE_RUNTIME = runtime


def get_active_bento() -> ModelMapperBentoRuntime | None:
    with _ACTIVE_LOCK:
        return _ACTIVE_RUNTIME


def publish_bento_event(topic: str, payload: dict[str, Any], *, push_to_peers: bool = True) -> bool:
    """Publish an event through the active runtime (or a default local bus if Bento SDK is available)."""
    rt = get_active_bento()
    if rt is not None:
        return rt.publish(topic, payload, push_to_peers=push_to_peers, async_push=True)
    if not BENTO_AVAILABLE:
        return False
    try:
        bus = BentoEventBus()
        bus.publish(topic, source_app="model-mapper", payload=payload, push_to_peers=push_to_peers, async_push=True)
        return True
    except Exception as exc:
        log.debug("Bento event publish skipped (%s): %s", topic, exc)
        return False


class ModelMapperBentoRuntime:
    """Holds Bento SDK registry, event bus, manifest, and incoming peer state for model-mapper."""

    def __init__(
        self,
        host: str = "127.0.0.1",
        port: int = DEFAULT_BENTO_PORT,
        registry: Any | None = None,
        event_bus: Any | None = None,
    ) -> None:
        self.host = host
        self.port = port
        self.enabled = BENTO_AVAILABLE
        self.inbox: list[dict[str, Any]] = []
        self.benchmarks_by_model: dict[str, dict[str, Any]] = {}
        self._lock = threading.Lock()

        if BENTO_AVAILABLE:
            self.registry = registry or BentoRegistry()
            self.event_bus = event_bus or BentoEventBus(registry=self.registry)
            self.manifest = BentoAppManifest(
                app_id="model-mapper",
                name="Model Mapper",
                version=__version__,
                tier="tier3_product",
                status="active",
                description="Cross-platform zero-copy Model Vault, SHA-256 Xet verifier & XYFlow Node Map.",
                base_url=f"http://{host}:{port}",
                port=port,
                provides=["models.vault", "models.sha256", "models.links"],
                consumes=["llm.benchmarks", "cluster.telemetry"],
                event_topics=["model.verified", "model.linked", "model.quarantined"],
                event_subscriptions=["benchmark.*", "cluster.*", "pr.reviewed"],
            )
        else:
            self.registry = None
            self.event_bus = None
            self.manifest = None

    def on_event(self, evt: Any) -> None:
        data = evt.model_dump() if hasattr(evt, "model_dump") else dict(evt)
        topic = str(data.get("topic", ""))
        source = str(data.get("source_app", ""))
        payload = data.get("payload") or {}
        log.info("Received Bento event %s from %s", topic, source)
        with self._lock:
            self.inbox.append(data)
            if len(self.inbox) > 100:
                del self.inbox[:-100]
            if topic == "benchmark.recorded":
                model_key = str(payload.get("model") or payload.get("finder_model") or "").strip()
                if model_key:
                    self.benchmarks_by_model[model_key] = {
                        "model": model_key,
                        "avg_decode_tps": payload.get("avg_decode_tps", 0.0),
                        "peak_decode_tps": payload.get("peak_decode_tps", 0.0),
                        "avg_prefill_tps": payload.get("avg_prefill_tps", 0.0),
                        "peak_vram_bytes": payload.get("peak_vram_bytes", 0),
                        "source_app": source,
                        "timestamp": data.get("timestamp", ""),
                    }

    def publish(
        self,
        topic: str,
        payload: dict[str, Any],
        *,
        push_to_peers: bool = True,
        async_push: bool = True,
    ) -> bool:
        if not self.enabled or self.event_bus is None:
            return False
        try:
            self.event_bus.publish(
                topic,
                source_app="model-mapper",
                payload=payload,
                push_to_peers=push_to_peers,
                async_push=async_push,
            )
            return True
        except Exception as exc:
            log.debug("Bento publish error (%s): %s", topic, exc)
            return False

    def mount(self, app: FastAPI) -> None:
        if self.enabled and create_bento_router is not None and self.manifest is not None:
            app.include_router(
                create_bento_router(
                    self.manifest,
                    registry=self.registry,
                    on_event=self.on_event,
                )
            )

        extra = APIRouter(prefix="/api/bento", tags=["bento"])

        @extra.get("/benchmarks")
        def get_bento_benchmarks() -> dict[str, Any]:
            with self._lock:
                return {"benchmarks": dict(self.benchmarks_by_model)}

        @extra.get("/inbox")
        def get_bento_inbox() -> dict[str, Any]:
            with self._lock:
                return {"events": list(reversed(self.inbox))}

        app.include_router(extra)

    @asynccontextmanager
    async def lifespan_context(self, app: FastAPI, *, register: bool = True):
        set_active_bento(self)
        try:
            if register and self.enabled and bento_lifespan is not None and self.manifest is not None:
                async with bento_lifespan(app, self.manifest, registry=self.registry):
                    log.info("Model Mapper registered with Tanukura Bento Suite on %s", self.manifest.base_url)
                    yield
            else:
                yield
        finally:
            if get_active_bento() is self:
                set_active_bento(None)
