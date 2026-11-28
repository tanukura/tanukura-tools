# Cipher Crest — Architecture & Security Design (`DESIGN.md`)

## 1. Zero-Daemon, Zero-Leak Security Architecture

`cipher-crest` is engineered as a **pure in-process Python library** with zero background servers, zero network calls, and strict context-hygiene invariants for AI coding agents:

1. **Automatic Private-Key & Secret Redaction**:
   - **JWK (`RFC 7517`)**: Any private or symmetric parameter (`d`, `p`, `q`, `dp`, `dq`, `qi`, `k`, `oth`) is replaced with `"[REDACTED_PRIVATE_KEY_MATERIAL]"` before returning `JwkInspectionReport`, while still computing the public **RFC 7638 SHA-256 Thumbprint** over canonical public parameters.
   - **PEM (`RFC 7468`)**: Any `-----BEGIN *PRIVATE KEY-----` block is immediately intercepted and redacted (`PEM_PRIVATE_KEY_REDACTED`), preventing raw private key bytes from entering LLM conversation history.
   - **OpenSSH (`RFC 4253`)**: Rejects `OPENSSH PRIVATE KEY` envelopes while parsing public wire blobs in memory.
   - **JWT (`RFC 7519` / `RFC 8725`)**: Redacts sensitive payload claims (`password`, `secret`, `client_secret`, `api_key`, `private_key`) and never echoes `hmac_secret` in reports.

## 2. Module Layout

- `src/cipher_crest/standards.py`: Strict Pydantic v2 models (`CryptoStandardSpec`, `CryptoFinding`, `CryptoValidationReport`) and `CRYPTO_STANDARDS_REGISTRY` covering `JOSE_JWT`, `JWK`, `X509_PEM`, `OPENSSH_PUBKEY`, `FIPS_HASH`, `SPDX`, and `CYCLONEDX`.
- `src/cipher_crest/engine.py`: Pure stdlib cryptographic parsers, RFC 7638 canonical JSON thumbprinter, RFC 4253 binary wire parser, ASN.1 DER `SEQUENCE` length verifier, NIST FIPS 180-4/202 & W3C SRI hash engine, and SPDX 2.3 / CycloneDX 1.5 SBOM generator and license policy auditor.
- `src/cipher_crest/visual_feedback.py`: Pillow-based `render_security_crest_card()` producing high-contrast Bento security audit cards (`PASS` / `WARN` / `FAIL` posture badges, secret-redaction alerts, telemetry pills, and color-coded normative findings).
- `src/cipher_crest/code_puppy_plugin.py`: `pydantic-ai` `FunctionToolset(id="cipher_crest")`, 7 agent tools (`cipher_*`), `/cipher` slash command handler, and Code Puppy Universal Constructor installer (`bento.cipher_crest`).
- `src/cipher_crest/cli.py`: Rich + Typer CLI (`cipher-crest` and `ccrest`).
