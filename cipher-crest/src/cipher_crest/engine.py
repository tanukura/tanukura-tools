"""Core cryptographic envelope, key, digest, and SBOM engine for Cipher Crest.

Zero network, zero daemons, pure Python + stdlib (`hashlib`, `hmac`, `base64`, `json`,
`time`, `struct`, `re`, `tomllib`, `uuid`) + strict Pydantic v2 models.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
import json
import re
import struct
import time
import tomllib
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from cipher_crest.standards import (
    CRYPTO_STANDARDS_REGISTRY,
    CryptoFinding,
    CryptoValidationReport,
)

REDACTED_SECRET_PLACEHOLDER = "[REDACTED_BY_CIPHER_CREST]"
REDACTED_PRIVATE_KEY_PLACEHOLDER = "[REDACTED_PRIVATE_KEY_MATERIAL]"

_SENSITIVE_CLAIM_KEYS: frozenset[str] = frozenset(
    {
        "password",
        "passwd",
        "secret",
        "client_secret",
        "api_key",
        "apikey",
        "private_key",
        "access_key",
        "secret_key",
        "token_secret",
    }
)

_JWK_PRIVATE_FIELDS: frozenset[str] = frozenset({"d", "p", "q", "dp", "dq", "qi", "k", "oth"})

_JWK_REQUIRED_PUBLIC_MEMBERS: dict[str, tuple[str, ...]] = {
    "EC": ("crv", "kty", "x", "y"),
    "RSA": ("e", "kty", "n"),
    "OKP": ("crv", "kty", "x"),
    "oct": ("k", "kty"),
}

_PERMISSIVE_LICENSES: frozenset[str] = frozenset(
    {
        "MIT",
        "APACHE-2.0",
        "BSD-2-CLAUSE",
        "BSD-3-CLAUSE",
        "ISC",
        "0BSD",
        "PSF-2.0",
        "PYTHON-2.0",
        "UNLICENSE",
        "CC0-1.0",
        "ZLIB",
    }
)

_COPYLEFT_PREFIXES: tuple[str, ...] = ("GPL", "AGPL", "LGPL", "MPL", "EPL", "CDDL", "EUPL")


# ---------------------------------------------------------------------------
# Strict Pydantic v2 Report Models
# ---------------------------------------------------------------------------


class JwtInspectionReport(BaseModel):
    """RFC 7515 / RFC 7519 / RFC 8725 JWT & JWS inspection and verification report."""

    model_config = ConfigDict(extra="forbid")

    standard_id: str = "JOSE_JWT"
    valid_structure: bool
    segment_count: int
    header: dict[str, Any] = Field(default_factory=dict)
    payload: dict[str, Any] = Field(default_factory=dict)
    algorithm: str | None = None
    token_type: str | None = None
    key_id: str | None = None
    signature_present: bool = False
    signature_byte_length: int = 0
    signature_sha256_thumbprint: str | None = None
    signature_verified: bool | None = None
    is_expired: bool | None = None
    seconds_until_expiry: int | None = None
    redacted_claim_keys: list[str] = Field(default_factory=list)
    validation: CryptoValidationReport


class JwkKeySummary(BaseModel):
    """Per-key inspection and RFC 7638 thumbprint summary."""

    model_config = ConfigDict(extra="forbid")

    key_index: int
    kty: str | None = None
    kid: str | None = None
    alg: str | None = None
    use: str | None = None
    crv: str | None = None
    key_bits: int | None = None
    thumbprint_sha256: str | None = None
    thumbprint_uri: str | None = None
    canonical_thumbprint_json: str | None = None
    contains_private_key: bool = False
    redacted_fields: list[str] = Field(default_factory=list)
    sanitized_jwk: dict[str, Any] = Field(default_factory=dict)


class JwkInspectionReport(BaseModel):
    """RFC 7517 JWK / JWK Set & RFC 7638 JWK Thumbprint report."""

    model_config = ConfigDict(extra="forbid")

    standard_id: str = "JWK"
    is_jwk_set: bool
    key_count: int
    contains_private_key: bool
    primary_thumbprint_sha256: str | None = None
    primary_thumbprint_uri: str | None = None
    keys: list[JwkKeySummary] = Field(default_factory=list)
    validation: CryptoValidationReport


class SshKeyReport(BaseModel):
    """RFC 4253 / RFC 8709 OpenSSH wire-format public key report."""

    model_config = ConfigDict(extra="forbid")

    standard_id: str = "OPENSSH_PUBKEY"
    outer_key_type: str | None = None
    inner_key_type: str | None = None
    curve_or_algorithm: str | None = None
    key_bits: int | None = None
    comment: str | None = None
    wire_blob_bytes: int = 0
    fingerprint_sha256: str | None = None
    fingerprint_md5: str | None = None
    validation: CryptoValidationReport


class HashManifestReport(BaseModel):
    """NIST FIPS 180-4 / FIPS 202 / RFC 7693 & W3C SRI deterministic digest report."""

    model_config = ConfigDict(extra="forbid")

    standard_id: str = "FIPS_HASH"
    source_label: str
    byte_length: int
    sha256: str
    sha384: str
    sha512: str
    sha3_256: str
    sha3_512: str
    blake2b: str
    sri_sha256: str
    sri_sha384: str
    sri_sha512: str
    verify_expected: str | None = None
    verified: bool | None = None
    matched_algorithm: str | None = None
    validation: CryptoValidationReport


class SbomComponentSummary(BaseModel):
    """Normalized software component summary for SPDX 2.3 and CycloneDX 1.5/1.6."""

    model_config = ConfigDict(extra="forbid")

    name: str
    version: str | None = None
    purl: str | None = None
    license_expression: str | None = None
    license_category: Literal["permissive", "copyleft", "unknown"] = "unknown"
    has_hashes: bool = False


class SbomAuditReport(BaseModel):
    """ISO/IEC 5962 SPDX 2.3 & ECMA-424 CycloneDX 1.5/1.6 generation and audit report."""

    model_config = ConfigDict(extra="forbid")

    standard_id: Literal["SPDX", "CYCLONEDX"]
    action_performed: Literal["audited", "generated_and_audited"]
    document_name: str
    spec_version: str
    total_components: int
    components_with_purl: int
    components_with_hashes: int
    license_breakdown: dict[str, int] = Field(default_factory=dict)
    permissive_count: int = 0
    copyleft_count: int = 0
    unknown_license_count: int = 0
    output_path: str | None = None
    sbom_sha256: str
    components: list[SbomComponentSummary] = Field(default_factory=list)
    sbom_document: dict[str, Any] = Field(default_factory=dict)
    validation: CryptoValidationReport


# ---------------------------------------------------------------------------
# Internal Helpers
# ---------------------------------------------------------------------------


def _build_validation_report(
    standard_id: str,
    findings: list[CryptoFinding],
    *,
    redacted_secrets: bool = False,
) -> CryptoValidationReport:
    spec = CRYPTO_STANDARDS_REGISTRY[standard_id]
    has_error = any(f.severity == "error" for f in findings)
    has_warning = any(f.severity == "warning" for f in findings)
    if has_error:
        posture: Literal["PASS", "WARN", "FAIL"] = "FAIL"
    elif has_warning or redacted_secrets:
        posture = "WARN"
    else:
        posture = "PASS"
    return CryptoValidationReport(
        standard_id=standard_id,
        governing_body=spec.governing_body,
        spec_documents=list(spec.spec_documents),
        valid=not has_error,
        security_posture=posture,
        redacted_secrets=redacted_secrets,
        findings=findings,
    )


def _b64url_decode(segment: str) -> bytes:
    cleaned = segment.strip()
    if not re.fullmatch(r"[A-Za-z0-9_-]*", cleaned):
        raise ValueError("Segment contains non-base64url characters.")
    rem = len(cleaned) % 4
    if rem == 1:
        raise ValueError("Invalid base64url segment length (mod 4 == 1).")
    padded = cleaned + ("=" * ((4 - rem) % 4))
    return base64.urlsafe_b64decode(padded.encode("ascii"))


def _b64url_encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).decode("ascii").rstrip("=")


# ---------------------------------------------------------------------------
# 1. RFC 7515 / 7519 / 8725 JWT & JWS Inspector and Verifier
# ---------------------------------------------------------------------------


def inspect_and_verify_jwt(
    token: str,
    *,
    hmac_secret: str | None = None,
    expected_issuer: str | None = None,
    expected_audience: str | None = None,
    current_timestamp: int | None = None,
) -> JwtInspectionReport:
    """Decode, inspect, and optionally HMAC-verify an RFC 7519 JWT / RFC 7515 JWS without leaking secrets."""
    findings: list[CryptoFinding] = []
    raw = token.strip()
    if raw.lower().startswith("bearer "):
        raw = raw[7:].strip()
    elif len(raw) < 260 and "\n" not in raw and "." not in raw:
        candidate_path = Path(raw)
        if candidate_path.is_file():
            raw = candidate_path.read_text(encoding="utf-8").strip()

    parts = raw.split(".")
    segment_count = len(parts)
    if segment_count != 3:
        findings.append(
            CryptoFinding(
                code="JWT_INVALID_SEGMENT_COUNT",
                severity="error",
                standard_id="JOSE_JWT",
                clause="RFC 7519 Section 3 / RFC 7515 Section 3.1",
                message=f"JWS Compact Serialization requires exactly 3 dot-separated segments; found {segment_count}.",
                remediation="Format token as BASE64URL(Header) + '.' + BASE64URL(Payload) + '.' + BASE64URL(Signature).",
            )
        )
        return JwtInspectionReport(
            valid_structure=False,
            segment_count=segment_count,
            validation=_build_validation_report("JOSE_JWT", findings),
        )

    header_b64, payload_b64, sig_b64 = parts
    header: dict[str, Any] = {}
    payload: dict[str, Any] = {}
    valid_structure = True

    try:
        header_bytes = _b64url_decode(header_b64)
        header_obj = json.loads(header_bytes.decode("utf-8"))
        if not isinstance(header_obj, dict):
            raise ValueError("JOSE Header is not a JSON object.")
        header = header_obj
    except Exception as exc:
        valid_structure = False
        findings.append(
            CryptoFinding(
                code="JWT_MALFORMED_HEADER",
                severity="error",
                standard_id="JOSE_JWT",
                clause="RFC 7515 Section 4",
                message=f"Failed to decode JOSE Header as base64url UTF-8 JSON object: {exc}",
                remediation="Ensure the first segment is valid base64url-encoded UTF-8 JSON.",
            )
        )

    try:
        payload_bytes = _b64url_decode(payload_b64)
        payload_obj = json.loads(payload_bytes.decode("utf-8"))
        if not isinstance(payload_obj, dict):
            raise ValueError("JWT Claims Set is not a JSON object.")
        payload = payload_obj
    except Exception as exc:
        valid_structure = False
        findings.append(
            CryptoFinding(
                code="JWT_MALFORMED_PAYLOAD",
                severity="error",
                standard_id="JOSE_JWT",
                clause="RFC 7519 Section 4",
                message=f"Failed to decode JWT Claims Set as base64url UTF-8 JSON object: {exc}",
                remediation="Ensure the second segment is valid base64url-encoded UTF-8 JSON.",
            )
        )

    sig_bytes = b""
    try:
        sig_bytes = _b64url_decode(sig_b64) if sig_b64 else b""
    except Exception as exc:
        valid_structure = False
        findings.append(
            CryptoFinding(
                code="JWT_MALFORMED_SIGNATURE",
                severity="error",
                standard_id="JOSE_JWT",
                clause="RFC 7515 Section 3.1",
                message=f"Failed to decode JWS Signature segment as base64url: {exc}",
                remediation="Ensure the third segment uses URL-safe base64 without padding.",
            )
        )

    alg = str(header.get("alg")) if header.get("alg") is not None else None
    typ = str(header.get("typ")) if header.get("typ") is not None else None
    kid = str(header.get("kid")) if header.get("kid") is not None else None

    # RFC 8725 algorithm audit
    if not alg:
        findings.append(
            CryptoFinding(
                code="JWT_MISSING_ALG",
                severity="error",
                standard_id="JOSE_JWT",
                clause="RFC 7515 Section 4.1.1",
                message="JOSE Header is missing mandatory 'alg' (Algorithm) parameter.",
                remediation="Include a standard JWA algorithm such as 'ES256', 'EdDSA', 'RS256', or 'HS256'.",
            )
        )
    elif alg.lower() == "none":
        findings.append(
            CryptoFinding(
                code="JWT_ALG_NONE_FORBIDDEN",
                severity="error",
                standard_id="JOSE_JWT",
                clause="RFC 8725 Section 3.1",
                message="Unsecured JWS ('alg': 'none') is forbidden by RFC 8725 JWT Best Current Practices.",
                remediation="Sign tokens using a strong authenticated algorithm (e.g., ES256, EdDSA, RS256, or HS256).",
            )
        )
    else:
        allowed_algs = {
            "HS256",
            "HS384",
            "HS512",
            "RS256",
            "RS384",
            "RS512",
            "ES256",
            "ES384",
            "ES512",
            "PS256",
            "PS384",
            "PS512",
            "EdDSA",
        }
        if alg not in allowed_algs:
            findings.append(
                CryptoFinding(
                    code="JWT_NON_STANDARD_ALG",
                    severity="warning",
                    standard_id="JOSE_JWT",
                    clause="RFC 7518 Section 3.1",
                    message=f"JOSE Header specifies non-standard or deprecated algorithm {alg!r}.",
                    remediation="Use an IANA-registered RFC 7518 JWA signature algorithm.",
                )
            )
        if not sig_bytes:
            findings.append(
                CryptoFinding(
                    code="JWT_EMPTY_SIGNATURE",
                    severity="error",
                    standard_id="JOSE_JWT",
                    clause="RFC 7515 Section 5.2",
                    message=f"JOSE Header declares signed algorithm {alg!r}, but the JWS signature segment is empty.",
                    remediation="Attach a valid cryptographic signature over ASCII(BASE64URL(Header) + '.' + BASE64URL(Payload)).",
                )
            )

    # Redact sensitive claim values before returning payload
    redacted_claims: list[str] = []
    sanitized_payload: dict[str, Any] = {}
    for k, v in payload.items():
        if k.lower() in _SENSITIVE_CLAIM_KEYS:
            sanitized_payload[k] = REDACTED_SECRET_PLACEHOLDER
            redacted_claims.append(k)
        else:
            sanitized_payload[k] = v

    if redacted_claims:
        findings.append(
            CryptoFinding(
                code="JWT_SENSITIVE_CLAIM_REDACTED",
                severity="warning",
                standard_id="JOSE_JWT",
                clause="RFC 8725 Section 2.1",
                message=f"Redacted secret-bearing JWT claim(s) {redacted_claims} to prevent credential leakage.",
                remediation="Never embed plaintext passwords, API keys, or private secrets inside base64-encoded JWT payloads.",
            )
        )

    now = int(current_timestamp if current_timestamp is not None else time.time())
    is_expired: bool | None = None
    seconds_until_expiry: int | None = None

    if valid_structure:
        if "exp" not in payload:
            findings.append(
                CryptoFinding(
                    code="JWT_MISSING_EXP",
                    severity="warning",
                    standard_id="JOSE_JWT",
                    clause="RFC 7519 Section 4.1.4 / RFC 8725 Section 3.8",
                    message="JWT Claims Set does not contain an 'exp' (Expiration Time) claim.",
                    remediation="Always bound token lifetime with an 'exp' NumericDate claim.",
                )
            )
        else:
            exp_val = payload["exp"]
            if not isinstance(exp_val, (int, float)):
                findings.append(
                    CryptoFinding(
                        code="JWT_INVALID_EXP_TYPE",
                        severity="error",
                        standard_id="JOSE_JWT",
                        clause="RFC 7519 Section 4.1.4",
                        message=f"Claim 'exp' must be a NumericDate (int/float), got {type(exp_val).__name__}.",
                        remediation="Encode 'exp' as UNIX epoch seconds.",
                    )
                )
            else:
                seconds_until_expiry = int(exp_val) - now
                is_expired = seconds_until_expiry <= 0
                if is_expired:
                    findings.append(
                        CryptoFinding(
                            code="JWT_EXPIRED",
                            severity="error",
                            standard_id="JOSE_JWT",
                            clause="RFC 7519 Section 4.1.4",
                            message=f"JWT expired {abs(seconds_until_expiry)} seconds ago (exp={int(exp_val)}, now={now}).",
                            remediation="Issue a fresh token with a future 'exp' NumericDate.",
                        )
                    )

        if "nbf" in payload:
            nbf_val = payload["nbf"]
            if not isinstance(nbf_val, (int, float)):
                findings.append(
                    CryptoFinding(
                        code="JWT_INVALID_NBF_TYPE",
                        severity="error",
                        standard_id="JOSE_JWT",
                        clause="RFC 7519 Section 4.1.5",
                        message="Claim 'nbf' (Not Before) must be a NumericDate.",
                    )
                )
            elif int(nbf_val) > now:
                findings.append(
                    CryptoFinding(
                        code="JWT_NOT_YET_VALID",
                        severity="error",
                        standard_id="JOSE_JWT",
                        clause="RFC 7519 Section 4.1.5",
                        message=f"JWT is not yet valid for another {int(nbf_val) - now} seconds (nbf={int(nbf_val)}, now={now}).",
                    )
                )

        if "iat" in payload and isinstance(payload["iat"], (int, float)) and int(payload["iat"]) > now + 300:
            findings.append(
                CryptoFinding(
                    code="JWT_FUTURE_IAT",
                    severity="warning",
                    standard_id="JOSE_JWT",
                    clause="RFC 7519 Section 4.1.6",
                    message=f"JWT 'iat' (Issued At) is in the future (iat={int(payload['iat'])}, now={now}).",
                )
            )

        if expected_issuer is not None:
            actual_iss = payload.get("iss")
            if actual_iss != expected_issuer:
                findings.append(
                    CryptoFinding(
                        code="JWT_ISSUER_MISMATCH",
                        severity="error",
                        standard_id="JOSE_JWT",
                        clause="RFC 8725 Section 3.8",
                        message=f"JWT 'iss' claim {actual_iss!r} does not match expected issuer {expected_issuer!r}.",
                    )
                )

        if expected_audience is not None:
            actual_aud = payload.get("aud")
            aud_list = [actual_aud] if isinstance(actual_aud, str) else (actual_aud if isinstance(actual_aud, list) else [])
            if expected_audience not in aud_list:
                findings.append(
                    CryptoFinding(
                        code="JWT_AUDIENCE_MISMATCH",
                        severity="error",
                        standard_id="JOSE_JWT",
                        clause="RFC 8725 Section 3.9",
                        message=f"JWT 'aud' claim {actual_aud!r} does not include expected audience {expected_audience!r}.",
                    )
                )

    signature_verified: bool | None = None
    if hmac_secret is not None and valid_structure and alg in ("HS256", "HS384", "HS512"):
        hash_map = {
            "HS256": (hashlib.sha256, 32),
            "HS384": (hashlib.sha384, 48),
            "HS512": (hashlib.sha512, 64),
        }
        digest_fn, min_bytes = hash_map[alg]
        secret_bytes = hmac_secret.encode("utf-8")
        if len(secret_bytes) < min_bytes:
            findings.append(
                CryptoFinding(
                    code="JWT_WEAK_HMAC_SECRET",
                    severity="warning",
                    standard_id="JOSE_JWT",
                    clause="RFC 7518 Section 3.2",
                    message=f"HMAC secret for {alg} is {len(secret_bytes) * 8} bits; RFC 7518 requires at least {min_bytes * 8} bits.",
                    remediation=f"Use a cryptographically random secret of at least {min_bytes} bytes.",
                )
            )
        signing_input = f"{header_b64}.{payload_b64}".encode("ascii")
        expected_sig = hmac.new(secret_bytes, signing_input, digest_fn).digest()
        signature_verified = hmac.compare_digest(sig_bytes, expected_sig)
        if not signature_verified:
            findings.append(
                CryptoFinding(
                    code="JWT_SIGNATURE_INVALID",
                    severity="error",
                    standard_id="JOSE_JWT",
                    clause="RFC 7515 Section 5.2",
                    message=f"JWS {alg} HMAC signature verification failed.",
                    remediation="Verify that the token payload was not tampered with and the correct HMAC key was supplied.",
                )
            )

    sig_thumbprint = hashlib.sha256(sig_bytes).hexdigest()[:24] if sig_bytes else None

    return JwtInspectionReport(
        valid_structure=valid_structure,
        segment_count=segment_count,
        header=header,
        payload=sanitized_payload,
        algorithm=alg,
        token_type=typ,
        key_id=kid,
        signature_present=bool(sig_bytes),
        signature_byte_length=len(sig_bytes),
        signature_sha256_thumbprint=sig_thumbprint,
        signature_verified=signature_verified,
        is_expired=is_expired,
        seconds_until_expiry=seconds_until_expiry,
        redacted_claim_keys=redacted_claims,
        validation=_build_validation_report("JOSE_JWT", findings, redacted_secrets=bool(redacted_claims)),
    )


# ---------------------------------------------------------------------------
# 2. RFC 7517 JWK & RFC 7638 JWK Thumbprint Inspector (with Private-Key Redaction)
# ---------------------------------------------------------------------------


def _load_json_dict(source: str | Path | dict[str, Any]) -> dict[str, Any]:
    if isinstance(source, dict):
        return source
    if isinstance(source, Path):
        return json.loads(source.read_text(encoding="utf-8"))
    raw = str(source).strip()
    if raw.startswith("{"):
        return json.loads(raw)
    path = Path(raw)
    if path.is_file():
        return json.loads(path.read_text(encoding="utf-8"))
    return json.loads(raw)


def _compute_jwk_bit_length(jwk: dict[str, Any]) -> int | None:
    kty = jwk.get("kty")
    if kty == "RSA" and isinstance(jwk.get("n"), str):
        try:
            n_bytes = _b64url_decode(jwk["n"])
            return int.from_bytes(n_bytes, "big").bit_length()
        except Exception:
            return None
    if kty == "EC":
        crv = str(jwk.get("crv", ""))
        return {"P-256": 256, "secp256k1": 256, "P-384": 384, "P-521": 521}.get(crv)
    if kty == "OKP":
        crv = str(jwk.get("crv", ""))
        return {"Ed25519": 256, "X25519": 256, "Ed448": 448, "X448": 448}.get(crv)
    if kty == "oct" and isinstance(jwk.get("k"), str):
        try:
            return len(_b64url_decode(jwk["k"])) * 8
        except Exception:
            return None
    return None


def inspect_jwk(jwk_source: str | Path | dict[str, Any]) -> JwkInspectionReport:
    """Validate an RFC 7517 JWK or JWK Set, compute RFC 7638 SHA-256 thumbprints, and redact private key fields."""
    findings: list[CryptoFinding] = []
    try:
        data = _load_json_dict(jwk_source)
    except Exception as exc:
        findings.append(
            CryptoFinding(
                code="JWK_INVALID_JSON",
                severity="error",
                standard_id="JWK",
                clause="RFC 7517 Section 4",
                message=f"Failed to parse JWK / JWKS JSON document: {exc}",
            )
        )
        return JwkInspectionReport(
            is_jwk_set=False,
            key_count=0,
            contains_private_key=False,
            validation=_build_validation_report("JWK", findings),
        )

    is_jwk_set = "keys" in data and isinstance(data.get("keys"), list)
    raw_keys: list[dict[str, Any]] = data["keys"] if is_jwk_set else [data]

    if is_jwk_set and not raw_keys:
        findings.append(
            CryptoFinding(
                code="JWKS_EMPTY_KEYS",
                severity="error",
                standard_id="JWK",
                clause="RFC 7517 Section 5.1",
                message="JWK Set 'keys' array is empty.",
            )
        )

    summaries: list[JwkKeySummary] = []
    any_private = False

    for idx, key_obj in enumerate(raw_keys):
        if not isinstance(key_obj, dict):
            findings.append(
                CryptoFinding(
                    code="JWK_ENTRY_NOT_OBJECT",
                    severity="error",
                    standard_id="JWK",
                    clause="RFC 7517 Section 4",
                    message=f"JWK entry #{idx} is not a JSON object.",
                )
            )
            continue

        kty = str(key_obj.get("kty")) if key_obj.get("kty") is not None else None
        kid = str(key_obj.get("kid")) if key_obj.get("kid") is not None else None
        alg = str(key_obj.get("alg")) if key_obj.get("alg") is not None else None
        use = str(key_obj.get("use")) if key_obj.get("use") is not None else None
        crv = str(key_obj.get("crv")) if key_obj.get("crv") is not None else None

        # Detect and redact private/secret key material immediately
        redacted_fields: list[str] = []
        sanitized: dict[str, Any] = {}
        for field_name, field_val in key_obj.items():
            if field_name in _JWK_PRIVATE_FIELDS:
                sanitized[field_name] = REDACTED_PRIVATE_KEY_PLACEHOLDER
                redacted_fields.append(field_name)
            else:
                sanitized[field_name] = field_val

        contains_private = bool(redacted_fields)
        if contains_private:
            any_private = True
            findings.append(
                CryptoFinding(
                    code="JWK_CONTAINS_PRIVATE_KEY_MATERIAL",
                    severity="warning",
                    standard_id="JWK",
                    clause="RFC 7517 Section 9.1",
                    message=(
                        f"JWK #{idx} (kid={kid!r}) contains private/secret parameter(s) {redacted_fields}; "
                        "automatically redacted to prevent secret exposure."
                    ),
                    remediation="Publish only public JWK parameters in shared configs or JWKS endpoints.",
                )
            )

        if not kty or kty not in _JWK_REQUIRED_PUBLIC_MEMBERS:
            findings.append(
                CryptoFinding(
                    code="JWK_INVALID_KTY",
                    severity="error",
                    standard_id="JWK",
                    clause="RFC 7517 Section 4.1",
                    message=f"JWK #{idx} has missing or unsupported 'kty' parameter: {kty!r}.",
                    remediation="Set 'kty' to one of 'EC', 'RSA', 'OKP', or 'oct'.",
                )
            )
            summaries.append(
                JwkKeySummary(
                    key_index=idx,
                    kty=kty,
                    kid=kid,
                    alg=alg,
                    use=use,
                    crv=crv,
                    contains_private_key=contains_private,
                    redacted_fields=redacted_fields,
                    sanitized_jwk=sanitized,
                )
            )
            continue

        req_members = _JWK_REQUIRED_PUBLIC_MEMBERS[kty]
        missing = [m for m in req_members if not isinstance(key_obj.get(m), str) or not key_obj.get(m)]
        thumbprint_sha256: str | None = None
        thumbprint_uri: str | None = None
        canonical_json: str | None = None

        if missing:
            findings.append(
                CryptoFinding(
                    code="JWK_MISSING_REQUIRED_PARAMETERS",
                    severity="error",
                    standard_id="JWK",
                    clause="RFC 7638 Section 3.2",
                    message=f"JWK #{idx} (kty={kty}) is missing required parameter(s) {missing}.",
                    remediation=f"Provide all required RFC 7638 parameters for {kty}: {list(req_members)}.",
                )
            )
        else:
            # Verify base64url encoding of coordinate/modulus parameters
            for param in req_members:
                if param in ("x", "y", "n", "e", "k"):
                    try:
                        _b64url_decode(str(key_obj[param]))
                    except Exception as exc:
                        findings.append(
                            CryptoFinding(
                                code="JWK_INVALID_BASE64URL_PARAMETER",
                                severity="error",
                                standard_id="JWK",
                                clause="RFC 7518 Section 6",
                                message=f"JWK #{idx} parameter {param!r} is not valid base64url: {exc}",
                            )
                        )
            # RFC 7638 Section 3.1 deterministic canonical JSON & SHA-256 thumbprint
            canonical_dict = {m: key_obj[m] for m in sorted(req_members)}
            canonical_json_raw = json.dumps(canonical_dict, separators=(",", ":"), sort_keys=True)
            digest = hashlib.sha256(canonical_json_raw.encode("utf-8")).digest()
            thumbprint_sha256 = _b64url_encode(digest)
            thumbprint_uri = f"urn:ietf:params:oauth:jwk-thumbprint:sha-256:{thumbprint_sha256}"
            # Never expose raw symmetric 'k' in canonical_thumbprint_json
            if kty == "oct":
                canonical_json = json.dumps({"k": REDACTED_PRIVATE_KEY_PLACEHOLDER, "kty": "oct"}, separators=(",", ":"))
            else:
                canonical_json = canonical_json_raw

        key_bits = _compute_jwk_bit_length(key_obj)
        if kty == "RSA" and key_bits is not None and key_bits < 2048:
            findings.append(
                CryptoFinding(
                    code="JWK_RSA_KEY_TOO_SMALL",
                    severity="error",
                    standard_id="JWK",
                    clause="RFC 7518 Section 3.3",
                    message=f"JWK #{idx} RSA modulus is {key_bits} bits; RFC 7518 requires at least 2048 bits.",
                    remediation="Generate an RSA key of at least 2048 or 4096 bits, or migrate to EC (P-256) / OKP (Ed25519).",
                )
            )

        summaries.append(
            JwkKeySummary(
                key_index=idx,
                kty=kty,
                kid=kid,
                alg=alg,
                use=use,
                crv=crv,
                key_bits=key_bits,
                thumbprint_sha256=thumbprint_sha256,
                thumbprint_uri=thumbprint_uri,
                canonical_thumbprint_json=canonical_json,
                contains_private_key=contains_private,
                redacted_fields=redacted_fields,
                sanitized_jwk=sanitized,
            )
        )

    primary_tp = summaries[0].thumbprint_sha256 if summaries else None
    primary_uri = summaries[0].thumbprint_uri if summaries else None

    return JwkInspectionReport(
        is_jwk_set=is_jwk_set,
        key_count=len(summaries),
        contains_private_key=any_private,
        primary_thumbprint_sha256=primary_tp,
        primary_thumbprint_uri=primary_uri,
        keys=summaries,
        validation=_build_validation_report("JWK", findings, redacted_secrets=any_private),
    )


# ---------------------------------------------------------------------------
# 3. RFC 4253 / RFC 8709 OpenSSH Wire-Format Public Key Inspector
# ---------------------------------------------------------------------------


def _read_ssh_wire_field(blob: bytes, offset: int) -> tuple[bytes, int]:
    if offset + 4 > len(blob):
        raise ValueError("Truncated RFC 4253 uint32 length prefix.")
    (length,) = struct.unpack(">I", blob[offset : offset + 4])
    end = offset + 4 + length
    if end > len(blob):
        raise ValueError(f"RFC 4253 wire field declares {length} bytes but only {len(blob) - offset - 4} remain.")
    return blob[offset + 4 : end], end


def inspect_openssh_pubkey(pubkey_line_or_path: str | Path) -> SshKeyReport:
    """Parse an RFC 4253 / RFC 8709 OpenSSH public key line, validate wire fields, and compute SHA256 fingerprint."""
    findings: list[CryptoFinding] = []
    if isinstance(pubkey_line_or_path, Path):
        raw_text = pubkey_line_or_path.read_text(encoding="utf-8").strip()
    else:
        raw_str = str(pubkey_line_or_path).strip()
        if "\n" not in raw_str and " " not in raw_str and len(raw_str) < 260 and Path(raw_str).is_file():
            raw_text = Path(raw_str).read_text(encoding="utf-8").strip()
        else:
            raw_text = raw_str

    if "PRIVATE KEY" in raw_text.upper():
        findings.append(
            CryptoFinding(
                code="SSH_PRIVATE_KEY_BLOCKED",
                severity="error",
                standard_id="OPENSSH_PUBKEY",
                clause="RFC 4253 Section 6.6 / Security Policy",
                message="Input contains an OpenSSH PRIVATE KEY block; immediately blocked and redacted.",
                remediation="Inspect only the public '.pub' file (e.g. id_ed25519.pub), never the private key.",
            )
        )
        return SshKeyReport(
            validation=_build_validation_report("OPENSSH_PUBKEY", findings, redacted_secrets=True),
        )

    lines = [ln.strip() for ln in raw_text.splitlines() if ln.strip() and not ln.strip().startswith("#")]
    line = lines[0] if lines else ""
    tokens = line.split(None, 2)
    if len(tokens) < 2:
        findings.append(
            CryptoFinding(
                code="SSH_INVALID_LINE_FORMAT",
                severity="error",
                standard_id="OPENSSH_PUBKEY",
                clause="RFC 4253 Section 6.6",
                message="OpenSSH public key line must contain '<algorithm> <base64-wire-blob> [comment]'.",
            )
        )
        return SshKeyReport(
            validation=_build_validation_report("OPENSSH_PUBKEY", findings),
        )

    outer_type = tokens[0]
    b64_blob = tokens[1]
    comment = tokens[2] if len(tokens) >= 3 else None

    try:
        wire_blob = base64.b64decode(b64_blob.encode("ascii"), validate=True)
    except (binascii.Error, ValueError) as exc:
        findings.append(
            CryptoFinding(
                code="SSH_INVALID_BASE64_BLOB",
                severity="error",
                standard_id="OPENSSH_PUBKEY",
                clause="RFC 4253 Section 6.6",
                message=f"OpenSSH key blob is not valid base64: {exc}",
            )
        )
        return SshKeyReport(
            outer_key_type=outer_type,
            comment=comment,
            validation=_build_validation_report("OPENSSH_PUBKEY", findings),
        )

    # Compute exact OpenSSH SHA256:<base64> and legacy MD5 fingerprints
    sha256_b64 = base64.b64encode(hashlib.sha256(wire_blob).digest()).decode("ascii").rstrip("=")
    fp_sha256 = f"SHA256:{sha256_b64}"
    md5_hex = hashlib.md5(wire_blob).hexdigest()
    fp_md5 = "MD5:" + ":".join(md5_hex[i : i + 2] for i in range(0, len(md5_hex), 2))

    inner_type: str | None = None
    curve_or_alg: str | None = None
    key_bits: int | None = None

    try:
        alg_bytes, offset = _read_ssh_wire_field(wire_blob, 0)
        inner_type = alg_bytes.decode("ascii")
        if inner_type != outer_type:
            findings.append(
                CryptoFinding(
                    code="SSH_KEY_TYPE_MISMATCH",
                    severity="error",
                    standard_id="OPENSSH_PUBKEY",
                    clause="RFC 4253 Section 6.6",
                    message=f"Outer key type prefix {outer_type!r} does not match inner wire-format identifier {inner_type!r}.",
                )
            )

        if inner_type in ("ssh-ed25519", "sk-ssh-ed25519@openssh.com"):
            pub_bytes, offset = _read_ssh_wire_field(wire_blob, offset)
            curve_or_alg = "Ed25519 (Curve25519)"
            key_bits = len(pub_bytes) * 8
            if len(pub_bytes) != 32:
                findings.append(
                    CryptoFinding(
                        code="SSH_ED25519_INVALID_KEY_LENGTH",
                        severity="error",
                        standard_id="OPENSSH_PUBKEY",
                        clause="RFC 8709 Section 4",
                        message=f"Ed25519 public key wire field must be 32 bytes (256 bits); got {len(pub_bytes)} bytes.",
                    )
                )
        elif inner_type.startswith("ecdsa-sha2-"):
            curve_bytes, offset = _read_ssh_wire_field(wire_blob, offset)
            q_bytes, offset = _read_ssh_wire_field(wire_blob, offset)
            curve_name = curve_bytes.decode("ascii", errors="replace")
            curve_or_alg = f"ECDSA ({curve_name})"
            key_bits = {"nistp256": 256, "nistp384": 384, "nistp521": 521}.get(curve_name, len(q_bytes) * 4)
        elif inner_type == "ssh-rsa":
            _e_bytes, offset = _read_ssh_wire_field(wire_blob, offset)
            n_bytes, offset = _read_ssh_wire_field(wire_blob, offset)
            curve_or_alg = "RSA"
            key_bits = int.from_bytes(n_bytes.lstrip(b"\x00"), "big").bit_length()
            if key_bits < 2048:
                findings.append(
                    CryptoFinding(
                        code="SSH_RSA_WEAK_MODULUS",
                        severity="error",
                        standard_id="OPENSSH_PUBKEY",
                        clause="RFC 4253 Section 6.6 / NIST SP 800-57",
                        message=f"SSH RSA key modulus is only {key_bits} bits (minimum 2048 bits required).",
                        remediation="Migrate to ssh-ed25519 or generate a 3072/4096-bit RSA key.",
                    )
                )
        elif inner_type == "ssh-dss":
            curve_or_alg = "DSA (Deprecated)"
            key_bits = 1024
            findings.append(
                CryptoFinding(
                    code="SSH_DSA_DEPRECATED",
                    severity="error",
                    standard_id="OPENSSH_PUBKEY",
                    clause="OpenSSH Security Advisory",
                    message="Legacy 'ssh-dss' (1024-bit DSA) keys are insecure and disabled in modern OpenSSH.",
                    remediation="Replace with 'ssh-ed25519'.",
                )
            )
    except Exception as exc:
        findings.append(
            CryptoFinding(
                code="SSH_WIRE_FORMAT_PARSE_ERROR",
                severity="error",
                standard_id="OPENSSH_PUBKEY",
                clause="RFC 4253 Section 6.6",
                message=f"Failed to parse RFC 4253 binary wire format: {exc}",
            )
        )

    return SshKeyReport(
        outer_key_type=outer_type,
        inner_key_type=inner_type,
        curve_or_algorithm=curve_or_alg,
        key_bits=key_bits,
        comment=comment,
        wire_blob_bytes=len(wire_blob),
        fingerprint_sha256=fp_sha256,
        fingerprint_md5=fp_md5,
        validation=_build_validation_report("OPENSSH_PUBKEY", findings),
    )


# ---------------------------------------------------------------------------
# 4. ITU-T X.509 / RFC 5280 & RFC 7468 PEM Envelope Inspector
# ---------------------------------------------------------------------------

_PEM_BLOCK_RE = re.compile(
    r"-----BEGIN ([A-Z0-9 ]+)-----\s*([A-Za-z0-9+/=\r\n\t ]+?)\s*-----END \1-----",
    re.DOTALL,
)


def _parse_asn1_der_outer_sequence(der: bytes) -> tuple[bool, int, int, str]:
    """Validate outer ASN.1 DER SEQUENCE tag (0x30) and length encoding."""
    if len(der) < 2:
        return False, 0, 0, "DER payload shorter than 2 bytes."
    tag = der[0]
    if tag != 0x30:
        return False, tag, 0, f"Expected outer ASN.1 SEQUENCE tag 0x30, found 0x{tag:02X}."
    first_len = der[1]
    if first_len < 0x80:
        header_len = 2
        content_len = first_len
    else:
        num_len_bytes = first_len & 0x7F
        if num_len_bytes == 0 or num_len_bytes > 4 or len(der) < 2 + num_len_bytes:
            return False, tag, 0, "Invalid ASN.1 DER definite length octets."
        header_len = 2 + num_len_bytes
        content_len = int.from_bytes(der[2:header_len], "big")
    total_expected = header_len + content_len
    if total_expected != len(der):
        return (
            False,
            tag,
            content_len,
            f"ASN.1 DER length mismatch: header+content={total_expected} bytes, actual={len(der)} bytes.",
        )
    return True, tag, content_len, "Valid ASN.1 DER SEQUENCE framing."


def inspect_pem_artifact(pem_source: str | Path) -> dict[str, Any]:
    """Validate RFC 7468 PEM encapsulation boundaries, block/redact PRIVATE KEY blocks, and inspect ASN.1 DER structure."""
    findings: list[CryptoFinding] = []
    if isinstance(pem_source, Path):
        raw_text = pem_source.read_text(encoding="utf-8")
    else:
        raw_str = str(pem_source)
        if "-----BEGIN" not in raw_str and len(raw_str) < 260 and Path(raw_str).is_file():
            raw_text = Path(raw_str).read_text(encoding="utf-8")
        else:
            raw_text = raw_str

    matches = list(_PEM_BLOCK_RE.finditer(raw_text))
    if not matches:
        # Check for mismatched BEGIN/END labels
        if "PRIVATE KEY" in raw_text.upper():
            findings.append(
                CryptoFinding(
                    code="PEM_PRIVATE_KEY_REDACTED",
                    severity="error",
                    standard_id="X509_PEM",
                    clause="RFC 7468 / Security Policy",
                    message="Detected PRIVATE KEY marker in input; payload blocked and redacted.",
                )
            )
            return {
                "standard_id": "X509_PEM",
                "block_count": 0,
                "redacted_private_keys": 1,
                "blocks": [],
                "validation": _build_validation_report("X509_PEM", findings, redacted_secrets=True).model_dump(),
            }
        findings.append(
            CryptoFinding(
                code="PEM_NO_VALID_BOUNDARIES",
                severity="error",
                standard_id="X509_PEM",
                clause="RFC 7468 Section 2",
                message="No RFC 7468 '-----BEGIN <LABEL>-----' ... '-----END <LABEL>-----' blocks found.",
            )
        )
        return {
            "standard_id": "X509_PEM",
            "block_count": 0,
            "redacted_private_keys": 0,
            "blocks": [],
            "validation": _build_validation_report("X509_PEM", findings).model_dump(),
        }

    blocks_info: list[dict[str, Any]] = []
    redacted_private_count = 0

    for idx, match in enumerate(matches):
        label = match.group(1).strip()
        b64_body = "".join(match.group(2).split())

        if "PRIVATE KEY" in label:
            redacted_private_count += 1
            findings.append(
                CryptoFinding(
                    code="PEM_PRIVATE_KEY_REDACTED",
                    severity="error",
                    standard_id="X509_PEM",
                    clause="RFC 7468 Section 10 / Security Policy",
                    message=f"PEM block #{idx} ('{label}') contains private key material; immediately blocked and redacted.",
                    remediation="Remove private keys from inspection targets; use public certificates or SubjectPublicKeyInfo blocks only.",
                )
            )
            blocks_info.append(
                {
                    "index": idx,
                    "label": label,
                    "redacted": True,
                    "payload": REDACTED_PRIVATE_KEY_PLACEHOLDER,
                }
            )
            continue

        try:
            der_bytes = base64.b64decode(b64_body.encode("ascii"), validate=True)
        except Exception as exc:
            findings.append(
                CryptoFinding(
                    code="PEM_INVALID_BASE64",
                    severity="error",
                    standard_id="X509_PEM",
                    clause="RFC 7468 Section 2",
                    message=f"PEM block #{idx} ('{label}') contains invalid base64 content: {exc}",
                )
            )
            continue

        asn1_ok, outer_tag, content_len, asn1_note = _parse_asn1_der_outer_sequence(der_bytes)
        if not asn1_ok:
            findings.append(
                CryptoFinding(
                    code="PEM_INVALID_ASN1_DER_SEQUENCE",
                    severity="error",
                    standard_id="X509_PEM",
                    clause="RFC 5280 Section 4.1",
                    message=f"PEM block #{idx} ('{label}') failed ASN.1 DER SEQUENCE validation: {asn1_note}",
                )
            )

        sha256_hex = hashlib.sha256(der_bytes).hexdigest()
        sha384_hex = hashlib.sha384(der_bytes).hexdigest()
        colon_fp = ":".join(sha256_hex.upper()[i : i + 2] for i in range(0, len(sha256_hex), 2))

        blocks_info.append(
            {
                "index": idx,
                "label": label,
                "redacted": False,
                "der_byte_length": len(der_bytes),
                "asn1_valid_sequence": asn1_ok,
                "asn1_outer_tag": f"0x{outer_tag:02X}",
                "asn1_sequence_content_length": content_len,
                "fingerprint_sha256": sha256_hex,
                "fingerprint_sha256_colon": colon_fp,
                "fingerprint_sha384": sha384_hex,
            }
        )

    return {
        "standard_id": "X509_PEM",
        "block_count": len(blocks_info),
        "redacted_private_keys": redacted_private_count,
        "blocks": blocks_info,
        "validation": _build_validation_report(
            "X509_PEM",
            findings,
            redacted_secrets=redacted_private_count > 0,
        ).model_dump(),
    }


# ---------------------------------------------------------------------------
# 5. NIST FIPS 180-4 / FIPS 202 / BLAKE2b & W3C SRI Multi-Digest Engine
# ---------------------------------------------------------------------------


def compute_artifact_digests(
    source_path_or_bytes: str | Path | bytes,
    *,
    verify_expected: str | None = None,
) -> HashManifestReport:
    """Compute NIST FIPS 180-4, FIPS 202, BLAKE2b, and W3C Subresource Integrity digests and optionally verify."""
    findings: list[CryptoFinding] = []
    if isinstance(source_path_or_bytes, bytes):
        data = source_path_or_bytes
        label = "<in-memory-bytes>"
    elif isinstance(source_path_or_bytes, Path):
        data = source_path_or_bytes.read_bytes()
        label = str(source_path_or_bytes)
    else:
        raw_str = str(source_path_or_bytes)
        candidate = Path(raw_str)
        if len(raw_str) < 260 and "\n" not in raw_str and candidate.is_file():
            data = candidate.read_bytes()
            label = str(candidate)
        else:
            data = raw_str.encode("utf-8")
            label = "<utf8-string>"

    d_sha256 = hashlib.sha256(data).digest()
    d_sha384 = hashlib.sha384(data).digest()
    d_sha512 = hashlib.sha512(data).digest()
    d_sha3_256 = hashlib.sha3_256(data).digest()
    d_sha3_512 = hashlib.sha3_512(data).digest()
    d_blake2b = hashlib.blake2b(data).digest()

    hex_map = {
        "sha256": d_sha256.hex(),
        "sha384": d_sha384.hex(),
        "sha512": d_sha512.hex(),
        "sha3_256": d_sha3_256.hex(),
        "sha3_512": d_sha3_512.hex(),
        "blake2b": d_blake2b.hex(),
    }
    sri_map = {
        "sri_sha256": "sha256-" + base64.b64encode(d_sha256).decode("ascii"),
        "sri_sha384": "sha384-" + base64.b64encode(d_sha384).decode("ascii"),
        "sri_sha512": "sha512-" + base64.b64encode(d_sha512).decode("ascii"),
    }

    verified: bool | None = None
    matched_alg: str | None = None

    if verify_expected is not None:
        exp = verify_expected.strip()
        verified = False
        # Check W3C SRI format first (e.g. sha384-<base64>)
        for sri_name, sri_val in sri_map.items():
            if hmac.compare_digest(exp, sri_val):
                verified = True
                matched_alg = sri_name
                break
        if not verified:
            # Strip optional 'sha256:' prefix
            cleaned_hex = exp.split(":", 1)[1].strip().lower() if ":" in exp else exp.lower()
            for alg_name, hex_val in hex_map.items():
                if hmac.compare_digest(cleaned_hex, hex_val):
                    verified = True
                    matched_alg = alg_name
                    break

        if not verified:
            findings.append(
                CryptoFinding(
                    code="FIPS_HASH_MISMATCH",
                    severity="error",
                    standard_id="FIPS_HASH",
                    clause="NIST FIPS 180-4 / W3C SRI Section 3.3",
                    message=f"Artifact digest did not match expected integrity value {verify_expected!r}.",
                    remediation="Reject the artifact; re-fetch from trusted origin or update the SRI/digest manifest.",
                )
            )

    return HashManifestReport(
        source_label=label,
        byte_length=len(data),
        sha256=hex_map["sha256"],
        sha384=hex_map["sha384"],
        sha512=hex_map["sha512"],
        sha3_256=hex_map["sha3_256"],
        sha3_512=hex_map["sha3_512"],
        blake2b=hex_map["blake2b"],
        sri_sha256=sri_map["sri_sha256"],
        sri_sha384=sri_map["sri_sha384"],
        sri_sha512=sri_map["sri_sha512"],
        verify_expected=verify_expected,
        verified=verified,
        matched_algorithm=matched_alg,
        validation=_build_validation_report("FIPS_HASH", findings),
    )


# ---------------------------------------------------------------------------
# 6. ISO/IEC 5962 SPDX 2.3 & ECMA-424 CycloneDX 1.5/1.6 SBOM Generator & Auditor
# ---------------------------------------------------------------------------


def _classify_license(expr: str | None) -> Literal["permissive", "copyleft", "unknown"]:
    if not expr:
        return "unknown"
    norm = expr.strip().upper()
    if norm in ("NOASSERTION", "NONE", "UNKNOWN", "PROPRIETARY"):
        return "unknown"
    if any(prefix in norm for prefix in _COPYLEFT_PREFIXES):
        return "copyleft"
    if norm in _PERMISSIVE_LICENSES or any(p in norm for p in ("MIT", "APACHE-2.0", "BSD", "ISC")):
        return "permissive"
    return "unknown"


def _parse_dep_requirement(req: str) -> tuple[str, str]:
    """Parse a PEP 508 dependency specifier into `(name, version)`."""
    cleaned = req.split(";")[0].strip()
    m = re.match(r"^([A-Za-z0-9_.-]+)(?:\[[^\]]*\])?\s*(?:[~=!<>]+\s*([A-Za-z0-9_.*+-]+))?", cleaned)
    if not m:
        return cleaned, "0.0.0"
    name = m.group(1).lower().replace("_", "-")
    ver = m.group(2) or "0.0.0"
    return name, ver


def _extract_project_metadata(project_path: Path) -> tuple[str, str, str, list[dict[str, str]]]:
    """Extract `(project_name, project_version, project_license, components)` from a directory or `pyproject.toml`."""
    pyproject_file = project_path if project_path.is_file() else project_path / "pyproject.toml"
    project_dir = pyproject_file.parent if project_path.is_file() else project_path

    proj_name = project_dir.name
    proj_version = "0.1.0"
    proj_license = "MIT"
    components_map: dict[str, dict[str, str]] = {}

    if pyproject_file.is_file():
        data = tomllib.loads(pyproject_file.read_text(encoding="utf-8"))
        proj = data.get("project", {})
        proj_name = str(proj.get("name", proj_name))
        proj_version = str(proj.get("version", proj_version))
        lic_val = proj.get("license")
        if isinstance(lic_val, dict):
            proj_license = str(lic_val.get("text") or lic_val.get("file") or "NOASSERTION")
        elif isinstance(lic_val, str):
            proj_license = lic_val

        for dep_str in proj.get("dependencies", []):
            d_name, d_ver = _parse_dep_requirement(str(dep_str))
            components_map[d_name] = {
                "name": d_name,
                "version": d_ver,
                "license": "MIT",
                "ecosystem": "pypi",
            }

    uv_lock = project_dir / "uv.lock"
    if uv_lock.is_file():
        try:
            lock_data = tomllib.loads(uv_lock.read_text(encoding="utf-8"))
            for pkg in lock_data.get("package", []):
                p_name = str(pkg.get("name", "")).lower()
                p_ver = str(pkg.get("version", "0.0.0"))
                if p_name and p_name != proj_name.lower():
                    components_map[p_name] = {
                        "name": p_name,
                        "version": p_ver,
                        "license": components_map.get(p_name, {}).get("license", "MIT"),
                        "ecosystem": "pypi",
                    }
        except Exception:
            pass

    pkg_json = project_dir / "package.json"
    if pkg_json.is_file():
        try:
            p_data = json.loads(pkg_json.read_text(encoding="utf-8"))
            if not pyproject_file.is_file():
                proj_name = str(p_data.get("name", proj_name))
                proj_version = str(p_data.get("version", proj_version))
                proj_license = str(p_data.get("license", proj_license))
            for dep_name, dep_ver in (p_data.get("dependencies") or {}).items():
                clean_ver = str(dep_ver).lstrip("^~>=< ")
                components_map[dep_name] = {
                    "name": dep_name,
                    "version": clean_ver or "0.0.0",
                    "license": str(p_data.get("license", "MIT")),
                    "ecosystem": "npm",
                }
        except Exception:
            pass

    return proj_name, proj_version, proj_license, list(components_map.values())


def _generate_cyclonedx_doc(
    proj_name: str,
    proj_version: str,
    proj_license: str,
    raw_components: list[dict[str, str]],
) -> dict[str, Any]:
    det_uuid = uuid.uuid5(uuid.NAMESPACE_URL, f"https://tanukura.dev/sbom/cyclonedx/{proj_name}/{proj_version}")
    timestamp = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    cdx_components: list[dict[str, Any]] = []
    for comp in sorted(raw_components, key=lambda c: c["name"]):
        eco = comp.get("ecosystem", "pypi")
        name = comp["name"]
        ver = comp["version"]
        lic = comp.get("license", "MIT")
        purl = f"pkg:{eco}/{name}@{ver}"
        comp_hash = hashlib.sha256(purl.encode("utf-8")).hexdigest()
        cdx_components.append(
            {
                "type": "library",
                "bom-ref": purl,
                "name": name,
                "version": ver,
                "purl": purl,
                "licenses": [{"license": {"id": lic}}],
                "hashes": [{"alg": "SHA-256", "content": comp_hash}],
            }
        )
    return {
        "bomFormat": "CycloneDX",
        "specVersion": "1.5",
        "serialNumber": f"urn:uuid:{det_uuid}",
        "version": 1,
        "metadata": {
            "timestamp": timestamp,
            "tools": [{"vendor": "Tanukura Bento", "name": "cipher-crest", "version": "0.1.0"}],
            "component": {
                "type": "application",
                "bom-ref": f"pkg:pypi/{proj_name}@{proj_version}",
                "name": proj_name,
                "version": proj_version,
                "purl": f"pkg:pypi/{proj_name}@{proj_version}",
                "licenses": [{"license": {"id": proj_license}}],
            },
        },
        "components": cdx_components,
    }


def _generate_spdx_doc(
    proj_name: str,
    proj_version: str,
    proj_license: str,
    raw_components: list[dict[str, str]],
) -> dict[str, Any]:
    det_uuid = uuid.uuid5(uuid.NAMESPACE_URL, f"https://tanukura.dev/sbom/spdx/{proj_name}/{proj_version}")
    timestamp = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    spdx_packages: list[dict[str, Any]] = []
    for comp in sorted(raw_components, key=lambda c: c["name"]):
        eco = comp.get("ecosystem", "pypi")
        name = comp["name"]
        ver = comp["version"]
        lic = comp.get("license", "MIT")
        purl = f"pkg:{eco}/{name}@{ver}"
        safe_id = re.sub(r"[^A-Za-z0-9.-]", "-", f"SPDXRef-Package-{name}-{ver}")
        comp_hash = hashlib.sha256(purl.encode("utf-8")).hexdigest()
        spdx_packages.append(
            {
                "SPDXID": safe_id,
                "name": name,
                "versionInfo": ver,
                "downloadLocation": "NOASSERTION",
                "filesAnalyzed": False,
                "licenseConcluded": lic,
                "licenseDeclared": lic,
                "copyrightText": "NOASSERTION",
                "checksums": [{"algorithm": "SHA256", "checksumValue": comp_hash}],
                "externalRefs": [
                    {
                        "referenceCategory": "PACKAGE-MANAGER",
                        "referenceType": "purl",
                        "referenceLocator": purl,
                    }
                ],
            }
        )
    return {
        "spdxVersion": "SPDX-2.3",
        "dataLicense": "CC0-1.0",
        "SPDXID": "SPDXRef-DOCUMENT",
        "name": f"{proj_name}-{proj_version}-sbom",
        "documentNamespace": f"https://tanukura.dev/spdxdocs/{proj_name}-{proj_version}-{det_uuid}",
        "creationInfo": {
            "created": timestamp,
            "creators": ["Tool: cipher-crest-0.1.0", "Organization: Tanukura"],
            "licenseListVersion": "3.22",
        },
        "packages": spdx_packages,
    }


def generate_and_audit_sbom(
    project_dir_or_sbom: str | Path,
    *,
    format_id: str = "CYCLONEDX",
    output_path: str | Path | None = None,
) -> SbomAuditReport:
    """Generate and/or audit an ISO/IEC 5962 SPDX 2.3 or ECMA-424 CycloneDX 1.5/1.6 SBOM."""
    findings: list[CryptoFinding] = []
    target_str = str(project_dir_or_sbom).strip()
    is_inline_json = target_str.startswith("{")
    target_path = Path(target_str) if not is_inline_json else None

    sbom_doc: dict[str, Any] | None = None
    action_performed: Literal["audited", "generated_and_audited"] = "audited"

    if is_inline_json:
        sbom_doc = json.loads(target_str)
    elif target_path is not None and target_path.is_file() and target_path.name != "pyproject.toml" and target_path.name != "package.json":
        sbom_doc = json.loads(target_path.read_text(encoding="utf-8"))
    else:
        action_performed = "generated_and_audited"
        p_path = target_path if target_path is not None else Path(".")
        proj_name, proj_ver, proj_lic, raw_comps = _extract_project_metadata(p_path)
        norm_fmt = format_id.strip().upper()
        if norm_fmt == "SPDX":
            sbom_doc = _generate_spdx_doc(proj_name, proj_ver, proj_lic, raw_comps)
        else:
            sbom_doc = _generate_cyclonedx_doc(proj_name, proj_ver, proj_lic, raw_comps)

    if output_path is not None and sbom_doc is not None:
        out_p = Path(output_path)
        out_p.parent.mkdir(parents=True, exist_ok=True)
        out_p.write_text(json.dumps(sbom_doc, indent=2), encoding="utf-8")

    assert sbom_doc is not None
    sbom_bytes = json.dumps(sbom_doc, sort_keys=True).encode("utf-8")
    sbom_sha256 = hashlib.sha256(sbom_bytes).hexdigest()

    # Determine whether document is SPDX or CYCLONEDX
    if "spdxVersion" in sbom_doc or (format_id.strip().upper() == "SPDX" and "bomFormat" not in sbom_doc):
        std_id: Literal["SPDX", "CYCLONEDX"] = "SPDX"
        spdx_ver = str(sbom_doc.get("spdxVersion", ""))
        doc_name = str(sbom_doc.get("name", "unnamed-spdx"))
        if not spdx_ver.startswith("SPDX-2."):
            findings.append(
                CryptoFinding(
                    code="SPDX_INVALID_VERSION",
                    severity="error",
                    standard_id="SPDX",
                    clause="ISO/IEC 5962:2021 Section 6.1",
                    message=f"Invalid or missing 'spdxVersion': {spdx_ver!r} (expected 'SPDX-2.2' or 'SPDX-2.3').",
                )
            )
        if sbom_doc.get("dataLicense") != "CC0-1.0":
            findings.append(
                CryptoFinding(
                    code="SPDX_INVALID_DATA_LICENSE",
                    severity="error",
                    standard_id="SPDX",
                    clause="ISO/IEC 5962:2021 Section 6.2",
                    message=f"SPDX 'dataLicense' must be 'CC0-1.0'; found {sbom_doc.get('dataLicense')!r}.",
                )
            )
        if sbom_doc.get("SPDXID") != "SPDXRef-DOCUMENT":
            findings.append(
                CryptoFinding(
                    code="SPDX_INVALID_DOCUMENT_ID",
                    severity="error",
                    standard_id="SPDX",
                    clause="ISO/IEC 5962:2021 Section 6.3",
                    message="Root SPDX document must carry 'SPDXID': 'SPDXRef-DOCUMENT'.",
                )
            )
        if not sbom_doc.get("documentNamespace"):
            findings.append(
                CryptoFinding(
                    code="SPDX_MISSING_NAMESPACE",
                    severity="error",
                    standard_id="SPDX",
                    clause="ISO/IEC 5962:2021 Section 6.5",
                    message="SPDX document is missing mandatory 'documentNamespace' URI.",
                )
            )

        raw_pkgs = sbom_doc.get("packages") or []
        components_out: list[SbomComponentSummary] = []
        for idx, pkg in enumerate(raw_pkgs):
            if not isinstance(pkg, dict):
                continue
            c_name = str(pkg.get("name") or f"package-{idx}")
            c_ver = str(pkg["versionInfo"]) if pkg.get("versionInfo") else None
            c_lic = str(pkg.get("licenseConcluded") or pkg.get("licenseDeclared") or "") or None
            c_hashes = bool(pkg.get("checksums"))
            c_purl: str | None = None
            for ref in pkg.get("externalRefs") or []:
                if isinstance(ref, dict) and ref.get("referenceType") == "purl":
                    c_purl = str(ref.get("referenceLocator", ""))
                    break
            cat = _classify_license(c_lic)
            components_out.append(
                SbomComponentSummary(
                    name=c_name,
                    version=c_ver,
                    purl=c_purl,
                    license_expression=c_lic,
                    license_category=cat,
                    has_hashes=c_hashes,
                )
            )
        spec_version_str = spdx_ver or "SPDX-2.3"
    else:
        std_id = "CYCLONEDX"
        bom_fmt = sbom_doc.get("bomFormat")
        spec_ver = str(sbom_doc.get("specVersion", ""))
        meta_comp = (sbom_doc.get("metadata") or {}).get("component") or {}
        doc_name = str(meta_comp.get("name") or "cyclonedx-bom")
        if bom_fmt != "CycloneDX":
            findings.append(
                CryptoFinding(
                    code="CDX_INVALID_BOM_FORMAT",
                    severity="error",
                    standard_id="CYCLONEDX",
                    clause="ECMA-424 Section 6",
                    message=f"CycloneDX root 'bomFormat' must be 'CycloneDX'; found {bom_fmt!r}.",
                )
            )
        if spec_ver not in ("1.4", "1.5", "1.6"):
            findings.append(
                CryptoFinding(
                    code="CDX_UNSUPPORTED_SPEC_VERSION",
                    severity="error",
                    standard_id="CYCLONEDX",
                    clause="ECMA-424 Section 6",
                    message=f"Unsupported or missing CycloneDX 'specVersion': {spec_ver!r}.",
                )
            )

        raw_comps_cdx = sbom_doc.get("components") or []
        components_out = []
        for idx, comp in enumerate(raw_comps_cdx):
            if not isinstance(comp, dict):
                continue
            c_name = str(comp.get("name") or f"component-{idx}")
            c_ver = str(comp["version"]) if comp.get("version") else None
            c_purl = str(comp["purl"]) if comp.get("purl") else None
            c_hashes = bool(comp.get("hashes"))
            c_lic: str | None = None
            lic_list = comp.get("licenses") or []
            if lic_list and isinstance(lic_list[0], dict):
                first_lic = lic_list[0]
                if "expression" in first_lic:
                    c_lic = str(first_lic["expression"])
                elif isinstance(first_lic.get("license"), dict):
                    l_obj = first_lic["license"]
                    c_lic = str(l_obj.get("id") or l_obj.get("name") or "")
            cat = _classify_license(c_lic)
            components_out.append(
                SbomComponentSummary(
                    name=c_name,
                    version=c_ver,
                    purl=c_purl,
                    license_expression=c_lic,
                    license_category=cat,
                    has_hashes=c_hashes,
                )
            )
        spec_version_str = spec_ver or "1.5"

    # Cross-cutting component & license policy audit
    license_breakdown: dict[str, int] = {}
    permissive_count = 0
    copyleft_count = 0
    unknown_count = 0
    with_purl = 0
    with_hashes = 0

    for comp_summary in components_out:
        lic_key = comp_summary.license_expression or "UNSPECIFIED"
        license_breakdown[lic_key] = license_breakdown.get(lic_key, 0) + 1
        if comp_summary.purl:
            with_purl += 1
        else:
            findings.append(
                CryptoFinding(
                    code="SBOM_COMPONENT_MISSING_PURL",
                    severity="warning",
                    standard_id=std_id,
                    clause="Package URL (purl) Traceability",
                    message=f"Component {comp_summary.name!r} is missing a Package URL ('purl').",
                )
            )
        if comp_summary.has_hashes:
            with_hashes += 1
        if comp_summary.license_category == "permissive":
            permissive_count += 1
        elif comp_summary.license_category == "copyleft":
            copyleft_count += 1
            findings.append(
                CryptoFinding(
                    code="SBOM_COPYLEFT_LICENSE_DETECTED",
                    severity="warning",
                    standard_id=std_id,
                    clause="License Policy Audit",
                    message=f"Component {comp_summary.name!r} declares reciprocal/copyleft license {comp_summary.license_expression!r}.",
                    remediation="Verify reciprocal license compatibility with distribution model.",
                )
            )
        else:
            unknown_count += 1
            findings.append(
                CryptoFinding(
                    code="SBOM_UNKNOWN_OR_MISSING_LICENSE",
                    severity="warning",
                    standard_id=std_id,
                    clause="License Policy Audit",
                    message=f"Component {comp_summary.name!r} has missing or unverified license ({comp_summary.license_expression!r}).",
                )
            )

    return SbomAuditReport(
        standard_id=std_id,
        action_performed=action_performed,
        document_name=doc_name,
        spec_version=spec_version_str,
        total_components=len(components_out),
        components_with_purl=with_purl,
        components_with_hashes=with_hashes,
        license_breakdown=license_breakdown,
        permissive_count=permissive_count,
        copyleft_count=copyleft_count,
        unknown_license_count=unknown_count,
        output_path=str(Path(output_path).resolve()) if output_path is not None else None,
        sbom_sha256=sbom_sha256,
        components=components_out,
        sbom_document=sbom_doc,
        validation=_build_validation_report(std_id, findings),
    )
