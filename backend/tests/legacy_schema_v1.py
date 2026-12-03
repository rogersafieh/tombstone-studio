"""Frozen copy of the schema-version-1 DDL, used to test migrations. Do not edit."""
TEXT_FIELDS = ("full_name", "birth_date", "death_date", "inscription", "grave_id")
DATE_FIELDS = ("birth_date", "death_date")


def _field_columns() -> str:
    cols = []
    for f in TEXT_FIELDS:
        cols.append(f"{f} TEXT NOT NULL DEFAULT ''")
        cols.append(
            f"{f}_state TEXT NOT NULL DEFAULT 'unset' CHECK ({f}_state IN "
            "('unset','legible','partially_legible','unreadable','not_present'))"
        )
    for f in DATE_FIELDS:
        cols.append(
            f"{f}_calendar TEXT NOT NULL DEFAULT 'unknown' CHECK ({f}_calendar IN "
            "('hijri','gregorian','unknown'))"
        )
    return ",\n    ".join(cols)


SCHEMA_V1 = f"""
CREATE TABLE IF NOT EXISTS meta (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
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
    imported_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_photos_sort ON photos(sort_key);

CREATE TABLE IF NOT EXISTS annotations (
    photo_id INTEGER PRIMARY KEY REFERENCES photos(id) ON DELETE CASCADE,
    status TEXT NOT NULL DEFAULT 'pending'
        CHECK (status IN ('pending','in_progress','verified')),
    {_field_columns()},
    notes TEXT NOT NULL DEFAULT '',
    annotator TEXT,
    version INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    verified_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_annotations_status ON annotations(status);

CREATE TABLE IF NOT EXISTS annotation_revisions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    photo_id INTEGER NOT NULL REFERENCES photos(id) ON DELETE CASCADE,
    version INTEGER NOT NULL,
    status TEXT NOT NULL,
    data TEXT NOT NULL,
    saved_at TEXT NOT NULL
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
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_predictions_photo ON predictions(photo_id);
"""


