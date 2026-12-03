/** Accounts, sessions, assignments and administration (Phase 3: multi-user collaboration). */

export type Role = "admin" | "researcher" | "annotator";

export const ROLE_LABEL: Record<Role, string> = {
  admin: "Administrator",
  researcher: "Researcher",
  annotator: "Annotator",
};

export interface User {
  id: number;
  username: string;
  display_name: string;
  role: Role;
  role_label: string;
  must_change_password: boolean;
}

export interface AuthState {
  user: User;
  csrf_token: string;
  session: { expires_at: string; idle_expires_at: string; idle_minutes: number };
}

export interface AdminUser extends User {
  active: boolean;
  created_at: string;
  created_by: string | null;
  last_login_at: string | null;
  password_changed_at: string | null;
  active_sessions?: number;
  counts?: AssignmentCounts;
}

export type AssignmentState = "assigned" | "in_progress" | "submitted" | "returned" | "approved" | "revoked";

export const ASSIGNMENT_LABEL: Record<AssignmentState, string> = {
  assigned: "Assigned",
  in_progress: "In progress",
  submitted: "Submitted",
  returned: "Returned",
  approved: "Approved",
  revoked: "Revoked",
};

export interface Assignment {
  id: number;
  photo_id: number;
  status: AssignmentState;
  status_label: string;
  user_id: number;
  assignee: string;
  assignee_username: string;
  assigned_at: string;
  assigned_by: string | null;
  started_at: string | null;
  submitted_at: string | null;
  reviewed_at: string | null;
  reviewer: string | null;
  review_note: string;
  updated_at: string;
}

export interface AssignmentRow extends Assignment {
  file_name: string;
  cemetery: string | null;
  annotation_status: string;
}

export interface AssignmentCounts {
  assigned: number;
  in_progress: number;
  submitted: number;
  returned: number;
  approved: number;
  revoked: number;
  open: number;
  total: number;
}

export interface LockInfo {
  user_id: number;
  holder: string;
  expires_at: string;
  mine: boolean;
}

export interface PhotoPermissions {
  can_edit: boolean;
  can_submit: boolean;
  can_review: boolean;
  can_verify: boolean;
  can_manage: boolean;
  read_only_reason: string | null;
}

export interface MyAssignment {
  photo_id: number;
  position: number;
  cemetery: string | null;
  language: string;
  full_name: string;
  annotation_status: string;
  updated_at: string;
  assignment: Assignment | null;
}

export interface MyProgress {
  counts: AssignmentCounts;
  returned: number;
  next_photo_id: number | null;
}

export interface TeamUserProgress {
  user_id: number;
  username: string;
  display_name: string;
  role: Role;
  active: boolean;
  last_login_at: string | null;
  last_activity_at: string | null;
  revisions: number;
  counts: AssignmentCounts;
}

export interface TeamProgress {
  users: TeamUserProgress[];
  totals: {
    assigned: number;
    in_progress: number;
    submitted: number;
    returned: number;
    approved: number;
    photos: number;
    actively_assigned: number;
    unassigned_open: number;
    assignable_to_annotators: number;
    pending: number;
    in_progress_annotations: number;
    verified: number;
  };
}

export interface AssignResult {
  assigned: number[];
  skipped: { photo_id: number; reason: string }[];
}

export interface ReviewQueue {
  submitted: AssignmentRow[];
  returned: AssignmentRow[];
  recently_approved: AssignmentRow[];
}

export interface AuditEntry {
  id: number;
  at: string;
  user_id: number | null;
  username: string | null;
  role: Role | null;
  action: string;
  target_type: string | null;
  target_id: string | null;
  detail: Record<string, unknown>;
  ip: string | null;
  status_code: number | null;
}

export interface AuditPage {
  entries: AuditEntry[];
  actions: string[];
  next_before_id: number | null;
}

export interface PhotoHistory {
  revisions: { version: number; status: string; saved_at: string; username: string | null; action: string | null }[];
  assignments: AssignmentRow[];
  events: { id: number; at: string; username: string | null; action: string; detail: Record<string, unknown> }[];
}

export interface BackupInfo {
  name: string;
  bytes: number;
  created_at?: string;
  kind?: string;
  sha256: string | null;
  integrity?: string;
  counts?: Record<string, number | null>;
}

export interface BackupList {
  backups: BackupInfo[];
  automatic: { interval_hours: number; keep: number };
  restore_command: string;
}
