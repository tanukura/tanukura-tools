import React, { useEffect, useState } from "react";
import {
  Boxes,
  FileCode2,
  FolderOpen,
  HardDrive,
  Link2,
  RefreshCw,
  ShieldCheck,
  Sparkles,
} from "lucide-react";
import { api, formatBytes } from "../api/client";
import { ModalOverlay } from "../components/Shared";
import type { VaultStats } from "../types";

interface DashboardProps {
  onNavigate: (tab: string) => void;
  notify: (msg: string, type?: "ok" | "err") => void;
}

export const Dashboard: React.FC<DashboardProps> = ({ onNavigate, notify }) => {
  const [stats, setStats] = useState<VaultStats | null>(null);
  const [meta, setMeta] = useState({
    last_sync_at: null as string | null,
    apps_count: 0,
    enabled_apps_count: 0,
    rules_count: 0,
    mappings_count: 0,
  });
  const [loading, setLoading] = useState(true);
  const [yamlModal, setYamlModal] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const load = async () => {
    setLoading(true);
    try {
      const data = await api.getVaultStats();
      setStats(data.stats);
      setMeta({
        last_sync_at: data.last_sync_at,
        apps_count: data.apps_count,
        enabled_apps_count: data.enabled_apps_count,
        rules_count: data.rules_count,
        mappings_count: data.mappings_count,
      });
    } catch (e) {
      notify(String(e), "err");
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    load();
  }, []);

  const handleProtectAll = async () => {
    setBusy(true);
    try {
      await api.setReadOnly(true);
      notify("Applied Read-Only protection to all vault master files.");
      await load();
    } catch (e) {
      notify(String(e), "err");
    } finally {
      setBusy(false);
    }
  };

  const handleShowYaml = async () => {
    try {
      const res = await api.getManifestYaml();
      setYamlModal(res.yaml);
    } catch (e) {
      notify(String(e), "err");
    }
  };

  if (loading || !stats) {
    return (
      <div className="flex h-64 items-center justify-center text-slate-400">
        Loading vault overview...
      </div>
    );
  }

  const catEntries = Object.entries(stats.category_bytes).sort((a, b) => b[1] - a[1]);
  const maxCatBytes = Math.max(...catEntries.map(([, b]) => b), 1);

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-4">
        <div>
          <h1 className="text-2xl font-bold tracking-tight text-white">Model Vault Overview</h1>
          <div className="mt-1 flex items-center gap-2 text-xs text-slate-400 font-mono">
            <span>{stats.vault_root}</span>
            <span className="rounded bg-slate-800 px-1.5 py-0.5 text-slate-300">
              {stats.drive} {stats.filesystem}
            </span>
          </div>
        </div>
        <div className="flex flex-wrap gap-2">
          <button
            onClick={() => api.openExplorer(stats.vault_root)}
            className="inline-flex items-center gap-1.5 rounded-lg border border-slate-700 bg-slate-800/80 px-3 py-2 text-xs font-medium text-slate-200 hover:bg-slate-700 cursor-pointer"
          >
            <FolderOpen className="h-4 w-4 text-slate-400" />
            Open Vault
          </button>
          <button
            onClick={handleShowYaml}
            className="inline-flex items-center gap-1.5 rounded-lg border border-slate-700 bg-slate-800/80 px-3 py-2 text-xs font-medium text-slate-200 hover:bg-slate-700 cursor-pointer"
          >
            <FileCode2 className="h-4 w-4 text-slate-400" />
            Manifest YAML
          </button>
          <button
            onClick={handleProtectAll}
            disabled={busy}
            className="inline-flex items-center gap-1.5 rounded-lg border border-emerald-500/30 bg-emerald-500/10 px-3 py-2 text-xs font-medium text-emerald-300 hover:bg-emerald-500/20 cursor-pointer disabled:opacity-50"
          >
            <ShieldCheck className="h-4 w-4" />
            Lock Masters Read-Only
          </button>
          <button
            onClick={() => onNavigate("sync")}
            className="inline-flex items-center gap-1.5 rounded-lg bg-indigo-600 px-4 py-2 text-xs font-semibold text-white hover:bg-indigo-500 shadow-lg shadow-indigo-950/50 cursor-pointer"
          >
            <RefreshCw className="h-4 w-4" />
            Preview & Sync
          </button>
        </div>
      </div>

      {/* Hero Stats */}
      <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 xl:grid-cols-4">
        <div className="rounded-xl border border-emerald-500/25 bg-gradient-to-br from-emerald-950/40 to-slate-900/90 p-5">
          <div className="flex items-center justify-between text-xs font-medium text-emerald-300">
            <span>Disk Space Saved</span>
            <Sparkles className="h-4 w-4" />
          </div>
          <div className="mt-2 text-3xl font-bold text-white">{formatBytes(stats.saved_bytes)}</div>
          <div className="mt-1 space-y-0.5 text-[11px] text-slate-400">
            <div>
              {formatBytes(stats.reclaimed_bytes)} reclaimed ({stats.deduplicated_count} dup
              {stats.deduplicated_count === 1 ? "" : "s"} deleted)
            </div>
            <div>
              {formatBytes(stats.duplication_avoided_bytes)} shared-app avoided ·{" "}
              {formatBytes(stats.linked_footprint_bytes)} linked
            </div>
          </div>
        </div>

        <div className="rounded-xl border border-slate-800 bg-slate-900/70 p-5">
          <div className="flex items-center justify-between text-xs font-medium text-slate-400">
            <span>Vault Footprint</span>
            <HardDrive className="h-4 w-4 text-indigo-400" />
          </div>
          <div className="mt-2 text-3xl font-bold text-white">
            {formatBytes(stats.physical_bytes)}
          </div>
          <div className="mt-1 text-xs text-slate-400">{stats.total_models} master model files</div>
        </div>

        <div className="rounded-xl border border-slate-800 bg-slate-900/70 p-5">
          <div className="flex items-center justify-between text-xs font-medium text-slate-400">
            <span>Managed Links</span>
            <Link2 className="h-4 w-4 text-sky-400" />
          </div>
          <div className="mt-2 text-3xl font-bold text-white">{stats.active_links}</div>
          <div className="mt-1 text-xs text-slate-400">
            {stats.broken_links > 0 ? (
              <span className="text-rose-400">{stats.broken_links} broken link(s)</span>
            ) : (
              <span className="text-emerald-400">All links healthy</span>
            )}
          </div>
        </div>

        <div className="rounded-xl border border-slate-800 bg-slate-900/70 p-5">
          <div className="flex items-center justify-between text-xs font-medium text-slate-400">
            <span>Connected Apps</span>
            <Boxes className="h-4 w-4 text-violet-400" />
          </div>
          <div className="mt-2 text-3xl font-bold text-white">
            {meta.enabled_apps_count}
            <span className="text-base font-normal text-slate-500"> / {meta.apps_count}</span>
          </div>
          <div className="mt-1 text-xs text-slate-400">
            {meta.rules_count} rules · {meta.mappings_count} explicit pins
          </div>
        </div>
      </div>

      {/* Category Breakdown + Quick Guide */}
      <div className="grid grid-cols-1 gap-6 lg:grid-cols-3">
        <div className="lg:col-span-2 rounded-xl border border-slate-800 bg-slate-900/60 p-5">
          <div className="flex items-center justify-between mb-4">
            <h2 className="text-sm font-semibold text-slate-200">Storage by Vault Category</h2>
            <button
              onClick={() => onNavigate("vault")}
              className="text-xs text-indigo-400 hover:text-indigo-300 cursor-pointer"
            >
              Browse Vault →
            </button>
          </div>
          {catEntries.length === 0 ? (
            <div className="rounded-lg border border-dashed border-slate-800 p-8 text-center text-sm text-slate-400">
              Your vault doesn&apos;t have any model files yet. Use{" "}
              <button
                onClick={() => onNavigate("ingest")}
                className="text-indigo-400 underline cursor-pointer"
              >
                Ingest / Adopt
              </button>{" "}
              to move existing scattered models into the vault and link them back automatically.
            </div>
          ) : (
            <div className="space-y-3">
              {catEntries.map(([cat, bytes]) => {
                const count = stats.category_counts[cat] || 0;
                const pct = Math.max(4, Math.round((bytes / maxCatBytes) * 100));
                return (
                  <div key={cat}>
                    <div className="flex justify-between text-xs mb-1">
                      <span className="font-medium text-slate-200">{cat}</span>
                      <span className="text-slate-400">
                        {count} file{count === 1 ? "" : "s"} ·{" "}
                        <strong className="text-slate-200">{formatBytes(bytes)}</strong>
                      </span>
                    </div>
                    <div className="h-2 w-full overflow-hidden rounded-full bg-slate-800">
                      <div
                        className="h-full rounded-full bg-gradient-to-r from-indigo-500 to-sky-400"
                        style={{ width: `${pct}%` }}
                      />
                    </div>
                  </div>
                );
              })}
            </div>
          )}
        </div>

        <div className="rounded-xl border border-slate-800 bg-slate-900/60 p-5 space-y-4">
          <h2 className="text-sm font-semibold text-slate-200">Quick Workflow</h2>
          <ol className="space-y-3 text-xs text-slate-300">
            <li className="flex gap-2.5">
              <span className="flex h-5 w-5 shrink-0 items-center justify-center rounded-full bg-indigo-500/20 text-indigo-300 font-bold">
                1
              </span>
              <div>
                <button
                  onClick={() => onNavigate("apps")}
                  className="font-semibold text-white hover:text-indigo-300 cursor-pointer"
                >
                  Add Applications
                </button>
                <p className="text-slate-400">
                  Connect ComfyUI, LM Studio, llama.cpp, Ollama, Forge, or HuggingFace cache.
                </p>
              </div>
            </li>
            <li className="flex gap-2.5">
              <span className="flex h-5 w-5 shrink-0 items-center justify-center rounded-full bg-indigo-500/20 text-indigo-300 font-bold">
                2
              </span>
              <div>
                <button
                  onClick={() => onNavigate("ingest")}
                  className="font-semibold text-white hover:text-indigo-300 cursor-pointer"
                >
                  Adopt Existing Models
                </button>
                <p className="text-slate-400">
                  Move scattered weights into the vault, deduplicate copies, and link them back.
                </p>
              </div>
            </li>
            <li className="flex gap-2.5">
              <span className="flex h-5 w-5 shrink-0 items-center justify-center rounded-full bg-indigo-500/20 text-indigo-300 font-bold">
                3
              </span>
              <div>
                <button
                  onClick={() => onNavigate("sync")}
                  className="font-semibold text-white hover:text-indigo-300 cursor-pointer"
                >
                  Sync Declaratively
                </button>
                <p className="text-slate-400">
                  Preview & apply NTFS Hard Links, Junctions, Symlinks, and ComfyUI configs.
                </p>
              </div>
            </li>
          </ol>

          <div className="border-t border-slate-800 pt-3 text-[11px] text-slate-500">
            Last sync: {meta.last_sync_at ? new Date(meta.last_sync_at).toLocaleString() : "Never"}
            {stats.unprotected_count > 0 && (
              <div className="mt-1 text-amber-400">
                ⚠ {stats.unprotected_count} writable master file(s) in vault
              </div>
            )}
          </div>
        </div>
      </div>

      {yamlModal !== null && (
        <ModalOverlay
          onClose={() => setYamlModal(null)}
          className="fixed inset-0 z-50 flex items-center justify-center bg-black/70 p-6"
        >
          <div className="flex max-h-[85vh] w-full max-w-3xl flex-col rounded-xl border border-slate-700 bg-slate-900 shadow-2xl">
            <div className="flex items-center justify-between border-b border-slate-800 px-5 py-3">
              <h3 className="text-sm font-semibold text-white">model-mapper.yaml</h3>
              <button
                onClick={() => setYamlModal(null)}
                className="rounded px-2 py-1 text-xs text-slate-400 hover:bg-slate-800 hover:text-white cursor-pointer"
              >
                Close
              </button>
            </div>
            <pre className="flex-1 overflow-auto p-5 text-xs font-mono text-indigo-200">
              {yamlModal}
            </pre>
          </div>
        </ModalOverlay>
      )}
    </div>
  );
};
