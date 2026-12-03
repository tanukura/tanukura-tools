import React, { useEffect, useState } from "react";
import { CheckCircle2, Eye, Loader2, Play, RefreshCw, RotateCcw, XCircle } from "lucide-react";
import { api } from "../api/client";
import { ActionBadge, ModalOverlay } from "../components/Shared";
import type { SyncPlan, SyncResult } from "../types";

interface SyncProps {
  notify: (msg: string, type?: "ok" | "err") => void;
  onNavigate?: (tab: string) => void;
}

export const Sync: React.FC<SyncProps> = ({ notify, onNavigate }) => {
  const [plan, setPlan] = useState<SyncPlan | null>(null);
  const [result, setResult] = useState<SyncResult | null>(null);
  const [loading, setLoading] = useState(true);
  const [running, setRunning] = useState(false);
  const [prune, setPrune] = useState(true);
  const [replaceConflicts, setReplaceConflicts] = useState(false);
  const [hideSynced, setHideSynced] = useState(false);
  const [previewText, setPreviewText] = useState<string | null>(null);

  const loadPlan = async (includePrune = prune) => {
    setLoading(true);
    try {
      const p = await api.planSync(null, includePrune);
      setPlan(p);
    } catch (e) {
      notify(String(e), "err");
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    loadPlan(prune);
  }, [prune]);

  const handleExecute = async () => {
    setRunning(true);
    try {
      const res = await api.executeSync({
        dry_run: false,
        prune,
        replace_conflicts: replaceConflicts,
      });
      setResult(res.result);
      notify(
        `Sync complete: ${res.result.succeeded} applied, ${res.result.skipped} skipped, ${res.result.failed} failed.`,
        res.result.failed > 0 ? "err" : "ok"
      );
      await loadPlan(prune);
    } catch (e) {
      notify(String(e), "err");
    } finally {
      setRunning(false);
    }
  };

  const visibleActions = (plan?.actions || []).filter(
    (a) => !hideSynced || a.action !== "skip_up_to_date"
  );
  const pendingCount = (plan?.actions || []).filter(
    (a) => a.action !== "skip_up_to_date"
  ).length;

  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-center justify-between gap-4">
        <div>
          <h1 className="text-2xl font-bold text-white">Sync Center</h1>
          <p className="text-xs text-slate-400">
            Declarative dry-run diff preview. Review every NTFS link, config update, and stale prune before applying.
          </p>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <button
            onClick={() => loadPlan(prune)}
            disabled={loading}
            className="inline-flex items-center gap-1.5 rounded-lg border border-slate-700 bg-slate-800 px-3 py-2 text-xs text-slate-200 hover:bg-slate-700 cursor-pointer"
          >
            <RefreshCw className={`h-3.5 w-3.5 ${loading ? "animate-spin" : ""}`} />
            Refresh Plan
          </button>
          <button
            onClick={handleExecute}
            disabled={running || loading}
            className="inline-flex items-center gap-1.5 rounded-lg bg-indigo-600 px-4 py-2 text-xs font-semibold text-white hover:bg-indigo-500 disabled:opacity-50 cursor-pointer"
          >
            {running ? <Loader2 className="h-4 w-4 animate-spin" /> : <Play className="h-4 w-4" />}
            Apply Sync ({pendingCount} change{pendingCount === 1 ? "" : "s"})
          </button>
        </div>
      </div>

      {/* Options bar */}
      <div className="flex flex-wrap items-center justify-between gap-4 rounded-xl border border-slate-800 bg-slate-900/60 px-4 py-3 text-xs">
        <div className="flex flex-wrap gap-5">
          <label className="flex items-center gap-2 text-slate-300 cursor-pointer">
            <input type="checkbox" checked={prune} onChange={(e) => setPrune(e.target.checked)} />
            Prune stale managed links
          </label>
          <label className="flex items-center gap-2 text-slate-300 cursor-pointer">
            <input
              type="checkbox"
              checked={replaceConflicts}
              onChange={(e) => setReplaceConflicts(e.target.checked)}
            />
            Replace conflicting unmanaged files
          </label>
          <label className="flex items-center gap-2 text-slate-300 cursor-pointer">
            <input
              type="checkbox"
              checked={hideSynced}
              onChange={(e) => setHideSynced(e.target.checked)}
            />
            Hide already-synced items
          </label>
        </div>
        {plan && (
          <div className="flex flex-wrap gap-1.5">
            {Object.entries(plan.summary).map(([k, v]) => (
              <span key={k} className="inline-flex items-center gap-1">
                <ActionBadge action={k} />
                <span className="text-slate-400 font-mono mr-1">{v}</span>
              </span>
            ))}
          </div>
        )}
      </div>

      {/* Plan Table */}
      <div className="overflow-hidden rounded-xl border border-slate-800 bg-slate-900/60">
        {loading ? (
          <div className="p-10 text-center text-sm text-slate-400">Computing sync plan...</div>
        ) : visibleActions.length === 0 ? (
          <div className="p-10 text-center text-sm text-slate-400">
            {plan?.actions.length
              ? "Everything is already in sync!"
              : "No actions planned yet. Add an application and rules first."}
          </div>
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full text-left text-xs">
              <thead className="border-b border-slate-800 bg-slate-950/60 text-slate-400 uppercase">
                <tr>
                  <th className="px-4 py-3">Action</th>
                  <th className="px-4 py-3">Target</th>
                  <th className="px-4 py-3">Detail</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-800/70">
                {visibleActions.map((act) => (
                  <tr key={act.id} className="hover:bg-slate-800/30">
                    <td className="px-4 py-3 whitespace-nowrap">
                      <ActionBadge action={act.action} />
                    </td>
                    <td className="px-4 py-3 font-mono text-slate-200 break-all">{act.target}</td>
                    <td className="px-4 py-3 text-slate-400">
                      <div className="flex items-center justify-between gap-2">
                        <span>{act.reason}</span>
                        {act.config_preview && (
                          <button
                            onClick={() => setPreviewText(act.config_preview)}
                            className="inline-flex items-center gap-1 text-indigo-400 hover:text-indigo-300 shrink-0 cursor-pointer"
                          >
                            <Eye className="h-3.5 w-3.5" />
                            Diff
                          </button>
                        )}
                      </div>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </div>

      {/* Execution Results */}
      {result && (
        <div className="rounded-xl border border-slate-800 bg-slate-900/70 p-5 space-y-3">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div>
              <h3 className="text-sm font-semibold text-white">Last Sync Execution Log</h3>
              <span className="text-xs text-slate-400">
                {result.succeeded} succeeded · {result.skipped} skipped · {result.failed} failed
              </span>
            </div>
            {result.restore_point_id && (
              <div className="flex items-center gap-2">
                <button
                  onClick={async () => {
                    try {
                      const rev = await api.revertRestorePoint(result.restore_point_id!, false);
                      notify(
                        `Reverted sync (${rev.succeeded} step(s) undone).`,
                        rev.failed > 0 ? "err" : "ok"
                      );
                      await loadPlan(prune);
                    } catch (e) {
                      notify(String(e), "err");
                    }
                  }}
                  className="inline-flex items-center gap-1.5 rounded-lg border border-amber-500/40 bg-amber-500/15 px-3 py-1.5 text-xs font-semibold text-amber-200 hover:bg-amber-500/25 cursor-pointer"
                >
                  <RotateCcw className="h-3.5 w-3.5" />
                  Revert This Sync
                </button>
                {onNavigate && (
                  <button
                    onClick={() => onNavigate("restore")}
                    className="text-xs text-indigo-400 hover:text-indigo-300 cursor-pointer"
                  >
                    All Restore Points →
                  </button>
                )}
              </div>
            )}
          </div>
          <div className="max-h-64 overflow-auto space-y-1.5 text-xs font-mono">
            {result.results
              .filter((r) => r.action !== "skip_up_to_date")
              .map((r) => (
                <div
                  key={r.action_id}
                  className={`flex items-start gap-2 rounded px-3 py-1.5 ${
                    r.success ? "bg-emerald-500/10 text-emerald-200" : "bg-rose-500/10 text-rose-200"
                  }`}
                >
                  {r.success ? (
                    <CheckCircle2 className="h-4 w-4 shrink-0 text-emerald-400 mt-0.5" />
                  ) : (
                    <XCircle className="h-4 w-4 shrink-0 text-rose-400 mt-0.5" />
                  )}
                  <span className="break-all">{r.message}</span>
                </div>
              ))}
          </div>
        </div>
      )}

      {previewText !== null && (
        <ModalOverlay
          onClose={() => setPreviewText(null)}
          className="fixed inset-0 z-50 flex items-center justify-center bg-black/70 p-6"
        >
          <div className="flex max-h-[85vh] w-full max-w-2xl flex-col rounded-xl border border-slate-700 bg-slate-900 shadow-2xl">
            <div className="flex items-center justify-between border-b border-slate-800 px-5 py-3">
              <h3 className="text-sm font-semibold text-white">Config File Preview</h3>
              <button
                onClick={() => setPreviewText(null)}
                className="rounded px-2 py-1 text-xs text-slate-400 hover:bg-slate-800 cursor-pointer"
              >
                Close
              </button>
            </div>
            <pre className="flex-1 overflow-auto p-5 text-xs font-mono text-emerald-200">
              {previewText}
            </pre>
          </div>
        </ModalOverlay>
      )}
    </div>
  );
};
