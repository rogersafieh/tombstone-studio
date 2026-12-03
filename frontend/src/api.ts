import type { BulkJob, BulkKeyStatus, BulkOverview, BulkPreview } from "./bulkTypes";
import type {
  AiStatus,
  Annotation,
  AnnotationFields,
  Cemetery,
  Dashboard,
  Exclusion,
  ImportRequest,
  ImportResult,
  InventoryReport,
  Language,
  LegacyPanelData,
  LegacyReviewBody,
  LegacySummary,
  PhotoFilter,
  PhotoDetail,
  PhotoSummary,
  Provider,
  Status,
  ValidationProblem,
} from "./types";
import type {
  AdminUser,
  AssignResult,
  Assignment,
  AssignmentRow,
  AuditPage,
  AuthState,
  BackupInfo,
  BackupList,
  LockInfo,
  MyAssignment,
  MyProgress,
  PhotoHistory,
  ReviewQueue,
  Role,
  TeamProgress,
  User,
} from "./authTypes";
import type {
  Benchmark,
  BenchmarkListEntry,
  BenchmarkRun,
  BenchmarkScore,
  ReferenceStatus,
  Stratum,
} from "./benchmarkTypes";

export class ApiError extends Error {
  status: number;
  detail: unknown;
  constructor(status: number, message: string, detail: unknown) {
    super(message);
    this.status = status;
    this.detail = detail;
  }
  get problems(): ValidationProblem[] {
    const d = this.detail as { problems?: ValidationProblem[] } | undefined;
    return d?.problems ?? [];
  }
}

function messageFrom(detail: unknown, fallback: string): string {
  if (typeof detail === "string") return detail;
  if (Array.isArray(detail)) {
    // FastAPI validation errors
    return detail
      .map((d: { msg?: string; loc?: unknown[] }) =>
        [d.loc?.slice(1).join("."), d.msg?.replace(/^Value error, /, "")].filter(Boolean).join(": "),
      )
      .join("; ");
  }
  if (detail && typeof detail === "object" && "message" in detail) {
    return String((detail as { message: unknown }).message);
  }
  return fallback;
}

// --- session plumbing --------------------------------------------------------------------------
// The session itself is an HttpOnly cookie the page cannot read. The CSRF token comes from the
// sign-in / "me" response and is kept in memory only; every state-changing request sends it back.
let csrfToken: string | null = null;
export const setCsrfToken = (t: string | null) => {
  csrfToken = t;
};
/** Fired when the server answers 401 (session expired or revoked): the app shows a sign-in dialog. */
export const AUTH_REQUIRED_EVENT = "tombstone:auth-required";
/** Fired after signing in again, so editors can retry a save that failed meanwhile. */
export const REAUTHENTICATED_EVENT = "tombstone:reauthenticated";
const UNSAFE = new Set(["POST", "PUT", "PATCH", "DELETE"]);

export function authHeaders(method = "GET"): Record<string, string> {
  return UNSAFE.has(method.toUpperCase()) && csrfToken ? { "X-CSRF-Token": csrfToken } : {};
}

function signalAuth(path: string, status: number, detail: unknown) {
  if (status !== 401 || path.startsWith("/api/auth/login") || path.startsWith("/api/auth/me")) return;
  window.dispatchEvent(new CustomEvent(AUTH_REQUIRED_EVENT, { detail }));
}

async function errorFrom(res: Response, path: string): Promise<ApiError> {
  let detail: unknown = null;
  try {
    detail = (await res.json()).detail;
  } catch {
    /* non-JSON error body */
  }
  signalAuth(path, res.status, detail);
  return new ApiError(res.status, messageFrom(detail, `${res.status} ${res.statusText}`), detail);
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  let res: Response;
  const method = init?.method ?? "GET";
  try {
    res = await fetch(path, {
      ...init,
      credentials: "same-origin",
      headers: { "Content-Type": "application/json", ...authHeaders(method), ...(init?.headers ?? {}) },
    });
  } catch {
    throw new ApiError(0, "Cannot reach the Tombstone Studio server. Check your connection.", null);
  }
  if (!res.ok) throw await errorFrom(res, path);
  return (await res.json()) as T;
}

const json = (method: string, body?: unknown): RequestInit => ({
  method,
  body: body === undefined ? undefined : JSON.stringify(body),
});

export const auth = {
  login: (username: string, password: string) =>
    request<AuthState>("/api/auth/login", json("POST", { username, password })),
  me: () => request<AuthState>("/api/auth/me"),
  logout: () => request<{ ok: boolean }>("/api/auth/logout", json("POST")),
  changePassword: (current_password: string, new_password: string) =>
    request<{ user: User }>("/api/auth/change-password", json("POST", { current_password, new_password })),
};

/** Assigned work (every role) and the review queue (reviewers). */
export const work = {
  myAssignments: () => request<MyAssignment[]>("/api/my/assignments"),
  myProgress: () => request<MyProgress>("/api/my/progress"),
  lock: (photoId: number) => request<LockInfo>(`/api/photos/${photoId}/lock`, json("POST")),
  unlock: (photoId: number) => request<{ released: boolean }>(`/api/photos/${photoId}/lock`, json("DELETE")),
  submit: (photoId: number, expectedVersion: number) =>
    request<{ assignment: Assignment; annotation: Annotation }>(
      `/api/photos/${photoId}/submit`,
      json("POST", { expected_version: expectedVersion }),
    ),
  queue: () => request<ReviewQueue>("/api/review/queue"),
  approve: (photoId: number, expectedVersion: number) =>
    request<{ annotation: Annotation; assignment: Assignment }>(
      `/api/photos/${photoId}/review/approve`,
      json("POST", { expected_version: expectedVersion }),
    ),
  returnForCorrection: (photoId: number, note: string) =>
    request<{ assignment: Assignment }>(`/api/photos/${photoId}/review/return`, json("POST", { note })),
};

/** Administration (administrators only; the server enforces it). */
export const admin = {
  users: () => request<AdminUser[]>("/api/admin/users"),
  createUser: (body: { username: string; display_name: string; role: Role; password?: string }) =>
    request<{ user: AdminUser; temporary_password: string | null }>("/api/admin/users", json("POST", body)),
  updateUser: (id: number, body: { display_name?: string; role?: Role; active?: boolean }) =>
    request<AdminUser>(`/api/admin/users/${id}`, json("PATCH", body)),
  resetPassword: (id: number) =>
    request<{ user: AdminUser; temporary_password: string }>(`/api/admin/users/${id}/reset-password`, json("POST")),
  revokeSessions: (id: number) => request<{ revoked: number }>(`/api/admin/users/${id}/revoke-sessions`, json("POST")),
  progress: () => request<TeamProgress>("/api/admin/progress"),
  assignments: (params: { user_id?: number; status?: string; limit?: number } = {}) => {
    const qs = new URLSearchParams();
    for (const [k, v] of Object.entries(params)) if (v !== undefined && v !== "") qs.set(k, String(v));
    return request<AssignmentRow[]>(`/api/admin/assignments?${qs.toString()}`);
  },
  assignable: (userId: number, cemeteryId: number | null, onlyPending: boolean) => {
    const qs = new URLSearchParams({ user_id: String(userId), only_pending: String(onlyPending) });
    if (cemeteryId != null) qs.set("cemetery_id", String(cemeteryId));
    return request<{ count: number; first: number[] }>(`/api/admin/assignable?${qs.toString()}`);
  },
  assign: (body: {
    user_id: number;
    photo_ids?: number[];
    count?: number;
    cemetery_id?: number | null;
    only_pending?: boolean;
    reassign?: boolean;
  }) => request<AssignResult>("/api/admin/assignments", json("POST", body)),
  revoke: (assignment_ids: number[]) =>
    request<{ revoked: number }>("/api/admin/assignments/revoke", json("POST", { assignment_ids })),
  audit: (params: { user_id?: number; action?: string; before_id?: number; limit?: number } = {}) => {
    const qs = new URLSearchParams();
    for (const [k, v] of Object.entries(params)) if (v !== undefined && v !== "") qs.set(k, String(v));
    return request<AuditPage>(`/api/admin/audit?${qs.toString()}`);
  },
  photoHistory: (photoId: number) => request<PhotoHistory>(`/api/admin/photos/${photoId}/history`),
  backups: () => request<BackupList>("/api/admin/backups"),
  createBackup: (label = "manual") => request<BackupInfo>("/api/admin/backups", json("POST", { label })),
  backupUrl: (name: string) => `/api/admin/backups/${encodeURIComponent(name)}/download`,
};

export const api = {
  dashboard: () => request<Dashboard>("/api/dashboard"),
  legacyPanel: (photoId: number) => request<LegacyPanelData>(`/api/photos/${photoId}/legacy`),
  reviewLegacy: (photoId: number, body: LegacyReviewBody) =>
    request<{ annotation: Annotation; review: { id: number; decision: string; target: string | null } | null }>(
      `/api/photos/${photoId}/legacy/review`,
      { method: "POST", body: JSON.stringify(body) },
    ),
  legacySummary: () => request<LegacySummary>("/api/legacy/summary"),
  importLegacy: () =>
    request<{ records: number; matched: number; unmatched: number; already_imported: boolean; backup: string | null }>(
      "/api/legacy/import",
      { method: "POST", body: JSON.stringify({}) },
    ),
  photos: (
    params: {
      status?: Status | "";
      q?: string;
      cemetery?: number | null;
      language?: Language | null;
      hideEdited?: boolean;
      legacy?: "with" | "without" | "";
      ai?: "draft" | "any" | "none" | "";
    } = {},
  ) => {
    const qs = new URLSearchParams();
    if (params.status) qs.set("status", params.status);
    if (params.q) qs.set("q", params.q);
    if (params.cemetery != null) qs.set("cemetery", String(params.cemetery));
    if (params.language) qs.set("language", params.language);
    if (params.hideEdited) qs.set("hide_edited", "true");
    if (params.legacy) qs.set("legacy", params.legacy);
    if (params.ai) qs.set("ai", params.ai);
    const s = qs.toString();
    return request<PhotoSummary[]>(`/api/photos${s ? `?${s}` : ""}`);
  },
  photo: (id: number, filter: PhotoFilter = {}) => {
    const s = filterQuery(filter);
    return request<PhotoDetail>(`/api/photos/${id}${s ? `?${s}` : ""}`);
  },
  cemeteries: () => request<Cemetery[]>("/api/cemeteries"),
  renameCemetery: (id: number, name: string) =>
    request<{ id: number; name: string; merged: boolean }>(`/api/cemeteries/${id}`, {
      method: "PATCH",
      body: JSON.stringify({ name }),
    }),
  setPhotoCemetery: (id: number, name: string | null) =>
    request<{ cemetery_id: number | null; cemetery: string | null }>(`/api/photos/${id}/cemetery`, {
      method: "PUT",
      body: JSON.stringify({ name }),
    }),
  inventoryScan: (folder: string) =>
    request<InventoryReport>("/api/inventory/scan", { method: "POST", body: JSON.stringify({ folder }) }),
  inventoryLatest: () => request<InventoryReport | null>("/api/inventory/latest"),
  exclusions: () => request<Exclusion[]>("/api/exclusions"),
  addExclusion: (path: string, reason: string) =>
    request<{ path: string }>("/api/exclusions", { method: "POST", body: JSON.stringify({ path, reason }) }),
  removeExclusion: (path: string) =>
    request<{ deleted: string }>(`/api/exclusions?path=${encodeURIComponent(path)}`, { method: "DELETE" }),
  saveAnnotation: (id: number, fields: AnnotationFields, expectedVersion: number) =>
    request<Annotation>(`/api/photos/${id}/annotation`, {
      method: "PUT",
      body: JSON.stringify({ ...fields, expected_version: expectedVersion }),
    }),
  verify: (id: number, expectedVersion: number) =>
    request<Annotation>(`/api/photos/${id}/annotation/verify`, {
      method: "POST",
      body: JSON.stringify({ expected_version: expectedVersion }),
    }),
  reopen: (id: number, expectedVersion: number) =>
    request<Annotation>(`/api/photos/${id}/annotation/reopen`, {
      method: "POST",
      body: JSON.stringify({ expected_version: expectedVersion }),
    }),
  defaultFolder: () =>
    request<{ folder: string; exists: boolean; collection: string; collection_exists: boolean }>(
      "/api/import/default",
    ),
  importFolder: (req: ImportRequest) =>
    request<ImportResult>("/api/import", { method: "POST", body: JSON.stringify(req) }),
  integrity: () =>
    request<{ checked: number; ok: number; missing: string[]; modified: string[] }>(
      "/api/photos/integrity",
      { method: "POST" },
    ),
  exportSummary: () =>
    request<{
      verified: number;
      verified_by_language: Partial<Record<Language, number>>;
      export_dir: string;
      previous: { file: string; bytes: number }[];
    }>(
      "/api/export/summary",
    ),
  providers: () => request<Provider[]>("/api/predictions/providers"),

  // Local AI extraction
  aiStatus: () => request<AiStatus>("/api/ai/status"),
  aiLoad: () => request<AiStatus["server"]>("/api/ai/load", { method: "POST" }),
  aiUnload: () => request<AiStatus["server"]>("/api/ai/unload", { method: "POST" }),
  aiVerifyFiles: () => request<Record<string, boolean>>("/api/ai/verify-files", { method: "POST" }),
};

/** Bulk AI transcription (the "AI Transcription" page). Cloud actions are administrator-only on the server. */
export const bulk = {
  overview: () => request<BulkOverview>("/api/ai/bulk/overview"),
  preview: () => request<BulkPreview>("/api/ai/bulk/preview"),
  start: (body: { model: string; confirm_external: boolean; rpm?: number; rpd?: number; limit?: number }) =>
    request<BulkJob>("/api/ai/bulk/jobs", json("POST", body)),
  job: (id: number) => request<BulkJob>(`/api/ai/bulk/jobs/${id}`),
  control: (id: number, action: "pause" | "resume" | "stop" | "retry-failed") =>
    request<BulkJob>(`/api/ai/bulk/jobs/${id}/${action}`, json("POST")),
  setKey: (key: string) => request<BulkKeyStatus>("/api/ai/bulk/gemini-key", json("PUT", { key })),
  removeKey: () => request<BulkKeyStatus>("/api/ai/bulk/gemini-key", json("DELETE")),
  checkModels: () =>
    request<{ models: Record<string, boolean>; listed_count: number }>("/api/ai/bulk/gemini-models"),
};

const post = (body?: unknown): RequestInit => ({
  method: "POST",
  body: body === undefined ? undefined : JSON.stringify(body),
});

type WithBenchmark<T> = T & { benchmark: Benchmark };

/** Benchmark section. Benchmark references live in their own tables, never in `annotations`. */
export const bench = {
  list: () => request<BenchmarkListEntry[]>("/api/benchmarks"),
  get: (id: number) => request<Benchmark>(`/api/benchmarks/${id}`),
  create: (body: { name: string; target_size?: number; seed?: number; excluded_photo_ids?: number[]; notes?: string }) =>
    request<Benchmark>("/api/benchmarks", post(body)),
  remove: async (id: number) => {
    const path = `/api/benchmarks/${id}`;
    const res = await fetch(path, { method: "DELETE", credentials: "same-origin", headers: authHeaders("DELETE") });
    if (!res.ok) throw await errorFrom(res, path);
  },
  addItems: (id: number, photo_ids: number[], stratum: Stratum = "unassigned") =>
    request<WithBenchmark<{ added: number[]; problems: string[] }>>(
      `/api/benchmarks/${id}/items`,
      post({ photo_ids, stratum }),
    ),
  updateItem: (id: number, photoId: number, body: { stratum?: Stratum; multiple_calendars?: boolean; note?: string }) =>
    request<Benchmark>(`/api/benchmarks/${id}/items/${photoId}`, { method: "PATCH", body: JSON.stringify(body) }),
  removeItem: (id: number, photoId: number) =>
    request<Benchmark>(`/api/benchmarks/${id}/items/${photoId}`, { method: "DELETE" }),
  setExclusions: (id: number, photo_ids: number[]) =>
    request<Benchmark>(`/api/benchmarks/${id}/exclusions`, { method: "PUT", body: JSON.stringify({ photo_ids }) }),
  suggest: (id: number) =>
    request<WithBenchmark<{ added: number[]; problems: string[] }>>(`/api/benchmarks/${id}/suggest`, post()),
  scanGraves: (id: number) =>
    request<WithBenchmark<{ compared_pairs: number; added: Record<string, number> }>>(
      `/api/benchmarks/${id}/scan-graves`,
      post(),
    ),
  decideGrave: (photo_a: number, photo_b: number, status: "same" | "different") =>
    request<{ ok: boolean; group: number[] }>("/api/graves/links", post({ photo_a, photo_b, status })),
  freeze: (id: number) => request<WithBenchmark<object>>(`/api/benchmarks/${id}/freeze`, post()),
  verify: (id: number) =>
    request<{ manifest_ok: boolean; originals_ok: boolean; items: { code: string; ok: boolean }[] }>(
      `/api/benchmarks/${id}/verify`,
      post(),
    ),
  zipUrl: (id: number, includeOriginals: boolean) =>
    `/api/benchmarks/${id}/export.zip${includeOriginals ? "?include_originals=true" : ""}`,
  references: (id: number) => request<ReferenceStatus>(`/api/benchmarks/${id}/references`),
  importReferences: (id: number, file_name: string, content: string, annotator?: string) =>
    request<WithBenchmark<{ imported: number; annotator: string; replaced: number; skipped_unverified: string[] }>>(
      `/api/benchmarks/${id}/references/import`,
      post({ file_name, content, annotator: annotator || null }),
    ),
  referencesFromApp: (id: number) =>
    request<WithBenchmark<{ copied: number; not_verified_in_app: number }>>(
      `/api/benchmarks/${id}/references/from-app`,
      post(),
    ),
  deleteReference: (id: number, refId: number) =>
    request<Benchmark>(`/api/benchmarks/${id}/references/${refId}`, { method: "DELETE" }),
  runs: (id: number) => request<BenchmarkRun[]>(`/api/benchmarks/${id}/runs`),
  startRun: (id: number, provider: string) => request<BenchmarkRun>(`/api/benchmarks/${id}/runs`, post({ provider })),
  cancelRun: (runId: number) => request<BenchmarkRun>(`/api/benchmark-runs/${runId}/cancel`, post()),
  score: (id: number, params: { run_id?: number; reference?: string; against?: string }) => {
    const qs = new URLSearchParams();
    for (const [k, v] of Object.entries(params)) if (v !== undefined && v !== "") qs.set(k, String(v));
    return request<BenchmarkScore>(`/api/benchmarks/${id}/score?${qs.toString()}`);
  },
};

/** Problems listed by a benchmark error response (plain strings), if any. */
export function benchProblems(e: unknown): string[] {
  if (e instanceof ApiError) {
    const d = e.detail as { problems?: unknown } | null;
    if (d && Array.isArray(d.problems)) return d.problems.map(String);
  }
  return [];
}

/** Library/annotate filter <-> query string (shared so navigation keeps the active filter). */
export function filterQuery(f: PhotoFilter): string {
  const qs = new URLSearchParams();
  if (f.cemetery != null) qs.set("cemetery", String(f.cemetery));
  if (f.language) qs.set("language", f.language);
  return qs.toString();
}

export function parseFilter(params: URLSearchParams): PhotoFilter {
  const c = params.get("cemetery");
  return {
    cemetery: c !== null && c !== "" && !Number.isNaN(Number(c)) ? Number(c) : null,
    language: (params.get("language") as Language | null) || null,
  };
}

export const imageUrl = (id: number, size: "thumb" | "preview" | "full") =>
  `/api/photos/${id}/image?size=${size}`;

export const enhancedUrl = (id: number, mode: string, size: "preview" | "full") =>
  `/api/photos/${id}/enhanced?mode=${mode}&size=${size}`;

export async function downloadExport(
  format: "json" | "jsonl",
  filter: PhotoFilter = {},
): Promise<{ count: number; file: string }> {
  const extra = filterQuery(filter);
  const path = `/api/export?format=${format}${extra ? `&${extra}` : ""}`;
  const res = await fetch(path, { credentials: "same-origin" });
  if (!res.ok) throw await errorFrom(res, path);
  const blob = await res.blob();
  const file = res.headers.get("X-Saved-Path") ?? `ground_truth.${format}`;
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = file;
  document.body.appendChild(a);
  a.click();
  a.remove();
  URL.revokeObjectURL(url);
  return { count: Number(res.headers.get("X-Record-Count") ?? 0), file };
}
