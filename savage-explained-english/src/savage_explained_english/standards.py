"""Canonical Savage Explained English (SEE) standards, profiles, and applicability matrix."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Literal


@dataclass(frozen=True)
class SeeProfileSpec:
    id: str
    title: str
    target_ste_percent: int
    target_human_percent: int
    ste_min_percent: int
    ste_max_percent: int
    max_instruction_words: int
    max_explanation_words: int
    max_noun_cluster: int
    check_jargon: bool
    description: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "title": self.title,
            "target_ste_percent": self.target_ste_percent,
            "target_human_percent": self.target_human_percent,
            "ste_min_percent": self.ste_min_percent,
            "ste_max_percent": self.ste_max_percent,
            "max_instruction_words": self.max_instruction_words,
            "max_explanation_words": self.max_explanation_words,
            "max_noun_cluster": self.max_noun_cluster,
            "check_jargon": self.check_jargon,
            "description": self.description,
        }


@dataclass(frozen=True)
class SeeStandardSpec:
    id: str
    name: str
    category: str
    summary: str
    rules: tuple[str, ...]
    when_to_apply: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "name": self.name,
            "category": self.category,
            "summary": self.summary,
            "rules": list(self.rules),
            "when_to_apply": self.when_to_apply,
        }


@dataclass(frozen=True)
class ApplicabilityEntry:
    surface: str
    apply: Literal["yes", "strict_ste", "summary_only", "no"]
    profile: str | None
    target_split: str
    keywords: tuple[str, ...]
    when_to_run: str
    why: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "surface": self.surface,
            "apply": self.apply,
            "profile": self.profile,
            "target_split": self.target_split,
            "keywords": list(self.keywords),
            "when_to_run": self.when_to_run,
            "why": self.why,
        }


SEE_PROFILES: dict[str, SeeProfileSpec] = {
    "web": SeeProfileSpec(
        id="web",
        title="Website & Landing Pages (80/20 SEE)",
        target_ste_percent=80,
        target_human_percent=20,
        ste_min_percent=65,
        ste_max_percent=92,
        max_instruction_words=20,
        max_explanation_words=25,
        max_noun_cluster=3,
        check_jargon=True,
        description="Public websites, landing pages, onboarding, modals, and visitor feature explainers.",
    ),
    "app_ui": SeeProfileSpec(
        id="app_ui",
        title="Interactive App UI (85/15 SEE)",
        target_ste_percent=85,
        target_human_percent=15,
        ste_min_percent=70,
        ste_max_percent=98,
        max_instruction_words=18,
        max_explanation_words=24,
        max_noun_cluster=3,
        check_jargon=True,
        description="Web/desktop app controls, sidebars, forms, tooltips, empty states, and inline guidance.",
    ),
    "errors": SeeProfileSpec(
        id="errors",
        title="Error & Status Messages (100/0 Strict STE)",
        target_ste_percent=100,
        target_human_percent=0,
        ste_min_percent=90,
        ste_max_percent=100,
        max_instruction_words=20,
        max_explanation_words=20,
        max_noun_cluster=3,
        check_jargon=True,
        description="API/UI error messages, alerts, and validation failures: state what happened and the next step.",
    ),
    "docs": SeeProfileSpec(
        id="docs",
        title="User Guides, Help & READMEs (80/20 SEE)",
        target_ste_percent=80,
        target_human_percent=20,
        ste_min_percent=60,
        ste_max_percent=92,
        max_instruction_words=20,
        max_explanation_words=25,
        max_noun_cluster=3,
        check_jargon=False,
        description="User-facing docs, quickstarts, FAQs, and help panels pairing exact steps with brief mental models.",
    ),
    "email": SeeProfileSpec(
        id="email",
        title="Transactional Emails & Notices (80/20 SEE)",
        target_ste_percent=80,
        target_human_percent=20,
        ste_min_percent=65,
        ste_max_percent=92,
        max_instruction_words=20,
        max_explanation_words=25,
        max_noun_cluster=3,
        check_jargon=True,
        description="Verification emails, launch announcements, and plain-English policy summaries.",
    ),
}


SEE_STANDARDS_REGISTRY: dict[str, SeeStandardSpec] = {
    "SEE_80_20": SeeStandardSpec(
        id="SEE_80_20",
        name="Savage Explained English (SEE) 80/20 Split",
        category="writing_workflow",
        summary=(
            "Pairs 80% ASD-STE100 precision (what a feature does and what to do next) with "
            "20% plain human explanation (why it matters in everyday language)."
        ),
        rules=(
            "Classify every copy slot into the 80% STE Precision Zone or the 20% Plain Human Context Zone.",
            "Keep navigation, buttons, forms, tooltips, instructions, and errors in the 80% STE Precision Zone.",
            "Reserve the 20% Plain Human Zone for hero subtitles, 1-sentence 'why this helps' intros, analogies, and warm feedback.",
            "Never dilute error messages, buttons, or legal consents with hype or filler.",
        ),
        when_to_apply="All user-facing websites, apps, onboarding flows, user guides, and transactional emails.",
    ),
    "ASD_STE100_CORE": SeeStandardSpec(
        id="ASD_STE100_CORE",
        name="ASD-STE100 Software & Web Core Rules",
        category="controlled_english",
        summary="Seven high-signal Simplified Technical English rules adapted for product UI and documentation.",
        rules=(
            "SEE-TERM: One term, one meaning — enforce the project glossary and ban synonyms for the same feature.",
            "SEE-LEN: Keep instructions <= 20 words and explanations <= 25 words; one action or idea per sentence.",
            "SEE-PASSIVE: Use active voice and imperative verbs for user actions ('Select', 'Enter', 'Save', 'Check').",
            "SEE-BUZZWORD: Replace vague buzzwords ('leverage', 'utilize', 'seamlessly', 'orchestrate', 'empower') with plain words.",
            "SEE-NOUN-STACK: Limit noun clusters to 3 words max unless using an approved product feature name.",
            "SEE-JARGON: Keep internal engineering terms ('database', 'payload', 'JSON', 'OTP', 'URN', 'endpoint') out of public visitor UI.",
            "SEE-ACTION: Error and empty states must say what happened and what the user should do next.",
        ),
        when_to_apply="Every text segment classified in the 80% STE Precision Zone (and 100% of error messages).",
    ),
    "SEE_APPLICABILITY": SeeStandardSpec(
        id="SEE_APPLICABILITY",
        name="SEE Applicability & Exemption Policy",
        category="governance",
        summary="Defines where SEE adds clarity and where it must stay out of the way.",
        rules=(
            "ALWAYS apply SEE to public sites, interactive app UI, error messages, user docs, help panels, and transactional emails.",
            "On legal terms/privacy pages, leave binding legal clauses intact and add a SEE Plain-English Summary box at the top.",
            "NEVER apply SEE to creative fiction, story manuscripts, character dialogue, literary quotes, or internal code identifiers.",
        ),
        when_to_apply="Run `see when <context>` before starting any writing, UI redesign, or audit pass.",
    ),
}


SEE_APPLICABILITY_MATRIX: tuple[ApplicabilityEntry, ...] = (
    ApplicabilityEntry(
        surface="Public Websites & Landing Pages",
        apply="yes",
        profile="web",
        target_split="80% STE / 20% Human",
        keywords=("website", "site", "landing", "homepage", "page", "html", "marketing", "web", "modal", "trivia", "onboarding"),
        when_to_run="Before publishing any new page, redesign, feature section, or modal copy.",
        why="Visitors decide in seconds whether they understand what your product does (80%) and why it matters (20%).",
    ),
    ApplicabilityEntry(
        surface="Interactive App UI (Web / Desktop / TUI)",
        apply="yes",
        profile="app_ui",
        target_split="85% STE / 15% Human",
        keywords=("ui", "app", "studio", "sidebar", "button", "tooltip", "form", "tsx", "jsx", "react", "settings", "dashboard", "empty state"),
        when_to_run="Whenever adding or revising screens, sidebars, forms, tooltips, or controls.",
        why="Interactive screens need instant scannability and unambiguous actions; human context belongs in brief screen intros.",
    ),
    ApplicabilityEntry(
        surface="Error Messages, Alerts & Validation States",
        apply="strict_ste",
        profile="errors",
        target_split="100% STE / 0% Fluff",
        keywords=("error", "alert", "warning", "validation", "httpexception", "toast", "status", "failure"),
        when_to_run="Whenever writing backend API errors, form validation messages, or failure banners.",
        why="When something breaks, users need (1) what happened and (2) what to do next — zero jokes, hype, or internal jargon.",
    ),
    ApplicabilityEntry(
        surface="User Docs, Help Panels, FAQs & READMEs",
        apply="yes",
        profile="docs",
        target_split="80% STE / 20% Human",
        keywords=("docs", "readme", "guide", "help", "faq", "walkthrough", "tutorial", "quickstart", "manual", "markdown"),
        when_to_run="When documenting how a feature works, writing onboarding guides, or explaining workflows.",
        why="Steps stay exact and repeatable (80%) while short mental models explain why each step matters (20%).",
    ),
    ApplicabilityEntry(
        surface="Transactional Emails & Release Notes",
        apply="yes",
        profile="email",
        target_split="80% STE / 20% Human",
        keywords=("email", "otp", "notification", "announcement", "changelog", "release notes"),
        when_to_run="Before shipping access-key emails, notifications, or launch messages.",
        why="People scan emails in 5 seconds; the main action must be unmistakable and jargon-free.",
    ),
    ApplicabilityEntry(
        surface="Terms of Service & Privacy Policy",
        apply="summary_only",
        profile="web",
        target_split="Plain-English Summary (80/20) + Intact Legal Clauses",
        keywords=("terms", "tos", "privacy", "legal", "policy", "coppa", "gdpr", "license"),
        when_to_run="When authoring or updating legal pages — add a SEE Plain-English Summary card at the top.",
        why="Legal clauses require statutory accuracy, while a SEE summary ensures real people understand the rules immediately.",
    ),
    ApplicabilityEntry(
        surface="Creative Fiction, Story Manuscripts & Quotes",
        apply="no",
        profile=None,
        target_split="Exempt (Preserve Artistic Voice)",
        keywords=("novel", "fiction", "story prose", "manuscript", "dialogue", "poem", "quote", "chapter text", "lore prose"),
        when_to_run="Do NOT run SEE on creative prose, dialogue, or literary quotes.",
        why="Stories rely on literary rhythm, voice, metaphor, and subtext — controlled English would flatten creative craft.",
    ),
    ApplicabilityEntry(
        surface="Internal Code, Schemas & Architecture Specs",
        apply="no",
        profile=None,
        target_split="Exempt Internals (Apply SEE Only to User-Facing Surfaces)",
        keywords=("code", "schema", "rust", "architecture", "sql", "contract", "internal api", "unit test", "refactor"),
        when_to_run="Exempt internal identifiers and engineering specs; run SEE only on CLI help text and user-facing error strings.",
        why="Engineering terms like JSON, URN, payload, and schema are exact and necessary inside code, just not in public UI.",
    ),
)


# Curated buzzwords, corporate filler, and unnecessarily formal words -> plain STE alternatives
BUZZWORD_REPLACEMENTS: dict[str, str] = {
    "leverage": "use",
    "leveraging": "using",
    "leveraged": "used",
    "utilize": "use",
    "utilizing": "using",
    "utilized": "used",
    "utilization": "use",
    "orchestrate": "coordinate or run",
    "orchestrating": "running",
    "orchestrated": "run",
    "seamlessly": "(remove — describe the actual behavior)",
    "seamless": "direct or automatic",
    "empower": "help",
    "empowering": "helping",
    "empowered": "helped",
    "synergize": "combine",
    "synergy": "combined effect",
    "next-generation": "(state the specific capability)",
    "cutting-edge": "(state the specific capability)",
    "world-class": "(state the concrete benefit)",
    "revolutionary": "(state what changed)",
    "game-changing": "(state what improved)",
    "best-in-class": "(state the measurable advantage)",
    "facilitate": "help or run",
    "facilitating": "helping",
    "commence": "start",
    "terminate": "stop or end",
    "subsequently": "then",
    "aforementioned": "this or that",
    "functionality": "feature",
    "in order to": "to",
    "prior to": "before",
    "with respect to": "about",
    "at this point in time": "now",
    "in the event that": "if",
    "due to the fact that": "because",
    "unlock & flex": "earn and share",
}


# Internal engineering jargon that should not leak into normal public visitor UI
DEFAULT_PUBLIC_JARGON: tuple[str, ...] = (
    "in the database",
    "database",
    "backend",
    "payload",
    "json",
    "otp",
    "endpoint",
    "urn",
    "firestore",
    "sqlite",
    "cloud run",
    "schema",
    "telemetry",
    "microservice",
    "mutex",
    "webhook",
    "tenant",
)


# Common adjectives/states that look like past participles after "be" but are NOT passive voice
PASSIVE_ADJECTIVE_EXEMPTIONS: frozenset[str] = frozenset(
    {
        "able",
        "active",
        "allowed",
        "available",
        "based",
        "blocked",
        "checked",
        "closed",
        "complete",
        "completed",
        "configured",
        "connected",
        "disabled",
        "done",
        "empty",
        "enabled",
        "expired",
        "finished",
        "fixed",
        "free",
        "hidden",
        "included",
        "installed",
        "invalid",
        "known",
        "limited",
        "linked",
        "listed",
        "loaded",
        "locked",
        "logged",
        "missing",
        "needed",
        "offline",
        "online",
        "open",
        "optional",
        "paused",
        "pinned",
        "protected",
        "ready",
        "required",
        "reserved",
        "safe",
        "saved",
        "selected",
        "shared",
        "signed",
        "stored",
        "supported",
        "tied",
        "unavailable",
        "unconfigured",
        "unlocked",
        "unplaced",
        "unsigned",
        "updated",
        "used",
        "valid",
        "verified",
        "visible",
        "welcome",
    }
)


# Imperative / actionable verbs helpful for verifying actionable error & instruction messages
ACTIONABLE_VERBS: frozenset[str] = frozenset(
    {
        "add",
        "check",
        "choose",
        "click",
        "close",
        "confirm",
        "connect",
        "contact",
        "copy",
        "create",
        "delete",
        "download",
        "edit",
        "email",
        "enter",
        "fix",
        "get",
        "go",
        "join",
        "open",
        "paste",
        "refresh",
        "reload",
        "remove",
        "request",
        "reset",
        "retry",
        "return",
        "review",
        "run",
        "save",
        "select",
        "send",
        "set",
        "share",
        "sign",
        "start",
        "stop",
        "switch",
        "try",
        "update",
        "upload",
        "use",
        "verify",
        "view",
        "wait",
    }
)


def get_standard_spec(standard_id: str) -> SeeStandardSpec | None:
    """Lookup a canonical SEE standard by ID (case-insensitive)."""
    key = standard_id.strip().upper()
    return SEE_STANDARDS_REGISTRY.get(key)
