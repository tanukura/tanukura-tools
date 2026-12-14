"""Project glossary loader, built-in presets, and AGENTS.md snippet generator for SEE."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field

ProfileId = Literal["web", "app_ui", "errors", "docs", "email"]


class SeeGlossary(BaseModel):
    """Project-specific terminology and scoping rules for Savage Explained English (SEE)."""

    project: str = "default"
    default_profile: ProfileId = "web"
    approved_terms: dict[str, list[str]] = Field(
        default_factory=dict,
        description="Mapping of canonical approved term -> list of forbidden synonyms.",
    )
    allowed_feature_names: list[str] = Field(
        default_factory=list,
        description="Multi-word official product or feature names exempt from noun-cluster checks.",
    )
    forbidden_jargon: list[str] = Field(
        default_factory=list,
        description="Extra internal terms forbidden in public visitor copy.",
    )
    allowed_jargon: list[str] = Field(
        default_factory=list,
        description="Terms intentionally permitted even under jargon-checked profiles.",
    )
    exempt_globs: list[str] = Field(
        default_factory=lambda: [
            "**/.git/**",
            "**/.venv/**",
            "**/node_modules/**",
            "**/dist/**",
            "**/tests/**",
            "**/__pycache__/**",
        ],
        description="Glob patterns skipped during directory audits.",
    )

    def to_json(self) -> str:
        return json.dumps(self.model_dump(mode="json"), indent=2) + "\n"


def build_preset_glossary(preset: str = "default", project_name: str | None = None) -> SeeGlossary:
    """Create a starter SEE glossary from a built-in preset (`default`, `storyarch-web`, `storyarch-studio`)."""
    key = preset.strip().lower()
    if key == "storyarch-web":
        return SeeGlossary(
            project=project_name or "storyarch-web",
            default_profile="web",
            approved_terms={
                "6-digit access key": [
                    "6-digit email pass",
                    "6-digit key",
                    "Architect Pass",
                    "verification code",
                    "OTP",
                ],
                "Friend Code": ["Architect Code", "referral code"],
                "Friend Invite Link": ["referral URL", "rival link"],
                "Group League": ["friend crew", "trivia guild"],
                "Continuity Check": ["continuity validation engine", "validation engine"],
            },
            allowed_feature_names=[
                "StoryArch.ai",
                "Novel Know-It-All",
                "Story Arch",
                "Story Arc",
                "Node Map",
                "Locked Canon",
                "Friend Invite Link",
                "Friends Leaderboard",
                "Global Leaderboard",
                "Group League",
                "Golden Quills",
                "Golden Quill",
                "Guild Founder",
                "Terms of Service",
                "Privacy Notice",
                "Plain-English Summary",
            ],
            forbidden_jargon=["in the database", "STORYARCH_ADMIN_TOKEN"],
            allowed_jargon=[],
            exempt_globs=[
                "**/.git/**",
                "**/.venv/**",
                "**/tests/**",
                "**/docs/**",
                "**/scripts/**",
                "**/sites/**/admin.html",
                "**/server/pages/admin.html",
                "**/server/trivia_bank.py",
                "**/portraits/**",
            ],
        )

    if key == "storyarch-studio":
        return SeeGlossary(
            project=project_name or "storyarch-private-web-app",
            default_profile="app_ui",
            approved_terms={
                "Story": ["project file", "narrative object"],
                "Chapter": ["arc unit"],
                "Continuity Check": ["continuity validation engine", "graph validator"],
                "Locked Canon": ["immutable lore guardrail", "canon guardrail"],
                "Workspace": ["tenant container"],
            },
            allowed_feature_names=[
                "StoryArch Studio",
                "Story Binder",
                "Story Arc",
                "Node Map",
                "Locked Canon",
                "Continuity Check",
                "Creative Lens",
                "Public Domain Library",
            ],
            forbidden_jargon=["tenant", "payload", "URN", "endpoint", "schema"],
            allowed_jargon=["JSON"],
            exempt_globs=[
                "**/.git/**",
                "**/node_modules/**",
                "**/dist/**",
                "**/tests/**",
            ],
        )

    return SeeGlossary(
        project=project_name or "default",
        default_profile="web",
        approved_terms={
            "Sign in": ["Log onto", "Authenticate session"],
            "Account": ["User entity"],
        },
        allowed_feature_names=[],
        forbidden_jargon=[],
        allowed_jargon=[],
    )


def find_glossary_file(start_path: Path) -> Path | None:
    """Walk upward from `start_path` looking for `see-glossary.json` or `.see.json`."""
    cur = start_path.resolve()
    if cur.is_file():
        cur = cur.parent
    for directory in (cur, *cur.parents):
        for name in ("see-glossary.json", ".see.json"):
            candidate = directory / name
            if candidate.is_file():
                return candidate
        if (directory / ".git").exists():
            break
    return None


def load_glossary(
    glossary_path: Path | str | None = None,
    *,
    search_from: Path | None = None,
    preset: str | None = None,
) -> SeeGlossary:
    """Load an explicit glossary file, auto-discover one from `search_from`, or fall back to a preset."""
    if glossary_path is not None:
        path = Path(glossary_path)
        data = json.loads(path.read_text(encoding="utf-8"))
        return SeeGlossary.model_validate(data)

    if preset:
        return build_preset_glossary(preset)

    if search_from is not None:
        found = find_glossary_file(search_from)
        if found is not None:
            data = json.loads(found.read_text(encoding="utf-8"))
            return SeeGlossary.model_validate(data)

    return build_preset_glossary("default")


def render_agents_section(glossary: SeeGlossary) -> str:
    """Generate a drop-in `AGENTS.md` section enforcing Savage Explained English (SEE)."""
    term_rows = "\n".join(
        f"| **{approved}** | {', '.join(f'`{bad}`' for bad in banned)} |"
        for approved, banned in glossary.approved_terms.items()
    )
    if not term_rows:
        term_rows = "| *(Add canonical project terms here)* | *(List banned synonyms)* |"

    return f"""## Savage Explained English (SEE) — 80/20 Copy & Design Standard

When designing pages, writing UI copy, or explaining how features work, follow **Savage Explained English (SEE)** (`80% ASD-STE100 precision / 20% plain human explanation`):

1. **Classify every text slot:** Put buttons, navigation, labels, instructions, tooltips, and errors in the **80% STE Precision Zone**. Put hero subtitles, 1-sentence "why it helps" intros, analogies, and warm encouragement in the **20% Plain Human Zone**.
2. **Enforce one term, one meaning:** Use only the approved terms in `see-glossary.json`:

| Approved Term | Do NOT Use Instead |
| :--- | :--- |
{term_rows}

3. **Keep sentences short and active:** Instructions **<= 20 words**, explanations **<= 25 words**, one action per sentence, active voice, max 3-word noun clusters, zero buzzwords, zero leaked engineering jargon.
4. **Know when NOT to apply SEE:** Exempt creative fiction/prose, verbatim legal statutes (add a SEE Plain-English Summary instead), and internal code identifiers.
5. **Verify before committing:** Run `see check <modified-files> --profile {glossary.default_profile} --strict` (from `tanukura-tools/savage-explained-english`).
"""
