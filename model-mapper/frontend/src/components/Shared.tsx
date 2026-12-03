import React, { useEffect, useState } from "react";
import { FolderOpen } from "lucide-react";
import { api } from "../api/client";

export const ModalOverlay: React.FC<{
  onClose: () => void;
  hasUnsavedChanges?: boolean;
  onSaveAndClose?: () => void | Promise<void>;
  saveLabel?: string;
  unsavedMessage?: string;
  className?: string;
  children: React.ReactNode;
}> = ({
  onClose,
  hasUnsavedChanges = false,
  onSaveAndClose,
  saveLabel = "Save & Close",
  unsavedMessage = "You have unsaved changes. Would you like to save before closing?",
  className = "fixed inset-0 z-50 flex items-center justify-center bg-black/70 p-4",
  children,
}) => {
  const [confirmOpen, setConfirmOpen] = useState(false);
  const [saving, setSaving] = useState(false);

  const requestClose = () => {
    if (hasUnsavedChanges) {
      setConfirmOpen(true);
    } else {
      onClose();
    }
  };

  useEffect(() => {
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === "Escape") {
        e.stopPropagation();
        if (confirmOpen) {
          setConfirmOpen(false);
        } else {
          requestClose();
        }
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [hasUnsavedChanges, confirmOpen]);

  const handleSave = async () => {
    if (!onSaveAndClose) {
      onClose();
      return;
    }
    setSaving(true);
    try {
      await onSaveAndClose();
    } finally {
      setSaving(false);
      setConfirmOpen(false);
    }
  };

  return (
    <div
      className={className}
      onMouseDown={(e) => {
        if (e.target === e.currentTarget) {
          requestClose();
        }
      }}
    >
      {children}

      {confirmOpen && (
        <div
          className="fixed inset-0 z-[60] flex items-center justify-center bg-black/75 p-4"
          onMouseDown={(e) => {
            if (e.target === e.currentTarget) setConfirmOpen(false);
          }}
        >
          <div className="w-full max-w-sm rounded-xl border border-amber-500/40 bg-slate-900 p-5 shadow-2xl space-y-4">
            <div className="space-y-1">
              <h4 className="text-sm font-bold text-white">Unsaved Changes</h4>
              <p className="text-xs text-slate-300">{unsavedMessage}</p>
            </div>
            <div className="flex flex-wrap justify-end gap-2">
              <button
                type="button"
                onClick={() => setConfirmOpen(false)}
                className="rounded-lg border border-slate-700 px-3 py-1.5 text-xs text-slate-300 hover:bg-slate-800 cursor-pointer"
              >
                Keep Editing
              </button>
              <button
                type="button"
                onClick={() => {
                  setConfirmOpen(false);
                  onClose();
                }}
                className="rounded-lg border border-rose-500/40 bg-rose-500/15 px-3 py-1.5 text-xs font-medium text-rose-200 hover:bg-rose-500/25 cursor-pointer"
              >
                Discard
              </button>
              {onSaveAndClose && (
                <button
                  type="button"
                  disabled={saving}
                  onClick={handleSave}
                  className="rounded-lg bg-indigo-600 px-3 py-1.5 text-xs font-semibold text-white hover:bg-indigo-500 disabled:opacity-50 cursor-pointer"
                >
                  {saving ? "Saving..." : saveLabel}
                </button>
              )}
            </div>
          </div>
        </div>
      )}
    </div>
  );
};

interface PathInputProps {
  value: string;
  onChange: (val: string) => void;
  placeholder?: string;
  mode?: "folder" | "file";
  className?: string;
}

export const PathInput: React.FC<PathInputProps> = ({
  value,
  onChange,
  placeholder,
  mode = "folder",
  className = "",
}) => {
  const hasNativePicker = Boolean(window.pywebview?.api);

  const handlePick = async () => {
    const picked =
      mode === "file"
        ? await api.pickFile("Select File", value)
        : await api.pickFolder("Select Folder", value);
    if (picked) onChange(picked);
  };

  return (
    <div className={`flex gap-2 ${className}`}>
      <input
        type="text"
        value={value}
        onChange={(e) => onChange(e.target.value)}
        placeholder={placeholder}
        className="flex-1 rounded-lg border border-slate-700/80 bg-slate-900/90 px-3 py-2 text-sm text-slate-100 placeholder-slate-500 focus:border-indigo-500 focus:outline-none font-mono"
      />
      {hasNativePicker && (
        <button
          type="button"
          onClick={handlePick}
          className="inline-flex items-center gap-1.5 rounded-lg border border-slate-700 bg-slate-800 px-3 py-2 text-xs font-medium text-slate-200 hover:bg-slate-700 transition cursor-pointer"
          title={`Browse for ${mode}`}
        >
          <FolderOpen className="h-4 w-4 text-indigo-400" />
          Browse
        </button>
      )}
    </div>
  );
};

export const ActionBadge: React.FC<{ action: string }> = ({ action }) => {
  const styles: Record<string, string> = {
    create_hardlink: "bg-emerald-500/15 text-emerald-300 border-emerald-500/30",
    create_symlink: "bg-sky-500/15 text-sky-300 border-sky-500/30",
    create_dir_symlink: "bg-sky-500/15 text-sky-300 border-sky-500/30",
    create_junction: "bg-violet-500/15 text-violet-300 border-violet-500/30",
    update_config: "bg-indigo-500/15 text-indigo-300 border-indigo-500/30",
    set_env_var: "bg-cyan-500/15 text-cyan-300 border-cyan-500/30",
    repair_link: "bg-amber-500/15 text-amber-300 border-amber-500/30",
    prune_stale: "bg-orange-500/15 text-orange-300 border-orange-500/30",
    conflict: "bg-rose-500/15 text-rose-300 border-rose-500/30",
    missing_source: "bg-rose-500/15 text-rose-300 border-rose-500/30",
    error: "bg-red-500/20 text-red-300 border-red-500/40",
    skip_up_to_date: "bg-slate-700/40 text-slate-400 border-slate-700",
  };
  const labels: Record<string, string> = {
    create_hardlink: "HardLink",
    create_symlink: "SymLink",
    create_dir_symlink: "DirSymLink",
    create_junction: "Junction",
    update_config: "Config",
    set_env_var: "Env Var",
    repair_link: "Repair",
    prune_stale: "Prune",
    conflict: "Conflict",
    missing_source: "Missing",
    error: "Error",
    skip_up_to_date: "Synced",
  };
  return (
    <span
      className={`inline-flex items-center rounded-md border px-2 py-0.5 text-[11px] font-semibold uppercase tracking-wide ${
        styles[action] ?? "bg-slate-800 text-slate-300 border-slate-700"
      }`}
    >
      {labels[action] ?? action}
    </span>
  );
};

export const QuantBadge: React.FC<{ quant: string; source?: string }> = ({ quant, source }) => {
  if (!quant) return null;
  const q = quant.toUpperCase();
  let cls = "bg-slate-800 text-slate-200 border-slate-700";
  if (q.includes("FP8") || q.includes("MXFP4") || q.includes("FP4")) {
    cls = "bg-fuchsia-500/15 text-fuchsia-300 border-fuchsia-500/35";
  } else if (q.includes("BF16") || q.includes("FP16") || q.includes("F16")) {
    cls = "bg-indigo-500/15 text-indigo-300 border-indigo-500/35";
  } else if (q.startsWith("Q8") || q.startsWith("Q6")) {
    cls = "bg-emerald-500/15 text-emerald-300 border-emerald-500/35";
  } else if (q.startsWith("Q4") || q.startsWith("Q5") || q.startsWith("IQ4")) {
    cls = "bg-sky-500/15 text-sky-300 border-sky-500/35";
  } else if (q.startsWith("Q2") || q.startsWith("Q3") || q.startsWith("IQ")) {
    cls = "bg-amber-500/15 text-amber-300 border-amber-500/35";
  } else if (q.includes("AWQ") || q.includes("GPTQ") || q.includes("EXL") || q.includes("NF4") || q.includes("INT")) {
    cls = "bg-cyan-500/15 text-cyan-300 border-cyan-500/35";
  }
  return (
    <span
      title={source ? `Quantization detected from ${source}` : "Quantization"}
      className={`inline-flex items-center rounded-md border px-2 py-0.5 text-[10px] font-bold tracking-wider uppercase font-mono ${cls}`}
    >
      {quant}
    </span>
  );
};

export const FormatBadge: React.FC<{ format: string; shardCount?: number }> = ({
  format,
  shardCount = 1,
}) => {
  const label =
    format === "hf_bundle"
      ? `HF · ${shardCount} shard${shardCount === 1 ? "" : "s"}`
      : format === "gguf_sharded"
      ? `GGUF · ${shardCount} shards`
      : format.toUpperCase();
  return (
    <span className="inline-flex items-center rounded-md border border-slate-700/80 bg-slate-800/80 px-1.5 py-0.5 text-[10px] font-medium text-slate-300 font-mono">
      {label}
    </span>
  );
};

export const TaskBadge: React.FC<{ label: string; domain?: string }> = ({ label, domain }) => {
  if (!label) return null;
  const domainStyles: Record<string, string> = {
    Multimodal: "bg-amber-500/15 text-amber-300 border-amber-500/35",
    "Computer Vision": "bg-sky-500/15 text-sky-300 border-sky-500/35",
    "Natural Language Processing": "bg-rose-500/15 text-rose-300 border-rose-500/35",
    Audio: "bg-emerald-500/15 text-emerald-300 border-emerald-500/35",
    Tabular: "bg-indigo-500/15 text-indigo-300 border-indigo-500/35",
    "Reinforcement Learning": "bg-yellow-500/15 text-yellow-300 border-yellow-500/35",
    Other: "bg-violet-500/15 text-violet-300 border-violet-500/35",
  };
  const cls = domainStyles[domain || ""] || "bg-slate-800 text-slate-300 border-slate-700";
  return (
    <span
      title={domain ? `HF Task (${domain})` : "HF Task"}
      className={`inline-flex items-center rounded-md border px-1.5 py-0.5 text-[10px] font-semibold ${cls}`}
    >
      {label}
    </span>
  );
};

export const LibraryBadge: React.FC<{ library: string }> = ({ library }) => (
  <span className="inline-flex items-center rounded-md border border-slate-700 bg-slate-900 px-1.5 py-0.5 text-[10px] font-medium text-slate-300">
    {library}
  </span>
);

export const ModelTreeBadge: React.FC<{ tree: string }> = ({ tree }) => {
  if (!tree) return null;
  const styles: Record<string, string> = {
    Base: "bg-slate-800/90 text-slate-300 border-slate-700",
    Finetunes: "bg-indigo-500/15 text-indigo-300 border-indigo-500/30",
    Quantizations: "bg-fuchsia-500/15 text-fuchsia-300 border-fuchsia-500/30",
    Adapters: "bg-teal-500/15 text-teal-300 border-teal-500/30",
    Merges: "bg-orange-500/15 text-orange-300 border-orange-500/30",
  };
  return (
    <span
      title="HF Model Tree"
      className={`inline-flex items-center rounded-md border px-1.5 py-0.5 text-[10px] font-medium ${
        styles[tree] || "bg-slate-800 text-slate-300 border-slate-700"
      }`}
    >
      {tree}
    </span>
  );
};

export const MiscTagBadge: React.FC<{ tag: string }> = ({ tag }) => (
  <span className="inline-flex items-center rounded-md border border-cyan-500/30 bg-cyan-500/10 px-1.5 py-0.5 text-[10px] font-medium text-cyan-300">
    {tag === "Mixture of Experts" ? "MoE" : tag}
  </span>
);

export const FORMAT_DOT_STYLE = {
  color: "#38bdf8",
  glow: "rgba(56, 189, 248, 0.9)",
};

export const BIT_TIER_COLORS: Record<string, { color: string; glow: string; label: string }> = {
  "32-bit": { color: "#f8fafc", glow: "rgba(248, 250, 252, 0.9)", label: "32-bit" },
  "16-bit": { color: "#818cf8", glow: "rgba(129, 140, 248, 0.9)", label: "16-bit" },
  "8-bit": { color: "#a78bfa", glow: "rgba(167, 139, 250, 0.9)", label: "8-bit" },
  "6-bit": { color: "#c026d3", glow: "rgba(192, 38, 211, 0.9)", label: "6-bit" },
  "5-bit": { color: "#e879f9", glow: "rgba(232, 121, 249, 0.9)", label: "5-bit" },
  "4-bit": { color: "#f472b6", glow: "rgba(244, 114, 182, 0.9)", label: "4-bit" },
  "3-bit": { color: "#db2777", glow: "rgba(219, 39, 119, 0.9)", label: "3-bit" },
  "2-bit": { color: "#2dd4bf", glow: "rgba(45, 212, 191, 0.9)", label: "2-bit" },
  "1.58-bit": { color: "#ddd6fe", glow: "rgba(221, 214, 254, 0.9)", label: "1.58-bit" },
  "1-bit": { color: "#94a3b8", glow: "rgba(148, 163, 184, 0.85)", label: "1-bit" },
};

export function getQuantBitTier(qCol: string): string {
  const q = qCol.toUpperCase();
  if (q === "SHA-256") return "SHA";
  if (q === "SAFETENSORS" || q === "GGUF" || q === "MLX" || q === "EXL2") return "FORMAT";
  if (q === "FP32" || q === "F32") return "32-bit";
  if (q === "BF16" || q === "FP16" || q === "F16") return "16-bit";
  if (q.startsWith("FP8") || q.startsWith("Q8") || q === "INT8" || q === "W8A8" || q === "W8A16") {
    return "8-bit";
  }
  if (q.startsWith("Q6")) return "6-bit";
  if (q.startsWith("Q5")) return "5-bit";
  if (
    q === "NVFP4" ||
    q === "MXFP4" ||
    q === "FP4" ||
    q.startsWith("Q4") ||
    q.startsWith("IQ4") ||
    q === "AWQ" ||
    q === "GPTQ" ||
    q === "NF4" ||
    q === "INT4" ||
    q === "W4A16" ||
    q === "EXL3"
  ) {
    return "4-bit";
  }
  if (q.startsWith("Q3") || q.startsWith("IQ3")) return "3-bit";
  if (q.startsWith("Q2") || q.startsWith("IQ2")) return "2-bit";
  if (q.includes("1.58") || q.startsWith("BITNET") || q.startsWith("TQ")) return "1.58-bit";
  if (q.startsWith("IQ1") || q.startsWith("Q1")) return "1-bit";
  return "";
}

function quantDotInlineStyle(quant: string): React.CSSProperties {
  const tier = getQuantBitTier(quant);
  if (tier === "FORMAT") {
    return {
      backgroundColor: FORMAT_DOT_STYLE.color,
      boxShadow: `0 0 8px 2px ${FORMAT_DOT_STYLE.glow}`,
    };
  }
  const spec = BIT_TIER_COLORS[tier];
  if (spec) {
    return {
      backgroundColor: spec.color,
      boxShadow: `0 0 8px 2px ${spec.glow}`,
    };
  }
  return {
    backgroundColor: "#94a3b8",
    boxShadow: "0 0 8px 2px rgba(148, 163, 184, 0.85)",
  };
}

export const QuantDot: React.FC<{
  quant: string;
  active: boolean;
  count?: number;
  status?: "default" | "verified" | "partial" | "failed";
  customStyle?: React.CSSProperties;
  titleOverride?: string;
}> = ({ quant, active, count, status = "default", customStyle, titleOverride }) => {
  const dotCls =
    status === "verified"
      ? "mm-quant-dot--active mm-quant-dot--verified bg-emerald-400 shadow-[0_0_8px_2px_rgba(52,211,153,0.95)]"
      : status === "failed"
      ? "mm-quant-dot--active mm-quant-dot--failed bg-rose-500 shadow-[0_0_8px_2px_rgba(244,63,94,0.95)]"
      : status === "partial"
      ? "mm-quant-dot--active mm-quant-dot--partial"
      : active
      ? "mm-quant-dot--active"
      : "mm-quant-dot--inactive bg-slate-700/45 ring-1 ring-slate-700/40";

  const resolvedStyle =
    customStyle ?? (status === "default" && active ? quantDotInlineStyle(quant) : undefined);

  const tooltip =
    titleOverride ??
    (active ? `${quant}${count ? ` (${count})` : ""}` : `No ${quant}`);

  return (
    <span
      data-quant={quant}
      data-active={active || status !== "default" ? "true" : "false"}
      data-verify-status={status}
      title={tooltip}
      style={resolvedStyle}
      className={`mm-quant-dot inline-block h-2.5 w-2.5 rounded-full transition-all ${dotCls}`}
    />
  );
};
