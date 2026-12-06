"""Zero-dependency OAuth 2.0 Device Flow (RFC 8628) & Loopback PKCE (RFC 7636) for `key-keep`.

Designed specifically for human-in-the-loop agentic authentication:
- Agents initiate least-privilege OAuth consent without ever seeing user passwords, cookies, or 2FA.
- Humans approve the requested scopes in their own browser (via a short RFC 8628 code + URL or
  an ephemeral `127.0.0.1` RFC 7636 PKCE callback).
- Access and refresh tokens are written directly into `KeyringVault` (OS Credential Manager /
  Keychain / SecretService / AEAD vault) and NEVER printed to stdout or returned to agent prompts.
"""

from __future__ import annotations

import base64
import contextlib
import hashlib
import hmac
import http.server
import json
import os
import re
import secrets
import shutil
import subprocess
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import webbrowser
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from .store import KeyringVault
from .transport import validate_hosted_url

OAUTH_KEY_PREFIX = "OAUTH_"
_PROVIDER_RE = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9_-]{0,47}$")


class OAuthError(RuntimeError):
    """Raised when an OAuth 2.0 Device Flow, PKCE, or token refresh operation fails."""


@dataclass(frozen=True)
class OAuthProviderSpec:
    """Endpoint specification for an OAuth 2.0 provider."""

    id: str
    name: str
    default_flow: str  # "device" | "pkce"
    token_url: str
    device_authorization_url: str = ""
    authorization_url: str = ""
    default_scopes: tuple[str, ...] = ()
    notes: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "name": self.name,
            "default_flow": self.default_flow,
            "device_authorization_url": self.device_authorization_url,
            "authorization_url": self.authorization_url,
            "token_url": self.token_url,
            "default_scopes": list(self.default_scopes),
            "notes": self.notes,
        }


OAUTH_PROVIDERS: dict[str, OAuthProviderSpec] = {
    "github": OAuthProviderSpec(
        id="github",
        name="GitHub",
        default_flow="device",
        device_authorization_url="https://github.com/login/device/code",
        authorization_url="https://github.com/login/oauth/authorize",
        token_url="https://github.com/login/oauth/access_token",
        default_scopes=("read:user",),
        notes="RFC 8628 Device Flow (requires a GitHub OAuth App or GitHub App client_id).",
    ),
    "microsoft": OAuthProviderSpec(
        id="microsoft",
        name="Microsoft Entra / Graph",
        default_flow="device",
        device_authorization_url="https://login.microsoftonline.com/common/oauth2/v2.0/devicecode",
        authorization_url="https://login.microsoftonline.com/common/oauth2/v2.0/authorize",
        token_url="https://login.microsoftonline.com/common/oauth2/v2.0/token",
        default_scopes=("openid", "profile", "offline_access"),
        notes="RFC 8628 Device Flow for Microsoft 365 / Outlook / Graph APIs.",
    ),
    "google": OAuthProviderSpec(
        id="google",
        name="Google / GCP / Workspace",
        default_flow="pkce",
        device_authorization_url="https://oauth2.googleapis.com/device/code",
        authorization_url="https://accounts.google.com/o/oauth2/v2/auth",
        token_url="https://oauth2.googleapis.com/token",
        default_scopes=("openid", "email"),
        notes="RFC 7636 Loopback PKCE (recommended for Google Desktop OAuth clients).",
    ),
    "cloudflare": OAuthProviderSpec(
        id="cloudflare",
        name="Cloudflare",
        default_flow="pkce",
        authorization_url="https://dash.cloudflare.com/oauth2/auth",
        token_url="https://dash.cloudflare.com/oauth2/token",
        default_scopes=(),
        notes="RFC 7636 Loopback PKCE for Cloudflare Workers / Pages / DNS.",
    ),
    "linear": OAuthProviderSpec(
        id="linear",
        name="Linear",
        default_flow="pkce",
        authorization_url="https://linear.app/oauth/authorize",
        token_url="https://api.linear.app/oauth/token",
        default_scopes=("read",),
        notes="RFC 7636 Loopback PKCE for Linear issue tracking.",
    ),
}


@dataclass(frozen=True)
class DeviceAuthorization:
    """RFC 8628 §3.2 device authorization response handed to the user."""

    provider: str
    device_code: str
    user_code: str
    verification_uri: str
    verification_uri_complete: str = ""
    expires_in: int = 900
    interval: int = 5
    copied_to_clipboard: bool = False

    def public_dict(self) -> dict[str, Any]:
        """Return safe user-facing instructions (omits private `device_code`)."""
        return {
            "provider": self.provider,
            "user_code": self.user_code,
            "verification_uri": self.verification_uri,
            "verification_uri_complete": self.verification_uri_complete,
            "expires_in": self.expires_in,
            "interval": self.interval,
            "copied_to_clipboard": self.copied_to_clipboard,
        }


@dataclass(frozen=True)
class OAuthTokenStatus:
    """Redacted metadata about an OAuth connection stored in `KeyringVault` (never holds raw tokens)."""

    ok: bool
    provider: str
    key_name: str
    present: bool
    flow: str = ""
    token_type: str = "Bearer"
    scopes: tuple[str, ...] = ()
    client_id: str = ""
    token_url: str = ""
    has_refresh_token: bool = False
    obtained_at: str = ""
    expires_at: str = ""
    expired: bool = False
    storage_backend: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "provider": self.provider,
            "key_name": self.key_name,
            "present": self.present,
            "flow": self.flow,
            "token_type": self.token_type,
            "scopes": list(self.scopes),
            "client_id": self.client_id,
            "token_url": self.token_url,
            "has_refresh_token": self.has_refresh_token,
            "obtained_at": self.obtained_at,
            "expires_at": self.expires_at,
            "expired": self.expired,
            "storage_backend": self.storage_backend,
        }


def make_oauth_key_name(provider: str) -> str:
    """Normalize a provider ID to its canonical vault key (`OAUTH_<PROVIDER>`)."""
    raw = (provider or "").strip()
    if not _PROVIDER_RE.match(raw):
        raise ValueError(
            f"Invalid OAuth provider ID {provider!r}; use 1..48 chars of [A-Za-z0-9_-]."
        )
    return f"{OAUTH_KEY_PREFIX}{raw.upper().replace('-', '_')}"


def resolve_oauth_provider(
    provider: str,
    *,
    device_url: str = "",
    auth_url: str = "",
    token_url: str = "",
) -> OAuthProviderSpec:
    """Resolve a built-in provider preset or construct a custom provider spec."""
    pid = (provider or "").strip().lower()
    base = OAUTH_PROVIDERS.get(pid)
    if base is not None:
        return OAuthProviderSpec(
            id=base.id,
            name=base.name,
            default_flow=base.default_flow,
            device_authorization_url=device_url or base.device_authorization_url,
            authorization_url=auth_url or base.authorization_url,
            token_url=token_url or base.token_url,
            default_scopes=base.default_scopes,
            notes=base.notes,
        )
    if not token_url:
        known = ", ".join(sorted(OAUTH_PROVIDERS))
        raise OAuthError(
            f"Unknown OAuth provider {provider!r}. Known presets: {known}. "
            "For custom providers, pass --token-url and --device-url or --auth-url."
        )
    default_flow = "device" if device_url else "pkce"
    return OAuthProviderSpec(
        id=pid,
        name=provider,
        default_flow=default_flow,
        device_authorization_url=device_url,
        authorization_url=auth_url,
        token_url=token_url,
    )


def _validate_oauth_endpoint(url: str, label: str, *, allow_localhost: bool = False) -> str:
    cleaned = (url or "").strip()
    if not cleaned:
        raise OAuthError(f"Missing required OAuth endpoint: {label}.")
    validate_hosted_url(cleaned, allow_insecure_local=allow_localhost)
    return cleaned


def _http_post_form(
    url: str,
    form_data: dict[str, str],
    *,
    timeout_s: float = 20.0,
    allow_localhost: bool = False,
) -> tuple[int, dict[str, Any]]:
    """POST `application/x-www-form-urlencoded` and parse JSON or query-encoded response."""
    _validate_oauth_endpoint(url, "OAuth endpoint", allow_localhost=allow_localhost)
    encoded = urllib.parse.urlencode(form_data).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=encoded,
        headers={
            "Content-Type": "application/x-www-form-urlencoded",
            "Accept": "application/json",
            "User-Agent": "tanukura-key-keep-oauth/0.1",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout_s) as resp:
            status = int(getattr(resp, "status", 200))
            body = resp.read().decode("utf-8", errors="replace")
    except urllib.error.HTTPError as exc:
        status = int(exc.code)
        body = exc.read().decode("utf-8", errors="replace")
    except urllib.error.URLError as exc:
        raise OAuthError(f"OAuth HTTP request to {url} failed: {exc.reason}") from exc

    body_s = body.strip()
    if not body_s:
        return status, {}
    try:
        parsed = json.loads(body_s)
        if isinstance(parsed, dict):
            return status, parsed
    except ValueError:
        pass
    # GitHub and some legacy OAuth endpoints may return form-urlencoded bodies
    qs = urllib.parse.parse_qs(body_s, keep_blank_values=False)
    if qs:
        return status, {k: v[0] if len(v) == 1 else v for k, v in qs.items()}
    return status, {"raw": body_s[:240]}


def copy_code_to_clipboard(code: str) -> bool:
    """Best-effort OS clipboard copy for one-time RFC 8628 user codes (never fails login)."""
    if not code:
        return False
    cmd: list[str] | None = None
    if os.name == "nt":
        cmd = ["clip"]
    elif shutil.which("termux-clipboard-set"):
        cmd = ["termux-clipboard-set"]
    elif shutil.which("pbcopy"):
        cmd = ["pbcopy"]
    elif shutil.which("wl-copy"):
        cmd = ["wl-copy"]
    elif shutil.which("xclip"):
        cmd = ["xclip", "-selection", "clipboard"]
    if cmd is None:
        return False
    try:
        proc = subprocess.run(
            cmd,
            input=code.encode("utf-8"),
            capture_output=True,
            timeout=3,
            check=False,
        )
        return proc.returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def generate_pkce_pair() -> tuple[str, str]:
    """Generate RFC 7636 `(code_verifier, S256 code_challenge)` pair."""
    verifier = secrets.token_urlsafe(48)
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    challenge = base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")
    return verifier, challenge


def _build_token_record(
    *,
    provider: str,
    flow: str,
    client_id: str,
    token_url: str,
    payload: dict[str, Any],
    fallback_scopes: Sequence[str] = (),
    existing_refresh_token: str = "",
) -> dict[str, Any]:
    access_token = str(payload.get("access_token") or "").strip()
    if not access_token:
        err = payload.get("error_description") or payload.get("error") or "Missing access_token in response"
        raise OAuthError(f"OAuth token exchange failed: {err}")

    now_ts = time.time()
    expires_in_raw = payload.get("expires_in")
    expires_at_ts: float | None = None
    if expires_in_raw is not None:
        with contextlib.suppress(TypeError, ValueError):
            secs = float(expires_in_raw)
            if secs > 0:
                expires_at_ts = now_ts + secs

    scope_raw = str(payload.get("scope") or "").strip()
    scopes = [s for s in re.split(r"[\s,]+", scope_raw) if s] if scope_raw else list(fallback_scopes)

    refresh_token = str(payload.get("refresh_token") or existing_refresh_token or "").strip()
    return {
        "schema": "key_keep.oauth_token/v1",
        "provider": provider.lower(),
        "flow": flow,
        "client_id": client_id,
        "token_url": token_url,
        "token_type": str(payload.get("token_type") or "Bearer"),
        "access_token": access_token,
        "refresh_token": refresh_token,
        "scopes": scopes,
        "obtained_at": datetime.fromtimestamp(now_ts, tz=UTC).isoformat(),
        "expires_at": datetime.fromtimestamp(expires_at_ts, tz=UTC).isoformat() if expires_at_ts else "",
        "expires_at_epoch": expires_at_ts or 0.0,
    }


def _record_to_status(
    provider: str,
    key_name: str,
    record: dict[str, Any] | None,
    *,
    storage_backend: str = "",
) -> OAuthTokenStatus:
    if not record:
        return OAuthTokenStatus(
            ok=True,
            provider=provider.lower(),
            key_name=key_name,
            present=False,
        )
    exp_epoch = float(record.get("expires_at_epoch") or 0.0)
    expired = bool(exp_epoch > 0.0 and time.time() >= exp_epoch)
    return OAuthTokenStatus(
        ok=True,
        provider=str(record.get("provider") or provider.lower()),
        key_name=key_name,
        present=True,
        flow=str(record.get("flow") or ""),
        token_type=str(record.get("token_type") or "Bearer"),
        scopes=tuple(str(s) for s in (record.get("scopes") or ())),
        client_id=str(record.get("client_id") or ""),
        token_url=str(record.get("token_url") or ""),
        has_refresh_token=bool(record.get("refresh_token")),
        obtained_at=str(record.get("obtained_at") or ""),
        expires_at=str(record.get("expires_at") or ""),
        expired=expired,
        storage_backend=storage_backend,
    )


def _store_oauth_record(
    store: KeyringVault,
    provider: str,
    record: dict[str, Any],
    *,
    share_globally: bool = False,
) -> OAuthTokenStatus:
    key_name = make_oauth_key_name(provider)
    res = store.set(key_name, json.dumps(record, separators=(",", ":")), share_globally=share_globally)
    backend_label = ",".join(res.backends) if getattr(res, "backends", None) else ""
    return _record_to_status(provider, key_name, record, storage_backend=backend_label)


def _load_oauth_record(store: KeyringVault, provider: str) -> tuple[str, dict[str, Any] | None, str]:
    key_name = make_oauth_key_name(provider)
    lookup = store.lookup(key_name)
    if not lookup.found or not lookup.value:
        return key_name, None, ""
    try:
        parsed = json.loads(lookup.value)
    except ValueError:
        return key_name, None, lookup.source
    return key_name, (parsed if isinstance(parsed, dict) else None), lookup.source


def start_device_flow(
    provider: str,
    client_id: str,
    *,
    scopes: Sequence[str] = (),
    device_url: str = "",
    token_url: str = "",
    copy_clipboard: bool = True,
    allow_localhost: bool = False,
    timeout_s: float = 20.0,
) -> DeviceAuthorization:
    """RFC 8628 §3.1–3.2: request a one-time user code and verification URL."""
    spec = resolve_oauth_provider(provider, device_url=device_url, token_url=token_url)
    dev_ep = _validate_oauth_endpoint(
        spec.device_authorization_url,
        f"device_authorization_url for {spec.id}",
        allow_localhost=allow_localhost,
    )
    eff_scopes = list(scopes) if scopes else list(spec.default_scopes)
    form: dict[str, str] = {"client_id": client_id}
    if eff_scopes:
        form["scope"] = " ".join(eff_scopes)

    status, payload = _http_post_form(dev_ep, form, timeout_s=timeout_s, allow_localhost=allow_localhost)
    if status >= 400 or "error" in payload:
        msg = payload.get("error_description") or payload.get("error") or f"HTTP {status}"
        raise OAuthError(f"Device authorization failed for {spec.id}: {msg}")

    device_code = str(payload.get("device_code") or "").strip()
    user_code = str(payload.get("user_code") or "").strip()
    verification_uri = str(payload.get("verification_uri") or payload.get("verification_url") or "").strip()
    verification_uri_complete = str(payload.get("verification_uri_complete") or "").strip()
    if not device_code or not user_code or not verification_uri:
        raise OAuthError(f"Incomplete RFC 8628 response from {dev_ep}: missing device_code/user_code/verification_uri.")

    copied = copy_code_to_clipboard(user_code) if copy_clipboard else False
    return DeviceAuthorization(
        provider=spec.id,
        device_code=device_code,
        user_code=user_code,
        verification_uri=verification_uri,
        verification_uri_complete=verification_uri_complete,
        expires_in=int(payload.get("expires_in") or 900),
        interval=max(1, int(payload.get("interval") or 5)),
        copied_to_clipboard=copied,
    )


def poll_device_token(
    auth: DeviceAuthorization,
    client_id: str,
    *,
    store: KeyringVault,
    token_url: str = "",
    scopes: Sequence[str] = (),
    share_globally: bool = False,
    allow_localhost: bool = False,
    timeout_s: float | None = None,
    sleep_fn: Callable[[float], None] = time.sleep,
) -> OAuthTokenStatus:
    """RFC 8628 §3.4–3.5: poll token endpoint until approved and persist directly to `KeyringVault`."""
    spec = resolve_oauth_provider(auth.provider, token_url=token_url)
    tok_ep = _validate_oauth_endpoint(spec.token_url, f"token_url for {spec.id}", allow_localhost=allow_localhost)

    deadline = time.monotonic() + float(timeout_s if timeout_s is not None else auth.expires_in)
    interval = max(1, int(auth.interval))

    while time.monotonic() < deadline:
        status, payload = _http_post_form(
            tok_ep,
            {
                "grant_type": "urn:ietf:params:oauth:grant-type:device_code",
                "device_code": auth.device_code,
                "client_id": client_id,
            },
            allow_localhost=allow_localhost,
        )
        if status < 400 and payload.get("access_token"):
            rec = _build_token_record(
                provider=spec.id,
                flow="device",
                client_id=client_id,
                token_url=tok_ep,
                payload=payload,
                fallback_scopes=scopes or spec.default_scopes,
            )
            return _store_oauth_record(store, spec.id, rec, share_globally=share_globally)

        err = str(payload.get("error") or "").strip().lower()
        if err == "authorization_pending":
            sleep_fn(float(interval))
            continue
        if err == "slow_down":
            interval += 5
            sleep_fn(float(interval))
            continue
        if err == "access_denied":
            raise OAuthError(f"User denied OAuth authorization for {spec.id}.")
        if err == "expired_token":
            raise OAuthError(f"Device code expired for {spec.id}; re-run login.")
        desc = payload.get("error_description") or err or f"HTTP {status}"
        raise OAuthError(f"OAuth token poll failed for {spec.id}: {desc}")

    raise OAuthError(f"Timed out waiting for user approval of device code for {spec.id}.")


def login_device_flow(
    provider: str,
    client_id: str,
    *,
    store: KeyringVault,
    scopes: Sequence[str] = (),
    device_url: str = "",
    token_url: str = "",
    open_browser: bool = True,
    copy_clipboard: bool = True,
    share_globally: bool = False,
    allow_localhost: bool = False,
    timeout_s: float | None = None,
    on_user_code: Callable[[DeviceAuthorization], None] | None = None,
    sleep_fn: Callable[[float], None] = time.sleep,
) -> OAuthTokenStatus:
    """Complete RFC 8628 Device Flow end-to-end and store tokens directly in `KeyringVault`."""
    auth = start_device_flow(
        provider,
        client_id,
        scopes=scopes,
        device_url=device_url,
        token_url=token_url,
        copy_clipboard=copy_clipboard,
        allow_localhost=allow_localhost,
    )
    if on_user_code is not None:
        on_user_code(auth)
    if open_browser:
        with contextlib.suppress(Exception):
            webbrowser.open(auth.verification_uri_complete or auth.verification_uri)
    return poll_device_token(
        auth,
        client_id,
        store=store,
        token_url=token_url,
        scopes=scopes,
        share_globally=share_globally,
        allow_localhost=allow_localhost,
        timeout_s=timeout_s,
        sleep_fn=sleep_fn,
    )


def login_pkce_flow(
    provider: str,
    client_id: str,
    *,
    store: KeyringVault,
    scopes: Sequence[str] = (),
    auth_url: str = "",
    token_url: str = "",
    client_secret: str = "",
    open_browser: bool = True,
    share_globally: bool = False,
    allow_localhost: bool = False,
    timeout_s: float = 180.0,
    on_authorize_url: Callable[[str], None] | None = None,
) -> OAuthTokenStatus:
    """Complete RFC 7636 Loopback PKCE flow on an ephemeral `127.0.0.1` callback port."""
    spec = resolve_oauth_provider(provider, auth_url=auth_url, token_url=token_url)
    auth_ep = _validate_oauth_endpoint(
        spec.authorization_url, f"authorization_url for {spec.id}", allow_localhost=allow_localhost
    )
    tok_ep = _validate_oauth_endpoint(spec.token_url, f"token_url for {spec.id}", allow_localhost=allow_localhost)
    eff_scopes = list(scopes) if scopes else list(spec.default_scopes)

    verifier, challenge = generate_pkce_pair()
    expected_state = secrets.token_urlsafe(24)
    captured: dict[str, str] = {}
    done_evt = threading.Event()

    class _CallbackHandler(http.server.BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: object) -> None:
            del format, args

        def do_GET(self) -> None:
            parsed = urllib.parse.urlparse(self.path)
            if parsed.path != "/callback":
                self.send_response(404)
                self.end_headers()
                return
            qs = urllib.parse.parse_qs(parsed.query)
            captured["code"] = (qs.get("code") or [""])[0]
            captured["state"] = (qs.get("state") or [""])[0]
            captured["error"] = (qs.get("error") or [""])[0]
            body = (
                b"<!doctype html><html><body style='font-family:system-ui;padding:2rem'>"
                b"<h2>Tanukura key-keep authorization complete</h2>"
                b"<p>You can close this tab and return to your terminal.</p></body></html>"
            )
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            done_evt.set()

    server = http.server.HTTPServer(("127.0.0.1", 0), _CallbackHandler)
    port = int(server.server_address[1])
    redirect_uri = f"http://127.0.0.1:{port}/callback"

    params = {
        "response_type": "code",
        "client_id": client_id,
        "redirect_uri": redirect_uri,
        "state": expected_state,
        "code_challenge": challenge,
        "code_challenge_method": "S256",
    }
    if eff_scopes:
        params["scope"] = " ".join(eff_scopes)
    authorize_full_url = f"{auth_ep}?{urllib.parse.urlencode(params)}"

    srv_thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.1}, daemon=True)
    srv_thread.start()
    try:
        if on_authorize_url is not None:
            on_authorize_url(authorize_full_url)
        if open_browser:
            with contextlib.suppress(Exception):
                webbrowser.open(authorize_full_url)
        if not done_evt.wait(timeout=timeout_s):
            raise OAuthError(f"Timed out waiting for PKCE loopback callback for {spec.id}.")
    finally:
        server.shutdown()
        server.server_close()
        srv_thread.join(timeout=3.0)

    if captured.get("error"):
        raise OAuthError(f"OAuth authorization rejected for {spec.id}: {captured['error']}")
    got_state = captured.get("state", "")
    if not got_state or not hmac.compare_digest(got_state, expected_state):
        raise OAuthError("OAuth CSRF state mismatch on PKCE callback.")
    code = captured.get("code", "")
    if not code:
        raise OAuthError("Missing authorization code on PKCE callback.")

    form = {
        "grant_type": "authorization_code",
        "code": code,
        "client_id": client_id,
        "redirect_uri": redirect_uri,
        "code_verifier": verifier,
    }
    if client_secret:
        form["client_secret"] = client_secret
    status, payload = _http_post_form(tok_ep, form, allow_localhost=allow_localhost)
    if status >= 400 or "error" in payload:
        msg = payload.get("error_description") or payload.get("error") or f"HTTP {status}"
        raise OAuthError(f"PKCE token exchange failed for {spec.id}: {msg}")

    rec = _build_token_record(
        provider=spec.id,
        flow="pkce",
        client_id=client_id,
        token_url=tok_ep,
        payload=payload,
        fallback_scopes=eff_scopes,
    )
    return _store_oauth_record(store, spec.id, rec, share_globally=share_globally)


def oauth_status(provider: str, *, store: KeyringVault) -> OAuthTokenStatus:
    """Return redacted OAuth token metadata (never exposes plaintext access/refresh tokens)."""
    key_name, rec, source = _load_oauth_record(store, provider)
    return _record_to_status(provider, key_name, rec, storage_backend=source)


def list_oauth_connections(*, store: KeyringVault) -> list[dict[str, Any]]:
    """List redacted metadata for all `OAUTH_*` tokens currently stored in `KeyringVault`."""
    results: list[dict[str, Any]] = []
    for k in sorted(store.list_keys()):
        if not k.startswith(OAUTH_KEY_PREFIX):
            continue
        prov = k[len(OAUTH_KEY_PREFIX) :].lower().replace("_", "-")
        results.append(oauth_status(prov, store=store).to_dict())
    return results


def refresh_oauth_token(
    provider: str,
    *,
    store: KeyringVault,
    client_id: str = "",
    client_secret: str = "",
    token_url: str = "",
    share_globally: bool = False,
    allow_localhost: bool = False,
) -> OAuthTokenStatus:
    """Exchange a stored `refresh_token` for a fresh access token and update `KeyringVault`."""
    _, rec, _ = _load_oauth_record(store, provider)
    if not rec:
        raise OAuthError(f"No stored OAuth credential found for provider {provider!r}.")
    rt = str(rec.get("refresh_token") or "").strip()
    if not rt:
        raise OAuthError(f"Stored OAuth credential for {provider!r} has no refresh_token; re-run login.")

    eff_client_id = client_id or str(rec.get("client_id") or "")
    eff_tok_url = token_url or str(rec.get("token_url") or "")
    if not eff_tok_url:
        eff_tok_url = resolve_oauth_provider(provider).token_url
    _validate_oauth_endpoint(eff_tok_url, f"token_url for {provider}", allow_localhost=allow_localhost)

    form = {
        "grant_type": "refresh_token",
        "refresh_token": rt,
        "client_id": eff_client_id,
    }
    if client_secret:
        form["client_secret"] = client_secret
    status, payload = _http_post_form(eff_tok_url, form, allow_localhost=allow_localhost)
    if status >= 400 or "error" in payload:
        msg = payload.get("error_description") or payload.get("error") or f"HTTP {status}"
        raise OAuthError(f"OAuth token refresh failed for {provider!r}: {msg}")

    updated = _build_token_record(
        provider=str(rec.get("provider") or provider),
        flow=str(rec.get("flow") or "refresh"),
        client_id=eff_client_id,
        token_url=eff_tok_url,
        payload=payload,
        fallback_scopes=rec.get("scopes") or (),
        existing_refresh_token=rt,
    )
    return _store_oauth_record(store, provider, updated, share_globally=share_globally)


def get_valid_oauth_token(
    provider: str,
    *,
    store: KeyringVault,
    auto_refresh: bool = True,
    min_ttl_s: float = 60.0,
    allow_localhost: bool = False,
) -> str:
    """In-process API for trusted tools: return a live access token from vault (auto-refreshing if needed)."""
    _, rec, _ = _load_oauth_record(store, provider)
    if not rec or not rec.get("access_token"):
        raise OAuthError(f"No OAuth token stored for {provider!r}. Run `key-keep oauth login {provider}`.")
    exp_epoch = float(rec.get("expires_at_epoch") or 0.0)
    needs_refresh = bool(exp_epoch > 0.0 and (time.time() + min_ttl_s) >= exp_epoch)
    if needs_refresh and auto_refresh and rec.get("refresh_token"):
        refresh_oauth_token(provider, store=store, allow_localhost=allow_localhost)
        _, rec, _ = _load_oauth_record(store, provider)
        if not rec or not rec.get("access_token"):
            raise OAuthError(f"Refreshed OAuth token missing for {provider!r}.")
    return str(rec["access_token"])


def delete_oauth_token(provider: str, *, store: KeyringVault) -> bool:
    """Delete a stored OAuth token bundle from `KeyringVault`."""
    key_name = make_oauth_key_name(provider)
    return store.delete(key_name)


__all__ = [
    "OAUTH_KEY_PREFIX",
    "OAUTH_PROVIDERS",
    "DeviceAuthorization",
    "OAuthError",
    "OAuthProviderSpec",
    "OAuthTokenStatus",
    "copy_code_to_clipboard",
    "delete_oauth_token",
    "generate_pkce_pair",
    "get_valid_oauth_token",
    "list_oauth_connections",
    "login_device_flow",
    "login_pkce_flow",
    "make_oauth_key_name",
    "oauth_status",
    "poll_device_token",
    "refresh_oauth_token",
    "resolve_oauth_provider",
    "start_device_flow",
]
