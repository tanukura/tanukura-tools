# Security Policy

## Supported Versions

Security fixes are applied to the latest release on the `main` branch.

| Version | Supported |
| ------- | --------- |
| `main` / latest `0.x` | Yes |

## Reporting a Vulnerability

**Please do not report security vulnerabilities through public GitHub issues.**

Instead, use **GitHub Private Vulnerability Reporting** directly on this repository:

1. Go to the **[Security tab](https://github.com/tanukura/tanukura-tools/security)** of `tanukura/tanukura-tools`.
2. Click **"Report a vulnerability"** (GitHub Security Advisories).
3. Include a clear description of the issue, reproduction steps, affected platform/OS, and any suggested mitigation.

### What to Expect
* We aim to acknowledge private reports within **72 hours**.
* Because `model-mapper` performs filesystem operations (Hard Links, Junctions, Symlinks, moves, and config edits), we treat path-traversal, symlink-escape, unintended file deletion, and local API exposure issues as **high priority**.
* Once a fix is verified, we will coordinate disclosure and credit you in the advisory (unless you prefer to remain anonymous).
