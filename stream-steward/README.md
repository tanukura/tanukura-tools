<div align="center">

<a href="https://github.com/tanukura">
  <img src="docs/assets/tanukura-bento-shield.svg" alt="Tanukura Bento Suite v0.0.1" width="328" />
</a>

<br />

# Stream Steward

**Local-First, Framework-Agnostic Upstream Drift Analyzer &amp; Isolated Worktree Wrapper Sync Pipeline**

<p>
  <a href="https://github.com/tanukura"><img src="https://img.shields.io/badge/Tanukura-Bento_v0.0.1-BA2F1D?style=flat" alt="Tanukura Bento v0.0.1" /></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/License-MIT-0EA5E9?style=flat" alt="License MIT" /></a>
  <a href="DESIGN.md"><img src="https://img.shields.io/badge/Docs-DESIGN.md-10B981?style=flat" alt="System Design" /></a>
  <img src="https://img.shields.io/badge/Bento_Port-8770-7C3AED?style=flat" alt="Bento Port 8770" />
</p>

<p>
  <img src="https://img.shields.io/badge/Python-3.12+-3776AB?style=flat&logo=python&logoColor=white" alt="Python 3.12+" />
  <img src="https://img.shields.io/badge/FastAPI-REST_%2B_SPA-009688?style=flat&logo=fastapi&logoColor=white" alt="FastAPI" />
  <img src="https://img.shields.io/badge/React-19-20232A?style=flat&logo=react&logoColor=61DAFB" alt="React 19" />
  <img src="https://img.shields.io/badge/TypeScript-5-3178C6?style=flat&logo=typescript&logoColor=white" alt="TypeScript" />
  <img src="https://img.shields.io/badge/Tailwind_CSS-v4-06B6D4?style=flat&logo=tailwindcss&logoColor=white" alt="Tailwind CSS v4" />
  <img src="https://img.shields.io/badge/SQLite-WAL-003B57?style=flat&logo=sqlite&logoColor=white" alt="SQLite WAL" />
  <img src="https://img.shields.io/badge/Isolation-Git_Worktrees-F59E0B?style=flat&logo=git&logoColor=white" alt="Git Worktrees" />
  <img src="https://img.shields.io/badge/Tooling-uv_%2B_bun-D97706?style=flat" alt="uv + bun" />
</p>

<p>
  <em>
    Keep any wrapper repository cleanly synchronized with fast-moving upstream projects—agnostic to language,
    framework, model, or coding agent · Part of the
    <a href="https://github.com/tanukura"><strong>Tanukura Bento</strong></a> local-first AI developer platform.
  </em>
</p>

</div>

---

## Overview

**Stream Steward** is a deterministic-first, 3-stage automation pipeline that monitors any upstream Git repository, detects semantic changes to its public surface area, and dispatches your chosen coding agent inside an isolated **`git worktree`** to port new features or resolve breaking changes in your wrapper repository—preventing silent drift while preserving your wrapper's architecture.

> For full 3-stage pipeline architecture, Mermaid workflow diagrams, contract file specs (`.upstream-sync.json` &amp; `WRAPPER_MANIFEST.md`), SQLite schema, and REST API contracts, see **[DESIGN.md](DESIGN.md)**.

### Key Capabilities

- **Stage 1 — Deterministic Fetch &amp; Public-Surface Filter (Zero-Token):** Compares `upstream` against `.upstream-sync.json` (`last_synced_sha`) and filters diffs strictly to `public_surface_globs`. Internal refactors or untracked churn exit immediately as `NO_OP` with **zero LLM tokens spent**.
- **Stage 2 — Semantic Triage (`NO_OP` | `NEW_FEATURE` | `BREAKING`):** Classifies filtered public-surface diffs against your repository's `WRAPPER_MANIFEST.md` parity contract using any OpenAI-compatible `/v1` endpoint—or falls back cleanly to deterministic signature analysis offline.
- **Stage 3 — Isolated Git Worktree Execution &amp; Verification:** Provisions a temporary `git worktree` on `sync/upstream-<short_sha>`, runs your configured agent CLI and test command (any language/test runner), updates `.upstream-sync.json`, commits on the sync branch, and cleans up the worktree folder while keeping the branch ready for review.
- **1-Click Contract Scaffolding:** Generates starter `.upstream-sync.json` and `WRAPPER_MANIFEST.md` files inside any wrapper repository without overwriting existing contracts.
- **Built Natively on Tanukura Bento Suite:** Exposes `/api/bento/manifest`, `/api/bento/peers`, and `/api/bento/events` on reserved port `8770`, and emits `stream.drift_detected` and `stream.sync_completed` events across the Bento platform.

---

## Tanukura · Bento Platform (`v0.0.1`)

**Bento** is the first suite of modular, local-first AI developer tools by **[Tanukura](https://github.com/tanukura)**. Each Bento tool stands cleanly on its own while plugging into Tanukura's unifying platform layer so every product in the suite can discover, coordinate, and communicate seamlessly with the others:

| Bento Tool | Role | Platform Synergy |
| :--- | :--- | :--- |
| **[`model-mapper`](https://github.com/tanukura/tanukura-tools/tree/main/model-mapper)** | Standalone zero-copy Model Vault, SHA-256 validator &amp; visual Node Map for 25+ local AI apps. | Curates and verifies local weights served to your inference fleet. |
| **[`pr-proctor`](https://github.com/tanukura/tanukura-tools/tree/main/pr-proctor)** | Local Mission Control for automated PR reviews, DGX Spark Auto-Yield, SmolVM isolation &amp; tok/s benchmarking. | Reviews generated sync branches/PRs and coordinates GPU cluster availability. |
| **`stream-steward`** *(this repo)* | Agnostic 3-stage upstream drift analyzer and isolated worktree wrapper sync pipeliner (`:8770`). | Detects upstream contract drift across any wrapped repo and emits `stream.*` events across the Bento platform. |

---

## Tech Stack

| Layer | Stack |
| :--- | :--- |
| **Platform SDK** | `tanukura-bento-suite` (`BentoRegistry`, `BentoEventBus`, `/api/bento/*`) |
| **Backend &amp; CLI** | Python 3.12+, FastAPI, Uvicorn, Pydantic v2, httpx, Typer, Rich |
| **Storage** | SQLite (WAL mode) + repo-local `.upstream-sync.json` &amp; `WRAPPER_MANIFEST.md` |
| **Frontend** | React 19, TypeScript 5, Tailwind CSS v4, Vite, Lucide Icons |
| **Isolation &amp; Execution** | Native `git worktree`, bring-your-own OpenAI-compatible triage model &amp; coding agent CLI |
| **Tooling** | `uv`, `bun`, `ruff`, `pytest`, `tsc` |

---

## Quick Start

```bash
uv sync --extra dev
cd frontend && bun install && bun run build && cd ..

# Launch Stream Steward on Bento port 8770 (http://127.0.0.1:8770)
uv run stream-steward
```

---

## License

MIT License ([`MIT`](LICENSE)).

<div align="center">
  <sub>Crafted by <a href="https://github.com/tanukura"><strong>Tanukura</strong></a> · Part of the <strong>Bento v0.0.1</strong> Platform · <a href="DESIGN.md">Architecture &amp; Design</a></sub>
</div>
