<div align="center">

<a href="https://github.com/tanukura">
  <img src="docs/assets/tanukura-bento-shield.svg" alt="Tanukura Bento Suite v0.0.1" width="328" />
</a>

<br />

# VM Vanguard (`vm-vanguard`)

**Hardware-Isolated SmolVM MicroVM Orchestrator, Pydantic AI `SmolvmCliBackend` Runtime, Apache-2.0 Single-Binary K8s (`k3s` / `k0s`) &amp; Model-RAM Reclamation Engine**

<p>
  <a href="https://github.com/tanukura"><img src="https://img.shields.io/badge/Tanukura-Bento_v0.0.1-BA2F1D?style=flat" alt="Tanukura Bento v0.0.1" /></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/License-AGPL--3.0--only-0EA5E9?style=flat" alt="License AGPL-3.0-only" /></a>
  <a href="DESIGN.md"><img src="https://img.shields.io/badge/Docs-DESIGN.md-10B981?style=flat" alt="System Design" /></a>
  <img src="https://img.shields.io/badge/Bento_Port-8775_(Optional)-7C3AED?style=flat" alt="Bento Port 8775" />
</p>

<p>
  <img src="https://img.shields.io/badge/Python-3.12+-3776AB?style=flat&logo=python&logoColor=white" alt="Python 3.12+" />
  <img src="https://img.shields.io/badge/Pydantic_AI-SmolvmCliBackend-E92063?style=flat&logo=pydantic&logoColor=white" alt="Pydantic AI SmolvmCliBackend" />
  <img src="https://img.shields.io/badge/MicroVM-SmolVM_(WHPX_%2F_KVM_%2F_HVF)-10B981?style=flat&logo=linux&logoColor=white" alt="SmolVM" />
  <img src="https://img.shields.io/badge/Kubernetes-CNCF_K3s_%2F_K0s_(Apache--2.0)-326CE5?style=flat&logo=kubernetes&logoColor=white" alt="CNCF K3s / K0s" />
  <img src="https://img.shields.io/badge/SQLite-WAL_State_%2B_Event_Bus-003B57?style=flat&logo=sqlite&logoColor=white" alt="SQLite WAL" />
</p>

<p>
  <em>
    Hardware-isolated microVMs that cost <strong>0 MB of RAM</strong> when stoppedâ€”giving you ephemeral untrusted agent sandboxes,
    reboot-surviving persistent databases, web services, and source-buildable single-binary Kubernetes without Docker Desktop bloat Â·
    Part of the <a href="https://github.com/tanukura"><strong>Tanukura Bento</strong></a> local-first AI developer platform.
  </em>
</p>

</div>

---

## Overview

**VM Vanguard** (`vm-vanguard` / `vvanguard`) is the virtualization and sandboxed-compute Bento of the **Tanukura** ecosystem. Built natively on **`SmolvmCliBackend`** (100% wire- and contract-compliant with **`pydantic`** and **`pydantic-ai`** `WorkspaceBackend` / `WorkspaceRef`), it replaces heavy 3â€“4 GB Docker Desktop background daemons with on-demand hardware microVMs:

1. **Ephemeral MicroVMs for Untrusted Agent Runs (`VmLifecycleClass.EPHEMERAL`):**
   - Boots a fresh `pydantic-ai-<32hex>` microVM with its own Linux kernel, blocked network egress by default, and a 10 MiB stdout/stderr cap.
   - Automatically destroys the VM and its virtual disk in `finally:` as soon as the command or `ephemeral_vm_session` exits.
2. **Named Reboot-Surviving Persistent VMs (`VmLifecycleClass.PERSISTENT`):**
   - Provisions durable `tanukura-vm-<slug>` machines for **databases** (`postgres:16-alpine`, Redis, Qdrant), **web services**, or **Kubernetes nodes**.
   - Calling `stop` runs `sync` inside the guest and halts the microVM, flushing its virtual disk to host storage and **dropping its host RAM consumption to 0 MB** so your local LLM models have maximum memory. Even after a full host OS reboot, `start` wakes the exact machine state back up in under a second.
3. **100% Open-Source (Apache-2.0, CNCF) Single-Binary Kubernetes (`k3s` &amp; `k0s`):**
   - Both **[K3s](https://github.com/k3s-io/k3s)** and **[K0s](https://github.com/k0sproject/k0s)** are vendor-neutral **Cloud Native Computing Foundation (CNCF)** projects licensed under **Apache-2.0**.
   - `SingleBinaryK8sSpec` supports two explicit `BinaryAcquisitionMode` paths:
     - **`download_release` (Fast Path):** Downloads the official signed single binary from GitHub Releases and verifies its SHA-256 digest.
     - **`build_from_source` (Sovereign Path):** Clones the upstream Apache-2.0 Git repository (`github.com/k3s-io/k3s` or `github.com/k0sproject/k0s`) at a pinned tag inside the microVM and compiles the single binary from source (`go build` / `make`).
4. **Automatic Cross-Bento Model-RAM Reclamation (`vm.memory_reclaimed`):**
   - Connects to `tanukura-bento-suite` (`BentoRegistry` + `BentoEventBus`). When **`pr-proctor`** broadcasts `cluster.busy` (or when an agent calls `vm_reclaim_model_ram`), VM Vanguard automatically stops yieldable persistent VMs (`auto_stop_on_cluster_busy=True`), flushing their disks so zero data is lost while freeing 100% of their RAM for local model weights and KV cache.

> For the complete VM ontology, Mermaid state machines, cross-Bento Event Bus sequence diagrams, and Pydantic AI contracts, see **[DESIGN.md](DESIGN.md)**.

---

## Tanukura Â· Bento Platform Synergy (`v0.0.1`)

| Sibling Bento | Port | How `vm-vanguard` Connects |
| :--- | :---: | :--- |
| **`bento-hub`** | `8760` | Registers on `registry.json` (`:8775` when serving), streams `vm.*` events to `events.db`, and resolves `sig_seed_002` (`SandboxPort`). |
| **`model-mapper`** | `8761` | Subscribes to `model.verified` / `model.mapped` and exposes `/api/vms/memory/reclaim` so large local models can reclaim VM RAM on demand. |
| **`pr-proctor`** | `8765` | Subscribes to `cluster.busy` to auto-stop background VMs during interactive GPU runs, and provides `/api/vms/ephemeral/run` for isolated PR verification. |
| **`stream-steward`** | `8770` | Subscribes to `stream.drift_detected` to test upstream wrapper sync worktrees inside clean microVM kernels. |
| **`tanukura-tools`** | *Zero-Port* | Exports `vm_vanguard.get_toolset()` (`FunctionToolset`), `SmolvmCliBackend`, `bento.vm_vanguard` Code Puppy UC tool, and visual Fleet &amp; Model-RAM Topology Card PNGs. |

---

## CLI Quick Start (`vm-vanguard` / `vvanguard`)

### 1. Make `vm-vanguard` &amp; `vvanguard` runnable from any directory (e.g. `PS F:\>`)
```powershell
# Install globally onto your PATH (~/.local/bin) as an editable uv tool (one-time setup):
uv tool install --python 3.13 --editable "<path-to-tanukura-tools>\vm-vanguard" --force

# Or run from any folder without global install using --project:
uv run --project "<path-to-tanukura-tools>" vvanguard ontology
```

### 2. Core CLI Commands (Zero-Port, Zero-Daemon In-Process)
```powershell
# Inspect the VM Vanguard ontology & 7 governing standards (or use full name `vm-vanguard`)
vvanguard ontology

# Boot an ephemeral pydantic-ai-<32hex> microVM, run an untrusted command, and auto-destroy on exit
vvanguard ephemeral "python3 -c 'print(6 * 7)'"

# Provision named reboot-surviving persistent VMs for durable DBs, web services, or single-binary K8s
vvanguard provision postgres --preset postgres
vvanguard provision k3s-node --preset k3s

# Bootstrap Apache-2.0 CNCF single-binary K8s via verified release binary or source compilation
vvanguard k8s k3s-node --distro k3s --mode download_release
vvanguard k8s k3s-node --distro k3s --mode build_from_source

# Stop yieldable VMs (flushing virtual disks to storage) to drop VM RAM to 0 MB for local LLM models
vvanguard reclaim --reason "loading-qwen3.5-32b"

# Install into Code Puppy Universal Constructor (`bento.vm_vanguard`)
vvanguard install-puppy

# Optional: Launch the FastAPI Bento Control Plane on port 8775 for live HTTP push across Bentos
vvanguard serve --port 8775
```

---

## License

GNU Affero General Public License v3.0 only ([`AGPL-3.0-only`](LICENSE)).

<div align="center">
  <sub>Crafted by <a href="https://github.com/tanukura"><strong>Tanukura</strong></a> Â· Part of the <strong>Bento v0.0.1</strong> Platform Â· <a href="DESIGN.md">Architecture &amp; Design</a></sub>
</div>
