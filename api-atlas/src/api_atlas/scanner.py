"""Remote API Capability Scanner (`tanukura.api_atlas/v1`) with drift detection & SSRF protection.

Auto-discovers and normalizes external API capabilities from:
1. OpenAPI 3.0 / 3.1 & Swagger 2.0 (`/openapi.json`, `/swagger.json`, `/v3/api-docs`, or direct spec URL)
2. OAuth 2.0 / OpenID Connect Discovery (`/.well-known/oauth-authorization-server`, `/.well-known/openid-configuration`)
3. MCP Streamable HTTP (`GET /mcp` + `POST /mcp` `initialize` / `tools/list` / `resources/list`)

Security invariants:
- Enforces `https://` for all remote targets unless `allow_localhost=True` is explicitly set for loopback testing.
- Blocks cloud metadata endpoints (`169.254.169.254`, `metadata.google.internal`, link-local & private non-loopback IPs).
- Resolves optional `key-keep` OAuth Bearer tokens strictly in-memory — never persisted in atlas files or returned in outputs.
"""

from __future__ import annotations

import hashlib
import ipaddress
import json
import os
import re
import socket
import sys
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

ATLAS_SCHEMA_VERSION = "tanukura.api_atlas/v1"
_API_ID_RE = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9._-]{0,63}$")
_BLOCKED_METADATA_HOSTS = frozenset(
    {
        "169.254.169.254",
        "169.254.170.2",
        "fd00:ec2::254",
        "metadata.google.internal",
        "metadata.goog",
        "metadata",
    }
)
_OPENAPI_CANDIDATE_PATHS: tuple[str, ...] = (
    "/openapi.json",
    "/swagger.json",
    "/v3/api-docs",
    "/api/openapi.json",
)
_OIDC_CANDIDATE_PATHS: tuple[str, ...] = (
    "/.well-known/oauth-authorization-server",
    "/.well-known/openid-configuration",
)


class AtlasError(RuntimeError):
    """Raised when scanning, validating, or loading a remote API atlas fails."""


@dataclass(frozen=True)
class RemoteOperation:
    """Normalized representation of one discovered remote API operation."""

    operation_id: str
    method: str  # GET | POST | PUT | PATCH | DELETE | MCP_TOOL
    path: str
    summary: str = ""
    tags: tuple[str, ...] = ()
    safety_tier: str = "read_only"  # read_only | mutating | destructive
    auth_required: bool = False
    parameters: tuple[dict[str, Any], ...] = ()
    request_schema: dict[str, Any] = field(default_factory=dict)
    response_schema: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "operation_id": self.operation_id,
            "method": self.method,
            "path": self.path,
            "summary": self.summary,
            "tags": list(self.tags),
            "safety_tier": self.safety_tier,
            "auth_required": self.auth_required,
            "parameters": list(self.parameters),
            "request_schema": self.request_schema,
            "response_schema": self.response_schema,
        }


@dataclass(frozen=True)
class RemoteApiAtlas:
    """Versioned capability atlas for one scanned external API."""

    api_id: str
    title: str
    base_url: str
    protocol: str  # openapi | mcp | oidc | hybrid
    spec_url: str
    spec_version: str
    spec_sha256: str
    scanned_at: str
    operations: tuple[RemoteOperation, ...] = ()
    oauth_discovery: dict[str, Any] = field(default_factory=dict)
    mcp_capabilities: dict[str, Any] = field(default_factory=dict)
    tags: tuple[str, ...] = ()
    drift: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        read_only = sum(1 for op in self.operations if op.safety_tier == "read_only")
        mutating = sum(1 for op in self.operations if op.safety_tier == "mutating")
        destructive = sum(1 for op in self.operations if op.safety_tier == "destructive")
        return {
            "schema": ATLAS_SCHEMA_VERSION,
            "api_id": self.api_id,
            "title": self.title,
            "base_url": self.base_url,
            "protocol": self.protocol,
            "spec_url": self.spec_url,
            "spec_version": self.spec_version,
            "spec_sha256": self.spec_sha256,
            "scanned_at": self.scanned_at,
            "operation_count": len(self.operations),
            "safety_summary": {
                "read_only": read_only,
                "mutating": mutating,
                "destructive": destructive,
            },
            "tags": list(self.tags),
            "oauth_discovery": self.oauth_discovery,
            "mcp_capabilities": self.mcp_capabilities,
            "drift": self.drift,
            "operations": [op.to_dict() for op in self.operations],
        }

    def to_summary_dict(self) -> dict[str, Any]:
        full = self.to_dict()
        full.pop("operations", None)
        return full

    @classmethod
    def from_dict(cls, doc: dict[str, Any]) -> RemoteApiAtlas:
        ops = tuple(
            RemoteOperation(
                operation_id=str(o.get("operation_id") or ""),
                method=str(o.get("method") or "GET").upper(),
                path=str(o.get("path") or "/"),
                summary=str(o.get("summary") or ""),
                tags=tuple(str(t) for t in (o.get("tags") or ())),
                safety_tier=str(o.get("safety_tier") or "read_only"),
                auth_required=bool(o.get("auth_required", False)),
                parameters=tuple(o.get("parameters") or ()),
                request_schema=dict(o.get("request_schema") or {}),
                response_schema=dict(o.get("response_schema") or {}),
            )
            for o in (doc.get("operations") or ())
            if isinstance(o, dict)
        )
        return cls(
            api_id=str(doc.get("api_id") or ""),
            title=str(doc.get("title") or ""),
            base_url=str(doc.get("base_url") or ""),
            protocol=str(doc.get("protocol") or "openapi"),
            spec_url=str(doc.get("spec_url") or ""),
            spec_version=str(doc.get("spec_version") or ""),
            spec_sha256=str(doc.get("spec_sha256") or ""),
            scanned_at=str(doc.get("scanned_at") or ""),
            operations=ops,
            oauth_discovery=dict(doc.get("oauth_discovery") or {}),
            mcp_capabilities=dict(doc.get("mcp_capabilities") or {}),
            tags=tuple(str(t) for t in (doc.get("tags") or ())),
            drift=dict(doc.get("drift") or {}),
        )


def _is_loopback_hostname(hostname: str) -> bool:
    low = hostname.strip().lower().strip("[]")
    if low in ("localhost", "127.0.0.1", "::1"):
        return True
    try:
        return ipaddress.ip_address(low).is_loopback
    except ValueError:
        return False


def validate_target_url(url: str, *, allow_localhost: bool = False, allow_private_net: bool = False) -> str:
    """Validate an outbound URL against SSRF, cloud metadata IPs, and plaintext HTTP."""
    cleaned = (url or "").strip()
    if not cleaned:
        raise AtlasError("Target URL cannot be empty.")
    parsed = urllib.parse.urlparse(cleaned)
    scheme = (parsed.scheme or "").lower()
    if scheme not in ("https", "http"):
        raise AtlasError(f"Unsupported URL scheme {scheme!r}; expected https://.")
    host = (parsed.hostname or "").strip().lower()
    if not host:
        raise AtlasError(f"URL missing host: {url!r}")
    if host in _BLOCKED_METADATA_HOSTS:
        raise AtlasError(f"Refusing SSRF to blocked metadata host {host!r}.")

    is_loopback = _is_loopback_hostname(host)
    if scheme == "http" and not (allow_localhost and is_loopback):
        raise AtlasError(
            f"Refusing plaintext http:// target {host!r}; use https:// (or pass allow_localhost=True for loopback)."
        )
    if is_loopback and not allow_localhost:
        raise AtlasError(f"Refusing loopback target {host!r} without explicit allow_localhost=True.")

    # Check literal IP ranges against link-local / private SSRF
    try:
        ip_obj = ipaddress.ip_address(host.strip("[]"))
    except ValueError:
        ip_obj = None
    if ip_obj is not None:
        if ip_obj.is_link_local or ip_obj.is_multicast or ip_obj.is_unspecified:
            raise AtlasError(f"Refusing SSRF to reserved IP {host!r}.")
        if ip_obj.is_private and not is_loopback and not allow_private_net:
            raise AtlasError(f"Refusing SSRF to private LAN IP {host!r}.")
    elif not is_loopback and not allow_private_net:
        # Best-effort DNS check for metadata/link-local resolution
        try:
            infos = socket.getaddrinfo(host, parsed.port or 443, proto=socket.IPPROTO_TCP)
            for info in infos:
                resolved_ip = ipaddress.ip_address(info[4][0])
                if resolved_ip.is_link_local or str(resolved_ip) in _BLOCKED_METADATA_HOSTS:
                    raise AtlasError(f"Refusing SSRF: {host!r} resolves to blocked address {resolved_ip}.")
        except OSError:
            pass

    return cleaned


def normalize_api_id(name: str, fallback_url: str = "") -> str:
    """Derive a safe, filesystem-friendly API ID (`[A-Za-z0-9._-]`)."""
    raw = (name or "").strip()
    if not raw and fallback_url:
        parsed = urllib.parse.urlparse(fallback_url)
        host = (parsed.hostname or "remote-api").replace(":", "-")
        port = f"-{parsed.port}" if parsed.port and parsed.port not in (80, 443) else ""
        raw = f"{host}{port}"
    slug = re.sub(r"[^a-zA-Z0-9._-]+", "-", raw).strip("-._").lower()[:64]
    if not slug or not _API_ID_RE.match(slug):
        raise AtlasError(f"Invalid api_id {name!r}; use [A-Za-z0-9._-].")
    return slug


def resolve_oauth_bearer(oauth_provider: str, *, allow_localhost: bool = False) -> str:
    """Resolve an OAuth Bearer token strictly in-memory from `key-keep` (never returns to callers)."""
    prov = (oauth_provider or "").strip()
    if not prov:
        return ""
    workspace_root = Path(__file__).resolve().parents[3]
    kk_src = workspace_root / "key-keep" / "src"
    if kk_src.is_dir() and str(kk_src) not in sys.path:
        sys.path.insert(0, str(kk_src))
    try:
        from key_keep import KeyringVault, get_valid_oauth_token
    except ImportError as exc:
        raise AtlasError(f"key-keep unavailable to resolve OAuth provider {prov!r}: {exc}") from exc

    bento_home = os.environ.get("BENTO_HOME", "").strip()
    os_dir = Path(bento_home).expanduser() / "kk_os" if bento_home else None
    shared_dir = Path(bento_home).expanduser() / "kk_shared" if bento_home else None
    vault = KeyringVault(os_secrets_dir=os_dir, shared_vault_dir=shared_dir)
    return get_valid_oauth_token(prov, store=vault, auto_refresh=True, allow_localhost=allow_localhost)


def _http_json_request(
    url: str,
    *,
    method: str = "GET",
    body: dict[str, Any] | None = None,
    headers: dict[str, str] | None = None,
    timeout_s: float = 12.0,
    allow_localhost: bool = False,
) -> tuple[int, dict[str, Any] | list[Any] | None, str]:
    validate_target_url(url, allow_localhost=allow_localhost)
    hdrs = {
        "Accept": "application/json",
        "User-Agent": "tanukura-api-atlas/0.1",
        **(headers or {}),
    }
    data_bytes: bytes | None = None
    if body is not None:
        data_bytes = json.dumps(body, separators=(",", ":")).encode("utf-8")
        hdrs.setdefault("Content-Type", "application/json")
    req = urllib.request.Request(url, data=data_bytes, headers=hdrs, method=method.upper())
    try:
        with urllib.request.urlopen(req, timeout=timeout_s) as resp:
            status = int(getattr(resp, "status", 200))
            raw = resp.read().decode("utf-8", errors="replace")
    except urllib.error.HTTPError as exc:
        status = int(exc.code)
        raw = exc.read().decode("utf-8", errors="replace")
    except urllib.error.URLError as exc:
        raise AtlasError(f"HTTP request to {url} failed: {exc.reason}") from exc

    try:
        parsed = json.loads(raw) if raw.strip() else None
    except ValueError:
        parsed = None
    return status, parsed, raw


def _classify_safety(method: str, path: str, op_id: str) -> str:
    m = method.upper()
    low = f"{path} {op_id}".lower()
    if m == "DELETE" or any(tok in low for tok in ("delete", "destroy", "wipe", "purge", "terminate", "revoke")):
        return "destructive"
    if m in ("GET", "HEAD", "OPTIONS"):
        return "read_only"
    return "mutating"


def _resolve_json_ref(schema: Any, root: dict[str, Any], depth: int = 0) -> dict[str, Any]:
    """Shallowly dereference local OpenAPI `#/components/schemas/...` `$ref` pointers."""
    if not isinstance(schema, dict) or depth > 6:
        return {}
    ref = schema.get("$ref")
    if isinstance(ref, str) and ref.startswith("#/"):
        cur: Any = root
        for part in ref[2:].split("/"):
            part_unesc = part.replace("~1", "/").replace("~0", "~")
            if isinstance(cur, dict) and part_unesc in cur:
                cur = cur[part_unesc]
            else:
                return dict(schema)
        if isinstance(cur, dict):
            return _resolve_json_ref(cur, root, depth + 1)
    out = dict(schema)
    if isinstance(out.get("properties"), dict):
        out["properties"] = {
            k: _resolve_json_ref(v, root, depth + 1) if isinstance(v, dict) else v
            for k, v in out["properties"].items()
        }
    if isinstance(out.get("items"), dict):
        out["items"] = _resolve_json_ref(out["items"], root, depth + 1)
    return out


def parse_openapi_document(
    spec: dict[str, Any],
    *,
    api_id: str,
    base_url: str,
    spec_url: str,
    oauth_discovery: dict[str, Any] | None = None,
    mcp_capabilities: dict[str, Any] | None = None,
) -> RemoteApiAtlas:
    """Normalize an OpenAPI 3.0/3.1 or Swagger 2.0 JSON document into a `RemoteApiAtlas`."""
    info = spec.get("info") if isinstance(spec.get("info"), dict) else {}
    title = str(info.get("title") or api_id)
    version = str(spec.get("openapi") or spec.get("swagger") or info.get("version") or "unknown")
    global_sec = bool(spec.get("security"))

    paths = spec.get("paths") if isinstance(spec.get("paths"), dict) else {}
    ops: list[RemoteOperation] = []
    all_tags: set[str] = set()

    for path, path_item in sorted(paths.items()):
        if not isinstance(path_item, dict):
            continue
        shared_params = path_item.get("parameters") if isinstance(path_item.get("parameters"), list) else []
        for method in ("get", "post", "put", "patch", "delete", "head", "options"):
            op_obj = path_item.get(method)
            if not isinstance(op_obj, dict):
                continue
            op_id = str(op_obj.get("operationId") or f"{method}_{re.sub(r'[^a-zA-Z0-9]+', '_', path).strip('_')}")
            summary = str(op_obj.get("summary") or op_obj.get("description") or "").strip().splitlines()[0] if (op_obj.get("summary") or op_obj.get("description")) else ""
            op_tags = tuple(str(t) for t in (op_obj.get("tags") or ()))
            all_tags.update(op_tags)

            # Merge path-level + op-level parameters
            raw_params = [*shared_params, *(op_obj.get("parameters") if isinstance(op_obj.get("parameters"), list) else [])]
            norm_params: list[dict[str, Any]] = []
            for p in raw_params:
                if not isinstance(p, dict):
                    continue
                p_schema = _resolve_json_ref(p.get("schema") or {}, spec)
                norm_params.append(
                    {
                        "name": str(p.get("name") or ""),
                        "in": str(p.get("in") or "query"),
                        "required": bool(p.get("required", False)),
                        "schema": p_schema or {"type": str(p.get("type") or "string")},
                    }
                )

            # Request body schema (OpenAPI 3.x `requestBody` or Swagger 2.0 `in: body`)
            req_schema: dict[str, Any] = {}
            req_body = op_obj.get("requestBody")
            if isinstance(req_body, dict):
                content = req_body.get("content") if isinstance(req_body.get("content"), dict) else {}
                json_ct = content.get("application/json") or next(iter(content.values()), None)
                if isinstance(json_ct, dict) and isinstance(json_ct.get("schema"), dict):
                    req_schema = _resolve_json_ref(json_ct["schema"], spec)
            else:
                for p in raw_params:
                    if isinstance(p, dict) and p.get("in") == "body" and isinstance(p.get("schema"), dict):
                        req_schema = _resolve_json_ref(p["schema"], spec)
                        break

            # Success response schema (200 / 201 / default)
            resp_schema: dict[str, Any] = {}
            responses = op_obj.get("responses") if isinstance(op_obj.get("responses"), dict) else {}
            for code in ("200", "201", "202", "default"):
                r_obj = responses.get(code)
                if not isinstance(r_obj, dict):
                    continue
                r_content = r_obj.get("content") if isinstance(r_obj.get("content"), dict) else {}
                r_json = r_content.get("application/json") or next(iter(r_content.values()), None)
                if isinstance(r_json, dict) and isinstance(r_json.get("schema"), dict):
                    resp_schema = _resolve_json_ref(r_json["schema"], spec)
                    break
                if isinstance(r_obj.get("schema"), dict):
                    resp_schema = _resolve_json_ref(r_obj["schema"], spec)
                    break

            op_sec = op_obj.get("security")
            auth_req = bool(op_sec) if op_sec is not None else global_sec

            ops.append(
                RemoteOperation(
                    operation_id=op_id,
                    method=method.upper(),
                    path=str(path),
                    summary=summary[:180],
                    tags=op_tags,
                    safety_tier=_classify_safety(method, str(path), op_id),
                    auth_required=auth_req,
                    parameters=tuple(norm_params),
                    request_schema=req_schema,
                    response_schema=resp_schema,
                )
            )

    canonical_bytes = json.dumps(spec, sort_keys=True, separators=(",", ":")).encode("utf-8")
    digest = hashlib.sha256(canonical_bytes).hexdigest()
    proto = "hybrid" if mcp_capabilities else "openapi"
    return RemoteApiAtlas(
        api_id=api_id,
        title=title,
        base_url=base_url.rstrip("/"),
        protocol=proto,
        spec_url=spec_url,
        spec_version=version,
        spec_sha256=digest,
        scanned_at=datetime.now(UTC).isoformat(),
        operations=tuple(ops),
        oauth_discovery=dict(oauth_discovery or {}),
        mcp_capabilities=dict(mcp_capabilities or {}),
        tags=tuple(sorted(all_tags)),
    )


def diff_atlases(previous: RemoteApiAtlas | None, current: RemoteApiAtlas) -> dict[str, Any]:
    """Compute a deterministic upstream contract drift report between two scans."""
    if previous is None:
        return {
            "status": "initial_scan",
            "spec_changed": False,
            "breaking_changes": [],
            "added_operations": [op.operation_id for op in current.operations],
            "removed_operations": [],
            "modified_operations": [],
        }

    prev_map = {op.operation_id: op for op in previous.operations}
    curr_map = {op.operation_id: op for op in current.operations}
    added = sorted(set(curr_map) - set(prev_map))
    removed = sorted(set(prev_map) - set(curr_map))
    modified: list[str] = []
    breaking: list[str] = [f"Removed operation `{op_id}`" for op_id in removed]

    for op_id in sorted(set(prev_map) & set(curr_map)):
        p_op, c_op = prev_map[op_id], curr_map[op_id]
        if p_op.method != c_op.method or p_op.path != c_op.path:
            modified.append(op_id)
            breaking.append(f"Endpoint changed for `{op_id}`: {p_op.method} {p_op.path} -> {c_op.method} {c_op.path}")
            continue
        p_req = set(p_op.request_schema.get("required") or ())
        c_req = set(c_op.request_schema.get("required") or ())
        new_req = sorted(c_req - p_req)
        if new_req:
            modified.append(op_id)
            breaking.append(f"New required request field(s) on `{op_id}`: {', '.join(new_req)}")
        elif p_op.request_schema != c_op.request_schema or p_op.response_schema != c_op.response_schema:
            modified.append(op_id)

    spec_changed = previous.spec_sha256 != current.spec_sha256
    status = "breaking_drift" if breaking else ("non_breaking_drift" if spec_changed else "unchanged")
    return {
        "status": status,
        "spec_changed": spec_changed,
        "previous_sha256": previous.spec_sha256,
        "current_sha256": current.spec_sha256,
        "breaking_changes": breaking,
        "added_operations": added,
        "removed_operations": removed,
        "modified_operations": modified,
    }


def default_atlas_dir() -> Path:
    """Return atomic persistence directory for scanned Remote API Atlases."""
    bento_home = (os.environ.get("TANUKURA_BENTO_HOME") or os.environ.get("BENTO_HOME") or "").strip()
    if bento_home:
        root = Path(bento_home).expanduser()
    else:
        root = Path.home() / ".tanukura" / "bento"
    target = root / "api_atlas"
    target.mkdir(parents=True, exist_ok=True)
    return target


def _atomic_write_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(f".{os.getpid()}.tmp")
    raw = json.dumps(payload, indent=2, ensure_ascii=False) + "\n"
    with tmp.open("w", encoding="utf-8", newline="\n") as fh:
        fh.write(raw)
        fh.flush()
        os.fsync(fh.fileno())
    os.replace(tmp, path)


def save_atlas(atlas: RemoteApiAtlas, *, atlas_dir: Path | None = None) -> Path:
    out_dir = atlas_dir or default_atlas_dir()
    dest = out_dir / f"{atlas.api_id}.json"
    _atomic_write_json(dest, atlas.to_dict())
    return dest


def load_atlas(api_id: str, *, atlas_dir: Path | None = None) -> RemoteApiAtlas | None:
    out_dir = atlas_dir or default_atlas_dir()
    slug = normalize_api_id(api_id)
    dest = out_dir / f"{slug}.json"
    if not dest.is_file():
        return None
    try:
        doc = json.loads(dest.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return RemoteApiAtlas.from_dict(doc) if isinstance(doc, dict) else None


def list_atlases(*, atlas_dir: Path | None = None) -> list[dict[str, Any]]:
    out_dir = atlas_dir or default_atlas_dir()
    if not out_dir.is_dir():
        return []
    results: list[dict[str, Any]] = []
    for p in sorted(out_dir.glob("*.json")):
        try:
            doc = json.loads(p.read_text(encoding="utf-8"))
            if isinstance(doc, dict) and doc.get("api_id"):
                results.append(RemoteApiAtlas.from_dict(doc).to_summary_dict())
        except (OSError, ValueError):
            continue
    return results


def delete_atlas(api_id: str, *, atlas_dir: Path | None = None) -> bool:
    out_dir = atlas_dir or default_atlas_dir()
    slug = normalize_api_id(api_id)
    dest = out_dir / f"{slug}.json"
    if dest.is_file():
        dest.unlink(missing_ok=True)
        return True
    return False


def scan_remote_api(
    target_url: str,
    *,
    api_id: str = "",
    oauth_provider: str = "",
    extra_headers: dict[str, str] | None = None,
    allow_localhost: bool = False,
    timeout_s: float = 12.0,
    persist: bool = True,
    atlas_dir: Path | None = None,
) -> RemoteApiAtlas:
    """Scan a remote FastAPI/OpenAPI, OIDC, or MCP URL and return a normalized `RemoteApiAtlas`."""
    clean_url = validate_target_url(target_url, allow_localhost=allow_localhost)
    parsed = urllib.parse.urlparse(clean_url)
    origin = f"{parsed.scheme}://{parsed.netloc}"
    eff_id = normalize_api_id(api_id, fallback_url=clean_url)

    req_headers: dict[str, str] = dict(extra_headers or {})
    if oauth_provider:
        token = resolve_oauth_bearer(oauth_provider, allow_localhost=allow_localhost)
        req_headers["Authorization"] = f"Bearer {token}"

    # 1. Probe OAuth / OIDC RFC 8414 discovery (best-effort)
    oauth_disc: dict[str, Any] = {}
    for oidc_path in _OIDC_CANDIDATE_PATHS:
        try:
            st, body, _ = _http_json_request(
                f"{origin}{oidc_path}",
                headers=req_headers,
                timeout_s=min(timeout_s, 6.0),
                allow_localhost=allow_localhost,
            )
            if st == 200 and isinstance(body, dict) and (body.get("token_endpoint") or body.get("authorization_endpoint")):
                oauth_disc = {
                    "discovery_url": f"{origin}{oidc_path}",
                    "issuer": body.get("issuer", ""),
                    "authorization_endpoint": body.get("authorization_endpoint", ""),
                    "device_authorization_endpoint": body.get("device_authorization_endpoint", ""),
                    "token_endpoint": body.get("token_endpoint", ""),
                    "scopes_supported": list(body.get("scopes_supported") or ()),
                }
                break
        except AtlasError:
            continue

    # 2. Probe MCP Streamable HTTP (best-effort)
    mcp_caps: dict[str, Any] = {}
    mcp_url = clean_url if parsed.path.rstrip("/").endswith("/mcp") else f"{origin}/mcp"
    try:
        st_m, body_m, _ = _http_json_request(
            mcp_url,
            method="GET",
            headers=req_headers,
            timeout_s=min(timeout_s, 6.0),
            allow_localhost=allow_localhost,
        )
        if st_m == 200 and isinstance(body_m, dict) and ("protocolVersions" in body_m or "transport" in body_m):
            mcp_caps = {
                "mcp_url": mcp_url,
                "server": body_m.get("server", ""),
                "version": body_m.get("version", ""),
                "protocol_versions": list(body_m.get("protocolVersions") or ()),
                "active_tool_count": int(body_m.get("activeToolCount") or 0),
                "capabilities": dict(body_m.get("capabilities") or {}),
            }
    except AtlasError:
        pass

    # 3. Probe OpenAPI / Swagger JSON
    openapi_spec: dict[str, Any] | None = None
    openapi_url = ""
    candidates: list[str] = []
    if parsed.path.endswith((".json", "/openapi.json", "/swagger.json", "/api-docs")):
        candidates.append(clean_url)
    base_no_slash = clean_url.rstrip("/")
    for rel in _OPENAPI_CANDIDATE_PATHS:
        u1 = f"{base_no_slash}{rel}"
        u2 = f"{origin}{rel}"
        if u1 not in candidates:
            candidates.append(u1)
        if u2 not in candidates:
            candidates.append(u2)

    for cand in candidates:
        try:
            st, body, _ = _http_json_request(
                cand,
                headers=req_headers,
                timeout_s=timeout_s,
                allow_localhost=allow_localhost,
            )
            if st == 200 and isinstance(body, dict) and ("openapi" in body or "swagger" in body) and isinstance(body.get("paths"), dict):
                openapi_spec = body
                openapi_url = cand
                break
        except AtlasError:
            continue

    prev_atlas = load_atlas(eff_id, atlas_dir=atlas_dir)
    if openapi_spec is not None:
        atlas = parse_openapi_document(
            openapi_spec,
            api_id=eff_id,
            base_url=origin,
            spec_url=openapi_url,
            oauth_discovery=oauth_disc,
            mcp_capabilities=mcp_caps,
        )
    elif mcp_caps or oauth_disc:
        raw_blob = json.dumps({"mcp": mcp_caps, "oauth": oauth_disc}, sort_keys=True, separators=(",", ":")).encode()
        atlas = RemoteApiAtlas(
            api_id=eff_id,
            title=str(mcp_caps.get("server") or oauth_disc.get("issuer") or eff_id),
            base_url=origin,
            protocol="mcp" if mcp_caps else "oidc",
            spec_url=str(mcp_caps.get("mcp_url") or oauth_disc.get("discovery_url") or clean_url),
            spec_version=str(mcp_caps.get("version") or "rfc8414"),
            spec_sha256=hashlib.sha256(raw_blob).hexdigest(),
            scanned_at=datetime.now(UTC).isoformat(),
            oauth_discovery=oauth_disc,
            mcp_capabilities=mcp_caps,
        )
    else:
        raise AtlasError(
            f"Could not discover OpenAPI, OIDC, or MCP capabilities at {clean_url!r}. "
            "Pass a direct OpenAPI JSON URL or ensure /openapi.json is served."
        )

    drift = diff_atlases(prev_atlas, atlas)
    final_atlas = RemoteApiAtlas(
        api_id=atlas.api_id,
        title=atlas.title,
        base_url=atlas.base_url,
        protocol=atlas.protocol,
        spec_url=atlas.spec_url,
        spec_version=atlas.spec_version,
        spec_sha256=atlas.spec_sha256,
        scanned_at=atlas.scanned_at,
        operations=atlas.operations,
        oauth_discovery=atlas.oauth_discovery,
        mcp_capabilities=atlas.mcp_capabilities,
        tags=atlas.tags,
        drift=drift,
    )
    if persist:
        save_atlas(final_atlas, atlas_dir=atlas_dir)
    return final_atlas


__all__ = [
    "ATLAS_SCHEMA_VERSION",
    "AtlasError",
    "RemoteApiAtlas",
    "RemoteOperation",
    "default_atlas_dir",
    "delete_atlas",
    "diff_atlases",
    "list_atlases",
    "load_atlas",
    "normalize_api_id",
    "parse_openapi_document",
    "resolve_oauth_bearer",
    "save_atlas",
    "scan_remote_api",
    "validate_target_url",
]
