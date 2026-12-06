# `tanukura-sandbox`

Minimal, standalone, Docker-free rootless Podman Linux `/sandbox` runner with:
- **PID 1 `tini` signal forwarding** (`--init` + `ENTRYPOINT ["/usr/bin/tini", "--"]`)
- **Durable atomic lease receipts** (`~/.tanukura/bento/sandbox/active/<run_id>.json`)
- **Graceful shutdown on `SIGINT`/`SIGTERM`/`SIGBREAK`/timeout/`atexit`** (`podman stop --time <grace_s>` before any forced cleanup)
- **Orphan container reaper** (`tanukura-sandbox cleanup`) so crashes never leave zombie containers behind
- **Persistent named cache volumes** (`tanukura-sbx-uv-cache`, `tanukura-sbx-cargo-cache`) + read-only (`:ro`) host repo mounts
- **Zero Docker & zero NVIDIA AI Workbench lock-in** (uses native `podman` or auto-discovers any WSL distro with `/usr/bin/podman`; configurable via `TANUKURA_PODMAN_BIN` or `TANUKURA_PODMAN_WSL_DISTRO`)

## Commands
- `tanukura-sandbox doctor [--json]` — inspect Podman backend, image readiness, active sandboxes, and stale leases
- `tanukura-sandbox build [--no-cache]` — build `localhost/tanukura-sandbox:latest`
- `tanukura-sandbox run --mount <host>:/src:ro [--timeout 300] [--grace 10] -- <cmd...>` — run a command with graceful shutdown protection
- `tanukura-sandbox stop <name|all> [--grace 10]` — gracefully stop managed container(s)
- `tanukura-sandbox cleanup [--grace 10]` — reap orphaned managed containers & stale leases
