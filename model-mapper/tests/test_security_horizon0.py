"""Horizon 0 security tests for model-mapper (`WB-01`)."""

from __future__ import annotations

import importlib
import os
import re
import sys
from pathlib import Path

from fastapi.middleware.cors import CORSMiddleware
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient

from model_mapper.api.app import create_app
from model_mapper.core.bento_bridge import DEFAULT_BENTO_PORT, TOKEN_HEADER, auth_headers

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


def test_every_mutating_route_rejects_missing_empty_and_bad_token(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("MODEL_MAPPER_CONFIG_DIR", str(tmp_path / "cfg"))
    app = create_app(register_bento=False)
    routes = _mutating_routes(app)
    # 44 app mutating routes (43 + split POST /api/vault/organize/plan) + POST /api/bento/events
    assert len(routes) == 45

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
    uninit_vault = tmp_path / "should_not_exist"
    r_no_side_effect = client.post("/api/vault/init", json={"root": str(uninit_vault)})
    assert r_no_side_effect.status_code == 403
    assert not uninit_vault.exists()


def test_valid_token_and_readonly_gets_and_split_organize_plan(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("MODEL_MAPPER_CONFIG_DIR", str(tmp_path / "cfg"))
    app = create_app(register_bento=False)
    client = TestClient(app, base_url=f"http://127.0.0.1:{DEFAULT_BENTO_PORT}")

    # Read-only GET routes work without token
    assert client.get("/api/health").status_code == 200
    assert client.get("/api/adapters").status_code == 200
    assert client.get("/api/bento/manifest").status_code == 200
    assert client.get("/api/bento/peers").status_code == 200

    # Mutating routes succeed with auth_headers()
    vault_dir = tmp_path / "vault"
    r_init = client.post("/api/vault/init", json={"root": str(vault_dir)}, headers=auth_headers())
    assert r_init.status_code == 200
    assert (vault_dir / "model-mapper.yaml").exists()

    assert client.post("/api/logs/verbose", json={"verbose": False}, headers=auth_headers()).status_code == 200
    assert client.post("/api/logs/clear", headers=auth_headers()).status_code == 200

    # Split route: GET is open, POST requires X-Bento-Token
    assert client.get("/api/vault/organize/plan").status_code == 200
    assert client.post("/api/vault/organize/plan").status_code == 403
    assert client.post("/api/vault/organize/plan", headers=auth_headers()).status_code == 200


def test_host_header_pinning_blocks_untrusted_hosts(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("MODEL_MAPPER_CONFIG_DIR", str(tmp_path / "cfg"))
    app = create_app(register_bento=False)
    client = TestClient(app, base_url=f"http://127.0.0.1:{DEFAULT_BENTO_PORT}")

    for bad_host in ("evil.com", f"127.0.0.1:{DEFAULT_BENTO_PORT + 100}", "testserver", ""):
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
        f"127.0.0.1:{DEFAULT_BENTO_PORT}",
        f"localhost:{DEFAULT_BENTO_PORT}",
        f"[::1]:{DEFAULT_BENTO_PORT}",
    ):
        assert client.get("/api/health", headers={"Host": good_host}).status_code == 200

    # Non-loopback bind host (0.0.0.0) must never enter pinned hosts or CORS origins
    app_wildcard_bind = create_app(host="0.0.0.0", port=DEFAULT_BENTO_PORT, register_bento=False)
    client_wb = TestClient(app_wildcard_bind, base_url=f"http://127.0.0.1:{DEFAULT_BENTO_PORT}")
    assert client_wb.get("/api/health", headers={"Host": f"0.0.0.0:{DEFAULT_BENTO_PORT}"}).status_code == 403


def test_loopback_cors_rejects_evil_origin_and_forbids_wildcards(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("MODEL_MAPPER_CONFIG_DIR", str(tmp_path / "cfg"))
    app = create_app(register_bento=False)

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
            "/api/logs/clear",
            headers={
                "Origin": allowed_origin,
                "Access-Control-Request-Method": "POST",
                "Access-Control-Request-Headers": "X-Bento-Token",
            },
        )
        assert r_pre.status_code == 200
        assert r_pre.headers.get("access-control-allow-origin") == allowed_origin


def test_standalone_importerror_fallback_require_bento_token(tmp_path: Path, monkeypatch) -> None:
    from model_mapper.api import app as app_mod
    from model_mapper.core import bento_bridge

    monkeypatch.setenv("MODEL_MAPPER_CONFIG_DIR", str(tmp_path / "cfg"))
    for mod_name in list(sys.modules):
        if mod_name == "tanukura_bento" or mod_name.startswith("tanukura_bento."):
            monkeypatch.setitem(sys.modules, mod_name, None)
    monkeypatch.setitem(sys.modules, "tanukura_bento", None)

    try:
        reloaded_bridge = importlib.reload(bento_bridge)
        assert reloaded_bridge.BENTO_AVAILABLE is False
        reloaded_app_mod = importlib.reload(app_mod)

        fallback_app = reloaded_app_mod.create_app(register_bento=False)
        client = TestClient(fallback_app, base_url=f"http://127.0.0.1:{reloaded_bridge.DEFAULT_BENTO_PORT}")

        assert client.get("/api/health").status_code == 200
        assert client.post("/api/logs/clear").status_code == 403
        assert client.post("/api/logs/clear", headers={TOKEN_HEADER: "wrong"}).status_code == 403

        # Creates auth.token under TANUKURA_BENTO_HOME and accepts it
        headers = reloaded_bridge.auth_headers()
        assert (tmp_path / "bento_home" / "auth.token").is_file()
        assert client.post("/api/logs/clear", headers=headers).status_code == 200

        # BENTO_TOKEN env var override works in fallback mode too
        monkeypatch.setenv("BENTO_TOKEN", "env-override-secret-token")
        assert client.post("/api/logs/clear", headers=headers).status_code == 403
        assert client.post("/api/logs/clear", headers={TOKEN_HEADER: "env-override-secret-token"}).status_code == 200
    finally:
        monkeypatch.undo()
        importlib.reload(bento_bridge)
        importlib.reload(app_mod)


def test_serve_spa_blocks_traversal_and_escapes(tmp_path: Path, monkeypatch) -> None:
    from model_mapper.api import app as app_mod

    monkeypatch.setenv("MODEL_MAPPER_CONFIG_DIR", str(tmp_path / "cfg"))
    app = create_app(register_bento=False)
    client = TestClient(app, base_url=f"http://127.0.0.1:{DEFAULT_BENTO_PORT}")

    # Legitimate SPA root and virtual client-side route return 200 index.html
    r_root = client.get("/")
    assert r_root.status_code == 200
    assert "text/html" in r_root.headers.get("content-type", "")

    r_virtual = client.get("/vault")
    assert r_virtual.status_code == 200
    assert "text/html" in r_virtual.headers.get("content-type", "")

    traversal_paths = (
        "/%2e%2e/api/app.py",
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

    # Protocol-relative UNC path with explicit base URL
    r_unc = client.get(f"http://127.0.0.1:{DEFAULT_BENTO_PORT}//127.0.0.1/c$/Windows/win.ini")
    assert r_unc.status_code == 404

    # Symlink / outside-target containment test on isolated temp web_dist
    dist_dir = tmp_path / "web_dist"
    (dist_dir / "assets").mkdir(parents=True)
    (dist_dir / "index.html").write_text("<html><body>SPA</body></html>", encoding="utf-8")
    (dist_dir / "assets" / "app.js").write_text("console.log('ok');", encoding="utf-8")
    outside_secret = tmp_path / "secret.txt"
    outside_secret.write_text("TOP_SECRET", encoding="utf-8")

    monkeypatch.setattr(app_mod, "WEB_DIST_DIR", dist_dir)
    isolated_app = app_mod.create_app(register_bento=False)
    iso_client = TestClient(isolated_app, base_url=f"http://127.0.0.1:{DEFAULT_BENTO_PORT}")
    assert iso_client.get("/").status_code == 200
    assert iso_client.get("/vault").status_code == 200
    assert iso_client.get("/assets/app.js").status_code == 200

    symlink_target = dist_dir / "escape.txt"
    try:
        os.symlink(outside_secret, symlink_target)
    except OSError:
        # Symlink privilege may be unavailable on unprivileged Windows hosts: simulate escaped resolve()
        orig_resolve = Path.resolve

        def _escaped_resolve(self: Path, strict: bool = False) -> Path:
            if self.name == "escape.txt":
                return outside_secret.resolve()
            return orig_resolve(self, strict=strict)

        monkeypatch.setattr(Path, "resolve", _escaped_resolve)
        assert iso_client.get("/escape.txt").status_code == 404
    else:
        assert iso_client.get("/escape.txt").status_code == 404


def test_restore_point_details_rejects_traversal_snap_id(tmp_path: Path, monkeypatch) -> None:
    from model_mapper.core.restore import get_restore_point_details

    monkeypatch.setenv("MODEL_MAPPER_CONFIG_DIR", str(tmp_path / "cfg"))
    app = create_app(register_bento=False)
    client = TestClient(app, base_url=f"http://127.0.0.1:{DEFAULT_BENTO_PORT}")

    vault_dir = tmp_path / "vault"
    assert client.post("/api/vault/init", json={"root": str(vault_dir)}, headers=auth_headers()).status_code == 200

    for bad_snap in ("..", ".", "../secret", "..\\secret", "C:/Windows", "bad:id", "a\x00b"):
        assert get_restore_point_details(vault_dir, bad_snap) is None

    assert client.get("/api/restore-points/%2e%2e").status_code == 404


def test_allowed_origins_and_hosts_sanitization(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("MODEL_MAPPER_CONFIG_DIR", str(tmp_path / "cfg"))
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

    app = create_app(register_bento=False)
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
