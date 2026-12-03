import type { Assignment, AssignmentState, LockInfo, PhotoPermissions } from "./authTypes";

export type FieldState = "unset" | "legible" | "partially_legible" | "unreadable" | "not_present";
export type Calendar = "hijri" | "gregorian" | "hebrew" | "unknown";
export type Language = "unset" | "arabic" | "hebrew" | "mixed" | "unknown";
export type Status = "pending" | "in_progress" | "verified";

export interface FieldValue {
  value: string;
  state: FieldState;
}

export interface DateFieldValue extends FieldValue {
  calendar: Calendar;
}

export type DateRole = "birth" | "death" | "other";

/** A further date on the stone, e.g. the death date repeated in a second calendar. */
export interface AdditionalDate {
  role: DateRole;
  calendar: Calendar;
  value: string;
  state: "legible" | "partially_legible" | "unreadable";
}

export interface AnnotationFields {
  language: Language;
  full_name: FieldValue;
  birth_date: DateFieldValue;
  death_date: DateFieldValue;
  inscription: FieldValue;
  grave_id: FieldValue;
  additional_dates: AdditionalDate[];
  notes: string;
}

export type FieldKey = "full_name" | "birth_date" | "death_date" | "inscription" | "grave_id";

export interface Annotation extends AnnotationFields {
  photo_id: number;
  status: Status;
  annotator: string | null;
  version: number;
  created_at: string;
  updated_at: string;
  verified_at: string | null;
  verified_by?: string | null;
}

export interface PhotoSummary {
  id: number;
  legacy_records: number;
  ai_draft?: boolean;
  assignment_status?: AssignmentState | null;
  assignee?: string | null;
  file_name: string;
  relative_path: string;
  status: Status;
  language: Language;
  cemetery_id: number | null;
  cemetery: string | null;
  edit_kind: "original" | "edited" | null;
  full_name: string;
  width: number | null;
  height: number | null;
  updated_at: string;
  position: number;
}

export interface Neighbors {
  prev_id: number | null;
  next_id: number | null;
  next_unverified_id: number | null;
  position: number;
  total: number;
}

export interface PhotoDetail {
  id: number;
  sha256: string;
  file_name: string;
  original_path: string;
  relative_path: string;
  source_folder: string;
  file_size: number;
  format: string;
  width: number | null;
  height: number | null;
  captured_at: string | null;
  imported_at: string;
  file_available: boolean;
  cemetery_id: number | null;
  cemetery: string | null;
  edit_kind: "original" | "edited" | null;
  sources: { path: string; file_name: string; cemetery_name: string | null; first_seen_at: string; available: boolean }[];
  counterparts: { id: number; file_name: string; edit_kind: string; status: Status }[];
  annotation: Annotation;
  neighbors: Neighbors;
  assignment?: Assignment | null;
  lock?: LockInfo | null;
  permissions?: PhotoPermissions | null;
  /** Set when an automatic AI draft was written into this annotation (staff only). */
  ai_draft?: { model: string; provider: string; created_at: string; fields: string[]; prediction_id: number; warnings: string[] } | null;
}

export interface ImportResult {
  folder: string;
  scanned: number;
  added: number;
  relocated: number;
  duplicates: number;
  skipped_new: number;
  excluded: number;
  cemeteries_assigned: number;
  sources_recorded: number;
  unsupported: number;
  errors: { file: string; error: string }[];
  total_photos: number;
}

export interface Dashboard {
  total: number;
  counts: Record<Status, number>;
  percent_verified: number;
  field_states: Record<FieldKey, Partial<Record<FieldState, number>>>;
  recent: { id: number; file_name: string; status: Status; full_name: string; updated_at: string }[];
  verified_per_day: { day: string; n: number }[];
  next_photo_id: number | null;
  languages: Partial<Record<Language, number>>;
  by_cemetery: { id: number; name: string | null; total: number; verified: number; in_progress: number }[];
  legacy: LegacySummary;
}

// --- Legacy ground truth (an external, unverified file; never ground truth until a human decides) ------
export type LegacyDecision = "accepted" | "edited" | "rejected" | "reset";
export type LegacyTarget = "full_name" | "birth_date" | "death_date" | "inscription" | "grave_id" | "additional_dates" | "notes";
export type LegacyFieldClass = "name" | "date" | "stone_text_candidate" | "plot" | "visual" | "biographical" | "statement" | "other";

export interface LegacyFlag {
  code: string;
  severity: "contradiction" | "warning" | "info";
  message: string;
  keys: string[];
}
export interface LegacyField {
  id: number;
  order: number;
  key: string;
  value: string | null;
  cls: LegacyFieldClass;
}
export interface LegacyRecord {
  id: number;
  image_line: number;
  gt_line: number | null;
  gt_image_path: string;
  gt_file_name: string;
  match_tier: string;
  raw_text: string | null;
  fields: LegacyField[];
  flags: LegacyFlag[];
}
export interface LegacyItem {
  key: string;
  record_id: number;
  label: string;
  value: string;
  calendar: Calendar;
  targets: LegacyTarget[];
  default_target: LegacyTarget;
  field_ids: number[];
  source_keys: string[];
  cls: LegacyFieldClass;
  flags: LegacyFlag[];
  requires_edit: boolean;
  other_values: { record_id: number; value: string | null }[];
  decision: {
    decision: Exclude<LegacyDecision, "reset">;
    target: LegacyTarget | null;
    created_at: string;
    applied: unknown;
    annotation_version: number | null;
  } | null;
}
export interface LegacyPanelData {
  photo_id: number;
  has_legacy: boolean;
  protected: boolean;
  protected_reason?: string;
  split: "train" | "test";
  record_count: number;
  batch: { batch_id: number; source_name: string; source_sha256: string; imported_at: string } | null;
  records: LegacyRecord[];
  items: LegacyItem[];
  conflicts: { key: string; values: { record_id: number; value: string | null }[] }[];
  siblings: { id: number; gt_image_path: string; identical_to_a_record: boolean }[];
}
export interface LegacyReviewBody {
  item_key: string;
  decision: LegacyDecision;
  target?: LegacyTarget | null;
  value?: Record<string, unknown> | null;
  expected_version?: number | null;
  replace?: boolean;
}
export interface LegacySummary {
  imported: boolean;
  photos_total: number;
  photos_with: number;
  photos_without: number;
  coverage_percent: number;
  batch?: { batch_id: number; source_name: string; imported_at: string };
  records?: number;
  records_matched?: number;
  records_unmatched?: number;
  fields?: number;
  photos_with_multiple_records?: number;
  records_with_contradictions?: number;
  photos_with_contradictions?: number;
  protected_photos?: number;
  decisions?: { accepted: number; edited: number; rejected: number };
  by_cemetery?: { name: string; total: number; with_legacy: number }[];
}

export interface Cemetery {
  id: number;
  name: string | null;
  photos: number;
  verified?: number;
  in_progress?: number;
  arabic?: number;
  hebrew?: number;
  mixed?: number;
}

export interface InventoryGroup {
  files: number;
  photos: number;
  non_photo_files: number;
  bytes: number;
  photo_bytes: number;
  formats: Record<string, number>;
  non_photo_formats: Record<string, number>;
  unique_photos: number;
  duplicate_copies: number;
  already_in_library: number;
  new_photos: number;
  edited_variants: number;
  excluded: boolean;
}

export interface Exclusion {
  path: string;
  reason: string | null;
  created_at: string;
}

export interface InventoryReport {
  scan_id: number;
  root: string;
  scanned_at: string;
  totals: {
    files: number;
    photos: number;
    unique_photos: number;
    duplicate_copies: number;
    non_photo_files: number;
    bytes: number;
    formats: Record<string, number>;
    non_photo_formats: Record<string, number>;
    already_in_library: number;
    new_photos: number;
    iphone_pairs: number;
    cemeteries: number;
    excluded_photos: number;
    importable_new_photos: number;
  };
  notes: Record<string, string>;
  cemeteries: (InventoryGroup & { name: string; folders: string[]; iphone_pairs: number })[];
  folders: (InventoryGroup & { folder: string; cemetery: string; path: string })[];
  duplicate_groups: { sha256: string; files: string[]; different_names: boolean; in_library: boolean }[];
  iphone_pairs: { cemetery: string; folder: string; base: string; original: string; edited: string }[];
  errors: { file: string; error: string }[];
}

export interface PhotoFilter {
  cemetery?: number | null;
  language?: Language | null;
}

export interface ImportRequest {
  folder: string;
  recursive: boolean;
  cemetery_mode: "folder" | "fixed" | "none";
  cemetery_name?: string | null;
  only_folders?: string[] | null;
  link_existing_only?: boolean;
}

// --- AI predictions (never ground truth until a human accepts a value) -------------------
export interface PredictedField {
  value: string | null;
  state: FieldState;
  calendar?: Calendar;
  source?: string;
}

export interface PredictedDate {
  role: DateRole;
  calendar: Calendar;
  value: string | null;
  state: FieldState;
}

export interface ExtractionFields {
  language: { value: Exclude<Language, "unset"> };
  full_name: PredictedField;
  inscription: PredictedField;
  birth_date: PredictedField;
  death_date: PredictedField;
  dates: PredictedDate[];
  warnings: string[];
  /** Plain-OCR benchmark models (Qari, Qwen3-VL): only an inscription, without a state. */
  text_only?: boolean;
}

export type ReviewTarget = "language" | "full_name" | "birth_date" | "death_date" | "inscription" | "additional_dates";
export type ReviewDecision = "accepted" | "rejected" | "corrected";

export interface PredictionReview {
  id: number;
  source: string;
  target: ReviewTarget;
  decision: ReviewDecision;
  applied: unknown;
  annotation_version: number;
  created_at: string;
}

export interface PredictionStats {
  image_sent_px?: [number, number];
  prompt_tokens?: number;
  generated_tokens?: number;
  prompt_seconds?: number;
  generation_seconds?: number;
  prompt_tokens_per_s?: number;
  generation_tokens_per_s?: number;
  inference_seconds?: number;
  model_load_seconds?: number;
  engine_peak_working_set_gb?: number;
  engine_private_gb?: number;
  threads?: number;
}

export interface Prediction {
  id: number;
  provider: string;
  model: string;
  prompt_version: string | null;
  fields: ExtractionFields | null;
  raw_response: string | null;
  error: string | null;
  created_at: string;
  params: Record<string, unknown> | null;
  stats: PredictionStats | null;
  duration_ms: number | null;
  reviews: PredictionReview[];
}

export interface AiJob {
  id: string;
  photo_id: number;
  provider: string;
  status: "queued" | "running" | "done" | "error" | "cancelled";
  phase: string;
  phase_label: string;
  progress: number | null;
  eta_seconds: number | null;
  elapsed_seconds: number;
  prompt_tokens: number | null;
  generated_tokens: number;
  prediction_id: number | null;
  cached: boolean;
  error: string | null;
  options: { max_side?: number };
}

export interface EngineMemory {
  working_set_gb: number;
  peak_working_set_gb: number;
  private_gb: number;
}

export interface AiStatus {
  provider: string;
  display_name: string;
  installed: boolean;
  missing: string[];
  install_command: string;
  model: { name: string; license: string; quantization: string; gguf_repo: string; gguf_commit: string };
  engine: { name: string; version: string; path: string };
  files: { role: string; name: string; size: number; present: boolean }[];
  download_bytes: number;
  server: {
    state: "stopped" | "starting" | "ready" | "failed";
    pid: number | null;
    load_seconds: number | null;
    last_error: string | null;
    busy: boolean;
    memory: EngineMemory | null;
  };
  system_memory: { total_gb: number | null; free_gb: number | null };
  settings: { threads: number; context: number; max_side: number; idle_unload_seconds: number };
  active_jobs: AiJob[];
}

export interface Provider {
  name: string;
  display_name: string;
  description: string;
  local: boolean;
  available: boolean;
  planned: boolean;
}

export interface ValidationProblem {
  field: string;
  message: string;
}

export type Enhancement = "none" | "clahe" | "gray_clahe" | "sharpen" | "threshold" | "emboss";
