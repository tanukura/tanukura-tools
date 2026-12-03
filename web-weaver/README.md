<div align="center">

<a href="https://github.com/tanukura">
  <img src="docs/assets/tanukura-bento-shield.svg" alt="Tanukura Bento Suite v0.0.1" width="328" />
</a>

<br />

# Web Weaver

**Zero-Leak Web Deployment Pipelines, Cloudflare/Cloud Run Edge Routing &amp; Organization Asset Registry**

<p>
  <a href="https://github.com/tanukura"><img src="https://img.shields.io/badge/Tanukura-Bento_v0.0.1-BA2F1D?style=flat" alt="Tanukura Bento v0.0.1" /></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/License-MIT-0EA5E9?style=flat" alt="License MIT" /></a>
  <a href="docs/ARCHITECTURE.md"><img src="https://img.shields.io/badge/Docs-ARCHITECTURE.md-10B981?style=flat" alt="Architecture Docs" /></a>
  <img src="https://img.shields.io/badge/Secrets-key--keep_Vault-7C3AED?style=flat" alt="key-keep Vault" />
</p>

<p>
  <img src="https://img.shields.io/badge/Python-3.11+-3776AB?style=flat&logo=python&logoColor=white" alt="Python 3.11+" />
  <img src="https://img.shields.io/badge/Cloud_Run-GCP-4285F4?style=flat&logo=googlecloud&logoColor=white" alt="Google Cloud Run" />
  <img src="https://img.shields.io/badge/Edge-Cloudflare_Workers-F38020?style=flat&logo=cloudflare&logoColor=white" alt="Cloudflare Workers" />
  <img src="https://img.shields.io/badge/Zero_Leaks-In--Memory_Env-06B6D4?style=flat" alt="Zero Leaks In-Memory Env" />
</p>

<p>
  <em>
    Orderly Git &rarr; Google Cloud Run &rarr; Cloudflare Worker web deployments and company asset tracking with
    OS-native secret isolation &middot; Part of <a href="https://github.com/tanukura/tanukura-tools"><strong>Tanukura Tools</strong></a>.
  </em>
</p>

</div>

---

**Organization:** Tanukura (`tanukura.com`)  
**Repository:** `https://github.com/tanukura/tanukura-tools/tree/main/web-weaver`

`web-weaver` is Tanukura's orderly management platform for web deployments and organizational repository/asset tracking. It provides:

1. **Key-Keep Credential Vault Integration (`key-keep` / `key_keep`)**:
   - Stores and retrieves API tokens via the OS Credential Manager (Windows Credential Manager, macOS Keychain, Linux SecretService, `systemd-creds`) with fail-closed ChaCha20-Poly1305 AEAD encrypted fallback outside Git.
   - Implements a **check-or-store** workflow and ephemeral in-memory secret injection—never writing secrets to `.env` files, tracked configs, or logs.
2. **Git → Google Cloud Run → Cloudflare Pipeline (`web_weaver.pipeline`)**:
   - Standardizes container/static web builds on Google Cloud Run fronted by a Cloudflare Worker (`templates/cloudflare-worker.js`) that rewrites `Host` headers to `*.run.app`, manages proxied DNS (`AAAA 100::`) while preserving mail records (`MX`/`TXT`/`SPF`/`DMARC`), and enforces canonical domain redirects and HTTPS/Strict SSL.
3. **Company & Product Asset Registry (`registry/assets.json`, `web_weaver.registry`)**:
   - Tracks company repositories, flagship products (starting with **Raccoon**), and managed web deployments (starting with **FABL FORGE Web**).
4. **Extension Contracts (`web_weaver.contracts`)**:
   - Clean protocol boundaries so future platform tools (such as **Raccoon**) can integrate bidirectionally without refactoring core primitives.

---

## Quick Start

### 1. Install Locally & Store Missing Credentials

Run the PowerShell setup script (installs `web-weaver` in editable mode, initializes state, checks stored keys, and securely prompts for any missing credentials):

```powershell
.\scripts\setup.ps1
```

Or install manually:

```powershell
python -m pip install -e .[dev]
```

Or run directly with `PYTHONPATH=src`:

```powershell
python -m web_weaver init
```

### 2. Audit Credentials & Store Missing Keys

```powershell
# Check which credentials are already in your OS Credential Manager
web-weaver keys check

# Store a missing credential securely (hidden prompt, never written to git)
web-weaver keys set CF_API_TOKEN
```

### 3. Inspect Registered Assets & Plan a Deployment

```powershell
web-weaver assets list
web-weaver pipeline plan fabl-forge-web
web-weaver pipeline deploy fabl-forge-web --dry-run
```

### 4. Deploy or Sync Cloudflare

```powershell
# Full Git -> Cloud Run -> Cloudflare run (prompts if any key is missing)
web-weaver pipeline deploy fabl-forge-web --prompt-missing-keys

# Cloudflare-only verification or status
web-weaver pipeline cloudflare verify
web-weaver pipeline cloudflare status fabl-forge-web
```

### 5. Launch the Management Web UI (Local or Docker)

**Local (uses your Windows Credential Manager & local `gcloud`/`git` directly):**

```powershell
web-weaver ui --open
```

**Docker (`http://127.0.0.1:8780`):**

```powershell
docker compose up -d --build
```

---

## Project Layout

```text
web-weaver/
├── pyproject.toml
├── registry/
│   └── assets.json             # Tracked company repos & web sites
├── schemas/
│   ├── asset_registry.schema.json
│   └── deployment_plan.schema.json
├── templates/
│   ├── cloudflare-worker.js
│   ├── Dockerfile.static
│   ├── nginx.default.conf.template
│   └── github-actions-cloudrun-cloudflare.yml
├── src/web_weaver/
│   ├── vault.py                # key-keep credential vault adapter
│   ├── registry/               # Asset registry models & persistence
│   ├── pipeline/               # Git sync, Cloud Run, Cloudflare & orchestrator
│   ├── contracts/              # Extension hooks & control-plane protocols
│   └── cli.py                  # Operator CLI
├── docs/
│   ├── SETUP.md
│   ├── ARCHITECTURE.md
│   └── ADDING_ASSETS.md
└── tests/
```

---

## Documentation

- [Setup & Credentials Guide](docs/SETUP.md)
- [Architecture & Pipeline Design](docs/ARCHITECTURE.md)
- [Adding Sites & Company Repositories](docs/ADDING_ASSETS.md)

---

## License

Copyright (C) 2026 Tanukura. Released under the **MIT License (`MIT`)**. See [`LICENSE`](LICENSE).
