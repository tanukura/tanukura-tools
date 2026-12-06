"""End-to-end tests for `key-keep oauth` (RFC 8628 Device Flow, RFC 7636 Loopback PKCE, and refresh)."""

from __future__ import annotations

import base64
import hashlib
import http.server
import json
import threading
import time
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Self

import pytest

from key_keep import (
    KeyringVault,
    OAuthError,
    delete_oauth_token,
    generate_pkce_pair,
    get_valid_oauth_token,
    list_oauth_connections,
    login_device_flow,
    login_pkce_flow,
    oauth_status,
    refresh_oauth_token,
)
from key_keep.cli import main as cli_main


class _MockOAuthServer:
    """In-process loopback HTTP server simulating RFC 8628 Device Flow, RFC 7636 PKCE, and refresh."""

    def __init__(self) -> None:
        self.poll_count = 0
        self.refresh_count = 0
        self.last_pkce_challenge = ""
        self.last_pkce_verifier = ""
        parent = self

        class _Handler(http.server.BaseHTTPRequestHandler):
            def log_message(self, format: str, *args: object) -> None:
                del format, args

            def _send_json(self, code: int, body: dict) -> None:
                raw = json.dumps(body).encode("utf-8")
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

            def do_POST(self) -> None:
                length = int(self.headers.get("Content-Length") or 0)
                raw = self.rfile.read(length).decode("utf-8")
                form = {k: v[0] for k, v in urllib.parse.parse_qs(raw).items()}

                if self.path == "/device/code":
                    self._send_json(
                        200,
                        {
                            "device_code": "dev-secret-123",
                            "user_code": "ABCD-1234",
                            "verification_uri": f"http://127.0.0.1:{parent.port}/verify",
                            "expires_in": 300,
                            "interval": 1,
                        },
                    )
                    return

                if self.path == "/token":
                    gt = form.get("grant_type")
                    if gt == "urn:ietf:params:oauth:grant-type:device_code":
                        parent.poll_count += 1
                        if parent.poll_count == 1:
                            self._send_json(400, {"error": "authorization_pending"})
                            return
                        if parent.poll_count == 2:
                            self._send_json(400, {"error": "slow_down"})
                            return
                        self._send_json(
                            200,
                            {
                                "access_token": "tok_device_secret_value_001",
                                "refresh_token": "ref_device_secret_001",
                                "token_type": "Bearer",
                                "scope": "read:user repo",
                                "expires_in": 3600,
                            },
                        )
                        return

                    if gt == "authorization_code":
                        verifier = form.get("code_verifier", "")
                        parent.last_pkce_verifier = verifier
                        expected_ch = (
                            base64.urlsafe_b64encode(hashlib.sha256(verifier.encode("ascii")).digest())
                            .rstrip(b"=")
                            .decode("ascii")
                        )
                        if expected_ch != parent.last_pkce_challenge:
                            self._send_json(400, {"error": "invalid_grant", "error_description": "PKCE mismatch"})
                            return
                        self._send_json(
                            200,
                            {
                                "access_token": "tok_pkce_secret_value_002",
                                "refresh_token": "ref_pkce_secret_002",
                                "token_type": "Bearer",
                                "scope": "openid email",
                                "expires_in": 1,  # short TTL to test auto-refresh
                            },
                        )
                        return

                    if gt == "refresh_token":
                        parent.refresh_count += 1
                        self._send_json(
                            200,
                            {
                                "access_token": f"tok_refreshed_{parent.refresh_count}",
                                "token_type": "Bearer",
                                "expires_in": 7200,
                            },
                        )
                        return

                self._send_json(404, {"error": "not_found"})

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


def _make_vault(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> KeyringVault:
    monkeypatch.setenv("KEY_KEEP_MASTER_KEY", "test-oauth-master-key")
    return KeyringVault(
        service="tanukura-oauth-test",
        use_os_native=False,
        allow_env=False,
        os_secrets_dir=tmp_path / "os_vault",
        shared_vault_dir=tmp_path / "shared_vault",
    )


def test_pkce_pair_generation_is_rfc7636_s256() -> None:
    verifier, challenge = generate_pkce_pair()
    assert len(verifier) >= 43
    expected = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode("ascii")).digest()).rstrip(b"=").decode("ascii")
    assert challenge == expected


def test_rfc8628_device_flow_polls_stores_in_vault_and_redacts_status(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    vault = _make_vault(tmp_path, monkeypatch)
    seen_codes: list[str] = []
    sleeps: list[float] = []

    with _MockOAuthServer() as mock:
        status = login_device_flow(
            "github",
            "client-gh-test",
            store=vault,
            scopes=("read:user", "repo"),
            device_url=f"http://127.0.0.1:{mock.port}/device/code",
            token_url=f"http://127.0.0.1:{mock.port}/token",
            open_browser=False,
            copy_clipboard=False,
            allow_localhost=True,
            on_user_code=lambda auth: seen_codes.append(auth.user_code),
            sleep_fn=lambda s: sleeps.append(s),
        )

        assert seen_codes == ["ABCD-1234"]
        # First poll pending (1s), second poll slow_down (+5s -> 6s), third poll succeeds!
        assert sleeps == [1.0, 6.0]
        assert status.ok is True
        assert status.present is True
        assert status.flow == "device"
        assert status.has_refresh_token is True
        assert set(status.scopes) == {"read:user", "repo"}

        # Security invariant: serialized status NEVER exposes raw tokens!
        dumped = json.dumps(status.to_dict())
        assert "tok_device_secret_value_001" not in dumped
        assert "ref_device_secret_001" not in dumped

        # Trusted in-process API retrieves token from vault
        assert get_valid_oauth_token("github", store=vault, auto_refresh=False) == "tok_device_secret_value_001"
        assert len(list_oauth_connections(store=vault)) == 1

        # Explicit refresh updates vault atomically
        refreshed = refresh_oauth_token("github", store=vault, allow_localhost=True)
        assert refreshed.present is True
        assert "tok_refreshed_1" not in json.dumps(refreshed.to_dict())
        assert get_valid_oauth_token("github", store=vault, auto_refresh=False) == "tok_refreshed_1"

        # Logout removes token from vault
        assert delete_oauth_token("github", store=vault) is True
        assert oauth_status("github", store=vault).present is False


def test_rfc7636_loopback_pkce_flow_and_auto_refresh(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    vault = _make_vault(tmp_path, monkeypatch)

    with _MockOAuthServer() as mock:

        def _simulate_browser_consent(auth_url: str) -> None:
            parsed = urllib.parse.urlparse(auth_url)
            qs = {k: v[0] for k, v in urllib.parse.parse_qs(parsed.query).items()}
            mock.last_pkce_challenge = qs["code_challenge"]
            cb_url = f"{qs['redirect_uri']}?code=auth-code-xyz&state={urllib.parse.quote(qs['state'])}"

            def _hit() -> None:
                with urllib.request.urlopen(cb_url, timeout=5) as r:
                    assert r.status == 200

            threading.Thread(target=_hit, daemon=True).start()

        status = login_pkce_flow(
            "google",
            "client-google-test",
            store=vault,
            scopes=("openid", "email"),
            auth_url=f"http://127.0.0.1:{mock.port}/authorize",
            token_url=f"http://127.0.0.1:{mock.port}/token",
            open_browser=False,
            allow_localhost=True,
            timeout_s=10.0,
            on_authorize_url=_simulate_browser_consent,
        )

        assert status.present is True
        assert status.flow == "pkce"
        assert "tok_pkce_secret_value_002" not in json.dumps(status.to_dict())

        # Token has 1s TTL -> `get_valid_oauth_token` auto-refreshes transparently!
        time.sleep(0.05)
        live_tok = get_valid_oauth_token("google", store=vault, auto_refresh=True, min_ttl_s=60.0, allow_localhost=True)
        assert live_tok == "tok_refreshed_1"
        assert mock.refresh_count == 1


def test_pkce_rejects_csrf_state_mismatch(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    vault = _make_vault(tmp_path, monkeypatch)

    with _MockOAuthServer() as mock:

        def _evil_callback(auth_url: str) -> None:
            qs = {k: v[0] for k, v in urllib.parse.parse_qs(urllib.parse.urlparse(auth_url).query).items()}
            bad_cb = f"{qs['redirect_uri']}?code=stolen&state=WRONG_STATE"
            threading.Thread(target=lambda: urllib.request.urlopen(bad_cb, timeout=5).read(), daemon=True).start()

        with pytest.raises(OAuthError, match="CSRF state mismatch"):
            login_pkce_flow(
                "google",
                "client-google-test",
                store=vault,
                auth_url=f"http://127.0.0.1:{mock.port}/authorize",
                token_url=f"http://127.0.0.1:{mock.port}/token",
                open_browser=False,
                allow_localhost=True,
                timeout_s=10.0,
                on_authorize_url=_evil_callback,
            )


def test_cli_oauth_providers_and_status(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("KEY_KEEP_MASTER_KEY", "cli-test-master-key")
    monkeypatch.setenv("BENTO_HOME", str(tmp_path / "bento_home"))

    assert cli_main(["--no-native", "oauth", "providers"]) == 0
    prov_out = json.loads(capsys.readouterr().out)
    assert any(p["id"] == "github" and p["default_flow"] == "device" for p in prov_out["providers"])
    assert any(p["id"] == "google" and p["default_flow"] == "pkce" for p in prov_out["providers"])

    assert cli_main(["--no-native", "oauth", "status"]) == 0
    st_out = json.loads(capsys.readouterr().out)
    assert st_out["connections"] == []

    assert cli_main(["--no-native", "oauth", "status", "github"]) == 0
    gh_out = json.loads(capsys.readouterr().out)
    assert gh_out["provider"] == "github"
    assert gh_out["present"] is False
