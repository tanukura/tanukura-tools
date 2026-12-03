"""Hierarchical 4-Level Node-Based One-to-Many Model -> App Mapping Graph engine (Family -> Version -> Variant -> Quant)."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field

from model_mapper.adapters import get_adapter
from model_mapper.config.models import (
    AdapterType,
    AppProfile,
    ExplicitMapping,
    LinkStrategy,
    ManagedState,
    Manifest,
    MappingRule,
    RuleMode,
)
from model_mapper.config.store import normalize_key, save_manifest, save_state
from model_mapper.core.executor import execute_sync_plan
from model_mapper.core.logging_bus import get_logger
from model_mapper.core.ntfs import inspect_path, normalize_win_path, remove_link_safely
from model_mapper.core.planner import build_sync_plan
from model_mapper.core.vault import scan_vault_grouped


class AppSlot(BaseModel):
    id: str
    label: str
    subpath: str
    accepts: list[str] = Field(default_factory=list)


def get_slots_for_app(app: AppProfile) -> list[AppSlot]:
    ad = app.adapter
    if ad == AdapterType.COMFYUI:
        return [
            AppSlot(id="diffusion_models", label="diffusion_models", subpath="models/diffusion_models", accepts=["diffusion_models", "diffusion_flux", "diffusion_video"]),
            AppSlot(id="checkpoints", label="checkpoints", subpath="models/checkpoints", accepts=["diffusion_sdxl", "diffusion_sd15"]),
            AppSlot(id="text_encoders", label="text_encoders", subpath="models/text_encoders", accepts=["encoders"]),
            AppSlot(id="loras", label="loras", subpath="models/loras", accepts=["loras"]),
            AppSlot(id="vae", label="vae", subpath="models/vae", accepts=["vae"]),
            AppSlot(id="controlnet", label="controlnet", subpath="models/controlnet", accepts=["controlnet"]),
            AppSlot(id="upscale_models", label="upscale_models", subpath="models/upscale_models", accepts=["upscalers"]),
        ]
    if ad == AdapterType.SD_WEBUI:
        variant = str(app.options.get("variant") or "forge").lower()
        if variant == "swarmui":
            return [
                AppSlot(id="diffusion_models", label="diffusion_models", subpath="Models/diffusion_models"),
                AppSlot(id="checkpoints", label="Stable-Diffusion", subpath="Models/Stable-Diffusion"),
                AppSlot(id="loras", label="Lora", subpath="Models/Lora"),
                AppSlot(id="vae", label="VAE", subpath="Models/VAE"),
                AppSlot(id="controlnet", label="controlnet", subpath="Models/controlnet"),
            ]
        return [
            AppSlot(id="checkpoints", label="Stable-diffusion", subpath="models/Stable-diffusion"),
            AppSlot(id="loras", label="Lora", subpath="models/Lora"),
            AppSlot(id="vae", label="VAE", subpath="models/VAE"),
            AppSlot(id="encoders", label="text_encoder", subpath="models/text_encoder"),
            AppSlot(id="controlnet", label="ControlNet", subpath="models/ControlNet"),
        ]
    if ad == AdapterType.LMSTUDIO:
        return [AppSlot(id="gguf_models", label="GGUF Models (publisher/repo)", subpath="", accepts=["gguf"])]
    if ad in (AdapterType.LLAMACPP, AdapterType.KOBOLDCPP, AdapterType.JAN, AdapterType.GPT4ALL):
        return [AppSlot(id="models", label="GGUF Models", subpath="", accepts=["gguf"])]
    if ad == AdapterType.OLLAMA:
        return [AppSlot(id="ollama_gguf", label="GGUF Models", subpath="gguf", accepts=["gguf"])]
    if ad == AdapterType.HUGGINGFACE:
        return [AppSlot(id="hf_cache", label="HF_HOME Cache", subpath="", accepts=["llm_safetensors", "hf_cache"])]
    if ad in (AdapterType.VLLM, AdapterType.SGLANG, AdapterType.TABBYAPI, AdapterType.UNSLOTH, AdapterType.MLX_LM):
        return [AppSlot(id="safetensors", label="Safetensors / HF Models", subpath="models", accepts=["llm_safetensors"])]
    if ad == AdapterType.OOBABOOGA:
        return [
            AppSlot(id="models", label="user_data/models", subpath="user_data/models", accepts=["gguf", "llm_safetensors"]),
        ]
    if ad == AdapterType.FOOOCUS:
        return [
            AppSlot(id="checkpoints", label="checkpoints", subpath="models/checkpoints"),
            AppSlot(id="loras", label="loras", subpath="models/loras"),
            AppSlot(id="vae", label="vae", subpath="models/vae"),
        ]
    if ad == AdapterType.INVOKEAI:
        return [
            AppSlot(id="checkpoints", label="sdxl/main", subpath="models/sdxl/main"),
            AppSlot(id="loras", label="any/lora", subpath="models/any/lora"),
            AppSlot(id="vae", label="any/vae", subpath="models/any/vae"),
        ]
    return [AppSlot(id="root", label="Models Folder", subpath="")]


def _match_slot_for_target(app: AppProfile, target_path: str) -> str:
    slots = get_slots_for_app(app)
    app_root = normalize_win_path(app.root_path).lower()
    t_norm = normalize_win_path(target_path).lower()
    if t_norm.startswith(app_root):
        rel = t_norm[len(app_root) :].lstrip("\\/").replace("\\", "/")
        for sl in slots:
            sub = sl.subpath.replace("\\", "/").strip("/").lower()
            if sub and (rel == sub or rel.startswith(sub + "/")):
                return sl.id
    return slots[0].id if slots else "root"


def _compute_target_for_unit(
    unit: dict[str, Any],
    app: AppProfile,
    slot: AppSlot,
    manifest: Manifest,
) -> str:
    src_path = Path(unit["abs_path"])
    if app.adapter == AdapterType.LMSTUDIO and not unit["is_bundle"]:
        adapter = get_adapter(app.adapter)
        dummy_rule = MappingRule(app_id=app.id, mode=RuleMode.FILES, target_subpath=slot.subpath)
        vault_cat_root = Path(manifest.vault.root) / manifest.vault.categories.get("gguf", "gguf")
        try:
            src_path.relative_to(vault_cat_root)
            target_path = adapter.format_rule_target(app, dummy_rule, src_path, vault_cat_root)
        except ValueError:
            target_path = adapter.format_rule_target(app, dummy_rule, src_path, src_path.parent)
    else:
        base = Path(app.root_path)
        if slot.subpath:
            base = base / slot.subpath
        target_path = base / unit["name"]
    return normalize_win_path(target_path)


def _units_matching_scope(
    units: list[dict[str, Any]],
    scope_level: str,
    scope_id: str,
) -> list[dict[str, Any]]:
    """
    Resolve all VaultModelUnits belonging to a hierarchical node ID:
      - scope_level='family',  scope_id='family::<Family>' (or '<Family>')
      - scope_level='version', scope_id='version::<Family>::<ModelVersion>'
      - scope_level='variant', scope_id='variant::<Family>::<ModelVersion>::<VariantGroup>'
      - scope_level='quant',   scope_id='quant::<unit_id>' (or '<unit_id>')
    """
    if scope_level == "quant":
        uid = scope_id[len("quant::") :] if scope_id.startswith("quant::") else scope_id
        return [u for u in units if u["id"] == uid]

    if scope_level == "family":
        fam = scope_id[len("family::") :] if scope_id.startswith("family::") else scope_id
        return [u for u in units if u["family"] == fam]

    if scope_level == "version":
        body = scope_id[len("version::") :] if scope_id.startswith("version::") else scope_id
        parts = body.split("::", 1)
        if len(parts) == 2:
            fam, ver = parts
            return [u for u in units if u["family"] == fam and (u.get("model_version") or u["family"]) == ver]
        return [u for u in units if (u.get("model_version") or u["family"]) == body]

    if scope_level == "variant":
        body = scope_id[len("variant::") :] if scope_id.startswith("variant::") else scope_id
        parts = body.split("::", 2)
        if len(parts) == 3:
            fam, ver, vg = parts
            return [
                u
                for u in units
                if u["family"] == fam
                and (u.get("model_version") or u["family"]) == ver
                and (u.get("variant_group") or u["name"]) == vg
            ]
        return [u for u in units if (u.get("variant_group") or u["name"]) == body]

    return []


def build_graph_state(manifest: Manifest, state: ManagedState) -> dict[str, Any]:
    """Return hierarchical families + models, apps with typed slots, and both group-level and quant-level edges."""
    vault_root = Path(manifest.vault.root).resolve()
    grouped = scan_vault_grouped(manifest, state=state)
    units = grouped["units"]
    families = grouped["families"]

    unit_by_norm_abs: dict[str, dict[str, Any]] = {}
    unit_by_rel: dict[str, dict[str, Any]] = {}
    for u in units:
        unit_by_norm_abs[os.path.normcase(normalize_win_path(u["abs_path"]))] = u
        unit_by_rel[u["rel_path"].replace("\\", "/").lower()] = u
        for f in u.get("files", []):
            unit_by_norm_abs[os.path.normcase(normalize_win_path(f["abs_path"]))] = u

    apps_out: list[dict[str, Any]] = []
    app_by_id: dict[str, AppProfile] = {}
    for app in manifest.apps:
        app_by_id[app.id] = app
        slots = get_slots_for_app(app)
        apps_out.append(
            {
                "id": app.id,
                "name": app.name,
                "adapter": app.adapter.value,
                "root_path": app.root_path,
                "enabled": app.enabled,
                "slots": [s.model_dump(mode="json") for s in slots],
            }
        )

    edges: list[dict[str, Any]] = []
    seen_edge_keys: set[str] = set()
    # Aggregate grouped explicit mappings (family / version / variant wires) into single clean edges!
    group_buckets: dict[str, dict[str, Any]] = {}

    for m in manifest.mappings:
        if not m.enabled:
            continue
        src_path = Path(m.source)
        if not src_path.is_absolute():
            src_path = vault_root / src_path
        src_key = os.path.normcase(normalize_win_path(src_path))
        unit = unit_by_norm_abs.get(src_key) or unit_by_rel.get(m.source.replace("\\", "/").lower())
        if not unit:
            continue

        app = app_by_id.get(m.app_id) if m.app_id else None
        dst_path = Path(m.target)
        if not dst_path.is_absolute() and app is not None:
            dst_path = Path(app.root_path) / dst_path
        dst_norm = normalize_win_path(dst_path)

        if app is None:
            dst_low = os.path.normcase(dst_norm)
            for cand in manifest.apps:
                if cand.root_path:
                    c_root = os.path.normcase(normalize_win_path(cand.root_path))
                    if dst_low == c_root or dst_low.startswith(c_root + os.sep):
                        app = cand
                        break
        if app is None:
            continue

        slot_id = _match_slot_for_target(app, dst_norm)
        insp = inspect_path(dst_norm, expected_source=unit["abs_path"])
        is_synced = insp.exists and insp.matches_source and insp.kind in ("hardlink", "symlink", "dir_symlink", "junction")
        link_kind = insp.kind if is_synced else m.link_mode.value

        # If this mapping belongs to a Family / Version / Variant container wire, aggregate into one clean container edge!
        if m.graph_group_id and m.graph_scope_level in ("family", "version", "variant"):
            gkey = f"{m.graph_group_id}->{app.id}:{slot_id}"
            b = group_buckets.get(gkey)
            if b is None:
                b = {
                    "id": f"group:{gkey}",
                    "mapping_id": None,
                    "mapping_ids": [],
                    "graph_group_id": m.graph_group_id,
                    "source_node_id": m.graph_group_id,
                    "source_scope_level": m.graph_scope_level,
                    "source_model_id": unit["id"],
                    "family": unit["family"],
                    "model_version": unit.get("model_version") or unit["family"],
                    "variant_group": unit.get("variant_group") or unit["name"],
                    "target_app_id": app.id,
                    "target_slot_id": slot_id,
                    "source_path": unit["abs_path"],
                    "target_path": str(Path(dst_norm).parent),
                    "link_kind": link_kind,
                    "is_synced": True,
                    "synced_count": 0,
                    "model_count": 0,
                    "nlink": insp.nlink,
                    "origin": "explicit_group",
                }
                group_buckets[gkey] = b
            b["mapping_ids"].append(m.id)
            b["model_count"] += 1
            if is_synced:
                b["synced_count"] += 1
            else:
                b["is_synced"] = False
            if link_kind in ("hardlink", "junction", "symlink"):
                b["link_kind"] = link_kind
            seen_edge_keys.add(f"{unit['id']}->{app.id}:{slot_id}")
            continue

        ekey = f"{unit['id']}->{app.id}:{slot_id}"
        seen_edge_keys.add(ekey)
        edges.append(
            {
                "id": f"edge:{m.id}",
                "mapping_id": m.id,
                "mapping_ids": [m.id],
                "graph_group_id": None,
                "source_node_id": f"quant::{unit['id']}",
                "source_scope_level": "quant",
                "source_model_id": unit["id"],
                "family": unit["family"],
                "model_version": unit.get("model_version") or unit["family"],
                "variant_group": unit.get("variant_group") or unit["name"],
                "target_app_id": app.id,
                "target_slot_id": slot_id,
                "source_path": unit["abs_path"],
                "target_path": dst_norm,
                "link_kind": link_kind,
                "is_synced": is_synced,
                "synced_count": 1 if is_synced else 0,
                "model_count": 1,
                "nlink": insp.nlink,
                "origin": "explicit",
            }
        )

    edges.extend(group_buckets.values())

    # Include active rule-created managed links from ManagedState
    for entry in state.entries.values():
        if entry.link_kind in ("config", "env"):
            continue
        src_key = os.path.normcase(normalize_win_path(entry.source))
        unit = unit_by_norm_abs.get(src_key)
        app = app_by_id.get(entry.app_id) if entry.app_id else None
        if not unit or not app:
            continue
        slot_id = _match_slot_for_target(app, entry.target)
        ekey = f"{unit['id']}->{app.id}:{slot_id}"
        if ekey in seen_edge_keys:
            continue
        seen_edge_keys.add(ekey)
        insp = inspect_path(entry.target, expected_source=entry.source)
        is_synced = insp.exists and insp.matches_source and insp.kind in ("hardlink", "symlink", "dir_symlink", "junction")
        edges.append(
            {
                "id": f"rule:{normalize_key(entry.target)}",
                "mapping_id": None,
                "mapping_ids": [],
                "graph_group_id": None,
                "source_node_id": f"quant::{unit['id']}",
                "source_scope_level": "quant",
                "source_model_id": unit["id"],
                "family": unit["family"],
                "model_version": unit.get("model_version") or unit["family"],
                "variant_group": unit.get("variant_group") or unit["name"],
                "target_app_id": app.id,
                "target_slot_id": slot_id,
                "source_path": entry.source,
                "target_path": entry.target,
                "link_kind": insp.kind if is_synced else entry.link_kind,
                "is_synced": is_synced,
                "synced_count": 1 if is_synced else 0,
                "model_count": 1,
                "nlink": insp.nlink,
                "origin": "rule",
            }
        )

    return {
        "vault_root": str(vault_root),
        "families": families,
        "models": units,
        "apps": apps_out,
        "edges": edges,
    }


def connect_graph_edge(
    manifest: Manifest,
    state: ManagedState,
    model_id: str,
    app_id: str,
    slot_id: str,
    auto_sync: bool = True,
    scope_level: str = "quant",
) -> dict[str, Any]:
    """
    Wire ANY hierarchical level (Family, Version, Variant, OR individual Quant) -> App target slot,
    and optionally materialize zero-copy NTFS links immediately.
    """
    log = get_logger("graph")
    grouped = scan_vault_grouped(manifest, state=state)
    units = grouped["units"]

    # Auto-infer scope_level from prefixed node id if caller passed it directly in model_id
    eff_level = scope_level
    if model_id.startswith("family::"):
        eff_level = "family"
    elif model_id.startswith("version::"):
        eff_level = "version"
    elif model_id.startswith("variant::"):
        eff_level = "variant"
    elif model_id.startswith("quant::"):
        eff_level = "quant"

    matched_units = _units_matching_scope(units, eff_level, model_id)
    if not matched_units:
        raise ValueError(f"No vault models matched {eff_level} node '{model_id}'")

    app = next((a for a in manifest.apps if a.id == app_id), None)
    if not app:
        raise ValueError(f"Application not found: {app_id}")

    slots = get_slots_for_app(app)
    slot = next((s for s in slots if s.id == slot_id), slots[0] if slots else AppSlot(id="root", label="Root", subpath=""))

    # For GGUF-only apps (LM Studio, llama.cpp, KoboldCpp, Jan, GPT4All, Ollama) wired at Family/Version/Variant level,
    # filter to GGUF models automatically if the scope contains a mix of GGUF & Safetensors!
    if eff_level != "quant" and slot.accepts == ["gguf"]:
        gguf_only = [u for u in matched_units if u["model_format"] in ("gguf", "gguf_sharded")]
        if gguf_only:
            matched_units = gguf_only

    group_id = model_id if eff_level in ("family", "version", "variant") else None
    created_mappings: list[ExplicitMapping] = []
    target_paths: list[str] = []

    for unit in matched_units:
        target_norm = _compute_target_for_unit(unit, app, slot, manifest)
        link_mode = LinkStrategy.JUNCTION if unit["is_bundle"] else LinkStrategy.AUTO

        existing = next(
            (m for m in manifest.mappings if os.path.normcase(normalize_win_path(m.target)) == os.path.normcase(target_norm)),
            None,
        )
        if existing:
            existing.source = unit["rel_path"]
            existing.app_id = app.id
            existing.link_mode = link_mode
            existing.enabled = True
            if group_id:
                existing.graph_group_id = group_id
                existing.graph_scope_level = eff_level
            mapping = existing
        else:
            mapping = ExplicitMapping(
                app_id=app.id,
                source=unit["rel_path"],
                target=target_norm,
                link_mode=link_mode,
                enabled=True,
                note=f"Node graph [{eff_level}]: {unit['name']} -> {app.name}/{slot.label}",
                graph_group_id=group_id,
                graph_scope_level=eff_level,
            )
            manifest.mappings.append(mapping)
        created_mappings.append(mapping)
        target_paths.append(target_norm)

    save_manifest(manifest)
    log.info(
        "Graph connected [%s] %s -> %s [%s] (%d model(s))",
        eff_level,
        model_id,
        app.name,
        slot.label,
        len(created_mappings),
    )

    sync_res = None
    if auto_sync:
        plan = build_sync_plan(manifest, state, app_id_filter=app.id, include_prune=False)
        sync_res = execute_sync_plan(manifest, state, plan, dry_run=False, prune=False)

    return {
        "scope_level": eff_level,
        "model_count": len(created_mappings),
        "mapping": created_mappings[0].model_dump(mode="json"),
        "mapping_ids": [m.id for m in created_mappings],
        "target_path": target_paths[0] if len(target_paths) == 1 else str(Path(target_paths[0]).parent),
        "target_paths": target_paths,
        "synced": bool(sync_res and sync_res.failed == 0),
        "sync_result": sync_res.model_dump(mode="json") if sync_res else None,
    }


def disconnect_graph_edge(
    manifest: Manifest,
    state: ManagedState,
    mapping_id: str | None = None,
    mapping_ids: list[str] | None = None,
    prune_link: bool = True,
) -> dict[str, Any]:
    """Remove one or more explicit mapping edges (quant or group wire) and safely unlink destinations."""
    log = get_logger("graph")
    ids_to_remove = list(mapping_ids or [])
    if mapping_id and mapping_id not in ids_to_remove:
        ids_to_remove.append(mapping_id)
    if not ids_to_remove:
        raise ValueError("No mapping ID(s) provided to disconnect")

    vault_root = Path(manifest.vault.root).resolve()
    id_set = set(ids_to_remove)
    targets = [m for m in manifest.mappings if m.id in id_set]
    if not targets:
        raise ValueError(f"Mapping(s) not found: {ids_to_remove}")

    manifest.mappings = [m for m in manifest.mappings if m.id not in id_set]
    save_manifest(manifest)

    removed_count = 0
    last_target = ""
    for m in targets:
        src_p = Path(m.source)
        if not src_p.is_absolute():
            src_p = vault_root / src_p
        app = next((a for a in manifest.apps if a.id == m.app_id), None) if m.app_id else None
        dst_p = Path(m.target)
        if not dst_p.is_absolute() and app is not None:
            dst_p = Path(app.root_path) / dst_p
        dst_norm = normalize_win_path(dst_p)
        last_target = dst_norm

        if prune_link:
            insp = inspect_path(dst_norm, expected_source=src_p)
            if insp.exists and (insp.is_broken_link or insp.kind in ("hardlink", "symlink", "dir_symlink", "junction")):
                remove_link_safely(dst_norm, preserve_source_readonly=src_p)
                removed_count += 1
            state.entries.pop(normalize_key(dst_norm), None)

    if prune_link:
        save_state(vault_root, state)

    log.info("Graph disconnected %d mapping(s) (removed %d link(s))", len(targets), removed_count)
    return {
        "deleted_mapping_id": ids_to_remove[0],
        "deleted_count": len(targets),
        "target_path": last_target,
        "removed_link": removed_count > 0,
        "removed_count": removed_count,
    }
