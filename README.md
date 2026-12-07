<div align="center">

<a href="https://github.com/tanukura">
  <img src="docs/assets/tanukura-bento-shield.svg" alt="Tanukura Bento Suite" width="328" />
</a>

<br />

# Tanukura Tools (`tanukura-tools`)

**Modular Domain Cartridges, Security Vaults, and Local-First Developer Tools for the Tanukura · Bento Ecosystem**

<p>
  <a href="https://github.com/tanukura"><img src="https://img.shields.io/badge/Tanukura-Bento_Ecosystem-BA2F1D?style=flat" alt="Tanukura Bento Ecosystem" /></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/License-MIT-0EA5E9?style=flat" alt="License MIT" /></a>
  <img src="https://img.shields.io/badge/Packages-18_Tools_%26_Cartridges-10B981?style=flat" alt="18 Tools &amp; Cartridges" />
  <img src="https://img.shields.io/badge/Engine-In_Process_%C2%B7_tanukura--wire%2Fv1-06B6D4?style=flat" alt="In Process · tanukura-wire/v1" />
  <img src="https://img.shields.io/badge/Agentic-Code_Puppy_%2B_MCP-F59E0B?style=flat" alt="Code Puppy + MCP" />
</p>

</div>

`tanukura-tools` is the monorepo for every standalone tool and **Tanukura · Bento** cartridge. Each package works on its own via CLI/Python (or Rust) and also plugs cleanly into Code Puppy (`/t`) and MCP without hidden daemons or open ports.

Click any package below for full documentation, installation steps, and examples in its own `README.md`.

## Domain Cartridges

| Package | Domain | Docs |
| :--- | :--- | :--- |
| [`tanukura-hub`](tanukura-hub/) | Unified `/t` slash-command router, tab completer, and loadout manager | [README](tanukura-hub/README.md) |
| [`chroma-canon`](chroma-canon/) | 2D vector & raster imaging, SVG visual feedback, format validation | [README](chroma-canon/README.md) |
| [`layout-lens`](layout-lens/) | Web/TUI box-geometry auditing, collision detection, and WCAG 2.2 contrast | [README](layout-lens/README.md) |
| [`sonic-synthesis`](sonic-synthesis/) | Pure-Python audio/MIDI inspection, loudness (LUFS), synthesis, and DSP | [README](sonic-synthesis/README.md) |
| [`schema-smith`](schema-smith/) | JSON Schema, OpenAPI 3.1, Pydantic, and SQLite contract diffing & translation | [README](schema-smith/README.md) |
| [`folio-forge`](folio-forge/) | PDF, DOCX, XLSX, PPTX, ODT, EPUB, and Markdown inspection, diffs, and rendering | [README](folio-forge/README.md) |
| [`mesh-marshal`](mesh-marshal/) | 3D geometry, CAD, PCB, and spatial asset validation & repair | [README](mesh-marshal/README.md) |
| [`cipher-crest`](cipher-crest/) | Ed25519 JWS/JWT envelopes, PKI, FIPS digests, and SPDX/CycloneDX SBOMs | [README](cipher-crest/README.md) |
| [`vm-vanguard`](vm-vanguard/) | Hardware-isolated microVMs (SmolVM) and single-binary Kubernetes | [README](vm-vanguard/README.md) |
| [`axiom-arbiter`](axiom-arbiter/) | Formal Lean 4 proofs, sandboxed empirical verification, and signed receipts | [README](axiom-arbiter/README.md) |

## Security, APIs & Runtime Infrastructure

| Package | Domain | Docs |
| :--- | :--- | :--- |
| [`key-keep`](key-keep/) | OS credential vault, **23 OAuth 2.0 providers**, RFC 8414/OIDC/9728 auto-discovery, and container secret transport | [README](key-keep/README.md) |
| [`api-atlas`](api-atlas/) | External API scanner (OpenAPI, OAuth/OIDC, MCP), drift detection, and schema-validated translator | [README](api-atlas/README.md) |
| [`tanukura-map`](tanukura-map/) | Native Rust semantic repo-map, caller/import graph, and AST guardrail indexer | [README](tanukura-map/README.md) |
| [`tanukura-sandbox`](tanukura-sandbox/) | Docker-free, rootless Podman Linux `/sandbox` execution runner | [README](tanukura-sandbox/README.md) |

## Flagship Applications & Pipelines

| Package | Domain | Docs |
| :--- | :--- | :--- |
| [`model-mapper`](model-mapper/) | Zero-copy AI model vault, SHA-256 validator, hard-link wiring, and visual node map | [README](model-mapper/README.md) |
| [`pr-proctor`](pr-proctor/) | Local-first mission control for automated PR reviews, benchmarks, and sandboxes | [README](pr-proctor/README.md) |
| [`stream-steward`](stream-steward/) | Upstream drift analyzer and isolated Git worktree wrapper sync pipeline | [README](stream-steward/README.md) |
| [`web-weaver`](web-weaver/) | Zero-leak Cloud Run + Cloudflare deployment pipelines backed by `key-keep` | [README](web-weaver/README.md) |

## Quickstart

Every Python package is standalone and can be installed individually:

```bash
# Example: install key-keep with ChaCha20-Poly1305 crypto support
pip install -e ./key-keep[crypto]

# Run tests for any individual tool
pytest ./key-keep/tests
```

See each tool's directory for its specific dependencies, CLI commands, and Bento/MCP integration details.

## License

Copyright (C) 2026 **Tanukura**. Released under the **MIT License ([`LICENSE`](LICENSE))** — each package in this repository also ships its own `LICENSE` file.
