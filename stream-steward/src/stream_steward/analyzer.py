"""Agnostic 3-stage upstream drift analyzer & isolated git worktree wrapper sync pipeline.

Stage 1 (Zero-Token): Deterministic git fetch, SHA compare, and public_surface_globs diff filter.
Stage 2 (Low-Token): Semantic triage against WRAPPER_MANIFEST.md (OpenAI-compat LLM or deterministic fallback).
Stage 3 (Agentic): Isolated git worktree provisioning, configurable agent CLI execution, test verification,
                   .upstream-sync.json state update, optional Draft PR, and clean worktree teardown.
"""

from __future__ import annotations

import fnmatch
import json
import os
import re
import subprocess
import uuid
from pathlib import Path
from typing import Any

import httpx

from stream_steward.logging_bus import get_logger
from stream_steward.models import (
    DriftReport,
    StewardSettings,
    SyncPipelineRun,
    SyncStatus,
    TrackedStream,
    TriageClass,
    utc_now_iso,
)

log = get_logger("analyzer")

DEFAULT_WRAPPER_MANIFEST = """# Wrapper Manifest & Parity Contract

## 1. Purpose
Define the exact boundary between the upstream repository and this wrapper so automated drift triage
and sync pipelines stay deterministic, safe, and aligned with wrapper conventions.

## 2. Wrapped Surfaces (Maintain Strict Parity)
- [ ] Public CLI flags and subcommands
- [ ] Public configuration schemas and environment variables
- [ ] Core exported API / client methods

## 3. Intentionally Excluded Surfaces (Do NOT Port)
- Upstream-specific telemetry or analytics modules
- Deprecated legacy endpoints
- Upstream deployment scripts unrelated to this wrapper

## 4. Translation & Verification Conventions
- **Naming:** Preserve wrapper naming conventions across configs and CLI flags.
- **Error Handling:** Wrap upstream failures with clear contextual error types.
- **Parity Testing:** Every newly wrapped or modified surface MUST include a regression test.
"""


def _git(repo_dir: Path, args: list[str], timeout: float = 25.0) -> tuple[int, str, str]:
    try:
        res = subprocess.run(
            ["git", "-C", str(repo_dir), *args],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            check=False,
        )
        return res.returncode, res.stdout.strip(), res.stderr.strip()
    except Exception as exc:
        return 1, "", str(exc)


def _match_surface_globs(files: list[str], globs: list[str]) -> list[str]:
    hits: list[str] = []
    for f in files:
        norm = f.replace("\\", "/")
        base = norm.rsplit("/", 1)[-1]
        for pat in globs:
            p = pat.strip().replace("\\", "/")
            if not p:
                continue
            if fnmatch.fnmatch(norm, p):
                hits.append(norm)
                break
            if p.startswith("**/") and fnmatch.fnmatch(norm, p[3:]):
                hits.append(norm)
                break
            if p.startswith("**/") and fnmatch.fnmatch(base, p[3:]):
                hits.append(norm)
                break
            if p.endswith("/**") and norm.startswith(p[:-2]):
                hits.append(norm)
                break
    return sorted(set(hits))


def scaffold_wrapper_contracts(stream: TrackedStream, force: bool = False) -> dict[str, Any]:
    """Create starter .upstream-sync.json and WRAPPER_MANIFEST.md inside the wrapper repository."""
    if not stream.wrapper_local_path.strip():
        raise ValueError("wrapper_local_path is required to scaffold wrapper contract files.")
    wrapper_dir = Path(stream.wrapper_local_path)
    wrapper_dir.mkdir(parents=True, exist_ok=True)

    # Resolve current upstream HEAD if pinned_sha is unset
    initial_sha = stream.pinned_sha
    if not initial_sha and (Path(stream.upstream_local_path) / ".git").exists():
        rc, out, _ = _git(Path(stream.upstream_local_path), ["rev-parse", "HEAD"])
        if rc == 0 and out:
            initial_sha = out

    sync_path = wrapper_dir / stream.sync_state_rel_path
    manifest_path = wrapper_dir / stream.manifest_rel_path
    created: list[str] = []

    if force or not sync_path.exists():
        payload = {
            "upstream_remote": stream.upstream_remote,
            "upstream_branch": stream.upstream_branch,
            "last_synced_sha": initial_sha,
            "last_checked_utc": utc_now_iso(),
            "public_surface_globs": stream.public_surface_globs,
        }
        sync_path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
        created.append(str(sync_path))

    if force or not manifest_path.exists():
        manifest_path.write_text(DEFAULT_WRAPPER_MANIFEST, encoding="utf-8")
        created.append(str(manifest_path))

    return {
        "created": created,
        "sync_state_path": str(sync_path),
        "manifest_path": str(manifest_path),
        "initial_sha": initial_sha,
    }


def load_wrapper_manifest(stream: TrackedStream) -> str:
    if not stream.wrapper_local_path.strip():
        return ""
    p = Path(stream.wrapper_local_path) / stream.manifest_rel_path
    if p.is_file():
        try:
            return p.read_text(encoding="utf-8", errors="replace")[:16000]
        except OSError:
            return ""
    return ""


def load_sync_state(stream: TrackedStream) -> dict[str, Any]:
    if not stream.wrapper_local_path.strip():
        return {}
    p = Path(stream.wrapper_local_path) / stream.sync_state_rel_path
    if p.is_file():
        try:
            data = json.loads(p.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else {}
        except Exception:
            return {}
    return {}


def build_triage_prompt(manifest_content: str, commit_subjects: list[str], filtered_diff: str) -> str:
    return (
        "You are an upstream dependency analyst. Compare the upstream git diff against WRAPPER_MANIFEST.md.\n\n"
        "Respond ONLY with valid JSON matching this schema:\n"
        "{\n"
        '  "classification": "NO_OP" | "BREAKING" | "NEW_FEATURE",\n'
        '  "summary": "1-2 sentence explanation of impact on the wrapper",\n'
        '  "affected_surfaces": ["list", "of", "affected", "modules_or_flags"]\n'
        "}\n\n"
        "Rules:\n"
        "- Classify as NO_OP if changes only touch excluded surfaces, internal refactors, comments, or tests.\n"
        "- Classify as BREAKING if existing wrapped signatures, flags, defaults, or return types changed.\n"
        "- Classify as NEW_FEATURE if upstream added capabilities belonging to Wrapped Surfaces in WRAPPER_MANIFEST.md.\n\n"
        f"WRAPPER_MANIFEST.md:\n{manifest_content or '(not provided)'}\n\n"
        f"COMMIT LOG:\n{chr(10).join(commit_subjects) or '(none)'}\n\n"
        f"FILTERED DIFF:\n{filtered_diff[:16000]}\n"
    )


def build_implementation_prompt(
    base_sha: str,
    head_sha: str,
    classification: TriageClass,
    summary: str,
    filtered_diff: str,
) -> str:
    return (
        f"Upstream moved from {base_sha} to {head_sha}.\n"
        f"Triage classified this update as: {classification.value} ({summary}).\n\n"
        "Your task inside this isolated worktree:\n"
        "1. Read WRAPPER_MANIFEST.md and strictly adhere to its naming, error-handling, and exclusion rules.\n"
        "2. Inspect the upstream diff below and implement the required wrapper updates or new bindings.\n"
        "3. Add or update parity unit tests covering every new or changed surface.\n"
        "4. Run the full test suite and ensure all tests pass before finishing.\n"
        "5. Do NOT modify unrelated wrapper features.\n\n"
        f"UPSTREAM DIFF:\n{filtered_diff[:24000]}\n"
    )


def _run_llm_triage(
    settings: StewardSettings,
    prompt: str,
) -> tuple[TriageClass, str, list[str]] | None:
    """Stage 2 (Optional): Call any OpenAI-compatible /v1/chat/completions endpoint for semantic triage."""
    if not settings.triage_base_url.strip() or not settings.triage_model.strip():
        return None
    headers = {"Content-Type": "application/json"}
    if settings.triage_api_key_env:
        tok = os.environ.get(settings.triage_api_key_env, "").strip()
        if tok:
            headers["Authorization"] = f"Bearer {tok}"

    url = settings.triage_base_url.rstrip("/") + "/chat/completions"
    body = {
        "model": settings.triage_model,
        "temperature": 0.0,
        "messages": [
            {"role": "system", "content": "Return strict JSON only with classification, summary, and affected_surfaces."},
            {"role": "user", "content": prompt},
        ],
    }
    try:
        with httpx.Client(timeout=45.0) as client:
            resp = client.post(url, headers=headers, json=body)
            resp.raise_for_status()
            content = str(resp.json()["choices"][0]["message"]["content"]).strip()
        m = re.search(r"\{.*\}", content, re.DOTALL)
        if not m:
            return None
        parsed = json.loads(m.group(0))
        raw_cls = str(parsed.get("classification") or "").upper()
        if raw_cls not in ("NO_OP", "BREAKING", "NEW_FEATURE"):
            return None
        summary = str(parsed.get("summary") or "").strip()
        surfaces = [str(x) for x in parsed.get("affected_surfaces") or [] if x]
        return TriageClass(raw_cls), summary, surfaces
    except Exception as exc:
        log.warning("LLM triage unavailable (%s) — falling back to deterministic triage", exc)
        return None


def _deterministic_triage(
    commit_subjects: list[str],
    surface_hits: list[str],
    filtered_diff: str,
) -> tuple[TriageClass, str, list[str]]:
    """Zero-token deterministic fallback classification based on commits & diff signatures."""
    if not surface_hits:
        return (
            TriageClass.NO_OP,
            "No public-surface files changed (internal/untracked churn only — zero-token early exit).",
            [],
        )
    low_log = "\n".join(commit_subjects).lower()
    removed_sigs = re.findall(r"^-\s*(?:def |class |export |pub fn |func )", filtered_diff, re.MULTILINE)
    if "breaking" in low_log or "!:" in low_log or removed_sigs:
        return (
            TriageClass.BREAKING,
            f"Breaking/signature changes detected across {len(surface_hits)} public surface file(s).",
            surface_hits[:10],
        )
    return (
        TriageClass.NEW_FEATURE,
        f"Public surface additions/updates across {len(surface_hits)} file(s) requiring wrapper parity review.",
        surface_hits[:10],
    )


def analyze_stream_drift(
    stream: TrackedStream,
    settings: StewardSettings | None = None,
    fetch: bool = False,
) -> tuple[TrackedStream, DriftReport]:
    """Run Stage 1 (Zero-Token Fetch & Diff Filter) + Stage 2 (Semantic Triage)."""
    cfg = settings or StewardSettings()
    repo_dir = Path(stream.upstream_local_path)
    if not (repo_dir / ".git").exists():
        msg = f"Upstream git repository not found at {repo_dir}"
        log.warning(msg)
        stream.classification = TriageClass.ERROR
        stream.last_checked_at = utc_now_iso()
        return stream, DriftReport(
            id=f"drift_{uuid.uuid4().hex[:12]}",
            stream_id=stream.id,
            stream_name=stream.name,
            base_sha=stream.pinned_sha,
            head_sha="",
            classification=TriageClass.ERROR,
            summary=msg,
        )

    # Sync pinned_sha & public_surface_globs from wrapper .upstream-sync.json if present
    sync_state = load_sync_state(stream)
    if not stream.pinned_sha and sync_state.get("last_synced_sha"):
        stream.pinned_sha = str(sync_state["last_synced_sha"])
    if isinstance(sync_state.get("public_surface_globs"), list) and sync_state["public_surface_globs"]:
        stream.public_surface_globs = [str(g) for g in sync_state["public_surface_globs"] if g]

    if fetch:
        _git(repo_dir, ["fetch", stream.upstream_remote, stream.upstream_branch, "--quiet"], timeout=30.0)

    rc_head, head_sha, err_head = _git(repo_dir, ["rev-parse", "HEAD"])
    if rc_head != 0 or not head_sha:
        msg = err_head or "Could not resolve HEAD"
        stream.classification = TriageClass.ERROR
        stream.last_checked_at = utc_now_iso()
        return stream, DriftReport(
            id=f"drift_{uuid.uuid4().hex[:12]}",
            stream_id=stream.id,
            stream_name=stream.name,
            base_sha=stream.pinned_sha,
            head_sha="",
            classification=TriageClass.ERROR,
            summary=msg,
        )

    rc_rem, rem_sha, _ = _git(repo_dir, ["rev-parse", f"{stream.upstream_remote}/{stream.upstream_branch}"])
    target_sha = rem_sha if (rc_rem == 0 and rem_sha) else head_sha
    base_sha = stream.pinned_sha or head_sha

    if base_sha == target_sha:
        stream.pinned_sha = base_sha
        stream.latest_upstream_sha = target_sha
        stream.commits_behind = 0
        stream.classification = TriageClass.UP_TO_DATE
        stream.last_checked_at = utc_now_iso()
        return stream, DriftReport(
            id=f"drift_{uuid.uuid4().hex[:12]}",
            stream_id=stream.id,
            stream_name=stream.name,
            base_sha=base_sha,
            head_sha=target_sha,
            commits_behind=0,
            classification=TriageClass.UP_TO_DATE,
            triage_mode="deterministic",
            summary=f"Up to date at {target_sha[:7]} (zero-token early exit)",
        )

    # Stage 1: Commit log + changed files + public-surface filtered diff
    _, log_out, _ = _git(repo_dir, ["log", "--oneline", f"{base_sha}..{target_sha}"])
    subjects = [line.strip() for line in log_out.splitlines() if line.strip()]
    _, diff_names, _ = _git(repo_dir, ["diff", "--name-only", f"{base_sha}..{target_sha}"])
    changed = [line.strip() for line in diff_names.splitlines() if line.strip()]
    surface_hits = _match_surface_globs(changed, stream.public_surface_globs)

    filtered_diff = ""
    if surface_hits:
        _, filtered_diff, _ = _git(repo_dir, ["diff", f"{base_sha}..{target_sha}", "--", *surface_hits])

    manifest_text = load_wrapper_manifest(stream)
    triage_prompt = build_triage_prompt(manifest_text, subjects, filtered_diff) if surface_hits else ""

    # Stage 2: Zero-token early exit if no public surface changed; else Semantic Triage (LLM or deterministic)
    triage_mode = "deterministic"
    if not surface_hits:
        classification, summary, affected = _deterministic_triage(subjects, [], "")
    else:
        llm_res = _run_llm_triage(cfg, triage_prompt)
        if llm_res is not None:
            classification, summary, affected = llm_res
            triage_mode = "llm"
        else:
            classification, summary, affected = _deterministic_triage(subjects, surface_hits, filtered_diff)

    impl_prompt = (
        build_implementation_prompt(base_sha, target_sha, classification, summary, filtered_diff)
        if classification in (TriageClass.BREAKING, TriageClass.NEW_FEATURE)
        else ""
    )

    stream.pinned_sha = base_sha
    stream.latest_upstream_sha = target_sha
    stream.commits_behind = len(subjects)
    stream.classification = classification
    stream.last_checked_at = utc_now_iso()

    report = DriftReport(
        id=f"drift_{uuid.uuid4().hex[:12]}",
        stream_id=stream.id,
        stream_name=stream.name,
        base_sha=base_sha,
        head_sha=target_sha,
        commits_behind=len(subjects),
        commit_subjects=subjects[:50],
        changed_files=changed[:200],
        surface_hits=surface_hits,
        filtered_diff=filtered_diff[:24000],
        classification=classification,
        triage_mode=triage_mode,
        affected_surfaces=affected,
        summary=summary,
        triage_prompt=triage_prompt,
        implementation_prompt=impl_prompt,
    )
    log.info("Stage 1+2 [%s] %s -> %s (%s)", triage_mode, stream.id, classification.value, summary)
    return stream, report


def run_sync_pipeline(
    stream: TrackedStream,
    report: DriftReport | None,
    settings: StewardSettings | None = None,
    dry_run: bool = True,
) -> SyncPipelineRun:
    """Stage 3: Plan (dry_run=True) or execute an isolated git worktree sync + test verification."""
    cfg = settings or StewardSettings()
    from_sha = report.base_sha if report else (stream.pinned_sha or "HEAD")
    to_sha = report.head_sha if report else (stream.latest_upstream_sha or from_sha)
    short_sha = (to_sha or "head")[:7]
    branch_name = f"sync/upstream-{short_sha}"
    classification = report.classification if report else stream.classification

    wrapper_dir = Path(stream.wrapper_local_path) if stream.wrapper_local_path else None
    worktree_path = (wrapper_dir.parent / ".worktrees" / f"sync-upstream-{short_sha}") if wrapper_dir else Path(f".worktrees/sync-upstream-{short_sha}")
    agent_cmd = (stream.agent_cmd or cfg.default_agent_cmd).strip()
    test_cmd = stream.test_cmd.strip()

    steps = [
        f"1. [Stage 1] Verified drift {from_sha[:7]} -> {short_sha} ({classification.value})",
        f"2. [Stage 3] Provision isolated git worktree: git worktree add -b {branch_name} {worktree_path} HEAD",
        f"3. [Stage 3] Invoke agent CLI in worktree: {agent_cmd or '(manual / no agent_cmd configured)'}",
        f"4. [Stage 3] Run verification suite: {test_cmd or '(no test_cmd configured)'}",
        f"5. [Stage 3] Update {stream.sync_state_rel_path} -> {short_sha}, commit on {branch_name}, clean up worktree",
    ]
    if cfg.open_draft_pr:
        steps.append(f"6. [Stage 3] Open Draft PR via gh pr create --draft --head {branch_name}")

    if dry_run or not wrapper_dir or not (wrapper_dir / ".git").exists():
        note = "" if dry_run else "\n[note] wrapper_local_path is not a git repo; returned dry-run plan."
        return SyncPipelineRun(
            id=f"sync_{uuid.uuid4().hex[:12]}",
            stream_id=stream.id,
            stream_name=stream.name,
            from_sha=from_sha,
            to_sha=to_sha,
            classification=classification,
            branch_name=branch_name,
            worktree_path=str(worktree_path),
            status=SyncStatus.DRY_RUN,
            steps=steps,
            logs="\n".join(steps) + note,
        )

    # Real isolated git worktree execution
    log_lines: list[str] = []
    worktree_path.parent.mkdir(parents=True, exist_ok=True)
    # Remove leftover worktree dir if re-running same sha
    _git(wrapper_dir, ["worktree", "remove", "--force", str(worktree_path)])
    _git(wrapper_dir, ["branch", "-D", branch_name])

    rc_wt, out_wt, err_wt = _git(wrapper_dir, ["worktree", "add", "-b", branch_name, str(worktree_path), "HEAD"])
    if rc_wt != 0:
        return SyncPipelineRun(
            id=f"sync_{uuid.uuid4().hex[:12]}",
            stream_id=stream.id,
            stream_name=stream.name,
            from_sha=from_sha,
            to_sha=to_sha,
            classification=classification,
            branch_name=branch_name,
            worktree_path=str(worktree_path),
            status=SyncStatus.FAILED,
            steps=steps,
            logs=f"Failed to create git worktree: {err_wt or out_wt}",
        )
    log_lines.append(f"[worktree] Created {worktree_path} on branch {branch_name}")

    tests_passed: bool | None = None
    status = SyncStatus.VERIFIED
    try:
        prompt_file = worktree_path / ".stream-steward-prompt.md"
        if report and report.implementation_prompt:
            prompt_file.write_text(report.implementation_prompt, encoding="utf-8")

        if agent_cmd:
            cmd_rendered = agent_cmd.replace("{prompt_file}", str(prompt_file)).replace("{worktree}", str(worktree_path))
            log_lines.append(f"[agent] Running: {cmd_rendered}")
            ag = subprocess.run(cmd_rendered, cwd=str(worktree_path), shell=True, capture_output=True, text=True, timeout=600)
            log_lines.append(ag.stdout[-4000:] if ag.stdout else "")
            if ag.returncode != 0:
                status = SyncStatus.FAILED
                log_lines.append(f"[agent] Exited with code {ag.returncode}: {ag.stderr[-2000:]}")

        if prompt_file.exists():
            prompt_file.unlink(missing_ok=True)

        if status != SyncStatus.FAILED and test_cmd:
            log_lines.append(f"[test] Running: {test_cmd}")
            tst = subprocess.run(test_cmd, cwd=str(worktree_path), shell=True, capture_output=True, text=True, timeout=300)
            tests_passed = tst.returncode == 0
            log_lines.append((tst.stdout or "")[-4000:])
            if not tests_passed:
                status = SyncStatus.FAILED
                log_lines.append(f"[test] Failed (exit {tst.returncode}): {(tst.stderr or '')[-2000:]}")
            else:
                log_lines.append("[test] Passed cleanly.")

        if status != SyncStatus.FAILED:
            sync_file = worktree_path / stream.sync_state_rel_path
            cur_state = load_sync_state(stream)
            cur_state.update(
                {
                    "upstream_remote": stream.upstream_remote,
                    "upstream_branch": stream.upstream_branch,
                    "last_synced_sha": to_sha,
                    "last_checked_utc": utc_now_iso(),
                    "public_surface_globs": stream.public_surface_globs,
                }
            )
            sync_file.write_text(json.dumps(cur_state, indent=2) + "\n", encoding="utf-8")
            _git(worktree_path, ["add", "-A"])
            rc_c, out_c, err_c = _git(
                worktree_path,
                ["commit", "-m", f"chore(sync): upstream {short_sha} ({classification.value})"],
            )
            if rc_c == 0:
                log_lines.append(f"[git] Committed changes on {branch_name}")
            else:
                log_lines.append(f"[git] Commit note: {err_c or out_c}")
    finally:
        # Clean up temporary worktree folder while keeping the branch intact for review
        _git(wrapper_dir, ["worktree", "remove", "--force", str(worktree_path)])
        log_lines.append(f"[worktree] Cleaned up {worktree_path} (branch {branch_name} preserved)")

    return SyncPipelineRun(
        id=f"sync_{uuid.uuid4().hex[:12]}",
        stream_id=stream.id,
        stream_name=stream.name,
        from_sha=from_sha,
        to_sha=to_sha,
        classification=classification,
        branch_name=branch_name,
        worktree_path=str(worktree_path),
        status=status,
        tests_passed=tests_passed,
        steps=steps,
        logs="\n".join(line for line in log_lines if line),
    )
