<div align="center">

<a href="https://github.com/tanukura">
  <img src="docs/assets/tanukura-bento-shield.svg" alt="Tanukura Bento Suite v0.0.1" width="328" />
</a>

<br />

# Model Mapper

**Standalone, App-Agnostic Zero-Copy AI Model Consolidator, SHA-256 Validator &amp; Visual Node Mapper**

<p>
  <a href="https://github.com/tanukura"><img src="https://img.shields.io/badge/Tanukura-Bento_v0.0.1-BA2F1D?style=flat" alt="Tanukura Bento v0.0.1" /></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/License-MIT-0EA5E9?style=flat" alt="License MIT" /></a>
  <img src="https://img.shields.io/badge/Storage-Zero--Copy_Links-10B981?style=flat" alt="Zero-Copy Links" />
  <img src="https://img.shields.io/badge/Adapters-25%2B_AI_Apps-7C3AED?style=flat" alt="25+ AI Apps" />
</p>

<p>
  <img src="https://img.shields.io/badge/Python-3.12+-3776AB?style=flat&logo=python&logoColor=white" alt="Python 3.12+" />
  <img src="https://img.shields.io/badge/FastAPI-REST_%2B_GUI-009688?style=flat&logo=fastapi&logoColor=white" alt="FastAPI" />
  <img src="https://img.shields.io/badge/React-19-20232A?style=flat&logo=react&logoColor=61DAFB" alt="React 19" />
  <img src="https://img.shields.io/badge/TypeScript-5-3178C6?style=flat&logo=typescript&logoColor=white" alt="TypeScript" />
  <img src="https://img.shields.io/badge/Tailwind_CSS-v4-06B6D4?style=flat&logo=tailwindcss&logoColor=white" alt="Tailwind CSS v4" />
  <img src="https://img.shields.io/badge/Canvas-XYFlow_Node_Map-FF0072?style=flat" alt="XYFlow Node Map" />
  <img src="https://img.shields.io/badge/Platform-Windows_NTFS-0078D6?style=flat&logo=windows&logoColor=white" alt="Windows NTFS" />
  <img src="https://img.shields.io/badge/Tooling-uv_%2B_bun-D97706?style=flat" alt="uv + bun" />
</p>

<p>
  <em>
    A completely standalone, app-agnostic model vault &amp; validator by
    <a href="https://github.com/tanukura"><strong>Tanukura</strong></a> · Part of the
    <a href="https://github.com/tanukura"><strong>Tanukura Bento</strong></a> local-first AI developer platform.
  </em>
</p>

</div>

---

## Overview

**Model Mapper** is a desktop GUI &amp; CLI for separating **AI/LLM model storage** from **application consumption** — centralize all your models in one app-agnostic **Model Vault** and project them into **25+ open-source apps** **without duplicating a single gigabyte**. Stop juggling scattered multi-gigabyte weights across drives: let **automatic Discovery &amp; Centralization** hunt down every model and duplicate on your machine, wire entire families or individual quants in seconds with **visual Node-Based Mapping** and declarative **Rules**, and sync fearlessly knowing **automatic Restore Points**, **SHA-256 verification**, and a built-in **Doctor** keep every link, config, and checksum healthy.

> **Platform Status**: Currently built and tested first-class on **Windows (NTFS)**, with **macOS** and **Linux** support planned (the core Python engine, REST API, and React UI are already cross-platform; OS-specific link/volume/env adapters for macOS &amp; Linux are next on the roadmap).

![model-mapper Node Map — One-to-Many zero-copy mapping from Model Families to ComfyUI, LM Studio, and HuggingFace Cache](docs/images/node-map.png)
*Visual one-to-many **Node Map**: wire entire model Families — or expand down to a specific Version, Variant, or Quant — directly into ComfyUI, LM Studio, HuggingFace Cache, and more with 0 bytes duplicated.*

---

## Tanukura · Bento Platform (`v0.0.1`)

**Bento** is the first suite of modular, local-first AI developer tools by **[Tanukura](https://github.com/tanukura)**. Each Bento tool is built to stand completely on its own while plugging into Tanukura's unifying platform layer—so every product in the suite can discover, coordinate, and communicate seamlessly with the others:

| Bento Tool | Role | Platform Synergy |
| :--- | :--- | :--- |
| **`model-mapper`** *(this repo)* | Standalone, app-agnostic central Model Vault (Hard Links / Junctions), bulk SHA-256 verification &amp; visual Node Map for 25+ local AI apps. | Curates, deduplicates, and verifies the exact local weights served to your inference endpoints and creative apps. |
| **[`pr-proctor`](https://github.com/tanukura/tanukura-tools/tree/main/pr-proctor)** | Local Mission Control for automated PR reviews, DGX Spark Auto-Yield, SmolVM isolation &amp; per-PR tok/s benchmarking. | Consumes local LLM endpoints, tracks real-world tok/s per model, and coordinates with local agent workflows. |
| *Upcoming Bento Boxes* | Expanding the Tanukura local AI developer platform with new specialized tools. | Interoperates natively across the Tanukura Bento platform layer. |

---

## How Zero-Copy Storage Works (Hard Links, Junctions &amp; Symlinks)

`model-mapper` **never duplicates model weights** when mapping them into applications. Instead, it uses native OS filesystem links so every application sees your models at its preferred path while all weights live once in your central Model Vault:

| Scenario | Link Type | Disk Space Used | Elevated Privileges Needed? |
| :--- | :--- | :--- | :--- |
| **Single file on the same drive / volume** | **Hard Link** | **0 B duplicated** | **No** |
| **Whole folder (e.g. sharded HF repo or `loras/` folder)** | **Directory Junction** *(Windows)* / **Symlink** *(POSIX)* | **0 B duplicated** | **No** |
| **Single file across different drives / volumes** | **Symbolic Link** | **0 B duplicated** | Windows **Developer Mode** (or Admin); **None** on macOS/Linux |

### Important Note About Hard Links in File Explorers
> **Why does my file explorer show the full file size in both my Vault and my App folder?**
>
> A **Hard Link** is not a shortcut and not a copy — it is a second directory entry pointing to the **exact same physical inode / disk sectors** as the master file in your Vault (`nlink >= 2`).
>
> - File explorers (Windows Explorer, Finder, etc.) report the file's size at *both* paths, which can make it look like the file was copied, **even though 0 extra bytes are used on disk**.
> - Every application (Python, PyTorch, `safetensors`, `llama.cpp`, ComfyUI, Docker bind mounts) treats a Hard Link as a 100% native local file with zero compatibility quirks.
> - **Deleting a link inside an app folder does NOT delete the master file in your Vault** — the filesystem only frees the disk blocks when the final remaining link is deleted.
> - **Read-Only Protection**: Because Hard Links share the same underlying data on disk, `model-mapper` marks master files in your Vault as **Read-Only** by default so no app can accidentally overwrite or corrupt shared weights.

#### How to Verify a Hard Link Yourself
```powershell
# Windows PowerShell — shows all paths sharing the exact same physical file on disk:
fsutil hardlink list "F:\MODELS\diffusion\models\z_image_turbo_bf16.safetensors"
```

```bash
# Cross-platform Python check (samefile = True and nlink >= 2 confirms 0 bytes copied):
python -c "import os; a='path/in/vault'; b='path/in/app'; print('same file:', os.path.samefile(a, b), 'nlink:', os.stat(a).st_nlink)"
```

---

## Key Features

- **Grouped Vault Browser &amp; Quant Dot Matrix**: Automatically collapses sharded HF repos (`model-00001-of-00014.safetensors`) and organizes models into **Root Family → Model Version → Variant → Quantizations** (alphabetical hierarchy, quantizations sorted greatest → least from `FP32` to `IQ1_S`), with a dedicated `SHA-256` validation column (green = 100%, yellow→orange = partial, red = 0%), format columns (`Safetensors`, `GGUF`, `MLX`, `EXL2`), color-coded bit-width groups (`32-bit` down to `1-bit`) with a lower-right legend, Hugging Face taxonomy filters (`Tasks`, `Libraries`, `Model Tree`, `Languages`, `Licenses`, `MoE`, `4-bit`/`8-bit`), and click-to-highlight gold column outlines.
- **Node-Based One-to-Many Mapping (`Node Map`)**: Interactive `@xyflow/react` canvas with nested **Family → Version → Variant → Quant** containers on the left and typed Application target slots on the right. Drag a wire from **any level** — bulk-map an entire Family to LM Studio/vLLM, or expand down to wire one specific quantized `.safetensors` directly into ComfyUI's `diffusion_models` slot — for instant zero-copy linking.
- **Computer-Wide Discovery &amp; Centralization (`Discover &amp; Pull`)**: Scans drives or folders across your machine, automatically detects real AI app installations (ComfyUI, LM Studio, Ollama, Forge, oobabooga, etc.), flags duplicates against your vault, forecasts **Before → After** free space per drive, and pulls approved models into your vault with Hard Links / Junctions back.
- **Xet Pointer Details, Bulk SHA-256 Validation &amp; Quarantine**: Compares local files &amp; shards directly against Hugging Face Hub's Xet/LFS SHA-256 pointers with a 5-stage live progress bar and persistent `size + mtime` hash caching. Bulk-validate your entire vault (fast-failing unmatched/wrong-size files immediately), quarantine questionable weights safely into `.quarantine/`, inspect candidate HF repo file sizes &amp; SHA-256s, download verified replacements in place while preserving Node Map connections and Hard Links, and permanently delete quarantined copies once tested.
- **Automatic &amp; Manual Restore Points**: Automatically snapshots modified app config files (such as ComfyUI's `extra_model_paths.yaml`), environment variables (`HF_HOME`, `OLLAMA_MODELS`), manifest/state, and link/move operations before every Sync, Organize, or Centralize — with one-click dry-run preview &amp; revert.
- **Live Verbose Activity Log**: Collapsible real-time console drawer (`DEBUG` / `INFO`) + persistent log file.

---

## Tech Stack

| Layer | Stack |
| :--- | :--- |
| **Backend &amp; CLI** | Python 3.12+, FastAPI, Uvicorn, Pydantic v2, Typer, Rich, pywebview |
| **Manifest &amp; State** | Declarative `model-mapper.yaml`, local SHA-256 `size+mtime` cache &amp; Restore Point snapshots |
| **Frontend** | React 19, TypeScript 5, Tailwind CSS v4, `@xyflow/react`, Vite, Lucide Icons |
| **Verification** | Hugging Face Hub Xet / LFS pointer verification + streaming SHA-256 |
| **Storage Layer** | Native OS Hard Links, Directory Junctions &amp; Symlinks (0 B duplicated) |
| **Tooling** | `uv`, `bun`, `ruff`, `pytest`, `tsc` |

---

## Quick Start

```bash
# Clone from GitHub
git clone https://github.com/tanukura/tanukura-tools.git
cd model-mapper

# Install Python dependencies
uv sync --extra dev

# Launch the native Desktop GUI
uv run model-mapper

# Or launch in your browser
uv run model-mapper gui --browser

# CLI commands (share the exact same engine)
uv run model-mapper --help
uv run model-mapper init /path/to/Models
uv run model-mapper adapters
uv run model-mapper doctor
uv run model-mapper sync --dry-run
uv run model-mapper sync
uv run model-mapper restore list
```

---

## Using `model-mapper` (App Guide)

On first launch, pick or initialize your central **Model Vault** folder (e.g. `F:\MODELS` or `/mnt/models`). You can switch vaults anytime from the **Active Vault** button in the bottom-left sidebar.

### 1. Dashboard
High-level overview of your vault health and storage:
* **Disk Space Saved**: Tracks true bytes reclaimed from deleted duplicates plus duplication avoided when multiple apps share the same model (alongside total linked footprint).
* **Vault Footprint, Managed Links &amp; Connected Apps**: At-a-glance counts plus one-click buttons to **Open Vault**, inspect **`model-mapper.yaml`**, **Lock Masters Read-Only**, or jump to **Preview &amp; Sync**.

### 2. Vault Browser
Your searchable, hierarchical inventory of every model in the vault:
* **Hierarchy &amp; Grouping**: Browse by **Family › Version › Variant › Quant** (or switch to `Model`, `Quant`, `Task`, `Library`, or `Tree`), use **Expand / Collapse**, and open **HF Filters** to filter by task, library, license, language, MoE, or bit width.
* **Dot Matrix &amp; Legend**: Scan across the **`SHA-256`** column (green = 100% validated, yellow→orange = partial, red = 0%), blue **`FORMAT`** indicators (`Safetensors`, `GGUF`, `MLX`, `EXL2`), and color-coded **bit-width groups** (`32-bit` down to `1-bit`). Click any column header to lock a gold highlight down the table, or click **Quant Cols** to pin custom columns or view all 36 quants.
* **Xet / SHA-256, Bulk Verify &amp; Quarantine**: Click **Xet / SHA256** on any model to inspect Hugging Face pointers, search HF by exact title, run staged SHA-256 verification, or **Quarantine Old &amp; Download** a verified replacement in place (keeping all Node Map edges and Hard Links intact). Use **Bulk Verify SHA-256** to fast-fail validate your entire vault and manage quarantined models in `.quarantine/`.
* **Auto-Organize &amp; Quick Pin**: Click **Auto-Organize Vault** when loose files are detected, or **Pin Link** on any model to map it directly to a custom path.

### 3. Node Map
Visual one-to-many canvas for wiring models from your vault into applications:
* **Multi-Level Wiring**: Drag from a **Family** container to bulk-link all models in that family, or expand down to a specific **Version**, **Variant**, or individual **Quant / Safetensors** node (ideal for ComfyUI `diffusion_models`, `vae`, `text_encoders`, and `loras` slots).
* **Instant Zero-Copy Links**: With **Auto-Link** enabled, connecting a wire creates the Hard Link / Junction / Symlink immediately (0 B duplicated). Click any wire to disconnect and cleanly prune its managed link.

### 4. Applications
Connect and configure the AI apps installed on your machine:
* Use the **Quick-Add** bar (ComfyUI, LM Studio, Ollama, HF Cache, llama.cpp, vLLM, SGLang, SD WebUI, and 10+ more — plus **Custom App**) with automatic drive path detection.
* Edit app roots, toggle adapter options (such as ComfyUI's `extra_model_paths.yaml` preview or Ollama's Modelfile / blob adoption bridge), or enable/disable apps without losing your vault files.

### 5. Rules &amp; Links
Declarative automation rules and pinned overrides stored in `model-mapper.yaml`:
* **Mapping Rules**: Map whole vault categories via glob patterns (`**/*.gguf`) or whole-folder Junctions into an app's target folder.
* **Explicit Mappings**: Pin individual files or model bundles to exact paths (also populated automatically when you wire nodes in **Node Map**).

### 6. Discover &amp; Pull
Find existing models scattered across your drives and pull them into your central Vault:
* Choose **Smart Scan** (common AI app directories), **Full Drive Scan**, or **Custom Folders** to discover models and automatically detect installed AI apps.
* Review **Before → After** drive space projections and duplicate flags, then approve **Pull &amp; Link Back** to move models into your Vault, delete true duplicates, and leave transparent Hard Links / Junctions in the original app locations.

### 7. Sync Center
Safe, declarative diff-and-apply workflow for your manifest:
* Click **Preview Sync Plan** to see every pending Hard Link, Junction, Symlink, config edit, environment variable (`HF_HOME`, `OLLAMA_MODELS`), conflict, or stale-link prune before touching disk.
* Click **Apply Sync** to execute (an automatic **Restore Point** is created first, with a one-click **Revert This Sync** button right on the result).

### 8. Restore Points
Safety net for every bulk change made by `model-mapper`:
* Automatically created before every **Sync**, **Auto-Organize**, **Centralize**, **Env Var** change, **Quarantine**, or **HF Replacement** (and you can create manual snapshots anytime).
* Click **Inspect / Preview Revert** to dry-run the exact config restores, env var rollbacks, and file moves before clicking **Revert**.

### 9. Doctor &amp; Activity Log
* **Doctor**: Runs diagnostics for Windows Developer Mode, NTFS filesystem support, broken/drifted links, writable (unprotected) vault masters, and environment variables — with one-click fixes.
* **Activity Log** *(bottom-left drawer)*: Live console stream with `VERBOSE` (`DEBUG`) / `INFO` toggle, level filtering, and a persistent log file for troubleshooting.

---

## Development (Frontend)

```bash
cd frontend
bun install
bun run typecheck
bun run build   # Outputs bundle to src/model_mapper/web_dist/
```

---

## License

Copyright © 2026 **Tanukura**.

`model-mapper` is licensed under the **MIT License (`MIT`)** — see [LICENSE](LICENSE) for the full text.

* **Open Source &amp; Free to Use:** You are free to use, study, modify, and redistribute `model-mapper` under the permissive terms of the MIT License.
* **Contributing:** Pull requests are welcome — see [CONTRIBUTING.md](CONTRIBUTING.md) and our automated [CLA](CLA.md).

<div align="center">
  <sub>Crafted by <a href="https://github.com/tanukura"><strong>Tanukura</strong></a> · Part of the <strong>Bento v0.0.1</strong> Platform</sub>
</div>
