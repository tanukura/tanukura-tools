"""FastAPI application for Stream Steward — natively integrated with Tanukura Bento Suite."""

from __future__ import annotations

import ipaddress
import ntpath
import os
import re
from contextlib import asynccontextmanager
from pathlib import Path, PurePosixPath
from typing import Any
from urllib.parse import urlsplit

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel
from tanukura_bento import (
    BENTO_PORTS,
    BentoAppManifest,
    BentoEvent,
    BentoEventBus,
    BentoRegistry,
    bento_lifespan,
    create_bento_router,
    require_bento_token,
)

from stream_steward import __version__
from stream_steward.analyzer import analyze_stream_drift, run_sync_pipeline, scaffold_wrapper_contracts
from stream_steward.db import StewardStore
from stream_steward.logging_bus import clear_logs, get_logger, get_logs, set_verbose, setup_logging
from stream_steward.models import StewardOverview, TrackedStream, TriageClass

log = get_logger("api")
WEB_DIST_DIR = Path(__file__).resolve().parent / "web_dist"
DEFAULT_PORT = BENTO_PORTS["stream-steward"]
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
            log.warning("Ignoring invalid BENTO_ALLOWED_ORIGINS entry: %r", item.strip())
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
            log.warning("Ignoring invalid BENTO_ALLOWED_HOSTS entry: %r", item.strip())
    return hosts


class SyncRequest(BaseModel):
    dry_run: bool = True


class ScaffoldRequest(BaseModel):
    force: bool = False


def build_manifest(host: str = "127.0.0.1", port: int = DEFAULT_PORT) -> BentoAppManifest:
    return BentoAppManifest(
        app_id="stream-steward",
        name="Stream Steward",
        version=__version__,
        tier="tier2_cartridge",
        status="experimental",
        sunset_date="2027-01-31",
        description="Agnostic 3-stage upstream drift analyzer and isolated worktree wrapper sync pipeliner.",
        base_url=f"http://{host}:{port}",
        port=port,
        provides=["streams.drift", "streams.triage", "streams.sync_pipeline"],
        consumes=["pr.reviews", "models.vault"],
        event_topics=["stream.drift_detected", "stream.sync_completed"],
        event_subscriptions=["pr.reviewed", "model.verified", "cluster.*"],
    )


def create_app(
    store: StewardStore | None = None,
    registry: BentoRegistry | None = None,
    event_bus: BentoEventBus | None = None,
    host: str = "127.0.0.1",
    port: int = DEFAULT_PORT,
    register_bento: bool = True,
) -> FastAPI:
    setup_logging(verbose=True)
    db = store or StewardStore()
    reg = registry or BentoRegistry()
    bus = event_bus or BentoEventBus(registry=reg)
    manifest = build_manifest(host=host, port=port)

    bento_inbox: list[dict[str, Any]] = []

    def _on_bento_event(evt: BentoEvent) -> None:
        log.info("Received Bento event %s from %s", evt.topic, evt.source_app)
        bento_inbox.append(evt.model_dump())
        if len(bento_inbox) > 100:
            del bento_inbox[:-100]

    @asynccontextmanager
    async def lifespan(app_inst: FastAPI):
        if register_bento:
            async with bento_lifespan(app_inst, manifest, registry=reg):
                log.info("Stream Steward registered with Tanukura Bento Suite on %s", manifest.base_url)
                yield
        else:
            yield

    app = FastAPI(title="Stream Steward", version=__version__, lifespan=lifespan)
    app.state.store = db
    app.state.registry = reg
    app.state.event_bus = bus
    app.state.manifest = manifest
    app.state.bento_inbox = bento_inbox

    app.add_middleware(
        CORSMiddleware,
        allow_origins=_allowed_origins(host, port),
        allow_credentials=True,
        allow_methods=["GET", "POST", "PUT", "DELETE", "OPTIONS"],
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

    # Mount canonical /api/bento/* endpoints from tanukura-bento-suite
    app.include_router(create_bento_router(manifest, registry=reg, on_event=_on_bento_event))

    @app.get("/api/health")
    def health() -> dict[str, Any]:
        return {"status": "ok", "app": "stream-steward", "version": __version__}

    @app.get("/api/overview")
    def overview() -> dict[str, Any]:
        streams = db.list_streams()
        reports = db.list_reports(limit=30)
        syncs = db.list_sync_runs(limit=30)
        peers = [p.model_dump() for p in reg.discover_peers(verify_health=False, exclude_app_id=manifest.app_id)]
        counts = {
            "total": len(streams),
            "drifted": sum(1 for s in streams if s.classification in (TriageClass.BREAKING, TriageClass.NEW_FEATURE)),
            "breaking": sum(1 for s in streams if s.classification == TriageClass.BREAKING),
            "new_feature": sum(1 for s in streams if s.classification == TriageClass.NEW_FEATURE),
            "clean": sum(1 for s in streams if s.classification in (TriageClass.UP_TO_DATE, TriageClass.NO_OP)),
            "peers": len(peers),
        }
        return StewardOverview(
            settings=db.get_settings(),
            streams=streams,
            recent_reports=reports,
            recent_syncs=syncs,
            bento_peers=peers,
            counts=counts,
        ).model_dump()

    @app.get("/api/settings")
    def get_settings() -> dict[str, Any]:
        return db.get_settings().model_dump()

    @app.put("/api/settings", dependencies=[Depends(require_bento_token)])
    def update_settings(patch: dict[str, Any]) -> dict[str, Any]:
        return db.patch_settings(patch).model_dump()

    @app.get("/api/streams")
    def list_streams() -> list[dict[str, Any]]:
        return [s.model_dump() for s in db.list_streams()]

    @app.post("/api/streams", dependencies=[Depends(require_bento_token)])
    def upsert_stream(stream: TrackedStream) -> dict[str, Any]:
        saved = db.upsert_stream(stream)
        log.info("Saved tracked stream %s (%s)", saved.id, saved.name)
        return saved.model_dump()

    @app.delete("/api/streams/{stream_id}", dependencies=[Depends(require_bento_token)])
    def delete_stream(stream_id: str) -> dict[str, Any]:
        if not db.delete_stream(stream_id):
            raise HTTPException(status_code=404, detail="Stream not found")
        return {"deleted": stream_id}

    @app.post("/api/streams/{stream_id}/scaffold-contract", dependencies=[Depends(require_bento_token)])
    def scaffold_contract(stream_id: str, payload: ScaffoldRequest | None = None) -> dict[str, Any]:
        stream = db.get_stream(stream_id)
        if not stream:
            raise HTTPException(status_code=404, detail="Stream not found")
        try:
            res = scaffold_wrapper_contracts(stream, force=bool(payload and payload.force))
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from None
        if res.get("initial_sha") and not stream.pinned_sha:
            stream.pinned_sha = str(res["initial_sha"])
            db.upsert_stream(stream)
        return res

    @app.post("/api/streams/{stream_id}/analyze", dependencies=[Depends(require_bento_token)])
    def analyze_stream(stream_id: str, fetch: bool = False) -> dict[str, Any]:
        stream = db.get_stream(stream_id)
        if not stream:
            raise HTTPException(status_code=404, detail="Stream not found")
        settings = db.get_settings()
        updated, report = analyze_stream_drift(stream, settings=settings, fetch=fetch)
        db.upsert_stream(updated)
        db.record_report(report)

        if settings.publish_bento_events and report.classification in (TriageClass.BREAKING, TriageClass.NEW_FEATURE):
            bus.publish(
                "stream.drift_detected",
                source_app="stream-steward",
                payload={
                    "stream_id": updated.id,
                    "upstream_url": updated.upstream_url,
                    "commits_behind": report.commits_behind,
                    "classification": report.classification.value,
                    "surface_hits": report.surface_hits,
                    "summary": report.summary,
                },
                push_to_peers=True,
                async_push=True,
            )
        return {"stream": updated.model_dump(), "report": report.model_dump()}

    @app.post("/api/streams/{stream_id}/plan-sync", dependencies=[Depends(require_bento_token)])
    def plan_or_run_sync(stream_id: str, payload: SyncRequest | None = None) -> dict[str, Any]:
        stream = db.get_stream(stream_id)
        if not stream:
            raise HTTPException(status_code=404, detail="Stream not found")
        settings = db.get_settings()
        reports = db.list_reports(stream_id=stream_id, limit=1)
        latest_report = reports[0] if reports else None
        dry_run = True if payload is None else payload.dry_run
        run = run_sync_pipeline(stream, latest_report, settings=settings, dry_run=dry_run)
        db.record_sync_run(run)

        if not dry_run and settings.publish_bento_events:
            bus.publish(
                "stream.sync_completed",
                source_app="stream-steward",
                payload={
                    "stream_id": stream.id,
                    "branch_name": run.branch_name,
                    "from_sha": run.from_sha,
                    "to_sha": run.to_sha,
                    "status": run.status.value,
                    "tests_passed": run.tests_passed,
                },
                push_to_peers=True,
                async_push=True,
            )
        return run.model_dump()

    @app.get("/api/drift")
    def list_drift(stream_id: str | None = None, limit: int = 50) -> list[dict[str, Any]]:
        return [r.model_dump() for r in db.list_reports(stream_id=stream_id, limit=limit)]

    @app.get("/api/sync")
    def list_sync(stream_id: str | None = None, limit: int = 50) -> list[dict[str, Any]]:
        return [r.model_dump() for r in db.list_sync_runs(stream_id=stream_id, limit=limit)]

    @app.get("/api/logs")
    def logs_get(since_id: int = 0, level: str = "ALL", limit: int = 300) -> dict[str, Any]:
        return get_logs(since_id=since_id, level=level, limit=limit)

    @app.post("/api/logs/verbose", dependencies=[Depends(require_bento_token)])
    def logs_verbose(payload: dict[str, Any]) -> dict[str, Any]:
        return {"verbose": set_verbose(bool(payload.get("verbose", True)))}

    @app.post("/api/logs/clear", dependencies=[Depends(require_bento_token)])
    def logs_clear() -> dict[str, Any]:
        clear_logs()
        return {"ok": True}

    if WEB_DIST_DIR.exists() and (WEB_DIST_DIR / "index.html").exists():
        web_root = WEB_DIST_DIR.resolve()
        assets_dir = web_root / "assets"
        if assets_dir.exists():
            app.mount("/assets", StaticFiles(directory=str(assets_dir)), name="assets")

        def _resolve_spa_path(full_path: str) -> Path | None:
            if not full_path:
                return web_root
            if (
                "\x00" in full_path
                or "\\" in full_path
                or full_path.startswith("/")
                or ntpath.splitdrive(full_path)[0]
                or ":" in full_path
            ):
                return None
            if ".." in PurePosixPath(full_path).parts:
                return None
            try:
                candidate = (web_root / full_path).resolve()
            except (OSError, ValueError):
                return None
            if not candidate.is_relative_to(web_root):
                return None
            return candidate

        @app.get("/{full_path:path}")
        def serve_spa(full_path: str):
            if full_path == "api" or full_path.startswith("api/"):
                return JSONResponse({"detail": "Not found"}, status_code=404)
            candidate = _resolve_spa_path(full_path)
            if candidate is None:
                return JSONResponse({"detail": "Not found"}, status_code=404)
            try:
                is_file = bool(full_path) and candidate != web_root and candidate.is_file()
            except (OSError, ValueError):
                return JSONResponse({"detail": "Not found"}, status_code=404)
            if is_file:
                return FileResponse(str(candidate))
            try:
                index_file = (web_root / "index.html").resolve()
                has_index = index_file.is_relative_to(web_root) and index_file.is_file()
            except (OSError, ValueError):
                has_index = False
            if has_index:
                return FileResponse(str(index_file))
            return JSONResponse({"detail": "Frontend build not found"}, status_code=404)

    return app
