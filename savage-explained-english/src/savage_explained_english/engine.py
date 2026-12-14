"""Deterministic Savage Explained English (SEE) 80/20 audit engine and applicability advisor."""

from __future__ import annotations

import fnmatch
import re
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field

from savage_explained_english.extractors import (
    CopySegment,
    extract_html,
    extract_js_ts,
    extract_markdown,
    extract_plain_text,
    extract_python_ui_messages,
    extract_segments_for_file,
)
from savage_explained_english.glossary import SeeGlossary, load_glossary
from savage_explained_english.standards import (
    ACTIONABLE_VERBS,
    BUZZWORD_REPLACEMENTS,
    DEFAULT_PUBLIC_JARGON,
    PASSIVE_ADJECTIVE_EXEMPTIONS,
    SEE_APPLICABILITY_MATRIX,
    SEE_PROFILES,
    SeeProfileSpec,
)

Severity = Literal["error", "warning", "info"]

_SENTENCE_SPLIT_RE = re.compile(r"(?<=[.!?])\s+(?=[A-Z0-9\"'“‘(])")
_WORD_RE = re.compile(r"[A-Za-z0-9]+(?:['’-][A-Za-z0-9]+)*")
_PASSIVE_RE = re.compile(
    r"\b(?:is|are|was|were|be|been|being)\s+(?:not\s+)?(?:being\s+)?([a-z]{4,}(?:ed|en))\b",
    re.IGNORECASE,
)
_STACK_NOUNS = frozenset(
    {
        "access",
        "account",
        "api",
        "application",
        "arc",
        "architecture",
        "authentication",
        "boundary",
        "cache",
        "canon",
        "character",
        "check",
        "compiler",
        "config",
        "configuration",
        "container",
        "content",
        "continuity",
        "control",
        "data",
        "database",
        "delivery",
        "deployment",
        "document",
        "endpoint",
        "engine",
        "envelope",
        "error",
        "feature",
        "file",
        "flow",
        "format",
        "framework",
        "gateway",
        "governance",
        "graph",
        "guardrail",
        "handler",
        "identity",
        "inference",
        "layer",
        "library",
        "lifecycle",
        "lock",
        "log",
        "management",
        "manager",
        "manifest",
        "message",
        "metadata",
        "mode",
        "model",
        "module",
        "narrative",
        "node",
        "object",
        "output",
        "package",
        "payload",
        "pipeline",
        "platform",
        "policy",
        "process",
        "profile",
        "project",
        "prompt",
        "provider",
        "record",
        "registry",
        "relay",
        "report",
        "request",
        "response",
        "rule",
        "runtime",
        "safety",
        "schema",
        "security",
        "service",
        "session",
        "setting",
        "spec",
        "stage",
        "state",
        "status",
        "storage",
        "story",
        "studio",
        "sync",
        "system",
        "telemetry",
        "template",
        "tenant",
        "timeline",
        "token",
        "validation",
        "validator",
        "vault",
        "verification",
        "workflow",
        "workspace",
    }
)
_VAGUE_ERROR_PHRASES = frozenset(
    {
        "oops",
        "oops!",
        "error",
        "error!",
        "something went wrong",
        "something went wrong.",
        "an error occurred",
        "an error occurred.",
        "request failed",
        "failed",
        "unknown error",
    }
)
_SUPPORTED_EXTENSIONS = frozenset({".html", ".htm", ".md", ".markdown", ".txt", ".js", ".mjs", ".jsx", ".ts", ".tsx", ".py"})


class SeeFinding(BaseModel):
    rule_id: str
    severity: Severity
    file: str
    line: int
    zone: Literal["ste", "human"]
    snippet: str
    message: str
    suggestion: str = ""


class SeeSplitMetrics(BaseModel):
    ste_words: int = 0
    human_words: int = 0
    total_words: int = 0
    ste_percent: float = 0.0
    human_percent: float = 0.0
    target_ste_percent: int = 80
    target_human_percent: int = 20
    split_status: Literal["on_target", "too_much_human", "too_robotic", "insufficient_sample"] = "insufficient_sample"


class SeeAuditReport(BaseModel):
    ok: bool
    passed: bool
    score: int
    grade: str
    profile: str
    glossary_project: str
    files_audited: list[str] = Field(default_factory=list)
    segments_checked: int = 0
    error_count: int = 0
    warning_count: int = 0
    info_count: int = 0
    split: SeeSplitMetrics = Field(default_factory=SeeSplitMetrics)
    summary_by_rule: dict[str, int] = Field(default_factory=dict)
    findings: list[SeeFinding] = Field(default_factory=list)


class SeeAdvice(BaseModel):
    context: str
    should_apply: bool
    decision: Literal["yes", "strict_ste", "summary_only", "no"]
    matched_surface: str
    recommended_profile: str | None
    target_split: str
    when_to_run: str
    why: str
    checklist: list[str] = Field(default_factory=list)


def _count_words(text: str) -> int:
    return len(_WORD_RE.findall(text))


def _split_sentences(text: str) -> list[str]:
    # Protect common abbreviations and domains like StoryArch.ai, e.g., i.e.
    protected = re.sub(r"\b(e\.g|i\.e|vs|Mr|Mrs|Ms|Dr|St)\.", r"\1<DOT>", text)
    protected = re.sub(r"([A-Za-z0-9])\.(ai|com|org|io|dev|net|js|ts|py|md|html)\b", r"\1<DOT>\2", protected)
    parts = [p.replace("<DOT>", ".").strip() for p in _SENTENCE_SPLIT_RE.split(protected)]
    return [p for p in parts if p]


def _word_boundary_pattern(phrase: str) -> re.Pattern[str]:
    escaped = re.escape(phrase.strip())
    return re.compile(rf"(?<![A-Za-z0-9]){escaped}(?![A-Za-z0-9])", re.IGNORECASE)


def _strip_allowed_feature_names(text: str, feature_names: list[str]) -> str:
    cleaned = text
    for name in sorted(feature_names, key=len, reverse=True):
        if name.strip():
            cleaned = _word_boundary_pattern(name).sub(" ", cleaned)
    return cleaned


def _audit_segments(
    segments: list[CopySegment],
    *,
    profile: SeeProfileSpec,
    glossary: SeeGlossary,
    files_audited: list[str],
    min_score: int = 80,
) -> SeeAuditReport:
    findings: list[SeeFinding] = []
    ste_words = 0
    human_words = 0

    allowed_jargon_lower = {j.strip().lower() for j in glossary.allowed_jargon if j.strip()}
    jargon_terms: list[str] = []
    if profile.check_jargon:
        for term in DEFAULT_PUBLIC_JARGON:
            if term.lower() not in allowed_jargon_lower:
                jargon_terms.append(term)
    for term in glossary.forbidden_jargon:
        if term.strip() and term.lower() not in allowed_jargon_lower and term not in jargon_terms:
            jargon_terms.append(term.strip())

    # Precompile patterns
    jargon_patterns = [(term, _word_boundary_pattern(term)) for term in jargon_terms]
    buzzword_patterns = [(word, repl, _word_boundary_pattern(word)) for word, repl in BUZZWORD_REPLACEMENTS.items()]
    term_patterns: list[tuple[str, str, re.Pattern[str], re.Pattern[str]]] = []
    for approved, banned_list in glossary.approved_terms.items():
        approved_re = _word_boundary_pattern(approved)
        for bad in banned_list:
            if bad.strip():
                term_patterns.append((approved, bad.strip(), _word_boundary_pattern(bad), approved_re))

    for seg in segments:
        words = _count_words(seg.text)
        if words == 0:
            continue
        if seg.zone == "human":
            human_words += words
        else:
            ste_words += words

        snippet = seg.text if len(seg.text) <= 140 else seg.text[:137] + "..."

        # 1. SEE-TERM: One term, one meaning (enforced across both 80% and 20% zones)
        for approved, bad, bad_re, approved_re in term_patterns:
            # Avoid flagging a substring that only appears inside the approved term itself
            text_without_approved = approved_re.sub(" ", seg.text)
            if bad_re.search(text_without_approved):
                findings.append(
                    SeeFinding(
                        rule_id="SEE-TERM",
                        severity="error",
                        file=seg.file,
                        line=seg.line,
                        zone=seg.zone,
                        snippet=snippet,
                        message=f"Inconsistent term {bad!r} violates one-term-one-meaning.",
                        suggestion=f"Replace {bad!r} with the approved term {approved!r}.",
                    )
                )

        # 2. SEE-JARGON: Leaked engineering terms in public UI
        for term, pat in jargon_patterns:
            if pat.search(seg.text):
                findings.append(
                    SeeFinding(
                        rule_id="SEE-JARGON",
                        severity="error",
                        file=seg.file,
                        line=seg.line,
                        zone=seg.zone,
                        snippet=snippet,
                        message=f"Internal engineering term {term!r} appears in user-facing copy.",
                        suggestion=f"Remove {term!r} and explain the behavior in plain words.",
                    )
                )

        # 3. SEE-BUZZWORD: Inflated corporate words / filler
        for bad_word, replacement, pat in buzzword_patterns:
            if pat.search(seg.text):
                findings.append(
                    SeeFinding(
                        rule_id="SEE-BUZZWORD",
                        severity="warning",
                        file=seg.file,
                        line=seg.line,
                        zone=seg.zone,
                        snippet=snippet,
                        message=f"Vague or inflated wording {bad_word!r} reduces clarity.",
                        suggestion=f"Replace {bad_word!r} with: {replacement}.",
                    )
                )

        # 4. SEE-LEN: Sentence length cap (<= 20 instruction / <= 25 explanation)
        is_instruction_like = seg.kind in ("instruction", "error") or profile.id == "errors"
        limit = profile.max_instruction_words if is_instruction_like else profile.max_explanation_words
        for sentence in _split_sentences(seg.text):
            s_words = _count_words(sentence)
            if s_words > limit:
                sev: Severity = "error" if s_words >= limit + 15 else "warning"
                findings.append(
                    SeeFinding(
                        rule_id="SEE-LEN",
                        severity=sev,
                        file=seg.file,
                        line=seg.line,
                        zone=seg.zone,
                        snippet=sentence if len(sentence) <= 140 else sentence[:137] + "...",
                        message=f"Sentence has {s_words} words (limit is {limit} for {seg.kind}).",
                        suggestion="Split into two short sentences with one action or idea per sentence.",
                    )
                )

        # 5. SEE-PASSIVE: Passive voice in STE instructions & error messages
        if seg.zone == "ste" and seg.kind in ("instruction", "error", "explanation"):
            for m in _PASSIVE_RE.finditer(seg.text):
                participle = m.group(1).lower()
                if participle in PASSIVE_ADJECTIVE_EXEMPTIONS:
                    continue
                findings.append(
                    SeeFinding(
                        rule_id="SEE-PASSIVE",
                        severity="warning",
                        file=seg.file,
                        line=seg.line,
                        zone=seg.zone,
                        snippet=snippet,
                        message=f"Possible passive phrasing ({m.group(0)!r}) in STE zone.",
                        suggestion="Rewrite in active voice starting with who does the action or a direct verb.",
                    )
                )
                break

        # 6. SEE-NOUN-STACK: Dense technical noun stacks (> max_noun_cluster)
        if seg.kind not in ("hero", "heading"):
            scrubbed = _strip_allowed_feature_names(seg.text, glossary.allowed_feature_names)
            tokens = re.findall(r"[A-Za-z][A-Za-z0-9'-]*", scrubbed)
            run_words: list[str] = []
            for tok in tokens:
                base = tok.lower().rstrip("s") if len(tok) > 4 and tok.lower().endswith("s") else tok.lower()
                if tok.lower() in _STACK_NOUNS or base in _STACK_NOUNS:
                    run_words.append(tok)
                    if len(run_words) > profile.max_noun_cluster:
                        stack = " ".join(run_words)
                        findings.append(
                            SeeFinding(
                                rule_id="SEE-NOUN-STACK",
                                severity="warning",
                                file=seg.file,
                                line=seg.line,
                                zone=seg.zone,
                                snippet=snippet,
                                message=f"Dense noun stack ({len(run_words)} words): {stack!r}.",
                                suggestion="Break up noun clusters over 3 words using simple prepositions ('for', 'of', 'in').",
                            )
                        )
                        break
                else:
                    run_words.clear()

        # 7. SEE-ACTION: Vague dead-end error messages
        if seg.kind == "error" or profile.id == "errors":
            norm_err = seg.text.strip().lower()
            err_words = {w.lower() for w in _WORD_RE.findall(seg.text)}
            if norm_err in _VAGUE_ERROR_PHRASES or (words <= 4 and not (err_words & ACTIONABLE_VERBS)):
                findings.append(
                    SeeFinding(
                        rule_id="SEE-ACTION",
                        severity="warning",
                        file=seg.file,
                        line=seg.line,
                        zone=seg.zone,
                        snippet=snippet,
                        message="Error message does not clearly state what happened and what to do next.",
                        suggestion="State the cause briefly and tell the user the exact next action (e.g., 'Enter a valid email address.').",
                    )
                )

    # 8. SEE-SPLIT: 80/20 Balance Analysis
    total_words = ste_words + human_words
    if total_words >= 40:
        ste_pct = round((ste_words / total_words) * 100.0, 1)
        human_pct = round(100.0 - ste_pct, 1)
        if ste_pct < profile.ste_min_percent:
            split_status: Literal["on_target", "too_much_human", "too_robotic", "insufficient_sample"] = "too_much_human"
            findings.append(
                SeeFinding(
                    rule_id="SEE-SPLIT",
                    severity="warning",
                    file=files_audited[0] if len(files_audited) == 1 else "<audit>",
                    line=1,
                    zone="human",
                    snippet=f"Observed {ste_pct}% STE / {human_pct}% Human (target {profile.target_ste_percent}/{profile.target_human_percent})",
                    message=f"Copy leans too heavily on prose ({human_pct}% Human vs {profile.target_human_percent}% target).",
                    suggestion="Convert feature explanations and steps into crisp STE sentences and keep human context to 1-2 short intro lines.",
                )
            )
        elif ste_pct > profile.ste_max_percent and profile.target_human_percent > 0:
            split_status = "too_robotic"
            findings.append(
                SeeFinding(
                    rule_id="SEE-SPLIT",
                    severity="info",
                    file=files_audited[0] if len(files_audited) == 1 else "<audit>",
                    line=1,
                    zone="ste",
                    snippet=f"Observed {ste_pct}% STE / {human_pct}% Human (target {profile.target_ste_percent}/{profile.target_human_percent})",
                    message=f"Copy is {ste_pct}% STE with almost no plain human context ({human_pct}%).",
                    suggestion="Consider adding 1 brief, plain human sentence explaining why this screen or feature helps the user.",
                )
            )
        else:
            split_status = "on_target"
    else:
        ste_pct = round((ste_words / total_words) * 100.0, 1) if total_words else 0.0
        human_pct = round(100.0 - ste_pct, 1) if total_words else 0.0
        split_status = "insufficient_sample"

    error_count = sum(1 for f in findings if f.severity == "error")
    warning_count = sum(1 for f in findings if f.severity == "warning")
    info_count = sum(1 for f in findings if f.severity == "info")

    score = max(0, min(100, 100 - (error_count * 12) - (warning_count * 4) - (info_count * 1)))
    if score >= 90:
        grade = "A"
    elif score >= 80:
        grade = "B"
    elif score >= 70:
        grade = "C"
    elif score >= 60:
        grade = "D"
    else:
        grade = "F"

    summary_by_rule: dict[str, int] = {}
    for f in findings:
        summary_by_rule[f.rule_id] = summary_by_rule.get(f.rule_id, 0) + 1

    passed = error_count == 0 and score >= min_score
    return SeeAuditReport(
        ok=True,
        passed=passed,
        score=score,
        grade=grade,
        profile=profile.id,
        glossary_project=glossary.project,
        files_audited=files_audited,
        segments_checked=len(segments),
        error_count=error_count,
        warning_count=warning_count,
        info_count=info_count,
        split=SeeSplitMetrics(
            ste_words=ste_words,
            human_words=human_words,
            total_words=total_words,
            ste_percent=ste_pct,
            human_percent=human_pct,
            target_ste_percent=profile.target_ste_percent,
            target_human_percent=profile.target_human_percent,
            split_status=split_status,
        ),
        summary_by_rule=summary_by_rule,
        findings=findings,
    )


def audit_text(
    text: str,
    *,
    format_hint: Literal["text", "markdown", "html", "js", "python"] = "text",
    profile: str | None = None,
    glossary: SeeGlossary | None = None,
    source_name: str = "<text>",
    min_score: int = 80,
) -> SeeAuditReport:
    """Audit raw text, HTML, Markdown, JS/TS, or Python user-facing strings against SEE."""
    active_glossary = glossary or load_glossary()
    profile_key = (profile or active_glossary.default_profile).strip().lower()
    if profile_key not in SEE_PROFILES:
        raise ValueError(f"Unknown SEE profile {profile_key!r}. Choose from: {', '.join(SEE_PROFILES)}")
    profile_spec = SEE_PROFILES[profile_key]

    if format_hint == "html":
        segments = extract_html(text, source=source_name)
    elif format_hint == "markdown":
        segments = extract_markdown(text, source=source_name)
    elif format_hint == "js":
        segments = extract_js_ts(text, source=source_name)
    elif format_hint == "python":
        segments = extract_python_ui_messages(text, source=source_name)
    else:
        segments = extract_plain_text(text, source=source_name)

    return _audit_segments(
        segments,
        profile=profile_spec,
        glossary=active_glossary,
        files_audited=[source_name],
        min_score=min_score,
    )


def _is_exempt_path(path: Path, root: Path, exempt_globs: list[str]) -> bool:
    rel = path.relative_to(root).as_posix() if path != root else path.name
    full_posix = path.as_posix()
    for pat in exempt_globs:
        clean_pat = pat.replace("\\", "/")
        if fnmatch.fnmatch(rel, clean_pat) or fnmatch.fnmatch(full_posix, clean_pat):
            return True
        if clean_pat.startswith("**/") and fnmatch.fnmatch(rel, clean_pat[3:]):
            return True
    return False


def audit_path(
    target: Path | str,
    *,
    profile: str | None = None,
    glossary: SeeGlossary | None = None,
    glossary_path: Path | str | None = None,
    preset: str | None = None,
    min_score: int = 80,
) -> SeeAuditReport:
    """Audit a file or directory recursively using Savage Explained English (SEE)."""
    target_path = Path(target).resolve()
    if not target_path.exists():
        raise FileNotFoundError(f"Path not found: {target_path}")

    active_glossary = glossary or load_glossary(
        glossary_path=glossary_path,
        search_from=target_path,
        preset=preset,
    )
    profile_key = (profile or active_glossary.default_profile).strip().lower()
    if profile_key not in SEE_PROFILES:
        raise ValueError(f"Unknown SEE profile {profile_key!r}. Choose from: {', '.join(SEE_PROFILES)}")
    profile_spec = SEE_PROFILES[profile_key]

    files: list[Path] = []
    if target_path.is_file():
        files = [target_path]
    else:
        for p in sorted(target_path.rglob("*")):
            if not p.is_file():
                continue
            if p.suffix.lower() not in _SUPPORTED_EXTENSIONS:
                continue
            if _is_exempt_path(p, target_path, active_glossary.exempt_globs):
                continue
            files.append(p)

    all_segments: list[CopySegment] = []
    audited_names: list[str] = []
    for f in files:
        all_segments.extend(extract_segments_for_file(f))
        audited_names.append(str(f))

    return _audit_segments(
        all_segments,
        profile=profile_spec,
        glossary=active_glossary,
        files_audited=audited_names,
        min_score=min_score,
    )


def advise_when_to_use(context: str) -> SeeAdvice:
    """Deterministically advise whether and how to apply Savage Explained English (SEE) for a given task or path."""
    cleaned = context.strip()
    low = cleaned.lower()

    best_entry = None
    best_score = 0
    for entry in SEE_APPLICABILITY_MATRIX:
        score = sum(len(kw) for kw in entry.keywords if kw in low)
        if score > best_score:
            best_score = score
            best_entry = entry

    if best_entry is None:
        # Default to web 80/20 guidance if context mentions explaining to users
        best_entry = SEE_APPLICABILITY_MATRIX[0]

    should_apply = best_entry.apply != "no"
    checklist: list[str]
    if best_entry.apply == "no":
        checklist = [
            "Do NOT force SEE onto creative prose, legal statutes, or internal code identifiers.",
            "If this file also renders user-facing errors or CLI help text, audit ONLY those user-facing strings.",
        ]
    elif best_entry.apply == "summary_only":
        checklist = [
            "Keep legally binding clauses accurate and intact.",
            "Add a SEE Plain-English Summary card at the top of the page (80% STE rules + 20% plain context).",
            "Run `see check <file> --profile web` on the summary block and headings.",
        ]
    elif best_entry.apply == "strict_ste":
        checklist = [
            "State what happened in 1 short sentence (<= 20 words).",
            "State the exact next action using an active verb ('Enter', 'Wait', 'Try again').",
            "Remove all internal engineering jargon, stack traces, and jokes.",
            "Run `see check <file> --profile errors --strict`.",
        ]
    else:
        prof = best_entry.profile or "web"
        checklist = [
            f"Target split: {best_entry.target_split} (`--profile {prof}`).",
            "Put buttons, nav, labels, forms, steps, tooltips, and errors in the 80% STE Precision Zone.",
            "Keep plain human context to 1-2 short sentences per section (hero intros, analogies, 'why it helps').",
            "Enforce one term per concept via `see-glossary.json` and remove leaked engineering jargon.",
            f"Verify before commit: `see check <path> --profile {prof} --strict`.",
        ]

    return SeeAdvice(
        context=cleaned,
        should_apply=should_apply,
        decision=best_entry.apply,
        matched_surface=best_entry.surface,
        recommended_profile=best_entry.profile,
        target_split=best_entry.target_split,
        when_to_run=best_entry.when_to_run,
        why=best_entry.why,
        checklist=checklist,
    )
