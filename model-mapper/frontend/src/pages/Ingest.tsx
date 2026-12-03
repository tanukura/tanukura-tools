import React, { useEffect, useState } from "react";
import {
  AlertTriangle,
  ArrowRight,
  ArrowRightLeft,
  Boxes,
  CheckCircle2,
  CopyCheck,
  Flag,
  FolderSearch,
  HardDrive,
  Loader2,
  Plus,
  Radar,
  Sparkles,
} from "lucide-react";
import { api, formatBytes } from "../api/client";
import {
  FormatBadge,
  LibraryBadge,
  MiscTagBadge,
  ModelTreeBadge,
  PathInput,
  QuantBadge,
  TaskBadge,
} from "../components/Shared";
import type {
  AppProfile,
  CentralizeItemResult,
  DiscoveredApp,
  DiscoveredModel,
  DiscoveryReport,
  DriveInfo,
} from "../types";

interface IngestProps {
  notify: (msg: string, type?: "ok" | "err") => void;
}

export const Ingest: React.FC<IngestProps> = ({ notify }) => {
  const [apps, setApps] = useState<AppProfile[]>([]);
  const [systemDrives, setSystemDrives] = useState<DriveInfo[]>([]);
  const [vaultDrive, setVaultDrive] = useState("");
  const [vaultRoot, setVaultRoot] = useState("");

  // Scan configuration
  const [scanMode, setScanMode] = useState<"smart" | "drives" | "custom">("smart");
  const [selectedDrives, setSelectedDrives] = useState<Record<string, boolean>>({});
  const [customDir, setCustomDir] = useState("");
  const [minSizeMb, setMinSizeMb] = useState(10);

  // Discovery report & live-editable review queue
  const [scanning, setScanning] = useState(false);
  const [executing, setExecuting] = useState(false);
  const [report, setReport] = useState<DiscoveryReport | null>(null);
  const [items, setItems] = useState<DiscoveredModel[]>([]);
  const [reviewFilter, setReviewFilter] = useState<"all" | "new" | "duplicates" | "linked">("all");
  const [results, setResults] = useState<CentralizeItemResult[] | null>(null);

  useEffect(() => {
    Promise.all([api.getApps(), api.getDiscoveryDrives()])
      .then(([aRes, dRes]) => {
        setApps(aRes.apps);
        setSystemDrives(dRes.drives);
        setVaultDrive(dRes.vault_drive);
        setVaultRoot(dRes.vault_root);
        const initSel: Record<string, boolean> = {};
        dRes.drives.forEach((d) => {
          initSel[d.drive] = true;
        });
        setSelectedDrives(initSel);
      })
      .catch(() => {});
  }, []);

  const recomputeProjections = async (updatedItems: DiscoveredModel[]) => {
    try {
      const proj = await api.projectDiscovery(updatedItems);
      setReport((prev) =>
        prev
          ? {
              ...prev,
              items: updatedItems,
              origins: proj.origins,
              projections: proj.projections,
              summary: proj.summary,
            }
          : prev
      );
    } catch {
      // ignore transient projection error
    }
  };

  const handleScan = async () => {
    if (scanMode === "custom" && !customDir.trim()) {
      notify("Pick or enter a folder to scan.", "err");
      return;
    }
    const chosenDrives = Object.entries(selectedDrives)
      .filter(([, v]) => v)
      .map(([k]) => k);
    if (scanMode === "drives" && chosenDrives.length === 0) {
      notify("Select at least one drive to scan.", "err");
      return;
    }

    setScanning(true);
    setResults(null);
    try {
      const res = await api.scanComputer({
        mode: scanMode,
        drives: chosenDrives,
        custom_dirs: scanMode === "custom" ? [customDir.trim()] : [],
        min_size_mb: minSizeMb,
      });
      setReport(res);
      setItems(res.items);
      if (res.summary.total_discovered === 0) {
        notify("No uncentralized models found in the scanned locations.");
      } else {
        notify(
          `Flagged ${res.summary.total_discovered} model(s) for review (${res.summary.duplicate_count} duplicate(s)).`
        );
      }
    } catch (e) {
      notify(String(e), "err");
    } finally {
      setScanning(false);
    }
  };

  const updateItem = (id: string, patch: Partial<DiscoveredModel>) => {
    const next = items.map((it) => {
      if (it.id !== id) return it;
      const merged = { ...it, ...patch };
      // Keep suggested_vault_rel in sync when user changes category
      if (patch.suggested_category && patch.suggested_category !== it.suggested_category) {
        const parts = it.suggested_vault_rel.split("/");
        const tail = parts.slice(-2).join("/");
        merged.suggested_vault_rel = `${patch.suggested_category}/${tail}`;
      }
      return merged;
    });
    setItems(next);
    recomputeProjections(next);
  };

  const bulkAction = (mode: "approve_all" | "approve_dups" | "skip_all") => {
    const next = items.map((it) => {
      if (it.review_status === "already_linked") return it;
      if (mode === "skip_all") return { ...it, selected_action: "skip" as const };
      if (mode === "approve_dups") {
        const isDup =
          it.review_status === "duplicate_vault" || it.review_status === "duplicate_scan";
        return {
          ...it,
          selected_action: (isDup ? "pull_and_link" : "skip") as DiscoveredModel["selected_action"],
        };
      }
      return { ...it, selected_action: "pull_and_link" as const };
    });
    setItems(next);
    recomputeProjections(next);
  };

  const handleRegisterDiscoveredApp = async (app: DiscoveredApp) => {
    try {
      await api.createApp({
        name: app.name,
        adapter: app.adapter,
        root_path: app.root_path,
        add_default_rules: true,
      });
      notify(`Registered ${app.name} (${app.root_path}) in Applications!`);
      setReport((prev) =>
        prev
          ? {
              ...prev,
              discovered_apps: prev.discovered_apps.map((a) =>
                a.root_path === app.root_path ? { ...a, already_configured: true } : a
              ),
            }
          : prev
      );
      const aRes = await api.getApps();
      setApps(aRes.apps);
    } catch (e) {
      notify(String(e), "err");
    }
  };

  const handleCentralize = async () => {
    const approved = items.filter(
      (it) => it.selected_action !== "skip" && it.review_status !== "already_linked"
    );
    if (approved.length === 0) return;
    if (report?.summary.vault_overflow) {
      notify(
        "Projected vault drive space would overflow! Deselect some models or free space on the vault drive first.",
        "err"
      );
      return;
    }

    setExecuting(true);
    try {
      const res = await api.centralizeModels(
        approved.map((it) => ({
          path: it.path,
          is_bundle: it.is_bundle,
          vault_category: it.suggested_category,
          target_rel_path: it.suggested_vault_rel,
          action: it.selected_action,
          duplicate_of: it.duplicate_of,
        }))
      );
      setResults(res.results);
      const ok = res.results.filter((r) => r.success).length;
      const dedup = res.results.filter((r) => r.deduplicated).length;
      notify(`Centralized ${ok}/${res.results.length} model(s) (${dedup} deduplicated).`);
      // Refresh remaining queue
      const succeededPaths = new Set(
        res.results.filter((r) => r.success).map((r) => r.source_path.toLowerCase())
      );
      const remaining = items.filter((it) => !succeededPaths.has(it.path.toLowerCase()));
      setItems(remaining);
      await recomputeProjections(remaining);
    } catch (e) {
      notify(String(e), "err");
    } finally {
      setExecuting(false);
    }
  };

  const visibleItems = items.filter((it) => {
    if (reviewFilter === "new") return it.review_status === "new";
    if (reviewFilter === "duplicates") {
      return it.review_status === "duplicate_vault" || it.review_status === "duplicate_scan";
    }
    if (reviewFilter === "linked") return it.review_status === "already_linked";
    return it.review_status !== "already_linked";
  });

  const maxOriginBytes = Math.max(...(report?.origins.map((o) => o.total_bytes) || [1]), 1);

  return (
    <div className="space-y-6">
      <div>
        <h1 className="text-2xl font-bold text-white">Discover & Centralize Models</h1>
        <p className="text-xs text-slate-400">
          Scan your PC for scattered models, flag duplicates against your vault, preview drive space impact before moving a single byte, and pull approved models into your structured Vault with NTFS links back.
        </p>
      </div>

      {/* Step 1: Scan Scope Panel */}
      <div className="rounded-xl border border-slate-800 bg-slate-900/60 p-5 space-y-4">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div className="inline-flex rounded-lg border border-slate-700 bg-slate-950 p-1 text-xs">
            <button
              onClick={() => setScanMode("smart")}
              className={`inline-flex items-center gap-1.5 rounded-md px-3 py-1.5 cursor-pointer ${
                scanMode === "smart"
                  ? "bg-indigo-600 text-white font-semibold"
                  : "text-slate-400 hover:text-slate-200"
              }`}
            >
              <Sparkles className="h-3.5 w-3.5" />
              Smart PC Scan
            </button>
            <button
              onClick={() => setScanMode("drives")}
              className={`inline-flex items-center gap-1.5 rounded-md px-3 py-1.5 cursor-pointer ${
                scanMode === "drives"
                  ? "bg-indigo-600 text-white font-semibold"
                  : "text-slate-400 hover:text-slate-200"
              }`}
            >
              <HardDrive className="h-3.5 w-3.5" />
              Full Drive Scan
            </button>
            <button
              onClick={() => setScanMode("custom")}
              className={`inline-flex items-center gap-1.5 rounded-md px-3 py-1.5 cursor-pointer ${
                scanMode === "custom"
                  ? "bg-indigo-600 text-white font-semibold"
                  : "text-slate-400 hover:text-slate-200"
              }`}
            >
              <FolderSearch className="h-3.5 w-3.5" />
              Specific Folder / App
            </button>
          </div>

          <div className="flex items-center gap-2 text-xs text-slate-400">
            <span>Min size:</span>
            <select
              value={minSizeMb}
              onChange={(e) => setMinSizeMb(Number(e.target.value))}
              className="rounded border border-slate-700 bg-slate-950 px-2 py-1 text-xs text-slate-200"
            >
              <option value={0}>Any size</option>
              <option value={10}>10 MB+</option>
              <option value={100}>100 MB+</option>
              <option value={500}>500 MB+</option>
            </select>
          </div>
        </div>

        {scanMode === "smart" && (
          <div className="rounded-lg border border-slate-800 bg-slate-950/50 px-4 py-3 text-xs text-slate-400">
            Scans common AI & LLM directories across all fixed drives (<code>.lmstudio</code>,{" "}
            <code>.ollama</code>, <code>.cache/huggingface</code>, <code>ComfyUI</code>,{" "}
            <code>Downloads</code>, <code>Documents</code>, top-level <code>Models/AI/LLMs</code> folders, and all configured apps) while excluding your active vault (<code>{vaultRoot}</code>).
          </div>
        )}

        {scanMode === "drives" && (
          <div className="grid grid-cols-1 gap-2.5 sm:grid-cols-2 lg:grid-cols-3">
            {systemDrives.map((d) => {
              const checked = Boolean(selectedDrives[d.drive]);
              return (
                <label
                  key={d.drive}
                  className={`flex items-center justify-between gap-3 rounded-lg border px-3.5 py-2.5 cursor-pointer transition ${
                    checked
                      ? "border-indigo-500/50 bg-indigo-950/25"
                      : "border-slate-800 bg-slate-950/40 opacity-70"
                  }`}
                >
                  <div className="flex items-center gap-2.5">
                    <input
                      type="checkbox"
                      checked={checked}
                      onChange={(e) =>
                        setSelectedDrives((prev) => ({ ...prev, [d.drive]: e.target.checked }))
                      }
                    />
                    <div>
                      <div className="flex items-center gap-1.5 text-xs font-semibold text-white">
                        <span>
                          {d.drive} {d.label && `(${d.label})`}
                        </span>
                        {d.is_vault_drive && (
                          <span className="rounded bg-indigo-500/20 px-1.5 py-0.5 text-[9px] uppercase text-indigo-300">
                            Vault
                          </span>
                        )}
                      </div>
                      <div className="text-[11px] text-slate-400">
                        {formatBytes(d.free_bytes)} free of {formatBytes(d.total_bytes)}
                      </div>
                    </div>
                  </div>
                  <span className="text-[11px] font-mono text-slate-400">{d.used_pct}%</span>
                </label>
              );
            })}
          </div>
        )}

        {scanMode === "custom" && (
          <div className="space-y-3">
            {apps.length > 0 && (
              <div className="flex flex-wrap items-center gap-2">
                <span className="text-xs text-slate-400">Configured apps:</span>
                {apps
                  .filter((a) => a.root_path)
                  .map((a) => (
                    <button
                      key={a.id}
                      onClick={() => setCustomDir(a.root_path)}
                      className="rounded-md border border-slate-700 bg-slate-800 px-2.5 py-1 text-xs text-slate-300 hover:bg-slate-700 cursor-pointer"
                    >
                      {a.name}
                    </button>
                  ))}
              </div>
            )}
            <PathInput
              value={customDir}
              onChange={setCustomDir}
              placeholder="C:\Users\you\.lmstudio\models or D:\Downloads"
              mode="folder"
            />
          </div>
        )}

        <div className="flex items-center justify-between pt-1">
          <div className="text-[11px] text-slate-500">
            Active Vault Target: <span className="font-mono text-slate-300">{vaultRoot}</span>{" "}
            {vaultDrive && <span className="text-indigo-400">({vaultDrive})</span>}
          </div>
          <button
            onClick={handleScan}
            disabled={scanning}
            className="inline-flex items-center gap-2 rounded-lg bg-indigo-600 px-5 py-2 text-xs font-semibold text-white hover:bg-indigo-500 disabled:opacity-50 shadow-lg shadow-indigo-950/50 cursor-pointer"
          >
            {scanning ? (
              <Loader2 className="h-4 w-4 animate-spin" />
            ) : (
              <Radar className="h-4 w-4" />
            )}
            {scanning ? "Scanning Computer..." : "Scan & Analyze Models"}
          </button>
        </div>
      </div>

      {/* Step 2: Drive Origin & Projected Space Graphs */}
      {report && (
        <div className="space-y-4">
          {/* KPI Summary Strip */}
          <div className="grid grid-cols-2 gap-3 lg:grid-cols-4">
            <div className="rounded-xl border border-slate-800 bg-slate-900/70 p-4">
              <div className="text-[11px] text-slate-400 uppercase">Flagged for Review</div>
              <div className="mt-1 text-2xl font-bold text-white">
                {report.summary.total_discovered}
              </div>
              <div className="text-[11px] text-slate-500">
                {formatBytes(report.summary.total_discovered_bytes)} discovered
              </div>
            </div>

            <div className="rounded-xl border border-emerald-500/25 bg-emerald-950/20 p-4">
              <div className="text-[11px] text-emerald-300 uppercase">Duplicate Space Reclaimed</div>
              <div className="mt-1 text-2xl font-bold text-emerald-300">
                {formatBytes(report.summary.duplicate_reclaimable_bytes)}
              </div>
              <div className="text-[11px] text-slate-400">
                {report.summary.duplicate_count} duplicate model(s) detected
              </div>
            </div>

            <div className="rounded-xl border border-sky-500/25 bg-sky-950/20 p-4">
              <div className="text-[11px] text-sky-300 uppercase">Freed on Other Drives</div>
              <div className="mt-1 text-2xl font-bold text-sky-300">
                {formatBytes(report.summary.total_freed_other_drives_bytes)}
              </div>
              <div className="text-[11px] text-slate-400">Moved off source drives</div>
            </div>

            <div
              className={`rounded-xl border p-4 ${
                report.summary.vault_overflow
                  ? "border-rose-500/50 bg-rose-950/30"
                  : "border-indigo-500/25 bg-indigo-950/20"
              }`}
            >
              <div className="text-[11px] text-indigo-300 uppercase">
                Net Vault Delta ({report.vault_drive})
              </div>
              <div
                className={`mt-1 text-2xl font-bold ${
                  report.summary.vault_overflow
                    ? "text-rose-300"
                    : report.summary.net_vault_addition_bytes <= 0
                    ? "text-emerald-300"
                    : "text-white"
                }`}
              >
                {report.summary.net_vault_addition_bytes >= 0 ? "+" : "-"}
                {formatBytes(Math.abs(report.summary.net_vault_addition_bytes))}
              </div>
              <div className="text-[11px] text-slate-400">
                {report.summary.approved_count} model(s) approved
              </div>
            </div>
          </div>

          {report.summary.vault_overflow && (
            <div className="flex items-center gap-2.5 rounded-xl border border-rose-500/50 bg-rose-950/40 px-4 py-3 text-xs text-rose-200">
              <AlertTriangle className="h-4 w-4 text-rose-400 shrink-0" />
              <span>
                <strong>Insufficient free space on {report.vault_drive}</strong> for all currently approved models. Uncheck some items below or free space on the vault drive.
              </span>
            </div>
          )}

          {/* Discovered Real Application Installations */}
          {report.discovered_apps && report.discovered_apps.length > 0 && (
            <div className="rounded-xl border border-indigo-500/30 bg-indigo-950/15 p-4 space-y-3">
              <div className="flex items-center justify-between">
                <div className="flex items-center gap-2">
                  <Boxes className="h-4 w-4 text-indigo-400" />
                  <h2 className="text-sm font-semibold text-white">
                    Discovered Application Installations ({report.discovered_apps.length})
                  </h2>
                </div>
                <span className="text-[11px] text-slate-400">
                  Real app roots detected alongside your models — register in one click
                </span>
              </div>
              <div className="grid grid-cols-1 gap-2.5 md:grid-cols-2">
                {report.discovered_apps.map((da) => (
                  <div
                    key={da.root_path}
                    className="flex items-center justify-between gap-3 rounded-lg border border-slate-800 bg-slate-950/70 px-3.5 py-2.5"
                  >
                    <div className="min-w-0">
                      <div className="flex items-center gap-2 text-xs">
                        <span className="font-semibold text-white">{da.name}</span>
                        <span className="rounded bg-indigo-500/15 px-1.5 py-0.5 text-[10px] uppercase text-indigo-300">
                          {da.adapter}
                        </span>
                        <span className="rounded bg-slate-800 px-1.5 py-0.5 text-[10px] font-mono text-slate-300">
                          {da.drive}
                        </span>
                      </div>
                      <div className="mt-0.5 truncate text-[11px] font-mono text-slate-400">
                        {da.root_path}
                      </div>
                      <div className="mt-0.5 text-[10px] text-slate-500">
                        {da.model_count > 0
                          ? `${da.model_count} model(s) · ${formatBytes(da.total_bytes)}`
                          : da.reason}
                      </div>
                    </div>
                    {da.already_configured ? (
                      <span className="inline-flex items-center gap-1 rounded-md border border-emerald-500/30 bg-emerald-500/10 px-2.5 py-1 text-[11px] font-medium text-emerald-300 shrink-0">
                        <CheckCircle2 className="h-3 w-3" />
                        Registered
                      </span>
                    ) : (
                      <button
                        onClick={() => handleRegisterDiscoveredApp(da)}
                        className="inline-flex items-center gap-1 rounded-md bg-indigo-600 px-2.5 py-1.5 text-[11px] font-semibold text-white hover:bg-indigo-500 shrink-0 cursor-pointer"
                      >
                        <Plus className="h-3 w-3" />
                        Register App
                      </button>
                    )}
                  </div>
                ))}
              </div>
            </div>
          )}

          {/* Side-by-Side Graphs */}
          <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
            {/* Graph 1: Discovered Model Origin by Drive (Unique vs Duplicates) */}
            <div className="rounded-xl border border-slate-800 bg-slate-900/60 p-5 space-y-4">
              <div className="flex items-center justify-between">
                <div>
                  <h2 className="text-sm font-semibold text-white">
                    Discovered Models by Source Drive
                  </h2>
                  <p className="text-[11px] text-slate-400">
                    Where models live now &amp; how much is duplicated
                  </p>
                </div>
                <div className="flex items-center gap-3 text-[10px]">
                  <span className="inline-flex items-center gap-1 text-indigo-300">
                    <span className="h-2.5 w-2.5 rounded-sm bg-indigo-500" />
                    Unique
                  </span>
                  <span className="inline-flex items-center gap-1 text-emerald-300">
                    <span className="h-2.5 w-2.5 rounded-sm bg-emerald-500" />
                    Duplicate
                  </span>
                </div>
              </div>

              {report.origins.length === 0 ? (
                <div className="py-8 text-center text-xs text-slate-500">
                  No external models discovered.
                </div>
              ) : (
                <div className="space-y-3.5">
                  {report.origins.map((o) => {
                    const totalPct = Math.max(6, Math.round((o.total_bytes / maxOriginBytes) * 100));
                    const uniqShare = o.total_bytes > 0 ? (o.unique_bytes / o.total_bytes) * 100 : 0;
                    const dupShare = o.total_bytes > 0 ? (o.duplicate_bytes / o.total_bytes) * 100 : 0;
                    return (
                      <div key={o.drive} className="space-y-1.5">
                        <div className="flex items-center justify-between text-xs">
                          <div className="flex items-center gap-2">
                            <span className="rounded bg-slate-800 px-2 py-0.5 font-mono font-bold text-white">
                              {o.drive}
                            </span>
                            <span className="text-slate-300">
                              {o.model_count} model{o.model_count === 1 ? "" : "s"}
                            </span>
                            {o.duplicate_count > 0 && (
                              <span className="rounded bg-emerald-500/15 border border-emerald-500/30 px-1.5 py-0.5 text-[10px] text-emerald-300">
                                {o.duplicate_count} dup ({formatBytes(o.duplicate_bytes)})
                              </span>
                            )}
                          </div>
                          <div className="flex items-center gap-1.5 font-mono text-slate-200">
                            <span>{formatBytes(o.total_bytes)}</span>
                            <ArrowRight className="h-3 w-3 text-slate-500" />
                            <span className="text-indigo-400 font-bold">{report.vault_drive}</span>
                          </div>
                        </div>
                        <div className="h-4 w-full overflow-hidden rounded-md bg-slate-950 border border-slate-800">
                          <div
                            className="flex h-full transition-all duration-300"
                            style={{ width: `${totalPct}%` }}
                          >
                            {uniqShare > 0 && (
                              <div
                                className="h-full bg-indigo-500/90"
                                style={{ width: `${uniqShare}%` }}
                                title={`Unique: ${formatBytes(o.unique_bytes)}`}
                              />
                            )}
                            {dupShare > 0 && (
                              <div
                                className="h-full bg-emerald-500/90"
                                style={{ width: `${dupShare}%` }}
                                title={`Duplicate: ${formatBytes(o.duplicate_bytes)}`}
                              />
                            )}
                          </div>
                        </div>
                      </div>
                    );
                  })}
                </div>
              )}
            </div>

            {/* Graph 2: Drive Space Projection (Before vs After Centralization) */}
            <div className="rounded-xl border border-slate-800 bg-slate-900/60 p-5 space-y-4">
              <div>
                <h2 className="text-sm font-semibold text-white">
                  Projected Drive Space (Before → After)
                </h2>
                <p className="text-[11px] text-slate-400">
                  Live disk forecast if approved models are pulled into{" "}
                  <code className="text-indigo-300">{report.vault_root}</code>
                </p>
              </div>

              <div className="space-y-4">
                {report.projections.map((p) => {
                  const deltaLabel =
                    p.delta_bytes === 0
                      ? "0 B net change"
                      : p.delta_bytes > 0
                      ? `+${formatBytes(p.delta_bytes)} added`
                      : `-${formatBytes(Math.abs(p.delta_bytes))} freed`;
                  return (
                    <div
                      key={p.drive}
                      className={`rounded-lg border p-3 space-y-2 ${
                        p.will_overflow
                          ? "border-rose-500/50 bg-rose-950/20"
                          : p.is_vault_drive
                          ? "border-indigo-500/35 bg-indigo-950/15"
                          : "border-slate-800 bg-slate-950/50"
                      }`}
                    >
                      <div className="flex flex-wrap items-center justify-between gap-2 text-xs">
                        <div className="flex items-center gap-2">
                          <span className="font-mono font-bold text-white">
                            {p.drive} {p.label && <span className="font-normal text-slate-400">({p.label})</span>}
                          </span>
                          {p.is_vault_drive && (
                            <span className="rounded bg-indigo-500/20 border border-indigo-500/30 px-1.5 py-0.5 text-[10px] font-semibold text-indigo-300">
                              VAULT DRIVE
                            </span>
                          )}
                        </div>
                        <span
                          className={`font-mono text-[11px] font-semibold ${
                            p.will_overflow
                              ? "text-rose-400"
                              : p.delta_bytes < 0
                              ? "text-emerald-400"
                              : p.delta_bytes > 0
                              ? "text-amber-300"
                              : "text-slate-400"
                          }`}
                        >
                          {deltaLabel}
                        </span>
                      </div>

                      {/* Before bar */}
                      <div className="space-y-0.5">
                        <div className="flex justify-between text-[10px] text-slate-400">
                          <span>Now ({p.used_before_pct}% used)</span>
                          <span className="font-mono">
                            {formatBytes(p.free_before)} free / {formatBytes(p.total_bytes)}
                          </span>
                        </div>
                        <div className="h-2 w-full overflow-hidden rounded-full bg-slate-800">
                          <div
                            className="h-full rounded-full bg-slate-500"
                            style={{ width: `${Math.min(100, p.used_before_pct)}%` }}
                          />
                        </div>
                      </div>

                      {/* After bar */}
                      <div className="space-y-0.5">
                        <div className="flex justify-between text-[10px]">
                          <span className="text-slate-200 font-medium">
                            After ({p.used_after_pct}% used)
                          </span>
                          <span
                            className={`font-mono font-semibold ${
                              p.will_overflow
                                ? "text-rose-400"
                                : p.free_after > p.free_before
                                ? "text-emerald-300"
                                : "text-indigo-200"
                            }`}
                          >
                            {p.will_overflow
                              ? "OVERFLOW!"
                              : `${formatBytes(p.free_after)} free`}
                          </span>
                        </div>
                        <div className="h-2.5 w-full overflow-hidden rounded-full bg-slate-800">
                          <div
                            className={`h-full rounded-full transition-all duration-300 ${
                              p.will_overflow
                                ? "bg-rose-500"
                                : p.delta_bytes < 0
                                ? "bg-emerald-500"
                                : p.used_after_pct > 90
                                ? "bg-amber-500"
                                : "bg-indigo-500"
                            }`}
                            style={{ width: `${Math.min(100, p.used_after_pct)}%` }}
                          />
                        </div>
                      </div>
                    </div>
                  );
                })}
              </div>
            </div>
          </div>
        </div>
      )}

      {/* Step 3: Flagged for Review Queue */}
      {report && (
        <div className="space-y-3">
          <div className="flex flex-wrap items-center justify-between gap-3">
            <div className="flex flex-wrap items-center gap-1.5 text-xs">
              {(
                [
                  ["all", `All Flagged (${report.summary.total_discovered})`],
                  ["new", `New (${report.summary.new_count})`],
                  ["duplicates", `Duplicates (${report.summary.duplicate_count})`],
                  ["linked", `Already Linked (${report.summary.already_linked_count})`],
                ] as const
              ).map(([key, label]) => (
                <button
                  key={key}
                  onClick={() => setReviewFilter(key)}
                  className={`rounded-lg px-3 py-1.5 font-medium cursor-pointer ${
                    reviewFilter === key
                      ? "bg-indigo-500/20 text-indigo-300 border border-indigo-500/35"
                      : "text-slate-400 hover:bg-slate-800/70 hover:text-slate-200"
                  }`}
                >
                  {label}
                </button>
              ))}
            </div>

            <div className="flex flex-wrap items-center gap-2">
              <button
                onClick={() => bulkAction("approve_all")}
                className="rounded-lg border border-slate-700 bg-slate-800 px-2.5 py-1.5 text-[11px] text-slate-200 hover:bg-slate-700 cursor-pointer"
              >
                Approve All
              </button>
              <button
                onClick={() => bulkAction("approve_dups")}
                className="rounded-lg border border-emerald-500/30 bg-emerald-500/10 px-2.5 py-1.5 text-[11px] text-emerald-300 hover:bg-emerald-500/20 cursor-pointer"
              >
                Duplicates Only
              </button>
              <button
                onClick={() => bulkAction("skip_all")}
                className="rounded-lg border border-slate-700 bg-slate-800 px-2.5 py-1.5 text-[11px] text-slate-400 hover:bg-slate-700 cursor-pointer"
              >
                Skip All
              </button>
              <button
                onClick={handleCentralize}
                disabled={
                  executing ||
                  report.summary.approved_count === 0 ||
                  report.summary.vault_overflow
                }
                className="inline-flex items-center gap-2 rounded-lg bg-emerald-600 px-4 py-2 text-xs font-semibold text-white hover:bg-emerald-500 disabled:opacity-50 cursor-pointer"
              >
                {executing ? (
                  <Loader2 className="h-4 w-4 animate-spin" />
                ) : (
                  <ArrowRightLeft className="h-4 w-4" />
                )}
                Centralize {report.summary.approved_count} Approved
              </button>
            </div>
          </div>

          <div className="overflow-hidden rounded-xl border border-slate-800 bg-slate-900/60">
            {visibleItems.length === 0 ? (
              <div className="p-10 text-center text-xs text-slate-500">
                No items in this review filter.
              </div>
            ) : (
              <div className="divide-y divide-slate-800/70">
                {visibleItems.map((it) => {
                  const isDup =
                    it.review_status === "duplicate_vault" ||
                    it.review_status === "duplicate_scan";
                  const isLinked = it.review_status === "already_linked";
                  return (
                    <div
                      key={it.id}
                      className={`flex flex-wrap items-center justify-between gap-4 px-4 py-3.5 transition ${
                        it.selected_action === "skip" ? "opacity-50 bg-slate-950/40" : "hover:bg-slate-800/25"
                      }`}
                    >
                      <div className="min-w-0 flex-1 space-y-1">
                        <div className="flex flex-wrap items-center gap-2">
                          {/* Review Status Flag */}
                          {it.review_status === "new" && (
                            <span className="inline-flex items-center gap-1 rounded bg-amber-500/15 border border-amber-500/35 px-1.5 py-0.5 text-[10px] font-bold uppercase text-amber-300">
                              <Flag className="h-2.5 w-2.5" />
                              Review
                            </span>
                          )}
                          {it.review_status === "duplicate_vault" && (
                            <span className="inline-flex items-center gap-1 rounded bg-emerald-500/15 border border-emerald-500/35 px-1.5 py-0.5 text-[10px] font-bold uppercase text-emerald-300">
                              <CopyCheck className="h-2.5 w-2.5" />
                              Dup of Vault
                            </span>
                          )}
                          {it.review_status === "duplicate_scan" && (
                            <span className="inline-flex items-center gap-1 rounded bg-cyan-500/15 border border-cyan-500/35 px-1.5 py-0.5 text-[10px] font-bold uppercase text-cyan-300">
                              <CopyCheck className="h-2.5 w-2.5" />
                              Dup in Scan
                            </span>
                          )}
                          {isLinked && (
                            <span className="inline-flex items-center gap-1 rounded bg-slate-800 px-1.5 py-0.5 text-[10px] font-semibold text-slate-400">
                              <CheckCircle2 className="h-2.5 w-2.5 text-emerald-400" />
                              Already Linked
                            </span>
                          )}

                          {/* Drive badge */}
                          <span className="rounded bg-slate-800 border border-slate-700 px-1.5 py-0.5 text-[10px] font-mono font-bold text-slate-200">
                            {it.drive}
                          </span>
                          {it.detected_app_name && (
                            <span
                              title={it.detected_app_root}
                              className="rounded bg-violet-500/15 border border-violet-500/35 px-1.5 py-0.5 text-[10px] font-semibold text-violet-300"
                            >
                              {it.detected_app_name}
                            </span>
                          )}

                          {/* Family + Variant + Quant + Format */}
                          <span className="rounded bg-indigo-500/15 px-1.5 py-0.5 text-[10px] font-semibold text-indigo-300">
                            {it.family}
                          </span>
                          <span className="text-sm font-semibold text-white">
                            {it.variant || it.name}
                          </span>
                          <QuantBadge quant={it.quant} source={it.quant_source} />
                          <FormatBadge format={it.model_format} shardCount={it.shard_count} />
                          <TaskBadge label={it.task_label} domain={it.task_domain} />
                          <ModelTreeBadge tree={it.model_tree} />
                          {(it.libraries || []).slice(0, 2).map((lib) => (
                            <LibraryBadge key={lib} library={lib} />
                          ))}
                          {(it.misc_tags || []).map((mt) => (
                            <MiscTagBadge key={mt} tag={mt} />
                          ))}
                        </div>

                        <div className="text-[11px] font-mono text-slate-500 break-all">
                          From: {it.path}
                        </div>

                        {isDup && it.duplicate_of ? (
                          <div className="text-[11px] font-mono text-emerald-300 break-all">
                            Matches existing: {it.duplicate_of} (deduplicating saves{" "}
                            {formatBytes(it.size_bytes)})
                          </div>
                        ) : (
                          !isLinked && (
                            <div className="text-[11px] font-mono text-indigo-300/90 break-all">
                              → Vault/{it.suggested_vault_rel}
                            </div>
                          )
                        )}
                      </div>

                      <div className="flex flex-wrap items-center gap-2.5 shrink-0">
                        <span className="text-xs font-mono font-semibold text-slate-200 mr-1">
                          {formatBytes(it.size_bytes)}
                        </span>

                        {!isLinked && (
                          <>
                            <select
                              value={it.suggested_category}
                              onChange={(e) =>
                                updateItem(it.id, { suggested_category: e.target.value })
                              }
                              className="rounded border border-slate-700 bg-slate-950 px-2 py-1 text-xs text-slate-200"
                              title="Vault category"
                            >
                              {report.categories.map((cat) => (
                                <option key={cat} value={cat}>
                                  {cat}
                                </option>
                              ))}
                            </select>

                            <select
                              value={it.selected_action}
                              onChange={(e) =>
                                updateItem(it.id, {
                                  selected_action: e.target.value as DiscoveredModel["selected_action"],
                                })
                              }
                              className={`rounded border px-2.5 py-1 text-xs font-medium ${
                                it.selected_action === "skip"
                                  ? "border-slate-700 bg-slate-900 text-slate-400"
                                  : "border-emerald-500/40 bg-emerald-950/40 text-emerald-200"
                              }`}
                            >
                              <option value="pull_and_link">
                                {isDup ? "Dedupe & Link Back" : "Pull & Link Back"}
                              </option>
                              <option value="move_only">
                                {isDup ? "Remove Dup Only" : "Move Only (no link)"}
                              </option>
                              <option value="skip">Skip</option>
                            </select>
                          </>
                        )}
                      </div>
                    </div>
                  );
                })}
              </div>
            )}
          </div>
        </div>
      )}

      {/* Execution Results */}
      {results && (
        <div className="rounded-xl border border-slate-800 bg-slate-900/70 p-4 space-y-2">
          <h3 className="text-sm font-semibold text-white">Centralization Results</h3>
          <div className="space-y-1.5 text-xs font-mono">
            {results.map((r, idx) => (
              <div
                key={idx}
                className={`rounded px-3 py-2 ${
                  r.success
                    ? "bg-emerald-500/10 text-emerald-200 border border-emerald-500/20"
                    : "bg-rose-500/10 text-rose-200 border border-rose-500/20"
                }`}
              >
                {r.message}
              </div>
            ))}
          </div>
        </div>
      )}
    </div>
  );
};
