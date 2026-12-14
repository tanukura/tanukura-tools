"""Typer CLI for Savage Explained English (`savage-explained-english` / `see`)."""

from __future__ import annotations

from pathlib import Path
from typing import Annotated

import typer
from rich.console import Console
from rich.panel import Panel
from rich.table import Table

from savage_explained_english.code_puppy_plugin import install_into_code_puppy
from savage_explained_english.engine import advise_when_to_use, audit_path, audit_text
from savage_explained_english.glossary import build_preset_glossary, load_glossary, render_agents_section
from savage_explained_english.standards import (
    SEE_APPLICABILITY_MATRIX,
    SEE_PROFILES,
    SEE_STANDARDS_REGISTRY,
    get_standard_spec,
)

app = typer.Typer(
    name="savage-explained-english",
    help=(
        "Savage Explained English (SEE) — 80/20 ASD-STE100 precision + plain human explanation "
        "auditor, glossary enforcer, and applicability advisor."
    ),
    no_args_is_help=True,
)
console = Console()


@app.command("check")
def cmd_check(
    target: Annotated[
        str,
        typer.Argument(help="File path, directory path, or inline text (with --text) to audit."),
    ],
    profile: Annotated[
        str | None,
        typer.Option("--profile", "-p", help="SEE profile: web | app_ui | errors | docs | email"),
    ] = None,
    glossary: Annotated[
        Path | None,
        typer.Option("--glossary", "-g", help="Path to see-glossary.json (auto-discovered if omitted)"),
    ] = None,
    preset: Annotated[
        str | None,
        typer.Option("--preset", help="Built-in glossary preset: default | storyarch-web | storyarch-studio"),
    ] = None,
    is_text: Annotated[
        bool,
        typer.Option("--text", "-t", help="Treat TARGET as inline text instead of a file path"),
    ] = False,
    fmt: Annotated[
        str,
        typer.Option("--format", "-f", help="Format hint for --text mode: text | markdown | html | js | python"),
    ] = "text",
    min_score: Annotated[
        int,
        typer.Option("--min-score", help="Minimum score (0-100) required to pass"),
    ] = 80,
    strict: Annotated[
        bool,
        typer.Option("--strict", help="Exit with code 1 when the audit does not pass"),
    ] = False,
    as_json: Annotated[
        bool,
        typer.Option("--json", help="Emit machine-readable JSON report"),
    ] = False,
) -> None:
    """Audit a file, directory, or text snippet against Savage Explained English (SEE 80/20)."""
    try:
        if is_text:
            active_glossary = load_glossary(glossary_path=glossary, preset=preset)
            report = audit_text(
                target,
                format_hint=fmt,  # type: ignore[arg-type]
                profile=profile,
                glossary=active_glossary,
                min_score=min_score,
            )
        else:
            report = audit_path(
                target,
                profile=profile,
                glossary_path=glossary,
                preset=preset,
                min_score=min_score,
            )
    except Exception as exc:
        console.print(f"[red]SEE audit error:[/red] {exc}")
        raise typer.Exit(code=2) from exc

    if as_json:
        console.print_json(data=report.model_dump(mode="json"))
        if strict and not report.passed:
            raise typer.Exit(code=1)
        return

    status_color = "green" if report.passed else "red"
    status_label = "PASS" if report.passed else "FAIL"
    split = report.split
    console.print(
        Panel.fit(
            f"[bold {status_color}]{status_label}[/bold {status_color}]  "
            f"Score: [bold]{report.score}/100 ({report.grade})[/bold]  |  "
            f"Profile: [cyan]{report.profile}[/cyan]  |  "
            f"Glossary: [magenta]{report.glossary_project}[/magenta]\n"
            f"80/20 Split: [bold]{split.ste_percent}% STE / {split.human_percent}% Human[/bold] "
            f"(target {split.target_ste_percent}/{split.target_human_percent} • {split.split_status})\n"
            f"Files: {len(report.files_audited)}  |  Segments: {report.segments_checked}  |  "
            f"Errors: [red]{report.error_count}[/red]  Warnings: [yellow]{report.warning_count}[/yellow]  "
            f"Info: [blue]{report.info_count}[/blue]",
            title="Savage Explained English (SEE) Audit",
        )
    )

    if report.findings:
        table = Table(title=f"Findings ({len(report.findings)})", show_lines=False)
        table.add_column("Sev", width=7)
        table.add_column("Rule", style="cyan", width=14)
        table.add_column("Location", style="dim", width=26)
        table.add_column("Issue & Fix")
        for f in report.findings[:50]:
            sev_style = "red bold" if f.severity == "error" else "yellow" if f.severity == "warning" else "blue"
            short_file = Path(f.file).name if f.file not in ("<text>", "<audit>") else f.file
            table.add_row(
                f"[{sev_style}]{f.severity.upper()}[/{sev_style}]",
                f.rule_id,
                f"{short_file}:{f.line}",
                f"{f.message}\n[dim]Snippet:[/dim] {f.snippet}\n[green]Fix:[/green] {f.suggestion}",
            )
        console.print(table)
        if len(report.findings) > 50:
            console.print(f"[dim]... and {len(report.findings) - 50} more findings (use --json for full list).[/dim]")

    if strict and not report.passed:
        raise typer.Exit(code=1)


@app.command("when")
def cmd_when(
    context: Annotated[
        str | None,
        typer.Argument(help="Optional task, surface, or file path (omit to view the full applicability matrix)."),
    ] = None,
    as_json: Annotated[bool, typer.Option("--json", help="Emit JSON output")] = False,
) -> None:
    """Advise when to employ Savage Explained English (SEE) — and when to exempt creative or internal content."""
    if context:
        advice = advise_when_to_use(context)
        if as_json:
            console.print_json(data=advice.model_dump(mode="json"))
            return
        color = "green" if advice.should_apply else "yellow"
        checklist_lines = "\n".join(f"  - {item}" for item in advice.checklist)
        console.print(
            Panel.fit(
                f"Surface: [bold]{advice.matched_surface}[/bold]\n"
                f"Employ SEE: [bold {color}]{advice.decision.upper()}[/bold {color}]  |  "
                f"Target Split: [cyan]{advice.target_split}[/cyan]\n"
                f"When to run: {advice.when_to_run}\n"
                f"Why: {advice.why}\n\n"
                f"[bold]Checklist:[/bold]\n{checklist_lines}",
                title="SEE Applicability Advisor",
            )
        )
        return

    if as_json:
        console.print_json(data=[entry.to_dict() for entry in SEE_APPLICABILITY_MATRIX])
        return

    table = Table(title="Savage Explained English (SEE) — When to Employ the 80/20 Process")
    table.add_column("Surface / Artifact", style="bold")
    table.add_column("Employ SEE?", width=12)
    table.add_column("Target Split", style="cyan")
    table.add_column("When & Why")
    for entry in SEE_APPLICABILITY_MATRIX:
        badge = {
            "yes": "[green]YES[/green]",
            "strict_ste": "[green bold]STRICT STE[/green bold]",
            "summary_only": "[yellow]SUMMARY ONLY[/yellow]",
            "no": "[red]NO (EXEMPT)[/red]",
        }[entry.apply]
        table.add_row(entry.surface, badge, entry.target_split, f"{entry.when_to_run} ({entry.why})")
    console.print(table)


@app.command("rules")
def cmd_rules(
    standard_id: Annotated[
        str | None,
        typer.Argument(help="Optional standard ID: SEE_80_20 | ASD_STE100_CORE | SEE_APPLICABILITY"),
    ] = None,
    as_json: Annotated[bool, typer.Option("--json", help="Emit raw JSON")] = False,
) -> None:
    """Display the Savage Explained English (SEE) standards and profile thresholds."""
    if standard_id:
        spec = get_standard_spec(standard_id)
        if spec is None:
            console.print(f"[red]Unknown standard ID:[/red] {standard_id}")
            raise typer.Exit(code=1)
        console.print_json(data=spec.to_dict())
        return

    if as_json:
        console.print_json(
            data={
                "standards": {k: v.to_dict() for k, v in SEE_STANDARDS_REGISTRY.items()},
                "profiles": {k: v.to_dict() for k, v in SEE_PROFILES.items()},
            }
        )
        return

    table = Table(title="Savage Explained English (SEE) — Profiles")
    table.add_column("Profile", style="cyan bold")
    table.add_column("Target Split", style="green")
    table.add_column("Word Limits (Inst/Expl)")
    table.add_column("Jargon Check")
    table.add_column("Best For")
    for p in SEE_PROFILES.values():
        table.add_row(
            p.id,
            f"{p.target_ste_percent}% STE / {p.target_human_percent}% Human",
            f"<= {p.max_instruction_words} / <= {p.max_explanation_words}",
            "Yes" if p.check_jargon else "Glossary only",
            p.description,
        )
    console.print(table)


@app.command("init")
def cmd_init(
    directory: Annotated[Path, typer.Argument(help="Target repository directory")] = Path("."),
    preset: Annotated[
        str,
        typer.Option("--preset", help="Preset: default | storyarch-web | storyarch-studio"),
    ] = "default",
    project_name: Annotated[
        str | None,
        typer.Option("--project", help="Override project name in see-glossary.json"),
    ] = None,
    print_agents: Annotated[
        bool,
        typer.Option("--print-agents", help="Also print a ready-to-paste AGENTS.md SEE block"),
    ] = False,
    force: Annotated[
        bool,
        typer.Option("--force", help="Overwrite existing see-glossary.json"),
    ] = False,
) -> None:
    """Create a starter `see-glossary.json` in a project directory."""
    target_dir = directory.resolve()
    target_dir.mkdir(parents=True, exist_ok=True)
    out_file = target_dir / "see-glossary.json"
    if out_file.exists() and not force:
        console.print(f"[yellow]Already exists:[/yellow] {out_file} (pass --force to overwrite)")
        raise typer.Exit(code=1)

    glossary = build_preset_glossary(preset=preset, project_name=project_name)
    out_file.write_text(glossary.to_json(), encoding="utf-8")
    console.print(f"[green]Created SEE glossary:[/green] {out_file}")
    if print_agents:
        console.print("\n" + render_agents_section(glossary))


@app.command("install-plugin")
def cmd_install_plugin(
    target_dir: Annotated[
        Path | None,
        typer.Option("--dir", help="Optional custom Code Puppy plugins directory"),
    ] = None,
) -> None:
    """Install the Savage Explained English (SEE) plugin into Code Puppy's plugins folder."""
    installed = install_into_code_puppy(target_dir=target_dir)
    console.print(f"[green]Installed SEE Code Puppy plugin:[/green] {installed}")
