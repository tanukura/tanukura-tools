"""Horizon 0 security tests for pr-proctor (`WB-01`)."""

from __future__ import annotations

import importlib
import os
import re
import socket
import sys
import threading
import time
from pathlib import Path

import httpx
import uvicorn
from fastapi.middleware.cors import CORSMiddleware
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient
from typer.testing import CliRunner

from pr_proctor.api import create_app
from pr_proctor.bento_bridge import DEFAULT_BENTO_PORT, TOKEN_HEADER, auth_headers
from pr_proctor.db import ProctorStore

_MUTATING_METHODS = {"POST", "PUT", "PATCH", "DELETE"}


def _materialize_path(path: str) -> str:
    # `{number}` must be a valid int for FastAPI path parsing
    path = path.replace("{number}", "1")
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


def test_every_mutating_route_rejects_missing_empty_and_bad_token(tmp_path: Path) -> None:
    store = ProctorStore(db_path=tmp_path / "proctor.db")
    app = create_app(store=store, start_worker=False, register_bento=False)
    routes = _mutating_routes(app)
    # 23 app mutating routes + POST /api/bento/events
    assert len(routes) == 24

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

    # Confirm rejected mutation performed no side effect on settings
    before = store.get_settings().enabled
    r_toggle = client.post("/api/toggle", json={"enabled": not before})
    assert r_toggle.status_code == 403
    assert store.get_settings().enabled is before


def test_valid_token_and_readonly_gets(tmp_path: Path) -> None:
    store = ProctorStore(db_path=tmp_path / "proctor.db")
    app = create_app(store=store, start_worker=False, register_bento=False)
    client = TestClient(app, base_url=f"http://127.0.0.1:{DEFAULT_BENTO_PORT}")

    assert client.get("/api/health").status_code == 200
    assert client.get("/api/overview").status_code == 200
    assert client.get("/api/settings").status_code == 200
    assert client.get("/api/bento/manifest").status_code == 200
    assert client.get("/api/bento/peers").status_code == 200

    r_toggle = client.post("/api/toggle", json={"enabled": True}, headers=auth_headers())
    assert r_toggle.status_code == 200
    assert r_toggle.json()["settings"]["enabled"] is True

    assert client.post("/api/logs/verbose", json={"verbose": False}, headers=auth_headers()).status_code == 200
    assert client.post("/api/logs/clear", headers=auth_headers()).status_code == 200


def test_host_header_pinning_blocks_untrusted_hosts(tmp_path: Path) -> None:
    store = ProctorStore(db_path=tmp_path / "proctor.db")
    app = create_app(store=store, start_worker=False, register_bento=False)
    client = TestClient(app, base_url=f"http://127.0.0.1:{DEFAULT_BENTO_PORT}")

    for bad_host in ("evil.com", f"127.0.0.1:{DEFAULT_BENTO_PORT + 100}", "testserver", ""):
        r_get = client.get("/api/health", headers={"Host": bad_host})
        assert r_get.status_code == 403
        assert r_get.json()["detail"] == "untrusted Host header"

        r_post = client.post(
            "/api/toggle",
            json={"enabled": True},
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

    app_wildcard_bind = create_app(
        store=store,
        start_worker=False,
        host="0.0.0.0",
        port=DEFAULT_BENTO_PORT,
        register_bento=False,
    )
    client_wb = TestClient(app_wildcard_bind, base_url=f"http://127.0.0.1:{DEFAULT_BENTO_PORT}")
    assert client_wb.get("/api/health", headers={"Host": f"0.0.0.0:{DEFAULT_BENTO_PORT}"}).status_code == 403


def test_loopback_cors_rejects_evil_origin_and_forbids_wildcards(tmp_path: Path) -> None:
    store = ProctorStore(db_path=tmp_path / "proctor.db")
    app = create_app(store=store, start_worker=False, register_bento=False)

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
            "/api/toggle",
            headers={
                "Origin": allowed_origin,
                "Access-Control-Request-Method": "POST",
                "Access-Control-Request-Headers": "X-Bento-Token",
            },
        )
        assert r_pre.status_code == 200
        assert r_pre.headers.get("access-control-allow-origin") == allowed_origin


def test_cli_on_off_send_bento_token_headers(monkeypatch) -> None:
    from pr_proctor import cli as cli_mod

    recorded: list[dict] = []

    class _FakeResp:
        def raise_for_status(self) -> None:
            return None

    def _fake_post(url: str, *, json=None, headers=None, timeout=None):
        recorded.append({"url": url, "json": json, "headers": headers})
        return _FakeResp()

    monkeypatch.setattr(cli_mod.httpx, "post", _fake_post)
    expected = auth_headers()
    cli_mod.on(url=f"http://127.0.0.1:{DEFAULT_BENTO_PORT}")
    cli_mod.off(url=f"http://127.0.0.1:{DEFAULT_BENTO_PORT}")

    assert len(recorded) == 2
    assert recorded[0]["headers"] == expected
    assert recorded[0]["json"] == {"enabled": True}
    assert recorded[1]["headers"] == expected
    assert recorded[1]["json"] == {"enabled": False}


def test_standalone_importerror_fallback_require_bento_token(tmp_path: Path, monkeypatch) -> None:
    from pr_proctor import api as api_mod
    from pr_proctor import bento_bridge

    for mod_name in list(sys.modules):
        if mod_name == "tanukura_bento" or mod_name.startswith("tanukura_bento."):
            monkeypatch.setitem(sys.modules, mod_name, None)
    monkeypatch.setitem(sys.modules, "tanukura_bento", None)

    try:
        reloaded_bridge = importlib.reload(bento_bridge)
        assert reloaded_bridge.BENTO_AVAILABLE is False
        reloaded_api_mod = importlib.reload(api_mod)

        store = ProctorStore(db_path=tmp_path / "fallback.db")
        fallback_app = reloaded_api_mod.create_app(store=store, start_worker=False, register_bento=False)
        client = TestClient(fallback_app, base_url=f"http://127.0.0.1:{reloaded_bridge.DEFAULT_BENTO_PORT}")

        assert client.get("/api/health").status_code == 200
        assert client.post("/api/toggle", json={"enabled": True}).status_code == 403
        assert client.post("/api/toggle", json={"enabled": True}, headers={TOKEN_HEADER: "wrong"}).status_code == 403

        headers = reloaded_bridge.auth_headers()
        assert (tmp_path / "bento_home" / "auth.token").is_file()
        assert client.post("/api/toggle", json={"enabled": True}, headers=headers).status_code == 200

        monkeypatch.setenv("BENTO_TOKEN", "env-override-secret-token")
        assert client.post("/api/toggle", json={"enabled": False}, headers=headers).status_code == 403
        assert (
            client.post(
                "/api/toggle",
                json={"enabled": False},
                headers={TOKEN_HEADER: "env-override-secret-token"},
            ).status_code
            == 200
        )
    finally:
        monkeypatch.undo()
        importlib.reload(bento_bridge)
        importlib.reload(api_mod)


def test_serve_spa_blocks_traversal_and_escapes(tmp_path: Path, monkeypatch) -> None:
    from pr_proctor import api as api_mod

    store = ProctorStore(db_path=tmp_path / "proctor.db")
    app = create_app(store=store, start_worker=False, register_bento=False)
    client = TestClient(app, base_url=f"http://127.0.0.1:{DEFAULT_BENTO_PORT}")

    r_root = client.get("/")
    assert r_root.status_code == 200
    assert "text/html" in r_root.headers.get("content-type", "")

    r_virtual = client.get("/dashboard")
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

    r_unc = client.get(f"http://127.0.0.1:{DEFAULT_BENTO_PORT}//127.0.0.1/c$/Windows/win.ini")
    assert r_unc.status_code == 404

    dist_dir = tmp_path / "web_dist"
    (dist_dir / "assets").mkdir(parents=True)
    (dist_dir / "index.html").write_text("<html><body>SPA</body></html>", encoding="utf-8")
    (dist_dir / "assets" / "app.js").write_text("console.log('ok');", encoding="utf-8")
    outside_secret = tmp_path / "secret.txt"
    outside_secret.write_text("TOP_SECRET", encoding="utf-8")

    monkeypatch.setattr(api_mod, "WEB_DIST_DIR", dist_dir)
    isolated_app = api_mod.create_app(store=store, start_worker=False, register_bento=False)
    iso_client = TestClient(isolated_app, base_url=f"http://127.0.0.1:{DEFAULT_BENTO_PORT}")
    assert iso_client.get("/").status_code == 200
    assert iso_client.get("/dashboard").status_code == 200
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

    store = ProctorStore(db_path=tmp_path / "proctor.db")
    app = create_app(store=store, start_worker=False, register_bento=False)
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


def _free_tcp_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def test_cli_live_uvicorn_status_on_off_and_error_paths(tmp_path: Path, monkeypatch) -> None:
    from pr_proctor import cli as cli_mod

    port = _free_tcp_port()
    base_url = f"http://127.0.0.1:{port}"
    store = ProctorStore(db_path=tmp_path / "live.db")
    app = create_app(store=store, start_worker=False, host="127.0.0.1", port=port, register_bento=False)

    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="error"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()

    runner = CliRunner()
    try:
        deadline = time.monotonic() + 10.0
        while time.monotonic() < deadline:
            try:
                if httpx.get(f"{base_url}/api/health", timeout=0.5).status_code == 200:
                    break
            except Exception:
                time.sleep(0.05)
        else:
            raise AssertionError("Live uvicorn server did not become ready")

        # Initial status -> OFF
        r_status_off = runner.invoke(cli_mod.app, ["status", "--url", base_url])
        assert r_status_off.exit_code == 0, r_status_off.output
        assert "OFF" in r_status_off.output

        # Turn ON with valid token
        r_on = runner.invoke(cli_mod.app, ["on", "--url", base_url])
        assert r_on.exit_code == 0, r_on.output
        assert store.get_settings().enabled is True

        # Status -> ON
        r_status_on = runner.invoke(cli_mod.app, ["status", "--url", base_url])
        assert r_status_on.exit_code == 0, r_status_on.output
        assert "ON" in r_status_on.output

        # Turn OFF with valid token
        r_off = runner.invoke(cli_mod.app, ["off", "--url", base_url])
        assert r_off.exit_code == 0, r_off.output
        assert store.get_settings().enabled is False

        # Wrong X-Bento-Token -> clean exit code 1 without changing state
        monkeypatch.setattr(cli_mod, "auth_headers", lambda: {TOKEN_HEADER: "wrong-cli-token"})
        r_bad_on = runner.invoke(cli_mod.app, ["on", "--url", base_url])
        assert r_bad_on.exit_code == 1
        assert store.get_settings().enabled is False

        r_bad_off = runner.invoke(cli_mod.app, ["off", "--url", base_url])
        assert r_bad_off.exit_code == 1
    finally:
        server.should_exit = True
        thread.join(timeout=5.0)

    # Status against a 403-rejecting server (Host mismatch) must exit 1
    mismatch_port = _free_tcp_port()
    mismatch_url = f"http://127.0.0.1:{mismatch_port}"
    mismatch_app = create_app(
        store=store,
        start_worker=False,
        host="127.0.0.1",
        port=mismatch_port + 1,
        register_bento=False,
    )
    mismatch_server = uvicorn.Server(
        uvicorn.Config(mismatch_app, host="127.0.0.1", port=mismatch_port, log_level="error")
    )
    mismatch_thread = threading.Thread(target=mismatch_server.run, daemon=True)
    mismatch_thread.start()
    try:
        deadline = time.monotonic() + 10.0
        while time.monotonic() < deadline:
            try:
                if httpx.get(f"{mismatch_url}/api/health", timeout=0.5).status_code == 403:
                    break
            except Exception:
                time.sleep(0.05)
        else:
            raise AssertionError("Mismatch uvicorn server did not become ready")

        r_status_403 = runner.invoke(cli_mod.app, ["status", "--url", mismatch_url])
        assert r_status_403.exit_code == 1
    finally:
        mismatch_server.should_exit = True
        mismatch_thread.join(timeout=5.0)

    # Unreachable server -> clean exit code 1 for status, on, off
    dead_url = f"http://127.0.0.1:{_free_tcp_port()}"
    assert runner.invoke(cli_mod.app, ["status", "--url", dead_url]).exit_code == 1
    assert runner.invoke(cli_mod.app, ["on", "--url", dead_url]).exit_code == 1
    assert runner.invoke(cli_mod.app, ["off", "--url", dead_url]).exit_code == 1
