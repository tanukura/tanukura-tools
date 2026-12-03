"""Horizon 0 security tests for stream-steward (`WB-01`)."""

from __future__ import annotations

import os
import re
from pathlib import Path

from fastapi.middleware.cors import CORSMiddleware
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient
from tanukura_bento import TOKEN_HEADER, BentoEventBus, BentoRegistry, auth_headers

from stream_steward.api import DEFAULT_PORT, create_app
from stream_steward.db import StewardStore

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


def _make_app(tmp_path: Path, *, host: str = "127.0.0.1", port: int = DEFAULT_PORT):
    store = StewardStore(db_path=tmp_path / "steward.db")
    reg = BentoRegistry(registry_path=tmp_path / "registry.json")
    bus = BentoEventBus(db_path=tmp_path / "events.db", registry=reg)
    return create_app(store=store, registry=reg, event_bus=bus, host=host, port=port, register_bento=False), store


def test_every_mutating_route_rejects_missing_empty_and_bad_token(tmp_path: Path) -> None:
    app, store = _make_app(tmp_path)
    routes = _mutating_routes(app)
    # 8 app mutating routes + POST /api/bento/events
    assert len(routes) == 9

    client = TestClient(app, base_url=f"http://127.0.0.1:{DEFAULT_PORT}")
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
    r_add = client.post(
        "/api/streams",
        json={"id": "unauth_stream", "name": "Nope", "upstream_local_path": str(tmp_path)},
    )
    assert r_add.status_code == 403
    assert store.list_streams() == []


def test_valid_token_and_readonly_gets(tmp_path: Path) -> None:
    app, _ = _make_app(tmp_path)
    client = TestClient(app, base_url=f"http://127.0.0.1:{DEFAULT_PORT}")

    assert client.get("/api/health").status_code == 200
    assert client.get("/api/overview").status_code == 200
    assert client.get("/api/settings").status_code == 200
    assert client.get("/api/streams").status_code == 200
    assert client.get("/api/bento/manifest").status_code == 200
    assert client.get("/api/bento/peers").status_code == 200

    assert client.put("/api/settings", json={"publish_bento_events": False}, headers=auth_headers()).status_code == 200
    assert client.post("/api/logs/verbose", json={"verbose": False}, headers=auth_headers()).status_code == 200
    assert client.post("/api/logs/clear", headers=auth_headers()).status_code == 200


def test_host_header_pinning_blocks_untrusted_hosts(tmp_path: Path) -> None:
    app, _ = _make_app(tmp_path)
    client = TestClient(app, base_url=f"http://127.0.0.1:{DEFAULT_PORT}")

    for bad_host in ("evil.com", f"127.0.0.1:{DEFAULT_PORT + 100}", "testserver", ""):
        r_get = client.get("/api/health", headers={"Host": bad_host})
        assert r_get.status_code == 403
        assert r_get.json()["detail"] == "untrusted Host header"

        r_post = client.post(
            "/api/logs/clear",
            headers={"Host": bad_host, **auth_headers()},
        )
        assert r_post.status_code == 403
        assert r_post.json()["detail"] == "untrusted Host header"

    for good_host in (
        f"127.0.0.1:{DEFAULT_PORT}",
        f"localhost:{DEFAULT_PORT}",
        f"[::1]:{DEFAULT_PORT}",
    ):
        assert client.get("/api/health", headers={"Host": good_host}).status_code == 200

    app_wildcard_bind, _ = _make_app(tmp_path / "wb", host="0.0.0.0")
    client_wb = TestClient(app_wildcard_bind, base_url=f"http://127.0.0.1:{DEFAULT_PORT}")
    assert client_wb.get("/api/health", headers={"Host": f"0.0.0.0:{DEFAULT_PORT}"}).status_code == 403


def test_loopback_cors_rejects_evil_origin_and_forbids_wildcards(tmp_path: Path) -> None:
    app, _ = _make_app(tmp_path)

    cors_entries = [m for m in app.user_middleware if m.cls is CORSMiddleware]
    assert len(cors_entries) == 1
    opts = cors_entries[0].kwargs
    assert "*" not in opts["allow_origins"]
    assert "*" not in opts["allow_methods"]
    assert "*" not in opts["allow_headers"]

    client = TestClient(app, base_url=f"http://127.0.0.1:{DEFAULT_PORT}")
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
        f"http://127.0.0.1:{DEFAULT_PORT}",
        f"http://localhost:{DEFAULT_PORT}",
    ):
        r_ok = client.get("/api/health", headers={"Origin": allowed_origin})
        assert r_ok.status_code == 200
        assert r_ok.headers.get("access-control-allow-origin") == allowed_origin
        assert r_ok.headers.get("access-control-allow-credentials") == "true"

        r_pre = client.options(
            "/api/logs/clear",
            headers={
                "Origin": allowed_origin,
                "Access-Control-Request-Method": "POST",
                "Access-Control-Request-Headers": "X-Bento-Token",
            },
        )
        assert r_pre.status_code == 200
        assert r_pre.headers.get("access-control-allow-origin") == allowed_origin


def test_serve_spa_blocks_traversal_and_escapes(tmp_path: Path, monkeypatch) -> None:
    from stream_steward import api as api_mod

    app, _ = _make_app(tmp_path)
    client = TestClient(app, base_url=f"http://127.0.0.1:{DEFAULT_PORT}")

    r_root = client.get("/")
    assert r_root.status_code == 200
    assert "text/html" in r_root.headers.get("content-type", "")

    r_virtual = client.get("/streams/123")
    assert r_virtual.status_code == 200
    assert "text/html" in r_virtual.headers.get("content-type", "")

    traversal_paths = (
        "/%2e%2e/api.py",
        "/%2e%2e/%2e%2e/%2e%2e/pyproject.toml",
        "/C:/Windows/win.ini",
        "/D:foo",
        "/..%5c..%5cpyproject.toml",
        "/%5c%5c127.0.0.1%5cc$%5cWindows%5cwin.ini",
        "/foo%00bar",
        "/api",
        "/api/nonexistent",
    )
    for bad_path in traversal_paths:
        resp = client.get(bad_path)
        assert resp.status_code == 404, f"Expected 404 for {bad_path!r}, got {resp.status_code}"

    r_unc = client.get(f"http://127.0.0.1:{DEFAULT_PORT}//127.0.0.1/c$/Windows/win.ini")
    assert r_unc.status_code == 404

    dist_dir = tmp_path / "web_dist"
    (dist_dir / "assets").mkdir(parents=True)
    (dist_dir / "index.html").write_text("<html><body>SPA</body></html>", encoding="utf-8")
    (dist_dir / "assets" / "app.js").write_text("console.log('ok');", encoding="utf-8")
    outside_secret = tmp_path / "secret.txt"
    outside_secret.write_text("TOP_SECRET", encoding="utf-8")

    monkeypatch.setattr(api_mod, "WEB_DIST_DIR", dist_dir)
    isolated_app, _ = _make_app(tmp_path / "iso")
    iso_client = TestClient(isolated_app, base_url=f"http://127.0.0.1:{DEFAULT_PORT}")
    assert iso_client.get("/").status_code == 200
    assert iso_client.get("/streams/123").status_code == 200
    assert iso_client.get("/assets/app.js").status_code == 200

    symlink_target = dist_dir / "escape.txt"
    try:
        os.symlink(outside_secret, symlink_target)
    except OSError:
        orig_resolve = Path.resolve

        def _escaped_resolve(self: Path, strict: bool = False) -> Path:
            if self.name == "escape.txt":
                return outside_secret.resolve()
            return orig_resolve(self, strict=strict)

        monkeypatch.setattr(Path, "resolve", _escaped_resolve)
        assert iso_client.get("/escape.txt").status_code == 404
    else:
        assert iso_client.get("/escape.txt").status_code == 404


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

    client = TestClient(app, base_url=f"http://127.0.0.1:{DEFAULT_PORT}")
    assert "access-control-allow-origin" not in client.get("/api/health", headers={"Origin": "http://evil.example"}).headers
    assert "access-control-allow-origin" not in client.get("/api/health", headers={"Origin": "null"}).headers
    r_ok_origin = client.get("/api/health", headers={"Origin": "http://localhost:5173"})
    assert r_ok_origin.headers.get("access-control-allow-origin") == "http://localhost:5173"

    for bad_host in ("*", "evil.com", "0.0.0.0:8770", "[::]:8770", "bento.internal:99999", ""):
        assert client.get("/api/health", headers={"Host": bad_host}).status_code == 403

    for good_host in (
        "bento.internal",
        "custom.local:9000",
        f"LOCALHOST:{DEFAULT_PORT}",
        f" 127.0.0.1:{DEFAULT_PORT} ",
    ):
        assert client.get("/api/health", headers={"Host": good_host}).status_code == 200
