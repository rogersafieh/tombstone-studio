"""Ground-truth annotation workflow.

Status lifecycle
----------------
pending      -> in_progress   automatically on the first saved change
in_progress  -> verified      explicit action, only if every field is resolved
verified     -> in_progress   automatically if the content is edited, or explicit "reopen"
"""
from __future__ import annotations

import json
import sqlite3

from ..db import DATE_FIELDS, TEXT_FIELDS
from ..schemas import (
    TEXT_STATES,
    Annotation,
    AnnotationFields,
    FieldState,
    Language,
    Status,
    ValidationProblem,
)
from .importer import now_iso

FIELD_LABELS = {
    "full_name": "Full name",
    "birth_date": "Birth date",
    "death_date": "Death date",
    "inscription": "Complete inscription",
    "grave_id": "Grave ID",
}


class NotFound(LookupError):
    pass


class VersionConflict(RuntimeError):
    def __init__(self, current_version: int):
        super().__init__(f"Annotation was modified elsewhere (current version {current_version}).")
        self.current_version = current_version


class VerificationFailed(ValueError):
    def __init__(self, problems: list[ValidationProblem]):
        # Name every problem so the person knows exactly what to fix (shown as is in the UI).
        super().__init__("Not complete yet. " + " ".join(p.message for p in problems))
        self.problems = problems


def _row_to_annotation(row: sqlite3.Row) -> Annotation:
    data: dict = {
        "photo_id": row["photo_id"],
        "status": row["status"],
        "annotator": row["annotator"],
        "version": row["version"],
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
        "verified_at": row["verified_at"],
        "verified_by": row["verified_by"] if "verified_by" in row.keys() else None,
        "notes": row["notes"],
        "language": row["language"],
        "additional_dates": json.loads(row["additional_dates"] or "[]"),
    }
    for f in TEXT_FIELDS:
        data[f] = {"value": row[f], "state": row[f"{f}_state"]}
    for f in DATE_FIELDS:
        data[f]["calendar"] = row[f"{f}_calendar"]
    return Annotation.model_validate(data)


def get_annotation(conn: sqlite3.Connection, photo_id: int) -> Annotation:
    row = conn.execute("SELECT * FROM annotations WHERE photo_id = ?", (photo_id,)).fetchone()
    if row is None:
        raise NotFound(f"Photo {photo_id} not found")
    return _row_to_annotation(row)


def _content(fields: AnnotationFields) -> dict:
    return fields.model_dump(
        mode="json", include=set(TEXT_FIELDS) | {"notes", "language", "additional_dates"}
    )


def validate_complete(fields: AnnotationFields) -> list[ValidationProblem]:
    problems: list[ValidationProblem] = []
    if fields.language == Language.UNSET:
        problems.append(
            ValidationProblem(
                field="language",
                message="Language: choose Arabic, Hebrew, mixed or unknown.",
            )
        )
    for f in TEXT_FIELDS:
        fv = getattr(fields, f)
        label = FIELD_LABELS[f]
        if fv.state == FieldState.UNSET and f == "grave_id":
            continue  # optional: the editor no longer shows it, since almost no stone carries one
        if fv.state == FieldState.UNSET:
            problems.append(
                ValidationProblem(
                    field=f,
                    message=f"{label}: enter the text or mark it as unreadable / not present.",
                )
            )
        elif fv.state in TEXT_STATES and not fv.value:
            problems.append(ValidationProblem(field=f, message=f"{label}: text is empty."))
    return problems


def _check_version(current: Annotation, expected: int | None) -> None:
    if expected is not None and expected != current.version:
        raise VersionConflict(current.version)


def _write(
    conn: sqlite3.Connection,
    photo_id: int,
    fields: AnnotationFields,
    status: Status,
    version: int,
    verified_at: str | None,
    annotator: str | None,
    *,
    actor: str | None = None,
    user_id: int | None = None,
    action: str = "save",
    verified_by: str | None = None,
    commit: bool = True,
) -> None:
    """``annotator`` = last person who changed the content; ``actor`` = who made this revision."""
    ts = now_iso()
    sets = [
        "status=?", "language=?", "notes=?", "annotator=?", "version=?", "updated_at=?",
        "verified_at=?", "additional_dates=?", "verified_by=?",
    ]
    params: list = [
        status.value, fields.language.value, fields.notes, annotator, version, ts, verified_at,
        json.dumps(
            [d.model_dump(mode="json") for d in fields.additional_dates], ensure_ascii=False
        ),
        verified_by,
    ]
    for f in TEXT_FIELDS:
        fv = getattr(fields, f)
        sets += [f"{f}=?", f"{f}_state=?"]
        params += [fv.value, fv.state.value]
    for f in DATE_FIELDS:
        sets.append(f"{f}_calendar=?")
        params.append(getattr(fields, f).calendar.value)
    params.append(photo_id)
    conn.execute(f"UPDATE annotations SET {', '.join(sets)} WHERE photo_id=?", params)
    conn.execute(
        "INSERT INTO annotation_revisions(photo_id, version, status, data, saved_at, user_id, username,"
        " action) VALUES (?,?,?,?,?,?,?,?)",
        (photo_id, version, status.value, json.dumps(_content(fields), ensure_ascii=False), ts,
         user_id, actor or annotator, action),
    )
    if commit:
        conn.commit()


def save_annotation(
    conn: sqlite3.Connection,
    photo_id: int,
    fields: AnnotationFields,
    expected_version: int | None,
    annotator: str,
    *,
    user_id: int | None = None,
    action: str = "save",
    commit: bool = True,
) -> Annotation:
    """``commit=False`` lets a caller write related rows in the same transaction (bulk AI drafts)."""
    current = get_annotation(conn, photo_id)
    _check_version(current, expected_version)
    if _content(fields) == _content(current):
        return current  # no-op save; do not bump version or demote verification

    if current.status == Status.VERIFIED:
        status, verified_at = Status.IN_PROGRESS, None  # edits revoke verification
    elif current.status == Status.PENDING:
        status, verified_at = Status.IN_PROGRESS, None
    else:
        status, verified_at = current.status, current.verified_at
    _write(conn, photo_id, fields, status, current.version + 1, verified_at, annotator,
           user_id=user_id, action=action, commit=commit)
    return get_annotation(conn, photo_id)


def verify_annotation(
    conn: sqlite3.Connection,
    photo_id: int,
    expected_version: int | None,
    reviewer: str,
    *,
    user_id: int | None = None,
) -> Annotation:
    current = get_annotation(conn, photo_id)
    _check_version(current, expected_version)
    problems = validate_complete(current)
    if problems:
        raise VerificationFailed(problems)
    if current.status == Status.VERIFIED:
        return current
    # The transcriber stays in `annotator`; the reviewer is recorded in `verified_by`.
    _write(conn, photo_id, current, Status.VERIFIED, current.version + 1, now_iso(),
           current.annotator or reviewer, actor=reviewer, user_id=user_id, action="verify",
           verified_by=reviewer)
    return get_annotation(conn, photo_id)


def reopen_annotation(
    conn: sqlite3.Connection,
    photo_id: int,
    expected_version: int | None,
    reviewer: str,
    *,
    user_id: int | None = None,
) -> Annotation:
    current = get_annotation(conn, photo_id)
    _check_version(current, expected_version)
    if current.status != Status.VERIFIED:
        return current
    _write(conn, photo_id, current, Status.IN_PROGRESS, current.version + 1, None,
           current.annotator or reviewer, actor=reviewer, user_id=user_id, action="reopen")
    return get_annotation(conn, photo_id)


def list_revisions(conn: sqlite3.Connection, photo_id: int) -> list[dict]:
    get_annotation(conn, photo_id)
    rows = conn.execute(
        "SELECT version, status, data, saved_at, username, action FROM annotation_revisions"
        " WHERE photo_id=? ORDER BY version DESC",
        (photo_id,),
    ).fetchall()
    return [
        {
            "version": r["version"],
            "status": r["status"],
            "data": json.loads(r["data"]),
            "saved_at": r["saved_at"],
            "saved_by": r["username"],
            "action": r["action"] or "save",
        }
        for r in rows
    ]
