import type {
  AdapterMetadata,
  AppProfile,
  BulkVerifyJobProgress,
  CentralizeItemResult,
  DiscoveredModel,
  DiscoveryReport,
  DoctorReport,
  DriveInfo,
  DriveOriginSummary,
  DriveSpaceProjection,
  ExplicitMapping,
  GraphStateResponse,
  HFRemoteWeightFile,
  HFRepoCandidate,
  IngestCandidate,
  IngestItemResult,
  LogEntry,
  MappingRule,
  QuarantinedModelItem,
  ReplaceJobProgress,
  RestorePoint,
  RestorePointDetails,
  RevertResult,
  SyncPlan,
  SyncResult,
  TaxonomyCatalog,
  UserSettings,
  VaultFacets,
  VaultFamilyGroup,
  VaultModelItem,
  VaultModelUnit,
  VaultOrganizeMove,
  VaultStats,
  VerificationReport,
  VerifyJobProgress,
} from "../types";

async function req<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await fetch(path, {
    headers: { "Content-Type": "application/json" },
    ...init,
  });
  if (!res.ok) {
    let msg = `${res.status} ${res.statusText}`;
    try {
      const body = await res.json();
      if (body?.detail) msg = String(body.detail);
    } catch {
      // ignore
    }
    throw new Error(msg);
  }
  return res.json() as Promise<T>;
}

export const api = {
  getSettings: () =>
    req<{ settings: UserSettings; active_vault_exists: boolean }>("/api/settings"),

  initVault: (root: string, create_categories = true) =>
    req("/api/vault/init", {
      method: "POST",
      body: JSON.stringify({ root, create_categories }),
    }),

  selectVault: (root: string) =>
    req("/api/vault/select", {
      method: "POST",
      body: JSON.stringify({ root }),
    }),

  getVaultStats: () =>
    req<{
      stats: VaultStats;
      last_sync_at: string | null;
      apps_count: number;
      enabled_apps_count: number;
      rules_count: number;
      mappings_count: number;
    }>("/api/vault/stats"),

  getVaultModels: () =>
    req<{ models: VaultModelItem[]; categories: Record<string, string> }>("/api/vault/models"),

  getVaultGrouped: () =>
    req<{
      families: VaultFamilyGroup[];
      units: VaultModelUnit[];
      unorganized_count: number;
      categories: Record<string, string>;
      facets: VaultFacets;
      quant_order: string[];
    }>("/api/vault/grouped"),

  getTaxonomy: () => req<TaxonomyCatalog>("/api/taxonomy"),

  searchHFRepos: (q: string, limit = 8, unitId?: string, probe = true) => {
    const params = new URLSearchParams({ q, limit: String(limit), probe: String(probe) });
    if (unitId) params.set("unit_id", unitId);
    return req<{ repos: HFRepoCandidate[] }>(`/api/verify/hf-search?${params.toString()}`);
  },

  verifyModel: (payload: {
    unit_id: string;
    repo_id?: string | null;
    revision?: string;
    compute_sha256?: boolean;
    auto_match?: boolean;
  }) =>
    req<VerificationReport>("/api/verify/model", {
      method: "POST",
      body: JSON.stringify(payload),
    }),

  startVerifyJob: (payload: {
    unit_id: string;
    repo_id?: string | null;
    revision?: string;
    compute_sha256?: boolean;
    auto_match?: boolean;
  }) =>
    req<{ job_id: string }>("/api/verify/start", {
      method: "POST",
      body: JSON.stringify(payload),
    }),

  getVerifyJob: <T = VerifyJobProgress>(jobId: string) =>
    req<T>(`/api/verify/jobs/${encodeURIComponent(jobId)}`),

  cancelVerifyJob: (jobId: string) =>
    req<{ job_id: string; cancelled: boolean }>(
      `/api/verify/jobs/${encodeURIComponent(jobId)}/cancel`,
      { method: "POST" }
    ),

  startBulkVerify: (payload: { unit_ids?: string[] | null; skip_verified?: boolean }) =>
    req<{ job_id: string; total: number }>("/api/verify/bulk/start", {
      method: "POST",
      body: JSON.stringify(payload),
    }),

  getBulkVerifyJob: (jobId: string) =>
    req<BulkVerifyJobProgress>(`/api/verify/jobs/${encodeURIComponent(jobId)}`),

  listQuarantine: () => req<{ items: QuarantinedModelItem[] }>("/api/verify/quarantine"),

  quarantineUnits: (unit_ids: string[], reasons?: Record<string, string>) =>
    req<{
      results: Array<{
        unit_id: string;
        model_name: string;
        quarantine_rel_path?: string;
        unlinked_count?: number;
        success: boolean;
        message: string;
      }>;
    }>("/api/verify/quarantine", {
      method: "POST",
      body: JSON.stringify({ unit_ids, reasons: reasons ?? {} }),
    }),

  restoreQuarantined: (quarantine_rel_path: string) =>
    req<{ restored: boolean; original_rel_path: string; abs_path: string }>(
      "/api/verify/quarantine/restore",
      {
        method: "POST",
        body: JSON.stringify({ quarantine_rel_path }),
      }
    ),

  deleteQuarantined: (quarantine_rel_path: string) =>
    req<{ deleted: boolean; quarantine_rel_path: string; freed_bytes: number }>(
      "/api/verify/quarantine/delete",
      {
        method: "POST",
        body: JSON.stringify({ quarantine_rel_path }),
      }
    ),

  getHFRepoFiles: (repo_id: string, revision = "main") =>
    req<{ repo_id: string; revision: string; files: HFRemoteWeightFile[] }>(
      `/api/verify/hf-tree?repo_id=${encodeURIComponent(repo_id)}&revision=${encodeURIComponent(revision)}`
    ),

  startReplaceFromHF: (payload: {
    unit_id: string;
    repo_id: string;
    remote_paths: string[];
    revision?: string;
    keep_original_filename?: boolean;
  }) =>
    req<{ job_id: string }>("/api/verify/replace/start", {
      method: "POST",
      body: JSON.stringify(payload),
    }),

  getReplaceJob: (jobId: string) =>
    req<ReplaceJobProgress>(`/api/verify/jobs/${encodeURIComponent(jobId)}`),

  startQuarantineVerify: (payload: {
    quarantine_rel_path: string;
    repo_id?: string | null;
    revision?: string;
    compute_sha256?: boolean;
    auto_match?: boolean;
  }) =>
    req<{ job_id: string }>("/api/verify/quarantine/verify", {
      method: "POST",
      body: JSON.stringify(payload),
    }),

  hashFile: (path: string) =>
    req<{ path: string; size_bytes: number; sha256: string }>("/api/verify/hash-file", {
      method: "POST",
      body: JSON.stringify({ path }),
    }),

  getGraphState: () => req<GraphStateResponse>("/api/graph/state"),

  connectGraphEdge: (payload: {
    model_id: string;
    app_id: string;
    slot_id: string;
    scope_level?: "family" | "version" | "variant" | "quant";
    auto_sync?: boolean;
  }) =>
    req<{
      scope_level: string;
      model_count: number;
      target_path: string;
      synced: boolean;
    }>("/api/graph/connect", {
      method: "POST",
      body: JSON.stringify(payload),
    }),

  disconnectGraphEdge: (
    payload: { mapping_id?: string | null; mapping_ids?: string[]; prune_link?: boolean }
  ) =>
    req<{ deleted_count: number; target_path: string; removed_count: number }>(
      "/api/graph/disconnect",
      {
        method: "POST",
        body: JSON.stringify(payload),
      }
    ),

  getLogs: (since_id = 0, level = "ALL", limit = 400) =>
    req<{
      entries: LogEntry[];
      last_id: number;
      verbose: boolean;
      log_file: string;
    }>(`/api/logs?since_id=${since_id}&level=${encodeURIComponent(level)}&limit=${limit}`),

  setVerboseLogging: (verbose: boolean) =>
    req<{ verbose: boolean }>("/api/logs/verbose", {
      method: "POST",
      body: JSON.stringify({ verbose }),
    }),

  clearLogs: () => req("/api/logs/clear", { method: "POST" }),

  planVaultOrganize: () => req<{ moves: VaultOrganizeMove[] }>("/api/vault/organize/plan"),

  executeVaultOrganize: (unit_ids?: string[] | null) =>
    req<{ results: Array<{ name: string; success: boolean; message: string }> }>(
      "/api/vault/organize/execute",
      {
        method: "POST",
        body: JSON.stringify({ unit_ids: unit_ids ?? null }),
      }
    ),

  getDiscoveryDrives: () =>
    req<{ vault_root: string; vault_drive: string; drives: DriveInfo[] }>("/api/discovery/drives"),

  scanComputer: (payload: {
    mode: "smart" | "drives" | "custom";
    drives?: string[];
    custom_dirs?: string[];
    min_size_mb?: number;
  }) =>
    req<DiscoveryReport>("/api/discovery/scan", {
      method: "POST",
      body: JSON.stringify(payload),
    }),

  projectDiscovery: (items: DiscoveredModel[]) =>
    req<{
      origins: DriveOriginSummary[];
      projections: DriveSpaceProjection[];
      summary: DiscoveryReport["summary"];
    }>("/api/discovery/project", {
      method: "POST",
      body: JSON.stringify({ items }),
    }),

  centralizeModels: (
    items: Array<{
      path: string;
      is_bundle: boolean;
      vault_category: string;
      target_rel_path: string;
      action: string;
      duplicate_of?: string | null;
    }>
  ) =>
    req<{ results: CentralizeItemResult[] }>("/api/discovery/centralize", {
      method: "POST",
      body: JSON.stringify({ items }),
    }),

  getManifestYaml: () => req<{ yaml: string }>("/api/manifest/yaml"),

  setReadOnly: (readonly: boolean, path?: string) =>
    req("/api/vault/readonly", {
      method: "POST",
      body: JSON.stringify({ readonly, path: path ?? null }),
    }),

  getAdapters: () => req<{ adapters: AdapterMetadata[] }>("/api/adapters"),

  getApps: () => req<{ apps: AppProfile[] }>("/api/apps"),

  createApp: (payload: {
    name: string;
    adapter: string;
    root_path: string;
    options?: Record<string, unknown>;
    add_default_rules?: boolean;
  }) => req("/api/apps", { method: "POST", body: JSON.stringify(payload) }),

  updateApp: (appId: string, payload: Record<string, unknown>) =>
    req(`/api/apps/${appId}`, { method: "PUT", body: JSON.stringify(payload) }),

  deleteApp: (appId: string) =>
    req(`/api/apps/${appId}`, { method: "DELETE" }),

  ollamaImport: (appId: string, gguf_path: string, model_name: string, execute = false) =>
    req<{
      model_name: string;
      modelfile_path: string;
      modelfile_content: string;
      command: string;
      executed: boolean;
      success: boolean;
      output: string;
    }>(`/api/apps/${appId}/ollama/import`, {
      method: "POST",
      body: JSON.stringify({ gguf_path, model_name, execute }),
    }),

  ollamaAdoptBlob: (appId: string, blob_path: string, suggested_filename: string) =>
    req<{ result: IngestItemResult }>(`/api/apps/${appId}/ollama/adopt-blob`, {
      method: "POST",
      body: JSON.stringify({ blob_path, suggested_filename, app_id: appId }),
    }),

  getRules: () => req<{ rules: MappingRule[] }>("/api/rules"),
  createRule: (payload: Omit<MappingRule, "id">) =>
    req("/api/rules", { method: "POST", body: JSON.stringify(payload) }),
  updateRule: (id: string, payload: Omit<MappingRule, "id">) =>
    req(`/api/rules/${id}`, { method: "PUT", body: JSON.stringify(payload) }),
  deleteRule: (id: string) => req(`/api/rules/${id}`, { method: "DELETE" }),

  getMappings: () => req<{ mappings: ExplicitMapping[] }>("/api/mappings"),
  createMapping: (payload: Omit<ExplicitMapping, "id">) =>
    req("/api/mappings", { method: "POST", body: JSON.stringify(payload) }),
  deleteMapping: (id: string) => req(`/api/mappings/${id}`, { method: "DELETE" }),

  planSync: (app_id?: string | null, include_prune = true) =>
    req<SyncPlan>("/api/sync/plan", {
      method: "POST",
      body: JSON.stringify({ app_id: app_id ?? null, include_prune }),
    }),

  executeSync: (opts: {
    app_id?: string | null;
    dry_run?: boolean;
    prune?: boolean;
    replace_conflicts?: boolean;
  }) =>
    req<{ plan: SyncPlan; result: SyncResult }>("/api/sync/execute", {
      method: "POST",
      body: JSON.stringify(opts),
    }),

  scanIngest: (scan_dir: string, app_id?: string | null) =>
    req<{ candidates: IngestCandidate[]; categories: string[] }>("/api/ingest/scan", {
      method: "POST",
      body: JSON.stringify({ scan_dir, app_id: app_id ?? null }),
    }),

  executeIngest: (
    items: Array<{
      source_path: string;
      vault_category: string;
      app_id?: string | null;
      link_back: boolean;
      record_mapping: boolean;
    }>
  ) =>
    req<{ results: IngestItemResult[] }>("/api/ingest/execute", {
      method: "POST",
      body: JSON.stringify({ items }),
    }),

  getDoctor: () => req<DoctorReport>("/api/doctor"),

  getRestorePoints: () => req<{ restore_points: RestorePoint[] }>("/api/restore-points"),

  createRestorePoint: (label: string) =>
    req<{ restore_point: RestorePoint }>("/api/restore-points", {
      method: "POST",
      body: JSON.stringify({ label }),
    }),

  getRestorePointDetails: (id: string) =>
    req<RestorePointDetails>(`/api/restore-points/${id}`),

  revertRestorePoint: (id: string, dry_run = false) =>
    req<RevertResult>(`/api/restore-points/${id}/revert`, {
      method: "POST",
      body: JSON.stringify({ dry_run }),
    }),

  deleteRestorePoint: (id: string) =>
    req(`/api/restore-points/${id}`, { method: "DELETE" }),

  setEnvVar: (name: string, value: string) =>
    req("/api/system/set-env", {
      method: "POST",
      body: JSON.stringify({ name, value }),
    }),

  openExplorer: async (path: string) => {
    if (window.pywebview?.api?.open_explorer) {
      await window.pywebview.api.open_explorer(path);
      return;
    }
    await req("/api/system/open-explorer", {
      method: "POST",
      body: JSON.stringify({ path }),
    });
  },

  openDevSettings: async () => {
    if (window.pywebview?.api?.open_dev_settings) {
      await window.pywebview.api.open_dev_settings();
      return;
    }
    await req("/api/system/open-dev-settings", { method: "POST" });
  },

  pickFolder: async (title = "Select Folder", initialDir = ""): Promise<string | null> => {
    if (window.pywebview?.api?.pick_folder) {
      return window.pywebview.api.pick_folder(title, initialDir);
    }
    return null;
  },

  pickFile: async (title = "Select File", initialDir = ""): Promise<string | null> => {
    if (window.pywebview?.api?.pick_file) {
      return window.pywebview.api.pick_file(title, initialDir);
    }
    return null;
  },
};

export function formatBytes(bytes: number): string {
  if (!bytes || bytes <= 0) return "0 B";
  const units = ["B", "KB", "MB", "GB", "TB"];
  let val = bytes;
  let i = 0;
  while (val >= 1024 && i < units.length - 1) {
    val /= 1024;
    i++;
  }
  return i === 0 ? `${Math.round(val)} B` : `${val.toFixed(2)} ${units[i]}`;
}
