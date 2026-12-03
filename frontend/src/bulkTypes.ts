/** Bulk AI transcription (the "AI Transcription" page). Mirrors backend/app/services/ai_bulk.py. */

export type BulkStatus = "running" | "paused" | "quota_wait" | "stopped" | "completed";
export type BulkItemStatus = "pending" | "running" | "done" | "failed" | "skipped";

export interface BulkModel {
  id: string;
  label: string;
  kind: "cloud" | "local";
  available: boolean;
  rpm: number | null;
  rpd: number | null;
  requests_today: number | null;
  unavailable_reason: string | null;
}

export interface BulkKeyStatus {
  configured: boolean;
  /** Where the key was found (never the key itself), e.g. "env file C:\\TombstoneAI\\.env". */
  source: string | null;
}

export interface BulkCounts {
  pending: number;
  running: number;
  done: number;
  failed: number;
  skipped: number;
  total: number;
  processed: number;
}

export interface BulkUsage {
  job_requests: number;
  prompt_tokens: number;
  output_tokens: number;
  requests_today?: number;
  rpd?: number;
  requests_last_minute?: number;
  rpm?: number;
  quota_left_today?: number;
  resets_at?: string;
}

export interface BulkJob {
  id: number;
  model: string;
  model_label: string;
  kind: "cloud" | "local";
  status: BulkStatus;
  status_label: string;
  pause_reason: string | null;
  resume_at: string | null;
  last_error: string | null;
  created_at: string;
  created_by: string;
  started_at: string | null;
  finished_at: string | null;
  elapsed_seconds: number;
  options: { rpm?: number; rpd?: number; limit?: number };
  counts: BulkCounts;
  eta_seconds: number | null;
  extra_days: number | null;
  usage: BulkUsage;
  current_photo_id: number | null;
  recent: {
    photo_id: number;
    status: BulkItemStatus;
    reason: string | null;
    error_kind: string | null;
    error: string | null;
    finished_at: string | null;
  }[];
  failed: { photo_id: number; error_kind: string | null; error: string | null; attempts: number }[];
  skipped: Record<string, { count: number; label: string }>;
}

export interface BulkOverview {
  models: BulkModel[];
  gemini_key: BulkKeyStatus;
  job: BulkJob | null;
  history: { id: number; model: string; status: BulkStatus; created_at: string; created_by: string }[];
  can_use_cloud: boolean;
  pacific_note: string;
}

export interface BulkPreview {
  photos: number;
  eligible: number;
  skipped: Record<string, { count: number; label: string }>;
}
