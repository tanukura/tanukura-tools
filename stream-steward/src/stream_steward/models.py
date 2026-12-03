"""Pydantic data models for Stream Steward — agnostic 3-stage upstream drift & wrapper sync pipeline."""

from __future__ import annotations

from datetime import UTC, datetime
from enum import StrEnum
from typing import Any

from pydantic import BaseModel, Field


def utc_now_iso() -> str:
    return datetime.now(UTC).isoformat()


class TriageClass(StrEnum):
    UP_TO_DATE = "UP_TO_DATE"
    NO_OP = "NO_OP"
    NEW_FEATURE = "NEW_FEATURE"
    BREAKING = "BREAKING"
    ERROR = "ERROR"


class SyncStatus(StrEnum):
    PLANNED = "planned"
    DRY_RUN = "dry_run"
    RUNNING = "running"
    VERIFIED = "verified"
    APPLIED = "applied"
    FAILED = "failed"


class StewardSettings(BaseModel):
    enabled: bool = False  # Starts safely OFF (manual/dry-run until user enables scheduled runs)
    check_interval_s: int = 3600
    auto_fetch: bool = False
    publish_bento_events: bool = True
    # Stage 2: Model-agnostic OpenAI-compatible triage endpoint (optional — falls back to deterministic triage)
    triage_base_url: str = ""  # e.g. http://127.0.0.1:8888/v1 or http://127.0.0.1:1234/v1
    triage_model: str = ""
    triage_api_key_env: str = ""  # Optional env var name (zero secrets on disk)
    # Stage 3: Agent-agnostic CLI command template ({prompt_file} & {worktree} placeholders)
    default_agent_cmd: str = ""
    open_draft_pr: bool = False


class TrackedStream(BaseModel):
    """Links any upstream Git repository to a downstream wrapper repository (language & framework agnostic)."""

    id: str
    name: str
    upstream_url: str = ""
    upstream_remote: str = "origin"
    upstream_branch: str = "main"
    upstream_local_path: str
    wrapper_local_path: str = ""
    manifest_rel_path: str = "WRAPPER_MANIFEST.md"
    sync_state_rel_path: str = ".upstream-sync.json"
    public_surface_globs: list[str] = Field(
        default_factory=lambda: [
            "src/api/**",
            "src/cli/**",
            "schemas/**",
            "*.d.ts",
            "pyproject.toml",
            "**/config.py",
            "**/schemas.py",
        ]
    )
    test_cmd: str = ""  # Agnostic verification command e.g. "uv run pytest", "bun test", "cargo test"
    agent_cmd: str = ""  # Optional per-stream agent CLI override
    pinned_sha: str = ""
    latest_upstream_sha: str = ""
    commits_behind: int = 0
    classification: TriageClass = TriageClass.UP_TO_DATE
    enabled: bool = True
    last_checked_at: str = ""
    updated_at: str = Field(default_factory=utc_now_iso)


class DriftReport(BaseModel):
    """Output of Stage 1 (Zero-Token Diff Filter) + Stage 2 (Semantic Triage)."""

    id: str
    stream_id: str
    stream_name: str
    base_sha: str
    head_sha: str
    commits_behind: int = 0
    commit_subjects: list[str] = Field(default_factory=list)
    changed_files: list[str] = Field(default_factory=list)
    surface_hits: list[str] = Field(default_factory=list)
    filtered_diff: str = ""
    classification: TriageClass = TriageClass.UP_TO_DATE
    triage_mode: str = "deterministic"  # deterministic | llm
    affected_surfaces: list[str] = Field(default_factory=list)
    summary: str = ""
    triage_prompt: str = ""
    implementation_prompt: str = ""
    created_at: str = Field(default_factory=utc_now_iso)


class SyncPipelineRun(BaseModel):
    """Output of Stage 3 (Isolated Git Worktree Execution & Verification)."""

    id: str
    stream_id: str
    stream_name: str
    from_sha: str
    to_sha: str
    classification: TriageClass = TriageClass.UP_TO_DATE
    branch_name: str = ""
    worktree_path: str = ""
    status: SyncStatus = SyncStatus.DRY_RUN
    tests_passed: bool | None = None
    draft_pr_url: str = ""
    steps: list[str] = Field(default_factory=list)
    logs: str = ""
    created_at: str = Field(default_factory=utc_now_iso)


class StewardOverview(BaseModel):
    settings: StewardSettings
    streams: list[TrackedStream]
    recent_reports: list[DriftReport]
    recent_syncs: list[SyncPipelineRun]
    bento_peers: list[dict[str, Any]] = Field(default_factory=list)
    counts: dict[str, int] = Field(default_factory=dict)
