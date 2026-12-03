"""Axiom Arbiter CLI (`axiom-arbiter` / `aarbiter`)."""

from __future__ import annotations

import json
from pathlib import Path

import typer

from axiom_arbiter.code_puppy_plugin import (
    axiom_compare_challenge,
    axiom_flag_conditionals,
    axiom_run_numeric_check,
    axiom_standards_info,
    axiom_verify_claim,
)

app = typer.Typer(name="axiom-arbiter", help="Lean 4 Challenge/Solution comparator and seeded numerical claim verifier.")


@app.command("standards")
def standards(
    standard_id: str | None = typer.Argument(None),
    as_json: bool = typer.Option(False, "--json", help="Emit compact single-line JSON for scripted callers"),
) -> None:
    typer.echo(json.dumps(axiom_standards_info(standard_id), indent=None if as_json else 2))


@app.command("compare")
def compare(
    challenge: Path = typer.Argument(...), solution: Path = typer.Argument(...),
    theorem: str | None = typer.Option(None, "--theorem"), no_lean: bool = typer.Option(False, "--no-lean"),
    lean: str | None = typer.Option(None, "--lean", help="Path to the lean executable"),
    lake_project: str | None = typer.Option(None, "--lake-project"),
) -> None:
    """Exit 0 only for VERIFIED_FORMAL; 3 for STATIC_ONLY_UNVERIFIED; 1 for REJECTED."""
    res = axiom_compare_challenge(str(challenge), str(solution), theorem, not no_lean, lean, lake_project)
    typer.echo(json.dumps(res, indent=2))
    raise typer.Exit(code={"VERIFIED_FORMAL": 0, "STATIC_ONLY_UNVERIFIED": 3}.get(res.get("verdict"), 1))


@app.command("numeric")
def numeric(spec: Path = typer.Argument(...)) -> None:
    res = axiom_run_numeric_check(str(spec))
    typer.echo(json.dumps(res, indent=2))
    raise typer.Exit(code=0 if res.get("ok") else 1)


@app.command("flags")
def flags(path: Path = typer.Argument(...)) -> None:
    typer.echo(json.dumps(axiom_flag_conditionals(str(path)), indent=2))


@app.command("verify")
def verify(
    challenge: Path = typer.Argument(...), solution: Path = typer.Argument(...),
    numeric_spec: Path | None = typer.Option(None, "--numeric"), paper: Path | None = typer.Option(None, "--paper"),
    card: Path | None = typer.Option(None, "--card", help="Write the audit card PNG here"),
    no_lean: bool = typer.Option(False, "--no-lean"), lean: str | None = typer.Option(None, "--lean"),
) -> None:
    res = axiom_verify_claim(str(challenge), str(solution), str(numeric_spec) if numeric_spec else None,
                             str(paper) if paper else None, use_lean=not no_lean, lean_executable=lean,
                             render_card=False, save_card_path=str(card) if card else None)
    typer.echo(json.dumps(res, indent=2))
    raise typer.Exit(code=0 if str(res.get("status", "")).startswith("VERIFIED") else 1)


if __name__ == "__main__":
    app()
