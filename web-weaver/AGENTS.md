# web-weaver — Agent Guardrails

Read the root `../AGENTS.md` first. `web-weaver` is the web deployment pipeline, credential vault, and company asset registry for Tanukura.

## Guardrails
- **Surgical edits only:** Do not overhaul deployment pipelines, vault handling, or asset registry schemas outside the exact scope of the user's request.
- **No accidental live deploys or secret leaks:** Never trigger production deployments or print/commit credentials during development or testing.
- **Preserve CLI & registry compatibility:** Keep existing CLI commands and asset registry formats backwards-compatible.

## Verification
Run `pytest -p no:cacheprovider tests/` and confirm all tests pass without weakening existing assertions.
