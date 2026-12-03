import React, { useEffect, useRef, useState } from "react";
import {
  AlertTriangle,
  Check,
  CheckCircle2,
  Copy,
  Download,
  ExternalLink,
  Fingerprint,
  Loader2,
  RotateCcw,
  Search,
  ShieldAlert,
  ShieldCheck,
  ShieldQuestion,
  Sparkles,
  Square,
  Trash2,
  X,
} from "lucide-react";
import { api, formatBytes } from "../api/client";
import type {
  HFRemoteWeightFile,
  HFRepoCandidate,
  ReplaceJobProgress,
  VaultModelUnit,
  VerificationReport,
  VerifyJobProgress,
} from "../types";
import { ModalOverlay } from "./Shared";

interface XetPointerModalProps {
  unit: VaultModelUnit;
  quarantineRelPath?: string;
  onClose: () => void;
  onVerified: (report?: VerificationReport) => void;
  onRestoredFromQuarantine?: () => void;
  notify: (msg: string, type?: "ok" | "err") => void;
}

const VERIFY_STAGES = [
  { index: 1, key: "resolving_repo", label: "Resolve HF Repo" },
  { index: 2, key: "fetching_pointers", label: "Fetch Xet Pointers" },
  { index: 3, key: "matching_files", label: "Match Files & Sizes" },
  { index: 4, key: "hashing", label: "Hash Local SHA-256" },
  { index: 5, key: "comparing", label: "Compare & Cache" },
];

function stripExt(name: string): string {
  return name.replace(/\.(?:gguf|safetensors|ckpt|pt|pth|bin|onnx)$/i, "");
}

export const XetPointerModal: React.FC<XetPointerModalProps> = ({
  unit,
  quarantineRelPath,
  onClose,
  onVerified,
  onRestoredFromQuarantine,
  notify,
}) => {
  const [repoId, setRepoId] = useState(unit.verified_repo_id || "");
  const [revision, setRevision] = useState("main");
  const [searchQuery, setSearchQuery] = useState(stripExt(unit.name));
  const [candidates, setCandidates] = useState<HFRepoCandidate[]>([]);
  const [searching, setSearching] = useState(false);
  const [verifying, setVerifying] = useState(false);
  const [verifyingMode, setVerifyingMode] = useState<"quick" | "sha256" | "automatch" | null>(null);
  const [jobProgress, setJobProgress] = useState<VerifyJobProgress | null>(null);
  const [report, setReport] = useState<VerificationReport | null>(null);
  const [restoring, setRestoring] = useState(false);

  // Remote files inside the selected HF candidate repo (exact size & SHA-256)
  const [repoFiles, setRepoFiles] = useState<HFRemoteWeightFile[]>([]);
  const [loadingRepoFiles, setLoadingRepoFiles] = useState(false);
  const [showRepoFiles, setShowRepoFiles] = useState(false);

  // Quarantine Old & Download Verified Replacement state
  const [replacing, setReplacing] = useState(false);
  const [replaceJob, setReplaceJob] = useState<ReplaceJobProgress | null>(null);
  const [deletingQuarantined, setDeletingQuarantined] = useState(false);
  const [confirmDeleteQ, setConfirmDeleteQ] = useState(false);

  const pollTimerRef = useRef<number | null>(null);
  const replacePollRef = useRef<number | null>(null);
  const mountedRef = useRef(true);

  const stopPolling = () => {
    if (pollTimerRef.current !== null) {
      window.clearTimeout(pollTimerRef.current);
      pollTimerRef.current = null;
    }
    if (replacePollRef.current !== null) {
      window.clearTimeout(replacePollRef.current);
      replacePollRef.current = null;
    }
  };

  useEffect(() => {
    mountedRef.current = true;
    return () => {
      mountedRef.current = false;
      stopPolling();
    };
  }, []);

  const loadRepoFiles = async (targetRepo: string, rev = revision) => {
    const clean = targetRepo.trim();
    if (!clean || !clean.includes("/")) {
      setRepoFiles([]);
      return;
    }
    setLoadingRepoFiles(true);
    try {
      const res = await api.getHFRepoFiles(clean, rev.trim() || "main");
      if (mountedRef.current) setRepoFiles(res.files);
    } catch {
      if (mountedRef.current) setRepoFiles([]);
    } finally {
      if (mountedRef.current) setLoadingRepoFiles(false);
    }
  };

  const runSearch = async (q: string, autoLinkAndVerify = false) => {
    const trimmed = q.trim();
    if (!trimmed) return;
    setSearching(true);
    try {
      const res = await api.searchHFRepos(
        trimmed,
        8,
        quarantineRelPath ? undefined : unit.id,
        true
      );
      if (!mountedRef.current) return;
      setCandidates(res.repos);
      if (res.repos.length > 0) {
        const best = res.repos[0];
        if (!repoId || autoLinkAndVerify || (best.matched_files && best.matched_files > 0)) {
          setRepoId(best.repo_id);
          setShowRepoFiles(true);
          loadRepoFiles(best.repo_id);
        }
        if (autoLinkAndVerify) {
          await runVerify(true, best.repo_id, false);
        }
      } else {
        notify(`No Hugging Face repos found for "${trimmed}"`, "err");
      }
    } catch (e) {
      notify(String(e), "err");
    } finally {
      if (mountedRef.current) setSearching(false);
    }
  };

  // Run fast pointer/size check automatically on open
  useEffect(() => {
    runVerify(false);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [unit.id, quarantineRelPath]);

  const runVerify = async (
    computeSha: boolean,
    overrideRepo?: string,
    autoMatch = false
  ) => {
    stopPolling();
    setVerifying(true);
    setVerifyingMode(autoMatch ? "automatch" : computeSha ? "sha256" : "quick");
    setJobProgress({
      job_id: "",
      status: "running",
      stage: "resolving_repo",
      stage_index: 1,
      total_stages: 5,
      stage_label: autoMatch
        ? "Searching HF by exact title & matching files"
        : computeSha
        ? "Starting SHA-256 verification"
        : "Checking HF Xet / LFS pointers",
      detail: `Preparing ${unit.name}...`,
      current_file: "",
      files_done: 0,
      files_total: unit.files.length,
      bytes_done: 0,
      bytes_total: unit.size_bytes,
      speed_bps: 0,
      cached_hits: 0,
      percent: 2,
      repo_id: (overrideRepo ?? repoId).trim(),
      compute_sha256: computeSha,
      report: null,
      error: "",
    });

    try {
      const targetRepo = autoMatch ? null : (overrideRepo ?? repoId).trim() || null;
      const startRes = quarantineRelPath
        ? await api.startQuarantineVerify({
            quarantine_rel_path: quarantineRelPath,
            repo_id: targetRepo,
            revision: revision.trim() || "main",
            compute_sha256: computeSha,
            auto_match: autoMatch,
          })
        : await api.startVerifyJob({
            unit_id: unit.id,
            repo_id: targetRepo,
            revision: revision.trim() || "main",
            compute_sha256: computeSha,
            auto_match: autoMatch,
          });

      const poll = async () => {
        if (!mountedRef.current) return;
        try {
          const st = await api.getVerifyJob<VerifyJobProgress>(startRes.job_id);
          if (!mountedRef.current) return;
          setJobProgress(st);
          if (st.repo_id) setRepoId(st.repo_id);

          if (st.status === "running") {
            pollTimerRef.current = window.setTimeout(poll, 220);
            return;
          }

          setVerifying(false);
          setVerifyingMode(null);

          if (st.status === "error") {
            notify(st.error || "Verification failed", "err");
            return;
          }

          if (st.report) {
            const rep = st.report;
            setReport(rep);
            if (rep.repo_id) {
              setRepoId(rep.repo_id);
              // Auto-show available repo files (with exact size & SHA-256) whenever not verified!
              if (rep.overall_status !== "verified") {
                setShowRepoFiles(true);
                loadRepoFiles(rep.repo_id, rep.revision);
              }
            }
            if (rep.candidate_repos && rep.candidate_repos.length > 0) {
              setCandidates(rep.candidate_repos);
            }
            if (computeSha) {
              onVerified(rep);
              if (rep.overall_status === "verified") {
                notify(`SHA-256 Verified: ${unit.name} matches ${rep.repo_id}!`);
              } else if (rep.overall_status === "mismatch") {
                notify(`SHA-256 MISMATCH detected for ${unit.name}!`, "err");
              }
            }
          }
        } catch (e) {
          if (!mountedRef.current) return;
          setVerifying(false);
          setVerifyingMode(null);
          notify(String(e), "err");
        }
      };

      pollTimerRef.current = window.setTimeout(poll, 150);
    } catch (e) {
      if (mountedRef.current) {
        setVerifying(false);
        setVerifyingMode(null);
        notify(String(e), "err");
      }
    }
  };

  const startReplace = async (remotePaths: string[], targetRepo = repoId) => {
    const cleanRepo = targetRepo.trim();
    if (!cleanRepo || remotePaths.length === 0) return;
    stopPolling();
    setReplacing(true);
    setConfirmDeleteQ(false);
    setReplaceJob({
      job_id: "",
      kind: "replace",
      status: "running",
      cancelled: false,
      stage: "fetching_pointers",
      stage_index: 1,
      total_stages: 5,
      stage_label: "Preparing verified download from Hugging Face",
      detail: `Starting download from ${cleanRepo}...`,
      current_file: remotePaths[0],
      files_done: 0,
      files_total: remotePaths.length,
      bytes_done: 0,
      bytes_total: 0,
      speed_bps: 0,
      percent: 2,
      repo_id: cleanRepo,
      result: null,
      error: "",
    });
    try {
      const { job_id } = await api.startReplaceFromHF({
        unit_id: unit.id,
        repo_id: cleanRepo,
        remote_paths: remotePaths,
        revision: revision.trim() || "main",
        keep_original_filename: false,
      });

      const pollReplace = async () => {
        if (!mountedRef.current) return;
        try {
          const st = await api.getReplaceJob(job_id);
          if (!mountedRef.current) return;
          setReplaceJob(st);
          if (st.status === "running") {
            replacePollRef.current = window.setTimeout(pollReplace, 250);
            return;
          }
          setReplacing(false);
          if (st.status === "error") {
            notify(st.error || "Replacement failed", "err");
          } else if (st.result) {
            notify(
              `Downloaded verified model & quarantined old copy (${st.result.relinked_count} link(s) preserved)!`
            );
            onVerified();
          }
        } catch (e) {
          if (!mountedRef.current) return;
          setReplacing(false);
          notify(String(e), "err");
        }
      };

      replacePollRef.current = window.setTimeout(pollReplace, 180);
    } catch (e) {
      if (mountedRef.current) {
        setReplacing(false);
        notify(String(e), "err");
      }
    }
  };

  const cancelReplace = async () => {
    if (!replaceJob?.job_id) return;
    try {
      await api.cancelVerifyJob(replaceJob.job_id);
      notify("Cancelling download...");
    } catch (e) {
      notify(String(e), "err");
    }
  };

  const handleDeleteReplacedQuarantine = async (qRel: string) => {
    setDeletingQuarantined(true);
    try {
      const res = await api.deleteQuarantined(qRel);
      notify(`Deleted quarantined copy (${formatBytes(res.freed_bytes)} freed).`);
      setReplaceJob((prev) =>
        prev && prev.result
          ? { ...prev, result: { ...prev.result, quarantine_rel_path: "" } }
          : prev
      );
      setConfirmDeleteQ(false);
      onRestoredFromQuarantine?.();
    } catch (e) {
      notify(String(e), "err");
    } finally {
      setDeletingQuarantined(false);
    }
  };

  const handleRestoreQuarantined = async () => {
    if (!quarantineRelPath) return;
    setRestoring(true);
    try {
      const res = await api.restoreQuarantined(quarantineRelPath);
      notify(`Restored ${res.original_rel_path} back to Vault!`);
      onRestoredFromQuarantine?.();
      onClose();
    } catch (e) {
      notify(String(e), "err");
    } finally {
      setRestoring(false);
    }
  };

  const copyText = (text: string, label: string) => {
    navigator.clipboard?.writeText(text).then(() => notify(`Copied ${label}`)).catch(() => {});
  };

  const statusPill = (status: string) => {
    if (status === "verified") {
      return (
        <span className="inline-flex items-center gap-1 rounded bg-emerald-500/15 border border-emerald-500/35 px-2 py-0.5 text-[10px] font-bold uppercase text-emerald-300">
          <ShieldCheck className="h-3 w-3" />
          SHA-256 Verified
        </span>
      );
    }
    if (status === "mismatch" || status === "size_mismatch") {
      return (
        <span className="inline-flex items-center gap-1 rounded bg-rose-500/15 border border-rose-500/40 px-2 py-0.5 text-[10px] font-bold uppercase text-rose-300">
          <ShieldAlert className="h-3 w-3" />
          {status === "size_mismatch" ? "Size Mismatch" : "SHA-256 Mismatch"}
        </span>
      );
    }
    if (status === "size_match") {
      return (
        <span className="inline-flex items-center gap-1 rounded bg-sky-500/15 border border-sky-500/35 px-2 py-0.5 text-[10px] font-bold uppercase text-sky-300">
          <CheckCircle2 className="h-3 w-3" />
          Size Match (Unhashed)
        </span>
      );
    }
    if (status === "missing_remote") {
      return (
        <span className="inline-flex items-center gap-1 rounded bg-amber-500/15 border border-amber-500/35 px-2 py-0.5 text-[10px] font-bold uppercase text-amber-300">
          <AlertTriangle className="h-3 w-3" />
          Missing Locally
        </span>
      );
    }
    return (
      <span className="inline-flex items-center gap-1 rounded bg-amber-500/15 border border-amber-500/35 px-2 py-0.5 text-[10px] font-bold uppercase text-amber-300">
        <ShieldQuestion className="h-3 w-3" />
        Unmatched Local
      </span>
    );
  };

  const exactTitle = stripExt(unit.name);

  return (
    <ModalOverlay
      onClose={onClose}
      hasUnsavedChanges={replacing}
      unsavedMessage="A verified model download is currently in progress. Closing will leave it running in the background — close anyway?"
      className="mm-xet-modal fixed inset-0 z-50 flex items-center justify-center bg-black/75 p-5"
    >
      <div className="flex max-h-[90vh] w-full max-w-4xl flex-col rounded-xl border border-slate-700 bg-slate-900 shadow-2xl">
        {/* Header */}
        <div className="flex items-center justify-between border-b border-slate-800 px-5 py-4">
          <div className="flex items-center gap-2.5 min-w-0">
            <Fingerprint className="h-5 w-5 text-indigo-400 shrink-0" />
            <div className="min-w-0">
              <div className="flex items-center gap-2">
                <h3 className="text-base font-bold text-white truncate">
                  Xet Pointer Details &amp; SHA-256 Verification
                </h3>
                {quarantineRelPath && (
                  <span className="rounded bg-amber-500/15 border border-amber-500/35 px-1.5 py-0.5 text-[10px] font-semibold uppercase text-amber-300">
                    Quarantined
                  </span>
                )}
              </div>
              <p className="text-xs text-slate-400 font-mono truncate">
                {unit.name} · {unit.files.length} file{unit.files.length === 1 ? "" : "s"} ·{" "}
                {formatBytes(unit.size_bytes)}
              </p>
            </div>
          </div>
          <button
            onClick={onClose}
            className="rounded p-1.5 text-slate-400 hover:bg-slate-800 hover:text-white cursor-pointer"
          >
            <X className="h-4 w-4" />
          </button>
        </div>

        {/* Body */}
        <div className="flex-1 overflow-y-auto p-5 space-y-4">
          {/* Repo Target + Smart HF Title Search + Candidate Repo Files */}
          <div className="rounded-xl border border-slate-800 bg-slate-950/60 p-4 space-y-3">
            <div className="grid grid-cols-1 gap-2.5 sm:grid-cols-12">
              <div className="sm:col-span-5 space-y-1">
                <label className="text-[11px] text-slate-400">Hugging Face Repo ID (org/repo)</label>
                <input
                  type="text"
                  value={repoId}
                  onChange={(e) => setRepoId(e.target.value)}
                  placeholder="e.g. Qwen/Qwen3-Coder-30B-A3B-FP8"
                  className="w-full rounded-lg border border-slate-700 bg-slate-900 px-3 py-1.5 text-xs font-mono text-slate-100 focus:border-indigo-500 focus:outline-none"
                />
              </div>
              <div className="sm:col-span-2 space-y-1">
                <label className="text-[11px] text-slate-400">Revision</label>
                <input
                  type="text"
                  value={revision}
                  onChange={(e) => setRevision(e.target.value)}
                  className="w-full rounded-lg border border-slate-700 bg-slate-900 px-2.5 py-1.5 text-xs font-mono text-slate-100"
                />
              </div>
              <div className="sm:col-span-5 flex items-end gap-1.5">
                <button
                  onClick={() => runVerify(true, undefined, true)}
                  disabled={verifying || replacing}
                  title="Search HF by exact model title, auto-link the matching repo, and verify SHA-256"
                  className="inline-flex items-center justify-center gap-1 rounded-lg border border-fuchsia-500/40 bg-fuchsia-500/15 px-2.5 py-1.5 text-xs font-semibold text-fuchsia-200 hover:bg-fuchsia-500/25 disabled:opacity-50 cursor-pointer shrink-0"
                >
                  {verifying && verifyingMode === "automatch" ? (
                    <Loader2 className="h-3.5 w-3.5 animate-spin" />
                  ) : (
                    <Sparkles className="h-3.5 w-3.5" />
                  )}
                  Auto-Link &amp; Verify
                </button>
                <button
                  onClick={() => runVerify(false)}
                  disabled={verifying || replacing}
                  className="inline-flex items-center justify-center gap-1 rounded-lg border border-slate-700 bg-slate-800 px-2.5 py-1.5 text-xs font-medium text-slate-200 hover:bg-slate-700 disabled:opacity-50 cursor-pointer"
                >
                  {verifying && verifyingMode === "quick" ? (
                    <Loader2 className="h-3.5 w-3.5 animate-spin" />
                  ) : (
                    <Search className="h-3.5 w-3.5" />
                  )}
                  Pointers
                </button>
                <button
                  onClick={() => runVerify(true)}
                  disabled={verifying || replacing}
                  className="flex-1 inline-flex items-center justify-center gap-1.5 rounded-lg bg-indigo-600 px-3 py-1.5 text-xs font-semibold text-white hover:bg-indigo-500 disabled:opacity-50 cursor-pointer"
                >
                  {verifying && verifyingMode === "sha256" ? (
                    <Loader2 className="h-3.5 w-3.5 animate-spin" />
                  ) : (
                    <ShieldCheck className="h-3.5 w-3.5" />
                  )}
                  Verify SHA-256
                </button>
              </div>
            </div>

            {/* Search HF Hub for exact title / custom query */}
            <div className="flex flex-wrap items-center gap-2 pt-2 border-t border-slate-800/80">
              <div className="flex items-center gap-1.5 flex-1 min-w-[220px]">
                <input
                  type="text"
                  value={searchQuery}
                  onChange={(e) => setSearchQuery(e.target.value)}
                  onKeyDown={(e) => e.key === "Enter" && runSearch(searchQuery)}
                  placeholder="Search Hugging Face Hub by exact model title..."
                  className="flex-1 rounded border border-slate-800 bg-slate-900 px-2.5 py-1 text-[11px] font-mono text-slate-200 focus:border-indigo-500 focus:outline-none"
                />
                <button
                  type="button"
                  onClick={() => runSearch(searchQuery, false)}
                  disabled={searching || verifying || replacing}
                  className="rounded border border-slate-700 bg-slate-800 px-2.5 py-1 text-[11px] text-slate-200 hover:bg-slate-700 disabled:opacity-50 cursor-pointer"
                >
                  {searching ? "Probing HF..." : "Search HF"}
                </button>
                <button
                  type="button"
                  onClick={() => {
                    setSearchQuery(exactTitle);
                    runSearch(exactTitle, true);
                  }}
                  disabled={searching || verifying || replacing}
                  title="Search Hugging Face for this exact model title, link the best match, and run SHA-256 verification"
                  className="rounded border border-indigo-500/40 bg-indigo-500/15 px-2.5 py-1 text-[11px] font-medium text-indigo-200 hover:bg-indigo-500/25 disabled:opacity-50 cursor-pointer"
                >
                  Match Title &amp; Verify
                </button>
              </div>
            </div>

            {candidates.length > 0 && (
              <div className="space-y-1.5">
                <div className="text-[10px] uppercase tracking-wider text-slate-500">
                  Candidate HF Repos (click to inspect sizes/SHAs &amp; check)
                </div>
                <div className="flex flex-wrap gap-1.5">
                  {candidates.map((c) => {
                    const hasFileMatch = (c.matched_files ?? 0) > 0;
                    const hasSizeMatch = (c.exact_size_matches ?? 0) > 0;
                    return (
                      <button
                        key={c.repo_id}
                        type="button"
                        onClick={() => {
                          setRepoId(c.repo_id);
                          setShowRepoFiles(true);
                          loadRepoFiles(c.repo_id);
                          runVerify(false, c.repo_id, false);
                        }}
                        className={`inline-flex items-center gap-1.5 rounded-md border px-2 py-0.5 text-[11px] font-mono cursor-pointer transition ${
                          repoId === c.repo_id
                            ? "border-indigo-400 bg-indigo-500/20 text-indigo-200 font-semibold"
                            : hasSizeMatch
                            ? "border-emerald-500/45 bg-emerald-500/10 text-emerald-200 hover:border-emerald-400"
                            : hasFileMatch
                            ? "border-sky-500/40 bg-sky-500/10 text-sky-200 hover:border-sky-400"
                            : "border-slate-800 bg-slate-900 text-slate-300 hover:border-indigo-500/50"
                        }`}
                      >
                        <span>{c.repo_id}</span>
                        {c.match_reason && (
                          <span className="rounded bg-emerald-500/20 px-1 py-0 text-[9px] text-emerald-300">
                            {c.match_reason}
                          </span>
                        )}
                        <span className="text-[9px] text-slate-500">
                          ({c.downloads.toLocaleString()} dl)
                        </span>
                      </button>
                    );
                  })}
                </div>
              </div>
            )}

            {/* Selected Candidate HF Repo Weight Files (Exact File Size, SHA-256 & Quarantine + Download Replacement) */}
            {repoId.includes("/") && (
              <div className="pt-2 border-t border-slate-800/80 space-y-2">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <button
                    type="button"
                    onClick={() => {
                      const next = !showRepoFiles;
                      setShowRepoFiles(next);
                      if (next && repoFiles.length === 0) loadRepoFiles(repoId);
                    }}
                    className="inline-flex items-center gap-1.5 text-[11px] font-semibold text-sky-300 hover:text-sky-200 cursor-pointer"
                  >
                    <Download className="h-3.5 w-3.5" />
                    {showRepoFiles ? "Hide" : "Inspect"} Available Files in {repoId} (Sizes &amp; SHA-256)
                  </button>
                  {showRepoFiles && repoFiles.length > 1 && !quarantineRelPath && unit.is_bundle && (
                    <button
                      type="button"
                      disabled={replacing || verifying}
                      onClick={() =>
                        startReplace(
                          repoFiles.map((rf) => rf.path),
                          repoId
                        )
                      }
                      className="inline-flex items-center gap-1 rounded-md border border-emerald-500/40 bg-emerald-500/15 px-2.5 py-1 text-[11px] font-semibold text-emerald-200 hover:bg-emerald-500/25 disabled:opacity-50 cursor-pointer"
                    >
                      <Download className="h-3 w-3" />
                      Quarantine Old &amp; Download All Shards (
                      {formatBytes(repoFiles.reduce((s, r) => s + r.size, 0))})
                    </button>
                  )}
                </div>

                {showRepoFiles && (
                  <div className="rounded-lg border border-slate-800 bg-slate-900/90 overflow-hidden">
                    {loadingRepoFiles ? (
                      <div className="flex items-center gap-2 px-3 py-3 text-[11px] text-slate-400">
                        <Loader2 className="h-3.5 w-3.5 animate-spin text-sky-400" />
                        Loading files, sizes, and SHA-256 pointers from {repoId}...
                      </div>
                    ) : repoFiles.length === 0 ? (
                      <div className="px-3 py-2.5 text-[11px] text-slate-500">
                        No weight files (.safetensors / .gguf / .bin) found in {repoId}@{revision}.
                      </div>
                    ) : (
                      <div className="divide-y divide-slate-800/80 max-h-56 overflow-y-auto">
                        {repoFiles.map((rf) => {
                          const sameSize = rf.size > 0 && rf.size === unit.size_bytes;
                          return (
                            <div
                              key={rf.path}
                              className="flex flex-wrap items-center justify-between gap-2 px-3 py-2 text-[11px] hover:bg-slate-800/40"
                            >
                              <div className="min-w-0 flex-1 space-y-0.5">
                                <div className="flex flex-wrap items-center gap-2">
                                  <span className="font-mono font-semibold text-slate-100 truncate">
                                    {rf.path}
                                  </span>
                                  <span
                                    className={`rounded px-1.5 py-0.5 font-mono text-[10px] font-semibold ${
                                      sameSize
                                        ? "bg-emerald-500/15 text-emerald-300 border border-emerald-500/35"
                                        : "bg-slate-800 text-slate-300 border border-slate-700"
                                    }`}
                                  >
                                    {formatBytes(rf.size)}
                                    {sameSize ? " · matches local size" : ""}
                                  </span>
                                </div>
                                <div className="flex items-center gap-1.5 font-mono text-[10px] text-indigo-300/90">
                                  <span className="text-slate-500">SHA-256:</span>
                                  <span className="truncate">
                                    {rf.lfs_sha256 || (rf.oid ? `(git oid: ${rf.oid})` : "—")}
                                  </span>
                                  {rf.lfs_sha256 && (
                                    <button
                                      type="button"
                                      onClick={() => copyText(rf.lfs_sha256, "HF SHA-256")}
                                      className="text-slate-500 hover:text-white cursor-pointer shrink-0"
                                      title="Copy SHA-256"
                                    >
                                      <Copy className="h-2.5 w-2.5" />
                                    </button>
                                  )}
                                </div>
                              </div>

                              {!quarantineRelPath && (
                                <button
                                  type="button"
                                  disabled={replacing || verifying}
                                  onClick={() => startReplace([rf.path], repoId)}
                                  title="Downloads & SHA-256 verifies this file first, quarantines your old copy, places this in the same vault location, and refreshes all Node Map links & Hard Links"
                                  className="inline-flex items-center gap-1 rounded-md border border-emerald-500/40 bg-emerald-500/15 px-2.5 py-1 text-[11px] font-semibold text-emerald-200 hover:bg-emerald-500/25 disabled:opacity-50 cursor-pointer shrink-0"
                                >
                                  <Download className="h-3 w-3" />
                                  Quarantine Old &amp; Download
                                </button>
                              )}
                            </div>
                          );
                        })}
                      </div>
                    )}
                  </div>
                )}
              </div>
            )}
          </div>

          {/* Live Quarantine + Download + Relink Replacement Progress / Result */}
          {replaceJob && (
            <div
              className={`rounded-xl border p-4 space-y-2.5 ${
                replaceJob.status === "done"
                  ? "border-emerald-500/45 bg-emerald-950/25"
                  : replaceJob.status === "error"
                  ? "border-rose-500/45 bg-rose-950/25"
                  : "border-sky-500/40 bg-sky-950/25"
              }`}
            >
              <div className="flex flex-wrap items-center justify-between gap-2 text-xs">
                <div className="flex items-center gap-2">
                  {replaceJob.status === "running" ? (
                    <Loader2 className="h-4 w-4 animate-spin text-sky-400 shrink-0" />
                  ) : replaceJob.status === "done" ? (
                    <ShieldCheck className="h-4 w-4 text-emerald-400 shrink-0" />
                  ) : (
                    <ShieldAlert className="h-4 w-4 text-rose-400 shrink-0" />
                  )}
                  <span className="font-semibold text-white">
                    Stage {replaceJob.stage_index}/{replaceJob.total_stages}: {replaceJob.stage_label}
                  </span>
                </div>

                <div className="flex items-center gap-3 font-mono text-[11px] text-slate-300">
                  {replaceJob.bytes_total > 0 && (
                    <span>
                      {formatBytes(replaceJob.bytes_done)} / {formatBytes(replaceJob.bytes_total)}
                    </span>
                  )}
                  {replaceJob.speed_bps > 0 && replaceJob.status === "running" && (
                    <span className="text-emerald-300">{formatBytes(replaceJob.speed_bps)}/s</span>
                  )}
                  <span className="font-bold text-white tabular-nums">{replaceJob.percent}%</span>
                  {replaceJob.status === "running" && (
                    <button
                      type="button"
                      onClick={cancelReplace}
                      className="inline-flex items-center gap-1 rounded border border-rose-500/40 bg-rose-500/15 px-2 py-0.5 text-[10px] font-semibold text-rose-200 hover:bg-rose-500/25 cursor-pointer"
                    >
                      <Square className="h-2.5 w-2.5" />
                      Cancel
                    </button>
                  )}
                </div>
              </div>

              <div className="h-2.5 w-full overflow-hidden rounded-full bg-slate-900 border border-slate-800">
                <div
                  className={`h-full rounded-full transition-all duration-200 ${
                    replaceJob.status === "error"
                      ? "bg-rose-500"
                      : "bg-gradient-to-r from-sky-500 via-indigo-400 to-emerald-400"
                  }`}
                  style={{ width: `${Math.max(3, Math.min(100, replaceJob.percent))}%` }}
                />
              </div>

              <div className="text-[11px] font-mono text-slate-300">{replaceJob.detail}</div>

              {replaceJob.status === "done" && replaceJob.result && (
                <div className="flex flex-wrap items-center justify-between gap-2 pt-2 border-t border-emerald-500/20 text-[11px]">
                  <div className="text-emerald-200 space-y-0.5">
                    <div>
                      Installed: <code className="text-white">{replaceJob.result.new_rel_path}</code>{" "}
                      · <strong>{replaceJob.result.relinked_count}</strong> app link(s) refreshed &amp;
                      preserved
                    </div>
                    {replaceJob.result.quarantine_rel_path ? (
                      <div className="text-amber-300">
                        Old copy safely held in{" "}
                        <code>.quarantine/{replaceJob.result.quarantine_rel_path}</code> — test your
                        new model, then delete the quarantined copy when ready.
                      </div>
                    ) : (
                      <div className="text-slate-400">Quarantined copy permanently deleted.</div>
                    )}
                  </div>

                  {replaceJob.result.quarantine_rel_path && (
                    <div className="flex items-center gap-1.5">
                      {confirmDeleteQ ? (
                        <>
                          <button
                            type="button"
                            disabled={deletingQuarantined}
                            onClick={() =>
                              handleDeleteReplacedQuarantine(replaceJob.result!.quarantine_rel_path)
                            }
                            className="inline-flex items-center gap-1 rounded-md bg-rose-600 px-2.5 py-1 text-[11px] font-semibold text-white hover:bg-rose-500 disabled:opacity-50 cursor-pointer"
                          >
                            <Trash2 className="h-3 w-3" />
                            {deletingQuarantined ? "Deleting..." : "Confirm Permanent Delete"}
                          </button>
                          <button
                            type="button"
                            onClick={() => setConfirmDeleteQ(false)}
                            className="rounded-md border border-slate-700 px-2 py-1 text-[11px] text-slate-300 cursor-pointer"
                          >
                            Keep
                          </button>
                        </>
                      ) : (
                        <button
                          type="button"
                          onClick={() => setConfirmDeleteQ(true)}
                          className="inline-flex items-center gap-1 rounded-md border border-rose-500/40 bg-rose-500/15 px-2.5 py-1 text-[11px] font-semibold text-rose-200 hover:bg-rose-500/25 cursor-pointer"
                        >
                          <Trash2 className="h-3 w-3" />
                          Delete Quarantined Copy
                        </button>
                      )}
                    </div>
                  )}
                </div>
              )}
            </div>
          )}

          {/* Live Staged Verification Progress Bar */}
          {verifying && jobProgress && (
            <div className="mm-verify-progress rounded-xl border border-indigo-500/35 bg-indigo-950/25 p-4 space-y-3">
              <div className="grid grid-cols-5 gap-1.5">
                {VERIFY_STAGES.map((st) => {
                  const isSkippedHash =
                    st.key === "hashing" && jobProgress.compute_sha256 === false;
                  const done = jobProgress.stage_index > st.index;
                  const active = jobProgress.stage_index === st.index;
                  return (
                    <div
                      key={st.key}
                      className={`flex items-center gap-1.5 rounded-lg border px-2 py-1 text-[10px] font-medium transition ${
                        isSkippedHash
                          ? "border-slate-800/60 bg-slate-950/30 text-slate-600 line-through"
                          : done
                          ? "border-emerald-500/35 bg-emerald-500/10 text-emerald-300"
                          : active
                          ? "border-indigo-400/70 bg-indigo-500/20 text-white"
                          : "border-slate-800 bg-slate-950/50 text-slate-500"
                      }`}
                    >
                      {done ? (
                        <Check className="h-3 w-3 shrink-0 text-emerald-400" />
                      ) : active ? (
                        <Loader2 className="h-3 w-3 shrink-0 animate-spin text-indigo-300" />
                      ) : (
                        <span className="inline-flex h-3 w-3 shrink-0 items-center justify-center rounded-full border border-slate-700 text-[8px]">
                          {st.index}
                        </span>
                      )}
                      <span className="truncate">{st.label}</span>
                    </div>
                  );
                })}
              </div>

              <div className="space-y-1.5">
                <div className="flex flex-wrap items-center justify-between gap-2 text-xs">
                  <div className="flex items-center gap-2 min-w-0">
                    <span className="font-semibold text-indigo-200">
                      Stage {jobProgress.stage_index}/{jobProgress.total_stages}:{" "}
                      {jobProgress.stage_label}
                    </span>
                  </div>
                  <div className="flex items-center gap-3 font-mono text-[11px] text-slate-300 shrink-0">
                    {jobProgress.bytes_total > 0 && jobProgress.stage === "hashing" && (
                      <span>
                        {formatBytes(jobProgress.bytes_done)} / {formatBytes(jobProgress.bytes_total)}
                      </span>
                    )}
                    {jobProgress.speed_bps > 0 && (
                      <span className="text-emerald-300">
                        {formatBytes(jobProgress.speed_bps)}/s
                      </span>
                    )}
                    <span className="font-bold text-white tabular-nums">
                      {Math.round(jobProgress.percent)}%
                    </span>
                  </div>
                </div>

                <div className="h-2.5 w-full overflow-hidden rounded-full bg-slate-900 border border-slate-800">
                  <div
                    className="h-full rounded-full bg-gradient-to-r from-indigo-500 via-sky-400 to-emerald-400 transition-all duration-200"
                    style={{ width: `${Math.max(3, Math.min(100, jobProgress.percent))}%` }}
                  />
                </div>

                <div className="flex flex-wrap items-center justify-between gap-2 text-[11px] font-mono text-slate-400">
                  <span className="truncate">{jobProgress.detail}</span>
                  {jobProgress.cached_hits > 0 && (
                    <span className="text-emerald-400 shrink-0">
                      {jobProgress.cached_hits} cached hit{jobProgress.cached_hits === 1 ? "" : "s"}
                    </span>
                  )}
                </div>
              </div>
            </div>
          )}

          {/* Overall Verdict Banner */}
          {report && !verifying && (
            <div
              className={`rounded-xl border px-4 py-3 flex flex-wrap items-center justify-between gap-2 text-xs ${
                report.overall_status === "verified"
                  ? "border-emerald-500/40 bg-emerald-950/30 text-emerald-200"
                  : report.overall_status === "mismatch" || report.overall_status === "error"
                  ? "border-rose-500/45 bg-rose-950/30 text-rose-200"
                  : report.overall_status === "size_match"
                  ? "border-sky-500/40 bg-sky-950/25 text-sky-200"
                  : "border-amber-500/40 bg-amber-950/25 text-amber-200"
              }`}
            >
              <div className="flex items-center gap-2">
                {report.overall_status === "verified" ? (
                  <ShieldCheck className="h-4 w-4 text-emerald-400 shrink-0" />
                ) : report.overall_status === "mismatch" || report.overall_status === "error" ? (
                  <ShieldAlert className="h-4 w-4 text-rose-400 shrink-0" />
                ) : (
                  <AlertTriangle className="h-4 w-4 text-amber-400 shrink-0" />
                )}
                <span className="font-semibold">
                  {report.error
                    ? report.error
                    : report.overall_status === "verified"
                    ? `All ${report.matched_count} file(s) cryptographically match ${report.repo_id}@${report.revision} (SHA-256 verified)`
                    : report.overall_status === "mismatch"
                    ? `${report.mismatch_count} file(s) DO NOT match ${report.repo_id} — inspect candidate repo files above to quarantine & download a verified replacement!`
                    : report.overall_status === "size_match"
                    ? `All file sizes match ${report.repo_id}. Click "Verify SHA-256" to hash bytes and confirm exact integrity.`
                    : `Partial/Unmatched against ${report.repo_id}: ${report.matched_count} matched, ${report.unmatched_count} unmatched locally, ${report.missing_remote_count} missing locally.`}
                </span>
              </div>
              <div className="flex items-center gap-2">
                {quarantineRelPath && report.overall_status === "verified" && (
                  <button
                    onClick={handleRestoreQuarantined}
                    disabled={restoring}
                    className="inline-flex items-center gap-1 rounded-lg bg-emerald-600 px-2.5 py-1 text-[11px] font-semibold text-white hover:bg-emerald-500 disabled:opacity-50 cursor-pointer"
                  >
                    <RotateCcw className="h-3 w-3" />
                    {restoring ? "Restoring..." : "Restore to Vault"}
                  </button>
                )}
                {report.repo_id && (
                  <a
                    href={`https://huggingface.co/${report.repo_id}/tree/${report.revision}`}
                    target="_blank"
                    rel="noreferrer"
                    className="inline-flex items-center gap-1 text-[11px] text-indigo-300 hover:underline"
                  >
                    View Repo on HF
                    <ExternalLink className="h-3 w-3" />
                  </a>
                )}
              </div>
            </div>
          )}

          {/* Per-File Xet Pointer & SHA-256 Details */}
          {report && report.files.length > 0 && (
            <div className="space-y-2.5">
              {report.files.map((f, idx) => (
                <div
                  key={`${f.filename}-${idx}`}
                  className="mm-xet-file-card rounded-xl border border-slate-800 bg-slate-950/70 p-3.5 space-y-2 text-xs"
                >
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <div className="flex items-center gap-2 min-w-0">
                      <span className="font-mono font-semibold text-white truncate">
                        {f.filename}
                      </span>
                      {statusPill(f.status)}
                    </div>
                    <div className="flex items-center gap-3 text-[11px] font-mono text-slate-400">
                      {f.local_size > 0 && <span>Local: {formatBytes(f.local_size)}</span>}
                      {f.remote_size > 0 && <span>HF: {formatBytes(f.remote_size)}</span>}
                      {f.remote_blob_url && (
                        <a
                          href={f.remote_blob_url}
                          target="_blank"
                          rel="noreferrer"
                          className="text-indigo-400 hover:text-indigo-300 inline-flex items-center gap-0.5"
                          title="Open file on Hugging Face"
                        >
                          HF
                          <ExternalLink className="h-3 w-3" />
                        </a>
                      )}
                    </div>
                  </div>

                  {/* Pointer & Hash Breakdown */}
                  <div className="grid grid-cols-1 gap-1.5 rounded-lg bg-slate-900/80 p-2.5 font-mono text-[11px]">
                    <div className="flex items-center justify-between gap-2">
                      <span className="text-slate-500 w-36 shrink-0">Local SHA-256:</span>
                      <span
                        className={`flex-1 truncate ${
                          f.status === "verified"
                            ? "text-emerald-300"
                            : f.status === "mismatch"
                            ? "text-rose-300"
                            : "text-slate-300"
                        }`}
                      >
                        {f.local_sha256 || "(not hashed yet — click Verify SHA-256)"}
                      </span>
                      {f.local_sha256 && (
                        <button
                          onClick={() => copyText(f.local_sha256, "Local SHA-256")}
                          className="text-slate-500 hover:text-white cursor-pointer"
                          title="Copy SHA-256"
                        >
                          <Copy className="h-3 w-3" />
                        </button>
                      )}
                    </div>

                    <div className="flex items-center justify-between gap-2">
                      <span className="text-slate-500 w-36 shrink-0">HF Pointer SHA-256:</span>
                      <span className="flex-1 truncate text-indigo-300">
                        {f.remote_sha256 || (f.remote_oid ? `(git oid: ${f.remote_oid})` : "—")}
                      </span>
                      {f.remote_sha256 && (
                        <button
                          onClick={() => copyText(f.remote_sha256, "HF Pointer SHA-256")}
                          className="text-slate-500 hover:text-white cursor-pointer"
                          title="Copy HF SHA-256"
                        >
                          <Copy className="h-3 w-3" />
                        </button>
                      )}
                    </div>

                    {(f.remote_xet_hash || f.remote_pointer_size > 0) && (
                      <div className="flex items-center justify-between gap-2">
                        <span className="text-slate-500 w-36 shrink-0">Xet Hash / Ptr:</span>
                        <span className="flex-1 truncate text-fuchsia-300">
                          {f.remote_xet_hash || "—"}
                          {f.remote_pointer_size > 0 && (
                            <span className="ml-2 text-slate-500">
                              (pointer {f.remote_pointer_size} B)
                            </span>
                          )}
                        </span>
                        {f.remote_xet_hash && (
                          <button
                            onClick={() => copyText(f.remote_xet_hash, "Xet Hash")}
                            className="text-slate-500 hover:text-white cursor-pointer"
                            title="Copy Xet Hash"
                          >
                            <Copy className="h-3 w-3" />
                          </button>
                        )}
                      </div>
                    )}
                  </div>
                </div>
              ))}
            </div>
          )}
        </div>

        {/* Footer */}
        <div className="flex items-center justify-between border-t border-slate-800 px-5 py-3 text-[11px] text-slate-500">
          <span>
            Computed SHA-256 hashes are cached locally by file size + mtime for instant re-checks.
          </span>
          <button
            onClick={onClose}
            className="rounded-lg border border-slate-700 px-4 py-1.5 text-xs text-slate-200 hover:bg-slate-800 cursor-pointer"
          >
            Close
          </button>
        </div>
      </div>
    </ModalOverlay>
  );
};
