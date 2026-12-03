"""Xet / LFS Pointer Details & SHA-256 verification against Hugging Face Hub."""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field

from model_mapper.core.logging_bus import get_logger

HASH_CACHE_FILENAME = ".model-mapper-hashes.json"
QUARANTINE_DIRNAME = ".quarantine"
QUARANTINE_INDEX_FILENAME = ".quarantine-index.json"
HF_API_BASE = "https://huggingface.co/api"

ProgressCallback = Callable[[dict[str, Any]], None]

# Thread-safe in-memory registry for live staged verification jobs
_VERIFY_JOBS_LOCK = threading.Lock()
_VERIFY_JOBS: dict[str, dict[str, Any]] = {}


class XetPointerRemote(BaseModel):
    path: str
    size: int = 0
    oid: str = ""
    lfs_sha256: str = ""
    xet_hash: str = ""
    pointer_size: int = 0
    blob_url: str = ""


class FileVerificationEntry(BaseModel):
    filename: str
    rel_path: str
    abs_path: str
    local_size: int = 0
    local_sha256: str = ""
    remote_path: str = ""
    remote_size: int = 0
    remote_sha256: str = ""
    remote_xet_hash: str = ""
    remote_oid: str = ""
    remote_pointer_size: int = 0
    remote_blob_url: str = ""
    status: str = "unverified"  # verified | mismatch | size_mismatch | size_match | unmatched_local | missing_remote | unhashed
    message: str = ""


class VerificationReport(BaseModel):
    unit_id: str
    model_name: str
    repo_id: str = ""
    revision: str = "main"
    overall_status: str = "unverified"  # verified | mismatch | partial | unmatched | size_match | unverified | error
    verified_at: str = Field(default_factory=lambda: datetime.now(UTC).isoformat())
    matched_count: int = 0
    mismatch_count: int = 0
    unmatched_count: int = 0
    missing_remote_count: int = 0
    files: list[FileVerificationEntry] = Field(default_factory=list)
    candidate_repos: list[dict[str, Any]] = Field(default_factory=list)
    error: str = ""


def _get_hf_token() -> str | None:
    tok = os.environ.get("HF_TOKEN") or os.environ.get("HUGGING_FACE_HUB_TOKEN")
    if tok and tok.strip():
        return tok.strip()
    token_file = Path.home() / ".cache" / "huggingface" / "token"
    if token_file.is_file():
        try:
            val = token_file.read_text(encoding="utf-8").strip()
            if val:
                return val
        except OSError:
            pass
    return None


def _hf_get_json(url: str, timeout: float = 20.0) -> Any:
    headers = {
        "User-Agent": "model-mapper/0.1.0",
        "Accept": "application/json",
    }
    tok = _get_hf_token()
    if tok:
        headers["Authorization"] = f"Bearer {tok}"
    req = urllib.request.Request(url, headers=headers)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def _cache_path(vault_root: str | Path) -> Path:
    return Path(vault_root).resolve() / HASH_CACHE_FILENAME


def _load_hash_cache(vault_root: str | Path) -> dict[str, Any]:
    p = _cache_path(vault_root)
    if not p.is_file():
        return {"files": {}, "units": {}}
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
        if isinstance(data, dict):
            data.setdefault("files", {})
            data.setdefault("units", {})
            return data
    except Exception:
        pass
    return {"files": {}, "units": {}}


def _save_hash_cache(vault_root: str | Path, cache: dict[str, Any]) -> None:
    p = _cache_path(vault_root)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(cache, indent=2), encoding="utf-8")


def get_cached_unit_verifications(vault_root: str | Path) -> dict[str, dict[str, Any]]:
    cache = _load_hash_cache(vault_root)
    return dict(cache.get("units", {}))


def compute_file_sha256(
    file_path: str | Path,
    vault_root: str | Path | None = None,
    chunk_size: int = 8 * 1024 * 1024,
    on_bytes: Callable[[int, bool], None] | None = None,
) -> str:
    """Compute SHA-256 with persistent (size, mtime_ns) caching in the vault.

    `on_bytes(delta_bytes, was_cached)` is called during streaming or once on cache hit.
    """
    log = get_logger("verify")
    p = Path(file_path).resolve()
    st = p.stat()
    key = os.path.normcase(str(p))

    cache = _load_hash_cache(vault_root) if vault_root else None
    if cache is not None:
        entry = cache["files"].get(key)
        if (
            isinstance(entry, dict)
            and entry.get("size") == st.st_size
            and entry.get("mtime_ns") == st.st_mtime_ns
            and entry.get("sha256")
        ):
            log.debug("SHA-256 cache hit for %s", p.name)
            if on_bytes:
                on_bytes(st.st_size, True)
            return str(entry["sha256"])

    log.info("Computing SHA-256 for %s (%d bytes)...", p.name, st.st_size)
    h = hashlib.sha256()
    with p.open("rb") as f:
        while True:
            buf = f.read(chunk_size)
            if not buf:
                break
            h.update(buf)
            if on_bytes:
                on_bytes(len(buf), False)
    digest = h.hexdigest()
    log.debug("SHA-256(%s) = %s", p.name, digest)

    if cache is not None:
        cache["files"][key] = {
            "size": st.st_size,
            "mtime_ns": st.st_mtime_ns,
            "sha256": digest,
            "computed_at": datetime.now(UTC).isoformat(),
        }
        _save_hash_cache(vault_root, cache)
    return digest


def build_search_queries(
    model_name: str,
    variant_group: str = "",
    family: str = "",
    is_gguf: bool = False,
) -> list[str]:
    """Generate an ordered list of Hugging Face Hub search queries from exact title to clean stems."""
    queries: list[str] = []

    def add(q: str) -> None:
        q = re.sub(r"\s+", " ", q).strip()
        if len(q) >= 2 and q.lower() not in {x.lower() for x in queries}:
            queries.append(q)

    raw = model_name.strip()
    clean_ext = re.sub(r"\.(?:gguf|safetensors|ckpt|pt|pth|bin|onnx)$", "", raw, flags=re.IGNORECASE)
    # 1. Exact title as named (without extension)
    add(clean_ext)

    # 2. If underscores present (common in ComfyUI/diffusion safetensors), try space/hyphen normalized title
    if "_" in clean_ext:
        add(clean_ext.replace("_", "-"))
        add(clean_ext.replace("_", " "))

    # 3. Strip common quant suffixes (Q4_K_M, UD-Q4_K_XL, IQ4_XS, FP8, BF16, NVFP4, etc.)
    stem = re.sub(
        r"[-_. ]+(?:(?:UD[-_.]?)?(?:I?Q\d+(?:_[A-Z0-9]+)*)|NVFP4|MXFP4|FP8(?:_E\dM\d(?:FN)?)?|BF16|FP16|F16|FP32|INT[48]|AWQ|GPTQ|EXL[23]|NF4)(?:[-_. ]+\d+-of-\d+)?$",
        "",
        clean_ext,
        flags=re.IGNORECASE,
    )
    if stem and stem.lower() != clean_ext.lower():
        if is_gguf:
            add(f"{stem} GGUF")
        add(stem)
        if "_" in stem:
            add(stem.replace("_", " "))

    # 4. Variant group fallback
    if variant_group and variant_group.strip():
        vg = variant_group.strip()
        if is_gguf:
            add(f"{vg} GGUF")
        add(vg)

    # 5. Family + first two significant tokens if still very long/custom
    if family and family.lower() not in ("other", "uncategorized"):
        tokens = [t for t in re.split(r"[-_.\s]+", stem or clean_ext) if len(t) >= 2]
        if len(tokens) >= 2:
            short = " ".join(tokens[:3])
            if is_gguf:
                add(f"{short} GGUF")
            add(short)

    return queries[:6]


def search_hf_repos(query: str, limit: int = 8) -> list[dict[str, Any]]:
    """Search Hugging Face Hub for candidate model repositories matching a query."""
    log = get_logger("verify")
    clean = re.sub(r"\.(?:gguf|safetensors|ckpt|pt|pth|bin|onnx)$", "", query.strip(), flags=re.IGNORECASE)
    if not clean:
        return []
    params = urllib.parse.urlencode({"search": clean, "limit": limit, "sort": "downloads", "direction": -1})
    url = f"{HF_API_BASE}/models?{params}"
    log.debug("Searching Hugging Face Hub: %s", url)
    try:
        rows = _hf_get_json(url, timeout=15.0)
        if not isinstance(rows, list):
            return []
        out = []
        for r in rows:
            if not isinstance(r, dict):
                continue
            rid = r.get("id") or r.get("modelId")
            if not rid:
                continue
            out.append(
                {
                    "repo_id": str(rid),
                    "downloads": int(r.get("downloads") or 0),
                    "likes": int(r.get("likes") or 0),
                    "pipeline_tag": str(r.get("pipeline_tag") or ""),
                    "library_name": str(r.get("library_name") or ""),
                    "matched_files": 0,
                    "exact_size_matches": 0,
                    "match_reason": "",
                }
            )
        return out
    except Exception as exc:
        log.warning("HF repo search failed for '%s': %s", clean, exc)
        return []


def fetch_hf_tree(repo_id: str, revision: str = "main") -> list[XetPointerRemote]:
    """Fetch remote file tree with Xet / LFS SHA-256 pointer details from Hugging Face Hub."""
    log = get_logger("verify")
    enc_repo = urllib.parse.quote(repo_id.strip(), safe="/")
    enc_rev = urllib.parse.quote(revision.strip() or "main", safe="")
    url = f"{HF_API_BASE}/models/{enc_repo}/tree/{enc_rev}?recursive=true"
    log.info("Fetching HF Xet/LFS tree for %s@%s", repo_id, revision)
    rows = _hf_get_json(url, timeout=25.0)
    if not isinstance(rows, list):
        return []

    pointers: list[XetPointerRemote] = []
    for item in rows:
        if not isinstance(item, dict) or item.get("type") != "file":
            continue
        path = str(item.get("path") or "")
        lfs = item.get("lfs") if isinstance(item.get("lfs"), dict) else {}
        sha = str(lfs.get("oid") or "")
        xet = str(item.get("xetHash") or lfs.get("xetHash") or "")
        size = int(lfs.get("size") or item.get("size") or 0)
        ptr_size = int(lfs.get("pointerSize") or 0)
        oid = str(item.get("oid") or "")
        blob_url = f"https://huggingface.co/{repo_id}/blob/{revision}/{path}"
        pointers.append(
            XetPointerRemote(
                path=path,
                size=size,
                oid=oid,
                lfs_sha256=sha,
                xet_hash=xet,
                pointer_size=ptr_size,
                blob_url=blob_url,
            )
        )
    log.debug("Fetched %d remote file pointer(s) for %s", len(pointers), repo_id)
    return pointers


def _count_tree_matches(
    local_files: list[dict[str, Any]],
    pointers: list[XetPointerRemote],
) -> tuple[int, int]:
    """Count how many local files match remote pointers by filename (and exact byte size)."""
    by_name: dict[str, list[XetPointerRemote]] = {}
    for p in pointers:
        by_name.setdefault(Path(p.path).name.lower(), []).append(p)
    matched = 0
    exact_size = 0
    for lf in local_files:
        fname = str(lf.get("name") or Path(lf.get("abs_path", "")).name).lower()
        lsize = int(lf.get("size_bytes") or 0)
        cands = by_name.get(fname, [])
        if cands:
            matched += 1
            if lsize > 0 and any(c.size == lsize for c in cands):
                exact_size += 1
    return matched, exact_size


def smart_search_hf_repos(
    query: str,
    local_files: list[dict[str, Any]] | None = None,
    variant_group: str = "",
    family: str = "",
    limit: int = 8,
    probe_top: int = 5,
    revision: str = "main",
    progress_cb: ProgressCallback | None = None,
) -> tuple[list[dict[str, Any]], dict[str, list[XetPointerRemote]]]:
    """Search HF Hub using exact title + smart fallback stems and probe top repos for actual file matches."""
    local_files = local_files or []
    is_gguf = any(
        str(f.get("name") or f.get("abs_path") or "").lower().endswith(".gguf")
        for f in local_files
    ) or query.lower().endswith(".gguf")

    queries = build_search_queries(query, variant_group=variant_group, family=family, is_gguf=is_gguf)
    seen: dict[str, dict[str, Any]] = {}
    clean_target = re.sub(r"\.(?:gguf|safetensors|ckpt|pt|pth|bin|onnx)$", "", query.strip(), flags=re.IGNORECASE).lower()
    target_tokens = {t for t in re.split(r"[^a-z0-9]+", clean_target) if len(t) >= 2}

    for q_idx, q in enumerate(queries):
        if progress_cb:
            progress_cb(
                {
                    "stage": "resolving_repo",
                    "stage_index": 1,
                    "total_stages": 5,
                    "stage_label": "Searching Hugging Face Hub",
                    "detail": f'Searching HF for "{q}" ({q_idx + 1}/{len(queries)})...',
                    "percent": 4 + int((q_idx / max(len(queries), 1)) * 6),
                }
            )
        rows = search_hf_repos(q, limit=limit)
        for row in rows:
            rid = row["repo_id"]
            if rid not in seen:
                seen[rid] = row
        # If we already got a strong pool including an exact name match, stop issuing extra queries
        if len(seen) >= limit and any(r["repo_id"].split("/")[-1].lower() == clean_target for r in seen.values()):
            break

    def _title_score(c: dict[str, Any]) -> tuple[int, int, int]:
        repo_short = c["repo_id"].split("/")[-1].lower()
        exact = 1 if repo_short == clean_target else 0
        repo_tokens = {t for t in re.split(r"[^a-z0-9]+", c["repo_id"].lower()) if len(t) >= 2}
        overlap = len(target_tokens & repo_tokens)
        gguf_bonus = 2 if (is_gguf and "gguf" in c["repo_id"].lower()) else 0
        return (exact, overlap + gguf_bonus, int(c.get("downloads") or 0))

    ranked = sorted(seen.values(), key=_title_score, reverse=True)
    probed_trees: dict[str, list[XetPointerRemote]] = {}

    if local_files and probe_top > 0 and ranked:
        to_probe = ranked[:probe_top]
        for p_idx, cand in enumerate(to_probe):
            rid = cand["repo_id"]
            if progress_cb:
                progress_cb(
                    {
                        "stage": "resolving_repo",
                        "stage_index": 1,
                        "total_stages": 5,
                        "stage_label": "Matching files on Hugging Face",
                        "detail": f"Checking {rid} ({p_idx + 1}/{len(to_probe)}) for matching files...",
                        "percent": 10 + int((p_idx / max(len(to_probe), 1)) * 10),
                    }
                )
            try:
                tree = fetch_hf_tree(rid, revision=revision)
                probed_trees[rid] = tree
                m_cnt, sz_cnt = _count_tree_matches(local_files, tree)
                cand["matched_files"] = m_cnt
                cand["exact_size_matches"] = sz_cnt
                if sz_cnt > 0:
                    cand["match_reason"] = f"Exact file + size match ({sz_cnt}/{len(local_files)})"
                elif m_cnt > 0:
                    cand["match_reason"] = f"Filename match ({m_cnt}/{len(local_files)})"
                elif rid.split("/")[-1].lower() == clean_target:
                    cand["match_reason"] = "Exact repo title match"
                # Short-circuit if every local file matches exact name & byte size!
                if sz_cnt == len(local_files) and len(local_files) > 0:
                    break
            except Exception:
                continue

        # Re-sort so repos containing the actual file(s) & exact sizes always come first!
        ranked.sort(
            key=lambda c: (
                int(c.get("exact_size_matches") or 0),
                int(c.get("matched_files") or 0),
                *_title_score(c),
            ),
            reverse=True,
        )
    else:
        for cand in ranked:
            if cand["repo_id"].split("/")[-1].lower() == clean_target:
                cand["match_reason"] = "Exact repo title match"

    return ranked[: max(limit, 8)], probed_trees


def guess_local_repo_id(unit_abs_path: Path, model_name: str, vault_root: Path) -> str:
    """Try to infer a Hugging Face `org/repo` from local cache, config.json, or README.md."""
    cache = _load_hash_cache(vault_root)
    # 1. Check previously saved repo_id for this path
    unit_key = os.path.normcase(str(unit_abs_path.resolve()))
    for u_entry in cache.get("units", {}).values():
        if isinstance(u_entry, dict) and os.path.normcase(str(u_entry.get("abs_path", ""))) == unit_key:
            if u_entry.get("repo_id"):
                return str(u_entry["repo_id"])

    # 2. If directory bundle, check config.json `_name_or_path` or README.md URLs
    if unit_abs_path.is_dir():
        cfg_p = unit_abs_path / "config.json"
        if cfg_p.is_file():
            try:
                cfg = json.loads(cfg_p.read_text(encoding="utf-8", errors="ignore")[:65536])
                nop = str(cfg.get("_name_or_path") or "")
                if re.match(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$", nop):
                    return nop
            except Exception:
                pass
        readme_p = unit_abs_path / "README.md"
        if readme_p.is_file():
            try:
                txt = readme_p.read_text(encoding="utf-8", errors="ignore")[:16384]
                matches = re.findall(r"huggingface\.co/([A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+)", txt)
                for m in matches:
                    if m.split("/")[-1].lower() == model_name.lower():
                        return m
            except Exception:
                pass
    return ""


def verify_model_against_hf(
    vault_root: str | Path,
    unit_id: str,
    model_name: str,
    unit_abs_path: str | Path,
    local_files: list[dict[str, Any]],
    repo_id: str | None = None,
    revision: str = "main",
    compute_sha256: bool = True,
    remote_pointers_override: list[XetPointerRemote] | None = None,
    auto_match: bool = False,
    variant_group: str = "",
    family: str = "",
    fast_fail: bool = False,
    cancel_check: Callable[[], bool] | None = None,
    progress_cb: ProgressCallback | None = None,
) -> VerificationReport:
    """
    Compare local files against Hugging Face Xet / LFS pointer SHA-256 & sizes.
    `remote_pointers_override` is used by unit tests to inject deterministic pointers offline.
    """
    log = get_logger("verify")
    vroot = Path(vault_root).resolve()
    u_abs = Path(unit_abs_path).resolve()

    def emit(payload: dict[str, Any]) -> None:
        if progress_cb:
            progress_cb(payload)

    emit(
        {
            "stage": "resolving_repo",
            "stage_index": 1,
            "total_stages": 5,
            "stage_label": "Resolving Hugging Face repository",
            "detail": f"Looking up repo for {model_name}...",
            "percent": 2,
        }
    )

    resolved_repo = "" if auto_match else ((repo_id or "").strip() or guess_local_repo_id(u_abs, model_name, vroot))
    candidates: list[dict[str, Any]] = []
    probed_trees: dict[str, list[XetPointerRemote]] = {}

    if not resolved_repo and remote_pointers_override is None:
        candidates, probed_trees = smart_search_hf_repos(
            query=model_name,
            local_files=local_files,
            variant_group=variant_group,
            family=family,
            limit=8,
            probe_top=5,
            revision=revision,
            progress_cb=progress_cb,
        )
        if candidates:
            resolved_repo = candidates[0]["repo_id"]

    if not resolved_repo and remote_pointers_override is None:
        emit(
            {
                "stage": "done",
                "stage_index": 5,
                "total_stages": 5,
                "stage_label": "No matching repo found",
                "detail": "Try searching Hugging Face with a shorter title or entering org/repo.",
                "percent": 100,
            }
        )
        return VerificationReport(
            unit_id=unit_id,
            model_name=model_name,
            repo_id="",
            revision=revision,
            overall_status="unmatched",
            candidate_repos=candidates,
            error="Could not automatically find a matching Hugging Face repo. Try Search HF or enter an org/repo ID.",
        )

    emit(
        {
            "stage": "fetching_pointers",
            "stage_index": 2,
            "total_stages": 5,
            "stage_label": "Fetching Xet / LFS pointers from Hugging Face",
            "detail": f"Querying {resolved_repo}@{revision} file tree...",
            "repo_id": resolved_repo,
            "percent": 22,
        }
    )

    try:
        if remote_pointers_override is not None:
            pointers = remote_pointers_override
        elif resolved_repo in probed_trees:
            pointers = probed_trees[resolved_repo]
        else:
            pointers = fetch_hf_tree(resolved_repo, revision=revision)
    except urllib.error.HTTPError as exc:
        err_msg = f"Hugging Face HTTP {exc.code} for {resolved_repo}@{revision}"
        if exc.code in (401, 403):
            err_msg += " (gated/private repo — set HF_TOKEN or run `huggingface-cli login`)."
        elif exc.code == 404:
            err_msg += " (repository or revision not found)."
        log.error(err_msg)
        return VerificationReport(
            unit_id=unit_id,
            model_name=model_name,
            repo_id=resolved_repo,
            revision=revision,
            overall_status="error",
            candidate_repos=candidates or search_hf_repos(model_name, limit=6),
            error=err_msg,
        )
    except Exception as exc:
        log.error("Failed querying HF for %s: %s", resolved_repo, exc)
        return VerificationReport(
            unit_id=unit_id,
            model_name=model_name,
            repo_id=resolved_repo,
            revision=revision,
            overall_status="error",
            candidate_repos=candidates,
            error=str(exc),
        )

    emit(
        {
            "stage": "matching_files",
            "stage_index": 3,
            "total_stages": 5,
            "stage_label": "Matching local files & byte sizes",
            "detail": f"Comparing {len(local_files)} local file(s) against {len(pointers)} HF pointer(s)...",
            "repo_id": resolved_repo,
            "files_total": len(local_files),
            "percent": 30,
        }
    )

    # Index remote pointers by relative path and basename (lowercase)
    by_path: dict[str, XetPointerRemote] = {p.path.lower(): p for p in pointers}
    by_name: dict[str, list[XetPointerRemote]] = {}
    for p in pointers:
        by_name.setdefault(Path(p.path).name.lower(), []).append(p)

    # Pre-match all local files against remote pointers first so fast_fail can toss out
    # unmatched or wrong-size files immediately without spending time hashing gigabytes!
    pre_matches: list[tuple[dict[str, Any], Path, str, str, int, XetPointerRemote | None]] = []
    pre_unmatched = 0
    pre_size_mismatch = 0
    for lf in local_files:
        abs_p = Path(lf["abs_path"])
        fname = str(lf.get("name") or abs_p.name)
        rel_p = str(lf.get("rel_path") or fname)
        local_size = int(lf.get("size_bytes") or (abs_p.stat().st_size if abs_p.is_file() else 0))

        rem: XetPointerRemote | None = None
        if u_abs.is_dir():
            try:
                sub_rel = abs_p.relative_to(u_abs).as_posix().lower()
                rem = by_path.get(sub_rel)
            except ValueError:
                pass
        if rem is None:
            cands = by_name.get(fname.lower(), [])
            if len(cands) == 1:
                rem = cands[0]
            elif len(cands) > 1:
                rem = next((c for c in cands if c.size == local_size), cands[0])

        if rem is None:
            pre_unmatched += 1
        elif rem.size and local_size != rem.size:
            pre_size_mismatch += 1
        pre_matches.append((lf, abs_p, fname, rel_p, local_size, rem))

    skip_hashing_due_to_fast_fail = fast_fail and (pre_unmatched > 0 or pre_size_mismatch > 0)

    total_bytes_to_hash = sum(item[4] for item in pre_matches)
    bytes_done = 0
    cached_hits = 0
    hash_started = time.monotonic()
    last_emit = 0.0

    entries: list[FileVerificationEntry] = []
    matched_remote_paths: set[str] = set()
    matched_count = 0
    mismatch_count = 0
    unmatched_count = 0

    for idx, (_lf, abs_p, fname, rel_p, local_size, rem) in enumerate(pre_matches):
        if cancel_check and cancel_check():
            break

        local_sha = ""
        should_hash = (
            compute_sha256
            and abs_p.is_file()
            and not skip_hashing_due_to_fast_fail
            and (not fast_fail or (rem is not None and (not rem.size or rem.size == local_size)))
        )
        if should_hash:
            emit(
                {
                    "stage": "hashing",
                    "stage_index": 4,
                    "total_stages": 5,
                    "stage_label": "Computing local SHA-256 checksums",
                    "detail": f"Hashing {fname} (file {idx + 1}/{len(local_files)})...",
                    "current_file": fname,
                    "files_done": idx,
                    "files_total": len(local_files),
                    "bytes_done": bytes_done,
                    "bytes_total": total_bytes_to_hash,
                    "cached_hits": cached_hits,
                    "repo_id": resolved_repo,
                    "percent": 32 + int((bytes_done / max(total_bytes_to_hash, 1)) * 60),
                }
            )

            def _on_chunk(delta: int, was_cached: bool, _fname: str = fname, _idx: int = idx) -> None:
                nonlocal bytes_done, cached_hits, last_emit
                bytes_done += delta
                if was_cached:
                    cached_hits += 1
                now = time.monotonic()
                if was_cached or (now - last_emit) >= 0.15 or bytes_done >= total_bytes_to_hash:
                    last_emit = now
                    elapsed = max(now - hash_started, 0.001)
                    speed_bps = 0 if was_cached else int(bytes_done / elapsed)
                    pct = 32 + int((bytes_done / max(total_bytes_to_hash, 1)) * 60)
                    emit(
                        {
                            "stage": "hashing",
                            "stage_index": 4,
                            "total_stages": 5,
                            "stage_label": "Computing local SHA-256 checksums",
                            "detail": (
                                f"Loaded cached SHA-256 for {_fname} (file {_idx + 1}/{len(local_files)})"
                                if was_cached
                                else f"Hashing {_fname} (file {_idx + 1}/{len(local_files)})"
                            ),
                            "current_file": _fname,
                            "files_done": _idx + (1 if was_cached else 0),
                            "files_total": len(local_files),
                            "bytes_done": bytes_done,
                            "bytes_total": total_bytes_to_hash,
                            "speed_bps": speed_bps,
                            "cached_hits": cached_hits,
                            "repo_id": resolved_repo,
                            "percent": min(pct, 92),
                        }
                    )

            local_sha = compute_file_sha256(abs_p, vault_root=vroot, on_bytes=_on_chunk)
        else:
            cache = _load_hash_cache(vroot)
            c_ent = cache["files"].get(os.path.normcase(str(abs_p.resolve())))
            if isinstance(c_ent, dict) and c_ent.get("size") == local_size:
                local_sha = str(c_ent.get("sha256") or "")

        if rem is None:
            unmatched_count += 1
            entries.append(
                FileVerificationEntry(
                    filename=fname,
                    rel_path=rel_p,
                    abs_path=str(abs_p),
                    local_size=local_size,
                    local_sha256=local_sha,
                    status="unmatched_local",
                    message=f"File '{fname}' not found in {resolved_repo}",
                )
            )
            continue

        matched_remote_paths.add(rem.path.lower())
        expected_sha = rem.lfs_sha256.lower()

        if rem.size and local_size != rem.size:
            mismatch_count += 1
            status = "size_mismatch"
            msg = f"Size mismatch: local {local_size:,} B vs HF {rem.size:,} B"
        elif local_sha and expected_sha:
            if local_sha.lower() == expected_sha:
                matched_count += 1
                status = "verified"
                msg = "SHA-256 matches Hugging Face Xet/LFS pointer"
            else:
                mismatch_count += 1
                status = "mismatch"
                msg = "SHA-256 MISMATCH against Hugging Face pointer!"
        elif local_sha and not expected_sha:
            matched_count += 1
            status = "size_match"
            msg = "Size matches remote git file (non-LFS/Xet small file)"
        else:
            status = "size_match"
            msg = "Size matches HF pointer (run Verify SHA-256 to confirm bytes)"

        entries.append(
            FileVerificationEntry(
                filename=fname,
                rel_path=rel_p,
                abs_path=str(abs_p),
                local_size=local_size,
                local_sha256=local_sha,
                remote_path=rem.path,
                remote_size=rem.size,
                remote_sha256=rem.lfs_sha256,
                remote_xet_hash=rem.xet_hash,
                remote_oid=rem.oid,
                remote_pointer_size=rem.pointer_size,
                remote_blob_url=rem.blob_url,
                status=status,
                message=msg,
            )
        )

    emit(
        {
            "stage": "comparing",
            "stage_index": 5,
            "total_stages": 5,
            "stage_label": "Comparing digests & saving verification cache",
            "detail": f"Finalizing report for {resolved_repo}@{revision}...",
            "files_done": len(local_files),
            "files_total": len(local_files),
            "bytes_done": bytes_done if compute_sha256 else total_bytes_to_hash,
            "bytes_total": total_bytes_to_hash,
            "cached_hits": cached_hits,
            "repo_id": resolved_repo,
            "percent": 96,
        }
    )

    # Check if this is a full directory bundle that is missing any remote safetensors/weight shards
    missing_remote_count = 0
    if u_abs.is_dir():
        for p in pointers:
            ext = Path(p.path).suffix.lower()
            if ext in (".safetensors", ".bin", ".gguf", ".pt", ".pth") and p.path.lower() not in matched_remote_paths:
                missing_remote_count += 1
                entries.append(
                    FileVerificationEntry(
                        filename=Path(p.path).name,
                        rel_path=p.path,
                        abs_path="",
                        remote_path=p.path,
                        remote_size=p.size,
                        remote_sha256=p.lfs_sha256,
                        remote_xet_hash=p.xet_hash,
                        remote_oid=p.oid,
                        remote_pointer_size=p.pointer_size,
                        remote_blob_url=p.blob_url,
                        status="missing_remote",
                        message=f"Present in {resolved_repo} on HF, missing locally",
                    )
                )

    if mismatch_count > 0:
        overall = "mismatch"
    elif matched_count == len(local_files) and len(local_files) > 0 and missing_remote_count == 0:
        if all(e.status == "verified" for e in entries):
            overall = "verified"
        else:
            overall = "size_match"
    elif matched_count > 0:
        overall = "partial"
    elif all(e.status == "size_match" for e in entries) and entries:
        overall = "size_match"
    else:
        overall = "unmatched"

    report = VerificationReport(
        unit_id=unit_id,
        model_name=model_name,
        repo_id=resolved_repo,
        revision=revision,
        overall_status=overall,
        matched_count=matched_count,
        mismatch_count=mismatch_count,
        unmatched_count=unmatched_count,
        missing_remote_count=missing_remote_count,
        files=entries,
        candidate_repos=candidates,
    )

    # Persist verification status per unit in cache
    cache = _load_hash_cache(vroot)
    cache["units"][unit_id] = {
        "abs_path": str(u_abs),
        "repo_id": resolved_repo,
        "revision": revision,
        "overall_status": overall,
        "verified_at": report.verified_at,
        "matched_count": matched_count,
        "mismatch_count": mismatch_count,
    }
    _save_hash_cache(vroot, cache)
    try:
        from model_mapper.core.bento_bridge import publish_bento_event

        publish_bento_event(
            "model.verified",
            {
                "unit_id": unit_id,
                "model_name": model_name,
                "repo_id": resolved_repo,
                "revision": revision,
                "overall_status": overall,
                "matched_count": matched_count,
                "mismatch_count": mismatch_count,
                "unmatched_count": unmatched_count,
                "missing_remote_count": missing_remote_count,
                "sha256_sample": next((e.local_sha256 for e in entries if e.local_sha256), ""),
            },
        )
    except Exception:
        pass
    log.info(
        "Verification for %s vs %s: %s (matched=%d, mismatch=%d, unmatched=%d, missing=%d)",
        model_name,
        resolved_repo,
        overall.upper(),
        matched_count,
        mismatch_count,
        unmatched_count,
        missing_remote_count,
    )
    emit(
        {
            "stage": "done",
            "stage_index": 5,
            "total_stages": 5,
            "stage_label": "Verification complete",
            "detail": f"Result: {overall.upper()}",
            "files_done": len(local_files),
            "files_total": len(local_files),
            "bytes_done": bytes_done if compute_sha256 else total_bytes_to_hash,
            "bytes_total": total_bytes_to_hash,
            "cached_hits": cached_hits,
            "repo_id": resolved_repo,
            "percent": 100,
        }
    )
    return report


def _prune_old_verify_jobs(max_age_seconds: float = 600.0) -> None:
    now = time.monotonic()
    stale = [
        jid
        for jid, job in _VERIFY_JOBS.items()
        if job.get("status") in ("done", "error") and (now - float(job.get("_finished_mono", now))) > max_age_seconds
    ]
    for jid in stale:
        _VERIFY_JOBS.pop(jid, None)


def start_verify_job(
    vault_root: str | Path,
    unit_id: str,
    model_name: str,
    unit_abs_path: str | Path,
    local_files: list[dict[str, Any]],
    repo_id: str | None = None,
    revision: str = "main",
    compute_sha256: bool = True,
    auto_match: bool = False,
    variant_group: str = "",
    family: str = "",
    remote_pointers_override: list[XetPointerRemote] | None = None,
) -> str:
    """Launch verification on a background thread and return a job_id for live progress polling."""
    job_id = f"ver_{uuid.uuid4().hex[:10]}"
    initial: dict[str, Any] = {
        "job_id": job_id,
        "status": "running",
        "stage": "resolving_repo",
        "stage_index": 1,
        "total_stages": 5,
        "stage_label": "Starting verification...",
        "detail": f"Preparing {model_name}...",
        "current_file": "",
        "files_done": 0,
        "files_total": len(local_files),
        "bytes_done": 0,
        "bytes_total": sum(int(f.get("size_bytes") or 0) for f in local_files),
        "speed_bps": 0,
        "cached_hits": 0,
        "percent": 1,
        "repo_id": (repo_id or "").strip(),
        "compute_sha256": compute_sha256,
        "report": None,
        "error": "",
    }
    with _VERIFY_JOBS_LOCK:
        _prune_old_verify_jobs()
        _VERIFY_JOBS[job_id] = initial

    def _update(patch: dict[str, Any]) -> None:
        with _VERIFY_JOBS_LOCK:
            job = _VERIFY_JOBS.get(job_id)
            if job is not None:
                job.update(patch)

    def _worker() -> None:
        try:
            report = verify_model_against_hf(
                vault_root=vault_root,
                unit_id=unit_id,
                model_name=model_name,
                unit_abs_path=unit_abs_path,
                local_files=local_files,
                repo_id=repo_id,
                revision=revision,
                compute_sha256=compute_sha256,
                auto_match=auto_match,
                variant_group=variant_group,
                family=family,
                remote_pointers_override=remote_pointers_override,
                progress_cb=_update,
            )
            with _VERIFY_JOBS_LOCK:
                job = _VERIFY_JOBS.get(job_id)
                if job is not None:
                    job["status"] = "done"
                    job["stage"] = "done"
                    job["percent"] = 100
                    job["repo_id"] = report.repo_id
                    job["report"] = report.model_dump(mode="json")
                    job["_finished_mono"] = time.monotonic()
        except Exception as exc:
            with _VERIFY_JOBS_LOCK:
                job = _VERIFY_JOBS.get(job_id)
                if job is not None:
                    job["status"] = "error"
                    job["stage"] = "error"
                    job["error"] = str(exc)
                    job["detail"] = str(exc)
                    job["_finished_mono"] = time.monotonic()

    t = threading.Thread(target=_worker, name=f"verify-{job_id}", daemon=True)
    t.start()
    return job_id


def get_verify_job(job_id: str) -> dict[str, Any] | None:
    with _VERIFY_JOBS_LOCK:
        job = _VERIFY_JOBS.get(job_id)
        if job is None:
            return None
        return {k: v for k, v in job.items() if not k.startswith("_")}


def cancel_verify_job(job_id: str) -> bool:
    with _VERIFY_JOBS_LOCK:
        job = _VERIFY_JOBS.get(job_id)
        if job is None:
            return False
        job["_cancelled"] = True
        job["cancelled"] = True
        return True


def start_bulk_verify_job(
    vault_root: str | Path,
    units: list[dict[str, Any]],
    skip_verified: bool = True,
    remote_pointers_map: dict[str, list[XetPointerRemote]] | None = None,
) -> str:
    """Bulk-validate vault models with fast-fail (skips hashing on unmatched/wrong-size models)."""
    job_id = f"bver_{uuid.uuid4().hex[:10]}"
    initial: dict[str, Any] = {
        "job_id": job_id,
        "kind": "bulk",
        "status": "running",
        "cancelled": False,
        "stage": "resolving_repo",
        "stage_index": 1,
        "total_stages": 5,
        "stage_label": "Starting bulk SHA-256 validation...",
        "detail": f"Queued {len(units)} model(s)...",
        "current_model": "",
        "current_unit_id": "",
        "current_file": "",
        "models_done": 0,
        "models_total": len(units),
        "bytes_done": 0,
        "bytes_total": 0,
        "speed_bps": 0,
        "percent": 0,
        "passed": [],
        "failed": [],
        "skipped": [],
        "error": "",
    }
    with _VERIFY_JOBS_LOCK:
        _prune_old_verify_jobs()
        _VERIFY_JOBS[job_id] = initial

    def _is_cancelled() -> bool:
        with _VERIFY_JOBS_LOCK:
            job = _VERIFY_JOBS.get(job_id)
            return bool(job and job.get("_cancelled"))

    def _update(patch: dict[str, Any]) -> None:
        with _VERIFY_JOBS_LOCK:
            job = _VERIFY_JOBS.get(job_id)
            if job is not None:
                job.update(patch)

    def _worker() -> None:
        log = get_logger("verify")
        total = max(len(units), 1)
        passed: list[dict[str, Any]] = []
        failed: list[dict[str, Any]] = []
        skipped: list[dict[str, Any]] = []

        try:
            for idx, u in enumerate(units):
                if _is_cancelled():
                    log.info("Bulk verification cancelled after %d/%d models", idx, len(units))
                    break

                uid = str(u["id"])
                uname = str(u["name"])
                base_pct = int((idx / total) * 100)
                span_pct = max(1, int(100 / total))

                if skip_verified and u.get("verification_status") == "verified":
                    skipped.append(
                        {
                            "unit_id": uid,
                            "model_name": uname,
                            "family": u.get("family", ""),
                            "quant": u.get("quant", ""),
                            "size_bytes": int(u.get("size_bytes") or 0),
                            "repo_id": u.get("verified_repo_id", ""),
                            "status": "verified",
                            "reason": "Already SHA-256 verified (cached)",
                        }
                    )
                    _update(
                        {
                            "models_done": idx + 1,
                            "current_model": uname,
                            "current_unit_id": uid,
                            "stage_label": "Skipping verified model",
                            "detail": f"{uname} already verified",
                            "percent": min(99, int(((idx + 1) / total) * 100)),
                            "skipped": list(skipped),
                        }
                    )
                    continue

                def _item_progress(
                    p: dict[str, Any],
                    _idx: int = idx,
                    _uname: str = uname,
                    _uid: str = uid,
                    _base: int = base_pct,
                    _span: int = span_pct,
                ) -> None:
                    sub_pct = int(p.get("percent") or 0)
                    overall_pct = min(99, _base + int((sub_pct / 100.0) * _span))
                    _update(
                        {
                            "current_model": _uname,
                            "current_unit_id": _uid,
                            "stage": p.get("stage", "resolving_repo"),
                            "stage_index": p.get("stage_index", 1),
                            "stage_label": p.get("stage_label", ""),
                            "detail": f"[{_idx + 1}/{len(units)}] {_uname}: {p.get('detail', '')}",
                            "current_file": p.get("current_file", ""),
                            "bytes_done": p.get("bytes_done", 0),
                            "bytes_total": p.get("bytes_total", 0),
                            "speed_bps": p.get("speed_bps", 0),
                            "percent": overall_pct,
                        }
                    )

                override_ptrs = (remote_pointers_map or {}).get(uid)
                rep = verify_model_against_hf(
                    vault_root=vault_root,
                    unit_id=uid,
                    model_name=uname,
                    unit_abs_path=u["abs_path"],
                    local_files=u.get("files", []),
                    repo_id=u.get("verified_repo_id") or None,
                    compute_sha256=True,
                    fast_fail=True,
                    variant_group=u.get("variant_group", ""),
                    family=u.get("family", ""),
                    remote_pointers_override=override_ptrs,
                    cancel_check=_is_cancelled,
                    progress_cb=_item_progress,
                )

                summary_row = {
                    "unit_id": uid,
                    "model_name": uname,
                    "rel_path": u.get("rel_path", ""),
                    "abs_path": u.get("abs_path", ""),
                    "family": u.get("family", ""),
                    "variant_group": u.get("variant_group", ""),
                    "quant": u.get("quant", ""),
                    "is_bundle": bool(u.get("is_bundle", False)),
                    "size_bytes": int(u.get("size_bytes") or 0),
                    "repo_id": rep.repo_id,
                    "status": rep.overall_status,
                    "matched_count": rep.matched_count,
                    "mismatch_count": rep.mismatch_count,
                    "unmatched_count": rep.unmatched_count,
                    "missing_remote_count": rep.missing_remote_count,
                    "candidate_repos": rep.candidate_repos,
                    "reason": (
                        rep.error
                        or (
                            f"SHA-256 mismatch on {rep.mismatch_count} file(s)"
                            if rep.overall_status == "mismatch"
                            else f"{rep.unmatched_count} file(s) not found in {rep.repo_id or 'HF repo'}"
                            if rep.overall_status == "unmatched"
                            else f"Verified against {rep.repo_id}"
                            if rep.overall_status == "verified"
                            else f"Status: {rep.overall_status}"
                        )
                    ),
                }

                if rep.overall_status == "verified":
                    passed.append(summary_row)
                else:
                    failed.append(summary_row)

                _update(
                    {
                        "models_done": idx + 1,
                        "passed": list(passed),
                        "failed": list(failed),
                        "skipped": list(skipped),
                        "percent": min(99, int(((idx + 1) / total) * 100)),
                    }
                )

            with _VERIFY_JOBS_LOCK:
                job = _VERIFY_JOBS.get(job_id)
                if job is not None:
                    job["status"] = "done"
                    job["stage"] = "done"
                    job["stage_label"] = (
                        "Bulk validation cancelled (partial report ready)"
                        if job.get("_cancelled")
                        else "Bulk validation complete"
                    )
                    job["detail"] = f"{len(passed)} passed · {len(failed)} failed · {len(skipped)} skipped"
                    job["percent"] = 100
                    job["passed"] = passed
                    job["failed"] = failed
                    job["skipped"] = skipped
                    job["_finished_mono"] = time.monotonic()
        except Exception as exc:
            with _VERIFY_JOBS_LOCK:
                job = _VERIFY_JOBS.get(job_id)
                if job is not None:
                    job["status"] = "error"
                    job["stage"] = "error"
                    job["error"] = str(exc)
                    job["detail"] = str(exc)
                    job["_finished_mono"] = time.monotonic()

    t = threading.Thread(target=_worker, name=f"bulk-verify-{job_id}", daemon=True)
    t.start()
    return job_id


def _quarantine_dir(vault_root: str | Path) -> Path:
    return Path(vault_root).resolve() / QUARANTINE_DIRNAME


def _load_quarantine_index(vault_root: str | Path) -> list[dict[str, Any]]:
    idx_path = _quarantine_dir(vault_root) / QUARANTINE_INDEX_FILENAME
    if not idx_path.is_file():
        return []
    try:
        data = json.loads(idx_path.read_text(encoding="utf-8"))
        return data if isinstance(data, list) else []
    except Exception:
        return []


def _save_quarantine_index(vault_root: str | Path, records: list[dict[str, Any]]) -> None:
    qdir = _quarantine_dir(vault_root)
    qdir.mkdir(parents=True, exist_ok=True)
    (qdir / QUARANTINE_INDEX_FILENAME).write_text(json.dumps(records, indent=2), encoding="utf-8")


def list_quarantined_models(vault_root: str | Path) -> list[dict[str, Any]]:
    """Return quarantined model records whose files still exist in `.quarantine/`."""
    qdir = _quarantine_dir(vault_root)
    records = _load_quarantine_index(vault_root)
    out: list[dict[str, Any]] = []
    for rec in records:
        q_abs = qdir / rec.get("quarantine_rel_path", "")
        if q_abs.exists():
            out.append({**rec, "abs_path": str(q_abs)})
    return out


def quarantine_vault_units(
    vault_root: str | Path,
    manifest: Any,
    state: Any,
    units: list[dict[str, Any]],
    reasons: dict[str, str] | None = None,
) -> list[dict[str, Any]]:
    """Safely isolate questionable/failed models into `<vault>/.quarantine/` with a Restore Point."""
    from model_mapper.config.store import save_state
    from model_mapper.core.ntfs import is_readonly, normalize_win_path, remove_link_safely, set_readonly
    from model_mapper.core.restore import UndoOperation, create_restore_point, save_restore_point

    log = get_logger("verify")
    vroot = Path(vault_root).resolve()
    qdir = _quarantine_dir(vroot)
    qdir.mkdir(parents=True, exist_ok=True)
    reasons = reasons or {}

    rp = None
    if units:
        rp = create_restore_point(
            vault_root=vroot,
            trigger="quarantine",
            label=f"Before Quarantine ({len(units)} model{'s' if len(units) != 1 else ''})",
            manifest=manifest,
        )

    records = _load_quarantine_index(vroot)
    results: list[dict[str, Any]] = []
    state_dirty = False

    for u in units:
        uid = str(u["id"])
        uname = str(u["name"])
        src = Path(u["abs_path"]).resolve()
        rel_path = str(u.get("rel_path") or src.name).replace("\\", "/")
        is_bundle = bool(u.get("is_bundle", src.is_dir()))
        dst = qdir / rel_path

        try:
            if not src.exists():
                results.append({"unit_id": uid, "model_name": uname, "success": False, "message": "Source not found"})
                continue
            dst.parent.mkdir(parents=True, exist_ok=True)
            if dst.exists():
                stem = dst.stem
                suf = dst.suffix
                i = 1
                while dst.exists():
                    dst = dst.with_name(f"{stem}_{i}{suf}")
                    i += 1

            # Remove active managed links pointing to this quarantined source so apps don't load it
            src_norm = os.path.normcase(normalize_win_path(src))
            removed_keys = []
            for k, entry in list(state.entries.items()):
                if entry.link_kind in ("config", "env"):
                    continue
                esrc = os.path.normcase(normalize_win_path(entry.source))
                if esrc == src_norm or esrc.startswith(src_norm + os.sep):
                    remove_link_safely(entry.target, preserve_source_readonly=entry.source)
                    removed_keys.append(k)
            for k in removed_keys:
                state.entries.pop(k, None)
                state_dirty = True

            # Temporarily unlock read-only if single file, then move into .quarantine/
            was_ro = is_readonly(src) if src.is_file() else False
            if was_ro:
                set_readonly(src, False)
            os.replace(src, dst)
            if was_ro and dst.is_file():
                set_readonly(dst, True)

            q_rel = dst.relative_to(qdir).as_posix()
            rec = {
                "unit_id": uid,
                "model_name": uname,
                "original_rel_path": rel_path,
                "quarantine_rel_path": q_rel,
                "is_bundle": is_bundle,
                "size_bytes": int(u.get("size_bytes") or 0),
                "family": u.get("family", ""),
                "variant_group": u.get("variant_group", ""),
                "quant": u.get("quant", ""),
                "reason": reasons.get(uid, "Failed SHA-256 verification"),
                "quarantined_at": datetime.now(UTC).isoformat(),
            }
            records = [r for r in records if r.get("quarantine_rel_path") != q_rel]
            records.append(rec)

            if rp is not None:
                rp.undo_ops.append(
                    UndoOperation(
                        op="move_back",
                        source=normalize_win_path(dst),
                        target=normalize_win_path(src),
                        is_bundle=is_bundle,
                        note=f"Restore quarantined model {uname} to {rel_path}",
                    )
                )

            log.warning("Quarantined %s -> .quarantine/%s (unlinked %d target(s))", uname, q_rel, len(removed_keys))
            results.append(
                {
                    "unit_id": uid,
                    "model_name": uname,
                    "quarantine_rel_path": q_rel,
                    "unlinked_count": len(removed_keys),
                    "success": True,
                    "message": f"Quarantined to .quarantine/{q_rel}",
                }
            )
        except Exception as exc:
            log.error("Failed to quarantine %s: %s", uname, exc)
            results.append({"unit_id": uid, "model_name": uname, "success": False, "message": str(exc)})

    _save_quarantine_index(vroot, records)
    if state_dirty:
        save_state(vroot, state)
    if rp is not None:
        save_restore_point(rp)
    return results


def restore_quarantined_model(vault_root: str | Path, quarantine_rel_path: str) -> dict[str, Any]:
    """Move a quarantined model back to its original location in the vault."""
    from model_mapper.core.ntfs import is_readonly, set_readonly

    vroot = Path(vault_root).resolve()
    qdir = _quarantine_dir(vroot)
    records = _load_quarantine_index(vroot)
    rec = next((r for r in records if r.get("quarantine_rel_path") == quarantine_rel_path), None)
    src = (qdir / quarantine_rel_path).resolve()
    if not str(src).lower().startswith(str(qdir).lower()):
        raise ValueError("Invalid quarantine path")
    if not src.exists():
        raise FileNotFoundError(f"Quarantined model not found: {quarantine_rel_path}")

    orig_rel = rec["original_rel_path"] if rec else quarantine_rel_path
    dst = (vroot / orig_rel).resolve()
    dst.parent.mkdir(parents=True, exist_ok=True)
    if dst.exists():
        raise FileExistsError(f"Destination already exists in vault: {orig_rel}")

    was_ro = is_readonly(src) if src.is_file() else False
    if was_ro:
        set_readonly(src, False)
    os.replace(src, dst)
    if was_ro and dst.is_file():
        set_readonly(dst, True)

    records = [r for r in records if r.get("quarantine_rel_path") != quarantine_rel_path]
    _save_quarantine_index(vroot, records)
    return {
        "restored": True,
        "original_rel_path": orig_rel,
        "abs_path": str(dst),
    }


def delete_quarantined_model(vault_root: str | Path, quarantine_rel_path: str) -> dict[str, Any]:
    """Permanently delete a quarantined model file or folder after testing its replacement."""
    from model_mapper.core.ntfs import set_readonly

    log = get_logger("verify")
    vroot = Path(vault_root).resolve()
    qdir = _quarantine_dir(vroot)
    src = (qdir / quarantine_rel_path).resolve()
    if not str(src).lower().startswith(str(qdir).lower()) or src == qdir:
        raise ValueError("Invalid quarantine path")
    if not src.exists():
        raise FileNotFoundError(f"Quarantined model not found: {quarantine_rel_path}")

    freed = 0
    if src.is_dir():
        for dp, _, fns in os.walk(src):
            for fn in fns:
                fp = os.path.join(dp, fn)
                try:
                    freed += os.path.getsize(fp)
                except OSError:
                    pass
                set_readonly(fp, False)
        shutil.rmtree(src)
    else:
        try:
            freed = src.stat().st_size
        except OSError:
            freed = 0
        set_readonly(src, False)
        src.unlink()

    # Prune empty parent directories inside .quarantine/
    cur = src.parent
    while cur != qdir and str(cur).lower().startswith(str(qdir).lower()):
        try:
            if not any(cur.iterdir()):
                cur.rmdir()
                cur = cur.parent
            else:
                break
        except OSError:
            break

    records = [
        r for r in _load_quarantine_index(vroot)
        if r.get("quarantine_rel_path") != quarantine_rel_path
    ]
    _save_quarantine_index(vroot, records)
    log.info("Permanently deleted quarantined model %s (%d bytes freed)", quarantine_rel_path, freed)
    return {
        "deleted": True,
        "quarantine_rel_path": quarantine_rel_path,
        "freed_bytes": freed,
    }


def list_hf_repo_weight_files(repo_id: str, revision: str = "main") -> list[dict[str, Any]]:
    """Return weight files in a Hugging Face repo with exact size, SHA-256, Xet hash, and download URL."""
    weight_exts = {".safetensors", ".gguf", ".ggml", ".ckpt", ".pt", ".pth", ".bin", ".onnx"}
    pointers = fetch_hf_tree(repo_id, revision=revision)
    out: list[dict[str, Any]] = []
    for p in pointers:
        ext = Path(p.path).suffix.lower()
        if ext not in weight_exts:
            continue
        enc_path = urllib.parse.quote(p.path, safe="/")
        resolve_url = f"https://huggingface.co/{repo_id}/resolve/{revision}/{enc_path}"
        out.append(
            {
                "path": p.path,
                "filename": Path(p.path).name,
                "size": p.size,
                "lfs_sha256": p.lfs_sha256,
                "xet_hash": p.xet_hash,
                "oid": p.oid,
                "pointer_size": p.pointer_size,
                "blob_url": p.blob_url,
                "resolve_url": resolve_url,
            }
        )
    out.sort(key=lambda x: (-int(x["size"]), x["path"].lower()))
    return out


def _download_hf_file_verified(
    url: str,
    tmp_path: Path,
    expected_size: int = 0,
    expected_sha256: str = "",
    chunk_size: int = 4 * 1024 * 1024,
    cancel_check: Callable[[], bool] | None = None,
    on_progress: Callable[[int, int, int], None] | None = None,
    stream_opener: Callable[[str], Any] | None = None,
) -> tuple[str, int]:
    """Stream-download a file from HF while hashing SHA-256 on the fly and validating size + digest."""
    tmp_path.parent.mkdir(parents=True, exist_ok=True)
    headers = {"User-Agent": "model-mapper/0.1.0"}
    tok = _get_hf_token()
    if tok:
        headers["Authorization"] = f"Bearer {tok}"

    h = hashlib.sha256()
    bytes_done = 0
    started = time.monotonic()
    last_emit = 0.0

    try:
        if stream_opener is not None:
            cm = stream_opener(url)
        else:
            req = urllib.request.Request(url, headers=headers)
            cm = urllib.request.urlopen(req, timeout=60.0)

        with cm as resp:
            content_len = expected_size
            if content_len <= 0:
                hdr_len = getattr(resp, "headers", None)
                if hdr_len is not None:
                    try:
                        content_len = int(hdr_len.get("Content-Length") or 0)
                    except (TypeError, ValueError):
                        content_len = 0

            with tmp_path.open("wb") as out_f:
                while True:
                    if cancel_check and cancel_check():
                        raise RuntimeError("Download cancelled by user")
                    buf = resp.read(chunk_size)
                    if not buf:
                        break
                    out_f.write(buf)
                    h.update(buf)
                    bytes_done += len(buf)
                    now = time.monotonic()
                    if on_progress and ((now - last_emit) >= 0.18 or (content_len > 0 and bytes_done >= content_len)):
                        last_emit = now
                        speed = int(bytes_done / max(now - started, 0.001))
                        on_progress(bytes_done, max(content_len, bytes_done), speed)
    except Exception:
        tmp_path.unlink(missing_ok=True)
        raise

    digest = h.hexdigest()
    if expected_size > 0 and bytes_done != expected_size:
        tmp_path.unlink(missing_ok=True)
        raise ValueError(f"Downloaded size mismatch: got {bytes_done:,} B, expected {expected_size:,} B")
    if expected_sha256 and digest.lower() != expected_sha256.lower():
        tmp_path.unlink(missing_ok=True)
        raise ValueError(
            f"Downloaded SHA-256 mismatch: got {digest[:16]}..., expected {expected_sha256[:16]}..."
        )
    return digest, bytes_done


def replace_unit_from_hf(
    vault_root: str | Path,
    manifest: Any,
    state: Any,
    unit: dict[str, Any],
    repo_id: str,
    remote_paths: list[str],
    revision: str = "main",
    keep_original_filename: bool = False,
    remote_pointers_override: list[XetPointerRemote] | None = None,
    stream_opener: Callable[[str], Any] | None = None,
    cancel_check: Callable[[], bool] | None = None,
    progress_cb: ProgressCallback | None = None,
) -> dict[str, Any]:
    """Download verified file(s) from HF, quarantine the old model, install in place, and preserve links & node mappings."""
    from model_mapper.config.store import normalize_key, save_manifest, save_state
    from model_mapper.core.ntfs import (
        create_hardlink,
        create_junction,
        create_symlink,
        get_file_index,
        is_readonly,
        is_same_drive,
        normalize_win_path,
        remove_link_safely,
        set_readonly,
    )
    from model_mapper.core.restore import UndoOperation, create_restore_point, save_restore_point

    log = get_logger("verify")
    vroot = Path(vault_root).resolve()
    old_abs = Path(unit["abs_path"]).resolve()
    old_rel = str(unit.get("rel_path") or old_abs.name).replace("\\", "/")
    old_name = str(unit.get("name") or old_abs.name)
    is_bundle = bool(unit.get("is_bundle", old_abs.is_dir()))
    uid = str(unit["id"])

    def emit(patch: dict[str, Any]) -> None:
        if progress_cb:
            progress_cb(patch)

    emit(
        {
            "stage": "fetching_pointers",
            "stage_index": 1,
            "total_stages": 5,
            "stage_label": "Fetching Hugging Face pointer metadata",
            "detail": f"Reading {repo_id}@{revision} pointer details...",
            "percent": 4,
        }
    )

    pointers = (
        remote_pointers_override
        if remote_pointers_override is not None
        else fetch_hf_tree(repo_id, revision=revision)
    )
    ptr_by_path = {p.path.lower(): p for p in pointers}
    selected_ptrs: list[XetPointerRemote] = []
    for rp_str in remote_paths:
        p = ptr_by_path.get(rp_str.lower())
        if p is None:
            raise FileNotFoundError(f"Remote file '{rp_str}' not found in {repo_id}@{revision}")
        selected_ptrs.append(p)
    if not selected_ptrs:
        raise ValueError("No remote files selected for download")

    total_dl_bytes = sum(p.size for p in selected_ptrs)
    downloaded_so_far = 0
    staged_files: list[tuple[XetPointerRemote, Path, str, int]] = []
    stage_dir = (old_abs.parent if not is_bundle else old_abs.parent) / f".mm_stage_{uuid.uuid4().hex[:8]}"

    try:
        # Stage 2: Download & hash on the fly BEFORE touching the existing file
        for f_idx, ptr in enumerate(selected_ptrs):
            enc_path = urllib.parse.quote(ptr.path, safe="/")
            url = f"https://huggingface.co/{repo_id}/resolve/{revision}/{enc_path}"
            tmp_target = stage_dir / (ptr.path if is_bundle else Path(ptr.path).name)
            fname = Path(ptr.path).name

            emit(
                {
                    "stage": "downloading",
                    "stage_index": 2,
                    "total_stages": 5,
                    "stage_label": "Downloading verified file from Hugging Face",
                    "detail": f"Downloading {fname} ({f_idx + 1}/{len(selected_ptrs)})...",
                    "current_file": fname,
                    "files_done": f_idx,
                    "files_total": len(selected_ptrs),
                    "bytes_done": downloaded_so_far,
                    "bytes_total": total_dl_bytes,
                    "percent": 8 + int((downloaded_so_far / max(total_dl_bytes, 1)) * 72),
                }
            )

            def _on_dl(
                cur_b: int,
                cur_tot: int,
                spd: int,
                _base: int = downloaded_so_far,
                _fname: str = fname,
                _idx: int = f_idx,
            ) -> None:
                agg_done = _base + cur_b
                agg_tot = max(total_dl_bytes, agg_done, cur_tot)
                pct = 8 + int((agg_done / max(agg_tot, 1)) * 72)
                emit(
                    {
                        "stage": "downloading",
                        "stage_index": 2,
                        "total_stages": 5,
                        "stage_label": "Downloading verified file from Hugging Face",
                        "detail": f"Downloading {_fname} ({_idx + 1}/{len(selected_ptrs)})",
                        "current_file": _fname,
                        "files_done": _idx,
                        "files_total": len(selected_ptrs),
                        "bytes_done": agg_done,
                        "bytes_total": agg_tot,
                        "speed_bps": spd,
                        "percent": min(pct, 80),
                    }
                )

            digest, actual_bytes = _download_hf_file_verified(
                url=url,
                tmp_path=tmp_target,
                expected_size=ptr.size,
                expected_sha256=ptr.lfs_sha256,
                cancel_check=cancel_check,
                on_progress=_on_dl,
                stream_opener=stream_opener,
            )
            downloaded_so_far += actual_bytes
            staged_files.append((ptr, tmp_target, digest, actual_bytes))

        emit(
            {
                "stage": "verifying_download",
                "stage_index": 3,
                "total_stages": 5,
                "stage_label": "SHA-256 verified — quarantining old model",
                "detail": f"Moving {old_name} into .quarantine/ (Restore Point saved)...",
                "bytes_done": downloaded_so_far,
                "bytes_total": max(total_dl_bytes, downloaded_so_far),
                "percent": 85,
            }
        )

        # Snapshot existing managed links & explicit node mappings pointing to old_abs BEFORE quarantining
        old_norm = os.path.normcase(normalize_win_path(old_abs))
        affected_entries = [
            (k, entry)
            for k, entry in list(state.entries.items())
            if entry.link_kind not in ("config", "env")
            and (
                os.path.normcase(normalize_win_path(entry.source)) == old_norm
                or os.path.normcase(normalize_win_path(entry.source)).startswith(old_norm + os.sep)
            )
        ]

        rp = create_restore_point(
            vault_root=vroot,
            trigger="replace",
            label=f"Before HF Replace ({old_name} <- {repo_id})",
            manifest=manifest,
        )

        # Move old model into .quarantine/
        qdir = _quarantine_dir(vroot)
        qdir.mkdir(parents=True, exist_ok=True)
        q_dst = qdir / old_rel
        q_dst.parent.mkdir(parents=True, exist_ok=True)
        if q_dst.exists():
            stem, suf = q_dst.stem, q_dst.suffix
            idx = 1
            while q_dst.exists():
                q_dst = q_dst.with_name(f"{stem}_{idx}{suf}")
                idx += 1

        if old_abs.exists():
            was_ro = is_readonly(old_abs) if old_abs.is_file() else False
            if was_ro:
                set_readonly(old_abs, False)
            os.replace(old_abs, q_dst)
            if was_ro and q_dst.is_file():
                set_readonly(q_dst, True)

        q_rel = q_dst.relative_to(qdir).as_posix()

        emit(
            {
                "stage": "installing_new",
                "stage_index": 4,
                "total_stages": 5,
                "stage_label": "Installing verified replacement & updating Hard Links",
                "detail": f"Placing verified file into vault & refreshing {len(affected_entries)} link(s)...",
                "percent": 92,
            }
        )

        # Place new verified model in the exact vault location
        if not is_bundle and len(staged_files) == 1:
            ptr0, tmp_p0, digest0, _sz0 = staged_files[0]
            new_filename = old_abs.name if keep_original_filename else Path(ptr0.path).name
            new_abs = old_abs.parent / new_filename
            if new_abs.exists():
                set_readonly(new_abs, False)
                new_abs.unlink()
            os.replace(tmp_p0, new_abs)
            if manifest.vault.protect_readonly:
                set_readonly(new_abs, True)
            installed_hashes = [(new_abs, digest0)]
        else:
            new_abs = old_abs
            new_abs.mkdir(parents=True, exist_ok=True)
            installed_hashes = []
            for ptr_i, tmp_pi, digest_i, _szi in staged_files:
                dest_i = new_abs / ptr_i.path
                dest_i.parent.mkdir(parents=True, exist_ok=True)
                if dest_i.exists():
                    set_readonly(dest_i, False)
                    dest_i.unlink()
                os.replace(tmp_pi, dest_i)
                if manifest.vault.protect_readonly:
                    set_readonly(dest_i, True)
                installed_hashes.append((dest_i, digest_i))

        new_rel = new_abs.relative_to(vroot).as_posix()

        # Maintain Node Map / explicit mappings pointing to the old path
        manifest_dirty = False
        for m in manifest.mappings:
            m_src = Path(m.source)
            m_abs = m_src if m_src.is_absolute() else (vroot / m_src)
            if os.path.normcase(normalize_win_path(m_abs)) == old_norm:
                m.source = new_rel
                manifest_dirty = True

        # Re-link every connected app Hard Link / Symlink / Junction to point to the NEW verified master inode!
        relinked_count = 0
        state_dirty = False
        for k, entry in affected_entries:
            target_p = Path(entry.target)
            # If the filename changed for a single-file link, preserve target path if keep_original_filename,
            # otherwise keep the app target path updated cleanly to point at new_abs!
            remove_link_safely(target_p, preserve_source_readonly=q_dst if q_dst.is_file() else None)
            if is_bundle:
                create_junction(new_abs, target_p)
                entry.link_kind = "junction"
                entry.source = normalize_win_path(new_abs)
                entry.file_index = None
            else:
                if is_same_drive(new_abs, target_p):
                    create_hardlink(new_abs, target_p)
                    entry.link_kind = "hardlink"
                else:
                    create_symlink(new_abs, target_p, is_dir=False)
                    entry.link_kind = "symlink"
                entry.source = normalize_win_path(new_abs)
                entry.file_index = get_file_index(new_abs)
            entry.updated_at = datetime.now(UTC).isoformat()
            state.entries[normalize_key(target_p)] = entry
            relinked_count += 1
            state_dirty = True

        # Record old file in .quarantine-index.json so user can test new model and delete old when ready
        q_records = _load_quarantine_index(vroot)
        q_records = [r for r in q_records if r.get("quarantine_rel_path") != q_rel]
        q_records.append(
            {
                "unit_id": uid,
                "model_name": old_name,
                "original_rel_path": old_rel,
                "quarantine_rel_path": q_rel,
                "replaced_by_rel_path": new_rel,
                "replaced_from_repo": repo_id,
                "is_bundle": is_bundle,
                "size_bytes": int(unit.get("size_bytes") or 0),
                "family": unit.get("family", ""),
                "variant_group": unit.get("variant_group", ""),
                "quant": unit.get("quant", ""),
                "reason": f"Replaced with verified download from {repo_id}",
                "quarantined_at": datetime.now(UTC).isoformat(),
            }
        )
        _save_quarantine_index(vroot, q_records)

        # Pre-populate hash cache + verified unit status so SHA-256 column turns GREEN immediately!
        cache = _load_hash_cache(vroot)
        now_iso = datetime.now(UTC).isoformat()
        for fp, dig in installed_hashes:
            st_f = fp.stat()
            cache["files"][os.path.normcase(str(fp.resolve()))] = {
                "size": st_f.st_size,
                "mtime_ns": st_f.st_mtime_ns,
                "sha256": dig,
                "computed_at": now_iso,
            }
        cache["units"][new_rel] = {
            "abs_path": str(new_abs.resolve()),
            "repo_id": repo_id,
            "revision": revision,
            "overall_status": "verified",
            "verified_at": now_iso,
            "matched_count": len(installed_hashes),
            "mismatch_count": 0,
        }
        _save_hash_cache(vroot, cache)

        rp.undo_ops.append(
            UndoOperation(
                op="move_back",
                source=normalize_win_path(q_dst),
                target=normalize_win_path(old_abs),
                is_bundle=is_bundle,
                note=f"Restore quarantined original {old_name}",
            )
        )
        save_restore_point(rp)
        if manifest_dirty:
            save_manifest(manifest)
        if state_dirty:
            save_state(vroot, state)

        log.info(
            "Replaced %s with verified %s from %s (quarantined old -> .quarantine/%s, relinked %d target(s))",
            old_rel,
            new_rel,
            repo_id,
            q_rel,
            relinked_count,
        )
        emit(
            {
                "stage": "done",
                "stage_index": 5,
                "total_stages": 5,
                "stage_label": "Replacement complete & SHA-256 verified",
                "detail": f"Installed {new_rel}, quarantined old copy, relinked {relinked_count} app link(s).",
                "bytes_done": downloaded_so_far,
                "bytes_total": max(total_dl_bytes, downloaded_so_far),
                "percent": 100,
            }
        )
        return {
            "success": True,
            "repo_id": repo_id,
            "revision": revision,
            "new_rel_path": new_rel,
            "new_abs_path": str(new_abs),
            "quarantine_rel_path": q_rel,
            "relinked_count": relinked_count,
            "sha256": installed_hashes[0][1] if installed_hashes else "",
            "bytes_downloaded": downloaded_so_far,
        }
    finally:
        if stage_dir.exists():
            shutil.rmtree(stage_dir, ignore_errors=True)


def start_replace_from_hf_job(
    vault_root: str | Path,
    manifest: Any,
    state: Any,
    unit: dict[str, Any],
    repo_id: str,
    remote_paths: list[str],
    revision: str = "main",
    keep_original_filename: bool = False,
    remote_pointers_override: list[XetPointerRemote] | None = None,
    stream_opener: Callable[[str], Any] | None = None,
) -> str:
    """Launch a background replace-from-HF job (download + SHA verify + quarantine old + relink)."""
    job_id = f"rpl_{uuid.uuid4().hex[:10]}"
    initial: dict[str, Any] = {
        "job_id": job_id,
        "kind": "replace",
        "status": "running",
        "cancelled": False,
        "stage": "fetching_pointers",
        "stage_index": 1,
        "total_stages": 5,
        "stage_label": "Preparing verified download...",
        "detail": f"Preparing replacement from {repo_id}...",
        "current_file": Path(remote_paths[0]).name if remote_paths else "",
        "files_done": 0,
        "files_total": len(remote_paths),
        "bytes_done": 0,
        "bytes_total": 0,
        "speed_bps": 0,
        "percent": 2,
        "repo_id": repo_id,
        "result": None,
        "error": "",
    }
    with _VERIFY_JOBS_LOCK:
        _prune_old_verify_jobs()
        _VERIFY_JOBS[job_id] = initial

    def _is_cancelled() -> bool:
        with _VERIFY_JOBS_LOCK:
            job = _VERIFY_JOBS.get(job_id)
            return bool(job and job.get("_cancelled"))

    def _update(patch: dict[str, Any]) -> None:
        with _VERIFY_JOBS_LOCK:
            job = _VERIFY_JOBS.get(job_id)
            if job is not None:
                job.update(patch)

    def _worker() -> None:
        try:
            res = replace_unit_from_hf(
                vault_root=vault_root,
                manifest=manifest,
                state=state,
                unit=unit,
                repo_id=repo_id,
                remote_paths=remote_paths,
                revision=revision,
                keep_original_filename=keep_original_filename,
                remote_pointers_override=remote_pointers_override,
                stream_opener=stream_opener,
                cancel_check=_is_cancelled,
                progress_cb=_update,
            )
            with _VERIFY_JOBS_LOCK:
                job = _VERIFY_JOBS.get(job_id)
                if job is not None:
                    job["status"] = "done"
                    job["stage"] = "done"
                    job["percent"] = 100
                    job["result"] = res
                    job["_finished_mono"] = time.monotonic()
        except Exception as exc:
            with _VERIFY_JOBS_LOCK:
                job = _VERIFY_JOBS.get(job_id)
                if job is not None:
                    job["status"] = "error"
                    job["stage"] = "error"
                    job["error"] = str(exc)
                    job["detail"] = str(exc)
                    job["_finished_mono"] = time.monotonic()

    t = threading.Thread(target=_worker, name=f"replace-{job_id}", daemon=True)
    t.start()
    return job_id


