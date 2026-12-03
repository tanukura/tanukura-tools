"""Safe execution engine for SyncPlans with managed state tracking and read-only protection."""

from __future__ import annotations

import os
from datetime import datetime, UTC

from model_mapper.adapters import get_adapter
from model_mapper.config.models import (
    ActionResult,
    ActionType,
    ManagedEntry,
    ManagedState,
    Manifest,
    PlanAction,
    SyncPlan,
    SyncResult,
)
from model_mapper.config.store import normalize_key, save_state
from model_mapper.core.logging_bus import get_logger
from model_mapper.core.ntfs import (
    create_hardlink,
    create_junction,
    create_symlink,
    get_file_index,
    remove_link_safely,
    set_readonly,
)
from model_mapper.core.restore import UndoOperation, create_restore_point, save_restore_point


def _create_link_for_kind(source: str, target: str, link_kind: str) -> None:
    if link_kind == "hardlink":
        create_hardlink(source, target)
    elif link_kind == "symlink":
        create_symlink(source, target, is_dir=False)
    elif link_kind == "dir_symlink":
        create_symlink(source, target, is_dir=True)
    elif link_kind == "junction":
        create_junction(source, target)
    else:
        raise ValueError(f"Unknown link kind: {link_kind}")


def execute_sync_plan(
    manifest: Manifest,
    state: ManagedState,
    plan: SyncPlan,
    dry_run: bool = False,
    prune: bool = True,
    replace_conflicts: bool = False,
) -> SyncResult:
    log = get_logger("executor")
    log.info(
        "Executing sync plan (%d actions, dry_run=%s, prune=%s, replace_conflicts=%s)",
        len(plan.actions),
        dry_run,
        prune,
        replace_conflicts,
    )
    apps_by_id = {a.id: a for a in manifest.apps}
    results: list[ActionResult] = []
    succeeded = 0
    failed = 0
    skipped = 0

    # Create an automatic Restore Point before applying any mutating actions!
    mutating_actions = [
        a
        for a in plan.actions
        if a.action
        not in (ActionType.SKIP_UP_TO_DATE, ActionType.MISSING_SOURCE, ActionType.ERROR)
        and not (a.action == ActionType.CONFLICT and not replace_conflicts)
        and not (a.action == ActionType.PRUNE_STALE and not prune)
    ]
    rp = None
    if not dry_run and mutating_actions:
        cfg_targets = [
            (a.target, a.app_id)
            for a in mutating_actions
            if a.action == ActionType.UPDATE_CONFIG
        ]
        env_targets = [
            a.env_name
            for a in mutating_actions
            if a.action == ActionType.SET_ENV_VAR and a.env_name
        ]
        rp = create_restore_point(
            vault_root=manifest.vault.root,
            trigger="sync",
            label=f"Before Sync ({len(mutating_actions)} change{'s' if len(mutating_actions) != 1 else ''})",
            manifest=manifest,
            config_paths=cfg_targets,
            env_vars=env_targets or ["HF_HOME", "OLLAMA_MODELS"],
        )

    for act in plan.actions:
        if act.action == ActionType.SKIP_UP_TO_DATE:
            # Ensure state tracks up-to-date managed links too
            if not dry_run and act.link_kind not in ("", "config", "env"):
                key = normalize_key(act.target)
                if key not in state.entries:
                    state.entries[key] = ManagedEntry(
                        target=act.target,
                        source=act.source,
                        link_kind=act.link_kind,
                        owner_id=act.owner_id,
                        app_id=act.app_id,
                        file_index=get_file_index(act.source),
                    )
            skipped += 1
            results.append(
                ActionResult(
                    action_id=act.id,
                    action=act.action,
                    target=act.target,
                    success=True,
                    message=act.reason,
                )
            )
            continue

        if act.action in (ActionType.MISSING_SOURCE, ActionType.ERROR):
            failed += 1
            results.append(
                ActionResult(
                    action_id=act.id,
                    action=act.action,
                    target=act.target,
                    success=False,
                    message=act.reason,
                )
            )
            continue

        if act.action == ActionType.CONFLICT and not replace_conflicts:
            skipped += 1
            results.append(
                ActionResult(
                    action_id=act.id,
                    action=act.action,
                    target=act.target,
                    success=False,
                    message=f"Skipped conflict: {act.reason}",
                )
            )
            continue

        if act.action == ActionType.PRUNE_STALE and not prune:
            skipped += 1
            results.append(
                ActionResult(
                    action_id=act.id,
                    action=act.action,
                    target=act.target,
                    success=True,
                    message="Skipped prune (prune disabled)",
                )
            )
            continue

        if dry_run:
            succeeded += 1
            results.append(
                ActionResult(
                    action_id=act.id,
                    action=act.action,
                    target=act.target,
                    success=True,
                    message=f"[dry-run] {act.reason}",
                )
            )
            continue

        try:
            msg = _execute_action(act, manifest, state, apps_by_id, replace_conflicts)
            log.debug("[%s] %s", act.action.value, msg)
            if rp is not None:
                if act.action in (
                    ActionType.CREATE_HARDLINK,
                    ActionType.CREATE_SYMLINK,
                    ActionType.CREATE_DIR_SYMLINK,
                    ActionType.CREATE_JUNCTION,
                ):
                    rp.undo_ops.append(
                        UndoOperation(
                            op="remove_link",
                            target=act.target,
                            source=act.source,
                            link_kind=act.link_kind,
                            note=f"Undo created {act.link_kind}",
                        )
                    )
                elif act.action == ActionType.PRUNE_STALE:
                    rp.undo_ops.append(
                        UndoOperation(
                            op="recreate_link",
                            target=act.target,
                            source=act.source,
                            link_kind=act.link_kind,
                            note=f"Restore pruned {act.link_kind}",
                        )
                    )
            succeeded += 1
            results.append(
                ActionResult(
                    action_id=act.id,
                    action=act.action,
                    target=act.target,
                    success=True,
                    message=msg,
                )
            )
        except Exception as exc:
            log.error("[%s] FAILED for %s: %s", act.action.value, act.target, exc)
            failed += 1
            results.append(
                ActionResult(
                    action_id=act.id,
                    action=act.action,
                    target=act.target,
                    success=False,
                    message=str(exc),
                )
            )

    if not dry_run:
        state.last_sync_at = datetime.now(UTC).isoformat()
        save_state(manifest.vault.root, state)
        if rp is not None:
            save_restore_point(rp)

    return SyncResult(
        dry_run=dry_run,
        restore_point_id=rp.id if rp is not None else None,
        results=results,
        succeeded=succeeded,
        failed=failed,
        skipped=skipped,
    )


def _execute_action(
    act: PlanAction,
    manifest: Manifest,
    state: ManagedState,
    apps_by_id: dict,
    replace_conflicts: bool,
) -> str:
    key = normalize_key(act.target)

    if act.action == ActionType.PRUNE_STALE:
        entry = state.entries.get(key)
        preserve_src = entry.source if entry else act.source
        remove_link_safely(act.target, preserve_source_readonly=preserve_src)
        state.entries.pop(key, None)
        return f"Pruned stale link {act.target}"

    if act.action in (ActionType.UPDATE_CONFIG, ActionType.SET_ENV_VAR):
        app = apps_by_id.get(act.app_id)
        if not app:
            raise ValueError(f"App not found for adapter action: {act.app_id}")
        adapter = get_adapter(app.adapter)
        msg = adapter.execute_adapter_action(act, app, manifest)
        state.entries[key] = ManagedEntry(
            target=act.target,
            source=act.source,
            link_kind=act.link_kind or "config",
            owner_id=act.owner_id,
            app_id=act.app_id,
        )
        return msg

    if act.action == ActionType.REPAIR_LINK:
        remove_link_safely(act.target, preserve_source_readonly=act.source)

    elif act.action == ActionType.CONFLICT and replace_conflicts:
        if os.path.isdir(act.target) and not os.path.islink(act.target):
            # Refuse to delete a non-empty real directory automatically even with replace_conflicts
            if any(os.scandir(act.target)):
                raise RuntimeError(
                    f"Refusing to overwrite non-empty directory '{act.target}'. "
                    "Use Ingest/Adopt to move its contents into the vault first."
                )
            os.rmdir(act.target)
        else:
            remove_link_safely(act.target)

    # Ensure master vault file is read-only if vault protection is on
    if manifest.vault.protect_readonly and os.path.isfile(act.source):
        set_readonly(act.source, True)

    _create_link_for_kind(act.source, act.target, act.link_kind)

    state.entries[key] = ManagedEntry(
        target=act.target,
        source=act.source,
        link_kind=act.link_kind,
        owner_id=act.owner_id,
        app_id=act.app_id,
        file_index=get_file_index(act.source),
    )
    return f"Linked ({act.link_kind}): {act.target}"
