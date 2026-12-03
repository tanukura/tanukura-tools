# model-mapper — Agent Guardrails

Read the root `../AGENTS.md` first. `model-mapper` is a cross-platform desktop GUI & CLI for managing a unified AI/LLM Model Vault via zero-copy Hard Links, Symlinks, Junctions, and native app config overrides.

## Guardrails
- **Surgical edits only:** Do not overhaul linking/junction logic, manifest schemas, or desktop GUI views outside the exact scope of the user's request.
- **Protect user model files:** Never delete, move, or overwrite real model weights or live app configs during edits or tests — all tests must operate strictly inside temporary directories.
- **Preserve Windows & POSIX link semantics:** Keep Windows junction / hard-link fallback handling intact.

## Verification
```powershell
.\.venv\Scripts\python.exe -m pytest -p no:cacheprovider tests/
```
Never weaken existing tests to make an edit pass.
