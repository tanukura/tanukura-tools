# Architecture

## Design Boundaries

`web-weaver` is split into four decoupled layers:

1. **`key_keep` (External Key-Keep Vault Package, wired via `web_weaver.vault`)**
   - Standalone credential vault dependency (`key-keep[crypto]>=0.1.0`) with ChaCha20-Poly1305 AEAD & fail-closed defaults.
   - Exposes `SecretStore` protocol, `KeyringVault`, `check_keys`, `ensure_secret`, and `ephemeral_env`.
   - Shared across Tanukura repositories without code duplication.

2. **`web_weaver.registry` (Company & Product Asset Registry)**
   - Backed by `registry/assets.json` and validated against `schemas/asset_registry.schema.json`.
   - Separates **tracked organizational assets** (such as `raccoon`) from **deployable web sites** (such as `fabl-forge-web`).

3. **`web_weaver.pipeline` (Git → Google Cloud Run → Cloudflare)**
   - **Git (`git_sync.py`)**: Inspects branch, `HEAD` commit SHA, and dirty status; optionally fetches and fast-forwards clean checkouts.
   - **Google Cloud Run (`cloud_run.py`)**: Runs `gcloud run deploy` (from source or Artifact Registry) and queries `status.url` to obtain the canonical `*.run.app` hostname.
   - **Cloudflare (`cloudflare.py`)**: Because Cloud Run routes incoming requests by `Host` header, bare CNAME records to `*.run.app` return Google 404s. The pipeline uploads an ESM Worker (`templates/cloudflare-worker.js`) with `ORIGIN` and `CANONICAL_HOST` bindings, ensures `<host>/*` Worker routes, creates proxied `AAAA 100::` DNS records (preserving all `MX`, `TXT`, `SPF`, `DMARC`, and non-web records), and applies `always_use_https=on` and `ssl=strict`.

4. **`web_weaver.contracts` (Future Dogfooding & Expansion Hooks)**
   - Defines `DeploymentHook`, `WorkspaceBridge`, and `PlatformFacade` protocols so external platforms (such as Raccoon) and `web-weaver` can integrate without rewriting core registry or pipeline primitives.
