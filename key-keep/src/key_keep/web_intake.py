"""Universal 127.0.0.1 browser token/secret intake for headless AI agents & CLIs.

Allows an AI harness or automation runner (whose child console windows are hidden) to pop open
a sleek localhost web card where the user clicks 1-click provider token-creation links and pastes
secrets straight into the OS keystore + ChaCha20-Poly1305 vault—with zero chat, argv, or disk leak.
Once all requested secrets are vaulted, the loopback server automatically closes so the waiting
agent resumes immediately.
"""

from __future__ import annotations

import html
import http.server
import json
import secrets
import subprocess
import sys
import threading
import webbrowser
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from .aead import validate_key_name
from .github_pat import (
    GITHUB_PAT_KEY_PREFIX,
    build_fine_grained_pat_url,
    enroll_github_org_pat,
    normalize_github_org,
)
from .metadata import CredentialPolicyStore
from .store import SecretStore

# Built-in 1-click provider token generation pages for common secret key names.
KNOWN_KEY_CREATE_URLS: dict[str, tuple[str, str]] = {
    "OPENAI_API_KEY": ("OpenAI API Keys", "https://platform.openai.com/api-keys"),
    "ANTHROPIC_API_KEY": ("Anthropic Console Keys", "https://console.anthropic.com/settings/keys"),
    "GEMINI_API_KEY": ("Google AI Studio API Keys", "https://aistudio.google.com/app/apikey"),
    "GOOGLE_API_KEY": ("Google Cloud / AI Studio Keys", "https://aistudio.google.com/app/apikey"),
    "XAI_API_KEY": ("xAI Console API Keys", "https://console.x.ai/"),
    "CF_API_TOKEN": ("Cloudflare User API Tokens", "https://dash.cloudflare.com/profile/api-tokens"),
    "CLOUDFLARE_API_TOKEN": ("Cloudflare User API Tokens", "https://dash.cloudflare.com/profile/api-tokens"),
    "HF_TOKEN": ("Hugging Face Access Tokens", "https://huggingface.co/settings/tokens"),
    "HUGGINGFACE_TOKEN": ("Hugging Face Access Tokens", "https://huggingface.co/settings/tokens"),
    "STRIPE_SECRET_KEY": ("Stripe API Keys", "https://dashboard.stripe.com/apikeys"),
    "LINEAR_API_KEY": ("Linear Personal API Keys", "https://linear.app/settings/api"),
    "MESHY_API_KEY": ("Meshy API Keys", "https://www.meshy.ai/settings/api"),
}


@dataclass(frozen=True)
class WebIntakeItem:
    """Specification for one secret card presented in the loopback intake UI."""

    key: str
    label: str
    create_url: str = ""
    hint: str = ""
    github_org: str = ""
    expires_in_days: int | None = None


def open_url_visible(url: str) -> None:
    """Open URL in the user's visible desktop browser even when spawned from CREATE_NO_WINDOW."""
    if sys.platform == "win32":
        try:
            subprocess.Popen(["explorer.exe", url])
            return
        except OSError:
            pass
    webbrowser.open(url)


def resolve_intake_item(
    key: str,
    *,
    custom_url: str = "",
    expires_in_days: int = 90,
) -> WebIntakeItem:
    """Build a ``WebIntakeItem`` with auto-detected 1-click provider creation URL when known."""
    clean_key = validate_key_name(key)
    if clean_key.startswith(GITHUB_PAT_KEY_PREFIX) and len(clean_key) > len(GITHUB_PAT_KEY_PREFIX):
        raw_slug = clean_key[len(GITHUB_PAT_KEY_PREFIX) :].lower().replace("_", "-")
        try:
            org = normalize_github_org(raw_slug)
            return WebIntakeItem(
                key=clean_key,
                label=f"GitHub Fine-Grained PAT ({org})",
                create_url=custom_url or build_fine_grained_pat_url(org, expires_in=expires_in_days),
                hint="On GitHub: select 'All repositories' under Repository access (Administration stays 'No access' so deletes require web login).",
                github_org=org,
                expires_in_days=expires_in_days,
            )
        except ValueError:
            pass

    provider_meta = KNOWN_KEY_CREATE_URLS.get(clean_key)
    if provider_meta is not None:
        label, url = provider_meta
        return WebIntakeItem(
            key=clean_key,
            label=f"{clean_key} · {label}",
            create_url=custom_url or url,
            hint=f"Generate or copy your {label} secret and paste below.",
            expires_in_days=expires_in_days if expires_in_days > 0 else None,
        )

    return WebIntakeItem(
        key=clean_key,
        label=clean_key,
        create_url=custom_url,
        hint="Paste secret value below to store directly in your encrypted OS vault.",
        expires_in_days=expires_in_days if expires_in_days > 0 else None,
    )


def _render_intake_html(title: str, session_token: str, cards: list[dict[str, Any]]) -> bytes:
    safe_title = html.escape(title)
    safe_tok = html.escape(session_token, quote=True)
    cards_json = json.dumps(cards)
    page = f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{safe_title}</title>
<style>
  :root {{
    --bg:#0b0d12; --panel:#131722; --border:#252c3f; --text:#eef1f8;
    --muted:#939db8; --accent:#ff6b4a; --accent2:#d9387e; --ok:#2ecc71; --err:#ff5c5c;
  }}
  * {{ box-sizing:border-box; font-family:system-ui,-apple-system,Segoe UI,Roboto,sans-serif; }}
  body {{ margin:0; background:var(--bg); color:var(--text); padding:32px 18px; }}
  .wrap {{ max-width:780px; margin:0 auto; }}
  h1 {{ font-size:1.42rem; margin:10px 0 6px; }}
  .sub {{ color:var(--muted); font-size:0.92rem; line-height:1.45; margin-bottom:22px; }}
  .badge {{ display:inline-block; padding:2px 9px; border-radius:999px; font-size:0.75rem;
            background:rgba(255,107,74,0.14); color:#ff8f73; border:1px solid rgba(255,107,74,0.35); }}
  .card {{ background:var(--panel); border:1px solid var(--border); border-radius:12px; padding:18px 20px; margin-bottom:14px; }}
  .card.done {{ border-color:rgba(46,204,113,0.55); }}
  .row-top {{ display:flex; justify-content:space-between; align-items:center; gap:12px; flex-wrap:wrap; }}
  .title {{ font-size:1.05rem; font-weight:700; }}
  .vkey {{ font-family:ui-monospace,Consolas,monospace; font-size:0.8rem; color:var(--muted); }}
  .hint {{ font-size:0.85rem; color:var(--muted); margin:9px 0 12px; line-height:1.45; }}
  .controls {{ display:flex; gap:10px; flex-wrap:wrap; align-items:center; }}
  a.btn-link, button {{
    border-radius:8px; padding:9px 14px; font-size:0.88rem; font-weight:600;
    cursor:pointer; text-decoration:none; border:1px solid var(--border);
  }}
  a.btn-link {{ background:#1b2234; color:#fff; }}
  a.btn-link:hover {{ border-color:var(--accent); }}
  button.primary {{ background:linear-gradient(135deg,var(--accent),var(--accent2)); color:#fff; border:none; }}
  button.primary:disabled {{ opacity:0.5; cursor:wait; }}
  input[type="password"] {{
    flex:1; min-width:240px; background:#0d1018; border:1px solid var(--border);
    color:var(--text); border-radius:8px; padding:9px 12px; font-family:ui-monospace,Consolas,monospace;
  }}
  .status {{ margin-top:10px; font-size:0.85rem; }}
  .status.ok {{ color:var(--ok); }}
  .status.err {{ color:var(--err); }}
  .footer {{ margin-top:20px; display:flex; justify-content:space-between; align-items:center; }}
</style>
</head>
<body>
<div class="wrap">
  <span class="badge">127.0.0.1 Loopback Vault · Zero Chat / Disk Plaintext Exposure</span>
  <h1>{safe_title}</h1>
  <div class="sub">
    Secrets are sent purely over <code>127.0.0.1</code> into <strong>key-keep</strong> (OS Credential Manager + ChaCha20-Poly1305).
    Once all cards are vaulted, this server automatically closes and resumes your waiting workflow.
  </div>
  <div id="cards"></div>
  <div class="footer">
    <span id="summary" class="vkey"></span>
    <button onclick="finishServer()">Finish &amp; Close Local Server</button>
  </div>
</div>
<script>
const TOKEN = "{safe_tok}";
const CARDS = {cards_json};

function render() {{
  const root = document.getElementById("cards");
  root.innerHTML = "";
  let done = 0;
  for (const c of CARDS) {{
    if (c.present) done++;
    const div = document.createElement("div");
    div.className = "card" + (c.present ? " done" : "");
    const linkBtn = c.create_url
      ? `<a class="btn-link" href="${{c.create_url}}" target="_blank" rel="noopener noreferrer">1. Open Token Page &nearr;</a>`
      : "";
    div.innerHTML = `
      <div class="row-top">
        <div>
          <span class="title">${{c.label}}</span>
          <span class="vkey" style="margin-left:8px;">${{c.key}}</span>
        </div>
        ${{linkBtn}}
      </div>
      <div class="hint">${{c.hint || ""}}</div>
      <div class="controls">
        <input type="password" id="inp-${{c.key}}" autocomplete="off" spellcheck="false"
               placeholder="${{c.present ? 'Already vaulted (paste new secret to rotate)' : 'Paste secret value here'}}">
        <button class="primary" id="btn-${{c.key}}" onclick="saveKey('${{c.key}}')">Save to Vault</button>
      </div>
      <div class="status ${{c.statusClass || (c.present ? 'ok' : '')}}" id="st-${{c.key}}">
        ${{c.statusText || (c.present ? '&check; Present in key-keep OS vault' : '')}}
      </div>
    `;
    root.appendChild(div);
  }}
  document.getElementById("summary").textContent = `${{done}} / ${{CARDS.length}} secrets vaulted`;
}}

async function saveKey(key) {{
  const inp = document.getElementById(`inp-${{key}}`);
  const btn = document.getElementById(`btn-${{key}}`);
  const st = document.getElementById(`st-${{key}}`);
  const val = inp.value.trim();
  if (!val) {{ st.className = "status err"; st.textContent = "Please paste a secret value first."; return; }}
  btn.disabled = true;
  st.className = "status";
  st.textContent = "Verifying & encrypting into OS vault...";
  try {{
    const resp = await fetch("/api/save", {{
      method: "POST",
      headers: {{ "Content-Type": "application/json", "X-Key-Keep-Token": TOKEN }},
      body: JSON.stringify({{ key, value: val }})
    }});
    const data = await resp.json();
    const card = CARDS.find(x => x.key === key);
    if (data.ok) {{
      inp.value = "";
      card.present = true;
      card.statusClass = "ok";
      card.statusText = `✓ Stored ${{data.key}} (${{(data.backends || []).join(", ")}})`;
      render();
      if (data.all_present) {{
        document.getElementById("summary").textContent = "All secrets vaulted! Local server closed — resuming workflow.";
      }}
    }} else {{
      card.statusClass = "err";
      card.statusText = `✗ ${{data.error || "Failed to store secret"}}`;
      render();
    }}
  }} catch (e) {{
    st.className = "status err";
    st.textContent = `Error: ${{e}}`;
  }} finally {{
    btn.disabled = false;
  }}
}}

async function finishServer() {{
  await fetch("/api/finish", {{ method: "POST", headers: {{ "X-Key-Keep-Token": TOKEN }} }});
  document.getElementById("summary").textContent = "Local server stopped. You can close this tab.";
}}

render();
</script>
</body>
</html>"""
    return page.encode("utf-8")


def create_web_intake_server(
    items: list[WebIntakeItem],
    *,
    store: SecretStore,
    policy_store: CredentialPolicyStore | None = None,
    share_globally: bool = False,
    verify_github: bool = True,
    title: str = "Tanukura Key-Keep · Secure Browser Secret Intake",
) -> tuple[http.server.ThreadingHTTPServer, str, threading.Event]:
    """Create (without blocking) the ``127.0.0.1`` intake HTTP server for testing or CLI execution."""
    if not items:
        raise ValueError("At least one WebIntakeItem is required")
    item_map = {it.key: it for it in items}
    session_token = secrets.token_urlsafe(32)
    done_event = threading.Event()
    vaulted_in_session: set[str] = {it.key for it in items if store.lookup(it.key).found}

    def _cards_snapshot() -> list[dict[str, Any]]:
        return [
            {
                "key": it.key,
                "label": it.label,
                "create_url": it.create_url,
                "hint": it.hint,
                "present": store.lookup(it.key).found,
            }
            for it in items
        ]

    class _Handler(http.server.BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:
            return

        def _send_json(self, code: int, payload: dict[str, Any]) -> None:
            raw = json.dumps(payload).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def do_GET(self) -> None:
            if self.path != f"/intake/{session_token}":
                self._send_json(403, {"ok": False, "error": "Forbidden"})
                return
            body = _render_intake_html(title, session_token, _cards_snapshot())
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Frame-Options", "DENY")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_POST(self) -> None:
            if self.headers.get("X-Key-Keep-Token") != session_token:
                self._send_json(403, {"ok": False, "error": "Invalid session token"})
                return
            if self.path == "/api/finish":
                self._send_json(200, {"ok": True})
                done_event.set()
                return
            if self.path == "/api/save":
                length = int(self.headers.get("Content-Length", "0"))
                data = json.loads(self.rfile.read(min(length, 32768)).decode("utf-8", errors="replace"))
                target_key = str(data.get("key", "")).strip()
                secret_val = str(data.get("value", "")).strip()
                data.clear()
                spec = item_map.get(target_key)
                if spec is None:
                    self._send_json(400, {"ok": False, "error": f"Unexpected key '{target_key}'"})
                    return

                if spec.github_org:
                    enr = enroll_github_org_pat(
                        spec.github_org,
                        secret_val,
                        store=store,
                        policy_store=policy_store,
                        expires_in_days=spec.expires_in_days or 90,
                        share_globally=share_globally,
                        verify=verify_github,
                    )
                    secret_val = ""
                    if enr.get("ok"):
                        vaulted_in_session.add(spec.key)
                    all_done = all(k in vaulted_in_session for k in item_map)
                    self._send_json(
                        200,
                        {
                            "ok": bool(enr.get("ok")),
                            "key": spec.key,
                            "backends": enr.get("backends", []),
                            "error": enr.get("error"),
                            "all_present": all_done,
                        },
                    )
                    if all_done:
                        done_event.set()
                    return

                res = store.set(spec.key, secret_val, share_globally=share_globally)
                secret_val = ""
                if res.ok and policy_store is not None and spec.expires_in_days:
                    exp = (datetime.now(UTC).date() + timedelta(days=spec.expires_in_days)).isoformat()
                    policy_store.upsert(
                        spec.key,
                        rotation_interval_days=spec.expires_in_days,
                        expires_at=exp,
                        mark_rotated=True,
                    )
                if res.ok:
                    vaulted_in_session.add(spec.key)
                all_done = all(k in vaulted_in_session for k in item_map)
                self._send_json(
                    200,
                    {
                        "ok": res.ok,
                        "key": spec.key,
                        "backends": list(res.backends),
                        "error": res.error,
                        "all_present": all_done,
                    },
                )
                if all_done:
                    done_event.set()
                return
            self._send_json(404, {"ok": False, "error": "Not found"})

    httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    port = httpd.server_address[1]
    url = f"http://127.0.0.1:{port}/intake/{session_token}"
    return httpd, url, done_event


def run_web_secret_intake(
    items: list[WebIntakeItem],
    *,
    store: SecretStore,
    policy_store: CredentialPolicyStore | None = None,
    share_globally: bool = False,
    verify_github: bool = True,
    open_browser: bool = True,
    timeout_s: float = 900.0,
) -> dict[str, Any]:
    """Launch ``127.0.0.1`` secret intake UI and block until all requested keys are vaulted."""
    httpd, url, done_event = create_web_intake_server(
        items,
        store=store,
        policy_store=policy_store,
        share_globally=share_globally,
        verify_github=verify_github,
    )
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    print(f"KEY_KEEP_WEB_URL={url}", flush=True)
    if open_browser:
        open_url_visible(url)

    done_event.wait(timeout=timeout_s)
    httpd.shutdown()
    httpd.server_close()

    statuses = []
    for it in items:
        lk = store.lookup(it.key)
        statuses.append({"key": it.key, "present": lk.found, "source": lk.source})
    return {
        "ok": all(s["present"] for s in statuses),
        "keys": statuses,
    }
