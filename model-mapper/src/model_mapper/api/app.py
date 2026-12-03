"""FastAPI application exposing the model-mapper engine and serving the desktop UI."""

from __future__ import annotations

from contextlib import asynccontextmanager
import ipaddress
import ntpath
import os
import re
import time
from pathlib import Path, PurePosixPath
from typing import Any
from urllib.parse import urlsplit

import yaml
from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from model_mapper import __version__
from model_mapper.adapters import get_adapter, list_adapter_metadata
from model_mapper.adapters.ollama import import_gguf_to_ollama
from model_mapper.config.models import (
    AdapterType,
    AppProfile,
    ExplicitMapping,
    LinkStrategy,
    Manifest,
    MappingRule,
    RuleMode,
)
from model_mapper.config.store import (
    load_manifest,
    load_settings,
    load_state,
    save_manifest,
    set_active_vault,
)
from model_mapper.core.bento_bridge import (
    DEFAULT_BENTO_PORT,
    ModelMapperBentoRuntime,
    require_bento_token,
)
from model_mapper.core.discovery import (
    CentralizeItemRequest,
    DiscoveredModel,
    centralize_models,
    compute_discovery_analytics,
    list_system_drives,
    scan_computer_for_models,
)
from model_mapper.core.doctor import run_doctor
from model_mapper.core.executor import execute_sync_plan
from model_mapper.core.graph import (
    build_graph_state,
    connect_graph_edge,
    disconnect_graph_edge,
)
from model_mapper.core.hf_taxonomy import get_taxonomy_catalog
from model_mapper.core.ingest import (
    IngestItemRequest,
    execute_ingest,
    scan_for_ingest,
)
from model_mapper.core.logging_bus import (
    clear_logs,
    get_logger,
    get_logs,
    set_verbose,
    setup_logging,
)
from model_mapper.core.ntfs import (
    open_in_explorer,
    open_windows_dev_settings,
    set_readonly,
    set_user_env_var,
)
from model_mapper.core.planner import build_sync_plan
from model_mapper.core.restore import (
    create_restore_point,
    delete_restore_point,
    get_restore_point_details,
    list_restore_points,
    revert_restore_point,
)
from model_mapper.core.vault import (
    compute_vault_stats,
    enforce_vault_readonly,
    execute_vault_organization,
    init_vault,
    plan_vault_organization,
    scan_vault_grouped,
    scan_vault_models,
)
from model_mapper.core.verify import (
    cancel_verify_job,
    compute_file_sha256,
    delete_quarantined_model,
    get_verify_job,
    list_hf_repo_weight_files,
    list_quarantined_models,
    quarantine_vault_units,
    restore_quarantined_model,
    search_hf_repos,
    smart_search_hf_repos,
    start_bulk_verify_job,
    start_replace_from_hf_job,
    start_verify_job,
    verify_model_against_hf,
)

WEB_DIST_DIR = Path(__file__).resolve().parent.parent / "web_dist"


class VaultInitRequest(BaseModel):
    root: str
    create_categories: bool = True


class VaultConfigUpdate(BaseModel):
    protect_readonly: bool | None = None
    default_link_strategy: LinkStrategy | None = None
    categories: dict[str, str] | None = None


class CreateAppRequest(BaseModel):
    name: str
    adapter: AdapterType
    root_path: str
    enabled: bool = True
    strategy_override: LinkStrategy | None = None
    options: dict[str, Any] = Field(default_factory=dict)
    add_default_rules: bool = True


class UpdateAppRequest(BaseModel):
    name: str | None = None
    root_path: str | None = None
    enabled: bool | None = None
    strategy_override: LinkStrategy | None = None
    options: dict[str, Any] | None = None


class CreateRuleRequest(BaseModel):
    name: str = ""
    app_id: str
    source_category: str = ""
    source_subpath: str = ""
    glob: str = "**/*"
    exclude_globs: list[str] = Field(default_factory=list)
    mode: RuleMode = RuleMode.FILES
    target_subpath: str = ""
    flatten: bool = False
    link_mode: LinkStrategy = LinkStrategy.AUTO
    enabled: bool = True


class CreateMappingRequest(BaseModel):
    app_id: str | None = None
    source: str
    target: str
    link_mode: LinkStrategy = LinkStrategy.AUTO
    enabled: bool = True
    note: str = ""


class SyncPlanRequest(BaseModel):
    app_id: str | None = None
    include_prune: bool = True


class SyncExecuteRequest(BaseModel):
    app_id: str | None = None
    dry_run: bool = False
    prune: bool = True
    replace_conflicts: bool = False


class IngestScanRequest(BaseModel):
    scan_dir: str
    app_id: str | None = None
    min_size_bytes: int = 0


class IngestExecuteRequest(BaseModel):
    items: list[IngestItemRequest]


class ReadOnlyRequest(BaseModel):
    path: str | None = None
    readonly: bool = True


class SetEnvRequest(BaseModel):
    name: str
    value: str


class OpenPathRequest(BaseModel):
    path: str


class OllamaImportRequest(BaseModel):
    gguf_path: str
    model_name: str
    execute: bool = False


class OllamaAdoptBlobRequest(BaseModel):
    blob_path: str
    suggested_filename: str
    app_id: str | None = None


class OrganizeVaultRequest(BaseModel):
    unit_ids: list[str] | None = None


class DiscoveryScanRequest(BaseModel):
    mode: str = "smart"  # smart | drives | custom
    drives: list[str] = Field(default_factory=list)
    custom_dirs: list[str] = Field(default_factory=list)
    min_size_mb: float = 10.0


class DiscoveryProjectRequest(BaseModel):
    items: list[DiscoveredModel]


class DiscoveryCentralizeRequest(BaseModel):
    items: list[CentralizeItemRequest]


class VerboseToggleRequest(BaseModel):
    verbose: bool


class CreateRestorePointRequest(BaseModel):
    label: str = "Manual Restore Point"


class RevertRestorePointRequest(BaseModel):
    dry_run: bool = False


class VerifyModelRequest(BaseModel):
    unit_id: str
    repo_id: str | None = None
    revision: str = "main"
    compute_sha256: bool = True
    auto_match: bool = False


class BulkVerifyRequest(BaseModel):
    unit_ids: list[str] | None = None
    skip_verified: bool = True


class QuarantineRequest(BaseModel):
    unit_ids: list[str]
    reasons: dict[str, str] = Field(default_factory=dict)


class QuarantineRestoreRequest(BaseModel):
    quarantine_rel_path: str


class QuarantineVerifyRequest(BaseModel):
    quarantine_rel_path: str
    repo_id: str | None = None
    revision: str = "main"
    compute_sha256: bool = True
    auto_match: bool = False


class ReplaceFromHFRequest(BaseModel):
    unit_id: str
    repo_id: str
    remote_paths: list[str]
    revision: str = "main"
    keep_original_filename: bool = False


class HashFileRequest(BaseModel):
    path: str


class GraphConnectRequest(BaseModel):
    model_id: str
    app_id: str
    slot_id: str
    scope_level: str = "quant"  # family | version | variant | quant
    auto_sync: bool = True


class GraphDisconnectRequest(BaseModel):
    mapping_id: str | None = None
    mapping_ids: list[str] = Field(default_factory=list)
    prune_link: bool = True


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
            get_logger("api").warning("Ignoring invalid BENTO_ALLOWED_ORIGINS entry: %r", item.strip())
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
            get_logger("api").warning("Ignoring invalid BENTO_ALLOWED_HOSTS entry: %r", item.strip())
    return hosts


def _require_vault() -> tuple[str, Manifest]:
    settings = load_settings()
    if not settings.active_vault:
        raise HTTPException(status_code=400, detail="No active Model Vault configured yet.")
    manifest = load_manifest(settings.active_vault)
    return settings.active_vault, manifest


def create_app(
    host: str = "127.0.0.1",
    port: int = DEFAULT_BENTO_PORT,
    register_bento: bool = False,
    bento_registry: Any | None = None,
    bento_event_bus: Any | None = None,
) -> FastAPI:
    setup_logging(verbose=True)
    api_log = get_logger("api")
    bento = ModelMapperBentoRuntime(
        host=host,
        port=port,
        registry=bento_registry,
        event_bus=bento_event_bus,
    )

    @asynccontextmanager
    async def lifespan(app_inst: FastAPI):
        async with bento.lifespan_context(app_inst, register=register_bento):
            yield

    app = FastAPI(title="model-mapper API", version=__version__, lifespan=lifespan)
    app.state.bento = bento
    bento.mount(app)

    app.add_middleware(
        CORSMiddleware,
        allow_origins=_allowed_origins(host, port),
        allow_credentials=True,
        allow_methods=["GET", "POST", "PUT", "DELETE", "OPTIONS"],
        allow_headers=["Content-Type", "X-Bento-Token"],
    )

    @app.middleware("http")
    async def log_requests(request: Request, call_next):
        start = time.perf_counter()
        response = await call_next(request)
        ms = (time.perf_counter() - start) * 1000.0
        path = request.url.path
        # Avoid noisy recursion when UI polls /api/logs
        if path.startswith("/api/") and not path.startswith("/api/logs"):
            if response.status_code >= 500:
                api_log.error("%s %s -> %d (%.1f ms)", request.method, path, response.status_code, ms)
            elif response.status_code >= 400:
                api_log.warning("%s %s -> %d (%.1f ms)", request.method, path, response.status_code, ms)
            else:
                api_log.debug("%s %s -> %d (%.1f ms)", request.method, path, response.status_code, ms)
        return response

    # Registered last so it executes outermost, rejecting untrusted Host headers before CORS/logging/routes.
    pinned_hosts = _allowed_hosts(host, port)

    @app.middleware("http")
    async def _pin_host_header(request: Request, call_next):
        host_header = (request.headers.get("host") or "").strip().lower()
        if not host_header or host_header not in pinned_hosts:
            return JSONResponse({"detail": "untrusted Host header"}, status_code=403)
        return await call_next(request)

    @app.get("/api/health")
    def health() -> dict[str, Any]:
        return {"status": "ok", "version": __version__}

    @app.get("/api/taxonomy")
    def api_taxonomy() -> dict[str, Any]:
        return get_taxonomy_catalog()

    @app.get("/api/logs")
    def api_get_logs(since_id: int = 0, level: str = "ALL", limit: int = 400) -> dict[str, Any]:
        return get_logs(since_id=since_id, level=level, limit=limit)

    @app.post("/api/logs/verbose", dependencies=[Depends(require_bento_token)])
    def api_set_verbose(req: VerboseToggleRequest) -> dict[str, Any]:
        val = set_verbose(req.verbose)
        return {"verbose": val}

    @app.post("/api/logs/clear", dependencies=[Depends(require_bento_token)])
    def api_clear_logs() -> dict[str, Any]:
        clear_logs()
        return {"cleared": True}

    @app.get("/api/settings")
    def get_settings() -> dict[str, Any]:
        settings = load_settings()
        active_exists = bool(settings.active_vault and os.path.isdir(settings.active_vault))
        return {
            "settings": settings.model_dump(mode="json"),
            "active_vault_exists": active_exists,
        }

    @app.post("/api/vault/init", dependencies=[Depends(require_bento_token)])
    def api_init_vault(req: VaultInitRequest) -> dict[str, Any]:
        if not req.root.strip():
            raise HTTPException(status_code=400, detail="Vault root path is required.")
        manifest = init_vault(req.root.strip(), create_categories=req.create_categories)
        return {
            "manifest": manifest.model_dump(mode="json"),
            "settings": load_settings().model_dump(mode="json"),
        }

    @app.post("/api/vault/select", dependencies=[Depends(require_bento_token)])
    def api_select_vault(req: VaultInitRequest) -> dict[str, Any]:
        root = Path(req.root.strip()).resolve()
        if not root.is_dir():
            raise HTTPException(status_code=404, detail=f"Directory not found: {root}")
        set_active_vault(root)
        manifest = load_manifest(root)
        return {
            "manifest": manifest.model_dump(mode="json"),
            "settings": load_settings().model_dump(mode="json"),
        }

    @app.get("/api/vault/manifest")
    def api_get_manifest() -> dict[str, Any]:
        _, manifest = _require_vault()
        return manifest.model_dump(mode="json")

    @app.get("/api/manifest/yaml")
    def api_get_manifest_yaml() -> dict[str, str]:
        _, manifest = _require_vault()
        text = yaml.safe_dump(
            manifest.model_dump(mode="json"),
            sort_keys=False,
            allow_unicode=True,
            default_flow_style=False,
        )
        return {"yaml": text}

    @app.put("/api/vault/config", dependencies=[Depends(require_bento_token)])
    def api_update_vault_config(req: VaultConfigUpdate) -> dict[str, Any]:
        _, manifest = _require_vault()
        if req.protect_readonly is not None:
            manifest.vault.protect_readonly = req.protect_readonly
        if req.default_link_strategy is not None:
            manifest.vault.default_link_strategy = req.default_link_strategy
        if req.categories is not None:
            manifest.vault.categories = req.categories
            for rel in req.categories.values():
                (Path(manifest.vault.root) / rel).mkdir(parents=True, exist_ok=True)
        save_manifest(manifest)
        return manifest.model_dump(mode="json")

    @app.get("/api/vault/stats")
    def api_vault_stats() -> dict[str, Any]:
        vault_root, manifest = _require_vault()
        state = load_state(vault_root)
        stats = compute_vault_stats(manifest, state)
        return {
            "stats": stats.model_dump(mode="json"),
            "last_sync_at": state.last_sync_at,
            "apps_count": len(manifest.apps),
            "enabled_apps_count": len([a for a in manifest.apps if a.enabled]),
            "rules_count": len(manifest.rules),
            "mappings_count": len(manifest.mappings),
        }

    @app.get("/api/vault/models")
    def api_vault_models(include_non_models: bool = False) -> dict[str, Any]:
        vault_root, manifest = _require_vault()
        state = load_state(vault_root)
        models = scan_vault_models(manifest, state=state, include_non_models=include_non_models)
        return {
            "models": [m.model_dump(mode="json") for m in models],
            "categories": manifest.vault.categories,
        }

    @app.get("/api/vault/grouped")
    def api_vault_grouped() -> dict[str, Any]:
        vault_root, manifest = _require_vault()
        state = load_state(vault_root)
        return scan_vault_grouped(manifest, state=state)

    # --- Hugging Face Xet Pointer & SHA-256 Verification ---

    @app.get("/api/verify/hf-search")
    def api_verify_hf_search(
        q: str = "",
        limit: int = 8,
        unit_id: str | None = None,
        probe: bool = True,
    ) -> dict[str, Any]:
        if unit_id:
            vault_root, manifest = _require_vault()
            state = load_state(vault_root)
            grouped = scan_vault_grouped(manifest, state=state)
            unit = next((u for u in grouped["units"] if u["id"] == unit_id), None)
            if unit:
                repos, _ = smart_search_hf_repos(
                    query=q.strip() or unit["name"],
                    local_files=unit.get("files", []),
                    variant_group=unit.get("variant_group", ""),
                    family=unit.get("family", ""),
                    limit=limit,
                    probe_top=5 if probe else 0,
                )
                return {"repos": repos}
        return {"repos": search_hf_repos(q, limit=limit)}

    @app.post("/api/verify/model", dependencies=[Depends(require_bento_token)])
    def api_verify_model(req: VerifyModelRequest) -> dict[str, Any]:
        vault_root, manifest = _require_vault()
        state = load_state(vault_root)
        grouped = scan_vault_grouped(manifest, state=state)
        unit = next((u for u in grouped["units"] if u["id"] == req.unit_id), None)
        if not unit:
            raise HTTPException(status_code=404, detail=f"Vault model not found: {req.unit_id}")
        report = verify_model_against_hf(
            vault_root=vault_root,
            unit_id=unit["id"],
            model_name=unit["name"],
            unit_abs_path=unit["abs_path"],
            local_files=unit.get("files", []),
            repo_id=req.repo_id,
            revision=req.revision,
            compute_sha256=req.compute_sha256,
            auto_match=req.auto_match,
            variant_group=unit.get("variant_group", ""),
            family=unit.get("family", ""),
        )
        return report.model_dump(mode="json")

    @app.post("/api/verify/start", dependencies=[Depends(require_bento_token)])
    def api_verify_start(req: VerifyModelRequest) -> dict[str, Any]:
        vault_root, manifest = _require_vault()
        state = load_state(vault_root)
        grouped = scan_vault_grouped(manifest, state=state)
        unit = next((u for u in grouped["units"] if u["id"] == req.unit_id), None)
        if not unit:
            raise HTTPException(status_code=404, detail=f"Vault model not found: {req.unit_id}")
        job_id = start_verify_job(
            vault_root=vault_root,
            unit_id=unit["id"],
            model_name=unit["name"],
            unit_abs_path=unit["abs_path"],
            local_files=unit.get("files", []),
            repo_id=req.repo_id,
            revision=req.revision,
            compute_sha256=req.compute_sha256,
            auto_match=req.auto_match,
            variant_group=unit.get("variant_group", ""),
            family=unit.get("family", ""),
        )
        return {"job_id": job_id}

    @app.get("/api/verify/jobs/{job_id}")
    def api_verify_job_status(job_id: str) -> dict[str, Any]:
        job = get_verify_job(job_id)
        if job is None:
            raise HTTPException(status_code=404, detail=f"Verification job not found: {job_id}")
        return job

    @app.post("/api/verify/jobs/{job_id}/cancel", dependencies=[Depends(require_bento_token)])
    def api_verify_job_cancel(job_id: str) -> dict[str, Any]:
        ok = cancel_verify_job(job_id)
        if not ok:
            raise HTTPException(status_code=404, detail=f"Verification job not found: {job_id}")
        return {"job_id": job_id, "cancelled": True}

    @app.post("/api/verify/bulk/start", dependencies=[Depends(require_bento_token)])
    def api_verify_bulk_start(req: BulkVerifyRequest) -> dict[str, Any]:
        vault_root, manifest = _require_vault()
        state = load_state(vault_root)
        grouped = scan_vault_grouped(manifest, state=state)
        units = grouped["units"]
        if req.unit_ids is not None:
            allow = set(req.unit_ids)
            units = [u for u in units if u["id"] in allow]
        job_id = start_bulk_verify_job(
            vault_root=vault_root,
            units=units,
            skip_verified=req.skip_verified,
        )
        return {"job_id": job_id, "total": len(units)}

    @app.get("/api/verify/quarantine")
    def api_list_quarantine() -> dict[str, Any]:
        vault_root, _ = _require_vault()
        return {"items": list_quarantined_models(vault_root)}

    @app.post("/api/verify/quarantine", dependencies=[Depends(require_bento_token)])
    def api_quarantine_units(req: QuarantineRequest) -> dict[str, Any]:
        vault_root, manifest = _require_vault()
        state = load_state(vault_root)
        grouped = scan_vault_grouped(manifest, state=state)
        allow = set(req.unit_ids)
        targets = [u for u in grouped["units"] if u["id"] in allow]
        results = quarantine_vault_units(vault_root, manifest, state, targets, reasons=req.reasons)
        if results:
            bento.publish(
                "model.quarantined",
                {
                    "vault_root": vault_root,
                    "unit_ids": req.unit_ids,
                    "count": len(results),
                },
            )
        return {"results": results}

    @app.post("/api/verify/quarantine/restore", dependencies=[Depends(require_bento_token)])
    def api_quarantine_restore(req: QuarantineRestoreRequest) -> dict[str, Any]:
        vault_root, _ = _require_vault()
        try:
            return restore_quarantined_model(vault_root, req.quarantine_rel_path)
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except (FileExistsError, ValueError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.get("/api/verify/hf-tree")
    def api_verify_hf_tree(repo_id: str, revision: str = "main") -> dict[str, Any]:
        try:
            files = list_hf_repo_weight_files(repo_id, revision=revision)
            return {"repo_id": repo_id, "revision": revision, "files": files}
        except Exception as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/api/verify/replace/start", dependencies=[Depends(require_bento_token)])
    def api_verify_replace_start(req: ReplaceFromHFRequest) -> dict[str, Any]:
        vault_root, manifest = _require_vault()
        state = load_state(vault_root)
        grouped = scan_vault_grouped(manifest, state=state)
        unit = next((u for u in grouped["units"] if u["id"] == req.unit_id), None)
        if not unit:
            raise HTTPException(status_code=404, detail=f"Vault model not found: {req.unit_id}")
        job_id = start_replace_from_hf_job(
            vault_root=vault_root,
            manifest=manifest,
            state=state,
            unit=unit,
            repo_id=req.repo_id,
            remote_paths=req.remote_paths,
            revision=req.revision,
            keep_original_filename=req.keep_original_filename,
        )
        return {"job_id": job_id}

    @app.post("/api/verify/quarantine/delete", dependencies=[Depends(require_bento_token)])
    def api_quarantine_delete(req: QuarantineRestoreRequest) -> dict[str, Any]:
        vault_root, _ = _require_vault()
        try:
            return delete_quarantined_model(vault_root, req.quarantine_rel_path)
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/api/verify/quarantine/verify", dependencies=[Depends(require_bento_token)])
    def api_quarantine_verify_start(req: QuarantineVerifyRequest) -> dict[str, Any]:
        vault_root, _ = _require_vault()
        q_items = list_quarantined_models(vault_root)
        rec = next((i for i in q_items if i.get("quarantine_rel_path") == req.quarantine_rel_path), None)
        if not rec:
            raise HTTPException(status_code=404, detail=f"Quarantined model not found: {req.quarantine_rel_path}")
        abs_p = Path(rec["abs_path"])
        local_files: list[dict[str, Any]] = []
        if abs_p.is_dir():
            for dp, _, fns in os.walk(abs_p):
                for fn in fns:
                    fp = Path(dp) / fn
                    if fp.suffix.lower() in (".safetensors", ".gguf", ".ggml", ".ckpt", ".pt", ".pth", ".bin", ".onnx"):
                        local_files.append(
                            {
                                "name": fn,
                                "rel_path": fp.relative_to(abs_p).as_posix(),
                                "abs_path": str(fp),
                                "size_bytes": fp.stat().st_size,
                            }
                        )
        elif abs_p.is_file():
            local_files.append(
                {
                    "name": abs_p.name,
                    "rel_path": rec.get("original_rel_path", abs_p.name),
                    "abs_path": str(abs_p),
                    "size_bytes": abs_p.stat().st_size,
                }
            )
        job_id = start_verify_job(
            vault_root=vault_root,
            unit_id=rec.get("unit_id", req.quarantine_rel_path),
            model_name=rec.get("model_name", abs_p.name),
            unit_abs_path=abs_p,
            local_files=local_files,
            repo_id=req.repo_id,
            revision=req.revision,
            compute_sha256=req.compute_sha256,
            auto_match=req.auto_match,
            variant_group=rec.get("variant_group", ""),
            family=rec.get("family", ""),
        )
        return {"job_id": job_id}

    @app.post("/api/verify/hash-file", dependencies=[Depends(require_bento_token)])
    def api_verify_hash_file(req: HashFileRequest) -> dict[str, Any]:
        vault_root, _ = _require_vault()
        p = Path(req.path)
        if not p.is_file():
            raise HTTPException(status_code=404, detail=f"File not found: {req.path}")
        digest = compute_file_sha256(p, vault_root=vault_root)
        return {"path": str(p), "size_bytes": p.stat().st_size, "sha256": digest}

    # --- Node-Based Mapping Graph (xyflow) ---

    @app.get("/api/graph/state")
    def api_graph_state() -> dict[str, Any]:
        vault_root, manifest = _require_vault()
        state = load_state(vault_root)
        return build_graph_state(manifest, state)

    @app.post("/api/graph/connect", dependencies=[Depends(require_bento_token)])
    def api_graph_connect(req: GraphConnectRequest) -> dict[str, Any]:
        vault_root, manifest = _require_vault()
        state = load_state(vault_root)
        try:
            res = connect_graph_edge(
                manifest=manifest,
                state=state,
                model_id=req.model_id,
                app_id=req.app_id,
                slot_id=req.slot_id,
                auto_sync=req.auto_sync,
                scope_level=req.scope_level,
            )
            bento.publish(
                "model.linked",
                {
                    "vault_root": vault_root,
                    "model_id": req.model_id,
                    "app_id": req.app_id,
                    "slot_id": req.slot_id,
                    "scope_level": req.scope_level,
                },
            )
            return res
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/api/graph/disconnect", dependencies=[Depends(require_bento_token)])
    def api_graph_disconnect(req: GraphDisconnectRequest) -> dict[str, Any]:
        vault_root, manifest = _require_vault()
        state = load_state(vault_root)
        try:
            return disconnect_graph_edge(
                manifest=manifest,
                state=state,
                mapping_id=req.mapping_id,
                mapping_ids=req.mapping_ids or None,
                prune_link=req.prune_link,
            )
        except ValueError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @app.get("/api/vault/organize/plan")
    @app.post("/api/vault/organize/plan", dependencies=[Depends(require_bento_token)])
    def api_vault_organize_plan() -> dict[str, Any]:
        _, manifest = _require_vault()
        moves = plan_vault_organization(manifest)
        return {"moves": [m.model_dump(mode="json") for m in moves]}

    @app.post("/api/vault/organize/execute", dependencies=[Depends(require_bento_token)])
    def api_vault_organize_execute(req: OrganizeVaultRequest) -> dict[str, Any]:
        vault_root, manifest = _require_vault()
        state = load_state(vault_root)
        results = execute_vault_organization(manifest, state, unit_ids=req.unit_ids)
        return {"results": results}

    # --- Computer-Wide Discovery & Centralization ---

    @app.get("/api/discovery/drives")
    def api_discovery_drives() -> dict[str, Any]:
        vault_root, _ = _require_vault()
        drives = list_system_drives(vault_root)
        vault_drive = next((d.drive for d in drives if d.is_vault_drive), "")
        return {
            "vault_root": vault_root,
            "vault_drive": vault_drive,
            "drives": [d.model_dump(mode="json") for d in drives],
        }

    @app.post("/api/discovery/scan", dependencies=[Depends(require_bento_token)])
    def api_discovery_scan(req: DiscoveryScanRequest) -> dict[str, Any]:
        _, manifest = _require_vault()
        report = scan_computer_for_models(
            manifest=manifest,
            mode=req.mode,
            drives=req.drives or None,
            custom_dirs=req.custom_dirs or None,
            min_size_mb=req.min_size_mb,
        )
        return report.model_dump(mode="json")

    @app.post("/api/discovery/project", dependencies=[Depends(require_bento_token)])
    def api_discovery_project(req: DiscoveryProjectRequest) -> dict[str, Any]:
        _, manifest = _require_vault()
        origins, projections, summary = compute_discovery_analytics(req.items, manifest)
        return {
            "origins": [o.model_dump(mode="json") for o in origins],
            "projections": [p.model_dump(mode="json") for p in projections],
            "summary": summary,
        }

    @app.post("/api/discovery/centralize", dependencies=[Depends(require_bento_token)])
    def api_discovery_centralize(req: DiscoveryCentralizeRequest) -> dict[str, Any]:
        vault_root, manifest = _require_vault()
        state = load_state(vault_root)
        results = centralize_models(req.items, manifest, state)
        return {"results": [r.model_dump(mode="json") for r in results]}

    @app.post("/api/vault/readonly", dependencies=[Depends(require_bento_token)])
    def api_vault_readonly(req: ReadOnlyRequest) -> dict[str, Any]:
        _, manifest = _require_vault()
        if req.path:
            ok = set_readonly(req.path, req.readonly)
            return {"path": req.path, "readonly": req.readonly, "success": ok}
        res = enforce_vault_readonly(manifest, readonly=req.readonly)
        return {"readonly": req.readonly, **res}

    # --- Adapters & Apps ---

    @app.get("/api/adapters")
    def api_adapters() -> dict[str, Any]:
        return {"adapters": list_adapter_metadata()}

    @app.get("/api/apps")
    def api_list_apps() -> dict[str, Any]:
        _, manifest = _require_vault()
        enriched = []
        for a in manifest.apps:
            adapter = get_adapter(a.adapter)
            enriched.append(
                {
                    **a.model_dump(mode="json"),
                    "adapter_display_name": adapter.display_name,
                    "adapter_category": adapter.category,
                    "status": adapter.inspect_status(a, manifest),
                }
            )
        return {"apps": enriched}

    @app.post("/api/apps", dependencies=[Depends(require_bento_token)])
    def api_create_app(req: CreateAppRequest) -> dict[str, Any]:
        _, manifest = _require_vault()
        adapter = get_adapter(req.adapter)
        merged_opts = {**adapter.default_options, **req.options}
        profile = AppProfile(
            name=req.name.strip() or adapter.display_name,
            adapter=req.adapter,
            root_path=req.root_path.strip(),
            enabled=req.enabled,
            strategy_override=req.strategy_override,
            options=merged_opts,
        )
        manifest.apps.append(profile)
        created_rules: list[MappingRule] = []
        if req.add_default_rules:
            created_rules = adapter.default_rules(profile, manifest)
            manifest.rules.extend(created_rules)
        save_manifest(manifest)
        return {
            "app": profile.model_dump(mode="json"),
            "created_rules": [r.model_dump(mode="json") for r in created_rules],
        }

    @app.put("/api/apps/{app_id}", dependencies=[Depends(require_bento_token)])
    def api_update_app(app_id: str, req: UpdateAppRequest) -> dict[str, Any]:
        _, manifest = _require_vault()
        target = next((a for a in manifest.apps if a.id == app_id), None)
        if not target:
            raise HTTPException(status_code=404, detail="App not found")
        if req.name is not None:
            target.name = req.name
        if req.root_path is not None:
            target.root_path = req.root_path
        if req.enabled is not None:
            target.enabled = req.enabled
        if req.strategy_override is not None:
            target.strategy_override = req.strategy_override
        if req.options is not None:
            target.options = {**target.options, **req.options}
        save_manifest(manifest)
        return {"app": target.model_dump(mode="json")}

    @app.delete("/api/apps/{app_id}", dependencies=[Depends(require_bento_token)])
    def api_delete_app(app_id: str, delete_rules: bool = True) -> dict[str, Any]:
        _, manifest = _require_vault()
        before = len(manifest.apps)
        manifest.apps = [a for a in manifest.apps if a.id != app_id]
        if len(manifest.apps) == before:
            raise HTTPException(status_code=404, detail="App not found")
        if delete_rules:
            manifest.rules = [r for r in manifest.rules if r.app_id != app_id]
            manifest.mappings = [m for m in manifest.mappings if m.app_id != app_id]
        save_manifest(manifest)
        return {"deleted": app_id}

    @app.post("/api/apps/{app_id}/ollama/import", dependencies=[Depends(require_bento_token)])
    def api_ollama_import(app_id: str, req: OllamaImportRequest) -> dict[str, Any]:
        vault_root, manifest = _require_vault()
        app_obj = next((a for a in manifest.apps if a.id == app_id), None)
        if not app_obj or app_obj.adapter != AdapterType.OLLAMA:
            raise HTTPException(status_code=404, detail="Ollama app profile not found")
        return import_gguf_to_ollama(
            gguf_path=req.gguf_path,
            model_name=req.model_name,
            vault_root=vault_root,
            execute=req.execute,
        )

    @app.post("/api/apps/{app_id}/ollama/adopt-blob", dependencies=[Depends(require_bento_token)])
    def api_ollama_adopt_blob(app_id: str, req: OllamaAdoptBlobRequest) -> dict[str, Any]:
        vault_root, manifest = _require_vault()
        state = load_state(vault_root)
        res = execute_ingest(
            items=[
                IngestItemRequest(
                    source_path=req.blob_path,
                    vault_category="gguf",
                    subfolder="ollama",
                    target_filename=req.suggested_filename,
                    app_id=app_id,
                    link_back=True,
                    record_mapping=True,
                )
            ],
            manifest=manifest,
            state=state,
        )
        return {"result": res[0].model_dump(mode="json") if res else None}

    # --- Rules & Explicit Mappings ---

    @app.get("/api/rules")
    def api_list_rules() -> dict[str, Any]:
        _, manifest = _require_vault()
        return {"rules": [r.model_dump(mode="json") for r in manifest.rules]}

    @app.post("/api/rules", dependencies=[Depends(require_bento_token)])
    def api_create_rule(req: CreateRuleRequest) -> dict[str, Any]:
        _, manifest = _require_vault()
        rule = MappingRule(**req.model_dump())
        manifest.rules.append(rule)
        save_manifest(manifest)
        return {"rule": rule.model_dump(mode="json")}

    @app.put("/api/rules/{rule_id}", dependencies=[Depends(require_bento_token)])
    def api_update_rule(rule_id: str, req: CreateRuleRequest) -> dict[str, Any]:
        _, manifest = _require_vault()
        idx = next((i for i, r in enumerate(manifest.rules) if r.id == rule_id), None)
        if idx is None:
            raise HTTPException(status_code=404, detail="Rule not found")
        updated = MappingRule(id=rule_id, **req.model_dump())
        manifest.rules[idx] = updated
        save_manifest(manifest)
        return {"rule": updated.model_dump(mode="json")}

    @app.delete("/api/rules/{rule_id}", dependencies=[Depends(require_bento_token)])
    def api_delete_rule(rule_id: str) -> dict[str, Any]:
        _, manifest = _require_vault()
        manifest.rules = [r for r in manifest.rules if r.id != rule_id]
        save_manifest(manifest)
        return {"deleted": rule_id}

    @app.get("/api/mappings")
    def api_list_mappings() -> dict[str, Any]:
        _, manifest = _require_vault()
        return {"mappings": [m.model_dump(mode="json") for m in manifest.mappings]}

    @app.post("/api/mappings", dependencies=[Depends(require_bento_token)])
    def api_create_mapping(req: CreateMappingRequest) -> dict[str, Any]:
        _, manifest = _require_vault()
        mapping = ExplicitMapping(**req.model_dump())
        manifest.mappings.append(mapping)
        save_manifest(manifest)
        return {"mapping": mapping.model_dump(mode="json")}

    @app.put("/api/mappings/{mapping_id}", dependencies=[Depends(require_bento_token)])
    def api_update_mapping(mapping_id: str, req: CreateMappingRequest) -> dict[str, Any]:
        _, manifest = _require_vault()
        idx = next((i for i, m in enumerate(manifest.mappings) if m.id == mapping_id), None)
        if idx is None:
            raise HTTPException(status_code=404, detail="Mapping not found")
        updated = ExplicitMapping(id=mapping_id, **req.model_dump())
        manifest.mappings[idx] = updated
        save_manifest(manifest)
        return {"mapping": updated.model_dump(mode="json")}

    @app.delete("/api/mappings/{mapping_id}", dependencies=[Depends(require_bento_token)])
    def api_delete_mapping(mapping_id: str) -> dict[str, Any]:
        _, manifest = _require_vault()
        manifest.mappings = [m for m in manifest.mappings if m.id != mapping_id]
        save_manifest(manifest)
        return {"deleted": mapping_id}

    # --- Sync ---

    @app.post("/api/sync/plan", dependencies=[Depends(require_bento_token)])
    def api_sync_plan(req: SyncPlanRequest) -> dict[str, Any]:
        vault_root, manifest = _require_vault()
        state = load_state(vault_root)
        plan = build_sync_plan(
            manifest=manifest,
            state=state,
            app_id_filter=req.app_id,
            include_prune=req.include_prune,
        )
        return plan.model_dump(mode="json")

    @app.post("/api/sync/execute", dependencies=[Depends(require_bento_token)])
    def api_sync_execute(req: SyncExecuteRequest) -> dict[str, Any]:
        vault_root, manifest = _require_vault()
        state = load_state(vault_root)
        plan = build_sync_plan(
            manifest=manifest,
            state=state,
            app_id_filter=req.app_id,
            include_prune=req.prune,
        )
        result = execute_sync_plan(
            manifest=manifest,
            state=state,
            plan=plan,
            dry_run=req.dry_run,
            prune=req.prune,
            replace_conflicts=req.replace_conflicts,
        )
        if not req.dry_run and result.succeeded > 0:
            bento.publish(
                "model.linked",
                {
                    "vault_root": vault_root,
                    "app_id": req.app_id or "all",
                    "succeeded": result.succeeded,
                    "failed": result.failed,
                },
            )
        return {
            "plan": plan.model_dump(mode="json"),
            "result": result.model_dump(mode="json"),
        }

    # --- Ingest / Adopt ---

    @app.post("/api/ingest/scan", dependencies=[Depends(require_bento_token)])
    def api_ingest_scan(req: IngestScanRequest) -> dict[str, Any]:
        _, manifest = _require_vault()
        if not os.path.isdir(req.scan_dir):
            raise HTTPException(status_code=404, detail=f"Directory not found: {req.scan_dir}")
        candidates = scan_for_ingest(
            scan_dir=req.scan_dir,
            manifest=manifest,
            app_id=req.app_id,
            min_size_bytes=req.min_size_bytes,
        )
        return {
            "candidates": [c.model_dump(mode="json") for c in candidates],
            "categories": list(manifest.vault.categories.keys()),
        }

    @app.post("/api/ingest/execute", dependencies=[Depends(require_bento_token)])
    def api_ingest_execute(req: IngestExecuteRequest) -> dict[str, Any]:
        vault_root, manifest = _require_vault()
        state = load_state(vault_root)
        results = execute_ingest(req.items, manifest, state)
        return {"results": [r.model_dump(mode="json") for r in results]}

    # --- Restore Points ---

    @app.get("/api/restore-points")
    def api_list_restore_points() -> dict[str, Any]:
        vault_root, _ = _require_vault()
        rps = list_restore_points(vault_root)
        return {"restore_points": [r.model_dump(mode="json") for r in rps]}

    @app.post("/api/restore-points", dependencies=[Depends(require_bento_token)])
    def api_create_restore_point(req: CreateRestorePointRequest) -> dict[str, Any]:
        vault_root, manifest = _require_vault()
        rp = create_restore_point(
            vault_root=vault_root,
            trigger="manual",
            label=req.label.strip() or "Manual Restore Point",
            manifest=manifest,
        )
        return {"restore_point": rp.model_dump(mode="json")}

    @app.get("/api/restore-points/{snap_id}")
    def api_get_restore_point(snap_id: str) -> dict[str, Any]:
        vault_root, _ = _require_vault()
        details = get_restore_point_details(vault_root, snap_id)
        if not details:
            raise HTTPException(status_code=404, detail="Restore point not found")
        return details

    @app.post("/api/restore-points/{snap_id}/revert", dependencies=[Depends(require_bento_token)])
    def api_revert_restore_point(snap_id: str, req: RevertRestorePointRequest) -> dict[str, Any]:
        vault_root, _ = _require_vault()
        try:
            return revert_restore_point(vault_root, snap_id, dry_run=req.dry_run)
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @app.delete("/api/restore-points/{snap_id}", dependencies=[Depends(require_bento_token)])
    def api_delete_restore_point(snap_id: str) -> dict[str, Any]:
        vault_root, _ = _require_vault()
        ok = delete_restore_point(vault_root, snap_id)
        if not ok:
            raise HTTPException(status_code=404, detail="Restore point not found")
        return {"deleted": snap_id}

    # --- Diagnostics & System ---

    @app.get("/api/doctor")
    def api_doctor() -> dict[str, Any]:
        settings = load_settings()
        manifest = None
        state = None
        if settings.active_vault:
            manifest = load_manifest(settings.active_vault)
            state = load_state(settings.active_vault)
        report = run_doctor(manifest, state)
        return report.model_dump(mode="json")

    @app.post("/api/system/set-env", dependencies=[Depends(require_bento_token)])
    def api_set_env(req: SetEnvRequest) -> dict[str, Any]:
        allowed = {"HF_HOME", "OLLAMA_MODELS"}
        if req.name not in allowed:
            raise HTTPException(status_code=400, detail=f"Unsupported env var: {req.name}")
        settings = load_settings()
        rp_id = None
        if settings.active_vault:
            rp = create_restore_point(
                vault_root=settings.active_vault,
                trigger="env",
                label=f"Before setting {req.name}",
                env_vars=[req.name],
            )
            rp_id = rp.id
        Path(req.value).mkdir(parents=True, exist_ok=True)
        set_user_env_var(req.name, req.value)
        return {"name": req.name, "value": req.value, "restore_point_id": rp_id, "success": True}

    @app.post("/api/system/open-explorer", dependencies=[Depends(require_bento_token)])
    def api_open_explorer(req: OpenPathRequest) -> dict[str, Any]:
        open_in_explorer(req.path)
        return {"opened": req.path}

    @app.post("/api/system/open-dev-settings", dependencies=[Depends(require_bento_token)])
    def api_open_dev_settings() -> dict[str, Any]:
        open_windows_dev_settings()
        return {"opened": "ms-settings:developers"}

    # --- Serve Built Frontend SPA ---

    if WEB_DIST_DIR.is_dir():
        web_root = WEB_DIST_DIR.resolve()
        assets_dir = web_root / "assets"
        if assets_dir.is_dir():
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
