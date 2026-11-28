<p align="center">
  <img src="docs/assets/tanukura-bento-shield.svg" alt="Tanukura Bento Suite" width="328" height="64" />
</p>

# Cipher Crest (`cipher-crest`)

**Standards-Governed Cryptographic Envelope Inspector, JWK/OpenSSH/X.509 Key Auditor, NIST FIPS & W3C SRI Digest Engine, and ISO/IEC 5962 SPDX & ECMA-424 CycloneDX SBOM Studio for Code Puppy & Tanukura Bento**

`cipher-crest` gives AI coding agents and developers a pure in-process, zero-daemon, zero-secret-leak security inspection and SBOM auditing engine governed by formal IETF, ITU-T, NIST, W3C, ISO/IEC, and Ecma International specifications.

---

## Governing Standards Registry (`CRYPTO_STANDARDS_REGISTRY`)

| Standard ID | Governing Body | Normative Specifications | Core Capabilities |
| :--- | :--- | :--- | :--- |
| **`JOSE_JWT`** | IETF | RFC 7515 (JWS), RFC 7519 (JWT), RFC 7518 (JWA), RFC 8725 (JWT BCP) | Validates 3-part base64url framing, rejects `alg: "none"`, enforces `exp`/`nbf`/`iat`/`iss`/`aud`, redacts sensitive claims, and verifies `HS256`/`HS384`/`HS512` signatures. |
| **`JWK`** | IETF | RFC 7517 (JWK), RFC 7638 (JWK Thumbprint), RFC 8037 (OKP) | Validates `EC`, `RSA`, `OKP`, and `oct` keys, computes canonical RFC 7638 SHA-256 thumbprints (`urn:ietf:params:oauth:jwk-thumbprint:sha-256:...`), and **redacts private key parameters** (`d`, `p`, `q`, `dp`, `dq`, `qi`, `k`). |
| **`X509_PEM`** | ITU-T & IETF | ITU-T X.509, RFC 5280, RFC 7468 (PEM) | Validates `-----BEGIN ...-----` encapsulation boundaries, verifies ASN.1 DER `SEQUENCE` (`0x30`) length headers, computes SHA-256 DER thumbprints, and immediately blocks/redacts `PRIVATE KEY` blocks. |
| **`OPENSSH_PUBKEY`** | IETF & OpenSSH | RFC 4253 Section 6.6, RFC 8709 (Ed25519), RFC 5656 (ECDSA) | Decodes big-endian `uint32` wire-format blobs, verifies inner key-type strings match outer prefixes, extracts modulus/curve bit lengths, and computes exact `SHA256:<base64>` and `MD5` fingerprints. |
| **`FIPS_HASH`** | NIST & W3C | NIST FIPS 180-4, NIST FIPS 202, RFC 7693, W3C SRI | Computes deterministic `sha256`, `sha384`, `sha512`, `sha3_256`, `sha3_512`, `blake2b`, and W3C Subresource Integrity (`sha384-...`) digests with constant-time verification. |
| **`SPDX`** | ISO/IEC & Linux Foundation | ISO/IEC 5962:2021 (SPDX 2.3) | Generates and audits SPDX 2.3 JSON SBOMs (`spdxVersion`, `dataLicense: "CC0-1.0"`, `SPDXID`, `documentNamespace`, `packages`, `purl`, and OSI license policy). |
| **`CYCLONEDX`** | Ecma International & OWASP | ECMA-424 (CycloneDX 1.5 / 1.6) | Generates and audits CycloneDX 1.5 JSON SBOMs (`bomFormat: "CycloneDX"`, `specVersion`, `metadata`, `components`, `purl`, SHA-256 hashes, and copyleft/unknown license audit). |

---

## CLI Quick Start (`cipher-crest` / `ccrest`)

### 1. Make `cipher-crest` &amp; `ccrest` runnable from any directory (e.g. `PS F:\>`)
```powershell
# Install globally onto your PATH (~/.local/bin) as an editable uv tool (one-time setup):
uv tool install --python 3.13 --editable "<path-to-tanukura-tools>\cipher-crest" --force

# Or run from any folder without global install using --project:
uv run --project "<path-to-tanukura-tools>" cipher-crest standards
```

### 2. Core CLI Commands
```powershell
# List all 7 governing cryptographic & SBOM standards (or use short alias `ccrest`)
cipher-crest standards

# Inspect and verify an RFC 7519 / RFC 8725 JWT
cipher-crest jwt "<token>" --secret "<hmac-secret>" --issuer "https://auth.tanukura.dev"

# Validate a JWK / JWKS and compute its RFC 7638 SHA-256 Thumbprint (auto-redacting private keys)
cipher-crest jwk path/to/jwks.json --card jwk-audit.png

# Inspect an OpenSSH public key and compute its exact SHA256:<base64> wire fingerprint
cipher-crest ssh "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAI... user@host"

# Compute NIST FIPS 180-4, FIPS 202, BLAKE2b & W3C SRI digests
cipher-crest hash path/to/artifact.whl --verify "sha384-..."

# Generate & audit an ECMA-424 CycloneDX 1.5 or ISO/IEC 5962 SPDX 2.3 SBOM
cipher-crest sbom . --format CYCLONEDX --output sbom.cdx.json --card sbom-audit.png
```

---

## License

Copyright (C) 2026 Tanukura. Released under the **GNU Affero General Public License v3.0 only (`AGPL-3.0-only`)**. See [`LICENSE`](LICENSE).
