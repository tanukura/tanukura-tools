"""High-level VM Vanguard Orchestrator connecting `SmolvmCliBackend`, SQLite WAL state, and the Tanukura Bento Event Bus."""

from __future__ import annotations

import shlex
import time
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any

import anyio

from vm_vanguard.contracts import (
    SingleBinaryK8sSpec,
    VmExecutionReport,
    VmMemoryBudgetReport,
    VmRecord,
    VmResourcePolicy,
    VmSpec,
    WorkspaceRefContract,
    normalize_persistent_vm_id,
    utc_now_iso,
)
from vm_vanguard.ontology import (
    VmExecutionTarget,
    VmLifecycleClass,
    VmPowerState,
    VmWorkloadArchetype,
)
from vm_vanguard.runtime import (
    SmolvmCliBackend,
    detect_execution_target,
    ephemeral_vm_session,
    list_hypervisor_machines,
)
from vm_vanguard.store import VmVanguardStore


class VmVanguardManager:
    """Universal manager for ephemeral agent sandboxes and reboot-surviving persistent microVMs."""

    def __init__(
        self,
        *,
        store: VmVanguardStore | None = None,
        db_path: str | Path | None = None,
        target: VmExecutionTarget | None = None,
        wsl_distro: str = "Ubuntu",
        event_publisher: Callable[[str, dict[str, Any]], bool] | None = None,
    ) -> None:
        self.store = store or VmVanguardStore(db_path=db_path)
        self.wsl_distro = wsl_distro
        self.target = target or detect_execution_target(wsl_distro=wsl_distro)
        self._event_publisher = event_publisher

    def set_event_publisher(self, publisher: Callable[[str, dict[str, Any]], bool] | None) -> None:
        self._event_publisher = publisher

    def _emit(self, topic: str, payload: dict[str, Any], emitted_list: list[str] | None = None) -> None:
        if emitted_list is not None:
            emitted_list.append(topic)
        if self._event_publisher is not None:
            self._event_publisher(topic, payload)

    def backend_for_record(self, record: VmRecord) -> SmolvmCliBackend:
        """Instantiate a `SmolvmCliBackend` bound to an existing `VmRecord`."""
        return SmolvmCliBackend(
            ref=record.workspace_ref,
            lifecycle=record.lifecycle,
            image=record.image,
            cpus=record.resources.cpus,
            memory_mb=record.resources.memory_mb,
            allow_internet_access=record.resources.allow_internet_access,
            working_dir=record.working_dir,
            env=record.env,
            target=record.target,
            wsl_distro=self.wsl_distro,
        )

    async def provision_persistent_vm(
        self,
        spec: VmSpec,
        *,
        start_immediately: bool = True,
        bootstrap_k8s: bool = False,
    ) -> VmRecord:
        """Provision or reattach a named persistent microVM (`tanukura-vm-<slug>`) that survives host reboots."""
        spec_copy = spec.model_copy(deep=True)
        spec_copy.lifecycle = VmLifecycleClass.PERSISTENT
        vm_id = spec_copy.resolve_vm_id()
        ref = WorkspaceRefContract(provider="smol", id=vm_id)

        if spec_copy.archetype == VmWorkloadArchetype.SINGLE_BINARY_K8S and spec_copy.k8s_spec is None:
            spec_copy.k8s_spec = SingleBinaryK8sSpec()

        record = VmRecord(
            vm_id=vm_id,
            name=spec_copy.name or vm_id.removeprefix("tanukura-vm-"),
            lifecycle=VmLifecycleClass.PERSISTENT,
            archetype=spec_copy.archetype,
            state=VmPowerState.CREATED,
            target=self.target,
            image=spec_copy.image,
            working_dir=spec_copy.working_dir,
            env=spec_copy.env,
            resources=spec_copy.resources,
            ports=spec_copy.ports,
            k8s_spec=spec_copy.k8s_spec,
            owner_bento=spec_copy.owner_bento,
            correlation_id=spec_copy.correlation_id,
            notes=spec_copy.notes,
            workspace_ref=ref,
        )
        self.store.upsert_vm(record)
        self._emit(
            "vm.provisioned",
            {
                "vm_id": record.vm_id,
                "name": record.name,
                "lifecycle": record.lifecycle.value,
                "archetype": record.archetype.value,
                "image": record.image,
                "memory_mb": record.resources.memory_mb,
                "owner_bento": record.owner_bento,
                "workspace_ref": record.workspace_ref.model_dump(),
            },
        )

        if start_immediately:
            backend = self.backend_for_record(record)
            await backend.start()
            record.state = VmPowerState.RUNNING
            self.store.upsert_vm(record)
            self._emit(
                "vm.started",
                {
                    "vm_id": record.vm_id,
                    "name": record.name,
                    "memory_mb": record.resources.memory_mb,
                    "archetype": record.archetype.value,
                },
            )
            if bootstrap_k8s or record.archetype == VmWorkloadArchetype.SINGLE_BINARY_K8S:
                await self.bootstrap_single_binary_k8s(record.vm_id, k8s_spec=record.k8s_spec)
                refreshed = self.store.get_vm(record.vm_id)
                if refreshed is not None:
                    record = refreshed

        return record

    async def run_ephemeral(
        self,
        command: str | Sequence[str],
        *,
        image: str = "python:3.13-alpine",
        cpus: int = 1,
        memory_mb: int = 512,
        allow_internet_access: bool = False,
        working_dir: str = "/workspace",
        env: Mapping[str, str] | None = None,
        timeout: float = 120.0,
        owner_bento: str = "code-puppy",
        correlation_id: str = "",
        seed_files: Mapping[str, str | bytes] | None = None,
    ) -> VmExecutionReport:
        """Boot an ephemeral `pydantic-ai-<32hex>` microVM, run an untrusted command, and destroy the VM on exit."""
        argv = shlex.split(command) if isinstance(command, str) else [str(x) for x in command]
        emitted: list[str] = []
        t0 = time.perf_counter()

        async with ephemeral_vm_session(
            image=image,
            cpus=cpus,
            memory_mb=memory_mb,
            allow_internet_access=allow_internet_access,
            working_dir=working_dir,
            env=env,
            target=self.target,
            wsl_distro=self.wsl_distro,
        ) as backend:
            ref_contract = backend.ref_contract
            assert ref_contract is not None
            vm_id = ref_contract.id

            self._emit(
                "vm.provisioned",
                {
                    "vm_id": vm_id,
                    "lifecycle": VmLifecycleClass.EPHEMERAL.value,
                    "archetype": VmWorkloadArchetype.AGENT_SANDBOX.value,
                    "image": image,
                    "memory_mb": memory_mb,
                    "owner_bento": owner_bento,
                    "correlation_id": correlation_id,
                },
                emitted,
            )

            if seed_files:
                for rel_path, file_data in seed_files.items():
                    if isinstance(file_data, bytes):
                        await backend.write_bytes(rel_path, file_data)
                    else:
                        await backend.write_text(rel_path, file_data)

            cmd_res = await backend.run(argv, timeout=timeout)
            dt_ms = round((time.perf_counter() - t0) * 1000.0, 2)

            self._emit(
                "vm.command_executed",
                {
                    "vm_id": vm_id,
                    "lifecycle": VmLifecycleClass.EPHEMERAL.value,
                    "exit_code": cmd_res.exit_code,
                    "duration_ms": dt_ms,
                    "owner_bento": owner_bento,
                },
                emitted,
            )

        self._emit(
            "vm.destroyed",
            {
                "vm_id": vm_id,
                "lifecycle": VmLifecycleClass.EPHEMERAL.value,
                "freed_memory_mb": memory_mb,
                "owner_bento": owner_bento,
            },
            emitted,
        )

        report = VmExecutionReport(
            vm_id=vm_id,
            lifecycle=VmLifecycleClass.EPHEMERAL,
            archetype=VmWorkloadArchetype.AGENT_SANDBOX,
            target=self.target,
            state_after=VmPowerState.DESTROYED,
            destroyed_on_exit=True,
            command=argv,
            exit_code=cmd_res.exit_code,
            stdout=cmd_res.stdout,
            stderr=cmd_res.stderr,
            duration_ms=dt_ms,
            memory_allocated_mb=memory_mb,
            memory_freed_mb=memory_mb,
            workspace_ref=ref_contract,
            bento_events_emitted=emitted,
        )
        self.store.record_execution(report)
        return report

    def _resolve_persistent_record(self, vm_id_or_name: str) -> VmRecord:
        rec = self.store.get_vm(vm_id_or_name)
        if rec is None and not vm_id_or_name.startswith("tanukura-vm-"):
            rec = self.store.get_vm(normalize_persistent_vm_id(vm_id_or_name))
        if rec is None:
            raise LookupError(f"Persistent VM {vm_id_or_name!r} is not registered in VM Vanguard.")
        return rec

    async def exec_in_vm(
        self,
        vm_id_or_name: str,
        command: str | Sequence[str],
        *,
        env: Mapping[str, str] | None = None,
        timeout: float = 120.0,
        stop_after: bool = False,
    ) -> VmExecutionReport:
        """Execute a command inside a named persistent microVM (auto-starting it if stopped)."""
        record = self._resolve_persistent_record(vm_id_or_name)
        argv = shlex.split(command) if isinstance(command, str) else [str(x) for x in command]
        emitted: list[str] = []
        backend = self.backend_for_record(record)

        was_stopped = record.state != VmPowerState.RUNNING
        t0 = time.perf_counter()
        cmd_res = await backend.run(argv, env=env, timeout=timeout)
        dt_ms = round((time.perf_counter() - t0) * 1000.0, 2)

        record.state = VmPowerState.RUNNING
        record.last_exit_code = cmd_res.exit_code
        record.last_command_at = utc_now_iso()
        if was_stopped:
            self._emit(
                "vm.started",
                {"vm_id": record.vm_id, "name": record.name, "memory_mb": record.resources.memory_mb},
                emitted,
            )

        self._emit(
            "vm.command_executed",
            {
                "vm_id": record.vm_id,
                "lifecycle": record.lifecycle.value,
                "exit_code": cmd_res.exit_code,
                "duration_ms": dt_ms,
                "owner_bento": record.owner_bento,
            },
            emitted,
        )

        freed_mb = 0
        if stop_after:
            await backend.stop()
            record.state = VmPowerState.STOPPED
            record.stopped_at = utc_now_iso()
            freed_mb = record.resources.memory_mb
            self._emit(
                "vm.stopped",
                {"vm_id": record.vm_id, "name": record.name, "freed_memory_mb": freed_mb},
                emitted,
            )

        self.store.upsert_vm(record)
        report = VmExecutionReport(
            vm_id=record.vm_id,
            lifecycle=record.lifecycle,
            archetype=record.archetype,
            target=record.target,
            state_after=record.state,
            destroyed_on_exit=False,
            command=argv,
            exit_code=cmd_res.exit_code,
            stdout=cmd_res.stdout,
            stderr=cmd_res.stderr,
            duration_ms=dt_ms,
            memory_allocated_mb=record.resources.memory_mb,
            memory_freed_mb=freed_mb,
            workspace_ref=record.workspace_ref,
            bento_events_emitted=emitted,
        )
        self.store.record_execution(report)
        return report

    async def start_vm(self, vm_id_or_name: str) -> VmRecord:
        """Start or resume a stopped persistent VM from its saved virtual disk."""
        record = self._resolve_persistent_record(vm_id_or_name)
        backend = self.backend_for_record(record)
        await backend.start()
        record.state = VmPowerState.RUNNING
        self.store.upsert_vm(record)
        self._emit(
            "vm.started",
            {
                "vm_id": record.vm_id,
                "name": record.name,
                "memory_mb": record.resources.memory_mb,
                "archetype": record.archetype.value,
            },
        )
        return record

    async def stop_vm(self, vm_id_or_name: str) -> VmRecord:
        """Flush a persistent VM's disk and stop it so its host RAM usage drops to 0 MB."""
        record = self._resolve_persistent_record(vm_id_or_name)
        backend = self.backend_for_record(record)
        await backend.stop()
        freed_mb = record.resources.memory_mb if record.state == VmPowerState.RUNNING else 0
        record.state = VmPowerState.STOPPED
        record.stopped_at = utc_now_iso()
        self.store.upsert_vm(record)
        self._emit(
            "vm.stopped",
            {
                "vm_id": record.vm_id,
                "name": record.name,
                "freed_memory_mb": freed_mb,
                "persistent_disk_saved": True,
            },
        )
        return record

    async def destroy_vm(self, vm_id_or_name: str, *, force_persistent: bool = False) -> dict[str, Any]:
        """Destroy a VM and its virtual disk (requires `force_persistent=True` for named persistent VMs)."""
        record = self._resolve_persistent_record(vm_id_or_name)
        backend = self.backend_for_record(record)
        await backend.destroy(force_persistent=force_persistent)
        freed_mb = record.active_ram_mb
        record.state = VmPowerState.DESTROYED
        self.store.upsert_vm(record)
        self._emit(
            "vm.destroyed",
            {
                "vm_id": record.vm_id,
                "name": record.name,
                "lifecycle": record.lifecycle.value,
                "freed_memory_mb": freed_mb,
            },
        )
        return {"destroyed": True, "vm_id": record.vm_id, "freed_memory_mb": freed_mb}

    async def bootstrap_single_binary_k8s(
        self,
        vm_id_or_name: str,
        *,
        k8s_spec: SingleBinaryK8sSpec | None = None,
    ) -> dict[str, Any]:
        """Bootstrap an Apache-2.0 single-binary Kubernetes node (`k3s` or `k0s`) inside a persistent VM."""
        record = self._resolve_persistent_record(vm_id_or_name)
        spec = k8s_spec or record.k8s_spec or SingleBinaryK8sSpec()
        record.k8s_spec = spec
        record.archetype = VmWorkloadArchetype.SINGLE_BINARY_K8S
        if not record.resources.allow_internet_access:
            record.resources.allow_internet_access = True
        self.store.upsert_vm(record)

        script = spec.generate_bootstrap_script()
        exec_rep = await self.exec_in_vm(record.vm_id, ["/bin/sh", "-c", script], timeout=600.0)
        record = self._resolve_persistent_record(record.vm_id)
        record.k8s_bootstrapped = exec_rep.exit_code == 0
        self.store.upsert_vm(record)

        if record.k8s_bootstrapped:
            self._emit(
                "vm.k8s_ready",
                {
                    "vm_id": record.vm_id,
                    "distro": spec.distro.value,
                    "version": spec.version,
                    "acquisition_mode": spec.acquisition_mode.value,
                    "license": "Apache-2.0",
                    "kubeconfig_guest_path": spec.kubeconfig_guest_path,
                },
            )
        return {
            "vm_id": record.vm_id,
            "k8s_bootstrapped": record.k8s_bootstrapped,
            "distro": spec.distro.value,
            "version": spec.version,
            "acquisition_mode": spec.acquisition_mode.value,
            "license": "Apache-2.0",
            "bootstrap_script_lines": len(script.splitlines()),
            "exit_code": exec_rep.exit_code,
            "stdout": exec_rep.stdout,
            "stderr": exec_rep.stderr,
        }

    async def reclaim_memory_for_models(
        self,
        *,
        reason: str = "cluster.busy",
        only_auto_yieldable: bool = True,
    ) -> VmMemoryBudgetReport:
        """Stop running VMs (flushing their disks cleanly) to immediately free host RAM for local LLM models."""
        vms = self.store.list_vms(include_destroyed=False)
        reclaimed_ids: list[str] = []
        reclaimed_mb = 0
        emitted: list[str] = []

        for vm in vms:
            if vm.state == VmPowerState.RUNNING:
                if only_auto_yieldable and not vm.resources.auto_stop_on_cluster_busy:
                    continue
                freed = vm.resources.memory_mb
                await self.stop_vm(vm.vm_id)
                reclaimed_ids.append(vm.vm_id)
                reclaimed_mb += freed
                emitted.append("vm.stopped")

        after_vms = self.store.list_vms(include_destroyed=False)
        running_vms = [v for v in after_vms if v.state == VmPowerState.RUNNING]
        stopped_vms = [v for v in after_vms if v.state == VmPowerState.STOPPED]

        if reclaimed_mb > 0:
            self._emit(
                "vm.memory_reclaimed",
                {
                    "reason": reason,
                    "reclaimed_ram_mb": reclaimed_mb,
                    "reclaimed_vm_ids": reclaimed_ids,
                    "remaining_active_ram_mb": sum(v.resources.memory_mb for v in running_vms),
                },
                emitted,
            )

        return VmMemoryBudgetReport(
            running_vm_count=len(running_vms),
            stopped_persistent_vm_count=len(stopped_vms),
            active_allocated_ram_mb=sum(v.resources.memory_mb for v in running_vms),
            saved_stopped_ram_mb=sum(v.resources.memory_mb for v in stopped_vms),
            reclaimed_ram_mb=reclaimed_mb,
            reclaimed_vm_ids=reclaimed_ids,
            trigger_reason=reason,
            bento_events_emitted=emitted,
        )

    def get_memory_budget(self) -> VmMemoryBudgetReport:
        """Compute current RAM allocated to running VMs vs. saved in stopped persistent VMs."""
        vms = self.store.list_vms(include_destroyed=False)
        running = [v for v in vms if v.state == VmPowerState.RUNNING]
        stopped = [v for v in vms if v.state == VmPowerState.STOPPED]
        return VmMemoryBudgetReport(
            running_vm_count=len(running),
            stopped_persistent_vm_count=len(stopped),
            active_allocated_ram_mb=sum(v.resources.memory_mb for v in running),
            saved_stopped_ram_mb=sum(v.resources.memory_mb for v in stopped),
            reclaimed_ram_mb=0,
            trigger_reason="status_check",
        )

    async def sync_with_hypervisor(self) -> list[VmRecord]:
        """Reconcile SQLite WAL records with `smolvm machine ls --json` (e.g. after a host OS reboot)."""
        live_list = await list_hypervisor_machines(target=self.target, wsl_distro=self.wsl_distro)
        live_map = {item["name"]: item["state"] for item in live_list}
        records = self.store.list_vms(include_destroyed=False)
        for rec in records:
            raw_state = live_map.get(rec.vm_id)
            if raw_state is None:
                # After a host reboot or if not yet booted, persistent VMs remain startable
                if rec.lifecycle == VmLifecycleClass.PERSISTENT and rec.state == VmPowerState.RUNNING:
                    rec.state = VmPowerState.STOPPED
                    self.store.upsert_vm(rec)
            else:
                try:
                    new_state = VmPowerState(raw_state.lower())
                except ValueError:
                    new_state = VmPowerState.RUNNING if raw_state == "running" else VmPowerState.STOPPED
                if new_state != rec.state:
                    rec.state = new_state
                    self.store.upsert_vm(rec)
        return self.store.list_vms(include_destroyed=False)

    # --- Synchronous convenience wrappers for CLI & synchronous agent tools ---

    def provision_persistent_vm_sync(
        self,
        spec: VmSpec,
        *,
        start_immediately: bool = True,
        bootstrap_k8s: bool = False,
    ) -> VmRecord:
        return anyio.run(
            lambda: self.provision_persistent_vm(
                spec,
                start_immediately=start_immediately,
                bootstrap_k8s=bootstrap_k8s,
            )
        )

    def run_ephemeral_sync(
        self,
        command: str | Sequence[str],
        *,
        image: str = "python:3.13-alpine",
        cpus: int = 1,
        memory_mb: int = 512,
        allow_internet_access: bool = False,
        working_dir: str = "/workspace",
        env: Mapping[str, str] | None = None,
        timeout: float = 120.0,
        owner_bento: str = "code-puppy",
        correlation_id: str = "",
        seed_files: Mapping[str, str | bytes] | None = None,
    ) -> VmExecutionReport:
        return anyio.run(
            lambda: self.run_ephemeral(
                command,
                image=image,
                cpus=cpus,
                memory_mb=memory_mb,
                allow_internet_access=allow_internet_access,
                working_dir=working_dir,
                env=env,
                timeout=timeout,
                owner_bento=owner_bento,
                correlation_id=correlation_id,
                seed_files=seed_files,
            )
        )

    def exec_in_vm_sync(
        self,
        vm_id_or_name: str,
        command: str | Sequence[str],
        *,
        env: Mapping[str, str] | None = None,
        timeout: float = 120.0,
        stop_after: bool = False,
    ) -> VmExecutionReport:
        return anyio.run(
            lambda: self.exec_in_vm(
                vm_id_or_name,
                command,
                env=env,
                timeout=timeout,
                stop_after=stop_after,
            )
        )

    def start_vm_sync(self, vm_id_or_name: str) -> VmRecord:
        return anyio.run(lambda: self.start_vm(vm_id_or_name))

    def stop_vm_sync(self, vm_id_or_name: str) -> VmRecord:
        return anyio.run(lambda: self.stop_vm(vm_id_or_name))

    def destroy_vm_sync(self, vm_id_or_name: str, *, force_persistent: bool = False) -> dict[str, Any]:
        return anyio.run(lambda: self.destroy_vm(vm_id_or_name, force_persistent=force_persistent))

    def bootstrap_single_binary_k8s_sync(
        self,
        vm_id_or_name: str,
        *,
        k8s_spec: SingleBinaryK8sSpec | None = None,
    ) -> dict[str, Any]:
        return anyio.run(lambda: self.bootstrap_single_binary_k8s(vm_id_or_name, k8s_spec=k8s_spec))

    def reclaim_memory_for_models_sync(
        self,
        *,
        reason: str = "cluster.busy",
        only_auto_yieldable: bool = True,
    ) -> VmMemoryBudgetReport:
        return anyio.run(
            lambda: self.reclaim_memory_for_models(reason=reason, only_auto_yieldable=only_auto_yieldable)
        )


def build_preset_vm_spec(
    preset: str,
    *,
    name: str = "",
    owner_bento: str = "vm-vanguard",
) -> VmSpec:
    """Return a ready-to-boot `VmSpec` for common durable workloads (`postgres`, `redis`, `web-service`, `k3s`, `k0s`)."""
    p = preset.strip().lower()
    if p in ("postgres", "db", "durable_db"):
        return VmSpec(
            name=name or "postgres",
            lifecycle=VmLifecycleClass.PERSISTENT,
            archetype=VmWorkloadArchetype.DURABLE_DB,
            image="postgres:16-alpine",
            resources=VmResourcePolicy(
                cpus=1,
                memory_mb=512,
                disk_gb=16,
                allow_internet_access=True,
                auto_stop_on_cluster_busy=True,
            ),
            owner_bento=owner_bento,
            notes="Persistent PostgreSQL 16 Alpine microVM; stops to 0 MB RAM when models need memory.",
        )
    if p in ("web", "web-service", "web_service"):
        return VmSpec(
            name=name or "web-service",
            lifecycle=VmLifecycleClass.PERSISTENT,
            archetype=VmWorkloadArchetype.WEB_SERVICE,
            image="python:3.13-slim",
            resources=VmResourcePolicy(
                cpus=1,
                memory_mb=512,
                disk_gb=8,
                allow_internet_access=True,
                auto_stop_on_cluster_busy=True,
            ),
            owner_bento=owner_bento,
            notes="Persistent Python 3.13 web service microVM.",
        )
    if p in ("k3s", "k0s", "k8s", "single_binary_k8s"):
        from vm_vanguard.ontology import BinaryAcquisitionMode, K8sDistribution

        distro = K8sDistribution.K0S if p == "k0s" else K8sDistribution.K3S
        repo = "https://github.com/k0sproject/k0s.git" if distro == K8sDistribution.K0S else "https://github.com/k3s-io/k3s.git"
        return VmSpec(
            name=name or f"{distro.value}-cluster",
            lifecycle=VmLifecycleClass.PERSISTENT,
            archetype=VmWorkloadArchetype.SINGLE_BINARY_K8S,
            image="alpine:3.20",
            resources=VmResourcePolicy(
                cpus=2,
                memory_mb=1536,
                disk_gb=20,
                allow_internet_access=True,
                auto_stop_on_cluster_busy=True,
            ),
            k8s_spec=SingleBinaryK8sSpec(
                distro=distro,
                acquisition_mode=BinaryAcquisitionMode.DOWNLOAD_RELEASE,
                source_repo_url=repo,
            ),
            owner_bento=owner_bento,
            notes=f"Persistent Apache-2.0 CNCF {distro.value} single-binary Kubernetes node inside SmolVM.",
        )
    return VmSpec(
        name=name,
        lifecycle=VmLifecycleClass.EPHEMERAL,
        archetype=VmWorkloadArchetype.AGENT_SANDBOX,
        image="python:3.13-alpine",
        resources=VmResourcePolicy(cpus=1, memory_mb=256, allow_internet_access=False),
        owner_bento=owner_bento,
        notes="Ephemeral untrusted agent sandbox microVM.",
    )
