# Contributing to model-mapper

Thanks for helping improve **model-mapper**!

## Contributor License Agreement (CLA)

All pull requests to `tanukura/model-mapper` require signing the [Tanukura CLA](CLA.md) so that **Tanukura** can keep `model-mapper` open-source under `AGPL-3.0` while retaining the ability to offer separate commercial licenses.

You do **not** need to fill out any external form:
1. Open your pull request as normal.
2. The automated **CLA Assistant** GitHub Action will comment on your PR.
3. Reply with:
   ```text
   I have read the CLA Document and I hereby sign the CLA
   ```
4. Your signature is recorded once in `signatures/version1/cla.json` and future PRs will pass automatically.

## Local Development Setup

### Backend (Python 3.12+ / uv)
```bash
uv sync --extra dev
uv run pytest -v
uv run ruff check src tests
```

### Frontend (React + TypeScript + Vite / bun)
```bash
cd frontend
bun install
bun run typecheck
bun run build   # Outputs bundle into src/model_mapper/web_dist/
```

## Pull Request Guidelines
* Keep PRs focused and include tests for new Python engine or adapter behavior.
* Run `uv run pytest`, `uv run ruff check src tests`, and `bun run typecheck && bun run build` before opening a PR.
* Never copy or duplicate model weights in tests or runtime code — zero-copy links (Hard Links, Junctions, Symlinks) are a core invariant of `model-mapper`.
