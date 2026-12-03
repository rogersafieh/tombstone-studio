"""SQLite persistence.

Tables
------
cemeteries            Cemeteries (named after their source folder; renamable).
photos                One row per unique image (SHA-256). Originals are never written.
photo_sources         Every path where an identical image was found (exact duplicates, moved folders).
annotations           Manually verified ground truth (one row per photo), incl. inscription language
                      and additional dates (JSON list, e.g. the same death date in a second calendar).
annotation_revisions  Append-only audit trail of every saved annotation state.
predictions           AI/OCR model outputs (cached per image + model + prompt + parameters).
                      Deliberately separate from ground truth.
prediction_reviews    Audit trail of human accept / reject / correct decisions on predictions.
inventory_scans       Saved read-only inventory reports of photo collections.
import_exclusions     Folders that must never be imported (e.g. a superseded unfiltered set).
benchmarks            Evaluation sets (draft -> frozen). A frozen set is immutable (SQLite triggers).
benchmark_items       Photos of a benchmark: stratum, blind code (BM-01...), image SHA-256.
benchmark_references  Independent, manually verified transcriptions of benchmark photos. Separate from
                      both ``annotations`` (training ground truth) and ``predictions`` (model output).
benchmark_imports     Audit of imported transcription files.
benchmark_runs        Model runs over a frozen benchmark (which prediction belongs to which run).
grave_links           Same-grave relations between photos (automatic near-duplicates, suggestions,
                      human decisions). Keeps every photo of a test grave out of training data.
legacy_batches        One row per imported legacy ground-truth file (path, SHA-256, counts).
legacy_records        Every record of the file, verbatim (raw text, line numbers, match tier). NOT ground
                      truth, NOT a prediction, NOT a benchmark reference. Immutable (triggers).
legacy_fields         Every key/value of every legacy record, verbatim and in file order. Immutable.
legacy_reviews        Append-only audit of human accept / edit / reject decisions on legacy values.
users                 Accounts (admin / researcher / annotator). scrypt password hashes only; never deleted
                      (disable instead) so authorship stays traceable.
sessions              Signed-in sessions: SHA-256 of the cookie token, CSRF token, idle + absolute expiry.
login_attempts        Sign-in attempts for rate limiting (per user name and per address).
assignments           Which photo is assigned to whom and its review state (assigned -> in_progress ->
                      submitted -> approved | returned; revoked). One active assignment per photo.
annotation_locks      Short-lived editing locks (one editor per photo at a time; renewed by heartbeat).
audit_log             Append-only activity log (sign-ins, refusals, account / assignment / review actions,
                      exports, backups). UPDATE and DELETE are blocked by triggers.
ai_jobs               Bulk AI transcription jobs (persistent: they survive browser and server restarts).
ai_job_items          One row per photo of a job: pending / running / done / failed / skipped, with the reason.
ai_usage              Ledger of every external API request (rate limiting, daily quota, token usage).
ai_drafts             Append-only provenance of every annotation an AI draft was written into (which
                      prediction, model, fields). Annotations written this way are In progress, never Verified.

Schema versions are migrated in place on startup; a backup of the database
file is written to ``<data>/backups`` before any migration runs.
"""
from __future__ import annotations

import logging
import re
import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path

log = logging.getLogger(__name__)

SCHEMA_VERSION = 7

# Ground-truth text fields. Each has <name> (text) and <name>_state columns.
TEXT_FIELDS = ("full_name", "birth_date", "death_date", "inscription", "grave_id")
DATE_FIELDS = ("birth_date", "death_date")
LANGUAGES = ("unset", "arabic", "hebrew", "mixed", "unknown")
CALENDARS = ("hijri", "gregorian", "hebrew", "unknown")

_IPHONE = re.compile(r"^IMG_(E?)(\d{4})$", re.IGNORECASE)


def iphone_variant(file_name: str) -> tuple[str | None, str | None]:
    """'IMG_E1234.HEIC' -> ('IMG_1234', 'edited'); 'IMG_1234.JPG' -> ('IMG_1234', 'original')."""
    m = _IPHONE.match(Path(file_name).stem)
    if not m:
        return None, None
    return f"IMG_{m.group(2)}", ("edited" if m.group(1) else "original")


def _in(values: tuple[str, ...]) -> str:
    return "(" + ",".join(f"'{v}'" for v in values) + ")"


def annotations_ddl(table: str = "annotations") -> str:
    cols = []
    for f in TEXT_FIELDS:
        cols.append(f"{f} TEXT NOT NULL DEFAULT ''")
        cols.append(
            f"{f}_state TEXT NOT NULL DEFAULT 'unset' CHECK ({f}_state IN "
            "('unset','legible','partially_legible','unreadable','not_present'))"
        )
    for f in DATE_FIELDS:
        cols.append(
            f"{f}_calendar TEXT NOT NULL DEFAULT 'unknown' CHECK ({f}_calendar IN {_in(CALENDARS)})"
        )
    field_cols = ",\n    ".join(cols)
    return f"""
CREATE TABLE IF NOT EXISTS {table} (
    photo_id INTEGER PRIMARY KEY REFERENCES photos(id) ON DELETE CASCADE,
    status TEXT NOT NULL DEFAULT 'pending'
        CHECK (status IN ('pending','in_progress','verified')),
    language TEXT NOT NULL DEFAULT 'unset' CHECK (language IN {_in(LANGUAGES)}),
    {field_cols},
    additional_dates TEXT NOT NULL DEFAULT '[]',
    notes TEXT NOT NULL DEFAULT '',
    annotator TEXT,
    version INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    verified_at TEXT,
    verified_by TEXT
);"""


STRATA = ("unassigned", "clear_arabic", "weathered_arabic", "calligraphy", "hebrew", "mixed")

BENCHMARK_TABLES = f"""
CREATE TABLE IF NOT EXISTS benchmarks (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL UNIQUE COLLATE NOCASE,
    status TEXT NOT NULL DEFAULT 'draft' CHECK (status IN ('draft','frozen')),
    target_size INTEGER NOT NULL DEFAULT 20,
    seed INTEGER NOT NULL,
    excluded_photo_ids TEXT NOT NULL DEFAULT '[]',
    notes TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    frozen_at TEXT,
    manifest_json TEXT,
    manifest_sha256 TEXT
);
CREATE TABLE IF NOT EXISTS benchmark_items (
    benchmark_id INTEGER NOT NULL REFERENCES benchmarks(id) ON DELETE CASCADE,
    photo_id INTEGER NOT NULL REFERENCES photos(id),
    stratum TEXT NOT NULL DEFAULT 'unassigned' CHECK (stratum IN {_in(STRATA)}),
    multiple_calendars INTEGER NOT NULL DEFAULT 0 CHECK (multiple_calendars IN (0, 1)),
    code TEXT,
    sha256 TEXT NOT NULL,
    added_by TEXT NOT NULL DEFAULT 'manual',
    note TEXT NOT NULL DEFAULT '',
    added_at TEXT NOT NULL,
    PRIMARY KEY (benchmark_id, photo_id)
);
CREATE TABLE IF NOT EXISTS benchmark_imports (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    benchmark_id INTEGER NOT NULL REFERENCES benchmarks(id) ON DELETE CASCADE,
    annotator TEXT NOT NULL,
    file_name TEXT,
    file_sha256 TEXT,
    imported_at TEXT NOT NULL,
    summary_json TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS benchmark_references (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    benchmark_id INTEGER NOT NULL REFERENCES benchmarks(id) ON DELETE CASCADE,
    photo_id INTEGER NOT NULL REFERENCES photos(id),
    annotator TEXT NOT NULL,
    source TEXT NOT NULL CHECK (source IN ('import','app_annotation')),
    fields_json TEXT NOT NULL,
    import_id INTEGER REFERENCES benchmark_imports(id),
    created_at TEXT NOT NULL,
    UNIQUE (benchmark_id, photo_id, annotator)
);
CREATE TABLE IF NOT EXISTS benchmark_runs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    benchmark_id INTEGER NOT NULL REFERENCES benchmarks(id) ON DELETE CASCADE,
    provider TEXT NOT NULL,
    options_json TEXT NOT NULL DEFAULT '{{}}',
    status TEXT NOT NULL CHECK (status IN ('running','done','cancelled','interrupted')),
    created_at TEXT NOT NULL,
    finished_at TEXT,
    items_json TEXT NOT NULL DEFAULT '{{}}'
);
CREATE TABLE IF NOT EXISTS grave_links (
    photo_a INTEGER NOT NULL REFERENCES photos(id) ON DELETE CASCADE,
    photo_b INTEGER NOT NULL REFERENCES photos(id) ON DELETE CASCADE,
    status TEXT NOT NULL CHECK (status IN ('suggested','same','different')),
    method TEXT NOT NULL,
    score REAL,
    decided_by TEXT,
    created_at TEXT NOT NULL,
    decided_at TEXT,
    PRIMARY KEY (photo_a, photo_b),
    CHECK (photo_a < photo_b)
);
CREATE INDEX IF NOT EXISTS idx_grave_links_b ON grave_links(photo_b);
"""

# A frozen benchmark can never change: not its items, not its manifest, not its status.
BENCHMARK_TRIGGERS = """
CREATE TRIGGER IF NOT EXISTS trg_benchmark_items_frozen_insert BEFORE INSERT ON benchmark_items
WHEN (SELECT status FROM benchmarks WHERE id = NEW.benchmark_id) = 'frozen'
BEGIN SELECT RAISE(ABORT, 'benchmark is frozen'); END;
CREATE TRIGGER IF NOT EXISTS trg_benchmark_items_frozen_update BEFORE UPDATE ON benchmark_items
WHEN (SELECT status FROM benchmarks WHERE id = OLD.benchmark_id) = 'frozen'
BEGIN SELECT RAISE(ABORT, 'benchmark is frozen'); END;
CREATE TRIGGER IF NOT EXISTS trg_benchmark_items_frozen_delete BEFORE DELETE ON benchmark_items
WHEN (SELECT status FROM benchmarks WHERE id = OLD.benchmark_id) = 'frozen'
BEGIN SELECT RAISE(ABORT, 'benchmark is frozen'); END;
CREATE TRIGGER IF NOT EXISTS trg_benchmarks_frozen_update BEFORE UPDATE ON benchmarks
WHEN OLD.status = 'frozen'
BEGIN SELECT RAISE(ABORT, 'benchmark is frozen'); END;
CREATE TRIGGER IF NOT EXISTS trg_benchmarks_frozen_delete BEFORE DELETE ON benchmarks
WHEN OLD.status = 'frozen'
BEGIN SELECT RAISE(ABORT, 'benchmark is frozen'); END;
"""

BENCHMARK_SCHEMA = BENCHMARK_TABLES + BENCHMARK_TRIGGERS

LEGACY_TABLES = """
CREATE TABLE IF NOT EXISTS legacy_batches (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    source_name TEXT NOT NULL,
    source_path TEXT NOT NULL,
    source_sha256 TEXT NOT NULL UNIQUE,
    source_bytes INTEGER NOT NULL,
    imported_at TEXT NOT NULL,
    imported_by TEXT,
    records INTEGER NOT NULL,
    matched INTEGER NOT NULL,
    unmatched INTEGER NOT NULL,
    fields INTEGER NOT NULL,
    summary_json TEXT NOT NULL DEFAULT '{}'
);
CREATE TABLE IF NOT EXISTS legacy_records (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    batch_id INTEGER NOT NULL REFERENCES legacy_batches(id),
    photo_id INTEGER REFERENCES photos(id),
    image_line INTEGER NOT NULL,
    gt_line INTEGER,
    gt_image_path TEXT NOT NULL,
    gt_folder TEXT NOT NULL,
    gt_file_name TEXT NOT NULL,
    catalogue_base TEXT,
    raw_text TEXT,
    match_tier TEXT NOT NULL,
    matched_source_path TEXT,
    created_at TEXT NOT NULL,
    UNIQUE (batch_id, image_line)
);
CREATE INDEX IF NOT EXISTS idx_legacy_records_photo ON legacy_records(photo_id);
CREATE INDEX IF NOT EXISTS idx_legacy_records_cat ON legacy_records(gt_folder, catalogue_base);
CREATE TABLE IF NOT EXISTS legacy_fields (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    record_id INTEGER NOT NULL REFERENCES legacy_records(id),
    field_order INTEGER NOT NULL,
    key TEXT NOT NULL,
    value TEXT,
    UNIQUE (record_id, field_order)
);
CREATE TABLE IF NOT EXISTS legacy_reviews (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    photo_id INTEGER NOT NULL REFERENCES photos(id),
    item_key TEXT NOT NULL,
    target TEXT,
    decision TEXT NOT NULL CHECK (decision IN ('accepted','edited','rejected','reset')),
    field_ids TEXT NOT NULL,
    legacy_json TEXT NOT NULL,
    applied_json TEXT,
    annotation_version INTEGER,
    annotator TEXT,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_legacy_reviews_photo ON legacy_reviews(photo_id);
"""

# The imported legacy text is evidence of what the file said. It can be linked to a photo (the match
# may be corrected) but its content can never be changed or deleted.
LEGACY_TRIGGERS = """
CREATE TRIGGER IF NOT EXISTS trg_legacy_fields_no_update BEFORE UPDATE ON legacy_fields
BEGIN SELECT RAISE(ABORT, 'legacy fields are immutable'); END;
CREATE TRIGGER IF NOT EXISTS trg_legacy_fields_no_delete BEFORE DELETE ON legacy_fields
BEGIN SELECT RAISE(ABORT, 'legacy fields are immutable'); END;
CREATE TRIGGER IF NOT EXISTS trg_legacy_records_text_update BEFORE UPDATE OF raw_text, gt_image_path,
    gt_line, image_line, batch_id ON legacy_records
BEGIN SELECT RAISE(ABORT, 'legacy records are immutable'); END;
CREATE TRIGGER IF NOT EXISTS trg_legacy_records_no_delete BEFORE DELETE ON legacy_records
BEGIN SELECT RAISE(ABORT, 'legacy records are immutable'); END;
CREATE TRIGGER IF NOT EXISTS trg_legacy_reviews_no_update BEFORE UPDATE ON legacy_reviews
BEGIN SELECT RAISE(ABORT, 'legacy reviews are append-only'); END;
CREATE TRIGGER IF NOT EXISTS trg_legacy_reviews_no_delete BEFORE DELETE ON legacy_reviews
BEGIN SELECT RAISE(ABORT, 'legacy reviews are append-only'); END;
"""

LEGACY_SCHEMA = LEGACY_TABLES + LEGACY_TRIGGERS

ROLES = ("admin", "researcher", "annotator")
# Workflow of one photo assigned to one user. 'approved' = a reviewer verified it; 'revoked' = taken
# back by an administrator. Both are closed; every other state is "active" (at most one per photo).
ASSIGNMENT_STATES = ("assigned", "in_progress", "submitted", "returned", "approved", "revoked")
ACTIVE_ASSIGNMENT_STATES = ("assigned", "in_progress", "submitted", "returned")

AUTH_TABLES = f"""
CREATE TABLE IF NOT EXISTS users (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    username TEXT NOT NULL UNIQUE COLLATE NOCASE,
    display_name TEXT NOT NULL DEFAULT '',
    role TEXT NOT NULL CHECK (role IN {_in(ROLES)}),
    password_hash TEXT NOT NULL,
    active INTEGER NOT NULL DEFAULT 1 CHECK (active IN (0, 1)),
    must_change_password INTEGER NOT NULL DEFAULT 1 CHECK (must_change_password IN (0, 1)),
    created_at TEXT NOT NULL,
    created_by TEXT,
    updated_at TEXT NOT NULL,
    password_changed_at TEXT,
    last_login_at TEXT
);
CREATE TABLE IF NOT EXISTS sessions (
    token_hash TEXT PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id),
    csrf_token TEXT NOT NULL,
    created_at TEXT NOT NULL,
    last_seen_at TEXT NOT NULL,
    expires_at TEXT NOT NULL,
    ip TEXT,
    user_agent TEXT,
    revoked_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_sessions_user ON sessions(user_id);
CREATE TABLE IF NOT EXISTS login_attempts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    username TEXT NOT NULL COLLATE NOCASE,
    ip TEXT,
    success INTEGER NOT NULL CHECK (success IN (0, 1)),
    at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_login_attempts_user ON login_attempts(username, at);
CREATE INDEX IF NOT EXISTS idx_login_attempts_ip ON login_attempts(ip, at);
CREATE TABLE IF NOT EXISTS assignments (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    photo_id INTEGER NOT NULL REFERENCES photos(id),
    user_id INTEGER NOT NULL REFERENCES users(id),
    status TEXT NOT NULL DEFAULT 'assigned' CHECK (status IN {_in(ASSIGNMENT_STATES)}),
    assigned_by INTEGER REFERENCES users(id),
    assigned_at TEXT NOT NULL,
    started_at TEXT,
    submitted_at TEXT,
    reviewed_by INTEGER REFERENCES users(id),
    reviewed_at TEXT,
    review_note TEXT NOT NULL DEFAULT '',
    closed_at TEXT,
    closed_by INTEGER REFERENCES users(id),
    updated_at TEXT NOT NULL
);
CREATE UNIQUE INDEX IF NOT EXISTS uq_assignments_active ON assignments(photo_id)
    WHERE status IN {_in(ACTIVE_ASSIGNMENT_STATES)};
CREATE INDEX IF NOT EXISTS idx_assignments_user ON assignments(user_id, status);
CREATE TABLE IF NOT EXISTS annotation_locks (
    photo_id INTEGER PRIMARY KEY REFERENCES photos(id) ON DELETE CASCADE,
    user_id INTEGER NOT NULL REFERENCES users(id),
    acquired_at TEXT NOT NULL,
    expires_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS audit_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    at TEXT NOT NULL,
    user_id INTEGER,
    username TEXT,
    role TEXT,
    action TEXT NOT NULL,
    target_type TEXT,
    target_id TEXT,
    detail_json TEXT NOT NULL DEFAULT '{{}}',
    ip TEXT,
    status_code INTEGER
);
CREATE INDEX IF NOT EXISTS idx_audit_at ON audit_log(at);
CREATE INDEX IF NOT EXISTS idx_audit_user ON audit_log(user_id);
"""

# The audit trail is evidence: it can only grow.
AUTH_TRIGGERS = """
CREATE TRIGGER IF NOT EXISTS trg_audit_no_update BEFORE UPDATE ON audit_log
BEGIN SELECT RAISE(ABORT, 'audit log is append-only'); END;
CREATE TRIGGER IF NOT EXISTS trg_audit_no_delete BEFORE DELETE ON audit_log
BEGIN SELECT RAISE(ABORT, 'audit log is append-only'); END;
"""

AUTH_SCHEMA = AUTH_TABLES + AUTH_TRIGGERS

# Bulk AI transcription (v7). Jobs and items are the persistent work queue (they survive restarts);
# ai_usage is the request ledger behind rate limiting and the daily quota; ai_drafts is the permanent
# provenance of every annotation an AI draft was written into (append-only, like the audit log).
BULK_JOB_ACTIVE = ("running", "paused", "quota_wait")
BULK_JOB_STATES = ("running", "paused", "quota_wait", "stopped", "completed")
BULK_ITEM_STATES = ("pending", "running", "done", "failed", "skipped")
AI_TABLES = f"""
CREATE TABLE IF NOT EXISTS ai_jobs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    model TEXT NOT NULL,
    provider TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status IN {_in(BULK_JOB_STATES)}),
    options_json TEXT NOT NULL DEFAULT '{{}}',
    created_at TEXT NOT NULL,
    created_by TEXT NOT NULL,
    started_at TEXT,
    finished_at TEXT,
    updated_at TEXT NOT NULL,
    active_seconds REAL NOT NULL DEFAULT 0,
    pause_reason TEXT,
    resume_at TEXT,
    last_error TEXT
);
CREATE UNIQUE INDEX IF NOT EXISTS uq_ai_jobs_active ON ai_jobs((1))
    WHERE status IN {_in(BULK_JOB_ACTIVE)};
CREATE TABLE IF NOT EXISTS ai_job_items (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    job_id INTEGER NOT NULL REFERENCES ai_jobs(id) ON DELETE CASCADE,
    photo_id INTEGER NOT NULL REFERENCES photos(id),
    position INTEGER NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending' CHECK (status IN {_in(BULK_ITEM_STATES)}),
    attempts INTEGER NOT NULL DEFAULT 0,
    prediction_id INTEGER REFERENCES predictions(id),
    reason TEXT,
    error_kind TEXT,
    error TEXT,
    started_at TEXT,
    finished_at TEXT,
    UNIQUE (job_id, photo_id)
);
CREATE INDEX IF NOT EXISTS idx_ai_items_job ON ai_job_items(job_id, status, position);
CREATE TABLE IF NOT EXISTS ai_usage (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    model TEXT NOT NULL,
    job_id INTEGER,
    photo_id INTEGER,
    requested_at REAL NOT NULL,
    day TEXT NOT NULL,
    outcome TEXT NOT NULL,
    http_status INTEGER,
    prompt_tokens INTEGER,
    output_tokens INTEGER,
    seconds REAL
);
CREATE INDEX IF NOT EXISTS idx_ai_usage_model ON ai_usage(model, day);
CREATE INDEX IF NOT EXISTS idx_ai_usage_time ON ai_usage(model, requested_at);
CREATE TABLE IF NOT EXISTS ai_drafts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    photo_id INTEGER NOT NULL REFERENCES photos(id),
    prediction_id INTEGER NOT NULL REFERENCES predictions(id),
    job_id INTEGER REFERENCES ai_jobs(id),
    provider TEXT NOT NULL,
    model TEXT NOT NULL,
    prompt_version TEXT,
    fields_json TEXT NOT NULL,
    applied_json TEXT NOT NULL,
    warnings_json TEXT NOT NULL DEFAULT '[]',
    annotation_version INTEGER NOT NULL,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_ai_drafts_photo ON ai_drafts(photo_id);
"""

AI_TRIGGERS = """
CREATE TRIGGER IF NOT EXISTS trg_ai_drafts_no_update BEFORE UPDATE ON ai_drafts
BEGIN SELECT RAISE(ABORT, 'ai_drafts is append-only'); END;
CREATE TRIGGER IF NOT EXISTS trg_ai_drafts_no_delete BEFORE DELETE ON ai_drafts
BEGIN SELECT RAISE(ABORT, 'ai_drafts is append-only'); END;
"""

AI_SCHEMA = AI_TABLES + AI_TRIGGERS

# Columns added to existing tables in v6 (who saved each revision; who verified).
V6_COLUMNS = (
    ("annotation_revisions", "user_id", "INTEGER"),
    ("annotation_revisions", "username", "TEXT"),
    ("annotation_revisions", "action", "TEXT"),
    ("annotations", "verified_by", "TEXT"),
)

SCHEMA = f"""
CREATE TABLE IF NOT EXISTS meta (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS cemeteries (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL UNIQUE COLLATE NOCASE,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS photos (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    sha256 TEXT NOT NULL UNIQUE,
    file_name TEXT NOT NULL,
    original_path TEXT NOT NULL,
    source_folder TEXT NOT NULL,
    relative_path TEXT NOT NULL,
    file_size INTEGER NOT NULL,
    format TEXT NOT NULL,
    width INTEGER,
    height INTEGER,
    captured_at TEXT,
    sort_key TEXT NOT NULL,
    imported_at TEXT NOT NULL,
    cemetery_id INTEGER REFERENCES cemeteries(id),
    iphone_base TEXT,
    edit_kind TEXT
);
CREATE INDEX IF NOT EXISTS idx_photos_sort ON photos(sort_key);
CREATE INDEX IF NOT EXISTS idx_photos_cemetery ON photos(cemetery_id);
CREATE INDEX IF NOT EXISTS idx_photos_iphone ON photos(iphone_base);

CREATE TABLE IF NOT EXISTS photo_sources (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    photo_id INTEGER NOT NULL REFERENCES photos(id) ON DELETE CASCADE,
    path TEXT NOT NULL UNIQUE,
    file_name TEXT NOT NULL,
    cemetery_name TEXT,
    first_seen_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_sources_photo ON photo_sources(photo_id);

{annotations_ddl()}
CREATE INDEX IF NOT EXISTS idx_annotations_status ON annotations(status);
CREATE INDEX IF NOT EXISTS idx_annotations_language ON annotations(language);

CREATE TABLE IF NOT EXISTS annotation_revisions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    photo_id INTEGER NOT NULL REFERENCES photos(id) ON DELETE CASCADE,
    version INTEGER NOT NULL,
    status TEXT NOT NULL,
    data TEXT NOT NULL,
    saved_at TEXT NOT NULL,
    user_id INTEGER,
    username TEXT,
    action TEXT
);
CREATE INDEX IF NOT EXISTS idx_revisions_photo ON annotation_revisions(photo_id);

CREATE TABLE IF NOT EXISTS predictions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    photo_id INTEGER NOT NULL REFERENCES photos(id) ON DELETE CASCADE,
    provider TEXT NOT NULL,
    model TEXT NOT NULL,
    prompt_version TEXT,
    fields_json TEXT,
    raw_response TEXT,
    error TEXT,
    created_at TEXT NOT NULL,
    image_sha256 TEXT,
    params_json TEXT,
    cache_key TEXT,
    duration_ms INTEGER,
    stats_json TEXT
);
CREATE INDEX IF NOT EXISTS idx_predictions_photo ON predictions(photo_id);
CREATE INDEX IF NOT EXISTS idx_predictions_cache ON predictions(cache_key);

CREATE TABLE IF NOT EXISTS prediction_reviews (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    prediction_id INTEGER NOT NULL REFERENCES predictions(id) ON DELETE CASCADE,
    photo_id INTEGER NOT NULL REFERENCES photos(id) ON DELETE CASCADE,
    field TEXT NOT NULL,
    source TEXT NOT NULL,
    decision TEXT NOT NULL CHECK (decision IN ('accepted','rejected','corrected')),
    predicted_json TEXT,
    applied_json TEXT,
    annotation_version INTEGER,
    annotator TEXT,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_reviews_photo ON prediction_reviews(photo_id);

CREATE TABLE IF NOT EXISTS import_exclusions (
    path TEXT PRIMARY KEY,
    reason TEXT,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS inventory_scans (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    root TEXT NOT NULL,
    scanned_at TEXT NOT NULL,
    report TEXT NOT NULL
);
{BENCHMARK_SCHEMA}
{LEGACY_SCHEMA}
{AUTH_SCHEMA}
{AI_SCHEMA}
"""


def connect(db_path: Path) -> sqlite3.Connection:
    # One connection per request; FastAPI may open/close it on different worker threads.
    conn = sqlite3.connect(db_path, timeout=10, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA journal_mode = WAL")
    conn.execute("PRAGMA synchronous = NORMAL")
    return conn


def _current_version(conn: sqlite3.Connection) -> int | None:
    has_meta = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='meta'"
    ).fetchone()
    if not has_meta:
        return None
    row = conn.execute("SELECT value FROM meta WHERE key='schema_version'").fetchone()
    return int(row[0]) if row else None


def _backup(conn: sqlite3.Connection, db_path: Path, version: int) -> Path:
    dest_dir = db_path.parent / "backups"
    dest_dir.mkdir(parents=True, exist_ok=True)
    dest = dest_dir / f"{db_path.stem}_v{version}_{datetime.now():%Y%m%d_%H%M%S}.db"
    with sqlite3.connect(dest) as out:
        conn.backup(out)
    out.close()
    return dest


def backup_named(conn: sqlite3.Connection, db_path: Path, label: str) -> Path:
    """Consistent copy of the database in ``<data>/backups`` (e.g. before a data import)."""
    dest_dir = db_path.parent / "backups"
    dest_dir.mkdir(parents=True, exist_ok=True)
    dest = dest_dir / f"{db_path.stem}_{label}_{datetime.now():%Y%m%d_%H%M%S}.db"
    out = sqlite3.connect(dest)
    try:
        conn.backup(out)
    finally:
        out.close()
    return dest


def _migrate_v1_to_v2(conn: sqlite3.Connection) -> None:
    ts = datetime.now().astimezone().isoformat(timespec="seconds")
    conn.execute(
        "CREATE TABLE IF NOT EXISTS cemeteries (id INTEGER PRIMARY KEY AUTOINCREMENT,"
        " name TEXT NOT NULL UNIQUE COLLATE NOCASE, created_at TEXT NOT NULL)"
    )
    conn.execute("ALTER TABLE photos ADD COLUMN cemetery_id INTEGER REFERENCES cemeteries(id)")
    conn.execute("ALTER TABLE photos ADD COLUMN iphone_base TEXT")
    conn.execute("ALTER TABLE photos ADD COLUMN edit_kind TEXT")
    for r in conn.execute("SELECT id, file_name FROM photos").fetchall():
        base, kind = iphone_variant(r["file_name"])
        conn.execute(
            "UPDATE photos SET iphone_base=?, edit_kind=? WHERE id=?", (base, kind, r["id"])
        )

    # Rebuild annotations to add `language` and the Hebrew calendar to CHECK constraints.
    conn.execute(annotations_ddl("annotations_v2"))
    old_cols = [r["name"] for r in conn.execute("PRAGMA table_info(annotations)")]
    cols = ", ".join(old_cols)
    conn.execute(f"INSERT INTO annotations_v2 ({cols}) SELECT {cols} FROM annotations")
    n_old = conn.execute("SELECT COUNT(*) FROM annotations").fetchone()[0]
    n_new = conn.execute("SELECT COUNT(*) FROM annotations_v2").fetchone()[0]
    if n_old != n_new:
        raise RuntimeError(f"Migration copied {n_new} of {n_old} annotations; aborting")
    conn.execute("DROP TABLE annotations")
    conn.execute("ALTER TABLE annotations_v2 RENAME TO annotations")

    conn.execute(
        "CREATE TABLE IF NOT EXISTS photo_sources (id INTEGER PRIMARY KEY AUTOINCREMENT,"
        " photo_id INTEGER NOT NULL REFERENCES photos(id) ON DELETE CASCADE,"
        " path TEXT NOT NULL UNIQUE, file_name TEXT NOT NULL, cemetery_name TEXT,"
        " first_seen_at TEXT NOT NULL)"
    )
    conn.execute(
        "INSERT OR IGNORE INTO photo_sources(photo_id, path, file_name, cemetery_name, first_seen_at)"
        " SELECT id, original_path, file_name, NULL, imported_at FROM photos"
    )
    log.info("Migrated database schema v1 -> v2 at %s", ts)


def _columns(conn: sqlite3.Connection, table: str) -> set[str]:
    return {r["name"] for r in conn.execute(f"PRAGMA table_info({table})")}


def _migrate_v2_to_v3(conn: sqlite3.Connection) -> None:
    """Additional dates in ground truth; cache/stat columns on predictions; review audit table."""
    if "additional_dates" not in _columns(conn, "annotations"):
        conn.execute("ALTER TABLE annotations ADD COLUMN additional_dates TEXT NOT NULL DEFAULT '[]'")
    have = _columns(conn, "predictions")
    for col, typ in (
        ("image_sha256", "TEXT"),
        ("params_json", "TEXT"),
        ("cache_key", "TEXT"),
        ("duration_ms", "INTEGER"),
        ("stats_json", "TEXT"),
    ):
        if col not in have:
            conn.execute(f"ALTER TABLE predictions ADD COLUMN {col} {typ}")
    log.info("Migrated database schema v2 -> v3")


def _migrate_v3_to_v4(conn: sqlite3.Connection) -> None:
    """Benchmark tables and same-grave links. Purely additive: no existing row is changed.

    The triggers are created afterwards by ``init_db`` (``SCHEMA`` is idempotent)."""
    for stmt in BENCHMARK_TABLES.split(";"):
        if stmt.strip():
            conn.execute(stmt)
    log.info("Migrated database schema v3 -> v4")


def _migrate_v4_to_v5(conn: sqlite3.Connection) -> None:
    """Legacy ground-truth tables. Purely additive: no existing row is changed.

    The triggers are created afterwards by ``init_db`` (``SCHEMA`` is idempotent)."""
    for stmt in LEGACY_TABLES.split(";"):
        if stmt.strip():
            conn.execute(stmt)
    log.info("Migrated database schema v4 -> v5")


def _migrate_v5_to_v6(conn: sqlite3.Connection) -> None:
    """Multi-user collaboration: users, sessions, login attempts, assignments, edit locks, audit log,
    plus who-saved columns on revisions and ``verified_by`` on annotations. Purely additive: no
    existing row is changed (new columns are NULL for old rows).

    The triggers are created afterwards by ``init_db`` (``SCHEMA`` is idempotent)."""
    for table, col, typ in V6_COLUMNS:
        if col not in _columns(conn, table):
            conn.execute(f"ALTER TABLE {table} ADD COLUMN {col} {typ}")
    for stmt in AUTH_TABLES.split(";"):
        if stmt.strip():
            conn.execute(stmt)
    log.info("Migrated database schema v5 -> v6")


def _migrate_v6_to_v7(conn: sqlite3.Connection) -> None:
    """Bulk AI transcription: persistent jobs and items, the API request ledger and the append-only
    ``ai_drafts`` provenance table. Purely additive: no existing row or column is touched.

    The triggers are created afterwards by ``init_db`` (``SCHEMA`` is idempotent)."""
    for stmt in AI_TABLES.split(";"):
        if stmt.strip():
            conn.execute(stmt)
    log.info("Migrated database schema v6 -> v7")


MIGRATIONS = {
    1: _migrate_v1_to_v2,
    2: _migrate_v2_to_v3,
    3: _migrate_v3_to_v4,
    4: _migrate_v4_to_v5,
    5: _migrate_v5_to_v6,
    6: _migrate_v6_to_v7,
}


def init_db(db_path: Path) -> None:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    with closing_conn(db_path) as conn:
        version = _current_version(conn)
        if version is not None and version < SCHEMA_VERSION:
            backup = _backup(conn, db_path, version)
            log.info("Backed up database to %s before migrating", backup)
            conn.isolation_level = None  # explicit transaction control
            conn.execute("PRAGMA foreign_keys = OFF")
            conn.execute("BEGIN IMMEDIATE")
            try:
                while version < SCHEMA_VERSION:
                    MIGRATIONS[version](conn)
                    version += 1
                conn.execute(
                    "UPDATE meta SET value=? WHERE key='schema_version'", (str(version),)
                )
                conn.execute("COMMIT")
            except Exception:
                conn.execute("ROLLBACK")
                raise
            finally:
                conn.execute("PRAGMA foreign_keys = ON")
                conn.isolation_level = ""
        conn.executescript(SCHEMA)
        conn.execute(
            "INSERT INTO meta(key, value) VALUES('schema_version', ?) "
            "ON CONFLICT(key) DO NOTHING",
            (str(SCHEMA_VERSION),),
        )
        conn.commit()


@contextmanager
def closing_conn(db_path: Path) -> Iterator[sqlite3.Connection]:
    conn = connect(db_path)
    try:
        yield conn
    finally:
        conn.close()
