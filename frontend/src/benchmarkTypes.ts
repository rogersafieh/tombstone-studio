import type { Status } from "./types";

// --- Benchmark section ----------------------------------------------------------------------
export type Stratum = "unassigned" | "clear_arabic" | "weathered_arabic" | "calligraphy" | "hebrew" | "mixed";

export interface GraveLink {
  photo_a: number;
  photo_b: number;
  other: number;
  status: "suggested" | "same" | "different";
  method: string;
  score: number | null;
  decided_by: string | null;
}

export interface BenchmarkReference {
  id: number;
  photo_id: number;
  annotator: string;
  source: "import" | "app_annotation";
  created_at: string;
}

export interface BenchmarkItem {
  photo_id: number;
  code: string | null;
  stratum: Stratum;
  multiple_calendars: boolean;
  note: string;
  added_by: string;
  file_name: string;
  format: string;
  width: number | null;
  height: number | null;
  cemetery: string | null;
  annotation_status: Status | null;
  references: BenchmarkReference[];
  grave_group: number[];
  grave_links: GraveLink[];
}

export interface Benchmark {
  id: number;
  name: string;
  status: "draft" | "frozen";
  target_size: number;
  seed: number;
  notes: string;
  excluded_photo_ids: number[];
  created_at: string;
  frozen_at: string | null;
  manifest_sha256: string | null;
  quotas: Partial<Record<Stratum, number>>;
  min_per_stratum: number;
  min_multiple_calendars: number;
  strata: Record<Stratum, string>;
  stratum_counts: Record<Stratum, number>;
  multiple_calendars_count: number;
  problems: string[];
  items: BenchmarkItem[];
}

export interface BenchmarkListEntry {
  id: number;
  name: string;
  status: "draft" | "frozen";
  target_size: number;
  items: number;
  created_at: string;
  frozen_at: string | null;
  manifest_sha256: string | null;
}

export interface ReferenceStatus {
  annotators: string[];
  complete_for: string[];
  photos_without_reference: string[];
}

export interface BenchmarkRun {
  id: number;
  benchmark_id: number;
  provider: string;
  options: Record<string, unknown>;
  status: "running" | "done" | "cancelled" | "interrupted";
  created_at: string;
  finished_at: string | null;
  progress: { done: number; failed: number; total: number };
}

export interface RateSummary {
  micro: number | null;
  median: number | null;
  mean: number | null;
  ci95: [number, number] | null;
  n: number;
}

export interface ScoreSummary {
  photos: number;
  cer?: { strict: RateSummary; normalized: RateSummary };
  wer?: { strict: RateSummary; normalized: RateSummary };
  name?: { n: number; exact_strict: number | null; exact_normalized: number | null; invented: number };
  dates?: {
    reference: number;
    predicted: number;
    recall: number | null;
    precision: number | null;
    calendar_accuracy: number | null;
    role_accuracy: number | null;
    invented: number;
  };
  hallucination?: {
    hallucinated_words: number;
    output_words: number;
    rate: number | null;
    invented_passages: number;
    photos_with_invented_passage: number;
    repetition_loops: number;
    empty_outputs: number;
    overconfident_fields: number;
  };
  language_accuracy?: number | null;
  time_seconds?: { median: number | null; p90: number | null; n: number };
  ram_gb?: { engine_peak_working_set_max: number | null; engine_private_max: number | null };
}

interface Rate {
  rate: number | null;
}

export interface PhotoScore {
  code: string;
  photo_id: number;
  stratum: Stratum;
  failed: boolean;
  inscription: {
    strict: { cer: Rate; wer: Rate };
    normalized: { cer: Rate; wer: Rate };
  };
  name: { exact_strict: boolean; exact_normalized: boolean; structured: boolean };
  dates: { matched: number; reference: number; invented_dates: string[] };
  hallucination: { hallucinated_words: number; invented_passages: string[][] };
  repetition_loop: boolean;
  overconfident_fields: string[];
  time: { total_seconds: number | null };
}

export interface BenchmarkScore {
  reference: string;
  run_id: number | null;
  against: string | null;
  overall: ScoreSummary;
  by_stratum: Partial<Record<Stratum, ScoreSummary>>;
  multiple_calendars: ScoreSummary;
  failed_photos: string[];
  photos: PhotoScore[];
}
