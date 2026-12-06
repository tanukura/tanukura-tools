"""Latest FastAPI router & standalone hardened app for `api-atlas` (`AP-SEC-002` compliant)."""

from __future__ import annotations

import hmac
import os
import secrets
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, FastAPI, Header, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from .scanner import (
    ATLAS_SCHEMA_VERSION,
    AtlasError,
    delete_atlas,
    list_atlases,
    load_atlas,
    scan_remote_api,
)
from .translator import (
    CANONICAL_TARGET_SCHEMAS,
    invoke_operation,
    translate_payload,
)

DEFAULT_ATLAS_PORT = 8776
_LOOPBACK_ORIGIN_REGEX = r"^https?://(127\.0\.0\.1|localhost|\[::1\])(:\d{1,5})?$"


def _resolve_bento_token() -> str:
    env_tok = (os.environ.get("BENTO_TOKEN") or "").strip()
    if env_tok:
        return env_tok
    try:
        from tanukura_bento.auth import ensure_bento_token

        return ensure_bento_token()
    except ImportError:
        return ""


def require_bento_token(x_bento_token: str | None = Header(default=None, alias="X-Bento-Token")) -> None:
    """Enforce constant-time `X-Bento-Token` verification (`AP-SEC-002`)."""
    expected = _resolve_bento_token()
    if not expected:
        raise HTTPException(status_code=403, detail="Bento token unavailable")
    if not x_bento_token or not hmac.compare_digest(x_bento_token.strip(), expected):
        raise HTTPException(status_code=403, detail="Invalid or missing X-Bento-Token")


class ScanRequest(BaseModel):
    url: str = Field(..., description="Target API base URL or direct OpenAPI JSON URL")
    api_id: str = Field(default="", description="Optional friendly ID for this remote API")
    oauth_provider: str = Field(default="", description="Optional key-keep OAuth provider ID (token injected in-memory)")
    allow_localhost: bool = Field(default=False, description="Allow http://localhost or 127.0.0.1 for local testing")
    persist: bool = Field(default=True, description="Persist scanned atlas atomically under BENTO_HOME/api_atlas")


class TranslateRequest(BaseModel):
    payload: Any
    mapping: dict[str, Any] | None = None
    source_api: str = "external"
    operation_id: str = ""
    target_schema: dict[str, Any] | str | None = None


class InvokeRequest(BaseModel):
    api_id: str
    operation_id: str
    path_params: dict[str, Any] = Field(default_factory=dict)
    query_params: dict[str, Any] = Field(default_factory=dict)
    body: dict[str, Any] | None = None
    oauth_provider: str = ""
    mapping: dict[str, Any] | None = None
    target_schema: dict[str, Any] | str | None = None
    dry_run: bool = True
    allow_localhost: bool = False


def create_atlas_router(
    *,
    atlas_dir: Path | None = None,
    prefix: str = "/api/hub/atlas",
) -> APIRouter:
    """Create the FastAPI router mountable onto Bento Hub (`:8760`) or standalone `api-atlas`."""
    router = APIRouter(prefix=prefix, tags=["api-atlas"])

    @router.get("/health")
    def atlas_health() -> dict[str, Any]:
        return {
            "ok": True,
            "service": "api-atlas",
            "schema": ATLAS_SCHEMA_VERSION,
            "canonical_target_schemas": sorted(CANONICAL_TARGET_SCHEMAS),
        }

    @router.get("/apis")
    def atlas_list_apis() -> dict[str, Any]:
        items = list_atlases(atlas_dir=atlas_dir)
        return {"ok": True, "schema": ATLAS_SCHEMA_VERSION, "count": len(items), "apis": items}

    @router.get("/apis/{api_id}")
    def atlas_get_api(api_id: str) -> dict[str, Any]:
        try:
            atlas = load_atlas(api_id, atlas_dir=atlas_dir)
        except AtlasError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from None
        if atlas is None:
            raise HTTPException(status_code=404, detail=f"Unknown scanned API {api_id!r}")
        return {"ok": True, **atlas.to_dict()}

    @router.post("/scan", dependencies=[Depends(require_bento_token)])
    def atlas_scan(req: ScanRequest) -> dict[str, Any]:
        try:
            atlas = scan_remote_api(
                req.url,
                api_id=req.api_id,
                oauth_provider=req.oauth_provider,
                allow_localhost=req.allow_localhost,
                persist=req.persist,
                atlas_dir=atlas_dir,
            )
            return {"ok": True, **atlas.to_dict()}
        except AtlasError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from None

    @router.post("/translate", dependencies=[Depends(require_bento_token)])
    def atlas_translate(req: TranslateRequest) -> dict[str, Any]:
        try:
            return translate_payload(
                req.payload,
                req.mapping,
                source_api=req.source_api,
                operation_id=req.operation_id,
                target_schema=req.target_schema,
            )
        except AtlasError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from None

    @router.post("/invoke", dependencies=[Depends(require_bento_token)])
    def atlas_invoke(req: InvokeRequest) -> dict[str, Any]:
        try:
            atlas = load_atlas(req.api_id, atlas_dir=atlas_dir)
            if atlas is None:
                raise HTTPException(status_code=404, detail=f"Unknown scanned API {req.api_id!r}")
            return invoke_operation(
                atlas,
                req.operation_id,
                path_params=req.path_params,
                query_params=req.query_params,
                body=req.body,
                oauth_provider=req.oauth_provider,
                mapping_spec=req.mapping,
                target_schema=req.target_schema,
                dry_run=req.dry_run,
                allow_localhost=req.allow_localhost,
            )
        except AtlasError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from None

    @router.delete("/apis/{api_id}", dependencies=[Depends(require_bento_token)])
    def atlas_delete_api(api_id: str) -> dict[str, Any]:
        try:
            ok = delete_atlas(api_id, atlas_dir=atlas_dir)
        except AtlasError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from None
        if not ok:
            raise HTTPException(status_code=404, detail=f"Unknown scanned API {api_id!r}")
        return {"ok": True, "deleted": api_id}

    return router


def create_app(
    *,
    host: str = "127.0.0.1",
    port: int | None = DEFAULT_ATLAS_PORT,
    atlas_dir: Path | None = None,
) -> FastAPI:
    """Create the standalone `AP-SEC-002`-hardened FastAPI server for `api-atlas`."""
    if not os.environ.get("BENTO_TOKEN"):
        # Ensure standalone dev mode has a real token if tanukura_bento isn't installed
        if not _resolve_bento_token():
            os.environ["BENTO_TOKEN"] = secrets.token_urlsafe(32)

    app = FastAPI(
        title="Tanukura API Atlas",
        version="0.1.0",
        description="External API capability scanner (OpenAPI/OIDC/MCP), drift detector, and lossless contract translator.",
    )

    pinned_origins = [
        f"http://127.0.0.1:{port}" if port else "http://127.0.0.1",
        f"http://localhost:{port}" if port else "http://localhost",
    ]
    app.add_middleware(
        CORSMiddleware,
        allow_origins=pinned_origins,
        allow_origin_regex=_LOOPBACK_ORIGIN_REGEX if port is None else None,
        allow_credentials=True,
        allow_methods=["GET", "POST", "DELETE"],
        allow_headers=["Content-Type", "X-Bento-Token"],
    )

    pinned_hosts = {
        "127.0.0.1",
        "localhost",
        "::1",
        "[::1]",
        *(
            {f"127.0.0.1:{port}", f"localhost:{port}", f"[::1]:{port}"}
            if port is not None
            else set()
        ),
    }

    @app.middleware("http")
    async def _pin_host_header(request: Request, call_next: Any) -> Any:
        host_header = (request.headers.get("host") or "").strip().lower()
        host_no_port = host_header.split(":", 1)[0] if not host_header.startswith("[") else host_header
        ok_host = (
            host_header in pinned_hosts
            if port is not None
            else host_no_port in ("127.0.0.1", "localhost", "[::1]")
        )
        if not ok_host:
            return JSONResponse({"detail": "untrusted Host header"}, status_code=403)
        return await call_next(request)

    app.include_router(create_atlas_router(atlas_dir=atlas_dir))
    return app


__all__ = [
    "DEFAULT_ATLAS_PORT",
    "create_app",
    "create_atlas_router",
]
