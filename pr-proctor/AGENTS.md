# pr-proctor — Agent Guardrails

Read the root `../AGENTS.md` first. `pr-proctor` is Mission Control for local-LLM GitHub PR reviews (Prism), DGX Spark / local inference Auto-Yield pacing, durable PR backlogs, and SmolVM sandbox verification.

## Guardrails
- **Surgical edits only:** Do not overhaul Auto-Yield pacing, durable backlog storage, GitHub PR review pipelines, or SmolVM sandbox isolation unless explicitly requested.
- **Preserve Auto-Yield & sandbox safety:** Never bypass Spark Auto-Yield checks or weaken SmolVM sandbox boundaries.
- **Preserve CLI & durable state compatibility:** Existing backlog/state files and CLI flags must continue working without breaking upgrades.

## Verification
```powershell
.\.venv\Scripts\python.exe -m pytest -p no:cacheprovider tests/
```
Never weaken existing tests to make an edit pass.
