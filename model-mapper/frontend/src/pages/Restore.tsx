import React, { useEffect, useState } from "react";
import {
  CheckCircle2,
  Eye,
  FileCode2,
  History,
  Loader2,
  Plus,
  RotateCcw,
  ShieldCheck,
  Trash2,
  XCircle,
} from "lucide-react";
import { api } from "../api/client";
import { ModalOverlay } from "../components/Shared";
import type { RestorePoint, RestorePointDetails, RevertResult } from "../types";

interface RestoreProps {
  notify: (msg: string, type?: "ok" | "err") => void;
}

export const Restore: React.FC<RestoreProps> = ({ notify }) => {
  const [points, setPoints] = useState<RestorePoint[]>([]);
  const [loading, setLoading] = useState(true);
  const [manualLabel, setManualLabel] = useState("");
  const [creating, setCreating] = useState(false);

  // Inspect / Preview Revert modal
  const [inspectData, setInspectData] = useState<RestorePointDetails | null>(null);
  const [revertPreview, setRevertPreview] = useState<RevertResult | null>(null);
  const [revertResult, setRevertResult] = useState<RevertResult | null>(null);
  const [revertingId, setRevertingId] = useState<string | null>(null);

  const load = async () => {
    setLoading(true);
    try {
      const res = await api.getRestorePoints();
      setPoints(res.restore_points);
    } catch (e) {
      notify(String(e), "err");
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    load();
  }, []);

  const handleCreateManual = async (e: React.FormEvent) => {
    e.preventDefault();
    setCreating(true);
    try {
      await api.createRestorePoint(manualLabel.trim() || "Manual Restore Point");
      notify("Created manual restore point (saved app configs, env vars, manifest & state).");
      setManualLabel("");
      await load();
    } catch (err) {
      notify(String(err), "err");
    } finally {
      setCreating(false);
    }
  };

  const handleInspect = async (id: string) => {
    try {
      const [det, prev] = await Promise.all([
        api.getRestorePointDetails(id),
        api.revertRestorePoint(id, true),
      ]);
      setInspectData(det);
      setRevertPreview(prev);
    } catch (e) {
      notify(String(e), "err");
    }
  };

  const handleRevert = async (id: string) => {
    setRevertingId(id);
    try {
      const res = await api.revertRestorePoint(id, false);
      setRevertResult(res);
      setInspectData(null);
      setRevertPreview(null);
      notify(
        `Reverted to "${res.label}": ${res.succeeded} step(s) restored, ${res.failed} failed.`,
        res.failed > 0 ? "err" : "ok"
      );
      await load();
    } catch (e) {
      notify(String(e), "err");
    } finally {
      setRevertingId(null);
    }
  };

  const handleDelete = async (id: string) => {
    try {
      await api.deleteRestorePoint(id);
      notify("Deleted restore point.");
      await load();
    } catch (e) {
      notify(String(e), "err");
    }
  };

  const triggerBadge = (trigger: string) => {
    const map: Record<string, string> = {
      sync: "bg-indigo-500/15 text-indigo-300 border-indigo-500/30",
      organize: "bg-amber-500/15 text-amber-300 border-amber-500/30",
      centralize: "bg-emerald-500/15 text-emerald-300 border-emerald-500/30",
      env: "bg-cyan-500/15 text-cyan-300 border-cyan-500/30",
      manual: "bg-violet-500/15 text-violet-300 border-violet-500/30",
    };
    return (
      <span
        className={`rounded border px-1.5 py-0.5 text-[10px] font-semibold uppercase ${
          map[trigger] || "bg-slate-800 text-slate-300 border-slate-700"
        }`}
      >
        {trigger}
      </span>
    );
  };

  return (
    <div className="space-y-6">
      <div>
        <h1 className="text-2xl font-bold text-white">Restore Points</h1>
        <p className="text-xs text-slate-400">
          Automatic lightweight snapshots captured before every Sync, Auto-Organize, Centralize, or Env Var change — revert broken app configs (like ComfyUI&apos;s{" "}
          <code>extra_model_paths.yaml</code>), links, moves, and env vars in one click.
        </p>
      </div>

      {/* Create Manual Snapshot Bar */}
      <form
        onSubmit={handleCreateManual}
        className="flex flex-wrap items-center gap-3 rounded-xl border border-slate-800 bg-slate-900/60 p-4"
      >
        <ShieldCheck className="h-5 w-5 text-emerald-400 shrink-0" />
        <input
          type="text"
          value={manualLabel}
          onChange={(e) => setManualLabel(e.target.value)}
          placeholder="Snapshot label (e.g. Before updating ComfyUI paths)"
          className="flex-1 min-w-[220px] rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-xs text-slate-100 placeholder-slate-500 focus:border-indigo-500 focus:outline-none"
        />
        <button
          type="submit"
          disabled={creating}
          className="inline-flex items-center gap-1.5 rounded-lg bg-indigo-600 px-4 py-2 text-xs font-semibold text-white hover:bg-indigo-500 disabled:opacity-50 cursor-pointer"
        >
          {creating ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <Plus className="h-3.5 w-3.5" />}
          Create Restore Point
        </button>
      </form>

      {/* Last Revert Execution Output */}
      {revertResult && (
        <div className="rounded-xl border border-emerald-500/30 bg-slate-900/80 p-4 space-y-2">
          <div className="flex items-center justify-between text-xs">
            <span className="font-semibold text-white">
              Revert Complete: {revertResult.label}
            </span>
            <span className="text-slate-400">
              {revertResult.succeeded} restored · {revertResult.failed} failed
            </span>
          </div>
          <div className="space-y-1 text-xs font-mono">
            {revertResult.actions.map((a, idx) => (
              <div
                key={idx}
                className={`flex items-start gap-2 rounded px-2.5 py-1.5 ${
                  a.success ? "bg-emerald-500/10 text-emerald-200" : "bg-rose-500/10 text-rose-200"
                }`}
              >
                {a.success ? (
                  <CheckCircle2 className="h-3.5 w-3.5 shrink-0 text-emerald-400 mt-0.5" />
                ) : (
                  <XCircle className="h-3.5 w-3.5 shrink-0 text-rose-400 mt-0.5" />
                )}
                <span className="break-all">{a.message}</span>
              </div>
            ))}
          </div>
        </div>
      )}

      {/* Restore Points Timeline */}
      <div className="space-y-3">
        {loading ? (
          <div className="rounded-xl border border-slate-800 bg-slate-900/60 p-10 text-center text-sm text-slate-400">
            Loading restore points...
          </div>
        ) : points.length === 0 ? (
          <div className="rounded-xl border border-dashed border-slate-800 bg-slate-900/40 p-10 text-center text-sm text-slate-400">
            No restore points yet. One is created automatically before every Sync, Organize, or Centralize — or create a manual checkpoint above.
          </div>
        ) : (
          points.map((rp) => (
            <div
              key={rp.id}
              className="flex flex-wrap items-center justify-between gap-4 rounded-xl border border-slate-800 bg-slate-900/70 px-5 py-4 hover:border-slate-700 transition"
            >
              <div className="space-y-1 min-w-0">
                <div className="flex flex-wrap items-center gap-2">
                  <History className="h-4 w-4 text-indigo-400 shrink-0" />
                  <span className="text-sm font-semibold text-white">{rp.label}</span>
                  {triggerBadge(rp.trigger)}
                  {rp.reverted_at && (
                    <span className="rounded bg-emerald-500/15 border border-emerald-500/30 px-1.5 py-0.5 text-[10px] text-emerald-300">
                      Reverted {new Date(rp.reverted_at).toLocaleTimeString()}
                    </span>
                  )}
                </div>
                <div className="flex flex-wrap items-center gap-3 text-[11px] text-slate-400">
                  <span>{new Date(rp.created_at).toLocaleString()}</span>
                  <span className="font-mono text-slate-500">{rp.id}</span>
                  <span>
                    · {rp.config_backups.length} config file(s) · {rp.undo_ops.length} link/move op(s) ·{" "}
                    {rp.env_backups.length} env var(s)
                  </span>
                </div>
                {rp.config_backups.length > 0 && (
                  <div className="flex flex-wrap gap-1.5 pt-0.5">
                    {rp.config_backups.map((cb, idx) => (
                      <span
                        key={idx}
                        className="inline-flex items-center gap-1 rounded bg-slate-950 border border-slate-800 px-2 py-0.5 text-[10px] font-mono text-indigo-300"
                      >
                        <FileCode2 className="h-3 w-3" />
                        {cb.target_path}
                      </span>
                    ))}
                  </div>
                )}
              </div>

              <div className="flex items-center gap-2 shrink-0">
                <button
                  onClick={() => handleInspect(rp.id)}
                  className="inline-flex items-center gap-1 rounded-lg border border-slate-700 bg-slate-800 px-3 py-1.5 text-xs text-slate-200 hover:bg-slate-700 cursor-pointer"
                >
                  <Eye className="h-3.5 w-3.5" />
                  Inspect &amp; Preview
                </button>
                <button
                  onClick={() => handleRevert(rp.id)}
                  disabled={revertingId === rp.id}
                  className="inline-flex items-center gap-1.5 rounded-lg bg-amber-600 px-3.5 py-1.5 text-xs font-semibold text-white hover:bg-amber-500 disabled:opacity-50 cursor-pointer"
                >
                  {revertingId === rp.id ? (
                    <Loader2 className="h-3.5 w-3.5 animate-spin" />
                  ) : (
                    <RotateCcw className="h-3.5 w-3.5" />
                  )}
                  Revert
                </button>
                <button
                  onClick={() => handleDelete(rp.id)}
                  title="Delete restore point"
                  className="rounded p-1.5 text-slate-400 hover:bg-rose-500/15 hover:text-rose-400 cursor-pointer"
                >
                  <Trash2 className="h-3.5 w-3.5" />
                </button>
              </div>
            </div>
          ))
        )}
      </div>

      {/* Inspect & Revert Dry-Run Preview Modal */}
      {inspectData && revertPreview && (
        <ModalOverlay
          onClose={() => {
            setInspectData(null);
            setRevertPreview(null);
          }}
          className="fixed inset-0 z-50 flex items-center justify-center bg-black/75 p-6"
        >
          <div className="flex max-h-[88vh] w-full max-w-3xl flex-col rounded-xl border border-slate-700 bg-slate-900 shadow-2xl">
            <div className="flex items-center justify-between border-b border-slate-800 px-5 py-4">
              <div>
                <h3 className="text-base font-semibold text-white">
                  Revert Preview: {inspectData.restore_point.label}
                </h3>
                <p className="text-xs text-slate-400 font-mono">
                  {inspectData.restore_point.id} ·{" "}
                  {new Date(inspectData.restore_point.created_at).toLocaleString()}
                </p>
              </div>
              <button
                onClick={() => {
                  setInspectData(null);
                  setRevertPreview(null);
                }}
                className="rounded px-2 py-1 text-xs text-slate-400 hover:bg-slate-800 cursor-pointer"
              >
                Close
              </button>
            </div>

            <div className="flex-1 overflow-auto p-5 space-y-5">
              {/* Planned Revert Steps */}
              <div className="space-y-2">
                <h4 className="text-xs font-semibold uppercase tracking-wider text-slate-400">
                  Steps That Will Run ({revertPreview.actions.length})
                </h4>
                <div className="space-y-1.5 text-xs font-mono">
                  {revertPreview.actions.map((a, idx) => (
                    <div
                      key={idx}
                      className="rounded border border-slate-800 bg-slate-950/70 px-3 py-2 text-slate-200 break-all"
                    >
                      <span className="mr-2 rounded bg-slate-800 px-1.5 py-0.5 text-[10px] uppercase text-indigo-300">
                        {a.kind}
                      </span>
                      {a.message.replace("[dry-run] ", "")}
                    </div>
                  ))}
                </div>
              </div>

              {/* Config File Backups (Before vs Current) */}
              {inspectData.config_previews.length > 0 && (
                <div className="space-y-3">
                  <h4 className="text-xs font-semibold uppercase tracking-wider text-slate-400">
                    Backed-Up Config Files
                  </h4>
                  {inspectData.config_previews.map((cp, idx) => (
                    <div
                      key={idx}
                      className="rounded-lg border border-slate-800 bg-slate-950/60 p-3 space-y-2"
                    >
                      <div className="text-xs font-mono text-indigo-300">{cp.target_path}</div>
                      {cp.existed_before ? (
                        <pre className="max-h-48 overflow-auto rounded bg-slate-950 p-3 text-[11px] font-mono text-emerald-200 border border-slate-800">
                          {cp.before_content || "(empty file)"}
                        </pre>
                      ) : (
                        <div className="text-xs text-amber-300">
                          This file did not exist before — reverting will remove it cleanly.
                        </div>
                      )}
                    </div>
                  ))}
                </div>
              )}
            </div>

            <div className="flex justify-end gap-2 border-t border-slate-800 px-5 py-3">
              <button
                onClick={() => {
                  setInspectData(null);
                  setRevertPreview(null);
                }}
                className="rounded-lg border border-slate-700 px-4 py-2 text-xs text-slate-300 cursor-pointer"
              >
                Cancel
              </button>
              <button
                onClick={() => handleRevert(inspectData.restore_point.id)}
                disabled={revertingId === inspectData.restore_point.id}
                className="inline-flex items-center gap-1.5 rounded-lg bg-amber-600 px-4 py-2 text-xs font-semibold text-white hover:bg-amber-500 cursor-pointer"
              >
                <RotateCcw className="h-3.5 w-3.5" />
                Confirm &amp; Revert Now
              </button>
            </div>
          </div>
        </ModalOverlay>
      )}
    </div>
  );
};
