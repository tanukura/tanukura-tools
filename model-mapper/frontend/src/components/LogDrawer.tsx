import React, { useEffect, useRef, useState } from "react";
import {
  ChevronDown,
  Copy,
  FolderOpen,
  Search,
  Terminal,
  Trash2,
} from "lucide-react";
import { api } from "../api/client";
import type { LogEntry } from "../types";

interface LogDrawerProps {
  open: boolean;
  onClose: () => void;
  onStatsChange?: (stats: { count: number; errors: number; verbose: boolean }) => void;
}

export const LogDrawer: React.FC<LogDrawerProps> = ({ open, onClose, onStatsChange }) => {
  const [entries, setEntries] = useState<LogEntry[]>([]);
  const [verbose, setVerbose] = useState(true);
  const [logFile, setLogFile] = useState("");
  const [level, setLevel] = useState("ALL");
  const [filter, setFilter] = useState("");
  const [autoScroll, setAutoScroll] = useState(true);
  const lastIdRef = useRef(0);
  const scrollRef = useRef<HTMLDivElement | null>(null);

  useEffect(() => {
    let active = true;
    const poll = async () => {
      try {
        const res = await api.getLogs(lastIdRef.current, "ALL", 500);
        if (!active) return;
        setVerbose(res.verbose);
        setLogFile(res.log_file);
        if (res.entries.length > 0) {
          lastIdRef.current = res.last_id;
          setEntries((prev) => {
            const merged = [...prev, ...res.entries].slice(-1000);
            const errs = merged.filter((e) => e.level === "ERROR" || e.level === "CRITICAL").length;
            onStatsChange?.({ count: merged.length, errors: errs, verbose: res.verbose });
            return merged;
          });
        } else {
          onStatsChange?.({
            count: entries.length,
            errors: entries.filter((e) => e.level === "ERROR" || e.level === "CRITICAL").length,
            verbose: res.verbose,
          });
        }
      } catch {
        // ignore transient poll error
      }
    };

    poll();
    const timer = setInterval(poll, open ? 1200 : 3500);
    return () => {
      active = false;
      clearInterval(timer);
    };
  }, [open]);

  useEffect(() => {
    if (open && autoScroll && scrollRef.current) {
      scrollRef.current.scrollTop = scrollRef.current.scrollHeight;
    }
  }, [entries, open, autoScroll]);

  const toggleVerbose = async () => {
    const next = !verbose;
    try {
      const res = await api.setVerboseLogging(next);
      setVerbose(res.verbose);
    } catch {
      // ignore
    }
  };

  const handleClear = async () => {
    await api.clearLogs();
    lastIdRef.current = 0;
    setEntries([]);
    onStatsChange?.({ count: 0, errors: 0, verbose });
  };

  const filtered = entries.filter((e) => {
    if (level !== "ALL" && e.level !== level) return false;
    if (filter.trim()) {
      const q = filter.toLowerCase();
      if (!e.message.toLowerCase().includes(q) && !e.logger.toLowerCase().includes(q)) {
        return false;
      }
    }
    return true;
  });

  const handleCopy = () => {
    const text = filtered
      .map((e) => `${e.timestamp} [${e.level}] ${e.logger}: ${e.message}`)
      .join("\n");
    navigator.clipboard?.writeText(text).catch(() => {});
  };

  if (!open) return null;

  const levelColor = (lvl: string) => {
    if (lvl === "ERROR" || lvl === "CRITICAL") return "text-rose-400";
    if (lvl === "WARNING") return "text-amber-300";
    if (lvl === "DEBUG") return "text-slate-500";
    return "text-emerald-300";
  };

  return (
    <div className="flex h-72 shrink-0 flex-col border-t border-slate-700/80 bg-[#090d14] shadow-2xl">
      {/* Toolbar */}
      <div className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-800 bg-slate-950/90 px-4 py-2 text-xs">
        <div className="flex items-center gap-3">
          <div className="flex items-center gap-1.5 font-semibold text-slate-200">
            <Terminal className="h-3.5 w-3.5 text-indigo-400" />
            Live Activity Log
          </div>

          <label className="inline-flex items-center gap-1.5 rounded border border-slate-700 bg-slate-900 px-2 py-0.5 text-[11px] text-slate-200 cursor-pointer">
            <input type="checkbox" checked={verbose} onChange={toggleVerbose} />
            Verbose (DEBUG)
          </label>

          <div className="inline-flex rounded border border-slate-800 bg-slate-900 p-0.5 text-[10px]">
            {["ALL", "DEBUG", "INFO", "WARNING", "ERROR"].map((lvl) => (
              <button
                key={lvl}
                onClick={() => setLevel(lvl)}
                className={`rounded px-2 py-0.5 cursor-pointer ${
                  level === lvl ? "bg-indigo-600 text-white font-semibold" : "text-slate-400 hover:text-slate-200"
                }`}
              >
                {lvl}
              </button>
            ))}
          </div>

          <div className="relative">
            <Search className="pointer-events-none absolute left-2 top-1.5 h-3 w-3 text-slate-500" />
            <input
              type="text"
              value={filter}
              onChange={(e) => setFilter(e.target.value)}
              placeholder="Filter logs..."
              className="w-40 rounded border border-slate-800 bg-slate-900 pl-6 pr-2 py-0.5 text-[11px] text-slate-200 focus:border-indigo-500 focus:outline-none"
            />
          </div>
        </div>

        <div className="flex items-center gap-2">
          <label className="inline-flex items-center gap-1 text-[11px] text-slate-400 cursor-pointer">
            <input
              type="checkbox"
              checked={autoScroll}
              onChange={(e) => setAutoScroll(e.target.checked)}
            />
            Auto-scroll
          </label>
          <button
            onClick={handleCopy}
            title="Copy visible logs"
            className="rounded p-1 text-slate-400 hover:bg-slate-800 hover:text-white cursor-pointer"
          >
            <Copy className="h-3.5 w-3.5" />
          </button>
          {logFile && (
            <button
              onClick={() => api.openExplorer(logFile)}
              title={`Open log file: ${logFile}`}
              className="rounded p-1 text-slate-400 hover:bg-slate-800 hover:text-white cursor-pointer"
            >
              <FolderOpen className="h-3.5 w-3.5" />
            </button>
          )}
          <button
            onClick={handleClear}
            title="Clear log buffer"
            className="rounded p-1 text-slate-400 hover:bg-slate-800 hover:text-rose-400 cursor-pointer"
          >
            <Trash2 className="h-3.5 w-3.5" />
          </button>
          <button
            onClick={onClose}
            title="Hide log drawer"
            className="rounded p-1 text-slate-400 hover:bg-slate-800 hover:text-white cursor-pointer"
          >
            <ChevronDown className="h-4 w-4" />
          </button>
        </div>
      </div>

      {/* Log Stream */}
      <div
        ref={scrollRef}
        className="flex-1 overflow-y-auto px-4 py-2 font-mono text-[11px] leading-relaxed"
      >
        {filtered.length === 0 ? (
          <div className="py-6 text-center text-slate-600">No log entries matching filter.</div>
        ) : (
          filtered.map((e) => {
            const timeStr = e.timestamp.split("T")[1]?.slice(0, 12) || e.timestamp;
            return (
              <div key={e.id} className="flex gap-2 py-0.5 hover:bg-slate-900/60">
                <span className="shrink-0 text-slate-600">{timeStr}</span>
                <span className={`w-14 shrink-0 font-semibold ${levelColor(e.level)}`}>
                  [{e.level}]
                </span>
                <span className="w-20 shrink-0 truncate text-indigo-400/80">{e.logger}</span>
                <span className="text-slate-300 break-all">{e.message}</span>
              </div>
            );
          })
        )}
      </div>
    </div>
  );
};
