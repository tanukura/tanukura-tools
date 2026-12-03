import React, { useEffect, useMemo, useState } from "react";
import {
  ChevronDown,
  ChevronRight,
  ChevronsDownUp,
  ChevronsUpDown,
  Columns3,
  Filter,
  Fingerprint,
  FolderOpen,
  FolderTree,
  Globe,
  Link2,
  Lock,
  RefreshCw,
  Scale,
  Search,
  ShieldAlert,
  ShieldCheck,
  ShieldOff,
  Sparkles,
  Unlock,
  X,
} from "lucide-react";
import { api, formatBytes } from "../api/client";
import { BulkVerifyModal } from "../components/BulkVerifyModal";
import {
  BIT_TIER_COLORS,
  FORMAT_DOT_STYLE,
  FormatBadge,
  getQuantBitTier,
  LibraryBadge,
  MiscTagBadge,
  ModalOverlay,
  ModelTreeBadge,
  PathInput,
  QuantBadge,
  QuantDot,
  TaskBadge,
} from "../components/Shared";
import { XetPointerModal } from "../components/XetPointerModal";
import type {
  AppProfile,
  LinkStrategy,
  TaxonomyCatalog,
  VaultFacets,
  VaultModelUnit,
  VaultOrganizeMove,
} from "../types";

interface VaultProps {
  notify: (msg: string, type?: "ok" | "err") => void;
}

type FilterTab = "tasks" | "libraries" | "tree" | "languages" | "licenses";
type GroupByMode = "family" | "model" | "quant" | "task" | "library" | "tree";
type QuantColMode = "present" | "all" | "custom";

const DEFAULT_QUANT_ORDER: string[] = [
  "FP32",
  "BF16",
  "FP16",
  "FP8",
  "Q8_0",
  "INT8",
  "Q6_K",
  "Q5_K_M",
  "Q5_K_S",
  "Q5_0",
  "NVFP4",
  "MXFP4",
  "Q4_K_M",
  "Q4_K_S",
  "IQ4_NL",
  "IQ4_XS",
  "AWQ",
  "GPTQ",
  "NF4",
  "Q4_0",
  "INT4",
  "Q3_K_L",
  "Q3_K_M",
  "Q3_K_S",
  "IQ3_M",
  "IQ3_S",
  "IQ3_XS",
  "IQ3_XXS",
  "Q2_K",
  "IQ2_M",
  "IQ2_S",
  "IQ2_XS",
  "IQ2_XXS",
  "BitNet b1.58",
  "IQ1_M",
  "IQ1_S",
];

const SHA_COL = "SHA-256";
const FORMAT_COLS = ["Safetensors", "GGUF", "MLX", "EXL2"] as const;
const FORMAT_COL_UPPER_SET = new Set<string>(FORMAT_COLS.map((c) => c.toUpperCase()));
const SPECIAL_COL_UPPER_SET = new Set<string>([SHA_COL.toUpperCase(), ...FORMAT_COL_UPPER_SET]);
const LAST_FORMAT_COL = FORMAT_COLS[FORMAT_COLS.length - 1];
const STANDARD_VAULT_WIDTH_PX = 1152; // Tailwind max-w-6xl (72rem)
const MATRIX_COL_WIDTH_PX = 28; // Tailwind w-7

function naturalCmp(a: string, b: string): number {
  return a.localeCompare(b, undefined, { numeric: true, sensitivity: "base" });
}

interface VariantBucketNode {
  key: string;
  variantGroup: string;
  totalBytes: number;
  quantsSet: Set<string>;
  quantCounts: Record<string, number>;
  items: VaultModelUnit[];
}

interface VersionGroupNode {
  key: string;
  modelVersion: string;
  totalBytes: number;
  itemCount: number;
  quantsSet: Set<string>;
  quantCounts: Record<string, number>;
  variantBuckets: VariantBucketNode[];
}

interface FamilyGroupNode {
  key: string;
  family: string;
  totalBytes: number;
  itemCount: number;
  quantsSet: Set<string>;
  quantCounts: Record<string, number>;
  libraries: string[];
  versions: VersionGroupNode[];
}

interface FlatBucketGroupNode {
  key: string;
  label: string;
  totalBytes: number;
  itemCount: number;
  quantsSet: Set<string>;
  quantCounts: Record<string, number>;
  items: VaultModelUnit[];
}

export const Vault: React.FC<VaultProps> = ({ notify }) => {
  const [units, setUnits] = useState<VaultModelUnit[]>([]);
  const [categories, setCategories] = useState<Record<string, string>>({});
  const [facets, setFacets] = useState<VaultFacets | null>(null);
  const [quantOrder, setQuantOrder] = useState<string[]>(DEFAULT_QUANT_ORDER);
  const [taxonomy, setTaxonomy] = useState<TaxonomyCatalog | null>(null);
  const [unorganizedCount, setUnorganizedCount] = useState(0);
  const [apps, setApps] = useState<AppProfile[]>([]);

  // Grouping & Quant Columns configuration
  const [groupBy, setGroupBy] = useState<GroupByMode>("family");
  const [quantColMode, setQuantColMode] = useState<QuantColMode>("present");
  const [customQuantCols, setCustomQuantCols] = useState<string[]>([
    "BF16",
    "FP16",
    "FP8",
    "Q8_0",
    "NVFP4",
    "MXFP4",
    "Q4_K_M",
    "AWQ",
  ]);
  const [showQuantPicker, setShowQuantPicker] = useState(false);
  const [highlightedQuant, setHighlightedQuant] = useState<string | null>(null);

  // Expand / Collapse state (key -> boolean open; default: families closed or open?)
  // Track explicitly opened keys in a Set so Expand All / Collapse All is instant & crisp
  const [openKeys, setOpenKeys] = useState<Record<string, boolean>>({});
  const [expandedShards, setExpandedShards] = useState<Record<string, boolean>>({});

  // Filters (HF Hub-style)
  const [search, setSearch] = useState("");
  const [showFilters, setShowFilters] = useState(false);
  const [filterTab, setFilterTab] = useState<FilterTab>("tasks");
  const [showAllTaxonomy, setShowAllTaxonomy] = useState(false);

  const [taskFilter, setTaskFilter] = useState<string>("");
  const [libFilter, setLibFilter] = useState<string>("");
  const [treeFilter, setTreeFilter] = useState<string>("");
  const [miscFilter, setMiscFilter] = useState<string>("");
  const [appCompatFilter, setAppCompatFilter] = useState<string>("");
  const [langFilter, setLangFilter] = useState<string>("");
  const [licFilter, setLicFilter] = useState<string>("");
  const [quantFilter, setQuantFilter] = useState<string>("all");
  const [catFilter, setCatFilter] = useState<string>("all");

  const [loading, setLoading] = useState(true);

  // Organize preview modal
  const [orgMoves, setOrgMoves] = useState<VaultOrganizeMove[] | null>(null);
  const [orgBusy, setOrgBusy] = useState(false);

  // Quick "Pin Link" modal
  const [mapModalUnit, setMapModalUnit] = useState<VaultModelUnit | null>(null);
  const [mapAppId, setMapAppId] = useState<string>("");
  const [mapTarget, setMapTarget] = useState<string>("");
  const [mapStrategy, setMapStrategy] = useState<LinkStrategy>("auto");

  // Xet Pointer / SHA-256 verification modal + Bulk Verify / Quarantine modal
  const [verifyUnit, setVerifyUnit] = useState<VaultModelUnit | null>(null);
  const [bulkModalTab, setBulkModalTab] = useState<"bulk" | "quarantine" | null>(null);
  const [quarantineCount, setQuarantineCount] = useState(0);

  const load = async () => {
    setLoading(true);
    try {
      const [gRes, aRes, tRes, qRes] = await Promise.all([
        api.getVaultGrouped(),
        api.getApps(),
        api.getTaxonomy(),
        api.listQuarantine().catch(() => ({ items: [] })),
      ]);
      setUnits(gRes.units);
      setCategories(gRes.categories);
      setFacets(gRes.facets || null);
      if (gRes.quant_order && gRes.quant_order.length > 0) {
        setQuantOrder(gRes.quant_order);
      }
      setUnorganizedCount(gRes.unorganized_count);
      setApps(aRes.apps);
      setTaxonomy(tRes);
      setQuarantineCount(qRes.items.length);
    } catch (e) {
      notify(String(e), "err");
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    load();
  }, []);

  const quantRankLookup = useMemo(() => {
    const map: Record<string, number> = {};
    quantOrder.forEach((q, i) => {
      map[q.toUpperCase()] = i;
    });
    return map;
  }, [quantOrder]);

  const getRank = (u: VaultModelUnit) => {
    if (typeof u.quant_rank === "number") return u.quant_rank;
    const key = (u.quant_canonical || u.quant || "").toUpperCase();
    return quantRankLookup[key] ?? 999;
  };

  const activeFilterCount = [
    taskFilter,
    libFilter,
    treeFilter,
    miscFilter,
    appCompatFilter,
    langFilter,
    licFilter,
    quantFilter !== "all" ? quantFilter : "",
    catFilter !== "all" ? catFilter : "",
  ].filter(Boolean).length;

  const clearAllFilters = () => {
    setTaskFilter("");
    setLibFilter("");
    setTreeFilter("");
    setMiscFilter("");
    setAppCompatFilter("");
    setLangFilter("");
    setLicFilter("");
    setQuantFilter("all");
    setCatFilter("all");
    setSearch("");
  };

  // Facet counts across all vault units
  const counts = useMemo(() => {
    const task: Record<string, number> = {};
    const lib: Record<string, number> = {};
    const tree: Record<string, number> = {};
    const misc: Record<string, number> = {};
    const app: Record<string, number> = {};
    const lang: Record<string, number> = {};
    const lic: Record<string, number> = {};
    units.forEach((u) => {
      if (u.task) task[u.task] = (task[u.task] || 0) + 1;
      if (u.model_tree) tree[u.model_tree] = (tree[u.model_tree] || 0) + 1;
      if (u.license) lic[u.license] = (lic[u.license] || 0) + 1;
      u.libraries.forEach((l) => (lib[l] = (lib[l] || 0) + 1));
      u.misc_tags.forEach((m) => (misc[m] = (misc[m] || 0) + 1));
      u.compatible_apps.forEach((a) => (app[a] = (app[a] || 0) + 1));
      u.languages.forEach((lg) => (lang[lg] = (lang[lg] || 0) + 1));
    });
    return { task, lib, tree, misc, app, lang, lic };
  }, [units]);

  // Filtered flat units
  const filteredUnits = useMemo(() => {
    const q = search.trim().toLowerCase();
    return units.filter((u) => {
      if (catFilter !== "all" && u.category !== catFilter) return false;
      if (quantFilter !== "all" && u.quant !== quantFilter && u.quant_canonical !== quantFilter) {
        return false;
      }
      if (taskFilter && u.task !== taskFilter) return false;
      if (libFilter && !u.libraries.includes(libFilter)) return false;
      if (treeFilter && u.model_tree !== treeFilter) return false;
      if (miscFilter && !u.misc_tags.includes(miscFilter)) return false;
      if (appCompatFilter && !u.compatible_apps.includes(appCompatFilter)) return false;
      if (langFilter && !u.languages.includes(langFilter)) return false;
      if (licFilter && u.license !== licFilter) return false;
      if (q) {
        const hay = `${u.family} ${u.model_version} ${u.variant_group} ${u.name} ${u.variant} ${u.quant} ${u.task_label} ${u.libraries.join(" ")} ${u.license} ${u.rel_path}`.toLowerCase();
        if (!hay.includes(q)) return false;
      }
      return true;
    });
  }, [
    units,
    search,
    catFilter,
    quantFilter,
    taskFilter,
    libFilter,
    treeFilter,
    miscFilter,
    appCompatFilter,
    langFilter,
    licFilter,
  ]);

  // Visible Quant Matrix Columns (always ordered greatest -> least!)
  // In "present" mode, EVERY quant that exists on ANY family/model in the vault MUST appear as a column.
  const visibleQuantCols = useMemo(() => {
    if (quantColMode === "all") return quantOrder;
    if (quantColMode === "custom") {
      return quantOrder.filter((q) => customQuantCols.includes(q));
    }
    const present = new Map<string, number>();
    units.forEach((u) => {
      const q = (u.quant || u.quant_canonical || "").trim();
      if (!q) return;
      const r = getRank(u);
      const prev = present.get(q);
      if (prev === undefined || r < prev) {
        present.set(q, r);
      }
    });
    return Array.from(present.entries())
      .sort(([qa, ra], [qb, rb]) => (ra !== rb ? ra - rb : naturalCmp(qa, qb)))
      .map(([q]) => q);
  }, [quantColMode, customQuantCols, quantOrder, units]);

  const addUnitQuantKeys = (
    u: VaultModelUnit,
    qSet: Set<string>,
    qCounts: Record<string, number>
  ) => {
    // Track SHA-256 verification counts (green when verified, red when failed/mismatched)
    qCounts["__sha_total"] = (qCounts["__sha_total"] || 0) + 1;
    const vStatus = (u.verification_status || "").toLowerCase();
    if (vStatus === "verified") {
      qCounts["__sha_verified"] = (qCounts["__sha_verified"] || 0) + 1;
      qSet.add(SHA_COL);
    } else if (vStatus === "mismatch" || vStatus === "error" || vStatus === "unmatched" || vStatus === "size_mismatch") {
      qCounts["__sha_failed"] = (qCounts["__sha_failed"] || 0) + 1;
      qSet.add(SHA_COL);
    }

    const libsUpper = new Set(u.libraries.map((l) => l.toUpperCase()));
    const hay = `${u.name} ${u.rel_path} ${u.variant} ${u.variant_group}`.toLowerCase();
    const raw = (u.quant || "").trim();
    const canon = (u.quant_canonical || "").trim();
    const rawUp = raw.toUpperCase();
    const canonUp = canon.toUpperCase();

    const hasSafetensors =
      libsUpper.has("SAFETENSORS") ||
      u.model_format === "safetensors" ||
      u.files.some((f) => f.extension.toLowerCase() === ".safetensors");
    if (hasSafetensors) {
      qSet.add("Safetensors");
      qCounts["Safetensors"] = (qCounts["Safetensors"] || 0) + 1;
    }

    const hasGguf =
      libsUpper.has("GGUF") ||
      u.model_format === "gguf" ||
      u.model_format === "gguf_sharded" ||
      u.files.some((f) => f.extension.toLowerCase() === ".gguf");
    if (hasGguf) {
      qSet.add("GGUF");
      qCounts["GGUF"] = (qCounts["GGUF"] || 0) + 1;
    }

    const hasMlx =
      libsUpper.has("MLX") ||
      u.model_format === "mlx" ||
      /(^|[^a-z0-9])mlx([^a-z0-9]|$)/i.test(hay);
    if (hasMlx) {
      qSet.add("MLX");
      qCounts["MLX"] = (qCounts["MLX"] || 0) + 1;
    }

    const hasExl2 =
      libsUpper.has("EXL2") ||
      u.model_format === "exl2" ||
      rawUp.startsWith("EXL2") ||
      canonUp.startsWith("EXL2") ||
      /(^|[^a-z0-9])exl2([^a-z0-9]|$)/i.test(hay);
    if (hasExl2) {
      qSet.add("EXL2");
      qCounts["EXL2"] = (qCounts["EXL2"] || 0) + 1;
    }

    if (raw && !SPECIAL_COL_UPPER_SET.has(rawUp)) {
      qSet.add(raw);
      qCounts[raw] = (qCounts[raw] || 0) + 1;
    }
    if (canon && canon !== raw && !SPECIAL_COL_UPPER_SET.has(canonUp)) {
      qSet.add(canon);
      qCounts[canon] = (qCounts[canon] || 0) + 1;
    }
  };

  // Helper to build VariantBuckets (alpha) -> Quants (greatest -> least)
  const buildVariantBuckets = (list: VaultModelUnit[], keyPrefix: string): VariantBucketNode[] => {
    const byVg = new Map<string, VaultModelUnit[]>();
    list.forEach((u) => {
      const vg = u.variant_group || u.name;
      const arr = byVg.get(vg) || [];
      arr.push(u);
      byVg.set(vg, arr);
    });
    return Array.from(byVg.entries())
      .sort(([a], [b]) => naturalCmp(a, b))
      .map(([vg, items]) => {
        const sortedItems = [...items].sort((a, b) => {
          const rDiff = getRank(a) - getRank(b);
          if (rDiff !== 0) return rDiff;
          return naturalCmp(a.name, b.name);
        });
        const qSet = new Set<string>();
        const qCounts: Record<string, number> = {};
        sortedItems.forEach((it) => addUnitQuantKeys(it, qSet, qCounts));
        return {
          key: `${keyPrefix}::var::${vg}`,
          variantGroup: vg,
          totalBytes: sortedItems.reduce((s, x) => s + x.size_bytes, 0),
          quantsSet: qSet,
          quantCounts: qCounts,
          items: sortedItems,
        };
      });
  };

  // Mode 1: Family (default) -> Version -> Variant -> Quants
  const familyHierarchy = useMemo<FamilyGroupNode[]>(() => {
    const byFam = new Map<string, VaultModelUnit[]>();
    filteredUnits.forEach((u) => {
      const f = u.family || "Other";
      const arr = byFam.get(f) || [];
      arr.push(u);
      byFam.set(f, arr);
    });
    return Array.from(byFam.entries())
      .sort(([a], [b]) => naturalCmp(a, b))
      .map(([fam, famUnits]) => {
        const byVer = new Map<string, VaultModelUnit[]>();
        famUnits.forEach((u) => {
          const v = u.model_version || fam;
          const arr = byVer.get(v) || [];
          arr.push(u);
          byVer.set(v, arr);
        });
        const versions: VersionGroupNode[] = Array.from(byVer.entries())
          .sort(([a], [b]) => naturalCmp(a, b))
          .map(([ver, verUnits]) => {
            const vKey = `fam::${fam}::ver::${ver}`;
            const buckets = buildVariantBuckets(verUnits, vKey);
            const qSet = new Set<string>();
            const qCounts: Record<string, number> = {};
            verUnits.forEach((it) => addUnitQuantKeys(it, qSet, qCounts));
            return {
              key: vKey,
              modelVersion: ver,
              totalBytes: verUnits.reduce((s, x) => s + x.size_bytes, 0),
              itemCount: verUnits.length,
              quantsSet: qSet,
              quantCounts: qCounts,
              variantBuckets: buckets,
            };
          });

        const qSet = new Set<string>();
        const qCounts: Record<string, number> = {};
        const libSet = new Set<string>();
        famUnits.forEach((it) => {
          addUnitQuantKeys(it, qSet, qCounts);
          it.libraries.forEach((l) => libSet.add(l));
        });

        return {
          key: `fam::${fam}`,
          family: fam,
          totalBytes: famUnits.reduce((s, x) => s + x.size_bytes, 0),
          itemCount: famUnits.length,
          quantsSet: qSet,
          quantCounts: qCounts,
          libraries: Array.from(libSet).sort(),
          versions,
        };
      });
  }, [filteredUnits, quantRankLookup]);

  // Mode 2: Model Version (alpha) -> Variant -> Quants
  const modelVersionGroups = useMemo<VersionGroupNode[]>(() => {
    const byVer = new Map<string, VaultModelUnit[]>();
    filteredUnits.forEach((u) => {
      const v = u.model_version || u.family || "Other";
      const arr = byVer.get(v) || [];
      arr.push(u);
      byVer.set(v, arr);
    });
    return Array.from(byVer.entries())
      .sort(([a], [b]) => naturalCmp(a, b))
      .map(([ver, verUnits]) => {
        const vKey = `mod::${ver}`;
        const buckets = buildVariantBuckets(verUnits, vKey);
        const qSet = new Set<string>();
        const qCounts: Record<string, number> = {};
        verUnits.forEach((it) => addUnitQuantKeys(it, qSet, qCounts));
        return {
          key: vKey,
          modelVersion: ver,
          totalBytes: verUnits.reduce((s, x) => s + x.size_bytes, 0),
          itemCount: verUnits.length,
          quantsSet: qSet,
          quantCounts: qCounts,
          variantBuckets: buckets,
        };
      });
  }, [filteredUnits, quantRankLookup]);

  // Modes 3-6: Quant (greatest->least) | Task (HF) | Library (HF) | Model Tree (HF)
  const flatBucketGroups = useMemo<FlatBucketGroupNode[]>(() => {
    if (groupBy === "family" || groupBy === "model") return [];
    const map = new Map<string, VaultModelUnit[]>();
    filteredUnits.forEach((u) => {
      if (groupBy === "quant") {
        const label = u.quant_canonical || u.quant || "Unspecified";
        const arr = map.get(label) || [];
        arr.push(u);
        map.set(label, arr);
      } else if (groupBy === "task") {
        const label = u.task_label || "Text Generation";
        const arr = map.get(label) || [];
        arr.push(u);
        map.set(label, arr);
      } else if (groupBy === "library") {
        const libs = u.libraries.length > 0 ? u.libraries : ["Other"];
        libs.forEach((lib) => {
          const arr = map.get(lib) || [];
          arr.push(u);
          map.set(lib, arr);
        });
      } else if (groupBy === "tree") {
        const label = u.model_tree || "Base";
        const arr = map.get(label) || [];
        arr.push(u);
        map.set(label, arr);
      }
    });

    const entries = Array.from(map.entries());
    if (groupBy === "quant") {
      entries.sort(([a], [b]) => {
        const ra = quantRankLookup[a.toUpperCase()] ?? 999;
        const rb = quantRankLookup[b.toUpperCase()] ?? 999;
        if (ra !== rb) return ra - rb;
        return naturalCmp(a, b);
      });
    } else {
      entries.sort(([a], [b]) => naturalCmp(a, b));
    }

    return entries.map(([label, items]) => {
      const sortedItems = [...items].sort((a, b) => {
        const c = naturalCmp(a.variant_group || a.name, b.variant_group || b.name);
        if (c !== 0) return c;
        return getRank(a) - getRank(b);
      });
      const qSet = new Set<string>();
      const qCounts: Record<string, number> = {};
      sortedItems.forEach((it) => addUnitQuantKeys(it, qSet, qCounts));
      return {
        key: `${groupBy}::${label}`,
        label,
        totalBytes: sortedItems.reduce((s, x) => s + x.size_bytes, 0),
        itemCount: sortedItems.length,
        quantsSet: qSet,
        quantCounts: qCounts,
        items: sortedItems,
      };
    });
  }, [filteredUnits, groupBy, quantRankLookup]);

  const toggleKey = (key: string) => {
    setOpenKeys((prev) => ({ ...prev, [key]: !prev[key] }));
  };

  const handleExpandAll = () => {
    const next: Record<string, boolean> = {};
    if (groupBy === "family") {
      familyHierarchy.forEach((f) => {
        next[f.key] = true;
        f.versions.forEach((v) => {
          next[v.key] = true;
          v.variantBuckets.forEach((vb) => {
            next[vb.key] = true;
          });
        });
      });
    } else if (groupBy === "model") {
      modelVersionGroups.forEach((v) => {
        next[v.key] = true;
        v.variantBuckets.forEach((vb) => {
          next[vb.key] = true;
        });
      });
    } else {
      flatBucketGroups.forEach((g) => {
        next[g.key] = true;
      });
    }
    setOpenKeys(next);
  };

  const handleCollapseAll = () => {
    setOpenKeys({});
    setExpandedShards({});
  };

  const toggleUnitReadonly = async (u: VaultModelUnit) => {
    const nextRo = !u.all_readonly;
    try {
      for (const f of u.files) {
        await api.setReadOnly(nextRo, f.abs_path);
      }
      notify(`${nextRo ? "Locked Read-Only" : "Unlocked"}: ${u.name}`);
      await load();
    } catch (e) {
      notify(String(e), "err");
    }
  };

  const openMapModal = (u: VaultModelUnit) => {
    setMapModalUnit(u);
    const firstApp = apps[0];
    setMapAppId(firstApp?.id ?? "");
    setMapTarget(firstApp ? `${firstApp.root_path}\\${u.name}` : u.name);
    setMapStrategy(u.is_bundle ? "junction" : "auto");
  };

  const saveQuickMap = async () => {
    if (!mapModalUnit || !mapTarget.trim()) return;
    try {
      await api.createMapping({
        app_id: mapAppId || null,
        source: mapModalUnit.rel_path,
        target: mapTarget.trim(),
        link_mode: mapStrategy,
        enabled: true,
        note: mapModalUnit.is_bundle
          ? "Pinned model bundle folder from Vault"
          : "Pinned model file from Vault",
      });
      notify(`Added link for ${mapModalUnit.name}. Run Sync to apply.`);
      setMapModalUnit(null);
    } catch (err) {
      notify(String(err), "err");
    }
  };

  const submitQuickMap = async (e: React.FormEvent) => {
    e.preventDefault();
    await saveQuickMap();
  };

  const openOrganizePreview = async () => {
    try {
      const res = await api.planVaultOrganize();
      setOrgMoves(res.moves);
    } catch (e) {
      notify(String(e), "err");
    }
  };

  const runOrganize = async () => {
    if (!orgMoves) return;
    setOrgBusy(true);
    try {
      const res = await api.executeVaultOrganize(orgMoves.map((m) => m.unit_id));
      const ok = res.results.filter((r) => r.success).length;
      notify(`Organized ${ok}/${res.results.length} model(s) into structured vault folders.`);
      setOrgMoves(null);
      await load();
    } catch (e) {
      notify(String(e), "err");
    } finally {
      setOrgBusy(false);
    }
  };

  const matrixCols = useMemo(() => {
    const quantOnly = visibleQuantCols.filter((q) => !SPECIAL_COL_UPPER_SET.has(q.toUpperCase()));
    return [SHA_COL, ...FORMAT_COLS, ...quantOnly];
  }, [visibleQuantCols]);

  // Group contiguous quant columns by bit-width tier (e.g. SHA | FORMAT | 32-bit | 16-bit | 8-bit | 4-bit | ...)
  const bitTierSpans = useMemo(() => {
    const spans: Array<{ tier: string; count: number; cols: string[] }> = [];
    matrixCols.forEach((col) => {
      const tier = getQuantBitTier(col);
      const last = spans[spans.length - 1];
      if (last && last.tier === tier) {
        last.count += 1;
        last.cols.push(col);
      } else {
        spans.push({ tier, count: 1, cols: [col] });
      }
    });
    return spans;
  }, [matrixCols]);

  const visibleBitTiers = useMemo(
    () =>
      bitTierSpans
        .map((s) => s.tier)
        .filter((t, i, arr) => Boolean(BIT_TIER_COLORS[t]) && arr.indexOf(t) === i),
    [bitTierSpans]
  );

  const showMatrixDots = groupBy !== "quant" && matrixCols.length > 0;
  const highlightedColIdx =
    showMatrixDots && highlightedQuant ? matrixCols.indexOf(highlightedQuant) : -1;

  // Keep the standard max-w-6xl (1152px) width by default, and dynamically expand
  // to fill the pane (with horizontal scroll if wider than the window) as more quant columns are shown.
  const vaultContainerStyle = useMemo<React.CSSProperties>(() => {
    if (!showMatrixDots) {
      return { maxWidth: `${STANDARD_VAULT_WIDTH_PX}px` };
    }
    const desiredMax = Math.max(
      STANDARD_VAULT_WIDTH_PX,
      556 + matrixCols.length * MATRIX_COL_WIDTH_PX
    );
    const neededMin = 436 + matrixCols.length * MATRIX_COL_WIDTH_PX;
    return neededMin > STANDARD_VAULT_WIDTH_PX
      ? { maxWidth: `${desiredMax}px`, minWidth: `${neededMin}px` }
      : { maxWidth: `${desiredMax}px` };
  }, [showMatrixDots, matrixCols.length]);

  // Aligned Tight Quant Matrix Cells (SHA-256 + Format columns + Quant columns)
  // Continuous glowing gold column outline (including inter-group gaps + bottom cap) is rendered as an aligned overlay.
  const renderQuantMatrixCells = (
    quantsSet: Set<string>,
    quantCounts: Record<string, number>
  ) => {
    if (!showMatrixDots) return null;
    const shaVerified = quantCounts["__sha_verified"] || 0;
    const shaFailed = quantCounts["__sha_failed"] || 0;
    const shaTotal = quantCounts["__sha_total"] || 0;
    return (
      <div className="mm-quant-matrix-row hidden md:flex items-stretch self-stretch shrink-0">
        {matrixCols.map((qCol) => {
          const isHighlighted = highlightedQuant === qCol;
          const isShaCol = qCol === SHA_COL;
          const isDivider = isShaCol || qCol === LAST_FORMAT_COL;
          if (isShaCol) {
            const unvalidated = Math.max(0, shaTotal - shaVerified);
            let shaStatus: "verified" | "partial" | "failed" = "failed";
            let shaStyle: React.CSSProperties | undefined;
            let shaTitle = "";

            if (shaTotal > 0 && shaVerified >= shaTotal) {
              shaStatus = "verified";
              shaTitle = `SHA-256 Validated: ${shaVerified}/${shaTotal} (100%)`;
            } else if (shaVerified === 0) {
              shaStatus = "failed";
              shaTitle =
                shaFailed > 0
                  ? `0/${shaTotal} SHA-256 validated (${shaFailed} failed)`
                  : `0/${shaTotal} SHA-256 validated (unverified)`;
            } else {
              // Partially validated: smooth yellow (hue 52°, few missing) -> orange (hue 20°, many missing)
              shaStatus = "partial";
              const unvalidatedRatio = unvalidated / Math.max(shaTotal, 1);
              const hue = Math.round(52 - unvalidatedRatio * 32);
              const color = `hsl(${hue}, 96%, 54%)`;
              const glow = `hsla(${hue}, 96%, 54%, 0.92)`;
              shaStyle = {
                backgroundColor: color,
                boxShadow: `0 0 8px 2px ${glow}`,
              };
              shaTitle = `Partial SHA-256: ${shaVerified}/${shaTotal} validated · ${unvalidated} unvalidated${
                shaFailed > 0 ? ` (${shaFailed} failed)` : ""
              }`;
            }

            return (
              <div
                key={qCol}
                data-quant-col={qCol}
                data-highlighted={isHighlighted ? "true" : "false"}
                className={`mm-quant-cell flex w-7 items-center justify-center shrink-0 border-r border-slate-800/80 ${
                  isHighlighted ? "mm-quant-cell--highlighted" : ""
                }`}
              >
                <QuantDot
                  quant={qCol}
                  active={true}
                  status={shaStatus}
                  customStyle={shaStyle}
                  titleOverride={shaTitle}
                />
              </div>
            );
          }
          return (
            <div
              key={qCol}
              data-quant-col={qCol}
              data-highlighted={isHighlighted ? "true" : "false"}
              className={`mm-quant-cell flex w-7 items-center justify-center shrink-0 ${
                isDivider ? "border-r border-slate-800/80" : ""
              } ${isHighlighted ? "mm-quant-cell--highlighted" : ""}`}
            >
              <QuantDot quant={qCol} active={quantsSet.has(qCol)} count={quantCounts[qCol]} />
            </div>
          );
        })}
      </div>
    );
  };

  // Leaf item (an actual quantization / model file or sharded bundle!) -> shows the full Quant Chip!
  const renderQuantLeafRow = (u: VaultModelUnit, indentClass = "pl-10") => {
    const shardsOpen = Boolean(expandedShards[u.id]);
    return (
      <div
        key={u.id}
        data-model-id={u.id}
        data-family={u.family}
        data-version={u.model_version}
        data-variant={u.variant_group}
        data-quant={u.quant || ""}
        className="mm-vault-quant-item border-t border-slate-800/60 bg-slate-950/35 hover:bg-slate-800/25 transition"
      >
        <div className={`flex flex-wrap items-center justify-between gap-3 pr-4 py-2.5 ${indentClass}`}>
          <div className="min-w-0 flex-1 space-y-1">
            <div className="flex flex-wrap items-center gap-1.5">
              {u.files.length > 1 && (
                <button
                  onClick={() =>
                    setExpandedShards((prev) => ({ ...prev, [u.id]: !prev[u.id] }))
                  }
                  className="mm-vault-shard-toggle rounded p-0.5 text-slate-400 hover:bg-slate-800 hover:text-white cursor-pointer"
                  title="Expand individual shard files"
                >
                  {shardsOpen ? (
                    <ChevronDown className="h-3.5 w-3.5" />
                  ) : (
                    <ChevronRight className="h-3.5 w-3.5" />
                  )}
                </button>
              )}
              {/* Quant Chip shown here at the expanded variant/quant leaf level! */}
              <QuantBadge quant={u.quant || "RAW"} source={u.quant_source} />
              <span className="mm-vault-leaf-name text-xs font-semibold text-slate-100">
                {u.name}
              </span>
              {u.param_size && (
                <span className="rounded bg-slate-800 border border-slate-700 px-1.5 py-0.5 text-[10px] font-semibold text-slate-200 font-mono">
                  {u.param_size}
                </span>
              )}
              <FormatBadge format={u.model_format} shardCount={u.shard_count} />
              {u.verification_status === "verified" && (
                <span
                  title={`SHA-256 verified against ${u.verified_repo_id || "Hugging Face"}`}
                  className="inline-flex items-center gap-1 rounded bg-emerald-500/15 border border-emerald-500/35 px-1.5 py-0.5 text-[10px] font-semibold text-emerald-300"
                >
                  <ShieldCheck className="h-3 w-3" />
                  SHA-256
                </span>
              )}
              {(u.verification_status === "mismatch" ||
                u.verification_status === "error" ||
                u.verification_status === "unmatched" ||
                u.verification_status === "size_mismatch") && (
                <span
                  title={`SHA-256 verification failed (${u.verification_status}) against ${u.verified_repo_id || "Hugging Face"}`}
                  className="inline-flex items-center gap-1 rounded bg-rose-500/15 border border-rose-500/40 px-1.5 py-0.5 text-[10px] font-semibold text-rose-300"
                >
                  <ShieldAlert className="h-3 w-3" />
                  {u.verification_status === "mismatch" ? "Mismatch" : "Failed"}
                </span>
              )}
            </div>

            <div className="mm-vault-hf-tags flex flex-wrap items-center gap-1.5">
              <TaskBadge label={u.task_label} domain={u.task_domain} />
              <ModelTreeBadge tree={u.model_tree} />
              {u.libraries.map((lib) => (
                <LibraryBadge key={lib} library={lib} />
              ))}
              {u.misc_tags.map((mt) => (
                <MiscTagBadge key={mt} tag={mt} />
              ))}
              {u.license && (
                <span className="inline-flex items-center gap-1 rounded border border-slate-700/70 bg-slate-950 px-1.5 py-0.5 text-[10px] text-slate-400 font-mono">
                  <Scale className="h-2.5 w-2.5" />
                  {u.license}
                </span>
              )}
              {u.languages.length > 0 && (
                <span className="inline-flex items-center gap-1 rounded border border-slate-700/70 bg-slate-950 px-1.5 py-0.5 text-[10px] text-emerald-300/80">
                  <Globe className="h-2.5 w-2.5" />
                  {u.languages.slice(0, 3).join(", ")}
                </span>
              )}
            </div>

            <div className="mm-vault-leaf-path flex flex-wrap items-center gap-3 text-[11px] font-mono text-slate-500">
              <span className="truncate">{u.rel_path}</span>
              {u.compatible_apps.length > 0 && (
                <span className="text-slate-600">
                  · Runs in: <span className="text-slate-400">{u.compatible_apps.join(", ")}</span>
                </span>
              )}
            </div>
          </div>

          <div className="flex items-center gap-3 shrink-0">
            <div className="text-right">
              <div className="text-xs font-mono font-semibold text-slate-200">
                {formatBytes(u.size_bytes)}
              </div>
              {u.mapped_targets.length > 0 && (
                <div className="mt-0.5 flex justify-end gap-1">
                  {u.mapped_targets.map((t, idx) => (
                    <span
                      key={idx}
                      title={t.target}
                      className="rounded bg-emerald-500/15 border border-emerald-500/30 px-1.5 py-0.5 text-[9px] text-emerald-300"
                    >
                      {t.link_kind}
                    </span>
                  ))}
                </div>
              )}
            </div>

            <div className="flex items-center gap-1">
              <button
                onClick={() => setVerifyUnit(u)}
                title="Inspect Xet Pointer Details & verify SHA-256 against Hugging Face"
                className={`inline-flex items-center gap-1 rounded border px-2 py-1 text-[11px] cursor-pointer ${
                  u.verification_status === "verified"
                    ? "border-emerald-500/35 bg-emerald-500/10 text-emerald-300 hover:bg-emerald-500/20"
                    : u.verification_status === "mismatch"
                    ? "border-rose-500/40 bg-rose-500/10 text-rose-300 hover:bg-rose-500/20"
                    : "border-slate-700 bg-slate-800/80 text-slate-300 hover:border-indigo-500/50 hover:text-indigo-200"
                }`}
              >
                <Fingerprint className="h-3 w-3" />
                Xet / SHA256
              </button>
              <button
                onClick={() => toggleUnitReadonly(u)}
                title={u.all_readonly ? "Read-Only protected (click to unlock)" : "Writable (click to lock Read-Only)"}
                className={`rounded p-1.5 cursor-pointer ${
                  u.all_readonly
                    ? "text-emerald-400 hover:bg-emerald-500/10"
                    : "text-amber-400 hover:bg-amber-500/10"
                }`}
              >
                {u.all_readonly ? <Lock className="h-3.5 w-3.5" /> : <Unlock className="h-3.5 w-3.5" />}
              </button>
              <button
                onClick={() => openMapModal(u)}
                className="inline-flex items-center gap-1 rounded border border-indigo-500/30 bg-indigo-500/10 px-2 py-1 text-[11px] text-indigo-300 hover:bg-indigo-500/20 cursor-pointer"
              >
                <Link2 className="h-3 w-3" />
                Pin Link
              </button>
              <button
                onClick={() => api.openExplorer(u.abs_path)}
                title="Show in Windows Explorer"
                className="rounded p-1.5 text-slate-400 hover:bg-slate-800 hover:text-white cursor-pointer"
              >
                <FolderOpen className="h-3.5 w-3.5" />
              </button>
            </div>
          </div>
        </div>

        {shardsOpen && u.files.length > 1 && (
          <div className="mm-vault-shard-list border-t border-slate-800/60 bg-slate-950/80 px-14 py-2 space-y-1">
            <div className="text-[10px] uppercase tracking-wider text-slate-500 mb-1">
              Weight Shards ({u.files.length} files)
            </div>
            {u.files.map((f) => (
              <div
                key={f.abs_path}
                className="flex items-center justify-between text-[11px] font-mono text-slate-400 py-0.5"
              >
                <span className="truncate">{f.name}</span>
                <span className="text-slate-500 shrink-0 ml-4">{formatBytes(f.size_bytes)}</span>
              </div>
            ))}
          </div>
        )}
      </div>
    );
  };

  // Render Variant Bucket row (Level 3 under Version, or Level 2 under Model)
  const renderVariantBucket = (vb: VariantBucketNode, indentClass: string) => {
    const isOpen = Boolean(openKeys[vb.key]);
    return (
      <div
        key={vb.key}
        data-variant-group={vb.variantGroup}
        className="mm-vault-variant border-t border-slate-800/70"
      >
        <button
          onClick={() => toggleKey(vb.key)}
          className={`mm-vault-variant-header flex w-full items-stretch justify-between gap-3 pr-4 text-left bg-slate-900/40 hover:bg-slate-800/45 transition cursor-pointer ${indentClass}`}
        >
          <div className="flex items-center gap-2 min-w-0 flex-1 py-2">
            {isOpen ? (
              <ChevronDown className="h-3.5 w-3.5 text-sky-400 shrink-0" />
            ) : (
              <ChevronRight className="h-3.5 w-3.5 text-slate-500 shrink-0" />
            )}
            <span className="mm-vault-count-chip mm-vault-count-chip--quant shrink-0 w-24 text-center tabular-nums rounded-full bg-sky-500/15 border border-sky-500/30 px-2 py-0.5 text-[10px] font-mono font-medium text-sky-300">
              {vb.items.length} quant{vb.items.length === 1 ? "" : "s"}
            </span>
            <span className="mm-vault-variant-name truncate text-xs font-semibold text-slate-200">
              {vb.variantGroup}
            </span>
          </div>

          <div className="flex items-stretch gap-3 shrink-0">
            {renderQuantMatrixCells(vb.quantsSet, vb.quantCounts)}
            <span className="mm-vault-size-cell flex items-center justify-end w-20 text-right text-xs font-mono text-slate-400">
              {formatBytes(vb.totalBytes)}
            </span>
          </div>
        </button>

        {isOpen && (
          <div className="mm-vault-variant-items">
            {vb.items.map((u) => renderQuantLeafRow(u, indentClass === "pl-8" ? "pl-14" : "pl-10"))}
          </div>
        )}
      </div>
    );
  };

  // Render Version Group row (Level 2 under Family, or Level 1 in "Model" mode)
  const renderVersionGroup = (ver: VersionGroupNode, nestedInFamily: boolean) => {
    const isOpen = Boolean(openKeys[ver.key]);
    return (
      <div
        key={ver.key}
        data-model-version={ver.modelVersion}
        className={
          nestedInFamily
            ? "mm-vault-version border-t border-slate-800/80"
            : "mm-vault-version mm-vault-group--model overflow-hidden rounded-xl border border-slate-800 bg-slate-900/60 shadow-sm"
        }
      >
        <button
          onClick={() => toggleKey(ver.key)}
          className={`mm-vault-version-header flex w-full items-stretch justify-between gap-3 pr-4 text-left transition cursor-pointer ${
            nestedInFamily
              ? "pl-5 bg-slate-900/75 hover:bg-slate-800/60"
              : "pl-4 bg-slate-950/65 hover:bg-slate-900/80"
          }`}
        >
          <div className="flex items-center gap-2 min-w-0 flex-1 py-2.5">
            {isOpen ? (
              <ChevronDown className="h-4 w-4 text-indigo-400 shrink-0" />
            ) : (
              <ChevronRight className="h-4 w-4 text-slate-500 shrink-0" />
            )}
            <span className="mm-vault-count-chip mm-vault-count-chip--variant shrink-0 w-24 text-center tabular-nums rounded-full bg-violet-500/15 border border-violet-500/30 px-2 py-0.5 text-[10px] font-mono font-medium text-violet-300">
              {ver.variantBuckets.length} variant{ver.variantBuckets.length === 1 ? "" : "s"}
            </span>
            <span className="mm-vault-version-name truncate text-sm font-bold text-slate-100">
              {ver.modelVersion}
            </span>
          </div>

          <div className="flex items-stretch gap-3 shrink-0">
            {renderQuantMatrixCells(ver.quantsSet, ver.quantCounts)}
            <span className="mm-vault-size-cell flex items-center justify-end w-20 text-right text-xs font-mono font-semibold text-slate-300">
              {formatBytes(ver.totalBytes)}
            </span>
          </div>
        </button>

        {isOpen && (
          <div className="mm-vault-version-variants">
            {ver.variantBuckets.map((vb) =>
              renderVariantBucket(vb, nestedInFamily ? "pl-8" : "pl-6")
            )}
          </div>
        )}
      </div>
    );
  };

  return (
    <div
      className="mm-vault-browser mx-auto w-full space-y-4 transition-[max-width] duration-200"
      style={vaultContainerStyle}
    >
      {/* Page Title */}
      <div className="mm-vault-header pt-7 flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-2xl font-bold text-white">Vault Browser</h1>
          <p className="text-xs text-slate-400">
            {familyHierarchy.length} famil{familyHierarchy.length === 1 ? "y" : "ies"} ·{" "}
            {filteredUnits.length} model{filteredUnits.length === 1 ? "" : "s"} · Alphabetical hierarchy with greatest → least quantization order.
          </p>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          {quarantineCount > 0 && (
            <button
              onClick={() => setBulkModalTab("quarantine")}
              className="inline-flex items-center gap-1.5 rounded-lg border border-amber-500/40 bg-amber-500/15 px-3 py-2 text-xs font-semibold text-amber-200 hover:bg-amber-500/25 cursor-pointer"
            >
              <ShieldOff className="h-3.5 w-3.5" />
              Quarantine ({quarantineCount})
            </button>
          )}
          <button
            onClick={() => setBulkModalTab("bulk")}
            className="inline-flex items-center gap-1.5 rounded-lg border border-emerald-500/35 bg-emerald-500/15 px-3 py-2 text-xs font-semibold text-emerald-200 hover:bg-emerald-500/25 cursor-pointer"
            title="Bulk validate all vault models against Hugging Face SHA-256 pointers (fast-fail)"
          >
            <ShieldCheck className="h-3.5 w-3.5" />
            Bulk Verify SHA-256
          </button>
          <button
            onClick={load}
            className="inline-flex items-center gap-1.5 rounded-lg border border-slate-700 bg-slate-800 px-3 py-2 text-xs text-slate-200 hover:bg-slate-700 cursor-pointer"
          >
            <RefreshCw className="h-3.5 w-3.5" />
            Rescan
          </button>
        </div>
      </div>

      {/* Unorganized Vault Banner */}
      {unorganizedCount > 0 && (
        <div className="mm-vault-organize-banner flex flex-wrap items-center justify-between gap-3 rounded-xl border border-amber-500/30 bg-amber-950/20 px-4 py-2.5">
          <div className="flex items-center gap-2.5 text-xs">
            <FolderTree className="h-4 w-4 text-amber-400 shrink-0" />
            <span className="text-amber-200">
              <strong>{unorganizedCount}</strong> model{unorganizedCount === 1 ? "" : "s"} in your vault sit outside structured folders.
            </span>
          </div>
          <button
            onClick={openOrganizePreview}
            className="inline-flex items-center gap-1.5 rounded-lg bg-amber-500/20 border border-amber-500/40 px-3 py-1.5 text-xs font-semibold text-amber-200 hover:bg-amber-500/30 cursor-pointer"
          >
            <Sparkles className="h-3.5 w-3.5" />
            Auto-Organize Vault
          </button>
        </div>
      )}

      {/* STICKY Filter, Grouping, Expand/Collapse & Quant Column Matrix Header (flush to top of window) */}
      <div className="mm-vault-sticky-toolbar sticky top-0 z-20 -mx-7 px-7 pt-3 pb-0 bg-[#0b0f17] border-b border-slate-800/80 space-y-2.5">
        {/* Row 1: Search + Group By + Expand/Collapse + Quant Cols + HF Filters */}
        <div className="flex flex-wrap items-center gap-2">
          <div className="relative flex-1 min-w-[200px]">
            <Search className="pointer-events-none absolute left-3 top-2.5 h-3.5 w-3.5 text-slate-500" />
            <input
              type="text"
              value={search}
              onChange={(e) => setSearch(e.target.value)}
              placeholder="Filter family, version, variant, quant, HF task..."
              className="w-full rounded-lg border border-slate-700 bg-slate-900 pl-8 pr-3 py-1.5 text-xs text-slate-100 placeholder-slate-500 focus:border-indigo-500 focus:outline-none"
            />
          </div>

          {/* Group By Selector */}
          <div className="mm-vault-groupby inline-flex items-center rounded-lg border border-slate-700 bg-slate-900 p-0.5 text-[11px]">
            <span className="px-2 text-[10px] uppercase tracking-wider text-slate-500">
              Group:
            </span>
            {(
              [
                ["family", "Family"],
                ["model", "Model"],
                ["quant", "Quant"],
                ["task", "Task"],
                ["library", "Library"],
                ["tree", "Tree"],
              ] as const
            ).map(([mode, label]) => (
              <button
                key={mode}
                onClick={() => {
                  setGroupBy(mode);
                  setOpenKeys({});
                }}
                className={`rounded-md px-2 py-1 font-medium transition cursor-pointer ${
                  groupBy === mode
                    ? "bg-indigo-600 text-white"
                    : "text-slate-400 hover:text-slate-200"
                }`}
              >
                {label}
              </button>
            ))}
          </div>

          {/* Expand All / Collapse All */}
          <div className="inline-flex rounded-lg border border-slate-700 bg-slate-900 p-0.5 text-[11px]">
            <button
              onClick={handleExpandAll}
              title="Expand all groups"
              className="inline-flex items-center gap-1 rounded-md px-2 py-1 text-slate-300 hover:bg-slate-800 hover:text-white cursor-pointer"
            >
              <ChevronsUpDown className="h-3.5 w-3.5" />
              Expand
            </button>
            <button
              onClick={handleCollapseAll}
              title="Collapse all groups"
              className="inline-flex items-center gap-1 rounded-md px-2 py-1 text-slate-300 hover:bg-slate-800 hover:text-white cursor-pointer"
            >
              <ChevronsDownUp className="h-3.5 w-3.5" />
              Collapse
            </button>
          </div>

          {/* Quant Columns Picker — always mounted with fixed width so toolbar NEVER jumps */}
          <button
            onClick={() => setShowQuantPicker((v) => !v)}
            disabled={groupBy === "quant"}
            tabIndex={groupBy === "quant" ? -1 : 0}
            aria-hidden={groupBy === "quant"}
            className={`mm-vault-quant-cols-btn inline-flex w-[126px] items-center justify-center gap-1.5 rounded-lg border px-2.5 py-1.5 text-[11px] font-medium transition ${
              groupBy === "quant"
                ? "invisible pointer-events-none border-transparent"
                : showQuantPicker || quantColMode !== "present"
                ? "border-fuchsia-500/40 bg-fuchsia-500/15 text-fuchsia-300 cursor-pointer"
                : "border-slate-700 bg-slate-900 text-slate-300 hover:bg-slate-800 cursor-pointer"
            }`}
            title="Configure visible Quant matrix dot columns"
          >
            <Columns3 className="h-3.5 w-3.5 shrink-0" />
            <span className="tabular-nums">Quant Cols ({visibleQuantCols.length})</span>
          </button>

          {/* HF Taxonomy Filter Drawer Toggle — fixed width so badge never shifts neighbors */}
          <button
            onClick={() => setShowFilters((s) => !s)}
            className={`mm-vault-hf-filters-btn inline-flex w-[110px] items-center justify-center gap-1.5 rounded-lg border px-2.5 py-1.5 text-[11px] font-medium cursor-pointer ${
              showFilters || activeFilterCount > 0
                ? "border-indigo-500/40 bg-indigo-500/15 text-indigo-300"
                : "border-slate-700 bg-slate-900 text-slate-300 hover:bg-slate-800"
            }`}
          >
            <Filter className="h-3.5 w-3.5 shrink-0" />
            <span>HF Filters</span>
            {activeFilterCount > 0 && (
              <span className="rounded-full bg-indigo-600 px-1.5 text-[10px] font-bold text-white tabular-nums">
                {activeFilterCount}
              </span>
            )}
          </button>

          {/* Clear Filters — always reserves fixed slot so toolbar never reflows */}
          <button
            onClick={clearAllFilters}
            disabled={activeFilterCount === 0 && !search}
            tabIndex={activeFilterCount === 0 && !search ? -1 : 0}
            aria-hidden={activeFilterCount === 0 && !search}
            className={`mm-vault-clear-btn inline-flex w-[64px] items-center justify-center gap-1 rounded-lg border px-2 py-1.5 text-[11px] transition ${
              activeFilterCount > 0 || search
                ? "border-rose-500/30 bg-rose-500/10 text-rose-300 hover:bg-rose-500/20 cursor-pointer"
                : "invisible pointer-events-none border-transparent"
            }`}
          >
            <X className="h-3 w-3" />
            Clear
          </button>
        </div>

        {/* Quant Column Config Popover */}
        {showQuantPicker && groupBy !== "quant" && (
          <div className="mm-quant-col-picker rounded-xl border border-slate-700/80 bg-slate-900/95 p-3.5 space-y-2.5 shadow-xl">
            <div className="flex flex-wrap items-center justify-between gap-2 text-xs">
              <span className="font-semibold text-slate-200">
                Quant Matrix Columns (Greatest → Least)
              </span>
              <div className="inline-flex rounded-lg border border-slate-700 bg-slate-950 p-0.5 text-[11px]">
                {(
                  [
                    ["present", "Present in Vault"],
                    ["all", `All (${quantOrder.length})`],
                    ["custom", "Custom Pin"],
                  ] as const
                ).map(([m, lbl]) => (
                  <button
                    key={m}
                    onClick={() => setQuantColMode(m)}
                    className={`rounded px-2.5 py-0.5 cursor-pointer ${
                      quantColMode === m
                        ? "bg-fuchsia-600 text-white font-semibold"
                        : "text-slate-400 hover:text-slate-200"
                    }`}
                  >
                    {lbl}
                  </button>
                ))}
              </div>
            </div>
            {quantColMode === "custom" && (
              <div className="flex flex-wrap gap-1.5">
                {quantOrder.map((q) => {
                  const pinned = customQuantCols.includes(q);
                  return (
                    <button
                      key={q}
                      onClick={() =>
                        setCustomQuantCols((prev) =>
                          prev.includes(q) ? prev.filter((x) => x !== q) : [...prev, q]
                        )
                      }
                      className={`inline-flex items-center gap-1.5 rounded-md border px-2 py-0.5 text-[10px] font-mono cursor-pointer ${
                        pinned
                          ? "border-fuchsia-400/60 bg-fuchsia-500/20 text-fuchsia-200 font-semibold"
                          : "border-slate-800 bg-slate-950 text-slate-500 hover:text-slate-300"
                      }`}
                    >
                      <QuantDot quant={q} active={pinned} />
                      {q}
                    </button>
                  );
                })}
              </div>
            )}
          </div>
        )}

        {/* Collapsible HF Taxonomy Filter Panel */}
        {showFilters && taxonomy && (
          <div className="mm-vault-hf-filter-panel rounded-xl border border-slate-800 bg-slate-900/95 p-3.5 space-y-2.5 max-h-64 overflow-y-auto">
            <div className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-800 pb-2">
              <div className="flex flex-wrap gap-1 text-xs">
                {(
                  [
                    ["tasks", "Tasks"],
                    ["libraries", "Libraries"],
                    ["tree", "Model Tree, Apps & Misc"],
                    ["languages", "Languages"],
                    ["licenses", "Licenses"],
                  ] as const
                ).map(([key, label]) => (
                  <button
                    key={key}
                    onClick={() => setFilterTab(key)}
                    className={`rounded-md px-2.5 py-1 text-[11px] font-medium cursor-pointer ${
                      filterTab === key
                        ? "bg-indigo-600/25 text-indigo-300 border border-indigo-500/35"
                        : "text-slate-400 hover:text-slate-200"
                    }`}
                  >
                    {label}
                  </button>
                ))}
              </div>
              <div className="flex items-center gap-3">
                <select
                  value={catFilter}
                  onChange={(e) => setCatFilter(e.target.value)}
                  className="rounded border border-slate-700 bg-slate-950 px-2 py-0.5 text-[11px] text-slate-200"
                >
                  <option value="all">All Folders</option>
                  {Object.keys(categories).map((cat) => (
                    <option key={cat} value={cat}>
                      {cat}
                    </option>
                  ))}
                  <option value="uncategorized">uncategorized</option>
                </select>
                <select
                  value={quantFilter}
                  onChange={(e) => setQuantFilter(e.target.value)}
                  className="rounded border border-slate-700 bg-slate-950 px-2 py-0.5 text-[11px] text-slate-200"
                >
                  <option value="all">All Quants</option>
                  {(facets?.quants || []).map((q) => (
                    <option key={q} value={q}>
                      {q}
                    </option>
                  ))}
                </select>
                <label className="inline-flex items-center gap-1 text-[11px] text-slate-400 cursor-pointer">
                  <input
                    type="checkbox"
                    checked={showAllTaxonomy}
                    onChange={(e) => setShowAllTaxonomy(e.target.checked)}
                  />
                  Show 0-count
                </label>
              </div>
            </div>

            {filterTab === "tasks" && (
              <div className="space-y-2">
                {Object.entries(taxonomy.task_domains).map(([domain, info]) => {
                  const visibleTasks = info.tasks.filter(
                    ([slug]) => showAllTaxonomy || (counts.task[slug] || 0) > 0
                  );
                  if (visibleTasks.length === 0) return null;
                  return (
                    <div key={domain} className="space-y-1">
                      <div className="text-[10px] font-semibold uppercase text-slate-500">
                        {domain}
                      </div>
                      <div className="flex flex-wrap gap-1.5">
                        {visibleTasks.map(([slug, label]) => {
                          const c = counts.task[slug] || 0;
                          const active = taskFilter === slug;
                          return (
                            <button
                              key={slug}
                              onClick={() => setTaskFilter(active ? "" : slug)}
                              className={`inline-flex items-center gap-1 rounded border px-2 py-0.5 text-[11px] cursor-pointer ${
                                active
                                  ? "border-indigo-400 bg-indigo-600/30 text-white font-semibold"
                                  : c > 0
                                  ? "border-slate-700 bg-slate-950 text-slate-200"
                                  : "border-slate-800 bg-slate-950/30 text-slate-600"
                              }`}
                            >
                              {label}
                              {c > 0 && <span className="font-mono text-[10px] text-slate-400">{c}</span>}
                            </button>
                          );
                        })}
                      </div>
                    </div>
                  );
                })}
              </div>
            )}

            {filterTab === "libraries" && (
              <div className="flex flex-wrap gap-1.5">
                {taxonomy.libraries
                  .filter((lib) => showAllTaxonomy || (counts.lib[lib] || 0) > 0)
                  .map((lib) => {
                    const c = counts.lib[lib] || 0;
                    const active = libFilter === lib;
                    return (
                      <button
                        key={lib}
                        onClick={() => setLibFilter(active ? "" : lib)}
                        className={`inline-flex items-center gap-1 rounded border px-2 py-0.5 text-[11px] cursor-pointer ${
                          active
                            ? "border-indigo-400 bg-indigo-600/30 text-white font-semibold"
                            : c > 0
                            ? "border-slate-700 bg-slate-950 text-slate-200"
                            : "border-slate-800 bg-slate-950/30 text-slate-600"
                        }`}
                      >
                        {lib}
                        {c > 0 && <span className="font-mono text-[10px] text-slate-400">{c}</span>}
                      </button>
                    );
                  })}
              </div>
            )}

            {filterTab === "tree" && (
              <div className="space-y-2">
                <div className="flex flex-wrap gap-1.5">
                  {taxonomy.model_tree.map((tr) => {
                    const c = counts.tree[tr] || 0;
                    if (!showAllTaxonomy && c === 0) return null;
                    const active = treeFilter === tr;
                    return (
                      <button
                        key={tr}
                        onClick={() => setTreeFilter(active ? "" : tr)}
                        className={`inline-flex items-center gap-1 rounded border px-2 py-0.5 text-[11px] cursor-pointer ${
                          active
                            ? "border-indigo-400 bg-indigo-600/30 text-white font-semibold"
                            : "border-slate-700 bg-slate-950 text-slate-200"
                        }`}
                      >
                        {tr} {c > 0 && <span className="font-mono text-[10px] text-slate-400">{c}</span>}
                      </button>
                    );
                  })}
                </div>
                <div className="flex flex-wrap gap-1.5">
                  {taxonomy.apps
                    .filter((ap) => showAllTaxonomy || (counts.app[ap] || 0) > 0)
                    .map((ap) => {
                      const c = counts.app[ap] || 0;
                      const active = appCompatFilter === ap;
                      return (
                        <button
                          key={ap}
                          onClick={() => setAppCompatFilter(active ? "" : ap)}
                          className={`inline-flex items-center gap-1 rounded border px-2 py-0.5 text-[11px] cursor-pointer ${
                            active
                              ? "border-indigo-400 bg-indigo-600/30 text-white font-semibold"
                              : "border-slate-700 bg-slate-950 text-slate-200"
                          }`}
                        >
                          {ap} {c > 0 && <span className="font-mono text-[10px] text-slate-400">{c}</span>}
                        </button>
                      );
                    })}
                </div>
                <div className="flex flex-wrap gap-1.5">
                  {taxonomy.misc_tags
                    .filter((mt) => showAllTaxonomy || (counts.misc[mt] || 0) > 0)
                    .map((mt) => {
                      const c = counts.misc[mt] || 0;
                      const active = miscFilter === mt;
                      return (
                        <button
                          key={mt}
                          onClick={() => setMiscFilter(active ? "" : mt)}
                          className={`inline-flex items-center gap-1 rounded border px-2 py-0.5 text-[11px] cursor-pointer ${
                            active
                              ? "border-cyan-400 bg-cyan-600/25 text-white font-semibold"
                              : "border-slate-700 bg-slate-950 text-slate-200"
                          }`}
                        >
                          {mt} {c > 0 && <span className="font-mono text-[10px] text-slate-400">{c}</span>}
                        </button>
                      );
                    })}
                </div>
              </div>
            )}

            {filterTab === "languages" && (
              <div className="flex flex-wrap gap-1.5">
                {(facets?.languages || []).map((lg) => (
                  <button
                    key={lg}
                    onClick={() => setLangFilter(langFilter === lg ? "" : lg)}
                    className={`inline-flex items-center gap-1 rounded border px-2 py-0.5 text-[11px] cursor-pointer ${
                      langFilter === lg
                        ? "border-emerald-400 bg-emerald-600/25 text-white font-semibold"
                        : "border-slate-700 bg-slate-950 text-slate-200"
                    }`}
                  >
                    <Globe className="h-3 w-3 text-emerald-400" />
                    {lg}
                  </button>
                ))}
              </div>
            )}

            {filterTab === "licenses" && (
              <div className="flex flex-wrap gap-1.5">
                {(facets?.licenses || []).map((lc) => (
                  <button
                    key={lc}
                    onClick={() => setLicFilter(licFilter === lc ? "" : lc)}
                    className={`inline-flex items-center gap-1 rounded border px-2 py-0.5 text-[11px] font-mono cursor-pointer ${
                      licFilter === lc
                        ? "border-indigo-400 bg-indigo-600/30 text-white font-semibold"
                        : "border-slate-700 bg-slate-950 text-slate-200"
                    }`}
                  >
                    <Scale className="h-3 w-3 text-slate-400" />
                    {lc}
                  </button>
                ))}
              </div>
            )}
          </div>
        )}

        {/* Sticky 90° Counter-Clockwise Quant Column Matrix Header + Bit-Width Group Bar */}
        <div className="mm-vault-quant-matrix-header hidden md:flex h-[118px] items-end justify-between gap-3 px-[17px] pt-1 text-[10px] font-mono uppercase tracking-wider text-slate-500">
          <span className="flex-1 pb-2">
            {groupBy === "family"
              ? "Family › Version › Variant › Quants"
              : groupBy === "model"
              ? "Model Version › Variant › Quants"
              : groupBy === "quant"
              ? "Quantization (Greatest → Least) › Models"
              : `${groupBy.toUpperCase()} Group`}
          </span>
          <div className="flex items-end gap-3 shrink-0">
            <div
              className={`mm-quant-header-stack flex flex-col items-end ${
                showMatrixDots ? "" : "invisible pointer-events-none"
              }`}
              aria-hidden={!showMatrixDots}
            >
              <div className="mm-quant-header-cols flex items-end">
                {matrixCols.map((qCol) => {
                  const isHighlighted = highlightedQuant === qCol;
                  const isShaCol = qCol === SHA_COL;
                  const isFormatCol = FORMAT_COL_UPPER_SET.has(qCol.toUpperCase());
                  const isDivider = isShaCol || qCol === LAST_FORMAT_COL;
                  return (
                    <button
                      key={qCol}
                      type="button"
                      tabIndex={showMatrixDots ? 0 : -1}
                      data-quant-col-header={qCol}
                      data-highlighted={isHighlighted ? "true" : "false"}
                      onClick={() =>
                        setHighlightedQuant((prev) => (prev === qCol ? null : qCol))
                      }
                      title={`Click to ${isHighlighted ? "clear" : "highlight"} ${qCol} column`}
                      className={`mm-quant-col-heading flex w-7 h-20 items-end justify-center pb-1.5 rounded-t-md transition-all cursor-pointer ${
                        isHighlighted
                          ? "mm-quant-col-heading--highlighted border-x border-t border-amber-400 bg-amber-400/15 text-amber-300 shadow-[0_-2px_12px_rgba(251,191,36,0.45),inset_0_0_10px_rgba(251,191,36,0.2)]"
                          : isShaCol
                          ? "border-x border-t border-transparent border-r-slate-800/80 text-emerald-300 hover:text-amber-200 hover:bg-slate-800/60"
                          : isFormatCol
                          ? `border-x border-t border-transparent ${
                              isDivider ? "border-r-slate-800/80" : ""
                            } text-sky-400 hover:text-amber-200 hover:bg-slate-800/60`
                          : "border-x border-t border-transparent text-slate-300 hover:text-amber-200 hover:bg-slate-800/60"
                      }`}
                    >
                      <span
                        className="whitespace-nowrap text-[11px] font-bold tracking-wide leading-none"
                        style={{
                          writingMode: "vertical-rl",
                          transform: "rotate(180deg)",
                        }}
                      >
                        {qCol === "BitNet b1.58" ? "b1.58" : qCol}
                      </span>
                    </button>
                  );
                })}
              </div>

              {/* Bit-Size Group Bracket Row underneath the quant headings */}
              <div className="mm-quant-bit-tier-row flex items-center pb-1">
                {bitTierSpans.map((sp, idx) => {
                  const isSha = sp.tier === "SHA";
                  const isFmt = sp.tier === "FORMAT";
                  const tierSpec = BIT_TIER_COLORS[sp.tier];
                  const compactLabel = isSha
                    ? "CHK"
                    : isFmt
                    ? "FORMAT"
                    : sp.count === 1
                    ? sp.tier.replace("-bit", "b")
                    : sp.tier;
                  const containsHighlight =
                    highlightedQuant !== null && sp.cols.includes(highlightedQuant);
                  return (
                    <div
                      key={`${sp.tier}-${idx}`}
                      data-bit-tier={sp.tier}
                      title={
                        isSha
                          ? "SHA-256 validation (green = 100%, yellow → orange = partial, red = 0% validated)"
                          : isFmt
                          ? `Model formats (${sp.cols.join(", ")})`
                          : `${sp.tier} precision (${sp.cols.join(", ")})`
                      }
                      style={{
                        width: `${sp.count * 28}px`,
                        ...(!containsHighlight && tierSpec
                          ? { borderTopColor: `${tierSpec.color}99`, color: tierSpec.color }
                          : !containsHighlight && isFmt
                          ? { borderTopColor: `${FORMAT_DOT_STYLE.color}88`, color: FORMAT_DOT_STYLE.color }
                          : {}),
                      }}
                      className={`mm-quant-bit-tier flex h-5 items-center justify-center border-t text-[9px] font-mono font-semibold tracking-tight px-0.5 ${
                        containsHighlight
                          ? "border-t-amber-400/90 text-amber-300 bg-amber-400/10"
                          : isSha
                          ? "border-t-emerald-500/55 text-emerald-400/90"
                          : "border-t-slate-700/80 text-slate-400"
                      } ${
                        isSha || isFmt
                          ? "border-r border-slate-800/80"
                          : idx < bitTierSpans.length - 1
                          ? "border-r border-slate-800/70"
                          : ""
                      }`}
                    >
                      <span className="truncate">{compactLabel}</span>
                    </div>
                  );
                })}
              </div>
            </div>
            <span className="w-20 pb-2 text-right text-slate-500">Size</span>
          </div>
        </div>
      </div>

      {/* Main Grouped Content + Continuous Unbroken Gold Highlight Column Overlay */}
      <div className="mm-vault-matrix-container relative !mt-0 pt-2.5 pb-1">
        {highlightedColIdx >= 0 && !loading && filteredUnits.length > 0 && (
          <div
            aria-hidden="true"
            data-highlighted-col={highlightedQuant}
            className="mm-quant-highlight-column pointer-events-none hidden md:block absolute top-0 bottom-0 z-10 w-7 rounded-b-md border-x border-b border-amber-400/90 bg-amber-400/[0.07] shadow-[0_0_14px_rgba(251,191,36,0.35),inset_0_0_10px_rgba(251,191,36,0.16)]"
            style={{
              right: `${109 + (matrixCols.length - 1 - highlightedColIdx) * 28}px`,
            }}
          />
        )}

      {loading ? (
        <div className="rounded-xl border border-slate-800 bg-slate-900/60 p-10 text-center text-sm text-slate-400">
          Scanning vault &amp; classifying model hierarchy...
        </div>
      ) : filteredUnits.length === 0 ? (
        <div className="rounded-xl border border-dashed border-slate-800 bg-slate-900/40 p-10 text-center text-sm text-slate-400">
          No matching models found in vault.
        </div>
      ) : groupBy === "family" ? (
        <div className="mm-vault-families-list space-y-2.5">
          {familyHierarchy.map((fam) => {
            const isOpen = Boolean(openKeys[fam.key]);
            return (
              <section
                key={fam.key}
                data-family={fam.family}
                className="mm-vault-family mm-vault-group--family overflow-hidden rounded-xl border border-slate-800 bg-slate-900/65 shadow-sm"
              >
                <button
                  onClick={() => toggleKey(fam.key)}
                  className="mm-vault-family-header flex w-full items-stretch justify-between gap-3 bg-slate-950/70 px-4 text-left hover:bg-slate-900/85 transition cursor-pointer"
                >
                  {/* Fixed-width Count Chip ("999 models") ON THE LEFT so all Family names line up vertically */}
                  <div className="flex items-center gap-2.5 min-w-0 flex-1 py-3">
                    {isOpen ? (
                      <ChevronDown className="h-4 w-4 text-indigo-400 shrink-0" />
                    ) : (
                      <ChevronRight className="h-4 w-4 text-slate-500 shrink-0" />
                    )}
                    <span className="mm-vault-count-chip mm-vault-count-chip--family shrink-0 w-24 text-center tabular-nums rounded-full bg-indigo-500/15 border border-indigo-500/35 px-2 py-0.5 text-[11px] font-mono font-medium text-indigo-300">
                      {fam.itemCount} {fam.itemCount === 1 ? "model" : "models"}
                    </span>
                    <span className="mm-vault-family-name truncate text-base font-bold text-white">
                      {fam.family}
                    </span>
                    {fam.versions.length > 1 && (
                      <span className="hidden sm:inline text-[11px] text-slate-500">
                        ({fam.versions.length} versions)
                      </span>
                    )}
                  </div>

                  {/* Aligned Tight Quant Dot Matrix + Total Family Size */}
                  <div className="flex items-stretch gap-3 shrink-0">
                    {renderQuantMatrixCells(fam.quantsSet, fam.quantCounts)}
                    <span className="mm-vault-size-cell flex items-center justify-end w-20 text-right text-xs font-mono font-semibold text-slate-300">
                      {formatBytes(fam.totalBytes)}
                    </span>
                  </div>
                </button>

                {isOpen && (
                  <div className="mm-vault-family-versions">
                    {fam.versions.map((ver) => renderVersionGroup(ver, true))}
                  </div>
                )}
              </section>
            );
          })}
        </div>
      ) : groupBy === "model" ? (
        <div className="mm-vault-models-list space-y-2.5">
          {modelVersionGroups.map((ver) => renderVersionGroup(ver, false))}
        </div>
      ) : (
        <div className={`mm-vault-${groupBy}-list space-y-2.5`}>
          {flatBucketGroups.map((grp) => {
            const isOpen = Boolean(openKeys[grp.key]);
            return (
              <section
                key={grp.key}
                data-group-mode={groupBy}
                data-group-label={grp.label}
                className={`mm-vault-group mm-vault-group--${groupBy} overflow-hidden rounded-xl border border-slate-800 bg-slate-900/65 shadow-sm`}
              >
                <button
                  onClick={() => toggleKey(grp.key)}
                  className="mm-vault-group-header flex w-full items-stretch justify-between gap-3 bg-slate-950/70 px-4 text-left hover:bg-slate-900/85 transition cursor-pointer"
                >
                  <div className="flex items-center gap-2.5 min-w-0 flex-1 py-3">
                    {isOpen ? (
                      <ChevronDown className="h-4 w-4 text-indigo-400 shrink-0" />
                    ) : (
                      <ChevronRight className="h-4 w-4 text-slate-500 shrink-0" />
                    )}
                    <span className="mm-vault-count-chip shrink-0 w-24 text-center tabular-nums rounded-full bg-indigo-500/15 border border-indigo-500/35 px-2 py-0.5 text-[11px] font-mono font-medium text-indigo-300">
                      {grp.itemCount} {grp.itemCount === 1 ? "model" : "models"}
                    </span>
                    {groupBy === "quant" ? (
                      <QuantBadge quant={grp.label} />
                    ) : (
                      <span className="mm-vault-group-name truncate text-base font-bold text-white">
                        {grp.label}
                      </span>
                    )}
                  </div>

                  <div className="flex items-stretch gap-3 shrink-0">
                    {renderQuantMatrixCells(grp.quantsSet, grp.quantCounts)}
                    <span className="mm-vault-size-cell flex items-center justify-end w-20 text-right text-xs font-mono font-semibold text-slate-300">
                      {formatBytes(grp.totalBytes)}
                    </span>
                  </div>
                </button>

                {isOpen && (
                  <div className="mm-vault-group-items">
                    {grp.items.map((u) => renderQuantLeafRow(u, "pl-6"))}
                  </div>
                )}
              </section>
            );
          })}
        </div>
      )}
      </div>

      {/* Compact Color Legend pinned cleanly at Lower Right of Vault Browser */}
      {showMatrixDots && (
        <div className="mm-vault-legend-wrap pointer-events-none sticky bottom-3 z-20 flex justify-end pt-2">
          <div className="mm-vault-legend pointer-events-auto inline-flex flex-wrap items-center gap-x-3 gap-y-1 rounded-lg border border-slate-800/90 bg-[#0d121c]/95 px-3 py-1.5 text-[10px] font-mono text-slate-300 shadow-xl backdrop-blur-md">
            <span className="inline-flex items-center gap-1.5">
              <span className="text-slate-500 uppercase">SHA-256:</span>
              <span
                className="inline-block h-2 w-2 rounded-full bg-emerald-400 shadow-[0_0_6px_rgba(52,211,153,0.9)]"
                title="100% validated"
              />
              <span
                className="inline-block h-2 w-2 rounded-full"
                style={{
                  backgroundColor: "hsl(42, 96%, 54%)",
                  boxShadow: "0 0 6px hsla(42, 96%, 54%, 0.9)",
                }}
                title="Partial (yellow → orange)"
              />
              <span
                className="inline-block h-2 w-2 rounded-full bg-rose-500 shadow-[0_0_6px_rgba(244,63,94,0.9)]"
                title="0% validated / failed"
              />
            </span>

            <span className="h-3 w-px bg-slate-800" />

            <span className="inline-flex items-center gap-1.5">
              <span
                className="inline-block h-2 w-2 rounded-full"
                style={{
                  backgroundColor: FORMAT_DOT_STYLE.color,
                  boxShadow: `0 0 6px ${FORMAT_DOT_STYLE.glow}`,
                }}
              />
              <span className="text-sky-300">Format</span>
            </span>

            {visibleBitTiers.length > 0 && (
              <>
                <span className="h-3 w-px bg-slate-800" />
                <span className="inline-flex flex-wrap items-center gap-x-2.5 gap-y-1">
                  {visibleBitTiers.map((tier) => {
                    const spec = BIT_TIER_COLORS[tier];
                    return (
                      <span key={tier} className="inline-flex items-center gap-1">
                        <span
                          className="inline-block h-2 w-2 rounded-full"
                          style={{
                            backgroundColor: spec.color,
                            boxShadow: `0 0 6px ${spec.glow}`,
                          }}
                        />
                        <span style={{ color: spec.color }}>{tier}</span>
                      </span>
                    );
                  })}
                </span>
              </>
            )}
          </div>
        </div>
      )}

      {/* Auto-Organize Preview Modal */}
      {orgMoves !== null && (
        <ModalOverlay
          onClose={() => setOrgMoves(null)}
          className="fixed inset-0 z-50 flex items-center justify-center bg-black/70 p-6"
        >
          <div className="flex max-h-[85vh] w-full max-w-3xl flex-col rounded-xl border border-slate-700 bg-slate-900 shadow-2xl">
            <div className="flex items-center justify-between border-b border-slate-800 px-5 py-4">
              <div>
                <h3 className="text-base font-semibold text-white">
                  Auto-Organize Vault Structure ({orgMoves.length} model{orgMoves.length === 1 ? "" : "s"})
                </h3>
                <p className="text-xs text-slate-400">
                  Moves loose models into structured category/family folders (atomic same-drive rename + automatic Restore Point).
                </p>
              </div>
              <button
                onClick={() => setOrgMoves(null)}
                className="rounded px-2 py-1 text-xs text-slate-400 hover:bg-slate-800 cursor-pointer"
              >
                Close
              </button>
            </div>
            <div className="flex-1 overflow-auto p-5 space-y-2">
              {orgMoves.map((mv) => (
                <div
                  key={mv.unit_id}
                  className="rounded-lg border border-slate-800 bg-slate-950/60 p-3 text-xs space-y-1"
                >
                  <div className="flex items-center justify-between gap-2">
                    <div className="flex items-center gap-2">
                      <span className="font-semibold text-white">{mv.family}</span>
                      <QuantBadge quant={mv.quant} />
                      <span className="rounded bg-indigo-500/15 px-1.5 py-0.5 text-[10px] text-indigo-300">
                        {mv.category}
                      </span>
                    </div>
                    <span className="font-mono text-slate-400">{formatBytes(mv.size_bytes)}</span>
                  </div>
                  <div className="font-mono text-[11px] text-slate-500">{mv.current_rel}</div>
                  <div className="font-mono text-[11px] text-emerald-300">→ {mv.target_rel}</div>
                </div>
              ))}
            </div>
            <div className="flex justify-end gap-2 border-t border-slate-800 px-5 py-3">
              <button
                onClick={() => setOrgMoves(null)}
                className="rounded-lg border border-slate-700 px-4 py-2 text-xs text-slate-300 cursor-pointer"
              >
                Cancel
              </button>
              <button
                onClick={runOrganize}
                disabled={orgBusy || orgMoves.length === 0}
                className="rounded-lg bg-amber-600 px-4 py-2 text-xs font-semibold text-white hover:bg-amber-500 disabled:opacity-50 cursor-pointer"
              >
                {orgBusy ? "Organizing..." : `Organize ${orgMoves.length} Model(s)`}
              </button>
            </div>
          </div>
        </ModalOverlay>
      )}

      {/* Xet Pointer Details & SHA-256 Modal */}
      {verifyUnit && (
        <XetPointerModal
          unit={verifyUnit}
          onClose={() => setVerifyUnit(null)}
          onVerified={load}
          notify={notify}
        />
      )}

      {/* Bulk SHA-256 Validation & Quarantine Modal */}
      {bulkModalTab && (
        <BulkVerifyModal
          units={filteredUnits}
          initialTab={bulkModalTab}
          onClose={() => setBulkModalTab(null)}
          onVaultChanged={load}
          notify={notify}
        />
      )}

      {/* Quick Pin Modal */}
      {mapModalUnit && (
        <ModalOverlay
          onClose={() => setMapModalUnit(null)}
          hasUnsavedChanges={Boolean(mapTarget.trim())}
          onSaveAndClose={saveQuickMap}
          saveLabel="Add Explicit Mapping"
        >
          <form
            onSubmit={submitQuickMap}
            className="w-full max-w-lg rounded-xl border border-slate-700 bg-slate-900 p-6 space-y-4 shadow-2xl"
          >
            <h3 className="text-base font-semibold text-white">
              Pin {mapModalUnit.is_bundle ? "Model Folder" : "Model File"}:{" "}
              <span className="text-indigo-300">{mapModalUnit.name}</span>
            </h3>
            <div className="space-y-1">
              <label className="text-xs text-slate-400">Associate App (optional)</label>
              <select
                value={mapAppId}
                onChange={(e) => {
                  setMapAppId(e.target.value);
                  const found = apps.find((a) => a.id === e.target.value);
                  if (found) setMapTarget(`${found.root_path}\\${mapModalUnit.name}`);
                }}
                className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-sm text-slate-200"
              >
                <option value="">(None / Absolute Target Path)</option>
                {apps.map((a) => (
                  <option key={a.id} value={a.id}>
                    {a.name} ({a.root_path})
                  </option>
                ))}
              </select>
            </div>
            <div className="space-y-1">
              <label className="text-xs text-slate-400">Destination Path</label>
              <PathInput
                value={mapTarget}
                onChange={setMapTarget}
                placeholder="D:\Apps\ComfyUI\models\..."
                mode={mapModalUnit.is_bundle ? "folder" : "file"}
              />
            </div>
            <div className="space-y-1">
              <label className="text-xs text-slate-400">Link Strategy</label>
              <select
                value={mapStrategy}
                onChange={(e) => setMapStrategy(e.target.value as LinkStrategy)}
                className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-sm text-slate-200"
              >
                <option value="auto">Auto (HardLink / SymLink / Junction)</option>
                <option value="junction">Directory Junction (folders, cross-drive, no admin)</option>
                <option value="hardlink">HardLink (same drive files)</option>
                <option value="symlink">Symbolic Link</option>
              </select>
            </div>
            <div className="flex justify-end gap-2 pt-2">
              <button
                type="button"
                onClick={() => setMapModalUnit(null)}
                className="rounded-lg border border-slate-700 px-4 py-2 text-xs text-slate-300 cursor-pointer"
              >
                Cancel
              </button>
              <button
                type="submit"
                className="rounded-lg bg-indigo-600 px-4 py-2 text-xs font-semibold text-white hover:bg-indigo-500 cursor-pointer"
              >
                Add Explicit Mapping
              </button>
            </div>
          </form>
        </ModalOverlay>
      )}
    </div>
  );
};
