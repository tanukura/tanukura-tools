"""Governing cryptographic, PKI, digest, and SBOM standards registry for Cipher Crest."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field


class CryptoStandardSpec(BaseModel):
    """Formal specification metadata for a cryptographic envelope, digest, or SBOM standard."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    standard_id: str = Field(..., description="Canonical identifier in CRYPTO_STANDARDS_REGISTRY.")
    name: str = Field(..., description="Full official standard title.")
    governing_body: str = Field(..., description="Standards organization (IETF, ITU-T, NIST, ISO/IEC, ECMA, W3C).")
    spec_documents: tuple[str, ...] = Field(..., description="Normative RFC, ISO, NIST FIPS, or ECMA identifiers.")
    category: Literal["jose_token", "cryptographic_key", "pki_certificate", "hash_integrity", "sbom"] = Field(
        ..., description="Domain category of the standard."
    )
    media_types: tuple[str, ...] = Field(default_factory=tuple, description="Registered IANA media types.")
    file_extensions: tuple[str, ...] = Field(default_factory=tuple, description="Common file extensions.")
    supported_algorithms: tuple[str, ...] = Field(
        default_factory=tuple, description="Supported or governed cryptographic algorithms / profiles."
    )
    forbidden_constructs: tuple[str, ...] = Field(
        default_factory=tuple,
        description="Explicitly forbidden insecure constructs or secret-leak vectors blocked by Cipher Crest.",
    )
    normative_rules: tuple[str, ...] = Field(
        default_factory=tuple,
        description="Key normative structural and security invariants enforced by the validator.",
    )

    def to_dict(self) -> dict[str, Any]:
        """Return a JSON-serializable dictionary of the specification."""
        return self.model_dump(mode="json")


class CryptoFinding(BaseModel):
    """A single normative security, structural, or compliance finding against a standard."""

    model_config = ConfigDict(extra="forbid")

    code: str = Field(..., description="Stable machine-readable finding code.")
    severity: Literal["error", "warning", "info"] = Field(..., description="Finding severity level.")
    standard_id: str = Field(..., description="Standard ID from CRYPTO_STANDARDS_REGISTRY.")
    clause: str = Field(..., description="Normative RFC/ISO/FIPS section or clause reference.")
    message: str = Field(..., description="Actionable human- and LLM-readable explanation.")
    remediation: str | None = Field(default=None, description="Recommended fix or mitigation step.")


class CryptoValidationReport(BaseModel):
    """Unified standards compliance summary embedded in all Cipher Crest inspection reports."""

    model_config = ConfigDict(extra="forbid")

    standard_id: str
    governing_body: str
    spec_documents: list[str]
    valid: bool
    security_posture: Literal["PASS", "WARN", "FAIL"]
    redacted_secrets: bool = False
    findings: list[CryptoFinding] = Field(default_factory=list)


CRYPTO_STANDARDS_REGISTRY: dict[str, CryptoStandardSpec] = {
    "JOSE_JWT": CryptoStandardSpec(
        standard_id="JOSE_JWT",
        name="JSON Web Signature (JWS) & JSON Web Token (JWT) with Best Current Practices",
        governing_body="IETF (Internet Engineering Task Force)",
        spec_documents=(
            "RFC 7515 (JSON Web Signature - JWS)",
            "RFC 7519 (JSON Web Token - JWT)",
            "RFC 7518 (JSON Web Algorithms - JWA)",
            "RFC 8725 (JSON Web Token Best Current Practices)",
        ),
        category="jose_token",
        media_types=("application/jwt", "application/jose", "application/jose+json"),
        file_extensions=(".jwt", ".jws"),
        supported_algorithms=("HS256", "HS384", "HS512", "RS256", "RS384", "RS512", "ES256", "ES384", "ES512", "EdDSA", "PS256"),
        forbidden_constructs=(
            'alg: "none" (Unsecured JWS per RFC 8725 Section 3.1)',
            "Empty signature segment on signed JWS",
            "Missing or expired exp claim in production tokens",
            "Raw HMAC secret leakage into inspection output",
        ),
        normative_rules=(
            "RFC 7519 Section 3: Compact serialization MUST consist of 3 base64url segments separated by '.'.",
            "RFC 7515 Section 4.1.1: JOSE Header MUST be a valid UTF-8 JSON object containing a non-empty 'alg' parameter.",
            "RFC 8725 Section 3.1: 'alg: none' MUST be rejected for security-critical tokens.",
            "RFC 7519 Section 4.1.4 & 4.1.5: 'exp' (Expiration Time) and 'nbf' (Not Before) NumericDate claims MUST be validated against current UTC epoch.",
            "RFC 8725 Section 3.8 & 3.9: Issuer ('iss') and Audience ('aud') claims MUST be explicitly verified when expected values are known.",
        ),
    ),
    "JWK": CryptoStandardSpec(
        standard_id="JWK",
        name="JSON Web Key (JWK) & Deterministic JWK SHA-256 Thumbprint",
        governing_body="IETF (Internet Engineering Task Force)",
        spec_documents=(
            "RFC 7517 (JSON Web Key - JWK)",
            "RFC 7638 (JSON Web Key (JWK) Thumbprint)",
            "RFC 8037 (CFRG Elliptic Curve Diffie-Hellman (ECDH) and Signatures in JOSE - OKP)",
        ),
        category="cryptographic_key",
        media_types=("application/jwk+json", "application/jwk-set+json"),
        file_extensions=(".jwk", ".jwks", ".json"),
        supported_algorithms=("EC (P-256, P-384, P-521, secp256k1)", "RSA (>=2048-bit)", "OKP (Ed25519, Ed448, X25519, X448)", "oct"),
        forbidden_constructs=(
            "Private key material leakage ('d', 'p', 'q', 'dp', 'dq', 'qi', 'k', 'oth') into LLM context",
            "RSA modulus 'n' smaller than 2048 bits (RFC 7518 Section 3.3)",
            "Missing required public parameters for kty under RFC 7638 Section 3.2",
        ),
        normative_rules=(
            "RFC 7517 Section 4.1: 'kty' parameter MUST be present and one of 'EC', 'RSA', 'OKP', or 'oct'.",
            "RFC 7638 Section 3.1: Canonical JWK Thumbprint JSON MUST contain only required public members in lexicographical order with no whitespace.",
            "RFC 7638 Section 3.2: Required members are {crv, kty, x, y} for EC; {e, kty, n} for RSA; {crv, kty, x} for OKP; {k, kty} for oct.",
            "RFC 7517 Section 9.1: Private or symmetric key fields ('d', 'p', 'q', 'dp', 'dq', 'qi', 'k') MUST be automatically redacted and flagged.",
        ),
    ),
    "X509_PEM": CryptoStandardSpec(
        standard_id="X509_PEM",
        name="ITU-T X.509 / IETF RFC 5280 PKI Certificate & RFC 7468 PEM Textual Encoding",
        governing_body="ITU-T & IETF",
        spec_documents=(
            "ITU-T Rec. X.509 | ISO/IEC 9594-8",
            "RFC 5280 (Internet X.509 Public Key Infrastructure Certificate and CRL Profile)",
            "RFC 7468 (Textual Encodings of PKIX, PKCS, and CMS Structures - PEM)",
        ),
        category="pki_certificate",
        media_types=("application/pkix-cert", "application/x-pem-file"),
        file_extensions=(".pem", ".crt", ".cer", ".pub"),
        supported_algorithms=("X.509v3 ASN.1 DER Certificate", "SubjectPublicKeyInfo (PUBLIC KEY)", "Certificate Signing Request (CSR)"),
        forbidden_constructs=(
            "Unencrypted or encrypted PRIVATE KEY PEM blocks ('-----BEGIN *PRIVATE KEY-----')",
            "Malformed ASN.1 DER outer SEQUENCE tag (0x30) or truncated DER length",
        ),
        normative_rules=(
            "RFC 7468 Section 2: Encapsulation boundaries MUST strictly follow '-----BEGIN <LABEL>-----' and '-----END <LABEL>-----'.",
            "Security Policy: Any block labeled '*PRIVATE KEY*' MUST be immediately blocked and its payload redacted.",
            "RFC 5280 Section 4.1: Decoded DER payload MUST begin with an ASN.1 SEQUENCE (0x30) whose encoded length matches the payload byte count.",
            "Certificate and public key integrity MUST be summarized via deterministic SHA-256 DER fingerprint.",
        ),
    ),
    "OPENSSH_PUBKEY": CryptoStandardSpec(
        standard_id="OPENSSH_PUBKEY",
        name="OpenSSH Wire-Format Public Key & RFC 4253 / RFC 8709 Key Architecture",
        governing_body="IETF & OpenSSH Project",
        spec_documents=(
            "RFC 4253 (The Secure Shell (SSH) Transport Layer Protocol - Section 6.6)",
            "RFC 8709 (Ed25519 and Ed448 Public Key Algorithms for the Secure Shell (SSH) Protocol)",
            "RFC 5656 (Elliptic Curve Algorithm Integration in the Secure Shell Transport Layer)",
        ),
        category="cryptographic_key",
        media_types=("application/x-ssh-public-key", "text/plain"),
        file_extensions=(".pub", "authorized_keys", "known_hosts"),
        supported_algorithms=(
            "ssh-ed25519",
            "sk-ssh-ed25519@openssh.com",
            "ecdsa-sha2-nistp256",
            "ecdsa-sha2-nistp384",
            "ecdsa-sha2-nistp521",
            "ssh-rsa",
        ),
        forbidden_constructs=(
            "OpenSSH private key block ('-----BEGIN OPENSSH PRIVATE KEY-----')",
            "Mismatch between outer algorithm prefix and inner RFC 4253 uint32-prefixed wire key-type string",
            "Legacy ssh-dss (DSA) or RSA keys < 2048 bits",
        ),
        normative_rules=(
            "RFC 4253 Section 6.6: Base64 blob MUST decode to big-endian uint32 length-prefixed fields starting with the algorithm identifier string.",
            "Outer key type token MUST match the inner wire-format algorithm identifier.",
            "RFC 8709 Section 4: 'ssh-ed25519' public key field MUST be exactly 32 bytes (256 bits).",
            "OpenSSH Fingerprint MUST be computed as 'SHA256:' + unpadded standard base64 of SHA-256(raw_wire_blob).",
        ),
    ),
    "FIPS_HASH": CryptoStandardSpec(
        standard_id="FIPS_HASH",
        name="NIST FIPS 180-4 / FIPS 202 Cryptographic Hash & W3C Subresource Integrity (SRI)",
        governing_body="NIST (National Institute of Standards and Technology) & W3C",
        spec_documents=(
            "NIST FIPS PUB 180-4 (Secure Hash Standard - SHA-256, SHA-384, SHA-512)",
            "NIST FIPS PUB 202 (SHA-3 Standard: Permutation-Based Hash - SHA3-256, SHA3-512)",
            "RFC 7693 (The BLAKE2 Cryptographic Hash and Message Authentication Code)",
            "W3C Subresource Integrity (SRI Recommendation - sha256/sha384/sha512 base64 metadata)",
        ),
        category="hash_integrity",
        media_types=("application/octet-stream", "text/plain"),
        file_extensions=(".sha256", ".sha384", ".sha512", ".sri"),
        supported_algorithms=("sha256", "sha384", "sha512", "sha3_256", "sha3_512", "blake2b"),
        forbidden_constructs=(
            "Collision-broken digest reliance (MD5 RFC 6151 / SHA-1 RFC 9155) for artifact integrity verification",
        ),
        normative_rules=(
            "NIST FIPS 180-4: Artifact integrity manifests MUST include SHA-256, SHA-384, and SHA-512 hexadecimal digests.",
            "NIST FIPS 202 & RFC 7693: Cross-family sponge/HAIFA diversity via SHA3-256 and BLAKE2b-512.",
            "W3C SRI Section 3.1: Integrity attribute format MUST be '<alg>-<base64_digest>' using standard base64 encoding.",
        ),
    ),
    "SPDX": CryptoStandardSpec(
        standard_id="SPDX",
        name="ISO/IEC 5962:2021 SPDX 2.3 Software Bill of Materials (SBOM)",
        governing_body="ISO/IEC JTC 1 & Linux Foundation SPDX Workgroup",
        spec_documents=(
            "ISO/IEC 5962:2021 (Information technology — SPDX Specification V2.2.1 / V2.3)",
            "SPDX License List & Expression Syntax v2.3",
        ),
        category="sbom",
        media_types=("application/spdx+json",),
        file_extensions=(".spdx.json",),
        supported_algorithms=("SHA256", "SHA384", "SHA512", "SHA3-256", "BLAKE2b-512"),
        forbidden_constructs=(
            "Missing mandatory document creation metadata (spdxVersion, dataLicense CC0-1.0, SPDXID, documentNamespace)",
            "Unreviewed NOASSERTION or strong reciprocal copyleft licenses when auditing permissive policy",
        ),
        normative_rules=(
            "ISO/IEC 5962 Section 6: Root document MUST specify 'spdxVersion' ('SPDX-2.2' or 'SPDX-2.3'), 'dataLicense': 'CC0-1.0', 'SPDXID': 'SPDXRef-DOCUMENT', 'name', 'documentNamespace', and 'creationInfo'.",
            "ISO/IEC 5962 Section 7: Every package in 'packages' MUST include 'name', 'SPDXID', 'downloadLocation', and license declarations ('licenseConcluded' / 'licenseDeclared').",
        ),
    ),
    "CYCLONEDX": CryptoStandardSpec(
        standard_id="CYCLONEDX",
        name="ECMA-424 OWASP CycloneDX 1.5 / 1.6 Bill of Materials Standard",
        governing_body="Ecma International (TC54) & OWASP Foundation",
        spec_documents=(
            "ECMA-424 1st Edition (CycloneDX Bill of Materials Standard)",
            "OWASP CycloneDX v1.5 / v1.6 JSON Schema Specification",
            "Package URL (purl) Specification",
        ),
        category="sbom",
        media_types=("application/vnd.cyclonedx+json",),
        file_extensions=(".cdx.json", "bom.json"),
        supported_algorithms=("SHA-256", "SHA-384", "SHA-512", "SHA3-256", "BLAKE2b-512"),
        forbidden_constructs=(
            "Missing bomFormat: 'CycloneDX' or unsupported specVersion",
            "Components without version or Package URL (purl) traceability",
        ),
        normative_rules=(
            "ECMA-424 Section 6: Root object MUST declare 'bomFormat': 'CycloneDX' and 'specVersion' ('1.4', '1.5', or '1.6').",
            "ECMA-424 Section 7 & 8: Document SHOULD contain 'serialNumber' (urn:uuid:...), 'version', 'metadata.component', and 'components' list with 'type', 'name', 'version', and 'purl'.",
        ),
    ),
}

_ALIAS_MAP: dict[str, str] = {
    "JWT": "JOSE_JWT",
    "JWS": "JOSE_JWT",
    "JOSE": "JOSE_JWT",
    "JOSE_JWT": "JOSE_JWT",
    "RFC7519": "JOSE_JWT",
    "RFC8725": "JOSE_JWT",
    "JWK": "JWK",
    "JWKS": "JWK",
    "RFC7517": "JWK",
    "RFC7638": "JWK",
    "PEM": "X509_PEM",
    "X509": "X509_PEM",
    "X509_PEM": "X509_PEM",
    "CERT": "X509_PEM",
    "RFC5280": "X509_PEM",
    "RFC7468": "X509_PEM",
    "SSH": "OPENSSH_PUBKEY",
    "OPENSSH": "OPENSSH_PUBKEY",
    "OPENSSH_PUBKEY": "OPENSSH_PUBKEY",
    "SSH_PUBKEY": "OPENSSH_PUBKEY",
    "RFC4253": "OPENSSH_PUBKEY",
    "HASH": "FIPS_HASH",
    "FIPS": "FIPS_HASH",
    "FIPS_HASH": "FIPS_HASH",
    "SRI": "FIPS_HASH",
    "SHA256": "FIPS_HASH",
    "SPDX": "SPDX",
    "ISO5962": "SPDX",
    "CYCLONEDX": "CYCLONEDX",
    "CDX": "CYCLONEDX",
    "ECMA424": "CYCLONEDX",
}


def get_standard_spec(standard_id: str) -> CryptoStandardSpec | None:
    """Look up a `CryptoStandardSpec` by canonical ID or common alias."""
    key = standard_id.strip().upper().replace("-", "_")
    canonical = _ALIAS_MAP.get(key, key)
    return CRYPTO_STANDARDS_REGISTRY.get(canonical)


def list_standards() -> dict[str, dict[str, Any]]:
    """Return all registered cryptographic & SBOM standards as a dictionary."""
    return {k: v.to_dict() for k, v in CRYPTO_STANDARDS_REGISTRY.items()}
