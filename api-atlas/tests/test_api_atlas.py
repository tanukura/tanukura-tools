"""End-to-end tests for `api-atlas` (OpenAPI/OIDC/MCP scanning, drift diff, SSRF, translation, FastAPI)."""

from __future__ import annotations

import http.server
import json
import threading
from pathlib import Path
from typing import Self

import pytest
from fastapi.testclient import TestClient

from api_atlas import (
    ATLAS_SCHEMA_VERSION,
    BRIDGE_ENVELOPE_SCHEMA,
    AtlasError,
    create_app,
    diff_atlases,
    invoke_operation,
    list_atlases,
    load_atlas,
    parse_openapi_document,
    scan_remote_api,
    translate_payload,
    validate_target_url,
)


class _MockExternalApiServer:
    """In-process remote API serving OpenAPI 3.1, OIDC RFC 8414, MCP info, and live JSON endpoints."""

    def __init__(self) -> None:
        self.v2_breaking = False
        self.last_auth_header = ""
        parent = self

        class _Handler(http.server.BaseHTTPRequestHandler):
            def log_message(self, format: str, *args: object) -> None:
                del format, args

            def _send(self, code: int, body: dict) -> None:
                raw = json.dumps(body).encode("utf-8")
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

            def do_GET(self) -> None:
                parent.last_auth_header = self.headers.get("Authorization", "")
                if self.path == "/.well-known/oauth-authorization-server":
                    self._send(
                        200,
                        {
                            "issuer": f"http://127.0.0.1:{parent.port}",
                            "device_authorization_endpoint": f"http://127.0.0.1:{parent.port}/device",
                            "token_endpoint": f"http://127.0.0.1:{parent.port}/token",
                            "scopes_supported": ["read:items", "write:items"],
                        },
                    )
                    return

                if self.path == "/mcp":
                    self._send(
                        200,
                        {
                            "server": "partner-mcp",
                            "version": "1.2.0",
                            "transport": "streamable-http",
                            "protocolVersions": ["2025-06-18"],
                            "activeToolCount": 3,
                            "capabilities": {"tools": True},
                        },
                    )
                    return

                if self.path == "/openapi.json":
                    paths: dict = {
                        "/v1/items/{item_id}": {
                            "get": {
                                "operationId": "get_item",
                                "summary": "Fetch a single item by ID",
                                "tags": ["items"],
                                "parameters": [
                                    {"name": "item_id", "in": "path", "required": True, "schema": {"type": "string"}},
                                ],
                                "responses": {
                                    "200": {
                                        "description": "OK",
                                        "content": {
                                            "application/json": {
                                                "schema": {"$ref": "#/components/schemas/ItemOut"},
                                            }
                                        },
                                    }
                                },
                            }
                        },
                        "/v1/items": {
                            "post": {
                                "operationId": "create_item",
                                "summary": "Create a new item",
                                "tags": ["items"],
                                "requestBody": {
                                    "required": True,
                                    "content": {
                                        "application/json": {
                                            "schema": {
                                                "type": "object",
                                                "required": ["name", "tier"] if parent.v2_breaking else ["name"],
                                                "properties": {
                                                    "name": {"type": "string"},
                                                    "tier": {"type": "string"},
                                                },
                                            }
                                        }
                                    },
                                },
                                "responses": {"201": {"description": "Created"}},
                            }
                        },
                    }
                    if not parent.v2_breaking:
                        paths["/v1/legacy/{item_id}"] = {
                            "delete": {
                                "operationId": "delete_legacy_item",
                                "summary": "Delete legacy item",
                                "tags": ["legacy"],
                                "parameters": [
                                    {"name": "item_id", "in": "path", "required": True, "schema": {"type": "string"}},
                                ],
                                "responses": {"204": {"description": "Deleted"}},
                            }
                        }
                    self._send(
                        200,
                        {
                            "openapi": "3.1.0",
                            "info": {"title": "Partner Demo API", "version": "2.0" if parent.v2_breaking else "1.0"},
                            "components": {
                                "schemas": {
                                    "ItemOut": {
                                        "type": "object",
                                        "required": ["id", "meta"],
                                        "properties": {
                                            "id": {"type": "integer"},
                                            "meta": {
                                                "type": "object",
                                                "properties": {"label": {"type": "string"}, "state": {"type": "string"}},
                                            },
                                        },
                                    }
                                }
                            },
                            "paths": paths,
                        },
                    )
                    return

                if self.path == "/v1/items/item-42":
                    self._send(
                        200,
                        {
                            "id": 42,
                            "meta": {"label": "Tanukura Widget", "state": "active"},
                            "html_url": "https://partner.example/items/42",
                        },
                    )
                    return

                self._send(404, {"error": "not_found"})

        self._server = http.server.HTTPServer(("127.0.0.1", 0), _Handler)
        self.port = int(self._server.server_address[1])
        self._thread = threading.Thread(target=self._server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)

    def __enter__(self) -> Self:
        self._thread.start()
        return self

    def __exit__(self, *_exc: object) -> None:
        self._server.shutdown()
        self._server.server_close()
        self._thread.join(timeout=3.0)


def test_ssrf_and_plaintext_http_blocked_by_default() -> None:
    with pytest.raises(AtlasError, match="metadata"):
        validate_target_url("http://169.254.169.254/latest/meta-data/")
    with pytest.raises(AtlasError, match="plaintext"):
        validate_target_url("http://api.example.com/openapi.json")
    with pytest.raises(AtlasError, match="loopback"):
        validate_target_url("http://127.0.0.1:8000/openapi.json", allow_localhost=False)
    with pytest.raises(AtlasError, match="private"):
        validate_target_url("https://192.168.1.10/openapi.json")
    assert validate_target_url("http://127.0.0.1:8000/openapi.json", allow_localhost=True).startswith("http://")


def test_scan_openapi_oidc_mcp_drift_and_lossless_translation(tmp_path: Path) -> None:
    atlas_dir = tmp_path / "atlas"
    with _MockExternalApiServer() as srv:
        base = f"http://127.0.0.1:{srv.port}"

        # 1. Initial scan discovers OpenAPI + OIDC RFC 8414 + MCP capabilities in one pass
        a1 = scan_remote_api(base, api_id="partner-demo", allow_localhost=True, atlas_dir=atlas_dir)
        assert a1.api_id == "partner-demo"
        assert a1.protocol == "hybrid"
        assert a1.oauth_discovery["device_authorization_endpoint"].endswith("/device")
        assert a1.mcp_capabilities["server"] == "partner-mcp"
        assert len(a1.operations) == 3

        by_id = {op.operation_id: op for op in a1.operations}
        assert by_id["get_item"].safety_tier == "read_only"
        assert by_id["create_item"].safety_tier == "mutating"
        assert by_id["delete_legacy_item"].safety_tier == "destructive"
        assert by_id["get_item"].response_schema.get("required") == ["id", "meta"]

        # 2. Pre-flight validation catches missing required body fields BEFORE hitting network
        bad_inv = invoke_operation(a1, "create_item", body={}, dry_run=True, allow_localhost=True)
        assert bad_inv["ok"] is False
        assert any("name" in e for e in bad_inv["validation_errors"])

        # 3. Dry-run succeeds with valid path params
        dry = invoke_operation(a1, "get_item", path_params={"item_id": "item-42"}, dry_run=True, allow_localhost=True)
        assert dry["ok"] is True and dry["dry_run"] is True and dry["preflight_valid"] is True

        # 4. Live invoke + lossless translation into canonical `resource_item` schema with UNTRUSTED_EXTERNAL taint
        mapping = {
            "id": {"from": "id", "type": "str", "required": True},
            "title": "meta.label",
            "status": "meta.state",
            "url": "html_url",
        }
        live = invoke_operation(
            a1,
            "get_item",
            path_params={"item_id": "item-42"},
            mapping_spec=mapping,
            target_schema="resource_item",
            dry_run=False,
            allow_localhost=True,
        )
        assert live["ok"] is True
        assert live["schema"] == BRIDGE_ENVELOPE_SCHEMA
        assert live["taint_level"] == "UNTRUSTED_EXTERNAL"
        assert live["schema_valid"] is True
        assert live["response_contract_errors"] == []
        assert live["canonical_data"] == {
            "id": "42",
            "title": "Tanukura Widget",
            "status": "active",
            "url": "https://partner.example/items/42",
        }

        # 5. Breaking-change drift detection when upstream removes an operation & adds a required field
        srv.v2_breaking = True
        a2 = scan_remote_api(base, api_id="partner-demo", allow_localhost=True, atlas_dir=atlas_dir)
        assert a2.drift["status"] == "breaking_drift"
        assert "delete_legacy_item" in a2.drift["removed_operations"]
        assert any("tier" in msg for msg in a2.drift["breaking_changes"])

        # Persistence check
        assert len(list_atlases(atlas_dir=atlas_dir)) == 1
        assert load_atlas("partner-demo", atlas_dir=atlas_dir) is not None


def test_fastapi_app_security_and_routes(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("BENTO_TOKEN", "atlas-test-token-123")
    atlas_dir = tmp_path / "atlas_http"
    app = create_app(host="127.0.0.1", port=8776, atlas_dir=atlas_dir)
    client = TestClient(app, base_url="http://127.0.0.1:8776")
    hdrs = {"X-Bento-Token": "atlas-test-token-123"}

    # Host pinning blocks evil Host header
    bad_host = TestClient(app, base_url="http://evil.example:8776").get("/api/hub/atlas/health")
    assert bad_host.status_code == 403

    # Health & list are read-only
    assert client.get("/api/hub/atlas/health").status_code == 200
    assert client.get("/api/hub/atlas/apis").json()["count"] == 0

    # Mutating routes require X-Bento-Token
    assert client.post("/api/hub/atlas/translate", json={"payload": {"a": 1}}).status_code == 403

    # Translate works with token & enforces canonical schema
    tr = client.post(
        "/api/hub/atlas/translate",
        json={
            "payload": {"evt": {"name": "sync.ok", "count": 3}},
            "mapping": {"topic": "evt.name", "source_app": {"const": "partner"}, "payload": "evt"},
            "target_schema": "bento_event",
        },
        headers=hdrs,
    )
    assert tr.status_code == 200
    body = tr.json()
    assert body["ok"] is True
    assert body["taint_level"] == "UNTRUSTED_EXTERNAL"
    assert body["canonical_data"]["topic"] == "sync.ok"

    # Live scan through FastAPI endpoint against mock server
    with _MockExternalApiServer() as srv:
        sc = client.post(
            "/api/hub/atlas/scan",
            json={"url": f"http://127.0.0.1:{srv.port}", "api_id": "http-partner", "allow_localhost": True},
            headers=hdrs,
        )
        assert sc.status_code == 200
        assert sc.json()["schema"] == ATLAS_SCHEMA_VERSION
        assert sc.json()["operation_count"] == 3

        assert client.get("/api/hub/atlas/apis/http-partner").status_code == 200
        assert client.delete("/api/hub/atlas/apis/http-partner", headers=hdrs).status_code == 200
        assert client.get("/api/hub/atlas/apis/http-partner").status_code == 404


def test_parse_and_diff_helpers_directly() -> None:
    s1 = {"openapi": "3.0.3", "info": {"title": "T"}, "paths": {"/a": {"get": {"operationId": "op_a"}}}}
    s2 = {"openapi": "3.0.3", "info": {"title": "T"}, "paths": {"/a": {"get": {"operationId": "op_a"}}, "/b": {"get": {"operationId": "op_b"}}}}
    a1 = parse_openapi_document(s1, api_id="t", base_url="https://t.example", spec_url="https://t.example/openapi.json")
    a2 = parse_openapi_document(s2, api_id="t", base_url="https://t.example", spec_url="https://t.example/openapi.json")
    d = diff_atlases(a1, a2)
    assert d["status"] == "non_breaking_drift"
    assert d["added_operations"] == ["op_b"]
    res = translate_payload({"x": 1}, {"id": {"from": "x", "type": "str"}, "title": {"const": "ok"}}, target_schema="resource_item")
    assert res["ok"] is True
