import React, { useEffect, useState } from "react";
import { FolderGit2, Link2, Plus, Trash2 } from "lucide-react";
import { api } from "../api/client";
import { ModalOverlay, PathInput } from "../components/Shared";
import type {
  AppProfile,
  ExplicitMapping,
  LinkStrategy,
  MappingRule,
  RuleMode,
} from "../types";

interface MappingsProps {
  notify: (msg: string, type?: "ok" | "err") => void;
}

export const Mappings: React.FC<MappingsProps> = ({ notify }) => {
  const [tab, setTab] = useState<"rules" | "explicit">("rules");
  const [apps, setApps] = useState<AppProfile[]>([]);
  const [categories, setCategories] = useState<string[]>([]);
  const [rules, setRules] = useState<MappingRule[]>([]);
  const [mappings, setMappings] = useState<ExplicitMapping[]>([]);

  // New Rule form
  const [showRuleForm, setShowRuleForm] = useState(false);
  const [rName, setRName] = useState("");
  const [rAppId, setRAppId] = useState("");
  const [rCat, setRCat] = useState("gguf");
  const [rMode, setRMode] = useState<RuleMode>("files");
  const [rGlob, setRGlob] = useState("**/*.gguf");
  const [rTargetSub, setRTargetSub] = useState("");
  const [rFlatten, setRFlatten] = useState(false);
  const [rLinkMode, setRLinkMode] = useState<LinkStrategy>("auto");

  // New Explicit Mapping form
  const [showMapForm, setShowMapForm] = useState(false);
  const [mAppId, setMAppId] = useState("");
  const [mSource, setMSource] = useState("");
  const [mTarget, setMTarget] = useState("");
  const [mLinkMode, setMLinkMode] = useState<LinkStrategy>("auto");
  const [mNote, setMNote] = useState("");

  const load = async () => {
    try {
      const [aRes, vRes, rRes, mRes] = await Promise.all([
        api.getApps(),
        api.getVaultModels(),
        api.getRules(),
        api.getMappings(),
      ]);
      setApps(aRes.apps);
      setCategories(Object.keys(vRes.categories));
      setRules(rRes.rules);
      setMappings(mRes.mappings);
      if (!rAppId && aRes.apps.length > 0) setRAppId(aRes.apps[0].id);
    } catch (e) {
      notify(String(e), "err");
    }
  };

  useEffect(() => {
    load();
  }, []);

  const appNameById = (id: string | null) =>
    apps.find((a) => a.id === id)?.name || (id ? id : "Custom Path");

  const saveRule = async () => {
    if (!rAppId) {
      notify("Add an application first before creating a rule.", "err");
      return;
    }
    try {
      await api.createRule({
        name: rName.trim() || `${rCat} -> ${appNameById(rAppId)}`,
        app_id: rAppId,
        source_category: rCat,
        source_subpath: "",
        glob: rMode === "folder_junction" ? "*" : rGlob.trim() || "**/*",
        exclude_globs: [],
        mode: rMode,
        target_subpath: rTargetSub.trim(),
        flatten: rFlatten,
        link_mode: rMode === "folder_junction" ? "junction" : rLinkMode,
        enabled: true,
      });
      notify("Rule added. Preview in Sync Center to apply.");
      setShowRuleForm(false);
      setRName("");
      setRTargetSub("");
      await load();
    } catch (err) {
      notify(String(err), "err");
    }
  };

  const handleCreateRule = async (e: React.FormEvent) => {
    e.preventDefault();
    await saveRule();
  };

  const saveMapping = async () => {
    if (!mSource.trim() || !mTarget.trim()) {
      notify("Enter both Vault Source and Target Path to save.", "err");
      return;
    }
    try {
      await api.createMapping({
        app_id: mAppId || null,
        source: mSource.trim(),
        target: mTarget.trim(),
        link_mode: mLinkMode,
        enabled: true,
        note: mNote.trim(),
      });
      notify("Explicit file mapping added.");
      setShowMapForm(false);
      setMSource("");
      setMTarget("");
      setMNote("");
      await load();
    } catch (err) {
      notify(String(err), "err");
    }
  };

  const handleCreateMapping = async (e: React.FormEvent) => {
    e.preventDefault();
    await saveMapping();
  };

  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-2xl font-bold text-white">Rules & Explicit Mappings</h1>
          <p className="text-xs text-slate-400">
            Automate whole categories via folder junctions & globs, or pin individual models for custom nodes.
          </p>
        </div>
        <div className="flex gap-2">
          <button
            onClick={() => setShowRuleForm(true)}
            className="inline-flex items-center gap-1.5 rounded-lg bg-indigo-600 px-3.5 py-2 text-xs font-semibold text-white hover:bg-indigo-500 cursor-pointer"
          >
            <Plus className="h-4 w-4" />
            New Folder/Glob Rule
          </button>
          <button
            onClick={() => setShowMapForm(true)}
            className="inline-flex items-center gap-1.5 rounded-lg border border-slate-700 bg-slate-800 px-3.5 py-2 text-xs font-medium text-slate-200 hover:bg-slate-700 cursor-pointer"
          >
            <Link2 className="h-4 w-4 text-sky-400" />
            New Explicit Link
          </button>
        </div>
      </div>

      {/* Sub-tabs */}
      <div className="flex gap-2 border-b border-slate-800 pb-2">
        <button
          onClick={() => setTab("rules")}
          className={`inline-flex items-center gap-1.5 rounded-lg px-3 py-1.5 text-xs font-medium cursor-pointer ${
            tab === "rules"
              ? "bg-indigo-500/20 text-indigo-300 border border-indigo-500/30"
              : "text-slate-400 hover:text-slate-200"
          }`}
        >
          <FolderGit2 className="h-3.5 w-3.5" />
          Folder & Glob Rules ({rules.length})
        </button>
        <button
          onClick={() => setTab("explicit")}
          className={`inline-flex items-center gap-1.5 rounded-lg px-3 py-1.5 text-xs font-medium cursor-pointer ${
            tab === "explicit"
              ? "bg-indigo-500/20 text-indigo-300 border border-indigo-500/30"
              : "text-slate-400 hover:text-slate-200"
          }`}
        >
          <Link2 className="h-3.5 w-3.5" />
          Explicit File Links ({mappings.length})
        </button>
      </div>

      {tab === "rules" ? (
        <div className="space-y-2.5">
          {rules.length === 0 ? (
            <div className="rounded-xl border border-dashed border-slate-800 p-10 text-center text-sm text-slate-400">
              No mapping rules yet. Add an app preset or create a custom glob/junction rule.
            </div>
          ) : (
            rules.map((r) => (
              <div
                key={r.id}
                className="flex flex-wrap items-center justify-between gap-4 rounded-xl border border-slate-800 bg-slate-900/60 px-4 py-3.5"
              >
                <div className="space-y-1">
                  <div className="flex items-center gap-2">
                    <span className="text-sm font-semibold text-white">
                      {r.name || `${r.source_category} -> ${appNameById(r.app_id)}`}
                    </span>
                    <span className="rounded bg-violet-500/15 px-1.5 py-0.5 text-[10px] font-semibold uppercase text-violet-300">
                      {r.mode === "folder_junction" ? "Folder Junction" : `Glob: ${r.glob}`}
                    </span>
                    <span className="rounded bg-slate-800 px-1.5 py-0.5 text-[10px] uppercase text-slate-400">
                      {r.link_mode}
                    </span>
                  </div>
                  <div className="text-xs font-mono text-slate-400">
                    Vault[{r.source_category || "root"}] → {appNameById(r.app_id)}
                    {r.target_subpath ? `\\${r.target_subpath}` : ""}
                  </div>
                </div>
                <button
                  onClick={async () => {
                    await api.deleteRule(r.id);
                    notify("Deleted rule.");
                    await load();
                  }}
                  className="rounded p-1.5 text-slate-400 hover:bg-rose-500/15 hover:text-rose-400 cursor-pointer"
                >
                  <Trash2 className="h-4 w-4" />
                </button>
              </div>
            ))
          )}
        </div>
      ) : (
        <div className="space-y-2.5">
          {mappings.length === 0 ? (
            <div className="rounded-xl border border-dashed border-slate-800 p-10 text-center text-sm text-slate-400">
              No explicit file mappings yet. Use explicit links for custom nodes or per-file overrides.
            </div>
          ) : (
            mappings.map((m) => (
              <div
                key={m.id}
                className="flex flex-wrap items-center justify-between gap-4 rounded-xl border border-slate-800 bg-slate-900/60 px-4 py-3.5"
              >
                <div className="space-y-1 min-w-0">
                  <div className="flex items-center gap-2">
                    <span className="text-xs font-mono text-emerald-300 truncate">{m.source}</span>
                    <span className="rounded bg-slate-800 px-1.5 py-0.5 text-[10px] uppercase text-slate-400">
                      {m.link_mode}
                    </span>
                  </div>
                  <div className="text-xs font-mono text-slate-400 truncate">→ {m.target}</div>
                  {m.note && <div className="text-[11px] text-slate-500">{m.note}</div>}
                </div>
                <button
                  onClick={async () => {
                    await api.deleteMapping(m.id);
                    notify("Deleted explicit mapping.");
                    await load();
                  }}
                  className="rounded p-1.5 text-slate-400 hover:bg-rose-500/15 hover:text-rose-400 cursor-pointer"
                >
                  <Trash2 className="h-4 w-4" />
                </button>
              </div>
            ))
          )}
        </div>
      )}

      {/* Create Rule Modal */}
      {showRuleForm && (
        <ModalOverlay
          onClose={() => setShowRuleForm(false)}
          hasUnsavedChanges={Boolean(rName.trim() || rTargetSub.trim() || rFlatten)}
          onSaveAndClose={saveRule}
          saveLabel="Save Rule"
        >
          <form
            onSubmit={handleCreateRule}
            className="w-full max-w-lg rounded-xl border border-slate-700 bg-slate-900 p-6 space-y-4 shadow-2xl"
          >
            <h3 className="text-base font-semibold text-white">New Folder / Glob Mapping Rule</h3>
            <div className="space-y-1">
              <label className="text-xs text-slate-400">Rule Label</label>
              <input
                type="text"
                value={rName}
                onChange={(e) => setRName(e.target.value)}
                placeholder="e.g. All GGUFs -> LM Studio"
                className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-sm text-slate-100"
              />
            </div>
            <div className="grid grid-cols-2 gap-3">
              <div className="space-y-1">
                <label className="text-xs text-slate-400">Target Application</label>
                <select
                  value={rAppId}
                  onChange={(e) => setRAppId(e.target.value)}
                  className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-sm text-slate-200"
                >
                  {apps.map((a) => (
                    <option key={a.id} value={a.id}>
                      {a.name}
                    </option>
                  ))}
                </select>
              </div>
              <div className="space-y-1">
                <label className="text-xs text-slate-400">Vault Category</label>
                <select
                  value={rCat}
                  onChange={(e) => setRCat(e.target.value)}
                  className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-sm text-slate-200"
                >
                  {categories.map((c) => (
                    <option key={c} value={c}>
                      {c}
                    </option>
                  ))}
                </select>
              </div>
            </div>
            <div className="grid grid-cols-2 gap-3">
              <div className="space-y-1">
                <label className="text-xs text-slate-400">Rule Mode</label>
                <select
                  value={rMode}
                  onChange={(e) => setRMode(e.target.value as RuleMode)}
                  className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-sm text-slate-200"
                >
                  <option value="files">Per-file glob matching</option>
                  <option value="folder_junction">Whole-folder Junction</option>
                </select>
              </div>
              {rMode === "files" && (
                <div className="space-y-1">
                  <label className="text-xs text-slate-400">Glob Pattern</label>
                  <input
                    type="text"
                    value={rGlob}
                    onChange={(e) => setRGlob(e.target.value)}
                    placeholder="**/*.gguf"
                    className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-sm font-mono text-slate-100"
                  />
                </div>
              )}
            </div>
            <div className="grid grid-cols-2 gap-3">
              <div className="space-y-1">
                <label className="text-xs text-slate-400">App Target Subfolder (optional)</label>
                <input
                  type="text"
                  value={rTargetSub}
                  onChange={(e) => setRTargetSub(e.target.value)}
                  placeholder="models/Lora"
                  className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-sm font-mono text-slate-100"
                />
              </div>
              <div className="space-y-1">
                <label className="text-xs text-slate-400">Link Strategy</label>
                <select
                  value={rLinkMode}
                  onChange={(e) => setRLinkMode(e.target.value as LinkStrategy)}
                  className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-sm text-slate-200"
                >
                  <option value="auto">Auto</option>
                  <option value="hardlink">HardLink</option>
                  <option value="symlink">SymLink</option>
                  <option value="junction">Junction</option>
                </select>
              </div>
            </div>
            {rMode === "files" && (
              <label className="flex items-center gap-2 text-xs text-slate-300 cursor-pointer">
                <input
                  type="checkbox"
                  checked={rFlatten}
                  onChange={(e) => setRFlatten(e.target.checked)}
                />
                Flatten nested subfolders into target folder
              </label>
            )}
            <div className="flex justify-end gap-2 pt-2">
              <button
                type="button"
                onClick={() => setShowRuleForm(false)}
                className="rounded-lg border border-slate-700 px-4 py-2 text-xs text-slate-300 cursor-pointer"
              >
                Cancel
              </button>
              <button
                type="submit"
                className="rounded-lg bg-indigo-600 px-4 py-2 text-xs font-semibold text-white hover:bg-indigo-500 cursor-pointer"
              >
                Save Rule
              </button>
            </div>
          </form>
        </ModalOverlay>
      )}

      {/* Create Explicit Mapping Modal */}
      {showMapForm && (
        <ModalOverlay
          onClose={() => setShowMapForm(false)}
          hasUnsavedChanges={Boolean(mSource.trim() || mTarget.trim() || mNote.trim())}
          onSaveAndClose={saveMapping}
          saveLabel="Save Mapping"
        >
          <form
            onSubmit={handleCreateMapping}
            className="w-full max-w-lg rounded-xl border border-slate-700 bg-slate-900 p-6 space-y-4 shadow-2xl"
          >
            <h3 className="text-base font-semibold text-white">New Explicit File/Folder Link</h3>
            <div className="space-y-1">
              <label className="text-xs text-slate-400">
                Vault Source (relative to vault or absolute)
              </label>
              <PathInput
                value={mSource}
                onChange={setMSource}
                placeholder="diffusion/flux/flux1-dev.safetensors"
                mode="file"
              />
            </div>
            <div className="space-y-1">
              <label className="text-xs text-slate-400">App (optional)</label>
              <select
                value={mAppId}
                onChange={(e) => setMAppId(e.target.value)}
                className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-sm text-slate-200"
              >
                <option value="">None (use absolute target)</option>
                {apps.map((a) => (
                  <option key={a.id} value={a.id}>
                    {a.name}
                  </option>
                ))}
              </select>
            </div>
            <div className="space-y-1">
              <label className="text-xs text-slate-400">Target Path</label>
              <PathInput
                value={mTarget}
                onChange={setMTarget}
                placeholder="D:\Apps\ComfyUI\models\unet\flux1-dev.safetensors"
                mode="file"
              />
            </div>
            <div className="grid grid-cols-2 gap-3">
              <div className="space-y-1">
                <label className="text-xs text-slate-400">Link Strategy</label>
                <select
                  value={mLinkMode}
                  onChange={(e) => setMLinkMode(e.target.value as LinkStrategy)}
                  className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-sm text-slate-200"
                >
                  <option value="auto">Auto</option>
                  <option value="hardlink">HardLink</option>
                  <option value="symlink">SymLink</option>
                  <option value="junction">Junction</option>
                </select>
              </div>
              <div className="space-y-1">
                <label className="text-xs text-slate-400">Note (optional)</label>
                <input
                  type="text"
                  value={mNote}
                  onChange={(e) => setMNote(e.target.value)}
                  placeholder="Custom node hardcoded path"
                  className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-sm text-slate-100"
                />
              </div>
            </div>
            <div className="flex justify-end gap-2 pt-2">
              <button
                type="button"
                onClick={() => setShowMapForm(false)}
                className="rounded-lg border border-slate-700 px-4 py-2 text-xs text-slate-300 cursor-pointer"
              >
                Cancel
              </button>
              <button
                type="submit"
                className="rounded-lg bg-indigo-600 px-4 py-2 text-xs font-semibold text-white hover:bg-indigo-500 cursor-pointer"
              >
                Add Mapping
              </button>
            </div>
          </form>
        </ModalOverlay>
      )}
    </div>
  );
};
