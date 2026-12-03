<div align="center">

<a href="https://github.com/tanukura">
  <img src="docs/assets/tanukura-bento-shield.svg" alt="Tanukura Bento Suite v0.0.1" width="328" />
</a>

<br />

# Tanukura Tools (`tanukura-tools`)

**The Domain Capability Cartridges of the Tanukura · Bento Ecosystem — Zero Ports, Zero Daemons, One Slash-Command Hub**

<p>
  <a href="https://github.com/tanukura"><img src="https://img.shields.io/badge/Tanukura-Bento_v0.0.1-BA2F1D?style=flat" alt="Tanukura Bento v0.0.1" /></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/License-MIT-0EA5E9?style=flat" alt="License MIT" /></a>
  <img src="https://img.shields.io/badge/Packages-14_Tools_%26_Cartridges-10B981?style=flat" alt="14 Tools &amp; Cartridges" />
  <img src="https://img.shields.io/badge/Engine-In_Process_%C2%B7_tanukura--wire%2Fv1-06B6D4?style=flat" alt="In Process · tanukura-wire/v1" />
  <img src="https://img.shields.io/badge/Standards-ISO_%C2%B7_IETF_%C2%B7_W3C_%C2%B7_NIST_%C2%B7_Ecma-8B5CF6?style=flat" alt="Standards Governed" />
  <img src="https://img.shields.io/badge/Agentic-Code_Puppy_%2B_Pax_Plugin-F59E0B?style=flat" alt="Code Puppy + Pax Plugin" />
</p>

</div>

`tanukura-tools` is the workspace monorepo for every **Tanukura · Bento** domain cartridge. Each package ships the
*same anatomy* — a `standards.py` registry, an engine module, a `cli.py` and a `code_puppy_plugin.py` toolset — and
is declared as a cartridge in the Bento catalog (`tanukura_bento.code_puppy.catalog`), which pins its id, domain,
slash commands and CLI alias. That one shape makes a capability reachable three ways: an agent tool call, a shell
command, or a Bento cartridge worker speaking `tanukura-wire/v1` over stdio.

Nothing listens on a socket. Nothing needs a daemon. Tools are pure functions over bytes, and the hub is the only
front door.

## How the tools fit together

```mermaid
flowchart TD
    subgraph Host["Code Puppy host · one process, zero ports"]
        Agent["Code Puppy agent"]
        Hub["tanukura-hub<br/>/t · /狸 · /tanukura<br/>completer + loadout manager"]
        Registry[("Bento registry<br/>cartridge.yaml + catalog")]
        Router["/t router<br/>image · svg · layout · audio<br/>schema · folio · mesh · cipher · vm"]
        Agent -->|"slash command"| Hub
        Hub -->|"discovery + loadout"| Registry
        Hub --> Router
    end

    subgraph Cartridges["Bento cartridges · tanukura-wire/v1 stdio workers"]
        Sup["bentod supervisor<br/>spawn + handshake"]
        CC["chroma-canon"]
        LL["layout-lens"]
        SS["sonic-synthesis"]
        SM["schema-smith"]
        FF["folio-forge"]
        MM["mesh-marshal"]
        CX["cipher-crest"]
        VV["vm-vanguard"]
        AA["axiom-arbiter<br/>/axiom + axiom_* tools"]
    end

    Router -->|"in-process toolset"| CC
    Router --> LL
    Router --> SS
    Router --> SM
    Router --> FF
    Router --> MM
    Router --> CX
    Router --> VV

    Agent -->|"/axiom + axiom_* tools"| AA

    Registry -->|"verified manifest"| Sup
    Sup -->|"spawn worker"| CC
    Sup --> LL
    Sup --> SS
    Sup --> SM
    Sup --> FF
    Sup --> MM
    Sup --> CX
    Sup --> VV
    Sup --> AA

    CX -.->|"signs manifests,<br/>SBOMs & receipts"| Sup
    VV -.->|"isolates untrusted<br/>execution"| Sup
    AA -.->|"Ed25519 JWS receipts<br/>via cipher-crest"| CX
    AA -.->|"sandbox_runner<br/>for untrusted scripts"| VV
    SM -.->|"schema contracts<br/>for every payload"| Sup

    subgraph Ecosystem["Ecosystem signals"]
        PR["pr-proctor<br/>(flagship cartridge)"]
        Bus[("Bento event bus")]
        PR -->|"cluster.busy"| Bus
        Bus -->|"auto_stop_on_cluster_busy"| VV
    end

    style Host fill:#1a1a2e,stroke:#BA2F1D,color:#F5F2EA
    style Cartridges fill:#16213e,stroke:#10B981,color:#F5F2EA
    style Ecosystem fill:#0f172a,stroke:#8B5CF6,color:#F5F2EA
```

The hub is a Code Puppy plugin: it registers `/t` (plus the `/狸` and `/tanukura` aliases), a multi-stage tab
completer and a cartridge loadout manager. A `/t <sub-command>` dispatches through the Bento registry to the
owning cartridge, which the supervisor spawns as a `tanukura-wire/v1` worker; the same cartridge also exposes its
toolset in-process, so the agent never pays for a subprocess it does not need. `axiom-arbiter` is the exception that
proves the rule: it registers its own `/axiom` command and `axiom_*` tools directly, so verification is callable by
name rather than through the router. `cipher-crest` is the supply-chain backbone for all of them (manifest
signatures, SBOMs, signed receipts), `vm-vanguard` is the isolation escape hatch for anything untrusted, and
`axiom-arbiter` seals its verdicts as `science.verified.v1` receipts signed with cipher-crest's Ed25519 JWS.

## Packages & Domains

| Package | Import | Domain | `/t` command | Alias | Console script |
|---|---|---|---|---|---|
| [`tanukura-hub`](tanukura-hub/) | `tanukura_hub` | Slash-Command Hub, Completer & TUI Control Center | — (the hub) | `thub` | `tanukura-hub` |
| [`chroma-canon`](chroma-canon/) | `chroma_canon` | 2D Vector & Universal Imaging | `image`, `svg` | `ccanon` | `chroma-canon` |
| [`layout-lens`](layout-lens/) | `layout_lens` | Web/TUI Box-Geometry & Accessibility | `layout` | `llens` | `layout-lens` |
| [`sonic-synthesis`](sonic-synthesis/) | `sonic_synthesis` | Audio, Waveform, Synthesis & Loudness | `audio` | `ssynth` | `sonic-synthesis` |
| [`schema-smith`](schema-smith/) | `schema_smith` | Data Contracts, Wire Schemas & SQL | `schema` | `ssmith` | `schema-smith` |
| [`folio-forge`](folio-forge/) | `folio_forge` | Documents, Typesetting & Office Archives | `folio` | `fforge` | `folio-forge` |
| [`mesh-marshal`](mesh-marshal/) | `mesh_marshal` | 3D Geometry, CAD, PCB & Spatial Assets | `mesh` | `mmarshal` | `mesh-marshal` |
| [`cipher-crest`](cipher-crest/) | `cipher_crest` | Cryptographic Envelopes, PKI & SBOMs | `cipher` | `ccrest` | `cipher-crest` |
| [`vm-vanguard`](vm-vanguard/) | `vm_vanguard` | Hardware-Isolated MicroVMs & Single-Binary K8s | `vm` | `vvanguard` | `vm-vanguard` |
| [`axiom-arbiter`](axiom-arbiter/) | `axiom_arbiter` | Formal Proofs & Empirical Claim Verification | `/axiom` (own command) | `aarbiter` | `axiom-arbiter` |

### Flagship Applications & Platform Tools

| Package | Import | Domain | Stack | License | Console script |
|---|---|---|---|---|---|
| [`model-mapper`](model-mapper/) | `model_mapper` | Zero-Copy AI Model Vault, SHA-256 Validator & Visual Node Map | FastAPI · React 19 · PyWebView | [MIT](model-mapper/LICENSE) | `model-mapper` |
| [`pr-proctor`](pr-proctor/) | `pr_proctor` | Local-First Mission Control for Automated PR Reviews & SmolVM Sandboxes | FastAPI · React 19 · SQLite WAL | [MIT](pr-proctor/LICENSE) | `pr-proctor` |
| [`stream-steward`](stream-steward/) | `stream_steward` | Upstream Drift Analyzer & Isolated Git Worktree Wrapper Sync Pipeline | FastAPI · React 19 · Git Worktrees | [MIT](stream-steward/LICENSE) | `stream-steward` |
| [`web-weaver`](web-weaver/) | `web_weaver` | Zero-Leak Cloud Run + Cloudflare Deployment Pipelines & Asset Registry | Python · Cloud Run · Cloudflare · `key-keep` | [MIT](web-weaver/LICENSE) | `web-weaver` |

The `/t` column lists hub-routed sub-commands (`/t image`, `/t svg`, …); `axiom-arbiter` registers `/axiom` itself
and exposes its capability as `axiom_*` agent tools.

## Tool Reference

### [`tanukura-hub`](tanukura-hub/) — Slash-Command Hub, Completer & TUI Control Center

**What it does.** Puts every cartridge behind one Code Puppy surface: `/t <sub-command> …` (aliased `/狸` and
`/tanukura`), a multi-stage tab completer that walks command → cartridge → operation → argument, a cartridge
loadout manager that enables/disables capabilities per context, and an interactive `termflow` TUI control center
for browsing the registry, cartridges, commands and health.

**How it works.** The plugin reads the Bento registry and every discovered `cartridge.yaml`, flattens them into a
command tree, and registers that tree with the Code Puppy command registry. Dispatch resolves the owning
cartridge, then calls it through the Bento runtime (in-process toolset or a `tanukura-wire/v1` worker), so the
hub itself never implements a domain — it only routes. The loadout layer filters the tree per session so an agent
only sees the capabilities it was granted.

### [`chroma-canon`](chroma-canon/) — 2D Vector & Universal Imaging

**What it does.** Opens, inspects, validates, creates, edits, diffs and converts across twelve vector, raster,
container, icon and document formats — each checked against its governing body's spec — and gives agents *visual*
feedback by rasterizing SVG in memory with a `viewBox`-mapped `(x, y)` ruler grid plus colour-coded `#id` element
bounding boxes.

**How it works.** SVG is rasterized in memory by `resvg-py` (a few milliseconds), rasters are decoded with Pillow,
and every format has a structural validator in `standards.py` (PNG `IHDR`-first + per-chunk CRC-32, JPEG marker
framing, RIFF/WebP, ISOBMFF/AVIF, W3C SVG 2 path BNF). A call returns JSON diagnostics — exact bounds, clipped
elements, IRI resolution — alongside a PNG `BinaryContent`, so the model sees the geometry it just wrote.

### [`layout-lens`](layout-lens/) — Web/TUI Box-Geometry & Accessibility

**What it does.** Deterministic spatial and accessibility vision across Web HTML/CSS, 2D box layouts and ECMA-48
terminal UIs: WCAG 2.2 contrast math with automatic remediation, HTML Living Standard + WAI-ARIA 1.2 auditing, CSS
box collision/overflow detection, and terminal grid + box-drawing continuity checks.

**How it works.** It builds a box tree per the CSS Box Model, computes absolute rectangles for every node, then runs
the rule set — relative luminance and contrast ratios, sibling collisions, viewport overflow, undersized targets,
missing `alt`/labels — over that tree. For TUIs it parses CSI SGR sequences and measures display width with
`unicodedata.east_asian_width` (CJK/fullwidth/emoji occupy two columns). Findings come back as JSON with selectors
and pixel coordinates, plus an annotated PNG heatmap so an agent can *see* the defect before fixing it.

### [`sonic-synthesis`](sonic-synthesis/) — Audio, Waveform, Synthesis & Loudness

**What it does.** Gives agents ears: container/structural compliance for audio and MIDI, a three-panel diagnostic
PNG (time-domain waveform with clipping markers and silence shading, a Goertzel/DFT spectrogram, and an
ITU-R BS.1770-5 / EBU R128 loudness + peak timeline), procedural synthesis (`sine`, `square`, `sawtooth`, `triangle`,
`white_noise`, `chirp`, `chord` with ADSR), nine deterministic DSP operations, and MIDI → WAV rendering.

**How it works.** Pure Python — zero C/FFmpeg runtime dependencies. Samples are decoded into float frames, loudness
and peak metrics are computed over K-weighted windows (LUFS short-term, true peak, RMS, clipped samples, dominant
Hz), and every DSP op (`trim`, `fade`, `normalize`, `gain`, `mix`, `reverse`, `silence_pad`, `remove_dc_offset`,
`resample`) is a deterministic array transform: the same request always produces byte-identical audio, which makes
generated assets diffable in review.

### [`schema-smith`](schema-smith/) — Data Contracts, Wire Schemas & SQL

**What it does.** Validates, translates and diffs schemas across JSON Schema (Draft 2020-12), OpenAPI 3.1, Pydantic
v2 models and SQLite DDL; explains SQLite query plans and recommends exact indexes; and renders ER diagrams as
visual feedback.

**How it works.** Every input is normalized into one internal contract model (fields, types, constraints,
relationships), and all operations — validate, translate, diff, ER render — run against that model. Drift is
reported semantically (`type_widened` / `type_narrowed` / `type_changed`, breaking vs non-breaking) rather than
textually. The SQL analyzer executes the DDL in `:memory:` SQLite, runs `EXPLAIN QUERY PLAN`, and turns every bare
`SCAN` into a concrete `CREATE INDEX` suggestion.

### [`folio-forge`](folio-forge/) — Documents, Typesetting & Office Archives

**What it does.** Creates, inspects, validates, diffs (redlines) and converts across seven document standards — PDF,
DOCX, XLSX, PPTX, ODT, EPUB and Markdown — and renders a multi-page visual contact sheet with dashed margin guides,
running headers/footers, `OVERFLOW ->` badges and `ORPHAN HEADING` warnings so an agent can spot broken layout.

**How it works.** Everything is pure stdlib (`zipfile`, `xml.etree.ElementTree`, `re`, `difflib`) plus Pillow and
strict pydantic v2 models: archives are unzipped and their XML parts parsed into a document tree, PDFs are walked
object by object against ISO 32000-2. Conversions render that tree through a pagination pass before serializing the
target format, and diffs compare the tree — not the bytes — so a moved paragraph reads as a move, not a 400-line blob
change.

### [`mesh-marshal`](mesh-marshal/) — 3D Geometry, CAD, PCB & Spatial Assets

**What it does.** Validates and manipulates 3D geometry and hardware spatial assets: OBJ/STL/glTF/GLB/3MF/USDA
structural and syntactic checks, topology telemetry, normal consistency and manifold verification, format
conversion, and CAD/PCB spatial reasoning.

**How it works.** Files are parsed into a vertex/face graph, then measured against the invariants that break
printers and simulators — non-manifold edges, degenerate triangles, inconsistent winding/normals, Euler
characteristic `V - E + F`, signed divergence-theorem volume, surface area and 3D bounding box. Repairs are
deterministic graph edits, and a four-panel orthographic + normal-shaded isometric contact-sheet PNG comes back
with the diagnostics so an agent can see the hole it needs to close.

### [`cipher-crest`](cipher-crest/) — Cryptographic Envelopes, PKI & SBOMs

**What it does.** Inspects and verifies crypto envelopes (JWS/JWT), keys (JWK, OpenSSH, X.509/PEM), digests (NIST
FIPS 180-4 / FIPS 202 / BLAKE2b and W3C SRI), and generates *and* audits SPDX 2.3 (ISO/IEC 5962) and CycloneDX
1.5/1.6 (ECMA-424) SBOMs. It also signs: Ed25519 JWS is what Bento uses for cartridge manifests, trust roots, CRLs
and verification receipts.

**How it works.** Envelopes are split into header/payload/signature and verified against their registered algorithm
(`alg: "none"` is rejected outright, `exp`/`nbf`/`iat`/`iss`/`aud` are enforced, sensitive claims redacted). Keys are
parsed per format — PEM encapsulation plus ASN.1 DER length headers, OpenSSH `uint32` wire blobs — and private key
blocks are blocked and redacted on sight. Digests run in one pass over the bytes, and SBOMs are built from a
normalized component model then validated against the spec's mandatory fields. `sign_jws_eddsa` / `verify_jws_eddsa`
are the shared primitives every other Tanukura signature rides on.

### [`vm-vanguard`](vm-vanguard/) — Hardware-Isolated MicroVMs & Single-Binary K8s

**What it does.** Hardware-isolated compute for the Bento: ephemeral microVMs for untrusted agent runs (own kernel,
egress blocked by default, 10 MiB output cap, destroyed in a `finally:` block), reboot-surviving persistent VMs for
databases, services and Kubernetes nodes, and CNCF single-binary Kubernetes (`k3s` / `k0s`) provisioning.

**How it works.** `VmVanguardManager` drives a `SmolvmCliBackend` that is wire- and contract-compatible with
pydantic-ai's `WorkspaceBackend` / `WorkspaceRef`, so a microVM is just another workspace the agent can run commands
in. `stop` syncs the guest disk and drops host RAM to 0 MB; `start` restores the exact machine state. It also
subscribes to the Bento event bus: when `pr-proctor` broadcasts `cluster.busy`, yieldable persistent VMs auto-stop
(`auto_stop_on_cluster_busy`) and emit `vm.memory_reclaimed`, handing RAM back to local model weights.

### [`axiom-arbiter`](axiom-arbiter/) — Formal Proofs & Empirical Claim Verification

**What it does.** Verifies formal claims in Lean 4, verifies empirical/numerical claims (declarative expressions or
seeded scripts), always surfaces conditional premises, and renders a standards-governed audit card PNG plus a
`science.verified.v1` receipt.

**How it works.** Lean submissions are compared structurally against the target theorem; declarative numeric claims
are parsed with `ast.parse(mode="eval")` and evaluated by a restricted evaluator, so no arbitrary code runs. Claims
that need real code execute as a seeded script in a scrubbed sandbox (allow-list environment, deny-all egress into a
dead proxy, ephemeral workdir, bounded timeout) — or inside a microVM when a `sandbox_runner` from `vm-vanguard` is
injected. The verdict and its evidence are bound into an audit card whose SHA-256 goes into the receipt, sealed with
a digest and an Ed25519 JWS from `cipher-crest`, so editing any field invalidates the attestation.

---

## Development

```powershell
# every package is standalone
pip install -e tanukura-tools/schema-smith

# run its own suite
pytest tanukura-tools/schema-smith/tests

# the toolset is importable in-process …
python -c "from schema_smith.code_puppy_plugin import get_toolset; print(len(get_toolset().tools))"

# … and the hub finds it through the Bento catalog
thub status
```

Catalog cartridges are discovered from `tanukura_bento.code_puppy.catalog`, so adding a tool means adding one
`CartridgeSpec` (id, domain, module, slash commands, CLI alias). Cartridges that also ship a `cartridge.yaml` — the
flagships `model-mapper`, `pr-proctor` and `stream-steward` — must pass the full gate:

```powershell
bento cartridge sign <cartridge-dir>      # Ed25519 JWS + Merkle root + SBOM digest (via cipher-crest)
bento cartridge verify-trust <dir>        # signature, SBOM, CRL and quarantine status
bento conform <cartridge-dir>             # all 14 Wave D checks
bento eval --certify --cartridge <dir>    # Wilson-bounded certification
```

Every cartridge keeps its `standards.py` citations current — that is what makes it installable by `tanukura-hub` and
trusted by the Bento supervisor.

### [`model-mapper`](model-mapper/) — Zero-Copy AI Model Consolidator & Visual Node Map

**What it does.** Consolidates multi-gigabyte AI models (`GGUF`, `Safetensors`, `MLX`, `EXL2`) into a single central vault and wires them into 25+ local AI apps (ComfyUI, LM Studio, Ollama, llama.cpp, vLLM, SGLang, SD WebUI) via zero-copy Hard Links, Junctions, and Symlinks, with SHA-256 verification, quarantine/recovery, and an interactive XYFlow visual node canvas.

### [`pr-proctor`](pr-proctor/) — Mission Control for Automated PR Reviews & Sandboxes

**What it does.** Local-first Mission Control for automated GitHub PR reviews (built for Prism), DGX Spark Auto-Yield cluster pacing, live token/s benchmarking, durable SQLite WAL PR backlogs, and SmolVM / KVM sandbox verification.

### [`stream-steward`](stream-steward/) — Upstream Drift Analyzer & Worktree Wrapper Sync

**What it does.** Keeps wrapper repositories cleanly synchronized with fast-moving upstream repositories using isolated Git worktrees, framework-agnostic drift analysis, durable checkpoints, and automated sync pipelines.

### [`web-weaver`](web-weaver/) — Zero-Leak Web Deployment Pipelines & Asset Registry

**What it does.** Standardizes Git → Google Cloud Run → Cloudflare Worker edge web deployments and organizational repository/asset tracking with OS-native `key-keep` credential isolation (never writing secrets to `.env` files, tracked configs, or logs).

---

## License

Copyright (C) 2026 **Tanukura**. Released under the **MIT License (`MIT`)** — each tool in this monorepo also ships its own [`LICENSE`](LICENSE) file.
