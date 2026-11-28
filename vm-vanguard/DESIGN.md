<div align="center">

<a href="https://github.com/tanukura">
  <img src="docs/assets/tanukura-bento-shield.svg" alt="Tanukura Bento Suite v0.0.1" width="280" />
</a>

# VM Vanguard — Ontology, Contracts &amp; Cross-Bento Architecture

<p>
  <a href="README.md"><img src="https://img.shields.io/badge/Back_to-README-18181B?style=flat" alt="Back to README" /></a>
  <a href="https://github.com/tanukura"><img src="https://img.shields.io/badge/Tanukura-Bento_v0.0.1-BA2F1D?style=flat" alt="Tanukura Bento v0.0.1" /></a>
</p>

</div>

---

## 1. Domain Ontology (`vm_vanguard.ontology`)

```mermaid
flowchart TB
    subgraph ONTOLOGY["VM Vanguard Domain Ontology"]
        LC["VmLifecycleClass<br/>• ephemeral (pydantic-ai-32hex)<br/>• persistent (tanukura-vm-slug)"]
        ARCH["VmWorkloadArchetype<br/>• agent_sandbox<br/>• durable_db<br/>• web_service<br/>• single_binary_k8s"]
        STATE["VmPowerState<br/>• created (0 MB RAM)<br/>• running (<= memory_mb)<br/>• paused<br/>• stopped (0 MB RAM, disk flushed)<br/>• destroyed"]
        K8S["K8sDistribution (Apache-2.0 CNCF)<br/>• k3s (github.com/k3s-io/k3s)<br/>• k0s (github.com/k0sproject/k0s)"]
        ACQ["BinaryAcquisitionMode<br/>• download_release (SHA-256 verified)<br/>• build_from_source (git clone + make)"]
    end

    LC --> ARCH
    ARCH --> STATE
    ARCH --> K8S
    K8S --> ACQ
```

---

## 2. MicroVM Lifecycle &amp; Model-RAM Reclamation State Machine

```mermaid
stateDiagram-v2
    [*] --> Created: VmSpec (ephemeral or persistent)
    Created --> Running: smolvm machine create + start
    Running --> Destroyed: ephemeral_vm_session exit (finally: delete_machine)
    Running --> Stopped: stop_vm() or cluster.busy auto-reclaim (sync + smolvm machine stop)
    Stopped --> Running: start_vm() or exec_in_vm() (wakes saved virtual disk, even after host reboot)
    Stopped --> Destroyed: destroy_vm(force_persistent=True)
    Destroyed --> [*]
```

---

## 3. Cross-Bento Event Bus Sequence (`pr-proctor` ↔ `vm-vanguard` ↔ `bento-hub`)

```mermaid
sequenceDiagram
    participant PP as pr-proctor (:8765)
    participant BUS as BentoEventBus (events.db WAL)
    participant VMV as vm-vanguard (:8775 / In-Process)
    participant SMOL as SmolvmCliBackend (smolvm)

    Note over PP,VMV: Scenario 1 — Untrusted PR Verification in Ephemeral MicroVM
    PP->>VMV: POST /api/vms/ephemeral/run (or in-process run_ephemeral)
    VMV->>SMOL: create & start pydantic-ai-<32hex> (network blocked)
    VMV->>BUS: publish("vm.provisioned", {lifecycle: "ephemeral"})
    SMOL-->>VMV: CommandResult(exit_code=0, stdout=...)
    VMV->>SMOL: delete --name pydantic-ai-<32hex> --force
    VMV->>BUS: publish("vm.destroyed", {freed_memory_mb: 512})

    Note over PP,VMV: Scenario 2 — Automatic Model-RAM Reclamation on cluster.busy
    PP->>BUS: publish("cluster.busy", {endpoint_id: "ep_spark_tp"})
    BUS->>VMV: POST /api/bento/events (matched "cluster.*")
    VMV->>SMOL: sync + smolvm machine stop (tanukura-vm-postgres, tanukura-vm-k3s)
    Note over SMOL: Virtual disks flushed to host storage; host RAM drops to 0 MB!
    VMV->>BUS: publish("vm.memory_reclaimed", {reclaimed_ram_mb: 2048})
```

---

## 4. Pydantic &amp; Pydantic AI Contract Compliance (`vm_vanguard.contracts` &amp; `runtime`)

- **`WorkspaceRefContract`:** Mirrors `pydantic_ai.workspaces.WorkspaceRef(provider='smol', id=...)` and converts via `.to_pydantic_ai_ref()`.
- **`SmolvmCliBackend`:** Inherits directly from `pydantic_ai.workspaces.WorkspaceBackend` and `SupportsCommands` when `pydantic_ai.workspaces` is installed, and implements `run()`, `working_dir()`, `start()`, `stop()`, `pause()`, `resume()`, `destroy()`, `read_text()`, `write_text()`, `read_bytes()`, `write_bytes()`, `exists()`, `make_dir()`, and `remove()`.
- **Stdin-Piped Execution &amp; 10 MiB Cap:** Every guest command is piped over `smolvm machine exec --interactive -- /bin/sh -s` stdin so environment variables and arguments never leak into host process listings (`ps` / Windows 32,767-character command line limit), and output is hard-capped at 10 MiB (`WorkspaceOutputLimitError`).
