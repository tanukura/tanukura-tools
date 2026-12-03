import React, { useEffect, useState } from "react";
import {
  AlertTriangle,
  CheckCircle2,
  ExternalLink,
  Info,
  RefreshCw,
  ShieldCheck,
  XCircle,
} from "lucide-react";
import { api } from "../api/client";
import type { DiagnosticCheck, DoctorReport } from "../types";

interface DoctorProps {
  onNavigate: (tab: string) => void;
  notify: (msg: string, type?: "ok" | "err") => void;
}

export const Doctor: React.FC<DoctorProps> = ({ onNavigate, notify }) => {
  const [report, setReport] = useState<DoctorReport | null>(null);
  const [loading, setLoading] = useState(true);

  const load = async () => {
    setLoading(true);
    try {
      const r = await api.getDoctor();
      setReport(r);
    } catch (e) {
      notify(String(e), "err");
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    load();
  }, []);

  const handleAction = async (chk: DiagnosticCheck) => {
    try {
      if (chk.action_hint === "open_dev_settings") {
        await api.openDevSettings();
        notify("Opened Windows Developer Settings.");
      } else if (chk.action_hint === "enforce_readonly") {
        await api.setReadOnly(true);
        notify("Locked all vault master models Read-Only.");
        await load();
      } else if (chk.action_hint === "run_sync") {
        onNavigate("sync");
      } else if (chk.action_hint === "set_hf_home") {
        const rec = String(chk.meta?.recommended || "");
        if (rec) {
          await api.setEnvVar("HF_HOME", rec);
          notify(`Set HF_HOME=${rec} (Windows User Env Var).`);
          await load();
        }
      }
    } catch (e) {
      notify(String(e), "err");
    }
  };

  const iconFor = (status: DiagnosticCheck["status"]) => {
    if (status === "ok") return <CheckCircle2 className="h-5 w-5 text-emerald-400 shrink-0" />;
    if (status === "warning") return <AlertTriangle className="h-5 w-5 text-amber-400 shrink-0" />;
    if (status === "error") return <XCircle className="h-5 w-5 text-rose-400 shrink-0" />;
    return <Info className="h-5 w-5 text-sky-400 shrink-0" />;
  };

  const actionLabel = (hint: string) => {
    switch (hint) {
      case "open_dev_settings":
        return "Open Windows Developer Settings";
      case "enforce_readonly":
        return "Lock All Masters Read-Only";
      case "run_sync":
        return "Go to Sync Center";
      case "set_hf_home":
        return "Set HF_HOME to Vault";
      default:
        return "";
    }
  };

  return (
    <div className="space-y-6">
      <div className="flex items-center justify-between">
        <div>
          <h1 className="text-2xl font-bold text-white">Diagnostics & Safety (Doctor)</h1>
          <p className="text-xs text-slate-400">
            Verify Windows Developer Mode, NTFS volumes, broken/drifted links, Read-Only protection, and shared cache env vars.
          </p>
        </div>
        <button
          onClick={load}
          disabled={loading}
          className="inline-flex items-center gap-1.5 rounded-lg border border-slate-700 bg-slate-800 px-3 py-2 text-xs text-slate-200 hover:bg-slate-700 cursor-pointer"
        >
          <RefreshCw className={`h-3.5 w-3.5 ${loading ? "animate-spin" : ""}`} />
          Re-run Checks
        </button>
      </div>

      {report && (
        <>
          {/* Environment Summary Strip */}
          <div className="grid grid-cols-1 gap-3 sm:grid-cols-3">
            <div className="rounded-xl border border-slate-800 bg-slate-900/60 p-4">
              <div className="text-[11px] text-slate-400 uppercase">Developer Mode</div>
              <div className="mt-1 text-sm font-semibold text-white">
                {report.developer_mode ? "Enabled" : "Disabled"}
              </div>
              <div className="mt-0.5 text-[11px] text-slate-500">
                Cross-drive file Symlinks:{" "}
                {report.can_create_symlinks ? "Available" : "Needs Dev Mode"}
              </div>
            </div>
            <div className="rounded-xl border border-slate-800 bg-slate-900/60 p-4">
              <div className="text-[11px] text-slate-400 uppercase">HF_HOME</div>
              <div className="mt-1 text-xs font-mono text-slate-200 truncate">
                {report.hf_home || "(not set)"}
              </div>
            </div>
            <div className="rounded-xl border border-slate-800 bg-slate-900/60 p-4">
              <div className="text-[11px] text-slate-400 uppercase">OLLAMA_MODELS</div>
              <div className="mt-1 text-xs font-mono text-slate-200 truncate">
                {report.ollama_models || "(default ~/.ollama/models)"}
              </div>
            </div>
          </div>

          {/* Checks List */}
          <div className="space-y-3">
            {report.checks.map((chk) => (
              <div
                key={chk.id}
                className="flex flex-wrap items-start justify-between gap-4 rounded-xl border border-slate-800 bg-slate-900/60 p-4"
              >
                <div className="flex items-start gap-3">
                  {iconFor(chk.status)}
                  <div>
                    <h3 className="text-sm font-semibold text-white">{chk.title}</h3>
                    <p className="mt-0.5 text-xs text-slate-300">{chk.summary}</p>
                    {chk.details && (
                      <p className="mt-1 text-xs text-slate-500">{chk.details}</p>
                    )}
                  </div>
                </div>
                {chk.action_hint && actionLabel(chk.action_hint) && (
                  <button
                    onClick={() => handleAction(chk)}
                    className="inline-flex items-center gap-1.5 rounded-lg border border-indigo-500/30 bg-indigo-500/15 px-3 py-1.5 text-xs font-medium text-indigo-300 hover:bg-indigo-500/25 cursor-pointer"
                  >
                    {chk.action_hint === "open_dev_settings" ? (
                      <ExternalLink className="h-3.5 w-3.5" />
                    ) : (
                      <ShieldCheck className="h-3.5 w-3.5" />
                    )}
                    {actionLabel(chk.action_hint)}
                  </button>
                )}
              </div>
            ))}
          </div>

          {/* Broken or Drifted details */}
          {(report.broken_links.length > 0 || report.drifted_links.length > 0) && (
            <div className="rounded-xl border border-rose-500/30 bg-rose-950/20 p-5 space-y-3">
              <h3 className="text-sm font-semibold text-rose-300">
                Links Requiring Attention ({report.broken_links.length + report.drifted_links.length})
              </h3>
              <div className="space-y-2 text-xs font-mono">
                {[...report.broken_links, ...report.drifted_links].map((item, idx) => (
                  <div key={idx} className="rounded bg-slate-950/70 p-2.5 text-slate-300">
                    <div className="text-rose-300">{item.reason}</div>
                    <div className="truncate">Target: {item.target}</div>
                    <div className="truncate text-slate-500">Vault: {item.source}</div>
                  </div>
                ))}
              </div>
            </div>
          )}
        </>
      )}
    </div>
  );
};
