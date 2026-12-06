# `tanukura-map`

Native Rust Python semantic repo-map, caller/import graph, and AST guardrail indexer (`tanukura.repo_map/v1`) for Tanukura agents and `tanukura-hub`.

## Why
Instead of burning dozens of `read_file`/`grep` calls scanning Python repositories, agents query `tanukura-map` (via CLI, `tanukura-hub map`, Bento Hub `/api/hub/map/*`, or MCP `bento://map/*`) to get exact module exports, typed function/class signatures, `Lstart-Lend` line spans, reverse importers, and `AP-DUR-001` durability audits in milliseconds.

## Build
```powershell
cargo build --release
```

## Subcommands
- `tanukura-map overview <repo> [--cache <path>] [--json]` — Tier-1 skeleton (~1-2k tokens) with hub modules and top-level symbols.
- `tanukura-map query <repo> <symbol-or-intent> [--limit 15] [--json]` — Tier-2 zoom-in with exact file paths, line ranges, typed signatures, docstrings, and reverse importers.
- `tanukura-map callers <repo> <symbol-or-module> [--limit 25] [--json]` — Reverse import & reference blast-radius lookup.
- `tanukura-map audit <repo> [--json]` — Instant AST durability scan (`AP-DUR-001`).
