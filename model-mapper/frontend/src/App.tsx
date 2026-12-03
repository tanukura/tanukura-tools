import React, { useEffect, useState } from "react";
import {
  Activity,
  ArrowRightLeft,
  Boxes,
  Database,
  FolderPlus,
  History,
  LayoutDashboard,
  Link2,
  Network,
  RefreshCw,
  Terminal,
} from "lucide-react";
import { api } from "./api/client";
import { LogDrawer } from "./components/LogDrawer";
import { ModalOverlay, PathInput } from "./components/Shared";
import { Apps } from "./pages/Apps";
import { Dashboard } from "./pages/Dashboard";
import { Doctor } from "./pages/Doctor";
import { Ingest } from "./pages/Ingest";
import { MapGraph } from "./pages/MapGraph";
import { Mappings } from "./pages/Mappings";
import { Restore } from "./pages/Restore";
import { Sync } from "./pages/Sync";
import { Vault } from "./pages/Vault";
import type { UserSettings } from "./types";

type NavTab = "dashboard" | "vault" | "graph" | "apps" | "mappings" | "ingest" | "sync" | "restore" | "doctor";

export default function App() {
  const [tab, setTab] = useState<NavTab>("dashboard");
  const [settings, setSettings] = useState<UserSettings | null>(null);
  const [vaultReady, setVaultReady] = useState(false);
  const [loading, setLoading] = useState(true);
  const [vaultInput, setVaultInput] = useState("D:\\Models");
  const [showVaultSwitch, setShowVaultSwitch] = useState(false);
  const [logsOpen, setLogsOpen] = useState(false);
  const [logStats, setLogStats] = useState({ count: 0, errors: 0, verbose: true });
  const [toast, setToast] = useState<{ msg: string; type: "ok" | "err" } | null>(null);

  const notify = (msg: string, type: "ok" | "err" = "ok") => {
    setToast({ msg, type });
    setTimeout(() => {
      setToast((prev) => (prev?.msg === msg ? null : prev));
    }, 4500);
  };

  const loadSettings = async () => {
    setLoading(true);
    try {
      const res = await api.getSettings();
      setSettings(res.settings);
      setVaultReady(Boolean(res.settings.active_vault && res.active_vault_exists));
      if (res.settings.active_vault) setVaultInput(res.settings.active_vault);
    } catch (e) {
      notify(String(e), "err");
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    loadSettings();
  }, []);

  const saveVaultSwitch = async () => {
    if (!vaultInput.trim()) return;
    try {
      await api.initVault(vaultInput.trim(), true);
      notify(`Model Vault ready at ${vaultInput.trim()}`);
      setShowVaultSwitch(false);
      await loadSettings();
    } catch (err) {
      notify(String(err), "err");
    }
  };

  const handleInitVault = async (e: React.FormEvent) => {
    e.preventDefault();
    await saveVaultSwitch();
  };

  const navItems: Array<{ id: NavTab; label: string; icon: React.ReactNode }> = [
    { id: "dashboard", label: "Dashboard", icon: <LayoutDashboard className="h-4 w-4" /> },
    { id: "vault", label: "Vault Browser", icon: <Database className="h-4 w-4" /> },
    { id: "graph", label: "Node Map", icon: <Network className="h-4 w-4" /> },
    { id: "apps", label: "Applications", icon: <Boxes className="h-4 w-4" /> },
    { id: "mappings", label: "Rules & Links", icon: <Link2 className="h-4 w-4" /> },
    { id: "ingest", label: "Discover & Pull", icon: <ArrowRightLeft className="h-4 w-4" /> },
    { id: "sync", label: "Sync Center", icon: <RefreshCw className="h-4 w-4" /> },
    { id: "restore", label: "Restore Points", icon: <History className="h-4 w-4" /> },
    { id: "doctor", label: "Doctor", icon: <Activity className="h-4 w-4" /> },
  ];

  if (loading) {
    return (
      <div className="flex h-screen items-center justify-center bg-[#0b0f17] text-slate-400">
        Initializing model-mapper...
      </div>
    );
  }

  // First-run Vault Onboarding Screen
  if (!vaultReady) {
    return (
      <div className="flex min-h-screen items-center justify-center bg-[#0b0f17] p-6">
        <div className="w-full max-w-xl rounded-2xl border border-slate-800 bg-slate-900/80 p-8 shadow-2xl space-y-6">
          <div className="flex items-center gap-3">
            <img src="/favicon.svg" alt="Tanukura hanko seal" className="h-11 w-11 shrink-0 drop-shadow-md" />
            <div>
              <h1 className="text-xl font-bold text-white">Welcome to model-mapper</h1>
              <p className="text-xs text-slate-400">
                Single source of truth for all your AI & LLM weights on Windows NTFS.
              </p>
            </div>
          </div>

          <form onSubmit={handleInitVault} className="space-y-4">
            <div className="space-y-1.5">
              <label className="text-xs font-medium text-slate-300">
                Choose your Central Model Vault Directory
              </label>
              <PathInput
                value={vaultInput}
                onChange={setVaultInput}
                placeholder="D:\Models"
                mode="folder"
              />
              <p className="text-[11px] text-slate-500">
                We&apos;ll organize it into app-agnostic folders (<code>gguf</code>,{" "}
                <code>hf_cache</code>, <code>diffusion/flux</code>, <code>diffusion/sdxl</code>,{" "}
                <code>loras</code>, <code>vae</code>, <code>encoders</code>, <code>controlnet</code>) and save{" "}
                <code>model-mapper.yaml</code> right inside.
              </p>
            </div>
            <button
              type="submit"
              className="w-full inline-flex items-center justify-center gap-2 rounded-lg bg-indigo-600 py-2.5 text-sm font-semibold text-white hover:bg-indigo-500 cursor-pointer"
            >
              <FolderPlus className="h-4 w-4" />
              Initialize / Open Model Vault
            </button>
          </form>

          {settings && settings.recent_vaults.length > 0 && (
            <div className="border-t border-slate-800 pt-4 space-y-2">
              <div className="text-xs text-slate-400">Recent Vaults</div>
              {settings.recent_vaults.map((rv) => (
                <button
                  key={rv}
                  onClick={async () => {
                    try {
                      await api.selectVault(rv);
                      await loadSettings();
                    } catch (e) {
                      notify(String(e), "err");
                    }
                  }}
                  className="block w-full rounded-lg border border-slate-800 bg-slate-950/60 px-3 py-2 text-left text-xs font-mono text-slate-300 hover:border-indigo-500/40 cursor-pointer"
                >
                  {rv}
                </button>
              ))}
            </div>
          )}
        </div>
      </div>
    );
  }

  return (
    <div className="flex h-screen overflow-hidden bg-[#0b0f17] text-slate-100">
      {/* Sidebar */}
      <aside className="flex w-60 shrink-0 flex-col border-r border-slate-800/80 bg-[#0d121c]">
        <div className="flex items-center gap-2.5 px-5 py-5 border-b border-slate-800/70">
          <img src="/favicon.svg" alt="Tanukura hanko seal" className="h-8 w-8 shrink-0 drop-shadow-md" />
          <div>
            <div className="text-sm font-bold tracking-tight text-white">model-mapper</div>
            <div className="text-[10px] text-slate-500">NTFS Model Vault</div>
          </div>
        </div>

        <nav className="flex-1 space-y-1 p-3">
          {navItems.map((item) => {
            const active = tab === item.id;
            return (
              <button
                key={item.id}
                onClick={() => setTab(item.id)}
                className={`flex w-full items-center gap-2.5 rounded-lg px-3 py-2 text-xs font-medium transition cursor-pointer ${
                  active
                    ? "bg-indigo-600/20 text-indigo-300 border border-indigo-500/30"
                    : "text-slate-400 hover:bg-slate-800/60 hover:text-slate-200 border border-transparent"
                }`}
              >
                {item.icon}
                {item.label}
              </button>
            );
          })}
        </nav>

        {/* Active Vault & Logs Footer */}
        <div className="border-t border-slate-800/80 p-3 space-y-2">
          <button
            onClick={() => setLogsOpen((o) => !o)}
            className={`flex w-full items-center justify-between rounded-lg border px-2.5 py-2 text-xs font-medium transition cursor-pointer ${
              logsOpen
                ? "border-indigo-500/40 bg-indigo-500/15 text-indigo-300"
                : "border-slate-800 bg-slate-900/70 text-slate-300 hover:border-slate-700"
            }`}
          >
            <span className="inline-flex items-center gap-2">
              <Terminal className="h-3.5 w-3.5 text-indigo-400" />
              Activity Log
            </span>
            <span className="inline-flex items-center gap-1.5">
              {logStats.errors > 0 && (
                <span className="rounded-full bg-rose-500/20 px-1.5 text-[10px] font-bold text-rose-300">
                  {logStats.errors} err
                </span>
              )}
              <span className="rounded bg-slate-800 px-1.5 py-0.5 text-[10px] font-mono text-slate-400">
                {logStats.verbose ? "VERBOSE" : "INFO"}
              </span>
            </span>
          </button>

          <button
            onClick={() => setShowVaultSwitch(true)}
            className="w-full rounded-lg border border-slate-800 bg-slate-900/70 p-2.5 text-left hover:border-indigo-500/40 transition cursor-pointer"
          >
            <div className="text-[10px] uppercase tracking-wider text-slate-500">Active Vault</div>
            <div className="mt-0.5 truncate text-xs font-mono text-slate-200">
              {settings?.active_vault}
            </div>
          </button>
        </div>
      </aside>

      {/* Main Content + Bottom Live Log Drawer */}
      <div className="flex flex-1 flex-col overflow-hidden">
        <main
          className={
            tab === "graph"
              ? "flex flex-1 flex-col overflow-hidden p-5"
              : tab === "vault"
              ? "flex-1 overflow-auto px-7 pb-7 pt-0"
              : "flex-1 overflow-y-auto p-7"
          }
        >
          <div
            className={
              tab === "graph"
                ? "flex flex-1 flex-col min-h-0 w-full"
                : tab === "vault"
                ? "w-full"
                : "mx-auto max-w-6xl"
            }
          >
            {tab === "dashboard" && (
              <Dashboard onNavigate={(t) => setTab(t as NavTab)} notify={notify} />
            )}
            {tab === "vault" && <Vault notify={notify} />}
            {tab === "graph" && <MapGraph notify={notify} onNavigate={(t) => setTab(t as NavTab)} />}
            {tab === "apps" && <Apps notify={notify} />}
            {tab === "mappings" && <Mappings notify={notify} />}
            {tab === "ingest" && <Ingest notify={notify} />}
            {tab === "sync" && <Sync notify={notify} onNavigate={(t) => setTab(t as NavTab)} />}
            {tab === "restore" && <Restore notify={notify} />}
            {tab === "doctor" && (
              <Doctor onNavigate={(t) => setTab(t as NavTab)} notify={notify} />
            )}
          </div>
        </main>
        <LogDrawer
          open={logsOpen}
          onClose={() => setLogsOpen(false)}
          onStatsChange={setLogStats}
        />
      </div>

      {/* Switch Vault Modal */}
      {showVaultSwitch && (
        <ModalOverlay
          onClose={() => setShowVaultSwitch(false)}
          hasUnsavedChanges={vaultInput.trim() !== (settings?.active_vault || "")}
          onSaveAndClose={saveVaultSwitch}
          saveLabel="Open Vault & Close"
        >
          <form
            onSubmit={handleInitVault}
            className="w-full max-w-lg rounded-xl border border-slate-700 bg-slate-900 p-6 space-y-4 shadow-2xl"
          >
            <h3 className="text-base font-semibold text-white">Switch or Initialize Model Vault</h3>
            <PathInput
              value={vaultInput}
              onChange={setVaultInput}
              placeholder="D:\Models"
              mode="folder"
            />
            {settings && settings.recent_vaults.length > 0 && (
              <div className="space-y-1">
                <div className="text-[11px] text-slate-400">Recent Vaults</div>
                {settings.recent_vaults.map((rv) => (
                  <button
                    key={rv}
                    type="button"
                    onClick={() => setVaultInput(rv)}
                    className="block w-full rounded border border-slate-800 bg-slate-950 px-2.5 py-1.5 text-left text-xs font-mono text-slate-300 hover:border-indigo-500/40 cursor-pointer"
                  >
                    {rv}
                  </button>
                ))}
              </div>
            )}
            <div className="flex justify-end gap-2 pt-2">
              <button
                type="button"
                onClick={() => setShowVaultSwitch(false)}
                className="rounded-lg border border-slate-700 px-4 py-2 text-xs text-slate-300 cursor-pointer"
              >
                Cancel
              </button>
              <button
                type="submit"
                className="rounded-lg bg-indigo-600 px-4 py-2 text-xs font-semibold text-white hover:bg-indigo-500 cursor-pointer"
              >
                Open Vault
              </button>
            </div>
          </form>
        </ModalOverlay>
      )}

      {/* Toast Notification */}
      {toast && (
        <div
          className={`fixed bottom-5 right-5 z-50 max-w-md rounded-xl border px-4 py-3 text-xs font-medium shadow-2xl ${
            toast.type === "err"
              ? "border-rose-500/40 bg-rose-950/95 text-rose-200"
              : "border-emerald-500/40 bg-slate-900/95 text-emerald-200"
          }`}
        >
          {toast.msg}
        </div>
      )}
    </div>
  );
}
