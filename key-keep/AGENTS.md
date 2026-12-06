# key-keep — Agent Guardrails

Read the root `../AGENTS.md` first. `key-keep` is an API-agnostic OS credential vault, AI governance layer, hosted secret transport, and project scaffolder.

## Guardrails
- **Surgical edits only:** Do not overhaul cryptographic primitives, OS keychain/vault backends, secret-transport envelopes, or governance policies unless explicitly requested.
- **Zero secret leakage:** Never log, print, hardcode, or write plaintext secrets into tests, fixtures, or temp files.
- **Preserve vault format compatibility:** Never break existing stored vault entries or CLI subcommands without an explicit migration requested by the user.

## Verification
Run `pytest -p no:cacheprovider tests/` and confirm all vault/transport/governance tests pass without weakening security assertions.
