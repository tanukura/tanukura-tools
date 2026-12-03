# stream-steward — Agent Guardrails

Read the root `../AGENTS.md` first. `stream-steward` is the upstream drift analyzer and wrapper sync pipeliner for the Tanukura Bento Suite.

## Guardrails
- **Surgical edits only:** Do not overhaul drift detection, wrapper generation, or sync pipeline stages outside the exact scope of the user's request.
- **Preserve deterministic sync behavior:** Never auto-overwrite downstream wrapper repos without explicit user confirmation or dry-run validation.
- **Preserve CLI & report formats:** Keep existing report schemas and CLI flags stable.

## Verification
```powershell
.\.venv\Scripts\python.exe -m pytest -p no:cacheprovider tests/
```
Never weaken existing tests to make an edit pass.
