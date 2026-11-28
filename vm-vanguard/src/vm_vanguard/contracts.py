"""Pydantic v2 and Pydantic AI compliant contracts for Tanukura VM Vanguard (`vm-vanguard`).

All contracts enforce strict Pydantic v2 validation and interoperate seamlessly with:
- `pydantic_ai.workspaces.WorkspaceRef(provider='smol', id=...)`
- `pydantic_ai.workspaces.CommandResult`
- `tanukura_bento.manifest.BentoAppManifest` and `BentoEvent`
"""

from __future__ import annotations

import re
import shlex
import uuid
from datetime import UTC, datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from vm_vanguard.ontology import (
    BinaryAcquisitionMode,
    K8sDistribution,
    VmExecutionTarget,
    VmLifecycleClass,
    VmPowerState,
    VmWorkloadArchetype,
)

# 100% compatible with `pydantic_ai_harness._smolvm_cli.NAME` for ephemeral VMs:
EPHEMERAL_NAME_PREFIX = "pydantic-ai-"
EPHEMERAL_NAME_RE = re.compile(rf"^{EPHEMERAL_NAME_PREFIX}[0-9a-f]{{32}}$")

# Canonical prefix for named reboot-surviving persistent VMs across Tanukura:
PERSISTENT_NAME_PREFIX = "tanukura-vm-"
PERSISTENT_NAME_RE = re.compile(rf"^{PERSISTENT_NAME_PREFIX}[a-z0-9][a-z0-9_-]{{1,48}}$")


def utc_now_iso() -> str:
    """Return current UTC timestamp in ISO-8601 format."""
    return datetime.now(UTC).isoformat()


def make_ephemeral_vm_id() -> str:
    """Generate a Pydantic AI compliant ephemeral VM name (`pydantic-ai-<32hex>`)."""
    return f"{EPHEMERAL_NAME_PREFIX}{uuid.uuid4().hex}"


def normalize_persistent_vm_id(name_or_slug: str) -> str:
    """Normalize a user slug (e.g. 'postgres' or 'tanukura-vm-postgres') into a valid persistent VM ID."""
    cleaned = name_or_slug.strip().lower()
    if cleaned.startswith(PERSISTENT_NAME_PREFIX):
        candidate = cleaned
    else:
        slug = re.sub(r"[^a-z0-9_-]+", "-", cleaned).strip("-_")
        if len(slug) < 2:
            slug = f"box-{slug or 'default'}"
        candidate = f"{PERSISTENT_NAME_PREFIX}{slug[:48]}"
    if PERSISTENT_NAME_RE.fullmatch(candidate) is None:
        raise ValueError(
            f"Invalid persistent VM identifier {name_or_slug!r}; expected slug matching {PERSISTENT_NAME_RE.pattern}"
        )
    return candidate


def is_valid_vm_id(vm_id: str) -> bool:
    """Return True if `vm_id` is a valid VM Vanguard ephemeral or persistent machine name."""
    return bool(EPHEMERAL_NAME_RE.fullmatch(vm_id) or PERSISTENT_NAME_RE.fullmatch(vm_id))


class WorkspaceRefContract(BaseModel):
    """Pydantic v2 contract matching `pydantic_ai.workspaces.WorkspaceRef(provider='smol', id=...)`."""

    model_config = ConfigDict(extra="forbid")

    provider: Literal["smol"] = "smol"
    id: str

    @field_validator("id")
    @classmethod
    def _validate_id(cls, value: str) -> str:
        if not is_valid_vm_id(value):
            raise ValueError(
                f"WorkspaceRef id {value!r} must match either {EPHEMERAL_NAME_PREFIX}<32hex> "
                f"or {PERSISTENT_NAME_PREFIX}<slug>."
            )
        return value

    def to_pydantic_ai_ref(self) -> Any:
        """Convert to `pydantic_ai.workspaces.WorkspaceRef` when `pydantic_ai.workspaces` is available."""
        try:
            from pydantic_ai.workspaces import WorkspaceRef

            return WorkspaceRef(provider=self.provider, id=self.id)
        except ImportError:
            return self

    @classmethod
    def from_any_ref(cls, ref: Any) -> WorkspaceRefContract:
        """Accept either a `pydantic_ai.workspaces.WorkspaceRef`, dict, string ID, or `WorkspaceRefContract`."""
        if isinstance(ref, cls):
            return ref
        if isinstance(ref, str):
            return cls(provider="smol", id=ref)
        if isinstance(ref, dict):
            return cls(provider=ref.get("provider", "smol"), id=str(ref["id"]))
        provider = getattr(ref, "provider", "smol")
        vm_id = getattr(ref, "id", None)
        if provider != "smol" or not isinstance(vm_id, str):
            raise ValueError(f"Expected WorkspaceRef with provider='smol', got {ref!r}")
        return cls(provider="smol", id=vm_id)


class CommandResultContract(BaseModel):
    """Pydantic v2 contract matching `pydantic_ai.workspaces.CommandResult`."""

    model_config = ConfigDict(extra="forbid")

    exit_code: int
    stdout: str = ""
    stderr: str = ""

    def to_pydantic_ai_result(self) -> Any:
        """Convert to `pydantic_ai.workspaces.CommandResult` when available."""
        try:
            from pydantic_ai.workspaces import CommandResult

            return CommandResult(exit_code=self.exit_code, stdout=self.stdout, stderr=self.stderr)
        except ImportError:
            return self


class VmResourcePolicy(BaseModel):
    """Resource ceiling and model-friendly memory reclamation policy for a microVM."""

    model_config = ConfigDict(extra="forbid")

    cpus: int = Field(default=1, ge=1, le=32, description="Allocated guest vCPUs.")
    memory_mb: int = Field(
        default=512,
        ge=128,
        le=65536,
        description="Maximum guest RAM in MiB while running (drops to 0 MiB when stopped).",
    )
    disk_gb: int = Field(default=8, ge=1, le=512, description="Sparse virtual disk size in GiB.")
    allow_internet_access: bool = Field(
        default=False,
        description="Whether outbound network egress (`--net`) is enabled. Defaults to False for untrusted sandboxes.",
    )
    auto_stop_on_cluster_busy: bool = Field(
        default=True,
        description="If True, automatically stop this VM and flush its disk to reclaim RAM when `cluster.busy` fires or model RAM is requested.",
    )


class VmPortForward(BaseModel):
    """Explicit localhost-to-guest port forward mapping."""

    model_config = ConfigDict(extra="forbid")

    host_port: int = Field(ge=1024, le=65535)
    guest_port: int = Field(ge=1, le=65535)
    protocol: Literal["tcp", "udp"] = "tcp"
    description: str = ""


class SingleBinaryK8sSpec(BaseModel):
    """Contract for bootstrapping a 100% open-source Apache-2.0 single-binary Kubernetes node inside a persistent VM.

    Supports both:
    - `BinaryAcquisitionMode.DOWNLOAD_RELEASE`: Downloads the official verified release binary (`k3s` or `k0s`) + checks SHA-256.
    - `BinaryAcquisitionMode.BUILD_FROM_SOURCE`: Clones the Apache-2.0 upstream Git repo (`github.com/k3s-io/k3s` or `github.com/k0sproject/k0s`)
      at a pinned tag and compiles the single binary from source inside the microVM.
    """

    model_config = ConfigDict(extra="forbid")

    distro: K8sDistribution = K8sDistribution.K3S
    version: str = Field(default="v1.31.4+k3s1", description="Pinned release tag or git ref.")
    acquisition_mode: BinaryAcquisitionMode = BinaryAcquisitionMode.DOWNLOAD_RELEASE
    source_repo_url: str = Field(
        default="https://github.com/k3s-io/k3s.git",
        description="Upstream Apache-2.0 Git repository used when acquisition_mode='build_from_source'.",
    )
    expected_sha256: str = Field(
        default="",
        description="Optional explicit SHA-256 hex digest to verify the downloaded or built binary against.",
    )
    disable_components: list[str] = Field(
        default_factory=lambda: ["traefik", "servicelb", "metrics-server"],
        description="Heavy add-ons disabled by default to keep the single-binary K8s footprint under ~380 MiB RAM.",
    )
    extra_server_args: list[str] = Field(default_factory=list)
    kubeconfig_guest_path: str = "/etc/rancher/k3s/k3s.yaml"

    def generate_bootstrap_script(self) -> str:
        """Produce a deterministic, POSIX `/bin/sh` bootstrap script for either downloading or source-building the single binary."""
        ver_q = shlex.quote(self.version)
        repo_q = shlex.quote(self.source_repo_url)
        bin_name = "k3s" if self.distro == K8sDistribution.K3S else "k0s"
        bin_dest = f"/usr/local/bin/{bin_name}"

        lines: list[str] = [
            "set -eu",
            "ARCH=$(uname -m)",
            'case "$ARCH" in x86_64|amd64) BARCH="amd64" ;; aarch64|arm64) BARCH="arm64" ;; *) BARCH="amd64" ;; esac',
            "mkdir -p /usr/local/bin /var/log/tanukura-k8s",
        ]

        if self.acquisition_mode == BinaryAcquisitionMode.BUILD_FROM_SOURCE:
            lines.extend(
                [
                    f"echo '[vm-vanguard] Building {bin_name} ({self.version}) from Apache-2.0 source ({self.source_repo_url})...'",
                    "mkdir -p /tmp/k8s-src && cd /tmp/k8s-src",
                    f"if [ ! -d repo ]; then git clone --depth 1 --branch {ver_q} {repo_q} repo; fi",
                    "cd repo",
                    (
                        f"if [ '{bin_name}' = 'k3s' ]; then "
                        "mkdir -p bin && go build -trimpath -ldflags='-s -w' -o bin/k3s ./cmd/server/main.go && cp bin/k3s /usr/local/bin/k3s; "
                        "else "
                        "make build && cp k0s /usr/local/bin/k0s; "
                        "fi"
                    ),
                    f"chmod +x {bin_dest}",
                ]
            )
        else:
            if self.distro == K8sDistribution.K3S:
                lines.extend(
                    [
                        f"echo '[vm-vanguard] Downloading official CNCF Apache-2.0 k3s single binary ({self.version})...'",
                        f'REL_URL="https://github.com/k3s-io/k3s/releases/download/{self.version}/k3s"',
                        f'SUM_URL="https://github.com/k3s-io/k3s/releases/download/{self.version}/sha256sum-$BARCH.txt"',
                        f'if [ "$BARCH" = "arm64" ]; then REL_URL="https://github.com/k3s-io/k3s/releases/download/{self.version}/k3s-arm64"; fi',
                        f'curl -fsSL "$REL_URL" -o {bin_dest} || wget -qO {bin_dest} "$REL_URL"',
                        f"chmod +x {bin_dest}",
                    ]
                )
            else:
                lines.extend(
                    [
                        f"echo '[vm-vanguard] Downloading official CNCF Apache-2.0 k0s single binary ({self.version})...'",
                        f'REL_URL="https://github.com/k0sproject/k0s/releases/download/{self.version}/k0s-{self.version}-$BARCH"',
                        f'curl -fsSL "$REL_URL" -o {bin_dest} || wget -qO {bin_dest} "$REL_URL"',
                        f"chmod +x {bin_dest}",
                    ]
                )

        if self.expected_sha256.strip():
            exp_q = shlex.quote(self.expected_sha256.strip().lower())
            lines.append(f'echo "{exp_q}  {bin_dest}" | sha256sum -c -')

        lines.append(f"sha256sum {bin_dest} > /var/log/tanukura-k8s/{bin_name}.sha256")

        if self.distro == K8sDistribution.K3S:
            disable_flags = " ".join(f"--disable={shlex.quote(c)}" for c in self.disable_components)
            extra_flags = " ".join(shlex.quote(a) for a in self.extra_server_args)
            lines.append(
                f"nohup {bin_dest} server --write-kubeconfig-mode=644 {disable_flags} {extra_flags} "
                ">/var/log/tanukura-k8s/k3s.log 2>&1 </dev/null &"
            )
            lines.append(f"echo '[vm-vanguard] k3s single-binary server started; kubeconfig at {self.kubeconfig_guest_path}'")
        else:
            extra_flags = " ".join(shlex.quote(a) for a in self.extra_server_args)
            lines.append(
                f"nohup {bin_dest} controller --single {extra_flags} "
                ">/var/log/tanukura-k8s/k0s.log 2>&1 </dev/null &"
            )
            lines.append("echo '[vm-vanguard] k0s single-binary controller+worker started'")

        return "\n".join(lines)


class VmSpec(BaseModel):
    """Input specification for creating or provisioning an ephemeral or persistent microVM."""

    model_config = ConfigDict(extra="forbid")

    name: str = Field(
        default="",
        description="Logical slug for persistent VMs (e.g. 'postgres', 'web-api', 'k3s-node'). Leave empty for auto-named ephemeral VMs.",
    )
    lifecycle: VmLifecycleClass = VmLifecycleClass.EPHEMERAL
    archetype: VmWorkloadArchetype = VmWorkloadArchetype.AGENT_SANDBOX
    image: str = Field(
        default="python:3.13-alpine",
        description="OCI image to boot inside the microVM (e.g. 'python:3.13-alpine', 'postgres:16-alpine', 'alpine:3.20').",
    )
    working_dir: str = "/workspace"
    env: dict[str, str] = Field(default_factory=dict)
    resources: VmResourcePolicy = Field(default_factory=VmResourcePolicy)
    ports: list[VmPortForward] = Field(default_factory=list)
    k8s_spec: SingleBinaryK8sSpec | None = None
    owner_bento: str = Field(
        default="vm-vanguard",
        description="Bento app or agent requesting this VM (e.g. 'code-puppy', 'pr-proctor', 'stream-steward', 'model-mapper').",
    )
    correlation_id: str = ""
    notes: str = ""

    def resolve_vm_id(self) -> str:
        """Compute the canonical hypervisor VM ID based on lifecycle class."""
        if self.lifecycle == VmLifecycleClass.EPHEMERAL:
            if self.name and EPHEMERAL_NAME_RE.fullmatch(self.name):
                return self.name
            return make_ephemeral_vm_id()
        return normalize_persistent_vm_id(self.name or self.archetype.value)


class VmRecord(BaseModel):
    """Durable state record for a microVM managed by VM Vanguard."""

    model_config = ConfigDict(extra="forbid")

    vm_id: str
    name: str
    lifecycle: VmLifecycleClass
    archetype: VmWorkloadArchetype
    state: VmPowerState = VmPowerState.CREATED
    target: VmExecutionTarget = VmExecutionTarget.NATIVE_CLI
    image: str = "python:3.13-alpine"
    working_dir: str = "/workspace"
    env: dict[str, str] = Field(default_factory=dict)
    resources: VmResourcePolicy = Field(default_factory=VmResourcePolicy)
    ports: list[VmPortForward] = Field(default_factory=list)
    k8s_spec: SingleBinaryK8sSpec | None = None
    owner_bento: str = "vm-vanguard"
    correlation_id: str = ""
    notes: str = ""
    workspace_ref: WorkspaceRefContract
    k8s_bootstrapped: bool = False
    last_exit_code: int | None = None
    created_at: str = Field(default_factory=utc_now_iso)
    updated_at: str = Field(default_factory=utc_now_iso)
    last_command_at: str = ""
    stopped_at: str = ""

    @property
    def active_ram_mb(self) -> int:
        """Host RAM currently consumed by this VM (0 MiB when stopped/created/destroyed)."""
        if self.state == VmPowerState.RUNNING:
            return self.resources.memory_mb
        return 0


class VmExecutionReport(BaseModel):
    """Structured report returned after executing a command inside an ephemeral or persistent microVM."""

    model_config = ConfigDict(extra="forbid")

    vm_id: str
    lifecycle: VmLifecycleClass
    archetype: VmWorkloadArchetype
    target: VmExecutionTarget
    state_after: VmPowerState
    destroyed_on_exit: bool
    command: list[str]
    exit_code: int
    stdout: str
    stderr: str
    duration_ms: float
    memory_allocated_mb: int
    memory_freed_mb: int
    workspace_ref: WorkspaceRefContract
    bento_events_emitted: list[str] = Field(default_factory=list)
    timestamp: str = Field(default_factory=utc_now_iso)


class VmMemoryBudgetReport(BaseModel):
    """Cross-Bento RAM budget report showing memory used by active VMs vs. freed for local LLM models."""

    model_config = ConfigDict(extra="forbid")

    running_vm_count: int
    stopped_persistent_vm_count: int
    active_allocated_ram_mb: int
    saved_stopped_ram_mb: int
    reclaimed_ram_mb: int = 0
    reclaimed_vm_ids: list[str] = Field(default_factory=list)
    trigger_reason: str = "status_check"
    bento_events_emitted: list[str] = Field(default_factory=list)
    timestamp: str = Field(default_factory=utc_now_iso)
