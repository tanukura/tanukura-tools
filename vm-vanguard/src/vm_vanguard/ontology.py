"""Ontology and governing specifications for Tanukura VM Vanguard (`vm-vanguard`).

Defines the canonical taxonomy of microVM lifecycles, workload archetypes, power states,
execution targets, and 100% open-source Apache-2.0 single-binary Kubernetes distributions
(`k3s` and `k0s`) that can be either built from source inside an isolated builder microVM
or downloaded from verified release binaries.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from enum import StrEnum
from typing import Any


class VmLifecycleClass(StrEnum):
    """Canonical lifecycle durability classes for microVMs."""

    EPHEMERAL = "ephemeral"
    """Short-lived microVM (`pydantic-ai-<32hex>`) for untrusted agent execution; auto-destroyed on exit."""

    PERSISTENT = "persistent"
    """Named durable microVM (`tanukura-vm-<slug>`) whose virtual disk survives process exits and host reboots."""


class VmWorkloadArchetype(StrEnum):
    """Canonical workload archetypes hosted inside a VM Vanguard microVM."""

    AGENT_SANDBOX = "agent_sandbox"
    """Untrusted agent shell/code execution, PR test reproduction, or isolated git worktree verification."""

    DURABLE_DB = "durable_db"
    """Persistent database service (PostgreSQL, Redis, SQLite/Litestream, Qdrant/pgvector) with disk flush on stop."""

    WEB_SERVICE = "web_service"
    """Persistent web application, API microservice, or background worker with explicit port forwards."""

    SINGLE_BINARY_K8S = "single_binary_k8s"
    """Lightweight CNCF-compliant single-binary Kubernetes control plane + node (`k3s` or `k0s`) inside a persistent VM."""


class VmPowerState(StrEnum):
    """Power and memory allocation states of a microVM."""

    CREATED = "created"
    """Recorded in hypervisor metadata and SQLite WAL, not yet booted (0 MB host RAM)."""

    RUNNING = "running"
    """Actively booted guest kernel consuming up to `memory_mb` host RAM."""

    PAUSED = "paused"
    """Guest vCPUs paused by hypervisor."""

    STOPPED = "stopped"
    """Cleanly halted with virtual disk flushed to host storage; consumes 0 MB host RAM and survives host reboots."""

    DESTROYED = "destroyed"
    """Permanently deleted along with its virtual disk."""

    UNAVAILABLE = "unavailable"
    """Hypervisor or VM could not be reached."""


class VmExecutionTarget(StrEnum):
    """Where the `smolvm` CLI runtime executes commands."""

    NATIVE_CLI = "native_cli"
    """Direct `smolvm` / `smolvm.exe` binary on host PATH (Windows Hypervisor Platform, macOS HVF, Linux KVM)."""

    WSL2_KVM = "wsl2_kvm"
    """`smolvm` binary invoked inside WSL2 Linux with `/dev/kvm` hardware virtualization."""

    DRY_RUN_SIMULATOR = "dry_run_simulator"
    """Deterministic in-process contract simulator for tests, CI, and offline schema verification."""


class K8sDistribution(StrEnum):
    """100% open-source, CNCF-governed, Apache-2.0 licensed single-binary Kubernetes distributions."""

    K3S = "k3s"
    """CNCF Sandbox project (`github.com/k3s-io/k3s`, Apache-2.0 License). Single Go+C binary bundling containerd, runc, flannel, CoreDNS, and kine/SQLite."""

    K0S = "k0s"
    """CNCF Sandbox project (`github.com/k0sproject/k0s`, Apache-2.0 License). Zero-dependency single-binary Kubernetes control plane and worker."""


class BinaryAcquisitionMode(StrEnum):
    """How single-binary orchestrators (`k3s` / `k0s`) are obtained inside a persistent microVM."""

    DOWNLOAD_RELEASE = "download_release"
    """Fast path: download the official release binary and verify its SHA-256 digest against published checksums."""

    BUILD_FROM_SOURCE = "build_from_source"
    """Sovereign path: clone the upstream Apache-2.0 Git repository at a pinned tag/commit and compile the single binary from source inside an isolated builder VM."""


@dataclass(frozen=True)
class VmStandardSpec:
    """Normative specification governing VM Vanguard virtualization, OCI images, and Pydantic AI workspaces."""

    standard_id: str
    title: str
    organizing_body: str
    spec_version: str
    spec_url: str
    license_spdx: str
    purpose: str
    key_invariants: tuple[str, ...]

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["key_invariants"] = list(self.key_invariants)
        return data


VM_STANDARDS_REGISTRY: dict[str, VmStandardSpec] = {
    "PYDANTIC_AI_WORKSPACE": VmStandardSpec(
        standard_id="PYDANTIC_AI_WORKSPACE",
        title="Pydantic AI Workspace & SmolvmCliBackend Contract",
        organizing_body="Pydantic (`pydantic-ai` / `pydantic-ai-harness`)",
        spec_version="0.1.0",
        spec_url="https://ai.pydantic.dev/",
        license_spdx="MIT",
        purpose="Serializable WorkspaceRef(provider='smol', id=...) and SupportsCommands protocol for ephemeral and persistent microVMs.",
        key_invariants=(
            "Ephemeral VMs use `pydantic-ai-<32hex>` naming for 100% compatibility with `pydantic_ai_harness._smolvm_cli.NAME`.",
            "Named persistent VMs use `tanukura-vm-<slug>` naming and never auto-delete on run exit.",
            "Commands execute via `smolvm machine exec --interactive -- /bin/sh -s` stdin pipe so secrets and long args never appear in host process tables.",
            "Combined stdout+stderr is hard-capped at 10 MiB (`10_485_760` bytes) to prevent host memory exhaustion.",
        ),
    ),
    "SMOLVM_MICROVM": VmStandardSpec(
        standard_id="SMOLVM_MICROVM",
        title="SmolVM Hardware-Isolated MicroVM Runtime",
        organizing_body="Smol Machines (`smol-machines/smolvm`)",
        spec_version="1.36+",
        spec_url="https://github.com/smol-machines/smolvm",
        license_spdx="Apache-2.0",
        purpose="Daemonless hardware-virtualized microVMs (WHPX on Windows, HVF on macOS, KVM on Linux) with dedicated guest kernel and persistent virtual disk.",
        key_invariants=(
            "Zero background daemon: 0 MB host RAM consumed when microVMs are in `stopped` state.",
            "`smolvm machine stop` flushes the guest virtual disk to host storage so state survives host OS reboots.",
            "Network egress defaults to blocked (`--net` omitted) for untrusted ephemeral runs unless explicitly enabled.",
            "Binary lookup inspects only absolute directories on PATH (never the current working directory on Windows).",
        ),
    ),
    "OCI_IMAGE_RUNTIME": VmStandardSpec(
        standard_id="OCI_IMAGE_RUNTIME",
        title="Open Container Initiative (OCI) Image & Runtime Specification",
        organizing_body="Linux Foundation / Open Container Initiative (OCI)",
        spec_version="1.1.0",
        spec_url="https://opencontainers.org/",
        license_spdx="Apache-2.0",
        purpose="Standardized root filesystem images (`python:3.13-slim`, `postgres:16-alpine`, `alpine:3.20`) booted directly inside microVMs without Docker Desktop.",
        key_invariants=(
            "Images must provide a POSIX `/bin/sh` and standard coreutils/BusyBox file utilities.",
            "Production persistent VMs can pin immutable OCI digests (`image@sha256:...`).",
        ),
    ),
    "CNCF_K3S_SINGLE_BINARY": VmStandardSpec(
        standard_id="CNCF_K3S_SINGLE_BINARY",
        title="CNCF K3s Lightweight Single-Binary Kubernetes",
        organizing_body="Cloud Native Computing Foundation (CNCF)",
        spec_version="v1.31+",
        spec_url="https://github.com/k3s-io/k3s",
        license_spdx="Apache-2.0",
        purpose="100% open-source, vendor-neutral CNCF Kubernetes compiled into a single binary (~70 MB) bundling containerd, runc, flannel, CoreDNS, and SQLite/kine.",
        key_invariants=(
            "Licensed under Apache-2.0 under CNCF governance; zero proprietary lock-in.",
            "Can be compiled from source (`git clone https://github.com/k3s-io/k3s && make`) inside a builder microVM or downloaded from official GitHub Releases with SHA-256 verification.",
            "Runs inside a single persistent `smolvm` microVM (~512-1536 MB RAM) and drops to 0 MB host RAM when the VM is stopped.",
        ),
    ),
    "CNCF_K0S_SINGLE_BINARY": VmStandardSpec(
        standard_id="CNCF_K0S_SINGLE_BINARY",
        title="CNCF K0s Zero-Friction Single-Binary Kubernetes",
        organizing_body="Cloud Native Computing Foundation (CNCF)",
        spec_version="v1.31+",
        spec_url="https://github.com/k0sproject/k0s",
        license_spdx="Apache-2.0",
        purpose="Alternative 100% open-source Apache-2.0 single-binary Kubernetes distribution with zero host OS dependencies.",
        key_invariants=(
            "Licensed under Apache-2.0; single self-contained binary with embedded container runtime.",
            "Supports both source compilation (`make build`) and verified release binary acquisition.",
        ),
    ),
    "VIRTIO_1_2": VmStandardSpec(
        standard_id="VIRTIO_1_2",
        title="OASIS Virtual I/O Device (VIRTIO) v1.2",
        organizing_body="OASIS Open",
        spec_version="1.2",
        spec_url="https://docs.oasis-open.org/virtio/virtio/v1.2/virtio-v1.2.html",
        license_spdx="BSD-3-Clause",
        purpose="Paravirtualized block, network, console, and filesystem transport between host hypervisor and microVM guest kernel.",
        key_invariants=(
            "Guest block devices flush dirty pages on clean ACPI/hypervisor stop (`sync` + `smolvm machine stop`).",
            "Host environment variables and filesystem paths remain strictly isolated from the guest unless explicitly passed.",
        ),
    ),
    "TANUKURA_BENTO_MESH": VmStandardSpec(
        standard_id="TANUKURA_BENTO_MESH",
        title="Tanukura Bento Inter-App Discovery, RPC & Event Bus Protocol",
        organizing_body="Tanukura Platform Core (`tanukura-bento-suite`)",
        spec_version="0.0.1",
        spec_url="https://github.com/tanukura",
        license_spdx="AGPL-3.0-only",
        purpose="Connects VM Vanguard (`:8775`) to `bento-hub` (`:8760`), `model-mapper` (`:8761`), `pr-proctor` (`:8765`), and `stream-steward` (`:8770`).",
        key_invariants=(
            "Emits `vm.provisioned`, `vm.started`, `vm.stopped`, `vm.destroyed`, `vm.command_executed`, `vm.k8s_ready`, and `vm.memory_reclaimed` to SQLite WAL `events.db`.",
            "Reacts to `cluster.busy` from `pr-proctor` by stopping auto-yieldable VMs to reclaim RAM for local LLM models.",
            "Degrades gracefully (fail-open) to 100% standalone operation when no sibling Bento boxes are running.",
        ),
    ),
}


def get_standard_spec(standard_id: str) -> VmStandardSpec | None:
    """Return a governing VM Vanguard standard specification by ID (case-insensitive)."""
    key = standard_id.strip().upper()
    return VM_STANDARDS_REGISTRY.get(key)


def list_standards() -> list[dict[str, Any]]:
    """Return all governing standards in deterministic order."""
    return [spec.to_dict() for _, spec in sorted(VM_STANDARDS_REGISTRY.items())]
