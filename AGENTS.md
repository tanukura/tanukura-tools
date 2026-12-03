# tanukura-tools — Agent Guardrails

Read the root `../AGENTS.md` first. `tanukura-tools` hosts the Tanukura Bento Suite domain cartridges, MCP server (`tanukura-bento`), and unified Code Puppy hub.

## Guardrails
- **Surgical edits only:** Do not rewrite working cartridges, presets, MCP tool schemas, or loadout behavior outside the exact scope of the user's request.
- **Preserve MCP tool signatures:** Existing tool names, required/optional argument schemas, and JSON response shapes are depended on by agents and automation — never break backwards compatibility without explicit user approval.
- **Keep cartridge isolation:** Changes to one cartridge must not degrade or alter unrelated cartridges or the default loadout.

## Verification
Run the repo's checks/tests via `.\.venv\Scripts\python.exe` and `ruff check` (if installed) on every modified file before reporting done.
