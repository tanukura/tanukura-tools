"""Declarative diff planner: resolves rules, explicit mappings, adapters, and prune targets."""

from __future__ import annotations

import fnmatch
import os
from pathlib import Path

from model_mapper.adapters import get_adapter
from model_mapper.config.models import (
    ActionType,
    AppProfile,
    ExplicitMapping,
    LinkStrategy,
    ManagedState,
    Manifest,
    MappingRule,
    PlanAction,
    RuleMode,
    SyncPlan,
)
from model_mapper.config.store import MANIFEST_FILENAME, STATE_FILENAME, normalize_key
from model_mapper.core.ntfs import inspect_path, is_same_drive, normalize_win_path


def _choose_file_action(
    source: Path,
    target: Path,
    strategy: LinkStrategy,
) -> tuple[ActionType, str]:
    if strategy == LinkStrategy.HARDLINK:
        if not is_same_drive(source, target):
            return ActionType.ERROR, "hardlink"
        return ActionType.CREATE_HARDLINK, "hardlink"
    if strategy == LinkStrategy.SYMLINK:
        return ActionType.CREATE_SYMLINK, "symlink"
    # AUTO (or JUNCTION fallback for file)
    if is_same_drive(source, target):
        return ActionType.CREATE_HARDLINK, "hardlink"
    return ActionType.CREATE_SYMLINK, "symlink"


def _choose_dir_action(strategy: LinkStrategy) -> tuple[ActionType, str]:
    if strategy == LinkStrategy.SYMLINK:
        return ActionType.CREATE_DIR_SYMLINK, "dir_symlink"
    # AUTO & JUNCTION both prefer NTFS Directory Junction (works cross-drive with no admin!)
    return ActionType.CREATE_JUNCTION, "junction"


def _effective_strategy(
    item_strategy: LinkStrategy,
    app: AppProfile | None,
    manifest: Manifest,
) -> LinkStrategy:
    if item_strategy != LinkStrategy.AUTO:
        return item_strategy
    if app and app.strategy_override and app.strategy_override != LinkStrategy.AUTO:
        return app.strategy_override
    return manifest.vault.default_link_strategy


def _matches_globs(rel_posix: str, filename: str, include_glob: str, exclude_globs: list[str]) -> bool:
    pat = (include_glob or "**/*").replace("\\", "/")
    matched = (
        fnmatch.fnmatch(rel_posix.lower(), pat.lower())
        or fnmatch.fnmatch(filename.lower(), pat.lower())
        or (pat.startswith("**/") and fnmatch.fnmatch(rel_posix.lower(), pat[3:].lower()))
    )
    if not matched:
        return False
    for ex in exclude_globs:
        ex_norm = ex.replace("\\", "/").lower()
        if fnmatch.fnmatch(rel_posix.lower(), ex_norm) or fnmatch.fnmatch(filename.lower(), ex_norm):
            return False
    return True


def _resolve_rule_source_root(rule: MappingRule, manifest: Manifest) -> Path:
    vault_root = Path(manifest.vault.root).resolve()
    base = vault_root
    if rule.source_category and rule.source_category in manifest.vault.categories:
        base = base / manifest.vault.categories[rule.source_category]
    if rule.source_subpath:
        base = base / rule.source_subpath
    return base


def _resolve_explicit_paths(
    mapping: ExplicitMapping,
    app: AppProfile | None,
    manifest: Manifest,
) -> tuple[Path, Path]:
    vault_root = Path(manifest.vault.root).resolve()
    src = Path(mapping.source)
    if not src.is_absolute():
        src = vault_root / src
    dst = Path(mapping.target)
    if not dst.is_absolute() and app is not None:
        dst = Path(app.root_path) / dst
    return src, dst


def _plan_single_link(
    source: Path,
    target: Path,
    is_dir: bool,
    strategy: LinkStrategy,
    app_id: str | None,
    owner_id: str,
    state: ManagedState,
) -> PlanAction:
    src_norm = normalize_win_path(source)
    dst_norm = normalize_win_path(target)

    if not source.exists():
        return PlanAction(
            action=ActionType.MISSING_SOURCE,
            source=src_norm,
            target=dst_norm,
            app_id=app_id,
            owner_id=owner_id,
            reason=f"Source does not exist: {src_norm}",
        )

    size_bytes = source.stat().st_size if source.is_file() else 0

    if is_dir:
        create_action, desired_kind = _choose_dir_action(strategy)
    else:
        create_action, desired_kind = _choose_file_action(source, target, strategy)
        if create_action == ActionType.ERROR:
            return PlanAction(
                action=ActionType.ERROR,
                source=src_norm,
                target=dst_norm,
                app_id=app_id,
                owner_id=owner_id,
                link_kind=desired_kind,
                size_bytes=size_bytes,
                reason="HardLink requires source and target on the same NTFS drive; use Auto or Symlink for cross-drive.",
            )

    insp = inspect_path(dst_norm, expected_source=src_norm)
    managed_key = normalize_key(dst_norm)
    is_managed = managed_key in state.entries

    if not insp.exists:
        return PlanAction(
            action=create_action,
            source=src_norm,
            target=dst_norm,
            app_id=app_id,
            owner_id=owner_id,
            link_kind=desired_kind,
            size_bytes=size_bytes,
            reason=f"Create {desired_kind} -> {src_norm}",
        )

    if insp.is_broken_link:
        return PlanAction(
            action=ActionType.REPAIR_LINK,
            source=src_norm,
            target=dst_norm,
            app_id=app_id,
            owner_id=owner_id,
            link_kind=desired_kind,
            size_bytes=size_bytes,
            reason=f"Repair broken link at {dst_norm}",
        )

    if insp.matches_source and insp.kind in ("hardlink", "symlink", "dir_symlink", "junction"):
        return PlanAction(
            action=ActionType.SKIP_UP_TO_DATE,
            source=src_norm,
            target=dst_norm,
            app_id=app_id,
            owner_id=owner_id,
            link_kind=insp.kind,
            size_bytes=size_bytes,
            reason=f"Already linked ({insp.kind})",
        )

    if is_managed and insp.kind in ("hardlink", "symlink", "dir_symlink", "junction"):
        return PlanAction(
            action=ActionType.REPAIR_LINK,
            source=src_norm,
            target=dst_norm,
            app_id=app_id,
            owner_id=owner_id,
            link_kind=desired_kind,
            size_bytes=size_bytes,
            reason=f"Managed link points elsewhere ({insp.link_target or 'different file'}); re-link to {src_norm}",
        )

    # Unmanaged real file or directory already exists at destination!
    return PlanAction(
        action=ActionType.CONFLICT,
        source=src_norm,
        target=dst_norm,
        app_id=app_id,
        owner_id=owner_id,
        link_kind=desired_kind,
        size_bytes=size_bytes,
        reason=f"Unmanaged {insp.kind} already exists at target (adopt into vault or enable conflict replacement)",
    )


def build_sync_plan(
    manifest: Manifest,
    state: ManagedState,
    app_id_filter: str | None = None,
    include_prune: bool = True,
) -> SyncPlan:
    apps_by_id = {a.id: a for a in manifest.apps}
    actions: list[PlanAction] = []
    desired_keys: set[str] = set()

    # 1. Adapter-level config & env-var actions (e.g. ComfyUI extra_model_paths.yaml, HF_HOME)
    for app in manifest.apps:
        if not app.enabled:
            continue
        if app_id_filter and app.id != app_id_filter:
            continue
        adapter = get_adapter(app.adapter)
        for act in adapter.plan_adapter_actions(app, manifest):
            actions.append(act)
            desired_keys.add(normalize_key(act.target))

    # 2. Declarative folder & glob rules
    for rule in manifest.rules:
        if not rule.enabled:
            continue
        app = apps_by_id.get(rule.app_id)
        if not app or not app.enabled:
            continue
        if app_id_filter and app.id != app_id_filter:
            continue

        adapter = get_adapter(app.adapter)
        src_root = _resolve_rule_source_root(rule, manifest)
        strategy = _effective_strategy(rule.link_mode, app, manifest)

        if rule.mode == RuleMode.FOLDER_JUNCTION:
            dst_dir = Path(app.root_path) / rule.target_subpath if rule.target_subpath else Path(app.root_path)
            if not src_root.exists():
                actions.append(
                    PlanAction(
                        action=ActionType.MISSING_SOURCE,
                        source=normalize_win_path(src_root),
                        target=normalize_win_path(dst_dir),
                        app_id=app.id,
                        owner_id=rule.id,
                        link_kind="junction",
                        reason=f"Source folder does not exist: {src_root}",
                    )
                )
                continue
            act = _plan_single_link(
                source=src_root,
                target=dst_dir,
                is_dir=True,
                strategy=strategy,
                app_id=app.id,
                owner_id=rule.id,
                state=state,
            )
            desired_keys.add(normalize_key(act.target))
            actions.append(act)
            continue

        # RuleMode.FILES: walk source_root and apply glob filters
        if not src_root.is_dir():
            continue
        for dirpath, _, filenames in os.walk(src_root):
            for fname in filenames:
                if fname in (MANIFEST_FILENAME, STATE_FILENAME) or fname.startswith("."):
                    continue
                src_file = Path(dirpath) / fname
                rel_posix = src_file.relative_to(src_root).as_posix()
                if not _matches_globs(rel_posix, fname, rule.glob, rule.exclude_globs):
                    continue
                dst_file = adapter.format_rule_target(app, rule, src_file, src_root)
                act = _plan_single_link(
                    source=src_file,
                    target=dst_file,
                    is_dir=False,
                    strategy=strategy,
                    app_id=app.id,
                    owner_id=rule.id,
                    state=state,
                )
                key = normalize_key(act.target)
                if key not in desired_keys:
                    desired_keys.add(key)
                    actions.append(act)

    # 3. Explicit per-file / per-folder mappings (overrides / custom-node pins)
    for mapping in manifest.mappings:
        if not mapping.enabled:
            continue
        app = apps_by_id.get(mapping.app_id) if mapping.app_id else None
        if mapping.app_id and app and not app.enabled:
            continue
        if app_id_filter and mapping.app_id != app_id_filter:
            continue

        src_path, dst_path = _resolve_explicit_paths(mapping, app, manifest)
        is_dir = src_path.is_dir() if src_path.exists() else False
        strategy = _effective_strategy(mapping.link_mode, app, manifest)
        act = _plan_single_link(
            source=src_path,
            target=dst_path,
            is_dir=is_dir,
            strategy=strategy,
            app_id=mapping.app_id,
            owner_id=mapping.id,
            state=state,
        )
        key = normalize_key(act.target)
        # Explicit mapping takes precedence if it overlaps a rule
        if key in desired_keys:
            actions = [a for a in actions if normalize_key(a.target) != key]
        desired_keys.add(key)
        actions.append(act)

    # 4. Stale managed links to prune (ONLY entries tracked in ManagedState!)
    if include_prune and not app_id_filter:
        for key, entry in state.entries.items():
            if entry.link_kind in ("config", "env"):
                continue
            if key in desired_keys:
                continue
            insp = inspect_path(entry.target, expected_source=entry.source)
            if not insp.exists:
                # Already gone on disk; still emit prune so executor cleans state entry
                actions.append(
                    PlanAction(
                        action=ActionType.PRUNE_STALE,
                        source=entry.source,
                        target=entry.target,
                        app_id=entry.app_id,
                        owner_id=entry.owner_id,
                        link_kind=entry.link_kind,
                        reason="Stale managed state entry (link already removed from disk)",
                    )
                )
            elif insp.is_broken_link or insp.kind in ("hardlink", "symlink", "dir_symlink", "junction"):
                actions.append(
                    PlanAction(
                        action=ActionType.PRUNE_STALE,
                        source=entry.source,
                        target=entry.target,
                        app_id=entry.app_id,
                        owner_id=entry.owner_id,
                        link_kind=entry.link_kind,
                        reason="Remove stale managed link no longer in manifest",
                    )
                )

    summary: dict[str, int] = {}
    for a in actions:
        summary[a.action.value] = summary.get(a.action.value, 0) + 1

    return SyncPlan(
        vault_root=str(Path(manifest.vault.root).resolve()),
        actions=actions,
        summary=summary,
    )
