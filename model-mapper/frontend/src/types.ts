export type LinkStrategy = "auto" | "hardlink" | "symlink" | "junction";
export type RuleMode = "files" | "folder_junction";
export type AdapterType =
  | "comfyui"
  | "lmstudio"
  | "llamacpp"
  | "ollama"
  | "huggingface"
  | "sd_webui"
  | "vllm"
  | "sglang"
  | "oobabooga"
  | "koboldcpp"
  | "jan"
  | "gpt4all"
  | "invokeai"
  | "fooocus"
  | "tabbyapi"
  | "docker_mr"
  | "unsloth"
  | "mlx_lm"
  | "custom";

export interface UserSettings {
  active_vault: string | null;
  recent_vaults: string[];
  window_width: number;
  window_height: number;
}

export interface VaultStats {
  vault_root: string;
  drive: string;
  filesystem: string;
  total_models: number;
  total_files: number;
  physical_bytes: number;
  virtual_mapped_bytes: number;
  saved_bytes: number;
  reclaimed_bytes: number;
  duplication_avoided_bytes: number;
  deduplicated_count: number;
  linked_footprint_bytes: number;
  active_links: number;
  broken_links: number;
  unprotected_count: number;
  unorganized_count: number;
  category_counts: Record<string, number>;
  category_bytes: Record<string, number>;
}

export interface VaultModelItem {
  rel_path: string;
  abs_path: string;
  name: string;
  extension: string;
  category: string;
  size_bytes: number;
  modified_at: string;
  is_readonly: boolean;
  file_index: string | null;
  mapped_targets: Array<{
    target: string;
    link_kind: string;
    app_id: string | null;
    owner_id: string;
  }>;
}

export interface VaultModelUnit {
  id: string;
  name: string;
  rel_path: string;
  abs_path: string;
  is_bundle: boolean;
  model_format: string;
  category: string;
  suggested_category: string;
  needs_organization: boolean;
  organized_rel_path: string;
  family: string;
  model_version: string;
  variant_group: string;
  variant: string;
  param_size: string;
  quant: string;
  quant_canonical: string;
  quant_rank: number;
  quant_source: string;
  architecture: string;
  task: string;
  task_label: string;
  task_domain: string;
  libraries: string[];
  model_tree: string;
  base_model: string;
  license: string;
  languages: string[];
  misc_tags: string[];
  compatible_apps: string[];
  size_bytes: number;
  shard_count: number;
  file_count: number;
  is_readonly: boolean;
  all_readonly: boolean;
  modified_at: string;
  mapped_targets: Array<{
    target: string;
    link_kind: string;
    app_id: string | null;
    owner_id: string;
  }>;
  verification_status?: string;
  verified_repo_id?: string;
  verified_at?: string;
  files: VaultModelItem[];
}

export interface HFRepoCandidate {
  repo_id: string;
  downloads: number;
  likes: number;
  pipeline_tag: string;
  library_name: string;
  matched_files?: number;
  exact_size_matches?: number;
  match_reason?: string;
}

export interface VerifyJobProgress {
  job_id: string;
  status: "running" | "done" | "error";
  stage: "resolving_repo" | "fetching_pointers" | "matching_files" | "hashing" | "comparing" | "done" | "error" | string;
  stage_index: number;
  total_stages: number;
  stage_label: string;
  detail: string;
  current_file: string;
  files_done: number;
  files_total: number;
  bytes_done: number;
  bytes_total: number;
  speed_bps: number;
  cached_hits: number;
  percent: number;
  repo_id: string;
  compute_sha256?: boolean;
  report: VerificationReport | null;
  error: string;
}

export interface BulkVerifyRow {
  unit_id: string;
  model_name: string;
  rel_path?: string;
  abs_path?: string;
  family?: string;
  variant_group?: string;
  quant?: string;
  is_bundle?: boolean;
  size_bytes: number;
  repo_id: string;
  status: string;
  matched_count?: number;
  mismatch_count?: number;
  unmatched_count?: number;
  missing_remote_count?: number;
  candidate_repos?: HFRepoCandidate[];
  reason: string;
}

export interface BulkVerifyJobProgress {
  job_id: string;
  kind: "bulk";
  status: "running" | "done" | "error";
  cancelled: boolean;
  stage: string;
  stage_index: number;
  total_stages: number;
  stage_label: string;
  detail: string;
  current_model: string;
  current_unit_id: string;
  current_file: string;
  models_done: number;
  models_total: number;
  bytes_done: number;
  bytes_total: number;
  speed_bps: number;
  percent: number;
  passed: BulkVerifyRow[];
  failed: BulkVerifyRow[];
  skipped: BulkVerifyRow[];
  error: string;
}

export interface QuarantinedModelItem {
  unit_id: string;
  model_name: string;
  original_rel_path: string;
  quarantine_rel_path: string;
  replaced_by_rel_path?: string;
  replaced_from_repo?: string;
  abs_path: string;
  is_bundle: boolean;
  size_bytes: number;
  family: string;
  variant_group: string;
  quant: string;
  reason: string;
  quarantined_at: string;
}

export interface HFRemoteWeightFile {
  path: string;
  filename: string;
  size: number;
  lfs_sha256: string;
  xet_hash: string;
  oid: string;
  pointer_size: number;
  blob_url: string;
  resolve_url: string;
}

export interface ReplaceJobProgress {
  job_id: string;
  kind: "replace";
  status: "running" | "done" | "error";
  cancelled: boolean;
  stage: string;
  stage_index: number;
  total_stages: number;
  stage_label: string;
  detail: string;
  current_file: string;
  files_done: number;
  files_total: number;
  bytes_done: number;
  bytes_total: number;
  speed_bps: number;
  percent: number;
  repo_id: string;
  result: {
    success: boolean;
    repo_id: string;
    revision: string;
    new_rel_path: string;
    new_abs_path: string;
    quarantine_rel_path: string;
    relinked_count: number;
    sha256: string;
    bytes_downloaded: number;
  } | null;
  error: string;
}

export interface FileVerificationEntry {
  filename: string;
  rel_path: string;
  abs_path: string;
  local_size: number;
  local_sha256: string;
  remote_path: string;
  remote_size: number;
  remote_sha256: string;
  remote_xet_hash: string;
  remote_oid: string;
  remote_pointer_size: number;
  remote_blob_url: string;
  status:
    | "verified"
    | "mismatch"
    | "size_mismatch"
    | "size_match"
    | "unmatched_local"
    | "missing_remote"
    | "unhashed"
    | string;
  message: string;
}

export interface VerificationReport {
  unit_id: string;
  model_name: string;
  repo_id: string;
  revision: string;
  overall_status: string;
  verified_at: string;
  matched_count: number;
  mismatch_count: number;
  unmatched_count: number;
  missing_remote_count: number;
  files: FileVerificationEntry[];
  candidate_repos: HFRepoCandidate[];
  error: string;
}

export interface GraphAppSlot {
  id: string;
  label: string;
  subpath: string;
  accepts: string[];
}

export interface GraphAppNodeData {
  id: string;
  name: string;
  adapter: string;
  root_path: string;
  enabled: boolean;
  slots: GraphAppSlot[];
}

export interface GraphEdgeRecord {
  id: string;
  mapping_id: string | null;
  mapping_ids: string[];
  graph_group_id: string | null;
  source_node_id: string;
  source_scope_level: "family" | "version" | "variant" | "quant" | string;
  source_model_id: string;
  family: string;
  model_version: string;
  variant_group: string;
  target_app_id: string;
  target_slot_id: string;
  source_path: string;
  target_path: string;
  link_kind: string;
  is_synced: boolean;
  synced_count: number;
  model_count: number;
  nlink: number;
  origin: "explicit" | "explicit_group" | "rule" | string;
}

export interface GraphStateResponse {
  vault_root: string;
  families: VaultFamilyGroup[];
  models: VaultModelUnit[];
  apps: GraphAppNodeData[];
  edges: GraphEdgeRecord[];
}

export interface VaultVariantBucket {
  variant_group: string;
  total_size_bytes: number;
  quant_count: number;
  quants: string[];
  quant_canonicals: string[];
  libraries: string[];
  items: VaultModelUnit[];
}

export interface VaultVersionGroup {
  model_version: string;
  total_size_bytes: number;
  variant_count: number;
  item_count: number;
  quants: string[];
  quant_canonicals: string[];
  libraries: string[];
  variant_groups: VaultVariantBucket[];
}

export interface VaultFamilyGroup {
  family: string;
  total_size_bytes: number;
  variant_count: number;
  version_count: number;
  categories: string[];
  quants: string[];
  quant_canonicals: string[];
  tasks: string[];
  task_domains: string[];
  libraries: string[];
  versions: VaultVersionGroup[];
  variants: VaultModelUnit[];
}

export interface VaultFacets {
  tasks: string[];
  task_domains: string[];
  libraries: string[];
  model_trees: string[];
  licenses: string[];
  languages: string[];
  misc_tags: string[];
  compatible_apps: string[];
  quants: string[];
  quant_canonicals?: string[];
}

export interface TaxonomyCatalog {
  task_domains: Record<
    string,
    {
      color: string;
      tasks: Array<[string, string]>;
    }
  >;
  libraries: string[];
  model_tree: string[];
  misc_tags: string[];
  apps: string[];
  languages: string[];
}

export interface LogEntry {
  id: number;
  timestamp: string;
  level: "DEBUG" | "INFO" | "WARNING" | "ERROR" | "CRITICAL" | string;
  logger: string;
  message: string;
}

export interface VaultOrganizeMove {
  unit_id: string;
  name: string;
  family: string;
  quant: string;
  is_bundle: boolean;
  size_bytes: number;
  current_rel: string;
  target_rel: string;
  current_abs: string;
  target_abs: string;
  category: string;
}

export interface DriveInfo {
  drive: string;
  root: string;
  label: string;
  filesystem: string;
  total_bytes: number;
  used_bytes: number;
  free_bytes: number;
  used_pct: number;
  is_vault_drive: boolean;
}

export interface DiscoveredModel {
  id: string;
  path: string;
  name: string;
  drive: string;
  is_bundle: boolean;
  model_format: string;
  shard_count: number;
  size_bytes: number;
  family: string;
  model_version: string;
  variant_group: string;
  variant: string;
  param_size: string;
  quant: string;
  quant_canonical: string;
  quant_rank: number;
  quant_source: string;
  architecture: string;
  task: string;
  task_label: string;
  task_domain: string;
  libraries: string[];
  model_tree: string;
  license: string;
  languages: string[];
  misc_tags: string[];
  compatible_apps: string[];
  suggested_category: string;
  suggested_vault_rel: string;
  review_status: "new" | "duplicate_vault" | "duplicate_scan" | "already_linked";
  duplicate_of: string | null;
  fingerprint: string;
  source_hint: string;
  detected_app_name: string;
  detected_app_adapter: string;
  detected_app_root: string;
  selected_action: "pull_and_link" | "move_only" | "skip";
}

export interface DiscoveredApp {
  adapter: string;
  name: string;
  root_path: string;
  drive: string;
  reason: string;
  model_count: number;
  total_bytes: number;
  already_configured: boolean;
}

export interface DriveOriginSummary {
  drive: string;
  model_count: number;
  duplicate_count: number;
  total_bytes: number;
  unique_bytes: number;
  duplicate_bytes: number;
}

export interface DriveSpaceProjection {
  drive: string;
  label: string;
  is_vault_drive: boolean;
  total_bytes: number;
  used_before: number;
  free_before: number;
  used_after: number;
  free_after: number;
  delta_bytes: number;
  freed_bytes: number;
  incoming_bytes: number;
  used_before_pct: number;
  used_after_pct: number;
  will_overflow: boolean;
}

export interface DiscoveryReport {
  vault_root: string;
  vault_drive: string;
  scanned_paths: string[];
  drives: DriveInfo[];
  items: DiscoveredModel[];
  discovered_apps: DiscoveredApp[];
  origins: DriveOriginSummary[];
  projections: DriveSpaceProjection[];
  summary: {
    total_discovered: number;
    new_count: number;
    duplicate_count: number;
    already_linked_count: number;
    approved_count: number;
    total_discovered_bytes: number;
    duplicate_reclaimable_bytes: number;
    net_vault_addition_bytes: number;
    total_freed_other_drives_bytes: number;
    vault_overflow: boolean;
  };
  categories: string[];
}

export interface CentralizeItemResult {
  source_path: string;
  vault_path: string;
  is_bundle: boolean;
  deduplicated: boolean;
  linked_back: boolean;
  link_kind: string;
  freed_bytes: number;
  success: boolean;
  message: string;
}

export interface AdapterMetadata {
  type: AdapterType;
  display_name: string;
  description: string;
  category: string;
  default_options: Record<string, unknown>;
  detected_paths: string[];
}

export interface AppProfile {
  id: string;
  name: string;
  adapter: AdapterType;
  root_path: string;
  enabled: boolean;
  strategy_override: LinkStrategy | null;
  options: Record<string, unknown>;
  adapter_display_name?: string;
  adapter_category?: string;
  status?: Record<string, unknown>;
}

export interface MappingRule {
  id: string;
  name: string;
  app_id: string;
  source_category: string;
  source_subpath: string;
  glob: string;
  exclude_globs: string[];
  mode: RuleMode;
  target_subpath: string;
  flatten: boolean;
  link_mode: LinkStrategy;
  enabled: boolean;
}

export interface ExplicitMapping {
  id: string;
  app_id: string | null;
  source: string;
  target: string;
  link_mode: LinkStrategy;
  enabled: boolean;
  note: string;
}

export interface PlanAction {
  id: string;
  action: string;
  source: string;
  target: string;
  app_id: string | null;
  owner_id: string;
  link_kind: string;
  reason: string;
  size_bytes: number;
  config_preview: string | null;
  env_name: string | null;
  env_value: string | null;
}

export interface SyncPlan {
  vault_root: string;
  generated_at: string;
  actions: PlanAction[];
  summary: Record<string, number>;
}

export interface ActionResult {
  action_id: string;
  action: string;
  target: string;
  success: boolean;
  message: string;
}

export interface SyncResult {
  executed_at: string;
  dry_run: boolean;
  restore_point_id?: string | null;
  results: ActionResult[];
  succeeded: number;
  failed: number;
  skipped: number;
}

export interface RestorePoint {
  id: string;
  created_at: string;
  label: string;
  trigger: "sync" | "organize" | "centralize" | "env" | "manual" | string;
  vault_root: string;
  has_manifest_backup: boolean;
  has_state_backup: boolean;
  config_backups: Array<{
    target_path: string;
    existed_before: boolean;
    backup_filename: string | null;
    app_id: string | null;
  }>;
  env_backups: Array<{
    name: string;
    previous_value: string | null;
    new_value: string | null;
  }>;
  undo_ops: Array<{
    op: string;
    target: string;
    source: string;
    link_kind: string;
    is_bundle: boolean;
    note: string;
  }>;
  reverted_at: string | null;
}

export interface RestorePointDetails {
  restore_point: RestorePoint;
  config_previews: Array<{
    target_path: string;
    existed_before: boolean;
    before_content: string | null;
    current_content: string | null;
  }>;
}

export interface RevertResult {
  restore_point_id: string;
  label: string;
  dry_run: boolean;
  actions: Array<{
    kind: string;
    target: string;
    success: boolean;
    message: string;
  }>;
  succeeded: number;
  failed: number;
}

export interface IngestCandidate {
  path: string;
  name: string;
  extension: string;
  size_bytes: number;
  suggested_category: string;
  suggested_vault_rel: string;
  app_id: string | null;
  duplicate_of: string | null;
  quick_hash: string | null;
}

export interface IngestItemResult {
  source_path: string;
  vault_path: string;
  deduplicated: boolean;
  linked_back: boolean;
  link_kind: string;
  success: boolean;
  message: string;
}

export interface DiagnosticCheck {
  id: string;
  title: string;
  status: "ok" | "warning" | "error" | "info";
  summary: string;
  details: string;
  action_hint: string;
  meta: Record<string, unknown>;
}

export interface DoctorReport {
  developer_mode: boolean;
  is_admin: boolean;
  can_create_symlinks: boolean;
  vault_root: string | null;
  vault_drive: string;
  vault_filesystem: string;
  hf_home: string | null;
  ollama_models: string | null;
  checks: DiagnosticCheck[];
  broken_links: Array<Record<string, string>>;
  drifted_links: Array<Record<string, string>>;
  unprotected_files: string[];
}

declare global {
  interface Window {
    pywebview?: {
      api?: {
        pick_folder: (title?: string, initialDir?: string) => Promise<string | null>;
        pick_file: (title?: string, initialDir?: string) => Promise<string | null>;
        open_explorer: (path: string) => Promise<boolean>;
        open_dev_settings: () => Promise<boolean>;
      };
    };
  }
}
