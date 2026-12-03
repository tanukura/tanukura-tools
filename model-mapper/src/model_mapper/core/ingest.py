"""Vault ingestion / adoption: scan scattered models, detect duplicates, move into vault & link back."""

from __future__ import annotations

import hashlib
import os
import shutil
from pathlib import Path
from typing import Any

from pydantic import BaseModel

from model_mapper.adapters import get_adapter
from model_mapper.config.models import (
    ExplicitMapping,
    LinkStrategy,
    ManagedEntry,
    ManagedState,
    Manifest,
    MODEL_EXTENSIONS,
)
from model_mapper.config.store import normalize_key, save_manifest, save_state
from model_mapper.core.ntfs import (
    create_hardlink,
    create_symlink,
    get_file_index,
    inspect_path,
    is_same_drive,
    normalize_win_path,
    set_readonly,
)


class IngestCandidate(BaseModel):
    path: str
    name: str
    extension: str
    size_bytes: int
    suggested_category: str
    suggested_vault_rel: str
    app_id: str | None = None
    duplicate_of: str | None = None  # Existing vault path or another candidate path
    quick_hash: str | None = None


class IngestItemRequest(BaseModel):
    source_path: str
    vault_category: str
    target_filename: str | None = None
    subfolder: str = ""
    app_id: str | None = None
    link_back: bool = True
    record_mapping: bool = True


class IngestItemResult(BaseModel):
    source_path: str
    vault_path: str
    deduplicated: bool = False
    linked_back: bool = False
    link_kind: str = ""
    success: bool = True
    message: str = ""


def _quick_fingerprint(path: str | Path, chunk_size: int = 1024 * 1024) -> str:
    """Fast content fingerprint (size + first 1MB + last 1MB) for candidate duplicate detection."""
    p = Path(path)
    size = p.stat().st_size
    h = hashlib.sha256()
    h.update(str(size).encode("ascii"))
    with p.open("rb") as f:
        h.update(f.read(chunk_size))
        if size > chunk_size:
            f.seek(max(0, size - chunk_size))
            h.update(f.read(chunk_size))
    return h.hexdigest()


def _full_sha256(path: str | Path, chunk_size: int = 4 * 1024 * 1024) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while True:
            buf = f.read(chunk_size)
            if not buf:
                break
            h.update(buf)
    return h.hexdigest()


def guess_category(file_path: Path, app_hint: Any = None, scan_root: Path | None = None) -> str:
    fname = file_path.name
    low = fname.lower()
    ext = file_path.suffix.lower()

    if ext in (".gguf", ".ggml"):
        return "gguf"

    if app_hint is not None and scan_root is not None:
        try:
            rel = file_path.relative_to(scan_root).as_posix()
        except ValueError:
            rel = str(file_path)
        ad = get_adapter(app_hint.adapter)
        cat = ad.suggest_category_from_path(rel, fname)
        if cat:
            return cat

    path_low = str(file_path).replace("\\", "/").lower()
    if any(tok in path_low for tok in ("/lora/", "/loras/", "lora")):
        return "loras"
    if any(tok in path_low for tok in ("/vae/", "_vae", "-vae", ".vae.")):
        return "vae"
    if any(tok in path_low for tok in ("/controlnet/", "controlnet", "control_")):
        return "controlnet"
    if any(tok in path_low for tok in ("/clip/", "/text_encoders/", "t5xxl", "clip_l", "clip_g", "umt5")):
        return "encoders"
    if any(tok in path_low for tok in ("/upscale", "/esrgan/", "realesrgan", "4x-ultrasharp")):
        return "upscalers"
    if any(tok in path_low for tok in ("/embeddings/", "embedding")):
        return "embeddings"
    if any(tok in low for tok in ("wan2", "hunyuan", "ltx", "mochi", "cogvideo", "svd")):
        return "diffusion_video"
    if "flux" in low:
        return "diffusion_flux"
    if any(tok in low for tok in ("sd15", "v1-5", "sd_1.5")):
        return "diffusion_sd15"
    if any(tok in low for tok in ("sdxl", "pony", "illustrious", "juggernaut")):
        return "diffusion_sdxl"
    return "diffusion_sdxl" if ext in (".safetensors", ".ckpt") else "gguf"


def scan_for_ingest(
    scan_dir: str | Path,
    manifest: Manifest,
    app_id: str | None = None,
    min_size_bytes: int = 0,
) -> list[IngestCandidate]:
    root = Path(scan_dir).resolve()
    vault_root = Path(manifest.vault.root).resolve()
    if not root.is_dir():
        return []

    app_hint = next((a for a in manifest.apps if a.id == app_id), None) if app_id else None

    # Index existing vault files by size (and inode) to flag duplicates without hashing everything upfront
    vault_by_size: dict[int, list[Path]] = {}
    vault_inodes: set[str] = set()
    if vault_root.is_dir():
        for dp, _, fns in os.walk(vault_root):
            for fn in fns:
                fp = Path(dp) / fn
                if fp.suffix.lower() not in MODEL_EXTENSIONS:
                    continue
                try:
                    st = fp.stat()
                    vault_by_size.setdefault(st.st_size, []).append(fp)
                    vault_inodes.add(f"{st.st_dev}:{st.st_ino}")
                except OSError:
                    pass

    candidates: list[IngestCandidate] = []
    seen_hashes: dict[str, str] = {}
    vault_hash_cache: dict[str, str] = {}

    for dirpath, dirnames, filenames in os.walk(root):
        # Do not descend into junctions/dir-symlinks that already point into the vault
        pruned_dirs = []
        for d in dirnames:
            full_d = os.path.join(dirpath, d)
            insp_d = inspect_path(full_d)
            if insp_d.kind in ("junction", "dir_symlink"):
                continue
            pruned_dirs.append(d)
        dirnames[:] = pruned_dirs

        for fname in filenames:
            fp = Path(dirpath) / fname
            ext = fp.suffix.lower()
            if ext not in MODEL_EXTENSIONS:
                continue

            # Skip files already inside vault or already linked to a vault inode
            try:
                norm_fp = normalize_win_path(fp)
                if os.path.normcase(norm_fp).startswith(os.path.normcase(str(vault_root)) + os.sep):
                    continue
                insp = inspect_path(fp)
                if insp.kind in ("symlink", "broken_link"):
                    continue
                if insp.file_index and insp.file_index in vault_inodes:
                    continue
                size = fp.stat().st_size
                if size < min_size_bytes:
                    continue
            except OSError:
                continue

            cat = guess_category(fp, app_hint=app_hint, scan_root=root)
            cat_rel = manifest.vault.categories.get(cat, cat)
            suggested_rel = f"{cat_rel.rstrip('/')}/{fname}"

            dup_of: str | None = None
            qhash: str | None = None

            # Check potential duplicates against vault files of same size
            matching_vault = vault_by_size.get(size, [])
            if matching_vault:
                qhash = _quick_fingerprint(fp)
                for vfp in matching_vault:
                    vkey = str(vfp)
                    if vkey not in vault_hash_cache:
                        vault_hash_cache[vkey] = _quick_fingerprint(vfp)
                    if vault_hash_cache[vkey] == qhash:
                        dup_of = str(vfp)
                        break

            # Also check duplicates among scanned candidates
            if dup_of is None:
                # Only hash if another candidate shares the exact same size, or always for quick accuracy
                qhash = qhash or _quick_fingerprint(fp)
                if qhash in seen_hashes:
                    dup_of = seen_hashes[qhash]
                else:
                    seen_hashes[qhash] = norm_fp

            candidates.append(
                IngestCandidate(
                    path=norm_fp,
                    name=fname,
                    extension=ext,
                    size_bytes=size,
                    suggested_category=cat,
                    suggested_vault_rel=suggested_rel,
                    app_id=app_id,
                    duplicate_of=dup_of,
                    quick_hash=qhash,
                )
            )

    candidates.sort(key=lambda c: (-c.size_bytes, c.name.lower()))
    return candidates


def _safe_move_to_vault(src: Path, dst: Path) -> None:
    dst.parent.mkdir(parents=True, exist_ok=True)
    set_readonly(src, False)
    if is_same_drive(src, dst):
        os.replace(src, dst)
        return
    # Cross-drive safe move: copy to temp -> verify SHA-256 -> atomic rename -> delete src
    tmp_dst = dst.with_suffix(dst.suffix + ".mmtmp")
    src_hash = _full_sha256(src)
    shutil.copy2(src, tmp_dst)
    dst_hash = _full_sha256(tmp_dst)
    if src_hash != dst_hash:
        tmp_dst.unlink(missing_ok=True)
        raise OSError(f"Hash mismatch during cross-drive copy of {src}")
    os.replace(tmp_dst, dst)
    src.unlink()


def _place_link_back(vault_file: Path, original_location: Path) -> str:
    if is_same_drive(vault_file, original_location):
        create_hardlink(vault_file, original_location)
        return "hardlink"
    create_symlink(vault_file, original_location, is_dir=False)
    return "symlink"


def execute_ingest(
    items: list[IngestItemRequest],
    manifest: Manifest,
    state: ManagedState,
) -> list[IngestItemResult]:
    vault_root = Path(manifest.vault.root).resolve()
    results: list[IngestItemResult] = []
    manifest_dirty = False
    state_dirty = False

    # Build quick index of existing vault files by size for deduplication during execution
    vault_by_size: dict[int, list[Path]] = {}
    if vault_root.is_dir():
        for dp, _, fns in os.walk(vault_root):
            for fn in fns:
                fp = Path(dp) / fn
                if fp.suffix.lower() in MODEL_EXTENSIONS:
                    try:
                        vault_by_size.setdefault(fp.stat().st_size, []).append(fp)
                    except OSError:
                        pass

    for req in items:
        src = Path(req.source_path).resolve()
        if not src.is_file():
            results.append(
                IngestItemResult(
                    source_path=str(src),
                    vault_path="",
                    success=False,
                    message=f"Source file not found: {src}",
                )
            )
            continue

        try:
            src_size = src.stat().st_size
            # Check if an identical file ALREADY exists in the vault -> deduplicate!
            existing_master: Path | None = None
            same_size_files = vault_by_size.get(src_size, [])
            if same_size_files:
                src_sha = _full_sha256(src)
                for vfp in same_size_files:
                    if vfp.exists() and _full_sha256(vfp) == src_sha:
                        existing_master = vfp
                        break

            deduped = False
            if existing_master is not None:
                vault_dst = existing_master
                deduped = True
                set_readonly(src, False)
                src.unlink()
                state.reclaimed_bytes += src_size
                state.deduplicated_count += 1
                state_dirty = True
            else:
                cat_rel = manifest.vault.categories.get(req.vault_category, req.vault_category)
                filename = req.target_filename or src.name
                target_dir = vault_root / cat_rel
                if req.subfolder:
                    target_dir = target_dir / req.subfolder
                vault_dst = target_dir / filename
                # Avoid overwriting a different file with the same name in vault
                if vault_dst.exists():
                    stem = vault_dst.stem
                    ext = vault_dst.suffix
                    idx = 1
                    while vault_dst.exists():
                        vault_dst = target_dir / f"{stem}_{idx}{ext}"
                        idx += 1
                _safe_move_to_vault(src, vault_dst)
                vault_by_size.setdefault(src_size, []).append(vault_dst)

            if manifest.vault.protect_readonly:
                set_readonly(vault_dst, True)

            linked_back = False
            link_kind = ""
            if req.link_back:
                link_kind = _place_link_back(vault_dst, src)
                linked_back = True

                rel_vault = vault_dst.relative_to(vault_root).as_posix()
                owner_id = f"adopt:{rel_vault}"
                if req.record_mapping:
                    # Add explicit mapping if not already present
                    already = any(
                        os.path.normcase(normalize_win_path(m.target)) == os.path.normcase(str(src))
                        for m in manifest.mappings
                    )
                    if not already:
                        mapping = ExplicitMapping(
                            app_id=req.app_id,
                            source=rel_vault,
                            target=str(src),
                            link_mode=LinkStrategy.AUTO,
                            note="Adopted into vault",
                        )
                        manifest.mappings.append(mapping)
                        owner_id = mapping.id
                        manifest_dirty = True

                state.entries[normalize_key(src)] = ManagedEntry(
                    target=str(src),
                    source=str(vault_dst),
                    link_kind=link_kind,
                    owner_id=owner_id,
                    app_id=req.app_id,
                    file_index=get_file_index(vault_dst),
                )
                state_dirty = True

            msg = (
                f"Deduplicated against {vault_dst.name}"
                if deduped
                else f"Moved into vault at {vault_dst.relative_to(vault_root).as_posix()}"
            )
            if linked_back:
                msg += f" & linked back ({link_kind})"

            results.append(
                IngestItemResult(
                    source_path=str(src),
                    vault_path=str(vault_dst),
                    deduplicated=deduped,
                    linked_back=linked_back,
                    link_kind=link_kind,
                    success=True,
                    message=msg,
                )
            )
        except Exception as exc:
            results.append(
                IngestItemResult(
                    source_path=str(src),
                    vault_path="",
                    success=False,
                    message=str(exc),
                )
            )

    if manifest_dirty:
        save_manifest(manifest)
    if state_dirty:
        save_state(manifest.vault.root, state)

    return results
