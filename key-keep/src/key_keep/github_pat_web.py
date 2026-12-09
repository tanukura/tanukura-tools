"""Ephemeral 127.0.0.1 browser UI for enrolling org-scoped GitHub PATs into key-keep.

Security invariants:
- Binds strictly to ``127.0.0.1`` on an OS-assigned ephemeral port.
- Guards both ``GET`` and ``POST`` with a 256-bit single-session capability token + CSRF header.
- Sends ``Cache-Control: no-store`` and never logs, prints, or echoes raw token values.
- Automatically shuts down once all target orgs are enrolled (or when user clicks Finish).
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
from typing import Any

from .github_pat import (
    DEFAULT_MANAGED_ORGS,
    build_fine_grained_pat_url,
    enroll_github_org_pat,
    github_org_pat_status,
    normalize_github_org,
)
from .metadata import CredentialPolicyStore
from .store import SecretStore


def _open_url_visible_windows(url: str) -> None:
    """Open URL in user's interactive desktop browser even from a CREATE_NO_WINDOW parent."""
    if sys.platform == "win32":
        try:
            subprocess.Popen(["explorer.exe", url])
            return
        except OSError:
            pass
    webbrowser.open(url)


def _render_enrollment_html(session_token: str, cards: list[dict[str, Any]]) -> bytes:
    cards_json = json.dumps(cards)
    safe_tok = html.escape(session_token, quote=True)
    page = f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Tanukura Key-Keep · GitHub Fine-Grained PAT Vault</title>
<style>
  :root {{
    --bg: #0b0d12; --panel: #131722; --border: #252c3f; --text: #eef1f8;
    --muted: #939db8; --accent: #ff6b4a; --accent2: #d9387e; --ok: #2ecc71; --err: #ff5c5c;
  }}
  * {{ box-sizing: border-box; font-family: system-ui, -apple-system, Segoe UI, Roboto, sans-serif; }}
  body {{ margin: 0; background: var(--bg); color: var(--text); padding: 32px 18px; }}
  .wrap {{ max-width: 780px; margin: 0 auto; }}
  h1 {{ font-size: 1.45rem; margin: 0 0 6px; }}
  .sub {{ color: var(--muted); font-size: 0.93rem; line-height: 1.45; margin-bottom: 22px; }}
  .badge {{ display: inline-block; padding: 2px 9px; border-radius: 999px; font-size: 0.75rem;
            background: rgba(255,107,74,0.14); color: #ff8f73; border: 1px solid rgba(255,107,74,0.35); }}
  .card {{ background: var(--panel); border: 1px solid var(--border); border-radius: 12px;
           padding: 18px 20px; margin-bottom: 14px; }}
  .card.done {{ border-color: rgba(46,204,113,0.55); }}
  .row-top {{ display: flex; justify-content: space-between; align-items: center; gap: 12px; flex-wrap: wrap; }}
  .org-title {{ font-size: 1.1rem; font-weight: 700; }}
  .vkey {{ font-family: ui-monospace, Consolas, monospace; font-size: 0.8rem; color: var(--muted); }}
  .steps {{ font-size: 0.86rem; color: var(--muted); margin: 10px 0 12px; line-height: 1.45; }}
  .steps strong {{ color: var(--text); }}
  .controls {{ display: flex; gap: 10px; flex-wrap: wrap; align-items: center; }}
  a.btn-link, button {{
    border-radius: 8px; padding: 9px 14px; font-size: 0.88rem; font-weight: 600;
    cursor: pointer; text-decoration: none; border: 1px solid var(--border);
  }}
  a.btn-link {{ background: #1b2234; color: #fff; }}
  a.btn-link:hover {{ border-color: var(--accent); }}
  button.primary {{ background: linear-gradient(135deg, var(--accent), var(--accent2));
                    color: #fff; border: none; }}
  button.primary:disabled {{ opacity: 0.5; cursor: wait; }}
  input[type="password"] {{
    flex: 1; min-width: 240px; background: #0d1018; border: 1px solid var(--border);
    color: var(--text); border-radius: 8px; padding: 9px 12px; font-family: ui-monospace, Consolas, monospace;
  }}
  .status {{ margin-top: 10px; font-size: 0.85rem; }}
  .status.ok {{ color: var(--ok); }}
  .status.err {{ color: var(--err); }}
  .footer {{ margin-top: 20px; display: flex; justify-content: space-between; align-items: center; }}
</style>
</head>
<body>
<div class="wrap">
  <span class="badge">127.0.0.1 Loopback Vault · Zero Chat Exposure</span>
  <h1 style="margin-top:10px;">Tanukura Key-Keep · Per-Org No-Delete GitHub PATs</h1>
  <div class="sub">
    Tokens are verified live against GitHub (confirming <strong>Administration: No access</strong> so repo deletes require web login)
    and written directly to <strong>Windows Credential Manager + ChaCha20-Poly1305</strong>.
  </div>
  <div id="cards"></div>
  <div class="footer">
    <span id="summary" class="vkey"></span>
    <button id="finishBtn" onclick="finishServer()">Finish &amp; Close Local Server</button>
  </div>
</div>
<script>
const TOKEN = "{safe_tok}";
const CARDS = {cards_json};

function render() {{
  const root = document.getElementById("cards");
  root.innerHTML = "";
  let doneCount = 0;
  for (const c of CARDS) {{
    if (c.present) doneCount++;
    const div = document.createElement("div");
    div.className = "card" + (c.present ? " done" : "");
    div.innerHTML = `
      <div class="row-top">
        <div>
          <span class="org-title">${{c.org}}</span>
          <span class="vkey" style="margin-left:10px;">${{c.vault_key}}</span>
        </div>
        <a class="btn-link" href="${{c.create_url}}" target="_blank" rel="noopener noreferrer">
          1. Open Pre-Filled GitHub Page &nearr;
        </a>
      </div>
      <div class="steps">
        On GitHub: under <strong>Repository access</strong> choose <strong>All repositories</strong>, click <strong>Generate token</strong>, then paste below:
      </div>
      <div class="controls">
        <input type="password" id="inp-${{c.org}}" autocomplete="off" spellcheck="false"
               placeholder="${{c.present ? 'Already vaulted (paste new github_pat_... to replace)' : 'Paste github_pat_... here'}}">
        <button class="primary" id="btn-${{c.org}}" onclick="enroll('${{c.org}}')">
          2. Verify &amp; Vault
        </button>
      </div>
      <div class="status ${{c.statusClass || (c.present ? 'ok' : '')}}" id="st-${{c.org}}">
        ${{c.statusText || (c.present ? '&check; Stored in key-keep OS vault' : '')}}
      </div>
    `;
    root.appendChild(div);
  }}
  document.getElementById("summary").textContent = `${{doneCount}} / ${{CARDS.length}} org tokens vaulted`;
}}

async function enroll(org) {{
  const inp = document.getElementById(`inp-${{org}}`);
  const btn = document.getElementById(`btn-${{org}}`);
  const st = document.getElementById(`st-${{org}}`);
  const pat = inp.value.trim();
  if (!pat) {{
    st.className = "status err";
    st.textContent = "Please paste a github_pat_... token first.";
    return;
  }}
  btn.disabled = true;
  st.className = "status";
  st.textContent = "Verifying against api.github.com (checking org access & no-delete policy)...";
  try {{
    const resp = await fetch(`/api/enroll`, {{
      method: "POST",
      headers: {{ "Content-Type": "application/json", "X-Key-Keep-Token": TOKEN }},
      body: JSON.stringify({{ org, token: pat }})
    }});
    const data = await resp.json();
    const card = CARDS.find(x => x.org === org);
    if (data.ok) {{
      inp.value = "";
      card.present = true;
      card.statusClass = "ok";
      card.statusText = `✓ Stored ${{data.vault_key}} (${{data.backends.join(", ")}}) · No-Delete Verified`;
      render();
      if (data.all_enrolled) {{
        document.getElementById("summary").textContent = "All 3 org tokens vaulted! Local enrollment server closed.";
      }}
    }} else {{
      card.statusClass = "err";
      card.statusText = `✗ ${{data.error || 'Verification failed'}}`;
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
  await fetch(`/api/finish`, {{ method: "POST", headers: {{ "X-Key-Keep-Token": TOKEN }} }});
  document.getElementById("summary").textContent = "Local enrollment server stopped. You can close this tab.";
}}

render();
</script>
</body>
</html>"""
    return page.encode("utf-8")


def run_local_pat_enrollment_server(
    *,
    orgs: tuple[str, ...] | list[str] = DEFAULT_MANAGED_ORGS,
    store: SecretStore,
    policy_store: CredentialPolicyStore | None = None,
    expires_in_days: int = 90,
    open_browser: bool = True,
    timeout_s: float = 900.0,
) -> dict[str, Any]:
    """Start an ephemeral 127.0.0.1 enrollment web UI and block until all orgs are enrolled or closed."""
    clean_orgs = [normalize_github_org(o) for o in orgs]
    session_token = secrets.token_urlsafe(32)
    done_event = threading.Event()
    enrolled_orgs: set[str] = {
        row["org"]
        for row in github_org_pat_status(clean_orgs, store=store, policy_store=policy_store)
        if row["present"]
    }

    def _build_cards() -> list[dict[str, Any]]:
        statuses = {
            r["org"]: r["present"]
            for r in github_org_pat_status(clean_orgs, store=store, policy_store=policy_store)
        }
        return [
            {
                "org": o,
                "vault_key": f"GITHUB_PAT_{o.upper().replace('-', '_')}",
                "present": bool(statuses.get(o)),
                "create_url": build_fine_grained_pat_url(o, expires_in=expires_in_days),
            }
            for o in clean_orgs
        ]

    class _Handler(http.server.BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:
            return  # Suppress HTTP access logs completely

        def _send_json(self, code: int, payload: dict[str, Any]) -> None:
            raw = json.dumps(payload).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def do_GET(self) -> None:
            if self.path != f"/enroll/{session_token}":
                self._send_json(403, {"ok": False, "error": "Forbidden"})
                return
            body = _render_enrollment_html(session_token, _build_cards())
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
            if self.path == "/api/enroll":
                length = int(self.headers.get("Content-Length", "0"))
                raw_body = self.rfile.read(min(length, 16384)).decode("utf-8", errors="replace")
                data = json.loads(raw_body)
                target_org = normalize_github_org(str(data.get("org", "")))
                pat = str(data.get("token", "")).strip()
                res = enroll_github_org_pat(
                    target_org,
                    pat,
                    store=store,
                    policy_store=policy_store,
                    expires_in_days=expires_in_days,
                )
                if res.get("ok"):
                    enrolled_orgs.add(target_org)
                all_done = all(o in enrolled_orgs for o in clean_orgs)
                res["all_enrolled"] = all_done
                self._send_json(200, res)
                if all_done:
                    done_event.set()
                return
            self._send_json(404, {"ok": False, "error": "Not found"})

    httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    port = httpd.server_address[1]
    url = f"http://127.0.0.1:{port}/enroll/{session_token}"

    srv_thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    srv_thread.start()

    print(f"KEY_KEEP_ENROLL_URL={url}", flush=True)
    if open_browser:
        _open_url_visible_windows(url)

    done_event.wait(timeout=timeout_s)
    httpd.shutdown()
    httpd.server_close()

    final_status = github_org_pat_status(clean_orgs, store=store, policy_store=policy_store)
    return {
        "ok": all(r["present"] for r in final_status),
        "orgs": final_status,
    }
