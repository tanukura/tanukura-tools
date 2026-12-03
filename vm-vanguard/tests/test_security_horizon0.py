"""Horizon 0 security tests for vm-vanguard (`WB-01`)."""

from __future__ import annotations

import importlib
import re
import sys
from pathlib import Path

from fastapi.middleware.cors import CORSMiddleware
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient

from vm_vanguard import VmExecutionTarget, VmVanguardManager, VmVanguardStore
from vm_vanguard.bento_bridge import (
    DEFAULT_BENTO_PORT,
    TOKEN_HEADER,
    VmVanguardBentoBridge,
    auth_headers,
    create_vm_vanguard_app,
)

_MUTATING_METHODS = {"POST", "PUT", "PATCH", "DELETE"}


def _materialize_path(path: str) -> str:
    return re.sub(r"\{[^}]+\}", "demo_id", path)


def _iter_api_routes(routes, prefix: str = ""):
    for route in routes:
        if isinstance(route, APIRoute):
            full_path = f"{prefix}{route.path}" if prefix and not route.path.startswith(prefix) else route.path
            yield full_path, route
        elif hasattr(route, "original_router"):
            inc_prefix = getattr(getattr(route, "include_context", None), "prefix", "") or ""
            yield from _iter_api_routes(route.original_router.routes, prefix=prefix + inc_prefix)


def _mutating_routes(app) -> list[tuple[str, str]]:
    found: list[tuple[str, str]] = []
    for full_path, route in _iter_api_routes(app.routes):
        for method in sorted(route.methods & _MUTATING_METHODS):
            found.append((method, full_path))
    return found


def _make_app(tmp_path: Path, *, host: str = "127.0.0.1", port: int = DEFAULT_BENTO_PORT):
    store = VmVanguardStore(db_path=tmp_path / "vm_vanguard.db")
    mgr = VmVanguardManager(store=store, target=VmExecutionTarget.DRY_RUN_SIMULATOR)
    bridge = VmVanguardBentoBridge(mgr, host=host, port=port)
    return create_vm_vanguard_app(manager=mgr, bridge=bridge, host=host, port=port, register_bento=False), store


def test_every_mutating_route_rejects_missing_empty_and_bad_token(tmp_path: Path) -> None:
    app, store = _make_app(tmp_path)
    routes = _mutating_routes(app)
    # 9 app mutating routes + POST /api/bento/events
    assert len(routes) == 10

    client = TestClient(app, base_url=f"http://127.0.0.1:{DEFAULT_BENTO_PORT}")
    for method, path in routes:
        target = _materialize_path(path)
        for bad_headers in (
            {},
            {TOKEN_HEADER: ""},
            {TOKEN_HEADER: "   "},
            {TOKEN_HEADER: "invalid-token-value"},
        ):
            resp = client.request(method, target, json={}, headers=bad_headers)
            assert resp.status_code == 403, f"{method} {path} accepted {bad_headers!r}: {resp.status_code}"
            assert TOKEN_HEADER in resp.json()["detail"]

    # Confirm rejected mutation performed no side effect
    r_prov = client.post("/api/vms/preset/postgres", params={"name": "unauth-pg"})
    assert r_prov.status_code == 403
    assert store.list_vms(include_destroyed=True) == []


def test_valid_token_and_readonly_gets(tmp_path: Path) -> None:
    app, _ = _make_app(tmp_path)
    client = TestClient(app, base_url=f"http://127.0.0.1:{DEFAULT_BENTO_PORT}")

    assert client.get("/api/health").status_code == 200
    assert client.get("/api/vms/ontology").status_code == 200
    assert client.get("/api/vms").status_code == 200
    assert client.get("/api/bento/inbox").status_code == 200

    r_reclaim = client.post(
        "/api/vms/memory/reclaim",
        json={"reason": "test", "only_auto_yieldable": True},
        headers=auth_headers(),
    )
    assert r_reclaim.status_code == 200


def test_host_header_pinning_blocks_untrusted_hosts(tmp_path: Path) -> None:
    app, _ = _make_app(tmp_path)
    client = TestClient(app, base_url=f"http://127.0.0.1:{DEFAULT_BENTO_PORT}")

    for bad_host in ("evil.com", f"127.0.0.1:{DEFAULT_BENTO_PORT + 100}", "testserver", ""):
        r_get = client.get("/api/health", headers={"Host": bad_host})
        assert r_get.status_code == 403
        assert r_get.json()["detail"] == "untrusted Host header"

        r_post = client.post(
            "/api/vms/memory/reclaim",
            json={"reason": "test"},
            headers={"Host": bad_host, **auth_headers()},
        )
        assert r_post.status_code == 403
        assert r_post.json()["detail"] == "untrusted Host header"

    for good_host in (
        f"127.0.0.1:{DEFAULT_BENTO_PORT}",
        f"localhost:{DEFAULT_BENTO_PORT}",
        f"[::1]:{DEFAULT_BENTO_PORT}",
    ):
        assert client.get("/api/health", headers={"Host": good_host}).status_code == 200

    app_wildcard_bind, _ = _make_app(tmp_path / "wb", host="0.0.0.0")
    client_wb = TestClient(app_wildcard_bind, base_url=f"http://127.0.0.1:{DEFAULT_BENTO_PORT}")
    assert client_wb.get("/api/health", headers={"Host": f"0.0.0.0:{DEFAULT_BENTO_PORT}"}).status_code == 403


def test_loopback_cors_rejects_evil_origin_and_forbids_wildcards(tmp_path: Path) -> None:
    app, _ = _make_app(tmp_path)

    cors_entries = [m for m in app.user_middleware if m.cls is CORSMiddleware]
    assert len(cors_entries) == 1
    opts = cors_entries[0].kwargs
    assert "*" not in opts["allow_origins"]
    assert "*" not in opts["allow_methods"]
    assert "*" not in opts["allow_headers"]

    client = TestClient(app, base_url=f"http://127.0.0.1:{DEFAULT_BENTO_PORT}")
    evil = "http://evil.example"
    r_get_evil = client.get("/api/health", headers={"Origin": evil})
    assert r_get_evil.status_code == 200
    assert "access-control-allow-origin" not in r_get_evil.headers

    r_opt_evil = client.options(
        "/api/health",
        headers={"Origin": evil, "Access-Control-Request-Method": "POST"},
    )
    assert "access-control-allow-origin" not in r_opt_evil.headers

    for allowed_origin in (
        f"http://127.0.0.1:{DEFAULT_BENTO_PORT}",
        f"http://localhost:{DEFAULT_BENTO_PORT}",
    ):
        r_ok = client.get("/api/health", headers={"Origin": allowed_origin})
        assert r_ok.status_code == 200
        assert r_ok.headers.get("access-control-allow-origin") == allowed_origin
        assert r_ok.headers.get("access-control-allow-credentials") == "true"

        r_pre = client.options(
            "/api/vms/memory/reclaim",
            headers={
                "Origin": allowed_origin,
                "Access-Control-Request-Method": "POST",
                "Access-Control-Request-Headers": "X-Bento-Token",
            },
        )
        assert r_pre.status_code == 200
        assert r_pre.headers.get("access-control-allow-origin") == allowed_origin


def test_standalone_importerror_fallback_require_bento_token(tmp_path: Path, monkeypatch) -> None:
    from vm_vanguard import bento_bridge

    for mod_name in list(sys.modules):
        if mod_name == "tanukura_bento" or mod_name.startswith("tanukura_bento."):
            monkeypatch.setitem(sys.modules, mod_name, None)
    monkeypatch.setitem(sys.modules, "tanukura_bento", None)

    try:
        reloaded_bridge = importlib.reload(bento_bridge)
        assert reloaded_bridge.BENTO_AVAILABLE is False

        store = VmVanguardStore(db_path=tmp_path / "fallback.db")
        mgr = VmVanguardManager(store=store, target=VmExecutionTarget.DRY_RUN_SIMULATOR)
        bridge = reloaded_bridge.VmVanguardBentoBridge(mgr)
        fallback_app = reloaded_bridge.create_vm_vanguard_app(manager=mgr, bridge=bridge, register_bento=False)
        client = TestClient(fallback_app, base_url=f"http://127.0.0.1:{reloaded_bridge.DEFAULT_BENTO_PORT}")

        assert client.get("/api/health").status_code == 200
        assert client.post("/api/vms/memory/reclaim", json={"reason": "test"}).status_code == 403
        assert (
            client.post(
                "/api/vms/memory/reclaim",
                json={"reason": "test"},
                headers={TOKEN_HEADER: "wrong"},
            ).status_code
            == 403
        )

        headers = reloaded_bridge.auth_headers()
        assert (tmp_path / "bento_home" / "auth.token").is_file()
        assert (
            client.post(
                "/api/vms/memory/reclaim",
                json={"reason": "test"},
                headers=headers,
            ).status_code
            == 200
        )

        monkeypatch.setenv("BENTO_TOKEN", "env-override-secret-token")
        assert (
            client.post(
                "/api/vms/memory/reclaim",
                json={"reason": "test"},
                headers=headers,
            ).status_code
            == 403
        )
        assert (
            client.post(
                "/api/vms/memory/reclaim",
                json={"reason": "test"},
                headers={TOKEN_HEADER: "env-override-secret-token"},
            ).status_code
            == 200
        )
    finally:
        monkeypatch.undo()
        importlib.reload(bento_bridge)


def test_get_vms_sync_requires_bento_token(tmp_path: Path, monkeypatch) -> None:
    store = VmVanguardStore(db_path=tmp_path / "vm_vanguard.db")
    mgr = VmVanguardManager(store=store, target=VmExecutionTarget.DRY_RUN_SIMULATOR)
    bridge = VmVanguardBentoBridge(mgr, host="127.0.0.1", port=DEFAULT_BENTO_PORT)
    app = create_vm_vanguard_app(manager=mgr, bridge=bridge, host="127.0.0.1", port=DEFAULT_BENTO_PORT, register_bento=False)

    sync_calls = 0

    async def _spy_sync():
        nonlocal sync_calls
        sync_calls += 1
        return []

    monkeypatch.setattr(mgr, "sync_with_hypervisor", _spy_sync)
    client = TestClient(app, base_url=f"http://127.0.0.1:{DEFAULT_BENTO_PORT}")

    # sync=False remains open read-only
    assert client.get("/api/vms").status_code == 200
    assert client.get("/api/vms?sync=false").status_code == 200
    assert sync_calls == 0

    # sync=true requires valid X-Bento-Token and never calls sync_with_hypervisor on failure
    for bad_headers in ({}, {TOKEN_HEADER: ""}, {TOKEN_HEADER: "   "}, {TOKEN_HEADER: "invalid-token"}):
        resp = client.get("/api/vms?sync=true", headers=bad_headers)
        assert resp.status_code == 403
        assert TOKEN_HEADER in resp.json()["detail"]
    assert sync_calls == 0

    # Valid token allows sync=true and invokes sync_with_hypervisor once
    ok_resp = client.get("/api/vms?sync=true", headers=auth_headers())
    assert ok_resp.status_code == 200
    assert sync_calls == 1


def test_allowed_origins_and_hosts_sanitization(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv(
        "BENTO_ALLOWED_ORIGINS",
        "*,null,http://0.0.0.0:8770,http://[::]:8770,http://user@localhost:5173,"
        "http://localhost:5173/bad,http://localhost:5173?q=1,http://localhost:5173#frag,"
        "javascript:alert(1),http://localhost:99999,http://localhost:5173/",
    )
    monkeypatch.setenv(
        "BENTO_ALLOWED_HOSTS",
        "*,*.evil.com,0.0.0.0:8770,[::]:8770,bento.internal:99999,bento.internal:0,"
        "bento.internal:80@evil.com,foo bar,http://evil.com,bento.internal,custom.local:9000",
    )

    app, _ = _make_app(tmp_path)
    cors_entries = [m for m in app.user_middleware if m.cls is CORSMiddleware]
    assert len(cors_entries) == 1
    allow_origins = cors_entries[0].kwargs["allow_origins"]
    assert "*" not in allow_origins
    assert "null" not in allow_origins
    assert "http://localhost:5173" in allow_origins
    assert "http://localhost:5173/" not in allow_origins
    assert not any("0.0.0.0" in o or "/bad" in o or "@" in o for o in allow_origins)

    client = TestClient(app, base_url=f"http://127.0.0.1:{DEFAULT_BENTO_PORT}")
    assert "access-control-allow-origin" not in client.get("/api/health", headers={"Origin": "http://evil.example"}).headers
    assert "access-control-allow-origin" not in client.get("/api/health", headers={"Origin": "null"}).headers
    r_ok_origin = client.get("/api/health", headers={"Origin": "http://localhost:5173"})
    assert r_ok_origin.headers.get("access-control-allow-origin") == "http://localhost:5173"

    for bad_host in ("*", "evil.com", "0.0.0.0:8770", "[::]:8770", "bento.internal:99999", ""):
        assert client.get("/api/health", headers={"Host": bad_host}).status_code == 403

    for good_host in (
        "bento.internal",
        "custom.local:9000",
        f"LOCALHOST:{DEFAULT_BENTO_PORT}",
        f" 127.0.0.1:{DEFAULT_BENTO_PORT} ",
    ):
        assert client.get("/api/health", headers={"Host": good_host}).status_code == 200
