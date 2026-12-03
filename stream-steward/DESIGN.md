<div align="center">

<a href="https://github.com/tanukura">
  <img src="docs/assets/tanukura-bento-shield.svg" alt="Tanukura Bento Suite v0.0.1" width="280" />
</a>

# Stream Steward — System Design &amp; Architecture

<p>
  <a href="README.md"><img src="https://img.shields.io/badge/Back_to-README-18181B?style=flat" alt="Back to README" /></a>
  <a href="https://github.com/tanukura"><img src="https://img.shields.io/badge/Tanukura-Bento_v0.0.1-BA2F1D?style=flat" alt="Tanukura Bento v0.0.1" /></a>
  <img src="https://img.shields.io/badge/Bento_Port-8770-7C3AED?style=flat" alt="Bento Port 8770" />
</p>

</div>

---

## 1. Design Philosophy: Deterministic-First &amp; Stack-Agnostic

**Stream Steward** makes zero assumptions about the language, framework, LLM provider, or coding agent used by any tracked repository. It enforces strict separation between untouched upstream checkouts and downstream wrappers using two repo-local control files:

- **`.upstream-sync.json`** — Machine-readable state tracker (`upstream_remote`, `upstream_branch`, `last_synced_sha`, `public_surface_globs`).
- **`WRAPPER_MANIFEST.md`** — Human-authored guardrail &amp; parity contract (Wrapped Surfaces, Intentionally Excluded Surfaces, Translation &amp; Parity Testing Conventions).

---

## 2. Three-Stage Pipeline Architecture

```mermaid
flowchart TB
    subgraph S1["Stage 1 · Deterministic Fetch & Diff Filter (Zero-Token)"]
        FETCH["git fetch upstream + rev-parse"]
        DIFF["Filter diff to public_surface_globs"]
        EARLY["Empty surface diff -> NO_OP (0 tokens)"]
    end

    subgraph S2["Stage 2 · Semantic Triage (Low-Token)"]
        PROMPT["Render Triage Prompt<br/>(WRAPPER_MANIFEST.md + log + filtered diff)"]
        LLM["Any OpenAI-Compat /v1 Model<br/>(or Deterministic Fallback)"]
        CLASS["Classify: NO_OP | NEW_FEATURE | BREAKING"]
    end

    subgraph S3["Stage 3 · Isolated Worktree Execution (Agentic)"]
        WT["git worktree add -b sync/upstream-sha"]
        AGENT["Run Configured Agent CLI in Worktree"]
        TEST["Run Configured test_cmd (pytest / bun / cargo / go)"]
        COMMIT["Update .upstream-sync.json + Commit + Remove Worktree"]
    end

    subgraph BENTO["Tanukura Bento Suite (:8770)"]
        BUS[("BentoEventBus WAL")]
        PP["pr-proctor (:8765)"]
    end

    FETCH --> DIFF
    DIFF -->|"no hits"| EARLY
    DIFF -->|"surface hits"| PROMPT
    PROMPT --> LLM --> CLASS
    CLASS -->|"NO_OP"| EARLY
    CLASS -->|"NEW_FEATURE / BREAKING"| BUS
    CLASS -->|"Stage 3 trigger"| WT
    WT --> AGENT --> TEST --> COMMIT --> BUS
    BUS -.-> PP
```

---

## 3. Cross-App Bento Sequence (`stream-steward` ↔ `pr-proctor`)

```mermaid
sequenceDiagram
    participant SS as Stream Steward (:8770)
    participant UP as Upstream Git Repo
    participant WT as Isolated Wrapper Worktree
    participant BUS as BentoEventBus
    participant PP as pr-proctor (:8765)

    SS->>UP: Stage 1: git log & filtered git diff (-- public_surface_globs)
    UP-->>SS: Surface diff
    SS->>SS: Stage 2: Triage vs WRAPPER_MANIFEST.md -> BREAKING
    SS->>BUS: publish("stream.drift_detected", {stream_id, classification, surface_hits})
    SS->>WT: Stage 3: Provision worktree -> Agent CLI -> test_cmd -> Commit sync branch
    WT-->>SS: Verified branch sync/upstream-<sha> (worktree removed)
    SS->>BUS: publish("stream.sync_completed", {branch_name, tests_passed: true})
    BUS-->>PP: Ready for automated PR review when Draft PR opens
```

---

## 4. REST API Contract (`http://127.0.0.1:8770`)

| Method &amp; Endpoint | Description |
| :--- | :--- |
| `GET /api/health` | Health check &amp; version |
| `GET /api/bento/manifest` · `/api/bento/peers` · `POST /api/bento/events` | Standard Tanukura Bento Suite router |
| `GET /api/overview` | Dashboard snapshot (settings, streams, triage reports, sync runs, Bento peers, counts) |
| `GET / PUT /api/settings` | Configure Stage 2 OpenAI-compatible triage endpoint &amp; Stage 3 default agent CLI |
| `GET / POST / DELETE /api/streams` | Manage tracked upstream-to-wrapper pairs |
| `POST /api/streams/{id}/scaffold-contract` | Generate starter `.upstream-sync.json` &amp; `WRAPPER_MANIFEST.md` |
| `POST /api/streams/{id}/analyze` | Execute Stage 1 (Zero-Token Diff) + Stage 2 (Semantic Triage) &amp; emit `stream.drift_detected` |
| `POST /api/streams/{id}/plan-sync` | Execute Stage 3 (`dry_run: true` for plan, `dry_run: false` for real isolated worktree execution) |
| `GET /api/drift` · `GET /api/sync` | Historical triage reports and worktree sync runs |
| `GET /api/logs` | Live ring-buffer activity console |
