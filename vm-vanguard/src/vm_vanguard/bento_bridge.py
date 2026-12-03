"""Fail-open Tanukura Bento Suite integration and FastAPI Control Plane (`:8775`) for VM Vanguard.

Connects `vm-vanguard` to all sibling Bento boxes:
- `bento-hub` (`:8760`): Registers manifest on `registry.json` and streams `vm.*` events to `events.db` (SQLite WAL).
- `pr-proctor` (`:8765`): Listens for `cluster.busy` to auto-stop yieldable VMs (reclaiming RAM for local models)
  and provides `/api/vms/ephemeral/run` for isolated PR test reproduction.
- `stream-steward` (`:8770`): Reacts to `stream.drift_detected` to stage isolated worktree verification VMs.
- `model-mapper` (`:8761`): Reacts to `model.verified` / `model.mapped` and coordinates model-RAM budgets.

When run in-process via CLI or `pydantic-ai` tools, requires zero open ports and zero background daemons.
"""

from __future__ import annotations

import hmac
import ipaddress
import logging
import os
import re
import secrets
import sys
import tempfile
import threading
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from fastapi import APIRouter, Depends, FastAPI, Header, HTTPException, Request, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from vm_vanguard.contracts import SingleBinaryK8sSpec, VmSpec
from vm_vanguard.manager import VmVanguardManager, build_preset_vm_spec
from vm_vanguard.ontology import (
    VM_STANDARDS_REGISTRY,
    BinaryAcquisitionMode,
    K8sDistribution,
    VmExecutionTarget,
    VmLifecycleClass,
    VmPowerState,
    VmWorkloadArchetype,
    list_standards,
)

DEFAULT_BENTO_PORT = 8775

# Automatically discover sibling `tanukura-bento-suite/src` in the Raccoon workspace if not already in sys.path:
_SUITE_SRC = Path(__file__).resolve().parents[4] / "tanukura-bento-suite" / "src"
if _SUITE_SRC.exists() and str(_SUITE_SRC) not in sys.path:
    sys.path.append(str(_SUITE_SRC))

try:
    from tanukura_bento import (
        BENTO_PORTS,
        TOKEN_HEADER,
        BentoAppManifest,
        BentoClient,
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
    DEFAULT_BENTO_PORT = int(BENTO_PORTS.get("vm-vanguard", 8775))
except ImportError:
    BENTO_AVAILABLE = False
    BentoAppManifest = Any  # type: ignore[misc, assignment]
    BentoClient = Any  # type: ignore[misc, assignment]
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


_LOG = logging.getLogger(__name__)
_LOOPBACK_HOSTS = ("127.0.0.1", "localhost", "[::1]")
_HOST_LABEL_RE = re.compile(
    r"^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)*$"
)


def _normalize_loopback_host(host: str) -> str | None:
    cleaned = host.strip().lower()
    if cleaned in ("127.0.0.1", "localhost"):
        return cleaned
    if cleaned in ("::1", "[::1]"):
        return "[::1]"
    return None


def _sanitize_allowed_host(raw: str) -> str | None:
    """Validate and normalize a `host[:port]` authority entry; reject wildcards and unspecified addresses."""
    entry = raw.strip().lower()
    if (
        not entry
        or "*" in entry
        or not entry.isascii()
        or any(ch.isspace() for ch in entry)
        or any(ch in entry for ch in ("@", "/", "\\", "?", "#"))
    ):
        return None

    port_str: str | None = None
    if entry.startswith("["):
        end = entry.find("]")
        if end == -1:
            return None
        host_part = entry[: end + 1]
        inner_ipv6 = entry[1:end]
        rest = entry[end + 1 :]
        try:
            addr = ipaddress.IPv6Address(inner_ipv6)
        except ValueError:
            return None
        if addr.is_unspecified:
            return None
        if rest:
            if not rest.startswith(":") or len(rest) == 1:
                return None
            port_str = rest[1:]
    else:
        if "]" in entry:
            return None
        if ":" in entry:
            if entry.count(":") != 1:
                return None
            host_part, port_str = entry.split(":", 1)
        else:
            host_part = entry
        if not host_part or host_part in ("null", "0.0.0.0"):
            return None
        try:
            ipv4 = ipaddress.IPv4Address(host_part)
        except ValueError:
            if not _HOST_LABEL_RE.fullmatch(host_part):
                return None
        else:
            if ipv4.is_unspecified:
                return None

    if port_str is not None:
        if not (port_str.isascii() and port_str.isdigit()):
            return None
        port_num = int(port_str)
        if not (1 <= port_num <= 65535):
            return None
        return f"{host_part}:{port_num}"
    return host_part


def _sanitize_allowed_origin(raw: str) -> str | None:
    """Validate and normalize an HTTP(S) origin; reject wildcards, credentials, paths, queries, and fragments."""
    entry = raw.strip()
    if (
        not entry
        or "*" in entry
        or any(ch.isspace() for ch in entry)
        or any(ch in entry for ch in ("@", "?", "#", "\\"))
        or entry.lower() == "null"
    ):
        return None
    try:
        parsed = urlsplit(entry)
        port = parsed.port
    except ValueError:
        return None
    scheme = parsed.scheme.lower()
    if scheme not in ("http", "https"):
        return None
    if not parsed.netloc or parsed.username is not None or parsed.password is not None:
        return None
    if parsed.path not in ("", "/") or parsed.query or parsed.fragment:
        return None
    if port is not None and not (1 <= port <= 65535):
        return None
    sanitized_netloc = _sanitize_allowed_host(parsed.netloc)
    if sanitized_netloc is None:
        return None
    return f"{scheme}://{sanitized_netloc}"


def _allowed_origins(host: str, port: int) -> list[str]:
    """Exact loopback origins only (`PM-002`, Horizon 0)."""
    candidates: list[str] = []
    norm = _normalize_loopback_host(host)
    if norm is not None:
        candidates.append(norm)
    candidates.extend(_LOOPBACK_HOSTS)
    origins = [f"http://{h}:{port}" for h in dict.fromkeys(candidates)]
    extra = os.environ.get("BENTO_ALLOWED_ORIGINS", "")
    for item in extra.split(","):
        sanitized = _sanitize_allowed_origin(item)
        if sanitized is not None:
            origins.append(sanitized)
        elif item.strip():
            _LOG.warning("Ignoring invalid BENTO_ALLOWED_ORIGINS entry: %r", item.strip())
    return list(dict.fromkeys(origins))


def _allowed_hosts(host: str, port: int) -> set[str]:
    """`Host` header allowlist -- blocks DNS rebinding (`Host: evil.com`)."""
    candidates: list[str] = []
    norm = _normalize_loopback_host(host)
    if norm is not None:
        candidates.append(norm)
    candidates.extend(_LOOPBACK_HOSTS)
    hosts = {f"{h}:{port}" for h in candidates}
    extra = os.environ.get("BENTO_ALLOWED_HOSTS", "")
    for item in extra.split(","):
        sanitized = _sanitize_allowed_host(item)
        if sanitized is not None:
            hosts.add(sanitized)
        elif item.strip():
            _LOG.warning("Ignoring invalid BENTO_ALLOWED_HOSTS entry: %r", item.strip())
    return hosts


class EphemeralRunRequest(BaseModel):
    command: list[str] | str
    image: str = "python:3.13-alpine"
    cpus: int = 1
    memory_mb: int = 512
    allow_internet_access: bool = False
    working_dir: str = "/workspace"
    env: dict[str, str] = Field(default_factory=dict)
    timeout: float = 120.0
    owner_bento: str = "pr-proctor"
    correlation_id: str = ""
    seed_files: dict[str, str] = Field(default_factory=dict)


class VmExecRequest(BaseModel):
    command: list[str] | str
    env: dict[str, str] = Field(default_factory=dict)
    timeout: float = 120.0
    stop_after: bool = False


class ReclaimMemoryRequest(BaseModel):
    reason: str = "manual_model_load"
    only_auto_yieldable: bool = True


class VmVanguardBentoBridge:
    """Connects `VmVanguardManager` to `BentoRegistry`, `BentoEventBus`, and `BentoClient`."""

    def __init__(
        self,
        manager: VmVanguardManager,
        *,
        host: str = "127.0.0.1",
        port: int = DEFAULT_BENTO_PORT,
        registry: Any | None = None,
        event_bus: Any | None = None,
        auto_reclaim_on_cluster_busy: bool = True,
    ) -> None:
        self.manager = manager
        self.host = host
        self.port = port
        self.enabled = BENTO_AVAILABLE
        self.auto_reclaim_on_cluster_busy = auto_reclaim_on_cluster_busy
        self.inbox: list[dict[str, Any]] = []
        self._lock = threading.Lock()

        if BENTO_AVAILABLE:
            self.registry = registry or BentoRegistry()
            self.event_bus = event_bus or BentoEventBus(registry=self.registry)
            self.client = BentoClient(registry=self.registry)
            self.manifest = BentoAppManifest(
                app_id="vm-vanguard",
                name="VM Vanguard",
                version="0.1.0",
                tier="tier2_cartridge",
                status="active",
                description=(
                    "SmolVM microVM orchestrator & Pydantic AI SmolvmCliBackend runtime: ephemeral agent sandboxes, "
                    "persistent DB/web/K3s/K0s VMs, and model-RAM reclamation."
                ),
                base_url=f"http://{host}:{port}",
                port=port,
                provides=[
                    "vm.ephemeral_sandbox",
                    "vm.persistent_host",
                    "vm.single_binary_k8s",
                    "vm.memory_reclaim",
                    "pydantic_ai.workspace",
                ],
                consumes=["cluster.telemetry", "models.vault", "pr.reviews", "streams.drift"],
                event_topics=[
                    "vm.provisioned",
                    "vm.started",
                    "vm.stopped",
                    "vm.destroyed",
                    "vm.command_executed",
                    "vm.k8s_ready",
                    "vm.memory_reclaimed",
                ],
                event_subscriptions=["cluster.*", "pr.*", "stream.*", "model.*"],
            )
            self.manager.set_event_publisher(self.publish)
        else:
            self.registry = None
            self.event_bus = None
            self.client = None
            self.manifest = None

    def publish(self, topic: str, payload: dict[str, Any]) -> bool:
        """Publish a `vm.*` event to the durable SQLite WAL `BentoEventBus` and push to subscribed peers."""
        if not self.enabled or self.event_bus is None:
            return False
        try:
            self.event_bus.publish(
                topic,
                source_app="vm-vanguard",
                payload=payload,
                push_to_peers=True,
                async_push=False,
            )
            return True
        except Exception:
            return False

    def on_event(self, evt: Any) -> dict[str, Any]:
        """Handle incoming events pushed from `pr-proctor`, `stream-steward`, `model-mapper`, or `bento-hub`."""
        data = evt.model_dump() if hasattr(evt, "model_dump") else dict(evt)
        topic = str(data.get("topic", ""))
        payload = data.get("payload") or {}
        with self._lock:
            self.inbox.append(data)
            if len(self.inbox) > 100:
                del self.inbox[:-100]

        reaction: dict[str, Any] = {"topic": topic, "action": "recorded"}
        if topic == "cluster.busy" and self.auto_reclaim_on_cluster_busy:
            budget = self.manager.reclaim_memory_for_models_sync(
                reason=f"cluster.busy ({payload.get('endpoint_id', 'gpu_cluster')})",
                only_auto_yieldable=True,
            )
            reaction = {
                "topic": topic,
                "action": "reclaimed_memory_for_models",
                "reclaimed_ram_mb": budget.reclaimed_ram_mb,
                "reclaimed_vm_ids": budget.reclaimed_vm_ids,
            }
        return reaction


def create_vm_vanguard_app(
    manager: VmVanguardManager | None = None,
    bridge: VmVanguardBentoBridge | None = None,
    *,
    host: str = "127.0.0.1",
    port: int = DEFAULT_BENTO_PORT,
    register_bento: bool = True,
) -> FastAPI:
    """Create the FastAPI Control Plane and `/api/bento/*` peer router for VM Vanguard."""
    mgr = manager or VmVanguardManager()
    bento = bridge or VmVanguardBentoBridge(mgr, host=host, port=port)

    @asynccontextmanager
    async def lifespan(app_inst: FastAPI):
        if register_bento and bento.enabled and bento_lifespan is not None and bento.manifest is not None:
            async with bento_lifespan(app_inst, bento.manifest, registry=bento.registry):
                yield
        else:
            yield

    app = FastAPI(title="Tanukura VM Vanguard", version="0.1.0", lifespan=lifespan)
    app.state.manager = mgr
    app.state.bento = bento

    app.add_middleware(
        CORSMiddleware,
        allow_origins=_allowed_origins(host, port),
        allow_credentials=True,
        allow_methods=["GET", "POST", "DELETE", "OPTIONS"],
        allow_headers=["Content-Type", "X-Bento-Token"],
    )

    # Added after CORS so this middleware sits outermost: an untrusted `Host`
    # header is refused before the request reaches a route or a CORS decision.
    pinned_hosts = _allowed_hosts(host, port)

    @app.middleware("http")
    async def _pin_host_header(request: Request, call_next):
        host_header = (request.headers.get("host") or "").strip().lower()
        if not host_header or host_header not in pinned_hosts:
            return JSONResponse({"detail": "untrusted Host header"}, status_code=403)
        return await call_next(request)

    if bento.enabled and create_bento_router is not None and bento.manifest is not None:
        app.include_router(
            create_bento_router(
                bento.manifest,
                registry=bento.registry,
                on_event=bento.on_event,
            )
        )

    extra_bento = APIRouter(prefix="/api/bento", tags=["bento"])

    @extra_bento.get("/inbox")
    def get_inbox() -> dict[str, Any]:
        return {"events": list(reversed(bento.inbox))}

    app.include_router(extra_bento)

    @app.get("/api/health")
    def health() -> dict[str, Any]:
        budget = mgr.get_memory_budget()
        return {
            "status": "ok",
            "app": "vm-vanguard",
            "version": "0.1.0",
            "target": mgr.target.value,
            "running_vms": budget.running_vm_count,
            "stopped_persistent_vms": budget.stopped_persistent_vm_count,
            "active_allocated_ram_mb": budget.active_allocated_ram_mb,
        }

    @app.get("/api/vms/ontology")
    def get_ontology() -> dict[str, Any]:
        return {
            "lifecycles": [e.value for e in VmLifecycleClass],
            "archetypes": [e.value for e in VmWorkloadArchetype],
            "power_states": [e.value for e in VmPowerState],
            "execution_targets": [e.value for e in VmExecutionTarget],
            "k8s_distributions": [e.value for e in K8sDistribution],
            "binary_acquisition_modes": [e.value for e in BinaryAcquisitionMode],
            "standards_count": len(VM_STANDARDS_REGISTRY),
            "standards": list_standards(),
        }

    @app.get("/api/vms")
    async def list_vms(
        sync: bool = False,
        x_bento_token: str | None = Header(default=None, alias=TOKEN_HEADER),
    ) -> dict[str, Any]:
        if sync:
            require_bento_token(x_bento_token)
            records = await mgr.sync_with_hypervisor()
        else:
            records = mgr.store.list_vms(include_destroyed=False)
        budget = mgr.get_memory_budget()
        return {
            "vms": [r.model_dump() for r in records],
            "memory_budget": budget.model_dump(),
        }

    @app.post("/api/vms/persistent", dependencies=[Depends(require_bento_token)])
    async def provision_persistent(
        spec: VmSpec,
        start_immediately: bool = True,
        bootstrap_k8s: bool = False,
    ) -> dict[str, Any]:
        rec = await mgr.provision_persistent_vm(
            spec,
            start_immediately=start_immediately,
            bootstrap_k8s=bootstrap_k8s,
        )
        return rec.model_dump()

    @app.post("/api/vms/preset/{preset}", dependencies=[Depends(require_bento_token)])
    async def provision_preset(
        preset: str,
        name: str = "",
        owner_bento: str = "vm-vanguard",
        start_immediately: bool = True,
    ) -> dict[str, Any]:
        spec = build_preset_vm_spec(preset, name=name, owner_bento=owner_bento)
        rec = await mgr.provision_persistent_vm(spec, start_immediately=start_immediately)
        return rec.model_dump()

    @app.post("/api/vms/ephemeral/run", dependencies=[Depends(require_bento_token)])
    async def run_ephemeral(req: EphemeralRunRequest) -> dict[str, Any]:
        rep = await mgr.run_ephemeral(
            req.command,
            image=req.image,
            cpus=req.cpus,
            memory_mb=req.memory_mb,
            allow_internet_access=req.allow_internet_access,
            working_dir=req.working_dir,
            env=req.env,
            timeout=req.timeout,
            owner_bento=req.owner_bento,
            correlation_id=req.correlation_id,
            seed_files=req.seed_files,
        )
        return rep.model_dump()

    @app.post("/api/vms/{vm_id}/start", dependencies=[Depends(require_bento_token)])
    async def start_vm(vm_id: str) -> dict[str, Any]:
        try:
            rec = await mgr.start_vm(vm_id)
            return rec.model_dump()
        except LookupError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @app.post("/api/vms/{vm_id}/stop", dependencies=[Depends(require_bento_token)])
    async def stop_vm(vm_id: str) -> dict[str, Any]:
        try:
            rec = await mgr.stop_vm(vm_id)
            return rec.model_dump()
        except LookupError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @app.post("/api/vms/{vm_id}/exec", dependencies=[Depends(require_bento_token)])
    async def exec_in_vm(vm_id: str, req: VmExecRequest) -> dict[str, Any]:
        try:
            rep = await mgr.exec_in_vm(
                vm_id,
                req.command,
                env=req.env,
                timeout=req.timeout,
                stop_after=req.stop_after,
            )
            return rep.model_dump()
        except LookupError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @app.post("/api/vms/{vm_id}/k8s/bootstrap", dependencies=[Depends(require_bento_token)])
    async def bootstrap_k8s(vm_id: str, spec: SingleBinaryK8sSpec | None = None) -> dict[str, Any]:
        try:
            return await mgr.bootstrap_single_binary_k8s(vm_id, k8s_spec=spec)
        except LookupError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @app.delete("/api/vms/{vm_id}", dependencies=[Depends(require_bento_token)])
    async def destroy_vm(vm_id: str, force_persistent: bool = False) -> dict[str, Any]:
        try:
            return await mgr.destroy_vm(vm_id, force_persistent=force_persistent)
        except LookupError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except Exception as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/api/vms/memory/reclaim", dependencies=[Depends(require_bento_token)])
    async def reclaim_memory(req: ReclaimMemoryRequest) -> dict[str, Any]:
        rep = await mgr.reclaim_memory_for_models(
            reason=req.reason,
            only_auto_yieldable=req.only_auto_yieldable,
        )
        return rep.model_dump()

    return app
