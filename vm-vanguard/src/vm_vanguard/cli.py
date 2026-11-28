"""Typer CLI (`vm-vanguard` / `vvanguard`) for Tanukura VM Vanguard."""

from __future__ import annotations

import json
from typing import Annotated

import typer
import uvicorn

from vm_vanguard.bento_bridge import DEFAULT_BENTO_PORT, create_vm_vanguard_app
from vm_vanguard.code_puppy_plugin import (
    install_into_code_puppy,
    vm_bootstrap_k8s,
    vm_exec_persistent,
    vm_lifecycle_control,
    vm_ontology_and_standards,
    vm_provision_persistent,
    vm_reclaim_model_ram,
    vm_run_ephemeral,
)

app = typer.Typer(
    name="vm-vanguard",
    help=(
        "Tanukura VM Vanguard: SmolvmCliBackend microVM orchestrator for ephemeral agent sandboxes, "
        "reboot-surviving persistent DB/web/K3s/K0s VMs, and model-RAM reclamation."
    ),
    no_args_is_help=True,
)


@app.command("ontology")
def cmd_ontology(
    standard_id: Annotated[str | None, typer.Argument(help="Optional standard ID to inspect.")] = None,
) -> None:
    """Print the VM Vanguard ontology and governing OCI/SmolVM/CNCF/Pydantic-AI specifications."""
    typer.echo(json.dumps(vm_ontology_and_standards(standard_id), indent=2))


@app.command("list")
def cmd_list(
    card_out: Annotated[str | None, typer.Option("--card-out", help="Optional PNG path for visual fleet card.")] = None,
) -> None:
    """List managed microVMs and the current model-RAM budget."""
    res = vm_lifecycle_control("list", save_preview_path=card_out)
    payload = getattr(res, "return_value", res)
    typer.echo(json.dumps(payload, indent=2))


@app.command("ephemeral")
def cmd_ephemeral(
    command: Annotated[str, typer.Argument(help="Command to execute inside an ephemeral microVM.")],
    image: Annotated[str, typer.Option("--image", help="OCI image to boot.")] = "python:3.13-alpine",
    memory_mb: Annotated[int, typer.Option("--memory-mb", help="RAM ceiling in MiB.")] = 512,
    net: Annotated[bool, typer.Option("--net", help="Enable outbound network egress.")] = False,
    card_out: Annotated[str | None, typer.Option("--card-out", help="Optional PNG path for visual card.")] = None,
) -> None:
    """Boot an ephemeral `pydantic-ai-<32hex>` microVM, execute a command, and destroy the VM on exit."""
    res = vm_run_ephemeral(
        command,
        image=image,
        memory_mb=memory_mb,
        allow_internet_access=net,
        save_preview_path=card_out,
    )
    payload = getattr(res, "return_value", res)
    typer.echo(json.dumps(payload, indent=2))


@app.command("provision")
def cmd_provision(
    name: Annotated[str, typer.Argument(help="Logical slug for the persistent VM (e.g. 'postgres', 'web', 'k3s').")],
    preset: Annotated[str, typer.Option("--preset", help="Preset ('postgres', 'web-service', 'k3s', 'k0s').")] = "",
    archetype: Annotated[str, typer.Option("--archetype", help="Workload archetype.")] = "durable_db",
    image: Annotated[str, typer.Option("--image", help="OCI image.")] = "postgres:16-alpine",
    memory_mb: Annotated[int, typer.Option("--memory-mb", help="RAM ceiling in MiB.")] = 512,
    start: Annotated[bool, typer.Option("--start/--no-start", help="Boot immediately.")] = True,
) -> None:
    """Provision a named persistent microVM (`tanukura-vm-<slug>`) that survives host reboots."""
    res = vm_provision_persistent(
        name=name,
        archetype=archetype,
        image=image,
        memory_mb=memory_mb,
        preset=preset,
        start_immediately=start,
    )
    payload = getattr(res, "return_value", res)
    typer.echo(json.dumps(payload, indent=2))


@app.command("exec")
def cmd_exec(
    name: Annotated[str, typer.Argument(help="Persistent VM name or ID.")],
    command: Annotated[str, typer.Argument(help="Command to execute inside the persistent VM.")],
    stop_after: Annotated[bool, typer.Option("--stop-after", help="Stop VM after command to free RAM.")] = False,
) -> None:
    """Execute a command inside a named persistent microVM."""
    res = vm_exec_persistent(name, command, stop_after=stop_after)
    payload = getattr(res, "return_value", res)
    typer.echo(json.dumps(payload, indent=2))


@app.command("start")
def cmd_start(name: Annotated[str, typer.Argument(help="Persistent VM name or ID.")]) -> None:
    """Boot a stopped persistent VM from its saved virtual disk."""
    typer.echo(json.dumps(vm_lifecycle_control("start", name), indent=2))


@app.command("stop")
def cmd_stop(name: Annotated[str, typer.Argument(help="Persistent VM name or ID.")]) -> None:
    """Flush virtual disk and stop a persistent VM (dropping host RAM usage to 0 MB)."""
    typer.echo(json.dumps(vm_lifecycle_control("stop", name), indent=2))


@app.command("destroy")
def cmd_destroy(
    name: Annotated[str, typer.Argument(help="VM name or ID.")],
    force_persistent: Annotated[
        bool,
        typer.Option("--force-persistent", help="Confirm permanent deletion of a named persistent VM and its disk."),
    ] = False,
) -> None:
    """Permanently delete a VM and its virtual disk."""
    typer.echo(json.dumps(vm_lifecycle_control("destroy", name, force_persistent=force_persistent), indent=2))


@app.command("k8s")
def cmd_k8s(
    name: Annotated[str, typer.Argument(help="Persistent VM name or ID.")],
    distro: Annotated[str, typer.Option("--distro", help="Apache-2.0 CNCF distro: 'k3s' or 'k0s'.")] = "k3s",
    mode: Annotated[
        str,
        typer.Option("--mode", help="'download_release' (with SHA-256 check) or 'build_from_source' (git clone + make)."),
    ] = "download_release",
    version: Annotated[str, typer.Option("--version", help="Release tag or git ref.")] = "v1.31.4+k3s1",
) -> None:
    """Bootstrap an Apache-2.0 single-binary Kubernetes node (`k3s` / `k0s`) inside a persistent microVM."""
    res = vm_bootstrap_k8s(name, distro=distro, acquisition_mode=mode, version=version)
    payload = getattr(res, "return_value", res)
    typer.echo(json.dumps(payload, indent=2))


@app.command("reclaim")
def cmd_reclaim(
    reason: Annotated[str, typer.Option("--reason", help="Reason for reclaiming model RAM.")] = "cli_model_reclaim",
) -> None:
    """Stop yieldable VMs (flushing their disks cleanly) to free maximum RAM for local LLM models."""
    res = vm_reclaim_model_ram(reason=reason)
    payload = getattr(res, "return_value", res)
    typer.echo(json.dumps(payload, indent=2))


@app.command("serve")
def cmd_serve(
    host: Annotated[str, typer.Option("--host", help="Bind host.")] = "127.0.0.1",
    port: Annotated[int, typer.Option("--port", help="Bind port (default Bento port 8775).")] = DEFAULT_BENTO_PORT,
) -> None:
    """Launch the optional FastAPI Bento Control Plane on port 8775 to participate in live peer HTTP push."""
    fastapi_app = create_vm_vanguard_app(host=host, port=port)
    uvicorn.run(fastapi_app, host=host, port=port)


@app.command("install-puppy")
def cmd_install_puppy(
    target_dir: Annotated[str | None, typer.Option("--target-dir", help="Optional custom target directory.")] = None,
) -> None:
    """Install `bento.vm_vanguard` into Code Puppy's Universal Constructor tools directory."""
    info = install_into_code_puppy(target_dir=target_dir)
    typer.echo(json.dumps(info, indent=2))


if __name__ == "__main__":
    app()
