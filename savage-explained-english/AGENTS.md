# savage-explained-english — Agent Guardrails

Read `../AGENTS.md` first. `savage-explained-english` (`see`) is a standalone Tanukura tool and Code Puppy cartridge for **Savage Explained English (SEE)** — the **80/20 split** pairing ASD-STE100 precision (80%) with plain human explanation (20%).

## Guardrails
- Keep `savage-explained-english` zero-network and pure-Python so it runs instantaneously in local terminals, CI gates, and agent turns.
- Preserve JSON output schemas (`SeeAuditReport`, `SeeFinding`, `SeeAdvice`) and Code Puppy tool signatures (`see_*`).
- Never apply SEE linting rules to creative fiction prose, verbatim legal statutes, or internal code identifiers — honor the SEE Applicability Matrix.

## Verification
Run from `savage-explained-english`:
- `pytest -v`
- `ruff check src tests` (when `ruff` is installed)
