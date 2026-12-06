# tanukura-tools — Agent Guardrails

Read the root `../AGENTS.md` first. `tanukura-tools` hosts the Tanukura Bento Suite domain cartridges, MCP server (`tanukura-bento`), and unified Code Puppy hub.

## Guardrails
- **Surgical edits only:** Do not rewrite working cartridges, presets, MCP tool schemas, or loadout behavior outside the exact scope of the user's request.
- **Preserve MCP tool signatures:** Existing tool names, required/optional argument schemas, and JSON response shapes are depended on by agents and automation — never break backwards compatibility without explicit user approval.
- **Keep cartridge isolation:** Changes to one cartridge must not degrade or alter unrelated cartridges or the default loadout.

## Canonical Workflow Discovery (`tanukura-hub`)
`tanukura-hub` re-exports the canonical Tanukura tool-chaining contract (`tanukura.workflows/v1`) from `tanukura_bento.code_puppy.workflows`. Use it before chaining tools manually:
- `tanukura-hub workflows --json` — full workflow manifest, Bento ports, and invariants.
- `tanukura-hub workflow <id> --json` — exact ordered steps, entrypoints, confirmation gates, and failure transitions (`model-provision`, `model-dedup-adopt`, `cartridge-boot-hybrid`, `comfyui-easel-dispatch`, `artifact-integrity-audit`, `visual-asset-loop`).
- `tanukura-hub next "<intent|workflow:step:outcome>" [--resolve-code] --json` — deterministic next-tool recommendation (with live Rust code coordinates when `--resolve-code` is set).
- `tanukura-hub map <repo|all> [query <q> | callers <sym> | audit] [--no-tests] --json` — native Rust Python semantic repo map (`tanukura-tools/tanukura-map`) with incremental mtime+size cache.
- `tanukura-hub sandbox [doctor | build | run | stop | cleanup]` — standalone rootless Podman Linux `/sandbox` (`tanukura-tools/tanukura-sandbox`) with `tini` PID 1, atomic leases, and graceful `SIGTERM` shutdowns.

## Verification
Run the repo's checks/tests via `.\.venv\Scripts\python.exe` and `ruff check` (if installed) on every modified file before reporting done.
