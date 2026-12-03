import React, { useEffect, useMemo, useState } from "react";
import {
  Check,
  CheckCircle2,
  ChevronDown,
  ChevronUp,
  Eye,
  FolderOpen,
  Pencil,
  Plus,
  Terminal,
  Trash2,
} from "lucide-react";
import { api, formatBytes } from "../api/client";
import { ModalOverlay, PathInput } from "../components/Shared";
import type { AdapterMetadata, AdapterType, AppProfile, VaultModelItem } from "../types";

interface AppsProps {
  notify: (msg: string, type?: "ok" | "err") => void;
}

const SHORT_NAMES: Record<string, string> = {
  comfyui: "ComfyUI",
  lmstudio: "LM Studio",
  llamacpp: "llama.cpp",
  ollama: "Ollama",
  huggingface: "HF Cache",
  sd_webui: "SD WebUI",
  vllm: "vLLM",
  sglang: "SGLang",
  oobabooga: "oobabooga",
  koboldcpp: "KoboldCpp",
  jan: "Jan",
  gpt4all: "GPT4All",
  invokeai: "InvokeAI",
  fooocus: "Fooocus",
  tabbyapi: "TabbyAPI",
  docker_mr: "Docker MR",
  unsloth: "Unsloth",
  mlx_lm: "MLX LM",
  custom: "Custom App",
};

// Priority order so the most-used presets & Custom App sit cleanly in the top 2 rows
const PRIORITY_ORDER: string[] = [
  "comfyui",
  "lmstudio",
  "ollama",
  "huggingface",
  "llamacpp",
  "vllm",
  "sglang",
  "sd_webui",
  "koboldcpp",
  "oobabooga",
  "custom",
  "jan",
  "gpt4all",
  "fooocus",
  "invokeai",
  "tabbyapi",
  "docker_mr",
  "unsloth",
  "mlx_lm",
];

export const Apps: React.FC<AppsProps> = ({ notify }) => {
  const [adapters, setAdapters] = useState<AdapterMetadata[]>([]);
  const [apps, setApps] = useState<AppProfile[]>([]);
  const [vaultModels, setVaultModels] = useState<VaultModelItem[]>([]);
  const [presetsExpanded, setPresetsExpanded] = useState(false);

  // Add / Edit modal state
  const [showModal, setShowModal] = useState(false);
  const [editingAppId, setEditingAppId] = useState<string | null>(null);
  const [selectedAdapter, setSelectedAdapter] = useState<AdapterType>("comfyui");
  const [appName, setAppName] = useState("ComfyUI");
  const [rootPath, setRootPath] = useState("");
  const [addDefaultRules, setAddDefaultRules] = useState(true);
  const [sdVariant, setSdVariant] = useState("forge");
  const [initialAppForm, setInitialAppForm] = useState({ name: "", rootPath: "", sdVariant: "forge", addDefaultRules: true });

  // Preview / Ollama modals
  const [previewYaml, setPreviewYaml] = useState<{ title: string; content: string } | null>(null);
  const [ollamaModalApp, setOllamaModalApp] = useState<AppProfile | null>(null);
  const [ollamaGguf, setOllamaGguf] = useState("");
  const [ollamaModelName, setOllamaModelName] = useState("");
  const [ollamaOutput, setOllamaOutput] = useState<string | null>(null);

  const load = async () => {
    try {
      const [adRes, appRes, modRes] = await Promise.all([
        api.getAdapters(),
        api.getApps(),
        api.getVaultModels(),
      ]);
      // Order presets so detected apps & core favorites appear first in the 2-row default view
      const ordered = [...adRes.adapters].sort((a, b) => {
        const aDet = a.detected_paths.length > 0 ? 0 : 1;
        const bDet = b.detected_paths.length > 0 ? 0 : 1;
        if (aDet !== bDet) return aDet - bDet;
        const ai = PRIORITY_ORDER.indexOf(a.type);
        const bi = PRIORITY_ORDER.indexOf(b.type);
        const pa = ai === -1 ? 999 : ai;
        const pb = bi === -1 ? 999 : bi;
        if (pa !== pb) return pa - pb;
        return a.display_name.localeCompare(b.display_name);
      });
      setAdapters(ordered);
      setApps(appRes.apps);
      setVaultModels(modRes.models.filter((m) => m.extension === ".gguf"));
    } catch (e) {
      notify(String(e), "err");
    }
  };

  useEffect(() => {
    load();
  }, []);

  const configuredAdapterTypes = useMemo(() => {
    return new Set(apps.map((a) => a.adapter));
  }, [apps]);

  const currentAdapterMeta = useMemo(
    () => adapters.find((a) => a.type === selectedAdapter) || null,
    [adapters, selectedAdapter]
  );

  const openQuickAdd = (ad: AdapterMetadata) => {
    const initName = ad.type === "custom" ? "" : SHORT_NAMES[ad.type] || ad.display_name;
    const initRoot = ad.detected_paths[0] ?? "";
    setEditingAppId(null);
    setSelectedAdapter(ad.type);
    setAppName(initName);
    setRootPath(initRoot);
    setAddDefaultRules(true);
    setInitialAppForm({ name: initName, rootPath: initRoot, sdVariant, addDefaultRules: true });
    setShowModal(true);
  };

  const openEditApp = (app: AppProfile) => {
    const initSd = String(app.options?.variant || "forge");
    setEditingAppId(app.id);
    setSelectedAdapter(app.adapter);
    setAppName(app.name);
    setRootPath(app.root_path);
    setSdVariant(initSd);
    setInitialAppForm({ name: app.name, rootPath: app.root_path, sdVariant: initSd, addDefaultRules });
    setShowModal(true);
  };

  const appFormDirty =
    appName !== initialAppForm.name ||
    rootPath !== initialAppForm.rootPath ||
    sdVariant !== initialAppForm.sdVariant ||
    (!editingAppId && addDefaultRules !== initialAppForm.addDefaultRules);

  const saveApp = async () => {
    if (!rootPath.trim() && selectedAdapter !== "huggingface") {
      notify("Please enter the application root or models directory.", "err");
      return;
    }
    const opts: Record<string, unknown> = {};
    if (selectedAdapter === "sd_webui") opts.variant = sdVariant;

    try {
      if (editingAppId) {
        await api.updateApp(editingAppId, {
          name: appName.trim() || SHORT_NAMES[selectedAdapter] || selectedAdapter,
          root_path: rootPath.trim(),
          options: opts,
        });
        notify(`Updated ${appName || selectedAdapter}.`);
      } else {
        await api.createApp({
          name: appName.trim() || SHORT_NAMES[selectedAdapter] || selectedAdapter,
          adapter: selectedAdapter,
          root_path: rootPath.trim(),
          options: opts,
          add_default_rules: addDefaultRules,
        });
        notify(`Added ${appName || selectedAdapter}. Go to Sync Center to apply links & configs.`);
      }
      setShowModal(false);
      await load();
    } catch (err) {
      notify(String(err), "err");
    }
  };

  const handleToggleEnabled = async (app: AppProfile) => {
    try {
      await api.updateApp(app.id, { enabled: !app.enabled });
      await load();
    } catch (e) {
      notify(String(e), "err");
    }
  };

  const handleDelete = async (app: AppProfile) => {
    try {
      await api.deleteApp(app.id);
      notify(`Removed ${app.name} and its rules.`);
      await load();
    } catch (e) {
      notify(String(e), "err");
    }
  };

  const handleAdoptOllamaBlob = async (
    appId: string,
    blobPath: string,
    suggestedFilename: string
  ) => {
    try {
      const res = await api.ollamaAdoptBlob(appId, blobPath, suggestedFilename);
      if (res.result?.success) {
        notify(res.result.message);
        await load();
      } else {
        notify(res.result?.message || "Failed to adopt blob", "err");
      }
    } catch (e) {
      notify(String(e), "err");
    }
  };

  const handleOllamaImport = async (execute: boolean) => {
    if (!ollamaModalApp || !ollamaGguf || !ollamaModelName.trim()) return;
    try {
      const res = await api.ollamaImport(
        ollamaModalApp.id,
        ollamaGguf,
        ollamaModelName.trim(),
        execute
      );
      setOllamaOutput(
        `Modelfile: ${res.modelfile_path}\nCommand: ${res.command}\n\n${res.modelfile_content}${
          res.output ? `\n--- Output ---\n${res.output}` : ""
        }`
      );
      notify(
        execute
          ? res.success
            ? `Registered ${ollamaModelName} in Ollama!`
            : `ollama create failed: ${res.output}`
          : "Generated Modelfile in vault."
      );
    } catch (e) {
      notify(String(e), "err");
    }
  };

  return (
    <div className="space-y-6">
      <div>
        <h1 className="text-2xl font-bold text-white">Applications &amp; Adapters</h1>
        <p className="text-xs text-slate-400">
          Connect local AI &amp; LLM apps to your central vault. Quick-add presets stay pinned at the top; active mapped apps appear below.
        </p>
      </div>

      {/* Pinned Top Quick-Add Strip (max 2 lines by default, with Expand/Collapse in upper-right) */}
      <div className="rounded-xl border border-dashed border-slate-700/90 bg-slate-950/60 px-4 py-3.5 space-y-2.5">
        <div className="grid grid-cols-3 items-center gap-2 text-[11px]">
          <span className="font-semibold uppercase tracking-wider text-slate-400">
            Quick Add &amp; Configure
          </span>
          <span className="text-center text-slate-500 truncate">
            Click a preset to connect · <span className="text-emerald-400">●</span> auto-detected on this PC
          </span>
          <div className="flex justify-end">
            <button
              type="button"
              onClick={() => setPresetsExpanded((e) => !e)}
              className="inline-flex items-center gap-1 rounded-md border border-slate-700/80 bg-slate-900 px-2 py-0.5 text-[11px] font-medium text-slate-300 hover:border-indigo-500/50 hover:text-white transition cursor-pointer"
            >
              {presetsExpanded ? (
                <>
                  Collapse
                  <ChevronUp className="h-3.5 w-3.5" />
                </>
              ) : (
                <>
                  Show All ({adapters.length})
                  <ChevronDown className="h-3.5 w-3.5" />
                </>
              )}
            </button>
          </div>
        </div>

        <div
          className={`flex flex-wrap items-center gap-2 transition-all ${
            presetsExpanded ? "" : "max-h-[68px] overflow-hidden"
          }`}
        >
          {adapters.map((ad) => {
            const isCustom = ad.type === "custom";
            // Custom NEVER enters ghost mode so you can always rapidly add another custom app
            const isGhost = !isCustom && configuredAdapterTypes.has(ad.type);
            const hasDetected = ad.detected_paths.length > 0;
            const shortLabel = SHORT_NAMES[ad.type] || ad.display_name;

            return (
              <button
                key={ad.type}
                onClick={() => openQuickAdd(ad)}
                title={
                  isGhost
                    ? `${ad.display_name} is already added (click to configure another instance)`
                    : hasDetected
                    ? `${ad.description}\nDetected: ${ad.detected_paths.join(", ")}`
                    : ad.description
                }
                className={`inline-flex items-center gap-1.5 rounded-full border px-3 py-1 text-xs font-medium transition cursor-pointer ${
                  isGhost
                    ? "border-dashed border-slate-800 bg-slate-900/25 text-slate-500 opacity-55 hover:opacity-90 hover:border-slate-600 hover:text-slate-300"
                    : isCustom
                    ? "border-dashed border-indigo-500/60 bg-indigo-500/10 text-indigo-200 hover:bg-indigo-500/25 hover:border-indigo-400"
                    : "border-dashed border-slate-600 bg-slate-900/80 text-slate-200 hover:border-indigo-400 hover:bg-indigo-600/20 hover:text-white"
                }`}
              >
                {isGhost ? (
                  <Check className="h-3 w-3 text-emerald-500/70" />
                ) : (
                  <Plus className="h-3 w-3 text-indigo-400" />
                )}
                <span>{shortLabel}</span>
                {hasDetected && !isGhost && (
                  <span
                    className="h-1.5 w-1.5 rounded-full bg-emerald-400"
                    title={`Detected: ${ad.detected_paths[0]}`}
                  />
                )}
              </button>
            );
          })}
        </div>
      </div>

      {/* Active Mapped Applications Section (always below Quick-Add bar) */}
      <div className="space-y-3">
        <div className="flex items-center justify-between">
          <h2 className="text-sm font-semibold text-slate-200">
            Active Mapped Applications{" "}
            <span className="ml-1 rounded-full bg-slate-800 px-2 py-0.5 text-xs font-mono text-slate-400">
              {apps.length}
            </span>
          </h2>
        </div>

        {apps.length === 0 ? (
          <div className="rounded-xl border border-slate-800 bg-slate-900/40 p-10 text-center text-sm text-slate-400">
            No active applications mapped yet. Click any quick-add button above to connect your first app.
          </div>
        ) : (
          <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
            {apps.map((app) => {
              const st = app.status || {};
              const discoveredOllama =
                (st.discovered_models as Array<Record<string, unknown>> | undefined) || [];
              const rootMissing = Boolean(app.root_path) && st.root_exists === false;

              return (
                <div
                  key={app.id}
                  className={`rounded-xl border p-5 shadow-md transition ${
                    app.enabled
                      ? "border-slate-700/80 bg-slate-900/85"
                      : "border-slate-800/50 bg-slate-950/50 opacity-65"
                  }`}
                >
                  <div className="flex items-start justify-between gap-3">
                    <div className="min-w-0">
                      <div className="flex items-center gap-2">
                        <span
                          className={`h-2 w-2 rounded-full ${
                            !app.enabled
                              ? "bg-slate-600"
                              : rootMissing
                              ? "bg-amber-400"
                              : "bg-emerald-400"
                          }`}
                        />
                        <h3 className="text-base font-semibold text-white truncate">{app.name}</h3>
                        <span className="rounded bg-indigo-500/15 border border-indigo-500/25 px-2 py-0.5 text-[10px] font-semibold uppercase text-indigo-300">
                          {app.adapter}
                        </span>
                      </div>
                      <p className="mt-1 text-xs font-mono text-slate-400 break-all">
                        {app.root_path || "(Uses Vault hf_cache)"}
                      </p>
                      {rootMissing && (
                        <p className="mt-1 text-[11px] text-amber-400">
                          Directory does not exist yet (will be created on Sync or edit path).
                        </p>
                      )}
                    </div>

                    <div className="flex items-center gap-1 shrink-0">
                      <button
                        onClick={() => handleToggleEnabled(app)}
                        className={`rounded-md border px-2 py-1 text-[11px] font-medium cursor-pointer ${
                          app.enabled
                            ? "border-emerald-500/30 bg-emerald-500/10 text-emerald-300"
                            : "border-slate-700 bg-slate-800 text-slate-400"
                        }`}
                      >
                        {app.enabled ? "Active" : "Paused"}
                      </button>
                      <button
                        onClick={() => openEditApp(app)}
                        className="rounded p-1.5 text-slate-400 hover:bg-slate-800 hover:text-white cursor-pointer"
                        title="Edit path or settings"
                      >
                        <Pencil className="h-3.5 w-3.5" />
                      </button>
                      {app.root_path && (
                        <button
                          onClick={() => api.openExplorer(app.root_path)}
                          className="rounded p-1.5 text-slate-400 hover:bg-slate-800 hover:text-white cursor-pointer"
                          title="Open in Explorer"
                        >
                          <FolderOpen className="h-3.5 w-3.5" />
                        </button>
                      )}
                      <button
                        onClick={() => handleDelete(app)}
                        className="rounded p-1.5 text-slate-400 hover:bg-rose-500/15 hover:text-rose-400 cursor-pointer"
                        title="Remove App"
                      >
                        <Trash2 className="h-3.5 w-3.5" />
                      </button>
                    </div>
                  </div>

                  {/* Adapter-specific live controls */}
                  {app.adapter === "comfyui" && typeof st.config_preview === "string" && (
                    <div className="mt-4 flex items-center justify-between rounded-lg border border-slate-800 bg-slate-950/60 px-3 py-2 text-xs">
                      <span className="text-slate-300">
                        <code>extra_model_paths.yaml</code> non-destructive merge enabled
                      </span>
                      <button
                        onClick={() =>
                          setPreviewYaml({
                            title: `${app.name} — extra_model_paths.yaml Preview`,
                            content: String(st.config_preview),
                          })
                        }
                        className="inline-flex items-center gap-1 text-indigo-400 hover:text-indigo-300 cursor-pointer"
                      >
                        <Eye className="h-3.5 w-3.5" />
                        Preview YAML
                      </button>
                    </div>
                  )}

                  {app.adapter === "huggingface" && (
                    <div className="mt-4 space-y-2 rounded-lg border border-slate-800 bg-slate-950/60 p-3 text-xs">
                      <div className="flex justify-between">
                        <span className="text-slate-400">Current HF_HOME:</span>
                        <span className="font-mono text-slate-200">
                          {String(st.current_hf_home || "Not set")}
                        </span>
                      </div>
                      {Boolean(st.legacy_cache_exists) && (
                        <div className="flex justify-between text-amber-300">
                          <span>Legacy ~/.cache/huggingface:</span>
                          <span>{formatBytes(Number(st.legacy_cache_bytes || 0))}</span>
                        </div>
                      )}
                    </div>
                  )}

                  {app.adapter === "ollama" && (
                    <div className="mt-4 space-y-2 rounded-lg border border-slate-800 bg-slate-950/60 p-3 text-xs">
                      <div className="flex items-center justify-between">
                        <span className="text-slate-300 font-medium">
                          Ollama Bridge ({discoveredOllama.length} local model blob(s))
                        </span>
                        <button
                          onClick={() => {
                            setOllamaModalApp(app);
                            setOllamaGguf(vaultModels[0]?.abs_path || "");
                            setOllamaModelName("");
                            setOllamaOutput(null);
                          }}
                          className="inline-flex items-center gap-1 rounded bg-indigo-500/20 px-2 py-1 text-[11px] text-indigo-300 hover:bg-indigo-500/30 cursor-pointer"
                        >
                          <Terminal className="h-3 w-3" />
                          Register Vault GGUF
                        </button>
                      </div>
                      {discoveredOllama.length > 0 && (
                        <div className="max-h-36 overflow-auto space-y-1.5 pt-1">
                          {discoveredOllama.map((om, idx) => (
                            <div
                              key={idx}
                              className="flex items-center justify-between gap-2 rounded bg-slate-900 px-2 py-1.5"
                            >
                              <div className="truncate">
                                <span className="text-slate-200 font-medium">
                                  {String(om.model_name)}
                                </span>{" "}
                                <span className="text-slate-500">
                                  ({formatBytes(Number(om.size_bytes || 0))})
                                </span>
                              </div>
                              <button
                                onClick={() =>
                                  handleAdoptOllamaBlob(
                                    app.id,
                                    String(om.blob_path),
                                    String(om.suggested_filename)
                                  )
                                }
                                className="shrink-0 rounded border border-emerald-500/30 bg-emerald-500/10 px-2 py-0.5 text-[10px] text-emerald-300 hover:bg-emerald-500/20 cursor-pointer"
                              >
                                Adopt to Vault
                              </button>
                            </div>
                          ))}
                        </div>
                      )}
                    </div>
                  )}
                </div>
              );
            })}
          </div>
        )}
      </div>

      {/* Add / Edit App Modal */}
      {showModal && (
        <ModalOverlay
          onClose={() => setShowModal(false)}
          hasUnsavedChanges={appFormDirty}
          onSaveAndClose={saveApp}
          saveLabel={editingAppId ? "Save Changes" : "Add Application"}
        >
          <form
            onSubmit={(e) => {
              e.preventDefault();
              saveApp();
            }}
            className="w-full max-w-lg rounded-xl border border-slate-700 bg-slate-900 p-6 space-y-4 shadow-2xl"
          >
            <div>
              <h3 className="text-base font-semibold text-white">
                {editingAppId ? "Edit Application" : `Configure ${currentAdapterMeta?.display_name || "Application"}`}
              </h3>
              {currentAdapterMeta && (
                <p className="mt-1 text-xs text-slate-400">{currentAdapterMeta.description}</p>
              )}
            </div>

            <div className="grid grid-cols-2 gap-3">
              <div className="space-y-1">
                <label className="text-xs text-slate-400">Adapter</label>
                <select
                  value={selectedAdapter}
                  disabled={Boolean(editingAppId)}
                  onChange={(e) => {
                    const t = e.target.value as AdapterType;
                    setSelectedAdapter(t);
                    const found = adapters.find((a) => a.type === t);
                    if (found) {
                      setAppName(t === "custom" ? "" : SHORT_NAMES[t] || found.display_name);
                      setRootPath(found.detected_paths[0] ?? "");
                    }
                  }}
                  className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-sm text-slate-200 disabled:opacity-60"
                >
                  {adapters.map((a) => (
                    <option key={a.type} value={a.type}>
                      {a.display_name}
                    </option>
                  ))}
                </select>
              </div>
              <div className="space-y-1">
                <label className="text-xs text-slate-400">Display Name</label>
                <input
                  type="text"
                  value={appName}
                  onChange={(e) => setAppName(e.target.value)}
                  placeholder="e.g. ComfyUI or vLLM"
                  className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-sm text-slate-100"
                />
              </div>
            </div>

            {selectedAdapter === "sd_webui" && (
              <div className="space-y-1">
                <label className="text-xs text-slate-400">WebUI Variant</label>
                <select
                  value={sdVariant}
                  onChange={(e) => setSdVariant(e.target.value)}
                  className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-sm text-slate-200"
                >
                  <option value="forge">Stable Diffusion WebUI Forge</option>
                  <option value="a1111">AUTOMATIC1111</option>
                  <option value="swarmui">SwarmUI</option>
                </select>
              </div>
            )}

            <div className="space-y-1.5">
              <label className="text-xs text-slate-400">
                {selectedAdapter === "huggingface"
                  ? "HF_HOME Cache Path (leave blank to use Vault's hf_cache)"
                  : selectedAdapter === "lmstudio"
                  ? "LM Studio Models Directory"
                  : "Application Root Directory"}
              </label>
              <PathInput
                value={rootPath}
                onChange={setRootPath}
                placeholder="F:\REPOS\ComfyUI"
                mode="folder"
              />

              {/* Clickable auto-detected paths */}
              {currentAdapterMeta && currentAdapterMeta.detected_paths.length > 0 && (
                <div className="space-y-1 pt-1">
                  <div className="text-[11px] text-emerald-400 flex items-center gap-1">
                    <CheckCircle2 className="h-3 w-3" />
                    Auto-detected on this PC (click to use):
                  </div>
                  <div className="flex flex-wrap gap-1.5">
                    {currentAdapterMeta.detected_paths.map((dp) => (
                      <button
                        key={dp}
                        type="button"
                        onClick={() => setRootPath(dp)}
                        className={`rounded border px-2 py-0.5 text-[11px] font-mono cursor-pointer transition ${
                          rootPath.toLowerCase() === dp.toLowerCase()
                            ? "border-emerald-500/60 bg-emerald-500/15 text-emerald-200"
                            : "border-slate-700 bg-slate-950 text-slate-300 hover:border-indigo-500/50"
                        }`}
                      >
                        {dp}
                      </button>
                    ))}
                  </div>
                </div>
              )}
            </div>

            {!editingAppId && (
              <label className="flex items-center gap-2 text-xs text-slate-300 cursor-pointer">
                <input
                  type="checkbox"
                  checked={addDefaultRules}
                  onChange={(e) => setAddDefaultRules(e.target.checked)}
                  className="rounded border-slate-600 bg-slate-900 text-indigo-500"
                />
                Auto-create recommended default folder/glob mapping rules for this adapter
              </label>
            )}

            <div className="flex justify-end gap-2 pt-2">
              <button
                type="button"
                onClick={() => setShowModal(false)}
                className="rounded-lg border border-slate-700 px-4 py-2 text-xs text-slate-300 hover:bg-slate-800 cursor-pointer"
              >
                Cancel
              </button>
              <button
                type="submit"
                className="rounded-lg bg-indigo-600 px-4 py-2 text-xs font-semibold text-white hover:bg-indigo-500 cursor-pointer"
              >
                {editingAppId ? "Save Changes" : "Add Application"}
              </button>
            </div>
          </form>
        </ModalOverlay>
      )}

      {/* YAML Preview Modal */}
      {previewYaml && (
        <ModalOverlay
          onClose={() => setPreviewYaml(null)}
          className="fixed inset-0 z-50 flex items-center justify-center bg-black/70 p-6"
        >
          <div className="flex max-h-[85vh] w-full max-w-2xl flex-col rounded-xl border border-slate-700 bg-slate-900 shadow-2xl">
            <div className="flex items-center justify-between border-b border-slate-800 px-5 py-3">
              <h3 className="text-sm font-semibold text-white">{previewYaml.title}</h3>
              <button
                onClick={() => setPreviewYaml(null)}
                className="rounded px-2 py-1 text-xs text-slate-400 hover:bg-slate-800 cursor-pointer"
              >
                Close
              </button>
            </div>
            <pre className="flex-1 overflow-auto p-5 text-xs font-mono text-emerald-200">
              {previewYaml.content}
            </pre>
          </div>
        </ModalOverlay>
      )}

      {/* Ollama Modelfile Bridge Modal */}
      {ollamaModalApp && (
        <ModalOverlay
          onClose={() => setOllamaModalApp(null)}
          className="fixed inset-0 z-50 flex items-center justify-center bg-black/70 p-6"
        >
          <div className="w-full max-w-xl rounded-xl border border-slate-700 bg-slate-900 p-6 space-y-4 shadow-2xl">
            <h3 className="text-base font-semibold text-white">Register Vault GGUF in Ollama</h3>
            <div className="space-y-1">
              <label className="text-xs text-slate-400">Vault GGUF File</label>
              {vaultModels.length > 0 ? (
                <select
                  value={ollamaGguf}
                  onChange={(e) => setOllamaGguf(e.target.value)}
                  className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-sm text-slate-200"
                >
                  {vaultModels.map((m) => (
                    <option key={m.abs_path} value={m.abs_path}>
                      {m.rel_path} ({formatBytes(m.size_bytes)})
                    </option>
                  ))}
                </select>
              ) : (
                <PathInput
                  value={ollamaGguf}
                  onChange={setOllamaGguf}
                  placeholder="D:\Models\gguf\model.gguf"
                  mode="file"
                />
              )}
            </div>
            <div className="space-y-1">
              <label className="text-xs text-slate-400">Ollama Model Tag</label>
              <input
                type="text"
                value={ollamaModelName}
                onChange={(e) => setOllamaModelName(e.target.value)}
                placeholder="qwen2.5-coder:14b-local"
                className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-sm text-slate-100"
              />
            </div>
            {ollamaOutput && (
              <pre className="max-h-48 overflow-auto rounded-lg bg-slate-950 p-3 text-[11px] font-mono text-slate-300">
                {ollamaOutput}
              </pre>
            )}
            <div className="flex justify-end gap-2 pt-2">
              <button
                onClick={() => setOllamaModalApp(null)}
                className="rounded-lg border border-slate-700 px-3 py-2 text-xs text-slate-300 hover:bg-slate-800 cursor-pointer"
              >
                Close
              </button>
              <button
                onClick={() => handleOllamaImport(false)}
                className="rounded-lg border border-indigo-500/40 bg-indigo-500/15 px-3 py-2 text-xs font-medium text-indigo-300 hover:bg-indigo-500/25 cursor-pointer"
              >
                Generate Modelfile
              </button>
              <button
                onClick={() => handleOllamaImport(true)}
                className="rounded-lg bg-indigo-600 px-4 py-2 text-xs font-semibold text-white hover:bg-indigo-500 cursor-pointer"
              >
                Run ollama create
              </button>
            </div>
          </div>
        </ModalOverlay>
      )}
    </div>
  );
};
