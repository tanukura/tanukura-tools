# key-keep

API-agnostic OS credential vault, **OAuth 2.0 broker & RFC 8414/OIDC/RFC 9728 auto-discovery** (23 built-in providers + custom endpoints), lifecycle/AI governance, secure **OS Keystore → Hosted / Container / Kubernetes** transport, and project scaffolder.

Core runtime has **zero required external dependencies** (pure Python 3.11+ standard library) so any web/app repository can depend on it or embed it via `key-keep scaffold --mode embed`. Installing with the optional `[crypto]` extra enables vetted **ChaCha20-Poly1305** AEAD via `cryptography`.

## OAuth 2.0 Broker, Scope Profiles & Auto-Discovery

`key-keep` handles human-in-the-loop **OAuth 2.0 Device Flow (RFC 8628)** and **Loopback PKCE (RFC 7636)** and stores access/refresh token bundles encrypted inside the OS vault (redacted status only — raw tokens are never printed).

### Built-in Provider Catalog (23 Presets)

| Category | Built-in Providers |
| :--- | :--- |
| **Dev & AI (7)** | `cloudflare`, `github`, `gitlab`, `google` *(Android Play / GCP / Workspace)*, `huggingface`, `linear`, `microsoft` *(Entra / 365 / Graph)* |
| **Finance & Banking (6)** | `paypal`, `quickbooks`, `ramp`, `stripe`, `truelayer` *(UK/EU Open Banking)*, `xero` |
| **Business & Ops (5)** | `atlassian` *(Jira / Confluence)*, `figma`, `hubspot`, `notion`, `slack` |
| **Gaming & Social (4)** | `battlenet`, `discord`, `epic`, `twitch` |
| **Mobile & Identity (1)** | `apple` *(Sign in with Apple / iOS)* |

### Automatic OAuth Provider Discovery (RFC 8414 / OIDC / RFC 9728)

Any standards-compliant OAuth 2.0 / OIDC issuer or MCP resource URL can be discovered automatically — no manual endpoint copy-pasting:

1. Probes `/.well-known/openid-configuration` (OpenID Connect Discovery)
2. Probes `/.well-known/oauth-authorization-server` (RFC 8414)
3. Probes `/.well-known/oauth-protected-resource` (RFC 9728) and recursively follows `authorization_servers`
4. Enforces HTTPS + SSRF private-IP guards (loopback allowed only with explicit opt-in) and saves discovered providers + editable scope profiles to `oauth_profiles.json`

```python
from key_keep.oauth import discover_oauth_provider, save_oauth_profile

# Discover endpoints, supported flows (PKCE / Device), and advertised scopes
result = discover_oauth_provider("accounts.google.com")
print(result.spec.authorization_url, result.spec.token_url, result.scopes_supported[:5])

# Persist client_id + custom scope selection (never stores client_secret in JSON)
save_oauth_profile("stripe", client_id="ca_...", scopes=["read_only"], custom_spec=None)
```

```bash
# CLI OAuth commands
key-keep oauth providers
key-keep oauth login github --client-id <CLIENT_ID> --scopes repo read:user
key-keep oauth status              # redacted metadata only (expiry, scopes, never raw tokens)
key-keep oauth refresh github
key-keep oauth logout github
```

> **Code Puppy & Bento Web Hub:** Inside Tanukura Bento (`tanukura-bento-suite`), use `/t oauth providers`, `/t oauth scopes <provider>`, `/t oauth discover <domain-or-url>`, or open `/t hub` → **OAuth & Scopes** to toggle scopes, discover new issuers, and run logins visually.

## Android (Termux) & Mobile Usage

`key-keep` is currently a **Python library + CLI** (not a standalone Android `.apk` or iOS `.ipa`).

- **Android via Termux:** Because core `key-keep` uses only the Python 3.11+ standard library, it runs directly on Android inside [Termux](https://termux.dev/):
  ```bash
  pkg install python git
  git clone https://github.com/tanukura/tanukura-tools.git
  cd tanukura-tools/key-keep
  pip install -e .
  # Supply a master key via env (or install cryptography for ChaCha20-Poly1305)
  export KEY_KEEP_MASTER_KEY="$(python -c 'import secrets; print(secrets.token_hex(32))')"
  key-keep --no-native --allow-stdlib-aead backends
  key-keep oauth providers
  ```
- **iOS & Android Browser:** Launch the Bento Web Hub (`/t hub`) on your workstation and open the **OAuth & Scopes** tab from any phone browser on your LAN / Tailscale.
- **iOS & Android OAuth Providers:** Both `apple` (Sign in with Apple / iOS) and `google` (Android Play / GCP / Workspace) are built-in OAuth presets with curated scope catalogs.

## Security Architecture & Fail-Closed Defaults

- **Fail-Closed by Default**:
  - `allow_master_key_file=False` (`--no-master-key-file` default): never silently creates a co-located `.master.key` next to `vault.enc.json`. Headless hosts must have OS keyring, usable `systemd-creds`, or `KEY_KEEP_MASTER_KEY` (legacy fallback `SAVAGE_VAULT_MASTER_KEY`) supplied externally (pass `--allow-master-key-file` only for disposable local dev).
  - `require_vetted_aead=True` (`--require-vetted-aead` default): requires **ChaCha20-Poly1305** via `cryptography` (`key-keep[crypto]`) with RFC 5869 **HKDF-SHA256**. Pass `--allow-stdlib-aead` (`require_vetted_aead=False`) explicitly if you want pure-stdlib `HMAC-SHA256-CTR`.
  - **No Masked Cipher Errors**: If a vault contains `chacha20-poly1305` entries and `cryptography` is missing, `lookup()` / `get()` raises `MissingCryptoBackendError` (and CLI `check` exits with code `2` + JSON error) instead of pretending the key is absent.
- **OS-Native & Live-Probed `systemd-creds`**:
  - **Windows:** Windows Credential Manager (`advapi32`)
  - **macOS:** Keychain (`security`)
  - **Linux Desktop:** SecretService (`secret-tool`)
  - **Headless Linux VPS:** `systemd-creds` (`.cred` files bound to TPM2 / host key via `--with-key=auto`).
    - On **systemd >= 256** when running as a non-root user (`os.geteuid() != 0`), `key-keep` automatically passes `--user` to `systemd-creds encrypt/decrypt`.
    - `key-keep backends` runs a live `systemd-creds encrypt` probe (`systemd_creds_usable`) so unprivileged systemd <= 255 `Permission denied` errors are surfaced explicitly instead of misreporting `systemd-creds` as active or silently falling back to `.master.key`.
- **Vault Precedence & CI Compatibility**:
  - `KeyringVault` uses `env_precedence="vault_first"` so ambient environment variables can never silently override stored keys.
  - `allow_env=None` (default) auto-enables `vault_first` env fallback inside CI pipelines (`CI`, `GITHUB_ACTIONS`, `GITLAB_CI`, `BUILDKITE`, etc.) and ignores process env elsewhere unless `--allow-env` is passed. Pass `--no-env` (`allow_env=False`) to disable env fallback even in CI.
- **Threat Model Boundary**:
  - At-rest encryption (`systemd-creds` / ChaCha20 vault) protects against disk, snapshot, and backup theft and cross-user reads. Any process running under the **same UID** can run `systemd-creds decrypt` or call the same user key root; isolate services with dedicated OS service users or systemd unit `LoadCredentialEncrypted=`.
- **Promiscuous / API-agnostic**: Stores any named secret, token, webhook secret, or API key (`OPENAI_API_KEY`, `STRIPE_SECRET_KEY`, `WEBHOOK_SECRET`, `custom.svc/token:v2`, etc.) without provider lock-in.
- **No plaintext on disk or argv**: Secrets are never read from CLI arguments, never written to `.env` files, never printed in status output, and automatically scrubbed from logs/stderr (`redact_text`).

## Rootless `systemd` & Podman Quadlet Workflow

For any headless service running rootless Podman Quadlets (`*.container`), verify storage and strict defaults under the **actual service user** (`sudo -u <service-user>` or the user unit environment):

```bash
# 1. Inspect live systemd-creds usability (--user on systemd >= 256), UID, and AEAD readiness
key-keep --service my-service --no-master-key-file --require-vetted-aead backends
key-keep --service my-service --no-master-key-file --require-vetted-aead service-ready

# 2. Test writing a secret as the service user (fails loudly on systemd <= 255 rootless rather than writing .master.key)
printf '%s' "$SERVICE_PRIVATE_KEY" | key-keep --service my-service --no-master-key-file --require-vetted-aead set SERVICE_PRIVATE_KEY --stdin --no-share

# 3. Generate Podman Quadlet [Container] Secret= lines without printing any secret values
key-keep quadlet-secrets --map SERVICE_PRIVATE_KEY=/run/secrets/service.pem
```

## Hosted, Container & Kubernetes Delivery

- **Ephemeral child env (`exec` / `ephemeral_env`)**: Injects resolved keys only into child process memory.
- **HTTPS + HMAC-SHA256 / Sealed Envelope (`push-https` / `deliver_via_https`)**: Enforces `https://` (`allow_insecure_local=True` required for loopback HTTP), signs payloads with timestamp + nonce HMAC headers, and supports end-to-end AEAD sealing (`seal_payload` / `unseal_payload`).
- **Stdin-piped host CLIs (`push-stdin` / `deliver_via_stdin_command`)**: Pipes `raw`, `dotenv`, or `json` payloads via `stdin` to `gh secret set`, `gcloud secrets`, `wrangler secret put`, `fly secrets`, etc.
- **Podman, Docker & `nerdctl` (`mount-container` / `mount_keys_to_container` / `ephemeral_secret_mounts`)**:
  - `bind-mount` (default): Stages `0o600` secret files read-only at `/run/secrets/<KEY>:ro` — auto-selecting RAM-backed Linux **`tmpfs`** (`$XDG_RUNTIME_DIR` or `/dev/shm`) when available so secrets never touch SSD/CoW blocks, then wiping on exit.
  - `podman-secret` / `docker-secret`: Pipes secrets via `stdin` to `podman secret create --replace` or `docker secret create` and attaches `--secret ...,target=/run/secrets/<KEY>`. *(Note: Podman's local `file` secret driver is unencrypted on disk; prefer `tmpfs` `bind-mount` or `systemd-creds` on Linux hosts requiring encryption at rest.)*
- **Kubernetes / OpenShift / k3s (`mount-k8s` / `mount_keys_to_kubernetes`)**: Builds `v1` `Secret` manifests purely in memory and pipes via `stdin` to `kubectl apply -f -` (plus `build_k8s_mount_snippet()` for PodSpec `volumes`/`volumeMounts`).

## Quickstart

```bash
# Install with vetted ChaCha20-Poly1305 crypto (or omit [crypto] for pure stdlib)
pip install -e ".[crypto,dev]"

# Inspect active backend, cipher, KDF, and warnings
key-keep backends

# Store any API key interactively (hidden input) or via stdin
key-keep set OPENAI_API_KEY
echo "secret-val" | key-keep set CUSTOM_API_TOKEN --stdin

# Verify presence without revealing values
key-keep check --keys OPENAI_API_KEY CUSTOM_API_TOKEN

# Run any command with secrets injected solely into child memory
key-keep exec --keys OPENAI_API_KEY -- python app.py

# Push keys cleanly over HTTPS (TLS + HMAC signed + AEAD sealed)
key-keep push-https --url https://host.example.com/api/secrets --keys OPENAI_API_KEY --bearer-key DEPLOY_TOKEN --sign-key HMAC_SECRET --seal-key SEAL_KEY

# Mount secrets into Podman or Docker (/run/secrets/<KEY>, tmpfs-backed on Linux)
key-keep mount-container --runtime podman --image ghcr.io/tanukura/app:latest --keys OPENAI_API_KEY

# Apply secrets directly to Kubernetes via kubectl stdin
key-keep mount-k8s --secret-name app-secrets --namespace prod --keys OPENAI_API_KEY

# Scaffold key-keep into any product repository (dependency or zero-dep --mode embed)
key-keep scaffold C:\path\to\my-app --app my-app --mode embed
```

## Headless Agent Browser Secret Intake & Org-Isolated GitHub PATs

When an AI agent or headless runner spawns subprocesses with hidden console windows (`CREATE_NO_WINDOW`), terminal `getpass` prompts are invisible—and pasting tokens into chat logs leaks secrets into transcripts. `key-keep` solves both with an ephemeral **`127.0.0.1` Loopback Browser Vault UI** (guarded by a 256-bit single-session capability URL + CSRF header + `Cache-Control: no-store`) that opens in your visible desktop browser, writes directly to the OS keystore + ChaCha20-Poly1305 vault, and **automatically closes** to wake the waiting agent as soon as all cards are vaulted:

```bash
# 1. Universal browser secret intake (1-click token links for OpenAI, Cloudflare, Stripe, GitHub orgs, etc.)
key-keep web-enroll --keys OPENAI_API_KEY CF_API_TOKEN --github-orgs storyarch-ai tanukura fablforge
key-keep set STRIPE_SECRET_KEY --web

# 2. Org-isolated, No-Delete GitHub Fine-Grained PAT enrollment (`Administration: No access` verified live)
key-keep github-pat enroll-web --orgs storyarch-ai tanukura fablforge
key-keep github-pat status --verify

# 3. Volatile RAM-only 1-day bootstrap UI to create & harden private org repos without ever storing an admin token
key-keep github-pat bootstrap-repos --org storyarch-ai --repos my-new-api my-new-worker

# 4. Automatic per-org Git HTTPS credential routing (`github.com/<org>/<repo>` -> `GITHUB_PAT_<ORG>`)
git config --global credential.https://github.com.useHttpPath true
git config --global credential.https://github.com.helper "!'key-keep' git-credential"

# 5. Ephemeral per-org `gh` CLI wrapper (auto-detects org from git remote or workspace path)
gh-org repo list
gh-org --org storyarch-ai pr list
```
