"""Typer CLI for Cipher Crest (`cipher-crest` / `ccrest`)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Annotated

import typer
from rich.console import Console
from rich.table import Table

from cipher_crest.code_puppy_plugin import cipher_standards_info, install_into_code_puppy
from cipher_crest.engine import (
    compute_artifact_digests,
    generate_and_audit_sbom,
    inspect_and_verify_jwt,
    inspect_jwk,
    inspect_openssh_pubkey,
    inspect_pem_artifact,
)
from cipher_crest.visual_feedback import render_security_crest_card

app = typer.Typer(
    name="cipher-crest",
    help=(
        "Standards-governed cryptographic envelope inspector (RFC 7515/7519/8725 JWT, RFC 7517/7638 JWK, "
        "RFC 4253/8709 OpenSSH, RFC 5280/7468 PEM), NIST FIPS 180-4/202 & W3C SRI digest engine, and "
        "ISO/IEC 5962 SPDX 2.3 & ECMA-424 CycloneDX 1.5 SBOM auditor."
    ),
    no_args_is_help=True,
)
console = Console()


@app.command("standards")
def cmd_standards(
    standard_id: Annotated[
        str | None,
        typer.Argument(help="Optional standard ID (e.g. JOSE_JWT, JWK, SPDX, CYCLONEDX)."),
    ] = None,
    as_json: Annotated[bool, typer.Option("--json", help="Emit raw JSON output.")] = False,
) -> None:
    """List governing cryptographic, key, digest, and SBOM standards in CRYPTO_STANDARDS_REGISTRY."""
    info = cipher_standards_info(standard_id)
    if as_json or standard_id:
        console.print_json(json.dumps(info, indent=2))
        return
    table = Table(title="Cipher Crest Governing Standards Registry")
    table.add_column("Standard ID", style="cyan bold")
    table.add_column("Governing Body", style="magenta")
    table.add_column("Category", style="green")
    table.add_column("Normative Specifications")
    for std_key, spec in info["standards"].items():
        table.add_row(
            std_key,
            spec["governing_body"],
            spec["category"],
            ", ".join(spec["spec_documents"]),
        )
    console.print(table)


@app.command("jwt")
def cmd_jwt(
    token: Annotated[str, typer.Argument(help="JWT string or path to a .jwt file.")],
    secret: Annotated[
        str | None,
        typer.Option("--secret", help="Optional HMAC secret to verify HS256/HS384/HS512 signature."),
    ] = None,
    issuer: Annotated[str | None, typer.Option("--issuer", help="Expected 'iss' claim.")] = None,
    audience: Annotated[str | None, typer.Option("--audience", help="Expected 'aud' claim.")] = None,
    card_out: Annotated[
        Path | None,
        typer.Option("--card", help="Optional path to render a Security Crest Audit Card PNG."),
    ] = None,
) -> None:
    """Inspect and validate an RFC 7515/7519/8725 JWT without leaking secrets."""
    rep = inspect_and_verify_jwt(
        token,
        hmac_secret=secret,
        expected_issuer=issuer,
        expected_audience=audience,
    )
    data = rep.model_dump()
    if card_out is not None:
        card = render_security_crest_card(data, title="JWT Security Audit", save_preview_path=card_out)
        card.pop("png_bytes", None)
        data["visual_audit_card"] = card
    console.print_json(json.dumps(data, indent=2))


@app.command("jwk")
def cmd_jwk(
    source: Annotated[str, typer.Argument(help="Path to JWK/JWKS file or inline JSON string.")],
    card_out: Annotated[
        Path | None,
        typer.Option("--card", help="Optional path to render a Security Crest Audit Card PNG."),
    ] = None,
) -> None:
    """Validate an RFC 7517 JWK or JWK Set, compute RFC 7638 SHA-256 thumbprints, and redact private keys."""
    rep = inspect_jwk(source)
    data = rep.model_dump()
    if card_out is not None:
        card = render_security_crest_card(data, title="JWK & RFC 7638 Thumbprint Audit", save_preview_path=card_out)
        card.pop("png_bytes", None)
        data["visual_audit_card"] = card
    console.print_json(json.dumps(data, indent=2))


@app.command("ssh")
def cmd_ssh(
    source: Annotated[str, typer.Argument(help="OpenSSH public key line or path to .pub file.")],
    card_out: Annotated[
        Path | None,
        typer.Option("--card", help="Optional path to render a Security Crest Audit Card PNG."),
    ] = None,
) -> None:
    """Inspect an RFC 4253 / RFC 8709 OpenSSH public key and compute its exact SHA256:<base64> fingerprint."""
    rep = inspect_openssh_pubkey(source)
    data = rep.model_dump()
    if card_out is not None:
        card = render_security_crest_card(data, title="OpenSSH Public Key Audit", save_preview_path=card_out)
        card.pop("png_bytes", None)
        data["visual_audit_card"] = card
    console.print_json(json.dumps(data, indent=2))


@app.command("pem")
def cmd_pem(
    source: Annotated[str, typer.Argument(help="Path to PEM file or raw PEM text.")],
    card_out: Annotated[
        Path | None,
        typer.Option("--card", help="Optional path to render a Security Crest Audit Card PNG."),
    ] = None,
) -> None:
    """Inspect RFC 7468 PEM / ITU-T X.509 ASN.1 DER structures and block/redact PRIVATE KEY blocks."""
    data = inspect_pem_artifact(source)
    if card_out is not None:
        card = render_security_crest_card(data, title="X.509 / RFC 7468 PEM Audit", save_preview_path=card_out)
        card.pop("png_bytes", None)
        data["visual_audit_card"] = card
    console.print_json(json.dumps(data, indent=2))


@app.command("hash")
def cmd_hash(
    source: Annotated[str, typer.Argument(help="Artifact file path or text string to hash.")],
    verify: Annotated[
        str | None,
        typer.Option("--verify", help="Expected hex digest or W3C SRI string (e.g. sha384-...)."),
    ] = None,
    card_out: Annotated[
        Path | None,
        typer.Option("--card", help="Optional path to render a Security Crest Audit Card PNG."),
    ] = None,
) -> None:
    """Compute NIST FIPS 180-4, FIPS 202, BLAKE2b, and W3C Subresource Integrity digests."""
    rep = compute_artifact_digests(source, verify_expected=verify)
    data = rep.model_dump()
    if card_out is not None:
        card = render_security_crest_card(data, title="FIPS & W3C SRI Digest Audit", save_preview_path=card_out)
        card.pop("png_bytes", None)
        data["visual_audit_card"] = card
    console.print_json(json.dumps(data, indent=2))


@app.command("sbom")
def cmd_sbom(
    source: Annotated[
        str,
        typer.Argument(help="Project directory or existing SPDX / CycloneDX JSON SBOM file."),
    ] = ".",
    format_id: Annotated[
        str,
        typer.Option("--format", "-f", help="SBOM standard: CYCLONEDX or SPDX."),
    ] = "CYCLONEDX",
    output: Annotated[
        Path | None,
        typer.Option("--output", "-o", help="Write generated SBOM JSON to this file."),
    ] = None,
    card_out: Annotated[
        Path | None,
        typer.Option("--card", help="Optional path to render a Security Crest Audit Card PNG."),
    ] = None,
) -> None:
    """Generate and/or audit an ISO/IEC 5962 SPDX 2.3 or ECMA-424 CycloneDX 1.5 SBOM."""
    rep = generate_and_audit_sbom(source, format_id=format_id, output_path=output)
    data = rep.model_dump()
    data.pop("sbom_document", None)
    if card_out is not None:
        card = render_security_crest_card(data, title=f"{rep.standard_id} SBOM Audit", save_preview_path=card_out)
        card.pop("png_bytes", None)
        data["visual_audit_card"] = card
    console.print_json(json.dumps(data, indent=2))


@app.command("install-code-puppy")
def cmd_install_code_puppy(
    target_dir: Annotated[
        Path | None,
        typer.Option("--target-dir", help="Custom UC tools target directory."),
    ] = None,
) -> None:
    """Install the Cipher Crest Universal Constructor tool into Code Puppy (`bento.cipher_crest`)."""
    res = install_into_code_puppy(target_dir=target_dir)
    console.print_json(json.dumps(res, indent=2))


if __name__ == "__main__":
    app()
