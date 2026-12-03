import React, { useCallback, useEffect, useMemo, useState } from "react";
import {
  Background,
  BackgroundVariant,
  Controls,
  Handle,
  MarkerType,
  MiniMap,
  Position,
  ReactFlow,
  type Connection,
  type Edge,
  type Node,
  type NodeProps,
  useEdgesState,
  useNodesState,
} from "@xyflow/react";
import "@xyflow/react/dist/style.css";
import {
  Boxes,
  CheckCircle2,
  ChevronDown,
  ChevronRight,
  ChevronsDownUp,
  ChevronsUpDown,
  LayoutGrid,
  Link2,
  RefreshCw,
  Search,
  Unlink,
} from "lucide-react";
import { api, formatBytes } from "../api/client";
import { FormatBadge, QuantBadge } from "../components/Shared";
import type {
  GraphAppNodeData,
  GraphEdgeRecord,
  VaultFamilyGroup,
  VaultModelUnit,
} from "../types";

interface MapGraphProps {
  notify: (msg: string, type?: "ok" | "err") => void;
  onNavigate: (tab: string) => void;
}

type ContainerNodeData = {
  level: "family" | "version" | "variant";
  nodeKey: string;
  label: string;
  countLabel: string;
  totalBytes: number;
  expanded: boolean;
  connectedCount: number;
  onToggle: (key: string) => void;
};

type QuantLeafData = {
  model: VaultModelUnit;
  connectedCount: number;
};

type AppFlowData = {
  app: GraphAppNodeData;
  slotCounts: Record<string, number>;
};

const LEVEL_STYLES: Record<
  "family" | "version" | "variant",
  {
    container: string;
    header: string;
    badge: string;
    handle: string;
    tag: string;
  }
> = {
  family: {
    container: "mm-graph-family-container border-indigo-500/40 bg-[#0d1322]/90",
    header: "bg-indigo-950/50 border-b border-indigo-500/20",
    badge: "bg-indigo-500/20 border-indigo-500/40 text-indigo-300",
    handle: "!bg-indigo-400 hover:!bg-amber-400",
    tag: "FAMILY",
  },
  version: {
    container: "mm-graph-version-container border-violet-500/35 bg-[#111528]/90",
    header: "bg-violet-950/40 border-b border-violet-500/20",
    badge: "bg-violet-500/20 border-violet-500/40 text-violet-300",
    handle: "!bg-violet-400 hover:!bg-amber-400",
    tag: "VERSION",
  },
  variant: {
    container: "mm-graph-variant-container border-sky-500/35 bg-[#0f1829]/95",
    header: "bg-sky-950/40 border-b border-sky-500/20",
    badge: "bg-sky-500/20 border-sky-500/40 text-sky-300",
    handle: "!bg-sky-400 hover:!bg-amber-400",
    tag: "VARIANT",
  },
};

const HierarchyContainerNode: React.FC<NodeProps<Node<ContainerNodeData>>> = ({
  data,
  selected,
}) => {
  const st = LEVEL_STYLES[data.level];
  return (
    <div
      data-graph-level={data.level}
      className={`h-full w-full rounded-xl border shadow-lg transition ${st.container} ${
        selected ? "!border-amber-400" : ""
      }`}
    >
      <div
        className={`relative flex items-center justify-between gap-2 px-3 py-2.5 rounded-t-xl ${
          data.expanded ? st.header : ""
        }`}
      >
        <button
          type="button"
          onClick={(e) => {
            e.stopPropagation();
            data.onToggle(data.nodeKey);
          }}
          className="nodrag flex items-center gap-2 min-w-0 flex-1 text-left cursor-pointer"
        >
          {data.expanded ? (
            <ChevronDown className="h-4 w-4 text-slate-300 shrink-0" />
          ) : (
            <ChevronRight className="h-4 w-4 text-slate-400 shrink-0" />
          )}
          <span
            className={`shrink-0 rounded border px-1.5 py-0.5 text-[9px] font-bold tracking-wider uppercase ${st.badge}`}
          >
            {st.tag}
          </span>
          <span className="truncate text-xs font-bold text-white" title={data.label}>
            {data.label}
          </span>
          <span className="shrink-0 rounded-full bg-slate-800/90 px-2 py-0.5 text-[10px] font-mono text-slate-300">
            {data.countLabel}
          </span>
        </button>

        <div className="flex items-center gap-2 shrink-0 pr-2">
          {data.connectedCount > 0 && (
            <span className="rounded-full bg-emerald-500/15 border border-emerald-500/35 px-1.5 py-0.5 text-[9px] font-mono font-semibold text-emerald-300">
              → {data.connectedCount}
            </span>
          )}
          <span className="text-[10px] font-mono text-slate-400">
            {formatBytes(data.totalBytes)}
          </span>
        </div>

        {/* Wire from ANY container level (Family, Version, OR Variant) to an App slot! */}
        <Handle
          type="source"
          position={Position.Right}
          id="out"
          style={{ top: 22 }}
          className={`!h-3.5 !w-3.5 !border-2 !border-slate-950 transition ${st.handle}`}
          title={`Drag from ${data.level.toUpperCase()} '${data.label}' to wire all models inside it (0 B copied)`}
        />
      </div>
    </div>
  );
};

const QuantLeafNode: React.FC<NodeProps<Node<QuantLeafData>>> = ({ data, selected }) => {
  const { model, connectedCount } = data;
  return (
    <div
      data-graph-level="quant"
      className={`mm-graph-quant-node relative flex h-full w-full items-center justify-between gap-2 rounded-lg border bg-slate-950/95 px-3 py-2 shadow transition ${
        selected
          ? "border-amber-400"
          : connectedCount > 0
          ? "border-emerald-500/50"
          : "border-slate-700/90 hover:border-fuchsia-500/50"
      }`}
    >
      <div className="flex items-center gap-1.5 min-w-0">
        <QuantBadge quant={model.quant || "RAW"} />
        <FormatBadge format={model.model_format} shardCount={model.shard_count} />
        <span className="truncate text-[11px] font-mono text-slate-300" title={model.name}>
          {model.name}
        </span>
      </div>

      <div className="flex items-center gap-1.5 shrink-0 pr-1.5">
        {connectedCount > 0 && (
          <span className="rounded-full bg-emerald-500/15 border border-emerald-500/35 px-1.5 py-0.5 text-[9px] font-mono text-emerald-300">
            → {connectedCount}
          </span>
        )}
        <span className="text-[10px] font-mono text-slate-400">
          {formatBytes(model.size_bytes)}
        </span>
      </div>

      <Handle
        type="source"
        position={Position.Right}
        id="out"
        className="!h-3 !w-3 !border-2 !border-slate-950 !bg-fuchsia-400 hover:!bg-amber-400 transition"
        title={`Drag to wire individual model '${model.name}' (e.g. to ComfyUI diffusion_models)`}
      />
    </div>
  );
};

const AppFlowNode: React.FC<NodeProps<Node<AppFlowData>>> = ({ data, selected }) => {
  const { app, slotCounts } = data;
  return (
    <div
      className={`mm-graph-app-node w-[320px] rounded-xl border bg-[#0e1422]/95 shadow-xl transition ${
        selected ? "border-sky-400" : "border-slate-700/90"
      }`}
    >
      <div className="flex items-center justify-between gap-2 border-b border-slate-800 px-3.5 py-2.5">
        <div className="flex items-center gap-2 min-w-0">
          <Boxes className="h-4 w-4 text-sky-400 shrink-0" />
          <span className="text-sm font-bold text-white truncate">{app.name}</span>
        </div>
        <span className="rounded bg-sky-500/15 border border-sky-500/30 px-1.5 py-0.5 text-[9px] font-semibold uppercase text-sky-300 shrink-0">
          {app.adapter}
        </span>
      </div>

      <div className="px-3.5 py-1.5 text-[10px] font-mono text-slate-500 truncate border-b border-slate-800/60">
        {app.root_path || "(Vault HF_HOME)"}
      </div>

      <div className="divide-y divide-slate-800/60 py-1">
        {app.slots.map((slot) => {
          const cnt = slotCounts[slot.id] || 0;
          return (
            <div
              key={slot.id}
              className="relative flex items-center justify-between px-4 py-2 text-xs hover:bg-slate-800/40"
            >
              <Handle
                type="target"
                position={Position.Left}
                id={slot.id}
                className="!h-3.5 !w-3.5 !border-2 !border-slate-950 !bg-emerald-400 hover:!bg-amber-400 transition"
                style={{ left: -7 }}
                title={`Drop any Family, Version, Variant, or Quant wire here -> ${slot.subpath || app.root_path}`}
              />
              <div className="min-w-0 pl-1">
                <div className="font-mono font-semibold text-slate-200 truncate">{slot.label}</div>
                {slot.subpath && (
                  <div className="text-[10px] font-mono text-slate-500 truncate">
                    {slot.subpath}
                  </div>
                )}
              </div>
              {cnt > 0 && (
                <span className="rounded-full bg-emerald-500/15 border border-emerald-500/30 px-2 py-0.5 text-[10px] font-mono text-emerald-300">
                  {cnt}
                </span>
              )}
            </div>
          );
        })}
      </div>
    </div>
  );
};

const nodeTypes = {
  containerNode: HierarchyContainerNode,
  quantNode: QuantLeafNode,
  appNode: AppFlowNode,
};

// Nested box layout geometry constants
const FAM_WIDTH = 470;
const VER_WIDTH = 442;
const VAR_WIDTH = 414;
const QUANT_WIDTH = 386;

const HEADER_H = 44;
const PAD_X = 14;
const PAD_BOTTOM = 12;
const GAP_Y = 10;
const QUANT_H = 46;

export const MapGraph: React.FC<MapGraphProps> = ({ notify, onNavigate }) => {
  const [families, setFamilies] = useState<VaultFamilyGroup[]>([]);
  const [apps, setApps] = useState<GraphAppNodeData[]>([]);
  const [edgeRecords, setEdgeRecords] = useState<GraphEdgeRecord[]>([]);
  const [loading, setLoading] = useState(true);

  const [search, setSearch] = useState("");
  const [familyFilter, setFamilyFilter] = useState("all");
  const [mappedOnly, setMappedOnly] = useState(false);
  const [autoSync, setAutoSync] = useState(true);
  const [openNodes, setOpenNodes] = useState<Record<string, boolean>>({});
  const [selectedEdge, setSelectedEdge] = useState<GraphEdgeRecord | null>(null);
  const [busy, setBusy] = useState(false);

  const [nodes, setNodes, onNodesChange] = useNodesState<Node>([]);
  const [edges, setEdges, onEdgesChange] = useEdgesState<Edge>([]);

  const loadGraph = useCallback(async () => {
    setLoading(true);
    try {
      const res = await api.getGraphState();
      setFamilies(res.families || []);
      setApps(res.apps || []);
      setEdgeRecords(res.edges || []);
    } catch (e) {
      notify(String(e), "err");
    } finally {
      setLoading(false);
    }
  }, [notify]);

  useEffect(() => {
    loadGraph();
  }, [loadGraph]);

  const toggleContainer = useCallback((key: string) => {
    setOpenNodes((prev) => ({ ...prev, [key]: !prev[key] }));
  }, []);

  const filteredFamilies = useMemo(() => {
    const q = search.trim().toLowerCase();
    const mappedFamilies = new Set(edgeRecords.map((e) => e.family));
    return families.filter((fam) => {
      if (familyFilter !== "all" && fam.family !== familyFilter) return false;
      if (mappedOnly && !mappedFamilies.has(fam.family)) return false;
      if (q) {
        const hay = `${fam.family} ${fam.variants.map((v) => `${v.model_version} ${v.variant_group} ${v.name} ${v.quant}`).join(" ")}`.toLowerCase();
        if (!hay.includes(q)) return false;
      }
      return true;
    });
  }, [families, edgeRecords, search, familyFilter, mappedOnly]);

  const handleExpandAll = () => {
    const next: Record<string, boolean> = {};
    filteredFamilies.forEach((fam) => {
      const fKey = `family::${fam.family}`;
      next[fKey] = true;
      (fam.versions || []).forEach((ver) => {
        const vKey = `version::${fam.family}::${ver.model_version}`;
        next[vKey] = true;
        (ver.variant_groups || []).forEach((vb) => {
          const vbKey = `variant::${fam.family}::${ver.model_version}::${vb.variant_group}`;
          next[vbKey] = true;
        });
      });
    });
    setOpenNodes(next);
  };

  const handleCollapseAll = () => {
    setOpenNodes({});
  };

  // Build nested React Flow sub-flow containers (Family -> Version -> Variant -> Quant) + App nodes + Edges
  const buildLayout = useCallback(() => {
    const flowNodes: Node[] = [];
    const visibleNodeIds = new Set<string>();

    const connCountByNode: Record<string, number> = {};
    const appSlotCounts: Record<string, Record<string, number>> = {};

    edgeRecords.forEach((er) => {
      connCountByNode[er.source_node_id] = (connCountByNode[er.source_node_id] || 0) + 1;
      const fKey = `family::${er.family}`;
      const vKey = `version::${er.family}::${er.model_version}`;
      const vbKey = `variant::${er.family}::${er.model_version}::${er.variant_group}`;
      if (er.source_node_id !== fKey) connCountByNode[fKey] = (connCountByNode[fKey] || 0) + 1;
      if (er.source_node_id !== vKey && er.source_scope_level !== "family") {
        connCountByNode[vKey] = (connCountByNode[vKey] || 0) + 1;
      }
      if (er.source_node_id !== vbKey && er.source_scope_level === "quant") {
        connCountByNode[vbKey] = (connCountByNode[vbKey] || 0) + 1;
      }

      appSlotCounts[er.target_app_id] = appSlotCounts[er.target_app_id] || {};
      appSlotCounts[er.target_app_id][er.target_slot_id] =
        (appSlotCounts[er.target_app_id][er.target_slot_id] || 0) + (er.model_count || 1);
    });

    // Left column: Nested Family -> Version -> Variant -> Quant containers
    let famY = 24;
    filteredFamilies.forEach((fam) => {
      const fKey = `family::${fam.family}`;
      const famOpen = Boolean(openNodes[fKey]);
      const childNodes: Node[] = [];
      let famHeight = HEADER_H;

      if (famOpen && fam.versions && fam.versions.length > 0) {
        let verY = HEADER_H + 8;
        fam.versions.forEach((ver) => {
          const vKey = `version::${fam.family}::${ver.model_version}`;
          const verOpen = Boolean(openNodes[vKey]);
          const verChildren: Node[] = [];
          let verHeight = HEADER_H;

          if (verOpen && ver.variant_groups && ver.variant_groups.length > 0) {
            let varY = HEADER_H + 8;
            ver.variant_groups.forEach((vb) => {
              const vbKey = `variant::${fam.family}::${ver.model_version}::${vb.variant_group}`;
              const vbOpen = Boolean(openNodes[vbKey]);
              const quantChildren: Node[] = [];
              let vbHeight = HEADER_H;

              if (vbOpen && vb.items && vb.items.length > 0) {
                let qY = HEADER_H + 8;
                vb.items.forEach((u) => {
                  const qKey = `quant::${u.id}`;
                  visibleNodeIds.add(qKey);
                  quantChildren.push({
                    id: qKey,
                    type: "quantNode",
                    parentId: vbKey,
                    extent: "parent",
                    position: { x: PAD_X, y: qY },
                    style: { width: QUANT_WIDTH, height: QUANT_H },
                    data: {
                      model: u,
                      connectedCount: connCountByNode[qKey] || 0,
                    },
                  });
                  qY += QUANT_H + 6;
                });
                vbHeight = qY + PAD_BOTTOM - 6;
              }

              visibleNodeIds.add(vbKey);
              verChildren.push({
                id: vbKey,
                type: "containerNode",
                parentId: vKey,
                extent: "parent",
                position: { x: PAD_X, y: varY },
                style: { width: VAR_WIDTH, height: vbHeight },
                data: {
                  level: "variant",
                  nodeKey: vbKey,
                  label: vb.variant_group,
                  countLabel: `${vb.items.length} quant${vb.items.length === 1 ? "" : "s"}`,
                  totalBytes: vb.total_size_bytes,
                  expanded: vbOpen,
                  connectedCount: connCountByNode[vbKey] || 0,
                  onToggle: toggleContainer,
                },
              });
              verChildren.push(...quantChildren);
              varY += vbHeight + GAP_Y;
            });
            verHeight = varY + PAD_BOTTOM - GAP_Y;
          }

          visibleNodeIds.add(vKey);
          childNodes.push({
            id: vKey,
            type: "containerNode",
            parentId: fKey,
            extent: "parent",
            position: { x: PAD_X, y: verY },
            style: { width: VER_WIDTH, height: verHeight },
            data: {
              level: "version",
              nodeKey: vKey,
              label: ver.model_version,
              countLabel: `${ver.variant_groups.length} var`,
              totalBytes: ver.total_size_bytes,
              expanded: verOpen,
              connectedCount: connCountByNode[vKey] || 0,
              onToggle: toggleContainer,
            },
          });
          childNodes.push(...verChildren);
          verY += verHeight + GAP_Y;
        });
        famHeight = verY + PAD_BOTTOM - GAP_Y;
      }

      visibleNodeIds.add(fKey);
      flowNodes.push({
        id: fKey,
        type: "containerNode",
        position: { x: 32, y: famY },
        style: { width: FAM_WIDTH, height: famHeight },
        data: {
          level: "family",
          nodeKey: fKey,
          label: fam.family,
          countLabel: `${fam.variant_count} model${fam.variant_count === 1 ? "" : "s"}`,
          totalBytes: fam.total_size_bytes,
          expanded: famOpen,
          connectedCount: connCountByNode[fKey] || 0,
          onToggle: toggleContainer,
        },
      });
      flowNodes.push(...childNodes);
      famY += famHeight + 14;
    });

    // Right column: App Nodes (MANY)
    let appY = 24;
    apps.forEach((a) => {
      const aKey = `app::${a.id}`;
      visibleNodeIds.add(aKey);
      flowNodes.push({
        id: aKey,
        type: "appNode",
        position: { x: 680, y: appY },
        data: {
          app: a,
          slotCounts: appSlotCounts[a.id] || {},
        },
      });
      appY += 92 + a.slots.length * 46 + 24;
    });

    // Build Edges — roll up to nearest visible ancestor container if source leaf is collapsed!
    const resolveVisibleSource = (er: GraphEdgeRecord): { nodeId: string; rolledUp: boolean } | null => {
      if (visibleNodeIds.has(er.source_node_id)) {
        return { nodeId: er.source_node_id, rolledUp: false };
      }
      const vbKey = `variant::${er.family}::${er.model_version}::${er.variant_group}`;
      if (visibleNodeIds.has(vbKey)) return { nodeId: vbKey, rolledUp: true };
      const vKey = `version::${er.family}::${er.model_version}`;
      if (visibleNodeIds.has(vKey)) return { nodeId: vKey, rolledUp: true };
      const fKey = `family::${er.family}`;
      if (visibleNodeIds.has(fKey)) return { nodeId: fKey, rolledUp: true };
      return null;
    };

    const flowEdges: Edge[] = [];
    edgeRecords.forEach((er) => {
      const resolved = resolveVisibleSource(er);
      if (!resolved) return;
      const stroke = !er.is_synced
        ? "#f59e0b"
        : er.source_scope_level === "family"
        ? "#818cf8"
        : er.source_scope_level === "version"
        ? "#a78bfa"
        : er.source_scope_level === "variant"
        ? "#38bdf8"
        : er.link_kind === "hardlink"
        ? "#34d399"
        : er.link_kind === "junction"
        ? "#c084fc"
        : "#38bdf8";

      const countTag = er.model_count > 1 ? ` · ${er.model_count} models` : "";
      const label = er.is_synced
        ? `${er.source_scope_level}: ${er.link_kind}${countTag} · 0B`
        : `${er.source_scope_level}: pending`;

      flowEdges.push({
        id: er.id,
        source: resolved.nodeId,
        sourceHandle: "out",
        target: `app::${er.target_app_id}`,
        targetHandle: er.target_slot_id,
        animated: !er.is_synced,
        label,
        labelStyle: { fill: stroke, fontSize: 10, fontFamily: "monospace", fontWeight: 600 },
        labelBgStyle: { fill: "#0b0f17", fillOpacity: 0.92 },
        style: {
          stroke,
          strokeWidth: selectedEdge?.id === er.id ? 3.5 : resolved.rolledUp ? 1.8 : 2.4,
          strokeDasharray: !er.is_synced || resolved.rolledUp ? "5 4" : undefined,
        },
        markerEnd: {
          type: MarkerType.ArrowClosed,
          color: stroke,
        },
        data: { record: er },
      });
    });

    setNodes(flowNodes);
    setEdges(flowEdges);
  }, [filteredFamilies, apps, edgeRecords, openNodes, selectedEdge, toggleContainer, setNodes, setEdges]);

  useEffect(() => {
    buildLayout();
  }, [buildLayout]);

  const handleConnect = useCallback(
    async (conn: Connection) => {
      if (!conn.source || !conn.target) return;
      const srcId = conn.source;
      const appId = conn.target.replace(/^app::/, "");
      const slotId = conn.targetHandle || "root";

      let scopeLevel: "family" | "version" | "variant" | "quant" = "quant";
      if (srcId.startsWith("family::")) scopeLevel = "family";
      else if (srcId.startsWith("version::")) scopeLevel = "version";
      else if (srcId.startsWith("variant::")) scopeLevel = "variant";

      setBusy(true);
      try {
        const res = await api.connectGraphEdge({
          model_id: srcId,
          app_id: appId,
          slot_id: slotId,
          scope_level: scopeLevel,
          auto_sync: autoSync,
        });
        notify(
          res.synced
            ? `Linked [${scopeLevel}] (${res.model_count} model${res.model_count === 1 ? "" : "s"}, 0 B copied) -> ${res.target_path}`
            : `Mapped [${scopeLevel}] (${res.model_count} model(s)) -> ${res.target_path}`
        );
        await loadGraph();
      } catch (e) {
        notify(String(e), "err");
      } finally {
        setBusy(false);
      }
    },
    [autoSync, loadGraph, notify]
  );

  const handleDisconnectSelected = async () => {
    if (!selectedEdge) return;
    const ids =
      selectedEdge.mapping_ids && selectedEdge.mapping_ids.length > 0
        ? selectedEdge.mapping_ids
        : selectedEdge.mapping_id
        ? [selectedEdge.mapping_id]
        : [];
    if (ids.length === 0) {
      notify("This link comes from a folder/glob Rule — edit or remove it in Rules & Links.", "err");
      return;
    }
    setBusy(true);
    try {
      const res = await api.disconnectGraphEdge({ mapping_ids: ids, prune_link: true });
      notify(
        `Disconnected ${res.deleted_count} mapping(s) & unlinked ${res.removed_count} link(s) (vault masters untouched).`
      );
      setSelectedEdge(null);
      await loadGraph();
    } catch (e) {
      notify(String(e), "err");
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="mm-map-graph flex flex-1 min-h-0 w-full flex-col gap-3">
      {/* Header & Controls */}
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-2xl font-bold text-white">Node Map (Family › Version › Variant › Quant)</h1>
          <p className="text-xs text-slate-400">
            Wire at <strong>any level</strong>: drag from a Family container for bulk mapping, or expand down to a specific Quant / Safetensors node for individualized links (e.g. ComfyUI).
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-2 text-xs">
          <div className="relative">
            <Search className="pointer-events-none absolute left-2.5 top-2 h-3.5 w-3.5 text-slate-500" />
            <input
              type="text"
              value={search}
              onChange={(e) => setSearch(e.target.value)}
              placeholder="Filter families/models..."
              className="w-44 rounded-lg border border-slate-700 bg-slate-900 pl-8 pr-2.5 py-1.5 text-xs text-slate-100 focus:border-indigo-500 focus:outline-none"
            />
          </div>

          <select
            value={familyFilter}
            onChange={(e) => setFamilyFilter(e.target.value)}
            className="rounded-lg border border-slate-700 bg-slate-900 px-2.5 py-1.5 text-xs text-slate-200"
          >
            <option value="all">All Families ({families.length})</option>
            {families.map((f) => (
              <option key={f.family} value={f.family}>
                {f.family} ({f.variant_count})
              </option>
            ))}
          </select>

          <div className="inline-flex rounded-lg border border-slate-700 bg-slate-900 p-0.5 text-[11px]">
            <button
              onClick={handleExpandAll}
              className="inline-flex items-center gap-1 rounded px-2 py-1 text-slate-300 hover:bg-slate-800 hover:text-white cursor-pointer"
              title="Expand all nested Family -> Version -> Variant -> Quant containers"
            >
              <ChevronsUpDown className="h-3.5 w-3.5" />
              Expand
            </button>
            <button
              onClick={handleCollapseAll}
              className="inline-flex items-center gap-1 rounded px-2 py-1 text-slate-300 hover:bg-slate-800 hover:text-white cursor-pointer"
              title="Collapse all to Family level"
            >
              <ChevronsDownUp className="h-3.5 w-3.5" />
              Collapse
            </button>
          </div>

          <label className="inline-flex items-center gap-1.5 rounded-lg border border-slate-700 bg-slate-900 px-2.5 py-1.5 text-xs text-slate-300 cursor-pointer">
            <input
              type="checkbox"
              checked={mappedOnly}
              onChange={(e) => setMappedOnly(e.target.checked)}
            />
            Mapped
          </label>

          <label className="inline-flex items-center gap-1.5 rounded-lg border border-emerald-500/30 bg-emerald-500/10 px-2.5 py-1.5 text-xs text-emerald-200 cursor-pointer">
            <input
              type="checkbox"
              checked={autoSync}
              onChange={(e) => setAutoSync(e.target.checked)}
            />
            Auto-Link
          </label>

          <button
            onClick={buildLayout}
            className="inline-flex items-center gap-1 rounded-lg border border-slate-700 bg-slate-800 px-2.5 py-1.5 text-xs text-slate-200 hover:bg-slate-700 cursor-pointer"
          >
            <LayoutGrid className="h-3.5 w-3.5" />
            Layout
          </button>

          <button
            onClick={loadGraph}
            disabled={loading || busy}
            className="inline-flex items-center gap-1 rounded-lg border border-slate-700 bg-slate-800 px-2.5 py-1.5 text-xs text-slate-200 hover:bg-slate-700 cursor-pointer"
          >
            <RefreshCw className={`h-3.5 w-3.5 ${loading ? "animate-spin" : ""}`} />
            Refresh
          </button>
        </div>
      </div>

      {/* Selected Edge Inspector */}
      {selectedEdge && (
        <div className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-indigo-500/35 bg-slate-900/90 px-4 py-2.5 text-xs">
          <div className="flex flex-wrap items-center gap-2 min-w-0 font-mono">
            <Link2 className="h-4 w-4 text-emerald-400 shrink-0" />
            <span className="rounded bg-indigo-500/20 border border-indigo-500/35 px-2 py-0.5 text-[10px] font-bold uppercase text-indigo-300">
              {selectedEdge.source_scope_level}
            </span>
            <span className="rounded bg-emerald-500/15 border border-emerald-500/30 px-2 py-0.5 text-[10px] font-bold uppercase text-emerald-300">
              {selectedEdge.link_kind} · {selectedEdge.model_count} model
              {selectedEdge.model_count === 1 ? "" : "s"}
              {selectedEdge.is_synced ? " · 0 B copied" : " · pending"}
            </span>
            <span className="text-slate-300 truncate">{selectedEdge.target_path}</span>
          </div>
          <div className="flex items-center gap-2 shrink-0">
            {selectedEdge.mapping_ids.length > 0 || selectedEdge.mapping_id ? (
              <button
                onClick={handleDisconnectSelected}
                disabled={busy}
                className="inline-flex items-center gap-1 rounded-lg border border-rose-500/40 bg-rose-500/15 px-3 py-1 text-xs font-semibold text-rose-300 hover:bg-rose-500/25 cursor-pointer"
              >
                <Unlink className="h-3.5 w-3.5" />
                Disconnect &amp; Unlink
              </button>
            ) : (
              <span className="text-[11px] text-slate-400">Managed by folder/glob rule</span>
            )}
          </div>
        </div>
      )}

      {/* xyflow Canvas */}
      <div className="relative flex-1 overflow-hidden rounded-xl border border-slate-800 bg-[#080c14]">
        {apps.length === 0 ? (
          <div className="flex h-full flex-col items-center justify-center gap-3 text-sm text-slate-400">
            <p>Add at least one application (e.g. ComfyUI, LM Studio, Ollama) to start wiring models.</p>
            <button
              onClick={() => onNavigate("apps")}
              className="rounded-lg bg-indigo-600 px-4 py-2 text-xs font-semibold text-white hover:bg-indigo-500 cursor-pointer"
            >
              Go to Applications →
            </button>
          </div>
        ) : (
          <ReactFlow
            nodes={nodes}
            edges={edges}
            nodeTypes={nodeTypes}
            onNodesChange={onNodesChange}
            onEdgesChange={onEdgesChange}
            onConnect={handleConnect}
            onEdgeClick={(_, edge) => {
              const rec = (edge.data as { record?: GraphEdgeRecord } | undefined)?.record || null;
              setSelectedEdge(rec);
            }}
            onPaneClick={() => setSelectedEdge(null)}
            fitView
            className="dark"
            proOptions={{ hideAttribution: true }}
          >
            <Background variant={BackgroundVariant.Dots} gap={20} size={1} color="#1e293b" />
            <Controls className="!bg-slate-900 !border-slate-700" />
            <MiniMap
              nodeColor={(n) =>
                n.type === "appNode"
                  ? "#38bdf8"
                  : n.type === "quantNode"
                  ? "#e879f9"
                  : "#6366f1"
              }
              maskColor="rgba(8, 12, 20, 0.75)"
              className="!bg-slate-950 !border-slate-800"
            />
          </ReactFlow>
        )}

        {/* Legend overlay */}
        <div className="pointer-events-none absolute bottom-3 left-14 flex flex-wrap items-center gap-3 rounded-lg border border-slate-800 bg-slate-950/90 px-3 py-1.5 text-[10px] text-slate-400">
          <span className="text-indigo-300">● Family</span>
          <span className="text-violet-300">● Version</span>
          <span className="text-sky-300">● Variant</span>
          <span className="text-fuchsia-300">● Quant</span>
          <span className="text-slate-600">|</span>
          <span className="inline-flex items-center gap-1 text-emerald-300">
            <CheckCircle2 className="h-3 w-3" />
            HardLink (0 B copied)
          </span>
        </div>
      </div>
    </div>
  );
};
