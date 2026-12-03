"""Model Vault initialization, logical bundle/family scanning, organization, and disk savings."""

from __future__ import annotations

import os
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field

from model_mapper.config.models import (
    DEFAULT_VAULT_CATEGORIES,
    MODEL_EXTENSIONS,
    ManagedState,
    Manifest,
)
from model_mapper.config.store import (
    MANIFEST_FILENAME,
    STATE_FILENAME,
    normalize_key,
    save_manifest,
    save_state,
    set_active_vault,
)
from model_mapper.core.classifier import QUANT_ORDER, SHARD_RE, classify_model, quant_rank
from model_mapper.core.logging_bus import get_logger
from model_mapper.core.ntfs import (
    get_drive,
    get_file_index,
    get_volume_filesystem,
    inspect_path,
    is_readonly,
    normalize_win_path,
    set_readonly,
)


class VaultModelItem(BaseModel):
    rel_path: str
    abs_path: str
    name: str
    extension: str
    category: str
    size_bytes: int
    modified_at: str
    is_readonly: bool
    file_index: str | None = None
    mapped_targets: list[dict[str, Any]] = Field(default_factory=list)


class VaultModelUnit(BaseModel):
    """A logical model in the vault: either a single file or a sharded/HF bundle directory."""

    id: str
    name: str
    rel_path: str
    abs_path: str
    is_bundle: bool = False
    model_format: str = "safetensors"
    category: str = "uncategorized"
    suggested_category: str = "llm_safetensors"
    needs_organization: bool = False
    organized_rel_path: str = ""
    family: str = "Other"
    model_version: str = "Other"
    variant_group: str = ""
    variant: str = ""
    param_size: str = ""
    quant: str = ""
    quant_canonical: str = ""
    quant_rank: float = 999.0
    quant_source: str = ""
    architecture: str = ""
    # Hugging Face Hub Taxonomy
    task: str = "text-generation"
    task_label: str = "Text Generation"
    task_domain: str = "Natural Language Processing"
    libraries: list[str] = Field(default_factory=list)
    model_tree: str = "Base"
    base_model: str = ""
    license: str = ""
    languages: list[str] = Field(default_factory=list)
    misc_tags: list[str] = Field(default_factory=list)
    compatible_apps: list[str] = Field(default_factory=list)
    size_bytes: int = 0
    shard_count: int = 1
    file_count: int = 1
    is_readonly: bool = False
    all_readonly: bool = False
    modified_at: str = ""
    mapped_targets: list[dict[str, Any]] = Field(default_factory=list)
    verification_status: str = ""  # "" | verified | mismatch | size_match | partial | unmatched
    verified_repo_id: str = ""
    verified_at: str = ""
    files: list[VaultModelItem] = Field(default_factory=list)


class VaultVariantBucket(BaseModel):
    variant_group: str
    total_size_bytes: int
    quant_count: int
    quants: list[str] = Field(default_factory=list)
    quant_canonicals: list[str] = Field(default_factory=list)
    libraries: list[str] = Field(default_factory=list)
    items: list[VaultModelUnit] = Field(default_factory=list)


class VaultVersionGroup(BaseModel):
    model_version: str
    total_size_bytes: int
    variant_count: int
    item_count: int
    quants: list[str] = Field(default_factory=list)
    quant_canonicals: list[str] = Field(default_factory=list)
    libraries: list[str] = Field(default_factory=list)
    variant_groups: list[VaultVariantBucket] = Field(default_factory=list)


class VaultFamilyGroup(BaseModel):
    family: str
    total_size_bytes: int
    variant_count: int
    version_count: int = 1
    categories: list[str] = Field(default_factory=list)
    quants: list[str] = Field(default_factory=list)
    quant_canonicals: list[str] = Field(default_factory=list)
    tasks: list[str] = Field(default_factory=list)
    task_domains: list[str] = Field(default_factory=list)
    libraries: list[str] = Field(default_factory=list)
    versions: list[VaultVersionGroup] = Field(default_factory=list)
    variants: list[VaultModelUnit] = Field(default_factory=list)


class VaultStats(BaseModel):
    vault_root: str
    drive: str
    filesystem: str
    total_models: int
    total_files: int = 0
    physical_bytes: int
    virtual_mapped_bytes: int
    saved_bytes: int
    reclaimed_bytes: int = 0
    duplication_avoided_bytes: int = 0
    deduplicated_count: int = 0
    linked_footprint_bytes: int = 0
    active_links: int
    broken_links: int
    unprotected_count: int
    unorganized_count: int = 0
    category_counts: dict[str, int] = Field(default_factory=dict)
    category_bytes: dict[str, int] = Field(default_factory=dict)


class VaultOrganizeMove(BaseModel):
    unit_id: str
    name: str
    family: str
    quant: str
    is_bundle: bool
    size_bytes: int
    current_rel: str
    target_rel: str
    current_abs: str
    target_abs: str
    category: str


def init_vault(vault_root: str | Path, create_categories: bool = True) -> Manifest:
    root = Path(vault_root).resolve()
    root.mkdir(parents=True, exist_ok=True)
    manifest_path = root / MANIFEST_FILENAME
    if manifest_path.exists():
        from model_mapper.config.store import load_manifest

        manifest = load_manifest(root)
        # Ensure new default categories like llm_safetensors exist in loaded manifests
        changed = False
        for k, v in DEFAULT_VAULT_CATEGORIES.items():
            if k not in manifest.vault.categories:
                manifest.vault.categories[k] = v
                changed = True
        if changed:
            save_manifest(manifest)
    else:
        from model_mapper.config.models import VaultConfig

        manifest = Manifest(
            vault=VaultConfig(root=str(root), categories=dict(DEFAULT_VAULT_CATEGORIES))
        )
        save_manifest(manifest)

    if create_categories:
        for rel in manifest.vault.categories.values():
            (root / rel).mkdir(parents=True, exist_ok=True)

    set_active_vault(root)
    return manifest


def resolve_category_for_relpath(rel_path: str, categories: dict[str, str]) -> str:
    norm_rel = rel_path.replace("\\", "/").strip("/").lower()
    sorted_cats = sorted(
        categories.items(),
        key=lambda kv: len(kv[1].replace("\\", "/").strip("/")),
        reverse=True,
    )
    for cat_key, cat_sub in sorted_cats:
        sub = cat_sub.replace("\\", "/").strip("/").lower()
        if norm_rel == sub or norm_rel.startswith(sub + "/"):
            return cat_key
    return "uncategorized"


def _is_hf_bundle_dir(dirpath: Path, filenames: list[str]) -> bool:
    """Detect whether a directory is a HuggingFace / sharded safetensors model repo."""
    lower_files = {f.lower() for f in filenames}
    weight_files = [
        f for f in filenames if os.path.splitext(f)[1].lower() in (".safetensors", ".bin", ".pt", ".pth")
    ]
    if not weight_files:
        return False
    has_config = "config.json" in lower_files or "model_index.json" in lower_files
    has_index = any(f.endswith(".index.json") for f in lower_files)
    has_shards = any(SHARD_RE.match(f) for f in weight_files)
    return has_config or has_index or has_shards


def _build_reverse_target_index(state: ManagedState | None) -> tuple[dict[str, list[dict[str, Any]]], list[dict[str, Any]]]:
    targets_by_source: dict[str, list[dict[str, Any]]] = {}
    dir_entries: list[dict[str, Any]] = []
    if not state:
        return targets_by_source, dir_entries
    for entry in state.entries.values():
        if entry.link_kind in ("config", "env"):
            continue
        src_key = normalize_key(entry.source)
        item = {
            "target": entry.target,
            "link_kind": entry.link_kind,
            "app_id": entry.app_id,
            "owner_id": entry.owner_id,
            "source_key": src_key,
        }
        targets_by_source.setdefault(src_key, []).append(item)
        if entry.link_kind in ("junction", "dir_symlink"):
            dir_entries.append(item)
    return targets_by_source, dir_entries


def _targets_for_path(
    abs_path: str,
    targets_by_source: dict[str, list[dict[str, Any]]],
    dir_entries: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    src_key = normalize_key(abs_path)
    mapped = [
        {k: v for k, v in d.items() if k != "source_key"}
        for d in targets_by_source.get(src_key, [])
    ]
    for d in dir_entries:
        ekey = d["source_key"]
        if src_key == ekey or src_key.startswith(ekey + os.sep):
            entry_clean = {k: v for k, v in d.items() if k != "source_key"}
            if entry_clean not in mapped:
                mapped.append(entry_clean)
    return mapped


def scan_vault_models(
    manifest: Manifest,
    state: ManagedState | None = None,
    include_non_models: bool = False,
) -> list[VaultModelItem]:
    root = Path(manifest.vault.root).resolve()
    if not root.exists():
        return []

    targets_by_source, dir_entries = _build_reverse_target_index(state)
    hf_cache_sub = manifest.vault.categories.get("hf_cache", "hf_cache").replace("\\", "/").strip("/").lower()
    items: list[VaultModelItem] = []

    for dirpath, dirnames, filenames in os.walk(root):
        rel_dir = os.path.relpath(dirpath, root).replace("\\", "/")
        if rel_dir.lower() == hf_cache_sub or rel_dir.lower().startswith(hf_cache_sub + "/"):
            dirnames[:] = []
            continue
        dirnames[:] = [d for d in dirnames if not d.startswith(".")]

        for fname in filenames:
            if fname in (MANIFEST_FILENAME, STATE_FILENAME) or fname.startswith("."):
                continue
            abs_p = os.path.join(dirpath, fname)
            ext = os.path.splitext(fname)[1].lower()
            if not include_non_models and ext not in MODEL_EXTENSIONS:
                continue
            try:
                st = os.stat(abs_p)
            except OSError:
                continue
            rel_p = os.path.relpath(abs_p, root).replace("\\", "/")
            cat = resolve_category_for_relpath(rel_p, manifest.vault.categories)
            mtime = datetime.fromtimestamp(st.st_mtime, tz=UTC).isoformat()
            mapped = _targets_for_path(abs_p, targets_by_source, dir_entries)

            items.append(
                VaultModelItem(
                    rel_path=rel_p,
                    abs_path=os.path.normpath(abs_p),
                    name=fname,
                    extension=ext,
                    category=cat,
                    size_bytes=st.st_size,
                    modified_at=mtime,
                    is_readonly=is_readonly(abs_p),
                    file_index=get_file_index(abs_p),
                    mapped_targets=mapped,
                )
            )

    items.sort(key=lambda x: (x.category, x.name.lower()))
    return items


def scan_vault_grouped(
    manifest: Manifest,
    state: ManagedState | None = None,
) -> dict[str, Any]:
    """Scan the vault into logical model units (collapsing sharded repos) grouped by model family."""
    log = get_logger("vault")
    root = Path(manifest.vault.root).resolve()
    if not root.exists():
        log.warning("Vault directory does not exist: %s", root)
        return {"families": [], "units": [], "unorganized_count": 0, "categories": manifest.vault.categories, "facets": {}}
    log.debug("Scanning vault (grouped): %s", root)

    targets_by_source, dir_entries = _build_reverse_target_index(state)
    hf_cache_sub = manifest.vault.categories.get("hf_cache", "hf_cache").replace("\\", "/").strip("/").lower()

    # Make sure default llm_safetensors is known for classification
    effective_cats = {**DEFAULT_VAULT_CATEGORIES, **manifest.vault.categories}
    units: list[VaultModelUnit] = []

    for dirpath, dirnames, filenames in os.walk(root):
        p_dir = Path(dirpath)
        rel_dir = os.path.relpath(dirpath, root).replace("\\", "/")
        dirnames[:] = [d for d in dirnames if not d.startswith(".")]

        if rel_dir.lower() == hf_cache_sub or rel_dir.lower().startswith(hf_cache_sub + "/"):
            dirnames[:] = []
            continue

        # 1. Check if this folder (not the vault root itself or a pure category folder) is an HF/sharded bundle
        is_root = rel_dir == "."
        is_cat_folder = rel_dir.lower() in {v.replace("\\", "/").strip("/").lower() for v in effective_cats.values()}
        if not is_root and not is_cat_folder and _is_hf_bundle_dir(p_dir, filenames):
            # Collapse entire directory into ONE VaultModelUnit and do not walk subdirs
            dirnames[:] = []
            bundle_files: list[VaultModelItem] = []
            total_bytes = 0
            weight_count = 0
            latest_mtime = 0.0
            ro_flags: list[bool] = []
            cat = resolve_category_for_relpath(rel_dir, manifest.vault.categories)

            for sub_dp, _, sub_fns in os.walk(p_dir):
                for fn in sub_fns:
                    if fn.startswith("."):
                        continue
                    fp = os.path.join(sub_dp, fn)
                    ext = os.path.splitext(fn)[1].lower()
                    try:
                        st = os.stat(fp)
                    except OSError:
                        continue
                    total_bytes += st.st_size
                    latest_mtime = max(latest_mtime, st.st_mtime)
                    if ext in MODEL_EXTENSIONS:
                        weight_count += 1
                        ro = is_readonly(fp)
                        ro_flags.append(ro)
                        bundle_files.append(
                            VaultModelItem(
                                rel_path=os.path.relpath(fp, root).replace("\\", "/"),
                                abs_path=os.path.normpath(fp),
                                name=fn,
                                extension=ext,
                                category=cat,
                                size_bytes=st.st_size,
                                modified_at=datetime.fromtimestamp(st.st_mtime, tz=UTC).isoformat(),
                                is_readonly=ro,
                                file_index=get_file_index(fp),
                                mapped_targets=_targets_for_path(fp, targets_by_source, dir_entries),
                            )
                        )

            bundle_files.sort(key=lambda x: x.name.lower())
            parsed = classify_model(
                name=p_dir.name,
                full_path=str(p_dir),
                model_format="hf_bundle",
                categories=effective_cats,
                config_dir=p_dir,
            )
            mapped = _targets_for_path(str(p_dir), targets_by_source, dir_entries)
            # Also collect any per-file mapped targets
            for bf in bundle_files:
                for mt in bf.mapped_targets:
                    if mt not in mapped:
                        mapped.append(mt)

            needs_org = cat == "uncategorized"
            units.append(
                VaultModelUnit(
                    id=rel_dir,
                    name=p_dir.name,
                    rel_path=rel_dir,
                    abs_path=os.path.normpath(str(p_dir)),
                    is_bundle=True,
                    model_format="hf_bundle",
                    category=cat,
                    suggested_category=parsed.suggested_category,
                    needs_organization=needs_org,
                    organized_rel_path=parsed.organized_rel_path,
                    family=parsed.family,
                    model_version=parsed.model_version,
                    variant_group=parsed.variant_group,
                    variant=parsed.variant,
                    param_size=parsed.param_size,
                    quant=parsed.quant,
                    quant_canonical=parsed.quant_canonical,
                    quant_rank=parsed.quant_rank,
                    quant_source=parsed.quant_source,
                    architecture=parsed.architecture,
                    task=parsed.task,
                    task_label=parsed.task_label,
                    task_domain=parsed.task_domain,
                    libraries=parsed.libraries,
                    model_tree=parsed.model_tree,
                    base_model=parsed.base_model,
                    license=parsed.license,
                    languages=parsed.languages,
                    misc_tags=parsed.misc_tags,
                    compatible_apps=parsed.compatible_apps,
                    size_bytes=total_bytes,
                    shard_count=max(weight_count, 1),
                    file_count=len(bundle_files),
                    is_readonly=any(ro_flags),
                    all_readonly=bool(ro_flags) and all(ro_flags),
                    modified_at=datetime.fromtimestamp(latest_mtime, tz=UTC).isoformat() if latest_mtime else "",
                    mapped_targets=mapped,
                    files=bundle_files,
                )
            )
            continue

        # 2. Otherwise inspect individual model files in this folder (grouping split GGUF shards together!)
        gguf_shards: dict[str, list[Path]] = {}
        standalone_files: list[Path] = []

        for fname in filenames:
            if fname in (MANIFEST_FILENAME, STATE_FILENAME) or fname.startswith("."):
                continue
            ext = os.path.splitext(fname)[1].lower()
            if ext not in MODEL_EXTENSIONS:
                continue
            fp = p_dir / fname
            m_shard = SHARD_RE.match(fname)
            if m_shard and ext == ".gguf":
                key = f"{m_shard.group('prefix')}{ext}".lower()
                gguf_shards.setdefault(key, []).append(fp)
            else:
                standalone_files.append(fp)

        # Emit grouped split-GGUF units
        for _, shard_paths in gguf_shards.items():
            shard_paths.sort(key=lambda p: p.name.lower())
            first = shard_paths[0]
            m0 = SHARD_RE.match(first.name)
            base_name = f"{m0.group('prefix')}{m0.group('ext')}" if m0 else first.name
            items_in_unit: list[VaultModelItem] = []
            total_b = 0
            ro_flags = []
            latest_mt = 0.0
            cat = resolve_category_for_relpath(os.path.relpath(first, root).replace("\\", "/"), manifest.vault.categories)
            mapped: list[dict[str, Any]] = []
            for sp in shard_paths:
                try:
                    st = sp.stat()
                except OSError:
                    continue
                total_b += st.st_size
                latest_mt = max(latest_mt, st.st_mtime)
                ro = is_readonly(sp)
                ro_flags.append(ro)
                mt = _targets_for_path(str(sp), targets_by_source, dir_entries)
                for t in mt:
                    if t not in mapped:
                        mapped.append(t)
                items_in_unit.append(
                    VaultModelItem(
                        rel_path=os.path.relpath(sp, root).replace("\\", "/"),
                        abs_path=os.path.normpath(str(sp)),
                        name=sp.name,
                        extension=sp.suffix.lower(),
                        category=cat,
                        size_bytes=st.st_size,
                        modified_at=datetime.fromtimestamp(st.st_mtime, tz=UTC).isoformat(),
                        is_readonly=ro,
                        file_index=get_file_index(sp),
                        mapped_targets=mt,
                    )
                )
            parsed = classify_model(base_name, str(first), "gguf_sharded", effective_cats, file_path=first)
            rel_u = os.path.relpath(first, root).replace("\\", "/")
            units.append(
                VaultModelUnit(
                    id=rel_u,
                    name=base_name,
                    rel_path=rel_u,
                    abs_path=os.path.normpath(str(first)),
                    is_bundle=True,
                    model_format="gguf_sharded",
                    category=cat,
                    suggested_category=parsed.suggested_category,
                    needs_organization=(cat == "uncategorized"),
                    organized_rel_path=parsed.organized_rel_path,
                    family=parsed.family,
                    model_version=parsed.model_version,
                    variant_group=parsed.variant_group,
                    variant=parsed.variant,
                    param_size=parsed.param_size,
                    quant=parsed.quant,
                    quant_canonical=parsed.quant_canonical,
                    quant_rank=parsed.quant_rank,
                    quant_source=parsed.quant_source,
                    task=parsed.task,
                    task_label=parsed.task_label,
                    task_domain=parsed.task_domain,
                    libraries=parsed.libraries,
                    model_tree=parsed.model_tree,
                    base_model=parsed.base_model,
                    license=parsed.license,
                    languages=parsed.languages,
                    misc_tags=parsed.misc_tags,
                    compatible_apps=parsed.compatible_apps,
                    size_bytes=total_b,
                    shard_count=len(items_in_unit),
                    file_count=len(items_in_unit),
                    is_readonly=any(ro_flags),
                    all_readonly=bool(ro_flags) and all(ro_flags),
                    modified_at=datetime.fromtimestamp(latest_mt, tz=UTC).isoformat() if latest_mt else "",
                    mapped_targets=mapped,
                    files=items_in_unit,
                )
            )

        # Emit single-file units
        for fp in standalone_files:
            try:
                st = fp.stat()
            except OSError:
                continue
            ext = fp.suffix.lower()
            rel_p = os.path.relpath(fp, root).replace("\\", "/")
            cat = resolve_category_for_relpath(rel_p, manifest.vault.categories)
            fmt = (
                "gguf"
                if ext in (".gguf", ".ggml")
                else "checkpoint"
                if ext in (".ckpt", ".pt", ".pth", ".bin")
                else "onnx"
                if ext == ".onnx"
                else "safetensors"
            )
            parsed = classify_model(fp.name, str(fp), fmt, effective_cats, file_path=fp)
            ro = is_readonly(fp)
            mt = _targets_for_path(str(fp), targets_by_source, dir_entries)
            mtime_iso = datetime.fromtimestamp(st.st_mtime, tz=UTC).isoformat()
            item = VaultModelItem(
                rel_path=rel_p,
                abs_path=os.path.normpath(str(fp)),
                name=fp.name,
                extension=ext,
                category=cat,
                size_bytes=st.st_size,
                modified_at=mtime_iso,
                is_readonly=ro,
                file_index=get_file_index(fp),
                mapped_targets=mt,
            )
            units.append(
                VaultModelUnit(
                    id=rel_p,
                    name=fp.name,
                    rel_path=rel_p,
                    abs_path=os.path.normpath(str(fp)),
                    is_bundle=False,
                    model_format=fmt,
                    category=cat,
                    suggested_category=parsed.suggested_category,
                    needs_organization=(cat == "uncategorized"),
                    organized_rel_path=parsed.organized_rel_path,
                    family=parsed.family,
                    model_version=parsed.model_version,
                    variant_group=parsed.variant_group,
                    variant=parsed.variant,
                    param_size=parsed.param_size,
                    quant=parsed.quant,
                    quant_canonical=parsed.quant_canonical,
                    quant_rank=parsed.quant_rank,
                    quant_source=parsed.quant_source,
                    task=parsed.task,
                    task_label=parsed.task_label,
                    task_domain=parsed.task_domain,
                    libraries=parsed.libraries,
                    model_tree=parsed.model_tree,
                    base_model=parsed.base_model,
                    license=parsed.license,
                    languages=parsed.languages,
                    misc_tags=parsed.misc_tags,
                    compatible_apps=parsed.compatible_apps,
                    size_bytes=st.st_size,
                    shard_count=1,
                    file_count=1,
                    is_readonly=ro,
                    all_readonly=ro,
                    modified_at=mtime_iso,
                    mapped_targets=mt,
                    files=[item],
                )
            )

    # Attach cached Xet / SHA-256 verification status to each logical model unit
    from model_mapper.core.verify import get_cached_unit_verifications

    cached_verifs = get_cached_unit_verifications(root)
    for u in units:
        cv = cached_verifs.get(u.id)
        if isinstance(cv, dict):
            u.verification_status = str(cv.get("overall_status") or "")
            u.verified_repo_id = str(cv.get("repo_id") or "")
            u.verified_at = str(cv.get("verified_at") or "")

    # Build 4-level hierarchy: Root Family (alpha) -> Model Version (natural alpha) -> Variant Group (alpha) -> Quants (greatest -> least)
    def _natural_sort_key(text: str) -> list[Any]:
        import re as _re

        return [int(tok) if tok.isdigit() else tok.lower() for tok in _re.split(r"(\d+)", text)]

    fam_map: dict[str, list[VaultModelUnit]] = {}
    for u in units:
        fam_map.setdefault(u.family, []).append(u)

    families: list[VaultFamilyGroup] = []
    for fam_name in sorted(fam_map.keys(), key=lambda s: s.lower()):
        fam_units = fam_map[fam_name]
        # Group by model_version
        ver_map: dict[str, list[VaultModelUnit]] = {}
        for u in fam_units:
            ver_map.setdefault(u.model_version or fam_name, []).append(u)

        versions: list[VaultVersionGroup] = []
        for ver_name in sorted(ver_map.keys(), key=_natural_sort_key):
            ver_units = ver_map[ver_name]
            # Group by variant_group
            vg_map: dict[str, list[VaultModelUnit]] = {}
            for u in ver_units:
                vg_map.setdefault(u.variant_group or u.name, []).append(u)

            variant_buckets: list[VaultVariantBucket] = []
            for vg_name in sorted(vg_map.keys(), key=_natural_sort_key):
                vg_items = vg_map[vg_name]
                # Quants sorted GREATEST -> LEAST precision!
                vg_items.sort(key=lambda x: (x.quant_rank, x.name.lower()))
                vg_quants = sorted({x.quant for x in vg_items if x.quant}, key=quant_rank)
                vg_canons = sorted({x.quant_canonical for x in vg_items if x.quant_canonical}, key=quant_rank)
                vg_libs = sorted({lib for x in vg_items for lib in x.libraries})
                variant_buckets.append(
                    VaultVariantBucket(
                        variant_group=vg_name,
                        total_size_bytes=sum(x.size_bytes for x in vg_items),
                        quant_count=len(vg_items),
                        quants=vg_quants,
                        quant_canonicals=vg_canons,
                        libraries=vg_libs,
                        items=vg_items,
                    )
                )

            ver_quants = sorted({x.quant for x in ver_units if x.quant}, key=quant_rank)
            ver_canons = sorted({x.quant_canonical for x in ver_units if x.quant_canonical}, key=quant_rank)
            ver_libs = sorted({lib for x in ver_units for lib in x.libraries})
            versions.append(
                VaultVersionGroup(
                    model_version=ver_name,
                    total_size_bytes=sum(x.size_bytes for x in ver_units),
                    variant_count=len(variant_buckets),
                    item_count=len(ver_units),
                    quants=ver_quants,
                    quant_canonicals=ver_canons,
                    libraries=ver_libs,
                    variant_groups=variant_buckets,
                )
            )

        # Keep flat `variants` sorted alpha by version -> variant_group -> quant greatest->least
        fam_units_sorted = [
            item
            for ver in versions
            for vb in ver.variant_groups
            for item in vb.items
        ]
        cats = sorted({u.category for u in fam_units_sorted})
        quants = sorted({u.quant for u in fam_units_sorted if u.quant}, key=quant_rank)
        canons = sorted({u.quant_canonical for u in fam_units_sorted if u.quant_canonical}, key=quant_rank)
        tasks = sorted({u.task_label for u in fam_units_sorted if u.task_label})
        domains = sorted({u.task_domain for u in fam_units_sorted if u.task_domain})
        libs = sorted({lib for u in fam_units_sorted for lib in u.libraries})
        families.append(
            VaultFamilyGroup(
                family=fam_name,
                total_size_bytes=sum(u.size_bytes for u in fam_units_sorted),
                variant_count=len(fam_units_sorted),
                version_count=len(versions),
                categories=cats,
                quants=quants,
                quant_canonicals=canons,
                tasks=tasks,
                task_domains=domains,
                libraries=libs,
                versions=versions,
                variants=fam_units_sorted,
            )
        )

    unorganized_count = sum(1 for u in units if u.needs_organization)

    # Compute active facets present in the vault for HF-style sidebar filtering
    facets = {
        "tasks": sorted({u.task for u in units if u.task}),
        "task_domains": sorted({u.task_domain for u in units if u.task_domain}),
        "libraries": sorted({lib for u in units for lib in u.libraries}),
        "model_trees": sorted({u.model_tree for u in units if u.model_tree}),
        "licenses": sorted({u.license for u in units if u.license}),
        "languages": sorted({lang for u in units for lang in u.languages}),
        "misc_tags": sorted({tag for u in units for tag in u.misc_tags}),
        "compatible_apps": sorted({app for u in units for app in u.compatible_apps}),
        "quants": sorted({u.quant for u in units if u.quant}, key=quant_rank),
        "quant_canonicals": sorted({u.quant_canonical for u in units if u.quant_canonical}, key=quant_rank),
    }

    return {
        "families": [f.model_dump(mode="json") for f in families],
        "units": [u.model_dump(mode="json") for u in units],
        "unorganized_count": unorganized_count,
        "categories": effective_cats,
        "facets": facets,
        "quant_order": QUANT_ORDER,
    }


def plan_vault_organization(manifest: Manifest) -> list[VaultOrganizeMove]:
    """Compute move plan to organize loose/uncategorized models already inside the vault."""
    log = get_logger("vault")
    root = Path(manifest.vault.root).resolve()
    grouped = scan_vault_grouped(manifest)
    moves: list[VaultOrganizeMove] = []
    for u_raw in grouped["units"]:
        u = VaultModelUnit.model_validate(u_raw)
        if not u.needs_organization:
            continue
        if not u.organized_rel_path:
            continue
        target_abs = root / u.organized_rel_path
        if os.path.normcase(normalize_win_path(target_abs)) == os.path.normcase(normalize_win_path(u.abs_path)):
            continue
        moves.append(
            VaultOrganizeMove(
                unit_id=u.id,
                name=u.name,
                family=u.family,
                quant=u.quant,
                is_bundle=u.is_bundle,
                size_bytes=u.size_bytes,
                current_rel=u.rel_path,
                target_rel=u.organized_rel_path,
                current_abs=u.abs_path,
                target_abs=normalize_win_path(target_abs),
                category=u.suggested_category,
            )
        )
    log.info("Planned vault organization: %d model(s) to move", len(moves))
    for mv in moves:
        log.debug("Organize plan: %s -> %s", mv.current_rel, mv.target_rel)
    return moves


def execute_vault_organization(
    manifest: Manifest,
    state: ManagedState,
    unit_ids: list[str] | None = None,
) -> list[dict[str, Any]]:
    """Move uncategorized models already in the vault into structured category/family directories."""
    log = get_logger("vault")
    root = Path(manifest.vault.root).resolve()
    # Ensure default categories like llm_safetensors exist in manifest
    manifest_changed = False
    for k, v in DEFAULT_VAULT_CATEGORIES.items():
        if k not in manifest.vault.categories:
            manifest.vault.categories[k] = v
            manifest_changed = True
    if manifest_changed:
        save_manifest(manifest)

    moves = plan_vault_organization(manifest)
    if unit_ids is not None:
        allow = set(unit_ids)
        moves = [m for m in moves if m.unit_id in allow]

    log.info("Executing vault organization for %d model(s)", len(moves))
    rp = None
    if moves:
        from model_mapper.core.restore import (
            UndoOperation,
            create_restore_point,
            save_restore_point,
        )

        rp = create_restore_point(
            vault_root=root,
            trigger="organize",
            label=f"Before Auto-Organize ({len(moves)} model{'s' if len(moves) != 1 else ''})",
            manifest=manifest,
        )

    results: list[dict[str, Any]] = []
    state_dirty = False

    for mv in moves:
        src = Path(mv.current_abs)
        dst = Path(mv.target_abs)
        try:
            if not src.exists():
                log.warning("Organize skipped (missing source): %s", src)
                results.append({"name": mv.name, "success": False, "message": f"Source missing: {src}"})
                continue
            if dst.exists():
                log.warning("Organize skipped (destination exists): %s", mv.target_rel)
                results.append(
                    {"name": mv.name, "success": False, "message": f"Destination already exists: {mv.target_rel}"}
                )
                continue
            dst.parent.mkdir(parents=True, exist_ok=True)
            # Temporarily unlock if read-only on single file before os.replace
            was_ro = is_readonly(src) if src.is_file() else False
            if was_ro:
                set_readonly(src, False)
            os.replace(src, dst)
            if was_ro and dst.is_file():
                set_readonly(dst, True)

            # Update any explicit mappings or managed state entries pointing at old path
            old_norm = os.path.normcase(normalize_win_path(src))
            for entry in state.entries.values():
                if os.path.normcase(normalize_win_path(entry.source)) == old_norm:
                    entry.source = normalize_win_path(dst)
                    state_dirty = True

            for m in manifest.mappings:
                m_src = Path(m.source)
                m_abs = m_src if m_src.is_absolute() else (root / m_src)
                if os.path.normcase(normalize_win_path(m_abs)) == old_norm:
                    m.source = mv.target_rel
                    manifest_changed = True

            log.info("Organized: %s -> %s", mv.current_rel, mv.target_rel)
            if rp is not None:
                rp.undo_ops.append(
                    UndoOperation(
                        op="move_back",
                        source=normalize_win_path(dst),
                        target=normalize_win_path(src),
                        is_bundle=mv.is_bundle,
                        note=f"Move {mv.name} back to {mv.current_rel}",
                    )
                )
            results.append(
                {
                    "name": mv.name,
                    "from": mv.current_rel,
                    "to": mv.target_rel,
                    "success": True,
                    "message": f"Organized {mv.name} -> {mv.target_rel}",
                }
            )
        except Exception as exc:
            log.error("Organize failed for %s: %s", mv.name, exc)
            results.append({"name": mv.name, "success": False, "message": str(exc)})

    if manifest_changed:
        save_manifest(manifest)
    if state_dirty:
        save_state(manifest.vault.root, state)
    if rp is not None:
        save_restore_point(rp)

    return results


def compute_vault_stats(manifest: Manifest, state: ManagedState) -> VaultStats:
    models = scan_vault_models(manifest, state=state)
    grouped = scan_vault_grouped(manifest, state=state)
    root = Path(manifest.vault.root).resolve()

    seen_inodes: set[str] = set()
    physical_bytes = 0
    unprotected = 0
    cat_counts: dict[str, int] = {}
    cat_bytes: dict[str, int] = {}

    for u_raw in grouped["units"]:
        cat = u_raw["category"]
        cat_counts[cat] = cat_counts.get(cat, 0) + 1
        cat_bytes[cat] = cat_bytes.get(cat, 0) + int(u_raw["size_bytes"])

    for m in models:
        if not m.is_readonly:
            unprotected += 1
        inode_key = m.file_index or m.abs_path
        if inode_key not in seen_inodes:
            seen_inodes.add(inode_key)
            physical_bytes += m.size_bytes

    active_links = 0
    broken_links = 0
    # Track distinct consumers (apps / external targets) per unique physical file so:
    # - 1 app using a centralized file = 0 B "saved" (just moved, not deduplicated)
    # - N >= 2 apps sharing the same file = (N - 1) * size truly avoided duplication
    # - ComfyUI extra_model_paths + explicit links to the same ComfyUI app never double-count
    file_sizes: dict[str, int] = {}
    file_consumers: dict[str, set[str]] = {}

    def _file_key_and_size(path_obj: Path) -> tuple[str, int]:
        try:
            fidx = get_file_index(path_obj)
        except Exception:
            fidx = None
        key = fidx or normalize_key(path_obj)
        try:
            sz = path_obj.stat().st_size
        except OSError:
            sz = 0
        return key, sz

    def _record_consumer(file_key: str, size_b: int, consumer_id: str) -> None:
        if size_b <= 0:
            return
        if file_key not in file_sizes or size_b > file_sizes[file_key]:
            file_sizes[file_key] = size_b
        file_consumers.setdefault(file_key, set()).add(consumer_id)

    for entry in state.entries.values():
        if entry.link_kind in ("config", "env"):
            continue
        insp = inspect_path(entry.target, expected_source=entry.source)
        if insp.is_broken_link or not insp.exists:
            broken_links += 1
            continue
        active_links += 1
        consumer_id = entry.app_id or f"target:{normalize_key(Path(entry.target).parent)}"
        src_path = Path(entry.source)
        if entry.link_kind in ("junction", "dir_symlink"):
            if src_path.is_dir():
                for dirpath, _, filenames in os.walk(src_path):
                    for fn in filenames:
                        fp = Path(dirpath) / fn
                        fk, sz = _file_key_and_size(fp)
                        _record_consumer(fk, sz, consumer_id)
        elif src_path.is_file():
            fk, sz = _file_key_and_size(src_path)
            _record_consumer(fk, sz, consumer_id)

    comfy_cats = {
        "diffusion_models",
        "diffusion_flux",
        "diffusion_sdxl",
        "diffusion_sd15",
        "diffusion_video",
        "loras",
        "vae",
        "encoders",
        "controlnet",
        "upscalers",
        "embeddings",
    }
    for app in manifest.apps:
        if app.enabled and app.adapter.value == "comfyui" and app.options.get("use_extra_model_paths", True):
            for m in models:
                if m.category in comfy_cats:
                    fk = m.file_index or normalize_key(m.abs_path)
                    _record_consumer(fk, m.size_bytes, app.id)

    linked_footprint_bytes = sum(len(consumers) * file_sizes[fk] for fk, consumers in file_consumers.items())
    duplication_avoided_bytes = sum(
        max(0, len(consumers) - 1) * file_sizes[fk] for fk, consumers in file_consumers.items()
    )
    reclaimed_bytes = max(0, int(state.reclaimed_bytes))
    deduplicated_count = max(0, int(state.deduplicated_count))
    saved = duplication_avoided_bytes + reclaimed_bytes
    virtual_total = max(physical_bytes, linked_footprint_bytes)

    return VaultStats(
        vault_root=str(root),
        drive=get_drive(root),
        filesystem=get_volume_filesystem(root),
        total_models=len(grouped["units"]),
        total_files=len(models),
        physical_bytes=physical_bytes,
        virtual_mapped_bytes=virtual_total,
        saved_bytes=saved,
        reclaimed_bytes=reclaimed_bytes,
        duplication_avoided_bytes=duplication_avoided_bytes,
        deduplicated_count=deduplicated_count,
        linked_footprint_bytes=linked_footprint_bytes,
        active_links=active_links,
        broken_links=broken_links,
        unprotected_count=unprotected,
        unorganized_count=int(grouped["unorganized_count"]),
        category_counts=cat_counts,
        category_bytes=cat_bytes,
    )


def enforce_vault_readonly(manifest: Manifest, readonly: bool = True) -> dict[str, int]:
    models = scan_vault_models(manifest)
    changed = 0
    unchanged = 0
    failed = 0
    for m in models:
        if m.is_readonly == readonly:
            unchanged += 1
            continue
        if set_readonly(m.abs_path, readonly):
            changed += 1
        else:
            failed += 1
    return {"changed": changed, "unchanged": unchanged, "failed": failed}
