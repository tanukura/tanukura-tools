"""Comprehensive test suite for Tanukura VM Vanguard (`vm-vanguard`)."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from vm_vanguard import (
    SIMULATOR,
    BinaryAcquisitionMode,
    K8sDistribution,
    SingleBinaryK8sSpec,
    VmExecutionTarget,
    VmPowerState,
    VmVanguardBentoBridge,
    VmVanguardManager,
    VmVanguardStore,
    WorkspaceRefContract,
    build_preset_vm_spec,
    create_vm_vanguard_app,
    ephemeral_vm_session,
    get_standard_spec,
    get_toolset,
    handle_vm_command,
    install_into_code_puppy,
    list_standards,
    make_ephemeral_vm_id,
    normalize_persistent_vm_id,
    render_vm_fleet_card,
)
from vm_vanguard.bento_bridge import DEFAULT_BENTO_PORT, auth_headers
from vm_vanguard.runtime import WorkspaceError


@pytest.fixture(autouse=True)
def _reset_simulator() -> None:
    SIMULATOR.reset()


def test_ontology_and_standards_registry() -> None:
    standards = list_standards()
    assert len(standards) == 7
    ids = {s["standard_id"] for s in standards}
    assert "PYDANTIC_AI_WORKSPACE" in ids
    assert "SMOLVM_MICROVM" in ids
    assert "CNCF_K3S_SINGLE_BINARY" in ids
    assert "CNCF_K0S_SINGLE_BINARY" in ids
    assert "TANUKURA_BENTO_MESH" in ids

    k3s_spec = get_standard_spec("cncf_k3s_single_binary")
    assert k3s_spec is not None
    assert k3s_spec.license_spdx == "Apache-2.0"
    assert "CNCF" in k3s_spec.organizing_body


def test_workspace_ref_and_id_contracts() -> None:
    eph_id = make_ephemeral_vm_id()
    assert eph_id.startswith("pydantic-ai-")
    ref = WorkspaceRefContract(provider="smol", id=eph_id)
    assert ref.id == eph_id

    pers_id = normalize_persistent_vm_id("Postgres DB!")
    assert pers_id == "tanukura-vm-postgres-db"
    pref = WorkspaceRefContract.from_any_ref(pers_id)
    assert pref.id == "tanukura-vm-postgres-db"

    with pytest.raises(ValueError):
        WorkspaceRefContract(provider="smol", id="untrusted-random-vm-name")


def test_single_binary_k8s_bootstrap_scripts_download_and_source_build() -> None:
    # 1. Fast path: Download official Apache-2.0 CNCF K3s release binary with SHA-256 verification
    dl_spec = SingleBinaryK8sSpec(
        distro=K8sDistribution.K3S,
        version="v1.31.4+k3s1",
        acquisition_mode=BinaryAcquisitionMode.DOWNLOAD_RELEASE,
        expected_sha256="a" * 64,
    )
    dl_script = dl_spec.generate_bootstrap_script()
    assert "https://github.com/k3s-io/k3s/releases/download/v1.31.4+k3s1/k3s" in dl_script
    assert "sha256sum -c -" in dl_script
    assert "--disable=traefik" in dl_script

    # 2. Sovereign path: Build single binary from Apache-2.0 source inside builder microVM
    src_spec = SingleBinaryK8sSpec(
        distro=K8sDistribution.K3S,
        version="v1.31.4+k3s1",
        acquisition_mode=BinaryAcquisitionMode.BUILD_FROM_SOURCE,
        source_repo_url="https://github.com/k3s-io/k3s.git",
    )
    src_script = src_spec.generate_bootstrap_script()
    assert "git clone --depth 1" in src_script
    assert "go build -trimpath" in src_script
    assert "/usr/local/bin/k3s" in src_script

    # 3. K0s Apache-2.0 alternative
    k0s_spec = SingleBinaryK8sSpec(
        distro=K8sDistribution.K0S,
        version="v1.31.3+k0s.0",
        acquisition_mode=BinaryAcquisitionMode.BUILD_FROM_SOURCE,
        source_repo_url="https://github.com/k0sproject/k0s.git",
    )
    k0s_script = k0s_spec.generate_bootstrap_script()
    assert "make build" in k0s_script
    assert "k0s controller --single" in k0s_script


def test_smolvm_cli_backend_ephemeral_session_and_filesystem() -> None:
    import anyio

    async def _scenario() -> None:
        vm_id_seen = ""
        async with ephemeral_vm_session(
            image="python:3.13-alpine",
            memory_mb=256,
            target=VmExecutionTarget.DRY_RUN_SIMULATOR,
        ) as backend:
            assert backend.ref_contract is not None
            vm_id_seen = backend.ref_contract.id
            assert vm_id_seen.startswith("pydantic-ai-")
            assert await backend.working_dir() == "/workspace"

            await backend.write_text("hello.txt", "tanukura-smolvm-ok")
            assert await backend.exists("hello.txt") is True
            assert await backend.read_text("hello.txt") == "tanukura-smolvm-ok"

            res = await backend.run(["echo", "isolated-run"], timeout=15.0)
            assert res.exit_code == 0
            assert "isolated-run" in res.stdout

            await backend.remove("hello.txt")
            assert await backend.exists("hello.txt") is False

        # After exiting ephemeral_vm_session, the VM is automatically destroyed
        assert vm_id_seen not in SIMULATOR.machines

    anyio.run(_scenario)


def test_persistent_vm_reboot_survival_and_accidental_destroy_guard(tmp_path: Path) -> None:
    store = VmVanguardStore(db_path=tmp_path / "vm_vanguard.db")
    emitted: list[tuple[str, dict]] = []
    mgr = VmVanguardManager(
        store=store,
        target=VmExecutionTarget.DRY_RUN_SIMULATOR,
        event_publisher=lambda t, p: (emitted.append((t, p)) or True),
    )

    # 1. Provision persistent Postgres microVM
    pg_spec = build_preset_vm_spec("postgres", name="main-db", owner_bento="model-mapper")
    rec = mgr.provision_persistent_vm_sync(pg_spec, start_immediately=True)
    assert rec.vm_id == "tanukura-vm-main-db"
    assert rec.state == VmPowerState.RUNNING
    assert rec.active_ram_mb == 512

    # 2. Stop persistent VM -> flushes disk & drops active RAM to 0 MB
    stopped = mgr.stop_vm_sync("main-db")
    assert stopped.state == VmPowerState.STOPPED
    assert stopped.active_ram_mb == 0

    # 3. Guard against accidental destroy of persistent VM without force_persistent=True
    with pytest.raises(WorkspaceError):
        mgr.destroy_vm_sync("main-db", force_persistent=False)

    # 4. Execute command in stopped persistent VM -> automatically wakes disk back up
    exec_rep = mgr.exec_in_vm_sync("main-db", "echo db-awake")
    assert exec_rep.exit_code == 0
    assert "db-awake" in exec_rep.stdout
    assert exec_rep.state_after == VmPowerState.RUNNING

    # 5. Force destroy when retiring
    destroyed = mgr.destroy_vm_sync("main-db", force_persistent=True)
    assert destroyed["destroyed"] is True
    topics = [t for t, _ in emitted]
    assert "vm.provisioned" in topics
    assert "vm.started" in topics
    assert "vm.stopped" in topics
    assert "vm.destroyed" in topics


def test_single_binary_k8s_bootstrap_and_model_ram_reclamation(tmp_path: Path) -> None:
    store = VmVanguardStore(db_path=tmp_path / "vm_vanguard.db")
    mgr = VmVanguardManager(store=store, target=VmExecutionTarget.DRY_RUN_SIMULATOR)

    # Provision K3s persistent node (1536 MiB) + Postgres node (512 MiB)
    k3s_rec = mgr.provision_persistent_vm_sync(build_preset_vm_spec("k3s", name="k3s-core"), start_immediately=True)
    pg_rec = mgr.provision_persistent_vm_sync(build_preset_vm_spec("postgres", name="pg-core"), start_immediately=True)
    assert k3s_rec.k8s_bootstrapped is True

    budget_before = mgr.get_memory_budget()
    assert budget_before.running_vm_count == 2
    assert budget_before.active_allocated_ram_mb == 1536 + 512

    # Reclaim memory when local LLM model needs RAM
    reclaimed = mgr.reclaim_memory_for_models_sync(reason="cluster.busy")
    assert reclaimed.reclaimed_ram_mb == 2048
    assert reclaimed.active_allocated_ram_mb == 0
    assert reclaimed.stopped_persistent_vm_count == 2
    assert set(reclaimed.reclaimed_vm_ids) == {k3s_rec.vm_id, pg_rec.vm_id}


def test_fastapi_control_plane_and_cross_bento_event_reaction(tmp_path: Path) -> None:
    store = VmVanguardStore(db_path=tmp_path / "vm_vanguard.db")
    mgr = VmVanguardManager(store=store, target=VmExecutionTarget.DRY_RUN_SIMULATOR)
    bridge = VmVanguardBentoBridge(mgr, register_bento=False) if False else VmVanguardBentoBridge(mgr)
    app = create_vm_vanguard_app(manager=mgr, bridge=bridge, register_bento=False)
    client = TestClient(app, base_url=f"http://127.0.0.1:{DEFAULT_BENTO_PORT}")

    # Health & Ontology endpoints
    r_health = client.get("/api/health")
    assert r_health.status_code == 200
    assert r_health.json()["app"] == "vm-vanguard"

    r_ont = client.get("/api/vms/ontology")
    assert r_ont.status_code == 200
    assert "k3s" in r_ont.json()["k8s_distributions"]
    assert "build_from_source" in r_ont.json()["binary_acquisition_modes"]

    # Provision persistent VM via API
    r_prov = client.post("/api/vms/preset/postgres", params={"name": "api-pg"}, headers=auth_headers())
    assert r_prov.status_code == 200
    assert r_prov.json()["vm_id"] == "tanukura-vm-api-pg"
    assert r_prov.json()["state"] == "running"

    # Run ephemeral untrusted command via API
    r_eph = client.post(
        "/api/vms/ephemeral/run",
        json={"command": "echo pr-check-passed", "memory_mb": 256, "owner_bento": "pr-proctor"},
        headers=auth_headers(),
    )
    assert r_eph.status_code == 200
    assert r_eph.json()["exit_code"] == 0
    assert r_eph.json()["destroyed_on_exit"] is True

    # Simulate `pr-proctor` pushing a `cluster.busy` event to VM Vanguard
    reaction = bridge.on_event(
        {
            "id": "evt_test_busy",
            "topic": "cluster.busy",
            "source_app": "pr-proctor",
            "payload": {"endpoint_id": "ep_spark_tp", "connections": 2},
        }
    )
    assert reaction["action"] == "reclaimed_memory_for_models"
    assert reaction["reclaimed_ram_mb"] == 512

    # Verify persistent VM was stopped to 0 MB RAM
    r_list = client.get("/api/vms")
    assert r_list.status_code == 200
    assert r_list.json()["memory_budget"]["active_allocated_ram_mb"] == 0


def test_visual_fleet_card_toolset_and_code_puppy_install(tmp_path: Path) -> None:
    card_path = tmp_path / "fleet.png"
    card = render_vm_fleet_card(
        {
            "vms": [
                {
                    "vm_id": "tanukura-vm-k3s-core",
                    "lifecycle": "persistent",
                    "archetype": "single_binary_k8s",
                    "state": "stopped",
                    "image": "alpine:3.20",
                    "resources": {"memory_mb": 1536},
                    "owner_bento": "vm-vanguard",
                }
            ],
            "memory_budget": {
                "running_vm_count": 0,
                "stopped_persistent_vm_count": 1,
                "active_allocated_ram_mb": 0,
                "saved_stopped_ram_mb": 1536,
            },
        },
        save_preview_path=card_path,
    )
    assert card_path.exists()
    assert card["width"] == 960
    assert card["byte_size"] > 1000

    ts = get_toolset()
    assert ts is not None

    help_text = handle_vm_command([])
    assert "/vm reclaim" in help_text

    install_info = install_into_code_puppy(target_dir=tmp_path / "bento_uc")
    assert install_info["installed"] is True
    assert (tmp_path / "bento_uc" / "vm_vanguard.py").exists()
