"""Typer + Rich CLI sharing the exact same engine as the desktop GUI."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import typer
from rich.console import Console
from rich.table import Table

from model_mapper import __version__
from model_mapper.adapters import list_adapter_metadata
from model_mapper.adapters.ollama import import_gguf_to_ollama
from model_mapper.config.store import load_manifest, load_settings, load_state
from model_mapper.core.doctor import run_doctor
from model_mapper.core.executor import execute_sync_plan
from model_mapper.core.ingest import IngestItemRequest, execute_ingest, scan_for_ingest
from model_mapper.core.planner import build_sync_plan
from model_mapper.core.restore import (
    create_restore_point,
    list_restore_points,
    revert_restore_point,
)
from model_mapper.core.vault import compute_vault_stats, enforce_vault_readonly, init_vault

app = typer.Typer(
    name="model-mapper",
    help="Central AI/LLM Model Vault & Windows NTFS Directory Mapper (Desktop GUI + CLI).",
    no_args_is_help=False,
)
console = Console()


def _fmt_bytes(num: int) -> str:
    val = float(num)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if abs(val) < 1024.0:
            return f"{val:.2f} {unit}" if unit != "B" else f"{int(val)} B"
        val /= 1024.0
    return f"{val:.2f} PB"


def _resolve_vault(vault: str | None) -> str:
    if vault:
        return str(Path(vault).resolve())
    settings = load_settings()
    if settings.active_vault:
        return settings.active_vault
    console.print("[red]No active vault configured.[/red] Run `model-mapper init <path>` or `model-mapper gui`.")
    raise typer.Exit(code=1)


@app.callback(invoke_without_command=True)
def main(
    ctx: typer.Context,
    version: bool = typer.Option(False, "--version", "-v", help="Show version and exit."),
    snap_off: bool = typer.Option(False, "--snap-off", help="Run standalone: no desktop shell, no active-vault requirement."),
) -> None:
    ctx.obj = {"snap_off": snap_off}
    if version:
        console.print(f"model-mapper {__version__}")
        raise typer.Exit()
    if ctx.invoked_subcommand is None:
        if snap_off:
            console.print("[yellow]--snap-off: no subcommand given; nothing to launch.[/yellow]")
            raise typer.Exit()
        from model_mapper.desktop import launch_desktop

        launch_desktop()


@app.command()
def gui(
    port: int | None = typer.Option(None, "--port", "-p", help="Local API port (ephemeral by default)."),
    browser: bool = typer.Option(False, "--browser", help="Open in default web browser instead of native WebView2 window."),
    debug: bool = typer.Option(False, "--debug", help="Enable WebView DevTools and verbose server logging."),
) -> None:
    """Launch the native Windows desktop GUI."""
    from model_mapper.desktop import launch_desktop

    launch_desktop(port=port, browser_only=browser, debug=debug)


@app.command()
def init(
    path: str = typer.Argument(..., help="Root directory for the central Model Vault (e.g. D:\\Models)."),
    no_folders: bool = typer.Option(False, "--no-folders", help="Skip creating default category subfolders."),
) -> None:
    """Initialize a new Model Vault and set it as active."""
    manifest = init_vault(path, create_categories=not no_folders)
    console.print(f"[green]Initialized Model Vault:[/green] {manifest.vault.root}")
    console.print(f"Manifest saved at: {Path(manifest.vault.root) / 'model-mapper.yaml'}")


@app.command()
def status(
    ctx: typer.Context,
    vault: str | None = typer.Option(None, "--vault", help="Vault root directory override."),
    as_json: bool = typer.Option(False, "--json", help="Emit a single-line JSON snapshot instead of a table."),
) -> None:
    """Show vault statistics, disk space saved, and active link counts."""
    if as_json:
        snap_off = bool((ctx.obj or {}).get("snap_off"))
        vault_root = vault or load_settings().active_vault
        payload: dict[str, Any] = {"cartridge": "model-mapper", "snap_off": snap_off, "vault": vault_root}
        if vault_root:
            stats = compute_vault_stats(load_manifest(vault_root), load_state(vault_root))
            payload.update({
                "total_models": stats.total_models,
                "physical_bytes": stats.physical_bytes,
                "virtual_mapped_bytes": stats.virtual_mapped_bytes,
                "saved_bytes": stats.saved_bytes,
                "active_links": stats.active_links,
                "broken_links": stats.broken_links,
            })
        else:
            payload["degraded"] = "no active vault"
        typer.echo(json.dumps(payload, sort_keys=True))
        return
    vault_root = _resolve_vault(vault)
    manifest = load_manifest(vault_root)
    state = load_state(vault_root)
    stats = compute_vault_stats(manifest, state)

    table = Table(title=f"Model Vault Status — {stats.vault_root}")
    table.add_column("Metric", style="cyan")
    table.add_column("Value", style="bold")
    table.add_row("Drive / Filesystem", f"{stats.drive} ({stats.filesystem})")
    table.add_row("Total Models", str(stats.total_models))
    table.add_row("Physical Disk Usage", _fmt_bytes(stats.physical_bytes))
    table.add_row("Virtual Mapped Footprint", _fmt_bytes(stats.virtual_mapped_bytes))
    table.add_row("Disk Space Saved", f"[green]{_fmt_bytes(stats.saved_bytes)}[/green]")
    table.add_row("Active Managed Links", str(stats.active_links))
    table.add_row("Broken Links", f"[red]{stats.broken_links}[/red]" if stats.broken_links else "0")
    table.add_row("Unprotected (Writable) Masters", str(stats.unprotected_count))
    table.add_row("Configured Apps", str(len(manifest.apps)))
    console.print(table)


@app.command()
def sync(
    vault: str | None = typer.Option(None, "--vault", help="Vault root directory override."),
    app_id: str | None = typer.Option(None, "--app", help="Sync only a specific app ID."),
    dry_run: bool = typer.Option(False, "--dry-run", help="Preview sync plan without modifying disk."),
    no_prune: bool = typer.Option(False, "--no-prune", help="Do not remove stale managed links."),
    replace_conflicts: bool = typer.Option(False, "--replace-conflicts", help="Replace conflicting unmanaged files."),
) -> None:
    """Evaluate the declarative manifest and apply NTFS links & app configs."""
    vault_root = _resolve_vault(vault)
    manifest = load_manifest(vault_root)
    state = load_state(vault_root)
    plan = build_sync_plan(manifest, state, app_id_filter=app_id, include_prune=not no_prune)

    table = Table(title="Sync Plan" + (" (Dry Run)" if dry_run else ""))
    table.add_column("Action", style="cyan")
    table.add_column("Target")
    table.add_column("Detail")
    for act in plan.actions:
        table.add_row(act.action.value, act.target, act.reason)
    console.print(table)

    result = execute_sync_plan(
        manifest,
        state,
        plan,
        dry_run=dry_run,
        prune=not no_prune,
        replace_conflicts=replace_conflicts,
    )
    console.print(
        f"[bold]Done:[/bold] [green]{result.succeeded} succeeded[/green], "
        f"[yellow]{result.skipped} skipped[/yellow], [red]{result.failed} failed[/red]."
    )


@app.command()
def adopt(
    scan_dir: str = typer.Argument(..., help="Directory containing scattered models to adopt into the vault."),
    vault: str | None = typer.Option(None, "--vault", help="Vault root directory override."),
    dry_run: bool = typer.Option(False, "--dry-run", help="Show detected models without moving them."),
    no_link_back: bool = typer.Option(False, "--no-link-back", help="Move into vault without placing links back."),
) -> None:
    """Scan a directory, move models into the vault (deduplicating copies), and link them back."""
    vault_root = _resolve_vault(vault)
    manifest = load_manifest(vault_root)
    state = load_state(vault_root)
    candidates = scan_for_ingest(scan_dir, manifest)

    if not candidates:
        console.print("[yellow]No unmanaged model files found.[/yellow]")
        return

    table = Table(title=f"Discovered Models in {scan_dir}")
    table.add_column("File")
    table.add_column("Size")
    table.add_column("Category", style="cyan")
    table.add_column("Duplicate Of", style="magenta")
    for c in candidates:
        table.add_row(c.name, _fmt_bytes(c.size_bytes), c.suggested_category, c.duplicate_of or "-")
    console.print(table)

    if dry_run:
        return

    reqs = [
        IngestItemRequest(
            source_path=c.path,
            vault_category=c.suggested_category,
            link_back=not no_link_back,
            record_mapping=not no_link_back,
        )
        for c in candidates
    ]
    results = execute_ingest(reqs, manifest, state)
    ok = sum(1 for r in results if r.success)
    dedup = sum(1 for r in results if r.deduplicated)
    console.print(f"[green]Adopted {ok}/{len(results)} model(s)[/green] ({dedup} deduplicated).")


@app.command()
def doctor(
    vault: str | None = typer.Option(None, "--vault", help="Vault root directory override."),
) -> None:
    """Run Windows NTFS, Developer Mode, Read-Only, link integrity, and env-var diagnostics."""
    settings = load_settings()
    vroot = vault or settings.active_vault
    manifest = load_manifest(vroot) if vroot else None
    state = load_state(vroot) if vroot else None
    report = run_doctor(manifest, state)

    table = Table(title="model-mapper Doctor")
    table.add_column("Status")
    table.add_column("Check", style="bold")
    table.add_column("Summary")
    colors = {"ok": "green", "warning": "yellow", "error": "red", "info": "cyan"}
    for chk in report.checks:
        col = colors.get(chk.status, "white")
        table.add_row(f"[{col}]{chk.status.upper()}[/{col}]", chk.title, chk.summary)
    console.print(table)


@app.command()
def protect(
    vault: str | None = typer.Option(None, "--vault", help="Vault root directory override."),
    unlock: bool = typer.Option(False, "--unlock", help="Remove Read-Only attribute instead of applying it."),
) -> None:
    """Apply (or remove) Read-Only protection across all master models in the vault."""
    vault_root = _resolve_vault(vault)
    manifest = load_manifest(vault_root)
    res = enforce_vault_readonly(manifest, readonly=not unlock)
    verb = "Unlocked" if unlock else "Protected (Read-Only)"
    console.print(f"[green]{verb}:[/green] {res['changed']} updated, {res['unchanged']} unchanged, {res['failed']} failed.")


@app.command()
def adapters() -> None:
    """List all built-in AI/LLM application adapters and auto-detected paths."""
    table = Table(title="Built-in App Adapters")
    table.add_column("Type", style="cyan")
    table.add_column("Name", style="bold")
    table.add_column("Category")
    table.add_column("Detected Paths")
    for ad in list_adapter_metadata():
        detected = "\n".join(ad["detected_paths"]) if ad["detected_paths"] else "-"
        table.add_row(ad["type"], ad["display_name"], ad["category"], detected)
    console.print(table)


@app.command("ollama-import")
def ollama_import_cmd(
    gguf_path: str = typer.Argument(..., help="Path to a GGUF file in your vault."),
    model_name: str = typer.Argument(..., help="Target Ollama model name (e.g. my-llama3:q4)."),
    execute: bool = typer.Option(False, "--execute", help="Run `ollama create` immediately."),
    vault: str | None = typer.Option(None, "--vault", help="Vault root directory override."),
) -> None:
    """Generate a Modelfile for a vault GGUF and optionally register it with Ollama."""
    vault_root = _resolve_vault(vault)
    res = import_gguf_to_ollama(gguf_path, model_name, vault_root, execute=execute)
    console.print(f"Modelfile: [cyan]{res['modelfile_path']}[/cyan]")
    console.print(f"Command:   [bold]{res['command']}[/bold]")
    if res["executed"]:
        style = "green" if res["success"] else "red"
        console.print(f"[{style}]{res['output']}[/{style}]")


@app.command()
def restore(
    action: str = typer.Argument("list", help="list | create | revert"),
    target_id: str | None = typer.Argument(None, help="Restore point ID (for revert) or label (for create)."),
    dry_run: bool = typer.Option(False, "--dry-run", help="Preview revert without modifying files."),
    vault: str | None = typer.Option(None, "--vault", help="Vault root directory override."),
) -> None:
    """List, create, or revert Restore Points (configs, env vars, links, moves)."""
    vault_root = _resolve_vault(vault)
    if action == "list":
        rps = list_restore_points(vault_root)
        table = Table(title="Restore Points")
        table.add_column("ID", style="cyan")
        table.add_column("Trigger")
        table.add_column("Label", style="bold")
        table.add_column("Configs / Ops")
        table.add_column("Created")
        for r in rps:
            table.add_row(
                r.id,
                r.trigger,
                r.label,
                f"{len(r.config_backups)} cfg / {len(r.undo_ops)} op(s)",
                r.created_at[:19].replace("T", " "),
            )
        console.print(table)
        return
    if action == "create":
        manifest = load_manifest(vault_root)
        rp = create_restore_point(
            vault_root=vault_root,
            trigger="manual",
            label=target_id or "Manual CLI Restore Point",
            manifest=manifest,
        )
        console.print(f"[green]Created restore point:[/green] {rp.id} ({rp.label})")
        return
    if action == "revert":
        if not target_id:
            console.print("[red]Provide a restore point ID to revert.[/red] Run `model-mapper restore list`.")
            raise typer.Exit(code=1)
        res = revert_restore_point(vault_root, target_id, dry_run=dry_run)
        for a in res["actions"]:
            style = "green" if a["success"] else "red"
            console.print(f"[{style}]{a['message']}[/{style}]")
        console.print(
            f"[bold]Revert {'preview' if dry_run else 'complete'}:[/bold] {res['succeeded']} succeeded, {res['failed']} failed."
        )
        return
    console.print(f"[red]Unknown restore action:[/red] {action} (expected list | create | revert)")
    raise typer.Exit(code=1)
