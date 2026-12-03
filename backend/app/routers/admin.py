"""Administration: accounts, assignments, team progress, the activity log and backups (admins only)."""
from __future__ import annotations

import json
import sqlite3
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from ..config import Settings
from ..db import ROLES
from ..deps import get_conn, get_settings
from ..security import ADMIN, client_ip
from ..services import auth, backups
from ..services import workflow as wf
from ..services.auth import Principal

router = APIRouter(prefix="/api/admin", tags=["admin"], dependencies=[Depends(ADMIN)])

Role = Literal["admin", "researcher", "annotator"]


class NewUser(BaseModel):
    username: str = Field(min_length=2, max_length=40)
    display_name: str = Field(default="", max_length=120)
    role: Role
    password: str | None = Field(default=None, max_length=auth.MAX_PASSWORD_LENGTH)


class UserUpdate(BaseModel):
    display_name: str | None = Field(default=None, max_length=120)
    role: Role | None = None
    active: bool | None = None


class AssignRequest(BaseModel):
    user_id: int
    photo_ids: list[int] | None = Field(default=None, max_length=2000)
    # Batch mode (photo_ids omitted): the next `count` assignable photos, optionally of one cemetery.
    count: int | None = Field(default=None, ge=1, le=500)
    cemetery_id: int | None = None
    only_pending: bool = True
    reassign: bool = False


class RevokeRequest(BaseModel):
    assignment_ids: list[int] = Field(min_length=1, max_length=2000)


class BackupRequest(BaseModel):
    label: str = Field(default="manual", max_length=40)


def _auth_error(exc: auth.AuthError) -> HTTPException:
    return HTTPException(exc.status, {"message": str(exc)})


def _wf_error(exc: wf.WorkflowError) -> HTTPException:
    return HTTPException(exc.status, {"message": str(exc), **exc.extra})


# --- users ------------------------------------------------------------------------------------------
@router.get("/users")
def list_users(conn: sqlite3.Connection = Depends(get_conn), settings: Settings = Depends(get_settings)) -> list[dict]:
    sessions = auth.active_sessions(conn, settings)
    out = []
    for r in conn.execute("SELECT * FROM users ORDER BY active DESC, role, username COLLATE NOCASE"):
        out.append({**auth.public_user(r), "active_sessions": sessions.get(r["id"], 0),
                    "counts": wf.counts_for_user(conn, r["id"])})
    return out


@router.post("/users", status_code=201)
def create_user(body: NewUser, request: Request, user: Principal = Depends(ADMIN),
                conn: sqlite3.Connection = Depends(get_conn), settings: Settings = Depends(get_settings)) -> dict:
    try:
        created, generated = auth.create_user(conn, settings, body.username, body.role, body.display_name,
                                              body.password, created_by=user.username)
    except auth.AuthError as exc:
        raise _auth_error(exc) from exc
    auth.audit(conn, user, "user.create", "user", created["id"],
               {"username": created["username"], "role": created["role"]}, client_ip(request), 201)
    # The one-time password is shown once, to the administrator, and never stored in clear text.
    return {"user": created, "temporary_password": generated}


@router.patch("/users/{user_id}")
def update_user(user_id: int, body: UserUpdate, request: Request, user: Principal = Depends(ADMIN),
                conn: sqlite3.Connection = Depends(get_conn)) -> dict:
    try:
        before = auth.public_user(auth.get_user(conn, user_id))
        updated = auth.update_user(conn, user_id, user.id, body.display_name, body.role, body.active)
    except auth.AuthError as exc:
        raise _auth_error(exc) from exc
    changes = {k: [before[k], updated[k]] for k in ("display_name", "role", "active") if before[k] != updated[k]}
    action = ("user.disable" if changes.get("active") == [True, False]
              else "user.enable" if changes.get("active") == [False, True] else "user.update")
    auth.audit(conn, user, action, "user", user_id, {"username": updated["username"], "changes": changes},
               client_ip(request), 200)
    return updated


@router.post("/users/{user_id}/reset-password")
def reset_password(user_id: int, request: Request, user: Principal = Depends(ADMIN),
                   conn: sqlite3.Connection = Depends(get_conn), settings: Settings = Depends(get_settings)) -> dict:
    try:
        pw = auth.reset_password(conn, settings, user_id)
        target = auth.public_user(auth.get_user(conn, user_id))
    except auth.AuthError as exc:
        raise _auth_error(exc) from exc
    auth.audit(conn, user, "user.reset_password", "user", user_id, {"username": target["username"]},
               client_ip(request), 200)
    return {"user": target, "temporary_password": pw}


@router.post("/users/{user_id}/revoke-sessions")
def revoke_sessions(user_id: int, request: Request, user: Principal = Depends(ADMIN),
                    conn: sqlite3.Connection = Depends(get_conn)) -> dict:
    try:
        auth.get_user(conn, user_id)
    except auth.AuthError as exc:
        raise _auth_error(exc) from exc
    keep = user.session_hash if user_id == user.id else None
    n = auth.revoke_user_sessions(conn, user_id, except_hash=keep)
    conn.commit()
    auth.audit(conn, user, "user.revoke_sessions", "user", user_id, {"revoked": n}, client_ip(request), 200)
    return {"revoked": n}


# --- assignments & progress ------------------------------------------------------------------------
@router.get("/progress")
def progress(conn: sqlite3.Connection = Depends(get_conn)) -> dict:
    return wf.progress(conn)


@router.get("/assignments")
def assignments(user_id: int | None = None, status: str | None = Query(default=None, max_length=20),
                limit: int = Query(default=500, ge=1, le=5000),
                conn: sqlite3.Connection = Depends(get_conn)) -> list[dict]:
    return wf.list_assignments(conn, user_id, status, limit)


@router.get("/assignable")
def assignable(user_id: int, cemetery_id: int | None = None, only_pending: bool = True,
               conn: sqlite3.Connection = Depends(get_conn)) -> dict:
    """How many photos a batch assignment to this user could pick (and the first ones)."""
    try:
        target = auth.get_user(conn, user_id)
    except auth.AuthError as exc:
        raise _auth_error(exc) from exc
    ids = wf.assignable_photo_ids(conn, target["role"] == "annotator", cemetery_id, only_pending)
    return {"count": len(ids), "first": ids[:20]}


@router.post("/assignments")
def create_assignments(body: AssignRequest, user: Principal = Depends(ADMIN),
                       conn: sqlite3.Connection = Depends(get_conn)) -> dict:
    try:
        if body.photo_ids:
            return wf.assign(conn, user, body.user_id, body.photo_ids, body.reassign)
        if body.count:
            return wf.assign_batch(conn, user, body.user_id, body.count, body.cemetery_id, body.only_pending)
    except wf.WorkflowError as exc:
        raise _wf_error(exc) from exc
    except auth.AuthError as exc:
        raise _auth_error(exc) from exc
    raise HTTPException(422, {"message": "Give photo_ids, or a count for a batch assignment."})


@router.post("/assignments/revoke")
def revoke_assignments(body: RevokeRequest, user: Principal = Depends(ADMIN),
                       conn: sqlite3.Connection = Depends(get_conn)) -> dict:
    return {"revoked": wf.revoke(conn, user, body.assignment_ids)}


# --- activity log -------------------------------------------------------------------------------------
@router.get("/audit")
def audit_log(
    user_id: int | None = None,
    action: str | None = Query(default=None, max_length=60),
    target_type: str | None = Query(default=None, max_length=30),
    target_id: str | None = Query(default=None, max_length=60),
    before_id: int | None = None,
    limit: int = Query(default=200, ge=1, le=1000),
    conn: sqlite3.Connection = Depends(get_conn),
) -> dict:
    where, params = [], []
    if user_id is not None:
        where.append("user_id=?")
        params.append(user_id)
    if action:
        where.append("action LIKE ?")
        params.append(action.replace("%", "") + "%")
    if target_type:
        where.append("target_type=?")
        params.append(target_type)
    if target_id:
        where.append("target_id=?")
        params.append(target_id)
    if before_id:
        where.append("id < ?")
        params.append(before_id)
    rows = conn.execute(
        f"SELECT * FROM audit_log{' WHERE ' + ' AND '.join(where) if where else ''} ORDER BY id DESC LIMIT ?",
        (*params, limit),
    ).fetchall()
    entries = [{**dict(r), "detail": json.loads(r["detail_json"] or "{}")} for r in rows]
    for e in entries:
        e.pop("detail_json", None)
    actions = [r[0] for r in conn.execute("SELECT DISTINCT action FROM audit_log ORDER BY action")]
    return {"entries": entries, "actions": actions, "next_before_id": entries[-1]["id"] if len(entries) == limit else None}


@router.get("/photos/{photo_id}/history")
def photo_history(photo_id: int, conn: sqlite3.Connection = Depends(get_conn)) -> dict:
    """Who changed this photo's annotation and when, plus its assignments and review decisions."""
    revisions = [
        dict(r) for r in conn.execute(
            "SELECT version, status, saved_at, username, action FROM annotation_revisions WHERE photo_id=?"
            " ORDER BY version DESC", (photo_id,))
    ]
    assigns = wf.list_assignments(conn)  # small table; filter in Python to reuse the shape
    events = [
        {**dict(r), "detail": json.loads(r["detail_json"] or "{}")}
        for r in conn.execute(
            "SELECT id, at, username, action, detail_json FROM audit_log WHERE target_type='photo' AND target_id=?"
            " ORDER BY id DESC LIMIT 200", (str(photo_id),))
    ]
    for e in events:
        e.pop("detail_json", None)
    return {"revisions": revisions, "assignments": [a for a in assigns if a["photo_id"] == photo_id],
            "events": events}


# --- backups -----------------------------------------------------------------------------------------
@router.get("/backups")
def list_backups(settings: Settings = Depends(get_settings)) -> dict:
    return {
        "backups": backups.list_backups(settings.backup_dir),
        "automatic": {"interval_hours": settings.backup_interval_hours, "keep": settings.backup_keep},
        "restore_command": "powershell -ExecutionPolicy Bypass -File scripts\\restore-db.ps1 -Backup <file name>",
    }


@router.post("/backups", status_code=201)
def create_backup(body: BackupRequest, request: Request, user: Principal = Depends(ADMIN),
                  conn: sqlite3.Connection = Depends(get_conn), settings: Settings = Depends(get_settings)) -> dict:
    try:
        info = backups.create(settings.db_path, body.label or "manual")
    except backups.BackupError as exc:
        raise HTTPException(500, {"message": str(exc)}) from exc
    auth.audit(conn, user, "backup.create", "backup", info["name"], {"sha256": info["sha256"]}, client_ip(request), 201)
    return info


@router.get("/backups/{name}/download")
def download_backup(name: str, settings: Settings = Depends(get_settings)):
    try:
        path = backups.resolve(settings.backup_dir, name)
    except backups.BackupError as exc:
        raise HTTPException(404, {"message": str(exc)}) from exc
    return FileResponse(path, media_type="application/vnd.sqlite3", filename=path.name)


@router.get("/roles")
def roles() -> list[dict]:
    return [{"role": r, "label": auth.ROLE_LABELS[r]} for r in ROLES]
