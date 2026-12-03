"""Cipher Crest: Standards-governed cryptographic envelope, JWK/SSH/PEM key, FIPS digest, and SPDX/CycloneDX SBOM engine."""

from __future__ import annotations

from cipher_crest.engine import (
    CRL_SCHEMA_VERSION,
    EXECUTION_RECEIPT_PREDICATE_TYPE,
    INTOTO_STATEMENT_TYPE,
    TRUST_ROOT_SCHEMA_VERSION,
    HashManifestReport,
    JwkInspectionReport,
    JwkKeySummary,
    JwtInspectionReport,
    SbomAuditReport,
    SbomComponentSummary,
    SshKeyReport,
    build_intoto_execution_statement,
    canonical_jcs_sha256,
    canonicalize_jcs,
    compute_artifact_digests,
    create_crl_jws,
    create_trust_root_manifest,
    generate_and_audit_sbom,
    generate_ed25519_keypair,
    inspect_and_verify_jwt,
    inspect_jwk,
    inspect_openssh_pubkey,
    inspect_pem_artifact,
    reinitialize_key_epoch,
    resolve_epoch_key_for_seq,
    revoke_key_epoch,
    rotate_key_epoch,
    sign_host_attestation,
    sign_jws_eddsa,
    sign_worker_claim,
    verify_crl_jws,
    verify_host_attestation,
    verify_jws_eddsa,
    verify_trust_root_manifest,
    verify_worker_claim,
)
from cipher_crest.standards import (
    CRYPTO_STANDARDS_REGISTRY,
    CryptoFinding,
    CryptoStandardSpec,
    CryptoValidationReport,
    get_standard_spec,
    list_standards,
)

__version__ = "0.1.0"


def __getattr__(name: str):
    if name == "render_security_crest_card":
        from cipher_crest.visual_feedback import render_security_crest_card

        return render_security_crest_card
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")

__all__ = [
    "__version__",
    "CRL_SCHEMA_VERSION",
    "CRYPTO_STANDARDS_REGISTRY",
    "CryptoFinding",
    "CryptoStandardSpec",
    "CryptoValidationReport",
    "EXECUTION_RECEIPT_PREDICATE_TYPE",
    "HashManifestReport",
    "INTOTO_STATEMENT_TYPE",
    "JwkInspectionReport",
    "JwkKeySummary",
    "JwtInspectionReport",
    "SbomAuditReport",
    "SbomComponentSummary",
    "SshKeyReport",
    "TRUST_ROOT_SCHEMA_VERSION",
    "build_intoto_execution_statement",
    "canonical_jcs_sha256",
    "canonicalize_jcs",
    "compute_artifact_digests",
    "create_crl_jws",
    "create_trust_root_manifest",
    "generate_and_audit_sbom",
    "generate_ed25519_keypair",
    "get_standard_spec",
    "inspect_and_verify_jwt",
    "inspect_jwk",
    "inspect_openssh_pubkey",
    "inspect_pem_artifact",
    "list_standards",
    "reinitialize_key_epoch",
    "render_security_crest_card",
    "resolve_epoch_key_for_seq",
    "revoke_key_epoch",
    "rotate_key_epoch",
    "sign_host_attestation",
    "sign_jws_eddsa",
    "sign_worker_claim",
    "verify_crl_jws",
    "verify_host_attestation",
    "verify_jws_eddsa",
    "verify_trust_root_manifest",
    "verify_worker_claim",
]
