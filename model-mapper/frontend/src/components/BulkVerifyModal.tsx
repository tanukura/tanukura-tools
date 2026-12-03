import React, { useEffect, useRef, useState } from "react";
import {
  AlertTriangle,
  CheckCircle2,
  ExternalLink,
  Loader2,
  Play,
  RotateCcw,
  Search,
  ShieldAlert,
  ShieldCheck,
  ShieldOff,
  Square,
  Trash2,
  X,
} from "lucide-react";
import { api, formatBytes } from "../api/client";
import type {
  BulkVerifyJobProgress,
  BulkVerifyRow,
  QuarantinedModelItem,
  VaultModelUnit,
  VerificationReport,
} from "../types";
import { ModalOverlay } from "./Shared";
import { XetPointerModal } from "./XetPointerModal";

interface BulkVerifyModalProps {
  units: VaultModelUnit[];
  initialTab?: "bulk" | "quarantine";
  onClose: () => void;
  onVaultChanged: () => void;
  notify: (msg: string, type?: "ok" | "err") => void;
}

export const BulkVerifyModal: React.FC<BulkVerifyModalProps> = ({
  units,
  initialTab = "bulk",
  onClose,
  onVaultChanged,
  notify,
}) => {
  const [activeTab, setActiveTab] = useState<"bulk" | "quarantine">(initialTab);
  const [skipVerified, setSkipVerified] = useState(true);
  const [job, setJob] = useState<BulkVerifyJobProgress | null>(null);
  const [running, setRunning] = useState(false);
  const [selectedFailed, setSelectedFailed] = useState<Record<string, boolean>>({});
  const [quarantining, setQuarantining] = useState(false);
  const [quarantinedIds, setQuarantinedIds] = useState<Record<string, boolean>>({});
  const [quarantineItems, setQuarantineItems] = useState<QuarantinedModelItem[]>([]);
  const [loadingQuarantine, setLoadingQuarantine] = useState(false);
  const [confirmDeletePath, setConfirmDeletePath] = useState<string | null>(null);
  const [deletingPath, setDeletingPath] = useState<string | null>(null);

  // Sub-modal to Search HF, link, and re-run SHA-256 on any failed or quarantined item
  const [inspectTarget, setInspectTarget] = useState<{
    unit: VaultModelUnit;
    quarantineRelPath?: string;
    fromFailedUnitId?: string;
  } | null>(null);

  const pollRef = useRef<number | null>(null);
  const mountedRef = useRef(true);

  const stopPolling = () => {
    if (pollRef.current !== null) {
      window.clearTimeout(pollRef.current);
      pollRef.current = null;
    }
  };

  const loadQuarantine = async () => {
    setLoadingQuarantine(true);
    try {
      const res = await api.listQuarantine();
      if (mountedRef.current) setQuarantineItems(res.items);
    } catch {
      // ignore
    } finally {
      if (mountedRef.current) setLoadingQuarantine(false);
    }
  };

  useEffect(() => {
    mountedRef.current = true;
    loadQuarantine();
    return () => {
      mountedRef.current = false;
      stopPolling();
    };
  }, []);

  const startBulk = async () => {
    stopPolling();
    setRunning(true);
    setSelectedFailed({});
    setQuarantinedIds({});
    try {
      const { job_id } = await api.startBulkVerify({
        unit_ids: units.map((u) => u.id),
        skip_verified: skipVerified,
      });

      const poll = async () => {
        if (!mountedRef.current) return;
        try {
          const st = await api.getBulkVerifyJob(job_id);
          if (!mountedRef.current) return;
          setJob(st);
          if (st.status === "running") {
            pollRef.current = window.setTimeout(poll, 280);
            return;
          }
          setRunning(false);
          onVaultChanged();
          // Pre-select failed models so quarantine is 1 click if desired
          const failSel: Record<string, boolean> = {};
          st.failed.forEach((f) => {
            failSel[f.unit_id] = true;
          });
          setSelectedFailed(failSel);
          notify(
            `Bulk validation finished: ${st.passed.length} passed, ${st.failed.length} failed, ${st.skipped.length} skipped.`
          );
        } catch (e) {
          if (!mountedRef.current) return;
          setRunning(false);
          notify(String(e), "err");
        }
      };

      pollRef.current = window.setTimeout(poll, 180);
    } catch (e) {
      setRunning(false);
      notify(String(e), "err");
    }
  };

  const handleCancel = async () => {
    if (!job?.job_id) return;
    try {
      await api.cancelVerifyJob(job.job_id);
      notify("Cancelling after current step...");
    } catch (e) {
      notify(String(e), "err");
    }
  };

  const handleQuarantineIds = async (ids: string[]) => {
    if (ids.length === 0) return;
    setQuarantining(true);
    try {
      const reasons: Record<string, string> = {};
      job?.failed.forEach((f) => {
        if (ids.includes(f.unit_id)) reasons[f.unit_id] = f.reason;
      });
      const res = await api.quarantineUnits(ids, reasons);
      const ok = res.results.filter((r) => r.success);
      const nextQ = { ...quarantinedIds };
      ok.forEach((r) => {
        nextQ[r.unit_id] = true;
      });
      setQuarantinedIds(nextQ);
      notify(
        `Quarantined ${ok.length}/${res.results.length} model(s) into .quarantine/ (Restore Point saved).`
      );
      await loadQuarantine();
      onVaultChanged();
    } catch (e) {
      notify(String(e), "err");
    } finally {
      setQuarantining(false);
    }
  };

  const handleRestoreItem = async (qRel: string) => {
    try {
      const res = await api.restoreQuarantined(qRel);
      notify(`Restored ${res.original_rel_path} back to Vault.`);
      await loadQuarantine();
      onVaultChanged();
    } catch (e) {
      notify(String(e), "err");
    }
  };

  const handleDeleteQuarantinedItem = async (qRel: string) => {
    setDeletingPath(qRel);
    try {
      const res = await api.deleteQuarantined(qRel);
      notify(`Permanently deleted quarantined copy (${formatBytes(res.freed_bytes)} freed).`);
      setConfirmDeletePath(null);
      await loadQuarantine();
      onVaultChanged();
    } catch (e) {
      notify(String(e), "err");
    } finally {
      setDeletingPath(null);
    }
  };

  const openSearchFixForFailed = (row: BulkVerifyRow) => {
    const found = units.find((u) => u.id === row.unit_id);
    if (found) {
      setInspectTarget({ unit: found, fromFailedUnitId: row.unit_id });
      return;
    }
    // Synthesize minimal unit if already quarantined
    const qRec = quarantineItems.find((q) => q.unit_id === row.unit_id);
    const synth: VaultModelUnit = {
      id: row.unit_id,
      name: row.model_name,
      rel_path: row.rel_path || row.model_name,
      abs_path: qRec?.abs_path || row.abs_path || "",
      is_bundle: Boolean(row.is_bundle),
      model_format: "safetensors",
      category: "uncategorized",
      suggested_category: "uncategorized",
      needs_organization: false,
      organized_rel_path: "",
      family: row.family || "Other",
      model_version: row.family || "Other",
      variant_group: row.variant_group || row.model_name,
      variant: row.model_name,
      param_size: "",
      quant: row.quant || "",
      quant_canonical: row.quant || "",
      quant_rank: 999,
      quant_source: "",
      architecture: "",
      task: "text-generation",
      task_label: "Text Generation",
      task_domain: "Natural Language Processing",
      libraries: [],
      model_tree: "Base",
      base_model: "",
      license: "",
      languages: [],
      misc_tags: [],
      compatible_apps: [],
      size_bytes: row.size_bytes,
      shard_count: 1,
      file_count: 1,
      is_readonly: true,
      all_readonly: true,
      modified_at: "",
      mapped_targets: [],
      verified_repo_id: row.repo_id,
      files: [],
    };
    setInspectTarget({
      unit: synth,
      quarantineRelPath: qRec?.quarantine_rel_path,
      fromFailedUnitId: row.unit_id,
    });
  };

  const openSearchFixForQuarantined = (qItem: QuarantinedModelItem) => {
    const synth: VaultModelUnit = {
      id: qItem.unit_id,
      name: qItem.model_name,
      rel_path: qItem.original_rel_path,
      abs_path: qItem.abs_path,
      is_bundle: qItem.is_bundle,
      model_format: "safetensors",
      category: "uncategorized",
      suggested_category: "uncategorized",
      needs_organization: false,
      organized_rel_path: "",
      family: qItem.family || "Other",
      model_version: qItem.family || "Other",
      variant_group: qItem.variant_group || qItem.model_name,
      variant: qItem.model_name,
      param_size: "",
      quant: qItem.quant || "",
      quant_canonical: qItem.quant || "",
      quant_rank: 999,
      quant_source: "",
      architecture: "",
      task: "text-generation",
      task_label: "Text Generation",
      task_domain: "Natural Language Processing",
      libraries: [],
      model_tree: "Base",
      base_model: "",
      license: "",
      languages: [],
      misc_tags: [],
      compatible_apps: [],
      size_bytes: qItem.size_bytes,
      shard_count: 1,
      file_count: 1,
      is_readonly: true,
      all_readonly: true,
      modified_at: "",
      mapped_targets: [],
      files: [],
    };
    setInspectTarget({
      unit: synth,
      quarantineRelPath: qItem.quarantine_rel_path,
    });
  };

  const activeFailedRows = (job?.failed ?? []).filter((f) => !quarantinedIds[f.unit_id]);
  const selectedIds = activeFailedRows.filter((f) => selectedFailed[f.unit_id]).map((f) => f.unit_id);

  return (
    <ModalOverlay
      onClose={onClose}
      hasUnsavedChanges={running}
      unsavedMessage="Bulk SHA-256 validation is still running. Close modal anyway? (The scan continues in the background.)"
      className="mm-bulk-verify-modal fixed inset-0 z-50 flex items-center justify-center bg-black/75 p-5"
    >
      <div className="flex max-h-[90vh] w-full max-w-5xl flex-col rounded-xl border border-slate-700 bg-slate-900 shadow-2xl">
        {/* Header */}
        <div className="flex flex-wrap items-center justify-between gap-3 border-b border-slate-800 px-5 py-4">
          <div className="flex items-center gap-2.5">
            <ShieldCheck className="h-5 w-5 text-emerald-400 shrink-0" />
            <div>
              <h3 className="text-base font-bold text-white">
                Bulk SHA-256 Validation &amp; Quarantine
              </h3>
              <p className="text-xs text-slate-400">
                Fast-fails unmatched or wrong-size files immediately without wasting disk I/O, then lets you quarantine or match on Hugging Face.
              </p>
            </div>
          </div>

          <div className="flex items-center gap-2">
            <div className="inline-flex rounded-lg border border-slate-700 bg-slate-950 p-0.5 text-xs">
              <button
                onClick={() => setActiveTab("bulk")}
                className={`rounded-md px-2.5 py-1 font-medium cursor-pointer ${
                  activeTab === "bulk"
                    ? "bg-indigo-600 text-white"
                    : "text-slate-400 hover:text-slate-200"
                }`}
              >
                Bulk Validator
              </button>
              <button
                onClick={() => {
                  setActiveTab("quarantine");
                  loadQuarantine();
                }}
                className={`inline-flex items-center gap-1.5 rounded-md px-2.5 py-1 font-medium cursor-pointer ${
                  activeTab === "quarantine"
                    ? "bg-amber-600 text-white"
                    : "text-slate-400 hover:text-slate-200"
                }`}
              >
                <ShieldOff className="h-3.5 w-3.5" />
                Quarantine ({quarantineItems.length})
              </button>
            </div>
            <button
              onClick={onClose}
              className="rounded p-1.5 text-slate-400 hover:bg-slate-800 hover:text-white cursor-pointer"
            >
              <X className="h-4 w-4" />
            </button>
          </div>
        </div>

        {/* Body */}
        <div className="flex-1 overflow-y-auto p-5 space-y-4">
          {activeTab === "bulk" ? (
            <>
              {/* Controls Bar */}
              <div className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-slate-800 bg-slate-950/60 p-4">
                <div className="space-y-1">
                  <div className="text-xs font-semibold text-slate-200">
                    {units.length} vault model{units.length === 1 ? "" : "s"} in scope
                  </div>
                  <label className="inline-flex items-center gap-2 text-xs text-slate-400 cursor-pointer">
                    <input
                      type="checkbox"
                      checked={skipVerified}
                      onChange={(e) => setSkipVerified(e.target.checked)}
                      disabled={running}
                    />
                    Skip models already verified in SHA-256 cache
                  </label>
                </div>

                <div className="flex items-center gap-2">
                  {running ? (
                    <button
                      onClick={handleCancel}
                      className="inline-flex items-center gap-1.5 rounded-lg border border-rose-500/40 bg-rose-500/15 px-3.5 py-2 text-xs font-semibold text-rose-200 hover:bg-rose-500/25 cursor-pointer"
                    >
                      <Square className="h-3.5 w-3.5" />
                      Stop &amp; Show Report
                    </button>
                  ) : (
                    <button
                      onClick={startBulk}
                      disabled={units.length === 0}
                      className="inline-flex items-center gap-1.5 rounded-lg bg-indigo-600 px-4 py-2 text-xs font-semibold text-white hover:bg-indigo-500 disabled:opacity-50 cursor-pointer"
                    >
                      <Play className="h-3.5 w-3.5" />
                      {job ? "Re-Run Bulk Validation" : "Start Bulk Validation"}
                    </button>
                  )}
                </div>
              </div>

              {/* Live Progress Bar */}
              {job && (running || job.status === "running") && (
                <div className="rounded-xl border border-indigo-500/35 bg-indigo-950/25 p-4 space-y-2.5">
                  <div className="flex flex-wrap items-center justify-between gap-2 text-xs">
                    <div className="flex items-center gap-2">
                      <Loader2 className="h-4 w-4 animate-spin text-indigo-400 shrink-0" />
                      <span className="font-semibold text-white">
                        {job.stage_label || "Validating vault models..."}
                      </span>
                    </div>
                    <div className="flex items-center gap-3 font-mono text-[11px] text-slate-300">
                      <span>
                        Model {job.models_done}/{job.models_total}
                      </span>
                      <span className="text-emerald-300">{job.passed.length} passed</span>
                      <span className="text-rose-300">{job.failed.length} failed</span>
                      {job.speed_bps > 0 && (
                        <span className="text-sky-300">{formatBytes(job.speed_bps)}/s</span>
                      )}
                      <span className="font-bold text-white tabular-nums">{job.percent}%</span>
                    </div>
                  </div>
                  <div className="h-2.5 w-full overflow-hidden rounded-full bg-slate-900 border border-slate-800">
                    <div
                      className="h-full rounded-full bg-gradient-to-r from-indigo-500 via-sky-400 to-emerald-400 transition-all duration-200"
                      style={{ width: `${Math.max(2, Math.min(100, job.percent))}%` }}
                    />
                  </div>
                  <div className="text-[11px] font-mono text-slate-400 truncate">{job.detail}</div>
                </div>
              )}

              {/* Summary Report Cards */}
              {job && (
                <div className="grid grid-cols-1 gap-3 sm:grid-cols-3">
                  <div className="rounded-xl border border-emerald-500/30 bg-emerald-950/20 p-3.5">
                    <div className="text-[11px] font-semibold uppercase text-emerald-400">
                      Passed (SHA-256 Verified)
                    </div>
                    <div className="mt-1 text-2xl font-bold text-white tabular-nums">
                      {job.passed.length}
                    </div>
                  </div>
                  <div className="rounded-xl border border-rose-500/35 bg-rose-950/20 p-3.5">
                    <div className="text-[11px] font-semibold uppercase text-rose-400">
                      Failed / Needs Attention
                    </div>
                    <div className="mt-1 text-2xl font-bold text-white tabular-nums">
                      {activeFailedRows.length}
                    </div>
                  </div>
                  <div className="rounded-xl border border-slate-700 bg-slate-950/60 p-3.5">
                    <div className="text-[11px] font-semibold uppercase text-slate-400">
                      Skipped (Already Verified)
                    </div>
                    <div className="mt-1 text-2xl font-bold text-slate-200 tabular-nums">
                      {job.skipped.length}
                    </div>
                  </div>
                </div>
              )}

              {/* Failed Models Remediation Table */}
              {job && activeFailedRows.length > 0 && (
                <div className="rounded-xl border border-rose-500/35 bg-slate-950/60 overflow-hidden">
                  <div className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-800 bg-rose-950/20 px-4 py-3">
                    <div className="flex items-center gap-2 text-xs font-semibold text-rose-200">
                      <ShieldAlert className="h-4 w-4 text-rose-400" />
                      Failed / Unmatched Models ({activeFailedRows.length}) — Quarantine or Match on HF
                    </div>
                    <div className="flex items-center gap-2">
                      <button
                        onClick={() => {
                          const allChecked = selectedIds.length === activeFailedRows.length;
                          const next: Record<string, boolean> = {};
                          activeFailedRows.forEach((r) => {
                            next[r.unit_id] = !allChecked;
                          });
                          setSelectedFailed(next);
                        }}
                        className="rounded border border-slate-700 bg-slate-900 px-2 py-1 text-[11px] text-slate-300 hover:bg-slate-800 cursor-pointer"
                      >
                        {selectedIds.length === activeFailedRows.length
                          ? "Deselect All"
                          : "Select All"}
                      </button>
                      <button
                        onClick={() => handleQuarantineIds(selectedIds)}
                        disabled={quarantining || selectedIds.length === 0}
                        className="inline-flex items-center gap-1.5 rounded-lg bg-amber-600 px-3 py-1 text-[11px] font-semibold text-white hover:bg-amber-500 disabled:opacity-50 cursor-pointer"
                      >
                        <ShieldOff className="h-3.5 w-3.5" />
                        {quarantining
                          ? "Quarantining..."
                          : `Quarantine Selected (${selectedIds.length})`}
                      </button>
                    </div>
                  </div>

                  <div className="divide-y divide-slate-800/70 max-h-80 overflow-y-auto">
                    {activeFailedRows.map((row) => (
                      <div
                        key={row.unit_id}
                        className="flex flex-wrap items-center justify-between gap-3 px-4 py-2.5 text-xs hover:bg-slate-900/60"
                      >
                        <label className="flex items-start gap-2.5 min-w-0 flex-1 cursor-pointer">
                          <input
                            type="checkbox"
                            className="mt-0.5"
                            checked={Boolean(selectedFailed[row.unit_id])}
                            onChange={(e) =>
                              setSelectedFailed((prev) => ({
                                ...prev,
                                [row.unit_id]: e.target.checked,
                              }))
                            }
                          />
                          <div className="min-w-0 space-y-0.5">
                            <div className="flex flex-wrap items-center gap-2">
                              <span className="font-mono font-semibold text-white truncate">
                                {row.model_name}
                              </span>
                              <span className="rounded bg-rose-500/15 border border-rose-500/35 px-1.5 py-0.5 text-[10px] font-semibold uppercase text-rose-300">
                                {row.status}
                              </span>
                              <span className="text-[11px] font-mono text-slate-500">
                                {formatBytes(row.size_bytes)}
                              </span>
                            </div>
                            <div className="text-[11px] text-amber-300/90">{row.reason}</div>
                          </div>
                        </label>

                        <div className="flex items-center gap-1.5 shrink-0">
                          <button
                            onClick={() => openSearchFixForFailed(row)}
                            className="inline-flex items-center gap-1 rounded-lg border border-indigo-500/40 bg-indigo-500/15 px-2.5 py-1 text-[11px] font-medium text-indigo-200 hover:bg-indigo-500/25 cursor-pointer"
                          >
                            <Search className="h-3 w-3" />
                            Search HF &amp; Re-Verify
                          </button>
                          <button
                            onClick={() => handleQuarantineIds([row.unit_id])}
                            disabled={quarantining}
                            className="inline-flex items-center gap-1 rounded-lg border border-amber-500/40 bg-amber-500/15 px-2.5 py-1 text-[11px] font-medium text-amber-200 hover:bg-amber-500/25 disabled:opacity-50 cursor-pointer"
                          >
                            <ShieldOff className="h-3 w-3" />
                            Quarantine
                          </button>
                        </div>
                      </div>
                    ))}
                  </div>
                </div>
              )}

              {/* Passed Models List */}
              {job && job.passed.length > 0 && (
                <div className="rounded-xl border border-emerald-500/25 bg-slate-950/50 overflow-hidden">
                  <div className="flex items-center gap-2 border-b border-slate-800 bg-emerald-950/20 px-4 py-2.5 text-xs font-semibold text-emerald-300">
                    <CheckCircle2 className="h-4 w-4 text-emerald-400" />
                    Passed Models ({job.passed.length})
                  </div>
                  <div className="divide-y divide-slate-800/60 max-h-56 overflow-y-auto">
                    {job.passed.map((row) => (
                      <div
                        key={row.unit_id}
                        className="flex flex-wrap items-center justify-between gap-2 px-4 py-2 text-xs"
                      >
                        <div className="flex items-center gap-2 min-w-0">
                          <ShieldCheck className="h-3.5 w-3.5 text-emerald-400 shrink-0" />
                          <span className="font-mono text-slate-200 truncate">
                            {row.model_name}
                          </span>
                          <span className="text-[11px] font-mono text-slate-500">
                            {formatBytes(row.size_bytes)}
                          </span>
                        </div>
                        {row.repo_id && (
                          <a
                            href={`https://huggingface.co/${row.repo_id}`}
                            target="_blank"
                            rel="noreferrer"
                            className="inline-flex items-center gap-1 font-mono text-[11px] text-indigo-300 hover:underline shrink-0"
                          >
                            {row.repo_id}
                            <ExternalLink className="h-3 w-3" />
                          </a>
                        )}
                      </div>
                    ))}
                  </div>
                </div>
              )}
            </>
          ) : (
            /* Quarantine Tab */
            <div className="space-y-3">
              <div className="flex items-center justify-between rounded-xl border border-amber-500/30 bg-amber-950/20 px-4 py-3 text-xs text-amber-200">
                <div className="flex items-center gap-2">
                  <AlertTriangle className="h-4 w-4 text-amber-400 shrink-0" />
                  <span>
                    Quarantined models are safely isolated in <code>.quarantine/</code> and unlinked from apps. Search Hugging Face to match &amp; verify SHA-256, then restore back to your Vault.
                  </span>
                </div>
              </div>

              {loadingQuarantine ? (
                <div className="py-8 text-center text-xs text-slate-400">
                  Loading quarantined models...
                </div>
              ) : quarantineItems.length === 0 ? (
                <div className="rounded-xl border border-dashed border-slate-800 bg-slate-950/40 p-8 text-center text-xs text-slate-400">
                  No models are currently in quarantine.
                </div>
              ) : (
                <div className="divide-y divide-slate-800 rounded-xl border border-slate-800 bg-slate-950/60 overflow-hidden">
                  {quarantineItems.map((q) => (
                    <div
                      key={q.quarantine_rel_path}
                      className="flex flex-wrap items-center justify-between gap-3 px-4 py-3 text-xs"
                    >
                      <div className="min-w-0 flex-1 space-y-0.5">
                        <div className="flex flex-wrap items-center gap-2">
                          <span className="font-mono font-semibold text-white truncate">
                            {q.model_name}
                          </span>
                          <span className="text-[11px] font-mono text-slate-500">
                            {formatBytes(q.size_bytes)}
                          </span>
                        </div>
                        <div className="text-[11px] font-mono text-slate-500 truncate">
                          Original: {q.original_rel_path}
                        </div>
                        {q.replaced_by_rel_path && (
                          <div className="text-[11px] text-emerald-300/90">
                            Replaced by: <code className="font-mono">{q.replaced_by_rel_path}</code>
                            {q.replaced_from_repo ? ` (${q.replaced_from_repo})` : ""}
                          </div>
                        )}
                        <div className="text-[11px] text-amber-300/90">{q.reason}</div>
                      </div>
                      <div className="flex flex-wrap items-center gap-1.5 shrink-0">
                        <button
                          onClick={() => openSearchFixForQuarantined(q)}
                          className="inline-flex items-center gap-1 rounded-lg border border-indigo-500/40 bg-indigo-500/15 px-2.5 py-1 text-[11px] font-medium text-indigo-200 hover:bg-indigo-500/25 cursor-pointer"
                        >
                          <Search className="h-3 w-3" />
                          Search HF &amp; Verify
                        </button>
                        <button
                          onClick={() => handleRestoreItem(q.quarantine_rel_path)}
                          className="inline-flex items-center gap-1 rounded-lg border border-emerald-500/40 bg-emerald-500/15 px-2.5 py-1 text-[11px] font-medium text-emerald-200 hover:bg-emerald-500/25 cursor-pointer"
                        >
                          <RotateCcw className="h-3 w-3" />
                          Restore
                        </button>
                        {confirmDeletePath === q.quarantine_rel_path ? (
                          <div className="inline-flex items-center gap-1">
                            <button
                              onClick={() => handleDeleteQuarantinedItem(q.quarantine_rel_path)}
                              disabled={deletingPath === q.quarantine_rel_path}
                              className="inline-flex items-center gap-1 rounded-lg bg-rose-600 px-2.5 py-1 text-[11px] font-semibold text-white hover:bg-rose-500 disabled:opacity-50 cursor-pointer"
                            >
                              <Trash2 className="h-3 w-3" />
                              {deletingPath === q.quarantine_rel_path
                                ? "Deleting..."
                                : `Confirm Delete (${formatBytes(q.size_bytes)})`}
                            </button>
                            <button
                              onClick={() => setConfirmDeletePath(null)}
                              className="rounded-lg border border-slate-700 px-2 py-1 text-[11px] text-slate-300 cursor-pointer"
                            >
                              Cancel
                            </button>
                          </div>
                        ) : (
                          <button
                            onClick={() => setConfirmDeletePath(q.quarantine_rel_path)}
                            className="inline-flex items-center gap-1 rounded-lg border border-rose-500/40 bg-rose-500/15 px-2.5 py-1 text-[11px] font-medium text-rose-200 hover:bg-rose-500/25 cursor-pointer"
                            title="Permanently delete this quarantined copy after testing its replacement"
                          >
                            <Trash2 className="h-3 w-3" />
                            Delete
                          </button>
                        )}
                      </div>
                    </div>
                  ))}
                </div>
              )}
            </div>
          )}
        </div>

        {/* Footer */}
        <div className="flex items-center justify-between border-t border-slate-800 px-5 py-3 text-[11px] text-slate-500">
          <span>
            Quarantining always creates an automatic Restore Point — nothing is permanently deleted.
          </span>
          <button
            onClick={onClose}
            className="rounded-lg border border-slate-700 px-4 py-1.5 text-xs text-slate-200 hover:bg-slate-800 cursor-pointer"
          >
            Close
          </button>
        </div>
      </div>

      {/* Nested HF Search / Re-Verify Modal for any Failed or Quarantined item */}
      {inspectTarget && (
        <XetPointerModal
          unit={inspectTarget.unit}
          quarantineRelPath={inspectTarget.quarantineRelPath}
          onClose={() => setInspectTarget(null)}
          onVerified={(rep?: VerificationReport) => {
            if (rep && rep.overall_status === "verified" && inspectTarget.fromFailedUnitId) {
              const uid = inspectTarget.fromFailedUnitId;
              setJob((prev) => {
                if (!prev) return prev;
                const row = prev.failed.find((f) => f.unit_id === uid);
                if (!row) return prev;
                const promoted: BulkVerifyRow = {
                  ...row,
                  repo_id: rep.repo_id,
                  status: "verified",
                  reason: `Verified against ${rep.repo_id}`,
                };
                return {
                  ...prev,
                  failed: prev.failed.filter((f) => f.unit_id !== uid),
                  passed: [promoted, ...prev.passed],
                };
              });
            }
            onVaultChanged();
          }}
          onRestoredFromQuarantine={() => {
            loadQuarantine();
            onVaultChanged();
          }}
          notify={notify}
        />
      )}
    </ModalOverlay>
  );
};
