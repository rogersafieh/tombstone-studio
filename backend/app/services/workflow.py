"""Photograph assignments, per-photo access control, editing locks and the review workflow.

Assignment states (``assignments.status``)::

    assigned --(first save)--> in_progress --(submit)--> submitted --(approve)--> approved
                                   ^                         |
                                   +-------(return)----------+  -> returned --(submit)--> submitted
    any active state --(administrator)--> revoked

* At most one *active* assignment (assigned / in_progress / submitted / returned) per photo
  (partial unique index).
* An annotator sees only photos assigned to them, never a benchmark photo (draft or frozen), its
  same-grave group or its catalogue siblings (``legacy.protected_photos``). Photos that become
  protected after they were assigned disappear from the annotator's view.
* Photos whose annotation already holds values taken from AI predictions or legacy data are never
  assigned to annotators (independent transcription), nor are verified photos.
* Approval = verification, done by a reviewer (administrator or researcher) who is not the assignee.
  Nothing is ever approved or verified automatically.
"""
from __future__ import annotations

import sqlite3
from datetime import timedelta

from ..config import Settings
from ..db import ACTIVE_ASSIGNMENT_STATES
from . import annotations as ann_svc
from .auth import Principal, audit, get_user, iso, parse_ts, utcnow

EDITABLE_STATES = ("assigned", "in_progress", "returned")
VISIBLE_STATES = (*ACTIVE_ASSIGNMENT_STATES, "approved")
STATE_LABELS = {
    "assigned": "Assigned",
    "in_progress": "In progress",
    "submitted": "Submitted",
    "returned": "Returned for correction",
    "approved": "Approved",
    "revoked": "Revoked",
}
_ACTIVE_SQL = "(" + ",".join(f"'{s}'" for s in ACTIVE_ASSIGNMENT_STATES) + ")"
_VISIBLE_SQL = "(" + ",".join(f"'{s}'" for s in VISIBLE_STATES) + ")"


class PhotoHidden(LookupError):
    """The photo does not exist for this user (annotators: not assigned, or a benchmark photo)."""


class WorkflowError(Exception):
    def __init__(self, status: int, message: str, **extra):
        super().__init__(message)
        self.status = status
        self.extra = extra


class Locked(WorkflowError):
    def __init__(self, holder: str, expires_at: str):
        super().__init__(423, f"{holder} is editing this photo right now. Try again when they are done.",
                         locked_by=holder, expires_at=expires_at)


def _protected(conn: sqlite3.Connection) -> dict[int, str]:
    from .legacy import protected_photos  # local import: avoids an import cycle

    return protected_photos(conn)


def assisted_photo_ids(conn: sqlite3.Connection) -> set[int]:
    """Photos whose annotation contains values a human took from AI predictions or legacy data."""
    ids = {r[0] for r in conn.execute(
        "SELECT DISTINCT photo_id FROM prediction_reviews WHERE decision IN ('accepted','corrected')")}
    ids |= {r[0] for r in conn.execute(
        "SELECT DISTINCT photo_id FROM legacy_reviews WHERE decision IN ('accepted','edited')")}
    ids |= {r[0] for r in conn.execute("SELECT DISTINCT photo_id FROM ai_drafts")}  # bulk AI drafts
    return ids


# --- lookups -------------------------------------------------------------------------------------------
def active_assignment(conn: sqlite3.Connection, photo_id: int) -> sqlite3.Row | None:
    return conn.execute(
        f"SELECT a.*, u.username, u.display_name FROM assignments a JOIN users u ON u.id=a.user_id"
        f" WHERE a.photo_id=? AND a.status IN {_ACTIVE_SQL}",
        (photo_id,),
    ).fetchone()


def user_assignment(conn: sqlite3.Connection, user_id: int, photo_id: int) -> sqlite3.Row | None:
    """The user's current (or, after approval, last) assignment of this photo."""
    return conn.execute(
        f"SELECT a.*, u.username, u.display_name FROM assignments a JOIN users u ON u.id=a.user_id"
        f" WHERE a.photo_id=? AND a.user_id=? AND a.status IN {_VISIBLE_SQL}"
        " ORDER BY (a.status IN ('assigned','in_progress','submitted','returned')) DESC, a.id DESC LIMIT 1",
        (photo_id, user_id),
    ).fetchone()


def _name(conn: sqlite3.Connection, user_id: int | None) -> str | None:
    if user_id is None:
        return None
    r = conn.execute("SELECT username, display_name FROM users WHERE id=?", (user_id,)).fetchone()
    return (r["display_name"] or r["username"]) if r else None


def assignment_public(conn: sqlite3.Connection, a: sqlite3.Row | None) -> dict | None:
    if a is None:
        return None
    return {
        "id": a["id"],
        "photo_id": a["photo_id"],
        "status": a["status"],
        "status_label": STATE_LABELS[a["status"]],
        "user_id": a["user_id"],
        "assignee": a["display_name"] or a["username"],
        "assignee_username": a["username"],
        "assigned_at": a["assigned_at"],
        "assigned_by": _name(conn, a["assigned_by"]),
        "started_at": a["started_at"],
        "submitted_at": a["submitted_at"],
        "reviewed_at": a["reviewed_at"],
        "reviewer": _name(conn, a["reviewed_by"]),
        "review_note": a["review_note"],
        "updated_at": a["updated_at"],
    }


def visible_photo_ids(conn: sqlite3.Connection, user: Principal) -> list[int] | None:
    """Photos this user may open, in work order. ``None`` = every photo (staff)."""
    if user.is_staff:
        return None
    protected = _protected(conn)
    rows = conn.execute(
        f"SELECT a.photo_id, MAX(a.id) last FROM assignments a JOIN photos p ON p.id=a.photo_id"
        f" WHERE a.user_id=? AND a.status IN {_VISIBLE_SQL} GROUP BY a.photo_id"
        " ORDER BY MIN(a.assigned_at), MIN(p.sort_key), a.photo_id",
        (user.id,),
    ).fetchall()
    return [r["photo_id"] for r in rows if r["photo_id"] not in protected]


def check_read(conn: sqlite3.Connection, user: Principal, photo_id: int) -> sqlite3.Row | None:
    """Raise ``PhotoHidden`` unless the user may see this photo. Returns the user's assignment."""
    if conn.execute("SELECT 1 FROM photos WHERE id=?", (photo_id,)).fetchone() is None:
        raise PhotoHidden(f"Photo {photo_id} not found")
    if user.is_staff:
        return active_assignment(conn, photo_id)
    a = user_assignment(conn, user.id, photo_id)
    if a is None or photo_id in _protected(conn):
        raise PhotoHidden(f"Photo {photo_id} not found")
    return a


def check_write(conn: sqlite3.Connection, user: Principal, photo_id: int) -> sqlite3.Row | None:
    """Raise unless the user may change this photo's annotation now."""
    a = check_read(conn, user, photo_id)
    if user.is_staff:
        return a
    if a is None or a["status"] not in EDITABLE_STATES:
        status = a["status"] if a else None
        msg = (
            "This photo has been submitted for review and is read-only until a reviewer returns it."
            if status == "submitted" else "This photo has been approved and can no longer be edited."
        )
        raise WorkflowError(409, msg, read_only=True, assignment_status=status)
    return a


def guard_assisted_apply(conn: sqlite3.Connection, settings: Settings, user: Principal, photo_id: int) -> None:
    """Before a reviewer applies an AI or legacy value: never into a photo an annotator is transcribing
    independently, and never while someone else is editing it."""
    a = active_assignment(conn, photo_id)
    if a is not None and a["user_id"] != user.id:
        role = conn.execute("SELECT role FROM users WHERE id=?", (a["user_id"],)).fetchone()["role"]
        if role == "annotator":
            raise WorkflowError(
                409, f"This photo is assigned to {a['display_name'] or a['username']} for independent "
                     "transcription. AI and legacy values cannot be applied to it.", assigned=True)
    acquire_lock(conn, settings, user, photo_id)


def after_save(conn: sqlite3.Connection, user: Principal, assignment: sqlite3.Row | None) -> None:
    """First save by the assignee moves the assignment from 'assigned' to 'in_progress'."""
    if assignment is not None and assignment["user_id"] == user.id and assignment["status"] == "assigned":
        ts = iso(utcnow())
        conn.execute(
            "UPDATE assignments SET status='in_progress', started_at=?, updated_at=? WHERE id=?",
            (ts, ts, assignment["id"]),
        )
        conn.commit()


def permissions(conn: sqlite3.Connection, user: Principal, photo_id: int, a: sqlite3.Row | None,
                verified: bool) -> dict:
    mine = a is not None and a["user_id"] == user.id
    status = a["status"] if a is not None else None
    can_edit = (user.is_staff or (mine and status in EDITABLE_STATES))
    reason = None
    if not can_edit:
        reason = ("Submitted for review: read-only until a reviewer returns it." if status == "submitted"
                  else "Approved: this photo is complete.")
    return {
        "can_edit": can_edit,
        "can_submit": mine and status in EDITABLE_STATES and not verified,
        "can_review": user.is_staff and status == "submitted" and not mine,
        "can_verify": user.is_staff and (a is None or status == "submitted") and not mine,
        "can_manage": user.is_staff,
        "read_only_reason": reason,
    }


# --- editing locks --------------------------------------------------------------------------------------
def lock_info(conn: sqlite3.Connection, photo_id: int, user: Principal | None = None) -> dict | None:
    r = conn.execute(
        "SELECT l.*, u.username, u.display_name FROM annotation_locks l JOIN users u ON u.id=l.user_id"
        " WHERE l.photo_id=?",
        (photo_id,),
    ).fetchone()
    if r is None or parse_ts(r["expires_at"]) <= utcnow():
        return None
    return {
        "user_id": r["user_id"],
        "holder": r["display_name"] or r["username"],
        "expires_at": r["expires_at"],
        "mine": user is not None and r["user_id"] == user.id,
    }


def acquire_lock(conn: sqlite3.Connection, settings: Settings, user: Principal, photo_id: int) -> dict:
    """Take or renew the editing lock (expires after ``lock_ttl_seconds`` unless renewed)."""
    held = lock_info(conn, photo_id)
    if held and held["user_id"] != user.id:
        raise Locked(held["holder"], held["expires_at"])
    now = utcnow()
    conn.execute(
        "INSERT INTO annotation_locks(photo_id, user_id, acquired_at, expires_at) VALUES (?,?,?,?)"
        " ON CONFLICT(photo_id) DO UPDATE SET user_id=excluded.user_id, expires_at=excluded.expires_at,"
        " acquired_at=CASE WHEN annotation_locks.user_id=excluded.user_id THEN annotation_locks.acquired_at"
        " ELSE excluded.acquired_at END",
        (photo_id, user.id, iso(now), iso(now + timedelta(seconds=settings.lock_ttl_seconds))),
    )
    conn.commit()
    return lock_info(conn, photo_id, user)  # type: ignore[return-value]


def release_lock(conn: sqlite3.Connection, user: Principal, photo_id: int) -> None:
    conn.execute("DELETE FROM annotation_locks WHERE photo_id=? AND user_id=?", (photo_id, user.id))
    conn.commit()


def _clear_locks(conn: sqlite3.Connection, photo_id: int) -> None:
    """A review decision ends every editing session on the photo (the next editor must not wait for a TTL)."""
    conn.execute("DELETE FROM annotation_locks WHERE photo_id=?", (photo_id,))


# --- assignment management ---------------------------------------------------------------------------
def _target_user(conn: sqlite3.Connection, user_id: int) -> sqlite3.Row:
    u = get_user(conn, user_id)
    if not u["active"]:
        raise WorkflowError(422, f"{u['username']} is disabled; enable the account before assigning work.")
    return u


def assign(conn: sqlite3.Connection, actor: Principal, user_id: int, photo_ids: list[int],
           reassign: bool = False) -> dict:
    target = _target_user(conn, user_id)
    to_annotator = target["role"] == "annotator"
    protected = _protected(conn)
    assisted = assisted_photo_ids(conn)
    assigned, skipped = [], []
    seen: set[int] = set()
    ts = iso(utcnow())
    for pid in photo_ids:
        if pid in seen:
            continue
        seen.add(pid)
        row = conn.execute(
            "SELECT p.id, a.status FROM photos p JOIN annotations a ON a.photo_id=p.id WHERE p.id=?", (pid,)
        ).fetchone()
        reason = None
        if row is None:
            reason = "photo not found"
        elif row["status"] == "verified":
            reason = "already verified (reopen it first)"
        elif to_annotator and pid in protected:
            reason = "benchmark photo: never shown to annotators"
        elif to_annotator and pid in assisted:
            reason = "already holds values taken from AI or legacy data (annotators transcribe independently)"
        if reason is None:
            cur = active_assignment(conn, pid)
            if cur is not None:
                if cur["user_id"] == user_id:
                    reason = "already assigned to this user"
                elif not reassign:
                    reason = f"already assigned to {cur['display_name'] or cur['username']}"
                else:
                    conn.execute(
                        "UPDATE assignments SET status='revoked', closed_at=?, closed_by=?, updated_at=? WHERE id=?",
                        (ts, actor.id, ts, cur["id"]),
                    )
        if reason:
            skipped.append({"photo_id": pid, "reason": reason})
            continue
        conn.execute(
            "INSERT INTO assignments(photo_id, user_id, status, assigned_by, assigned_at, updated_at)"
            " VALUES (?,?,'assigned',?,?,?)",
            (pid, user_id, actor.id, ts, ts),
        )
        assigned.append(pid)
    audit(conn, actor, "assignment.create", "user", user_id,
          {"assignee": target["username"], "photo_ids": assigned, "skipped": len(skipped), "reassign": reassign},
          commit=False)
    conn.commit()
    return {"assigned": assigned, "skipped": skipped}


def assignable_photo_ids(conn: sqlite3.Connection, for_annotator: bool, cemetery_id: int | None = None,
                         only_pending: bool = True) -> list[int]:
    protected = _protected(conn) if for_annotator else {}
    assisted = assisted_photo_ids(conn) if for_annotator else set()
    where = [f"p.id NOT IN (SELECT photo_id FROM assignments WHERE status IN {_ACTIVE_SQL})",
             "a.status != 'verified'"]
    params: list = []
    if only_pending:
        where.append("a.status = 'pending'")
    if cemetery_id is not None:
        where.append("p.cemetery_id IS ?" if cemetery_id == 0 else "p.cemetery_id = ?")
        params.append(None if cemetery_id == 0 else cemetery_id)
    rows = conn.execute(
        "SELECT p.id FROM photos p JOIN annotations a ON a.photo_id=p.id"
        " LEFT JOIN cemeteries c ON c.id=p.cemetery_id"
        f" WHERE {' AND '.join(where)} ORDER BY (c.name IS NULL), c.name COLLATE NOCASE, p.sort_key, p.id",
        params,
    ).fetchall()
    return [r["id"] for r in rows if r["id"] not in protected and r["id"] not in assisted]


def assign_batch(conn: sqlite3.Connection, actor: Principal, user_id: int, count: int,
                 cemetery_id: int | None = None, only_pending: bool = True) -> dict:
    target = _target_user(conn, user_id)
    ids = assignable_photo_ids(conn, target["role"] == "annotator", cemetery_id, only_pending)[:count]
    return assign(conn, actor, user_id, ids)


def revoke(conn: sqlite3.Connection, actor: Principal, assignment_ids: list[int]) -> int:
    ts = iso(utcnow())
    n = 0
    for aid in assignment_ids:
        cur = conn.execute(
            f"UPDATE assignments SET status='revoked', closed_at=?, closed_by=?, updated_at=?"
            f" WHERE id=? AND status IN {_ACTIVE_SQL}",
            (ts, actor.id, ts, aid),
        )
        n += cur.rowcount
    audit(conn, actor, "assignment.revoke", "assignment", ",".join(map(str, assignment_ids))[:500],
          {"revoked": n}, commit=False)
    conn.commit()
    return n


# --- submit / review ---------------------------------------------------------------------------------
def submit(conn: sqlite3.Connection, user: Principal, photo_id: int, expected_version: int | None) -> dict:
    a = check_read(conn, user, photo_id)
    if a is None or a["user_id"] != user.id:
        raise WorkflowError(409, "Only the person this photo is assigned to can submit it.")
    if a["status"] not in EDITABLE_STATES:
        raise WorkflowError(409, f"This photo is already {STATE_LABELS[a['status']].lower()}.")
    current = ann_svc.get_annotation(conn, photo_id)
    ann_svc._check_version(current, expected_version)
    problems = ann_svc.validate_complete(current)
    if problems:
        raise ann_svc.VerificationFailed(problems)
    ts = iso(utcnow())
    conn.execute(
        "UPDATE assignments SET status='submitted', submitted_at=?, updated_at=?,"
        " started_at=COALESCE(started_at, ?) WHERE id=?",
        (ts, ts, ts, a["id"]),
    )
    audit(conn, user, "assignment.submit", "photo", photo_id, {"assignment": a["id"], "version": current.version},
          commit=False)
    conn.commit()
    release_lock(conn, user, photo_id)
    return assignment_public(conn, active_assignment(conn, photo_id))  # type: ignore[return-value]


def _submitted(conn: sqlite3.Connection, reviewer: Principal, photo_id: int) -> sqlite3.Row:
    a = active_assignment(conn, photo_id)
    if a is None or a["status"] != "submitted":
        raise WorkflowError(409, "This photo has not been submitted for review.")
    if a["user_id"] == reviewer.id:
        raise WorkflowError(403, "A different reviewer must review your own submission.")
    return a


def approve(conn: sqlite3.Connection, reviewer: Principal, photo_id: int, expected_version: int | None):
    a = _submitted(conn, reviewer, photo_id)
    annotation = ann_svc.verify_annotation(conn, photo_id, expected_version, reviewer.username, user_id=reviewer.id)
    ts = iso(utcnow())
    conn.execute(
        "UPDATE assignments SET status='approved', reviewed_by=?, reviewed_at=?, closed_at=?, closed_by=?,"
        " updated_at=? WHERE id=?",
        (reviewer.id, ts, ts, reviewer.id, ts, a["id"]),
    )
    audit(conn, reviewer, "review.approve", "photo", photo_id,
          {"assignment": a["id"], "assignee": a["username"], "version": annotation.version}, commit=False)
    _clear_locks(conn, photo_id)
    conn.commit()
    return annotation


def return_for_correction(conn: sqlite3.Connection, reviewer: Principal, photo_id: int, note: str) -> dict:
    note = (note or "").strip()
    if len(note) < 3:
        raise WorkflowError(422, "Explain what needs to be corrected.")
    a = _submitted(conn, reviewer, photo_id)
    ts = iso(utcnow())
    conn.execute(
        "UPDATE assignments SET status='returned', reviewed_by=?, reviewed_at=?, review_note=?, updated_at=?"
        " WHERE id=?",
        (reviewer.id, ts, note[:4000], ts, a["id"]),
    )
    audit(conn, reviewer, "review.return", "photo", photo_id,
          {"assignment": a["id"], "assignee": a["username"], "note": note[:4000]}, commit=False)
    _clear_locks(conn, photo_id)
    conn.commit()
    return assignment_public(conn, active_assignment(conn, photo_id))  # type: ignore[return-value]


def verify_guard(conn: sqlite3.Connection, reviewer: Principal, photo_id: int) -> sqlite3.Row | None:
    """Direct verification is allowed for unassigned photos; an assigned photo is verified by
    approving its submission (so the annotator's work is never verified half-way)."""
    a = active_assignment(conn, photo_id)
    if a is None:
        return None
    if a["status"] != "submitted":
        raise WorkflowError(
            409, f"This photo is assigned to {a['display_name'] or a['username']} "
                 f"({STATE_LABELS[a['status']].lower()}). Verify it after it has been submitted, "
                 "or revoke the assignment first.")
    return _submitted(conn, reviewer, photo_id)


# --- overviews ---------------------------------------------------------------------------------------
def my_assignments(conn: sqlite3.Connection, user: Principal) -> list[dict]:
    visible = visible_photo_ids(conn, user)
    order = {pid: i for i, pid in enumerate(visible or [])}
    out = []
    for pid in visible or []:
        a = user_assignment(conn, user.id, pid)
        row = conn.execute(
            "SELECT p.id, p.width, p.height, c.name cemetery, an.status ann_status, an.full_name, an.language,"
            " an.updated_at FROM photos p JOIN annotations an ON an.photo_id=p.id"
            " LEFT JOIN cemeteries c ON c.id=p.cemetery_id WHERE p.id=?",
            (pid,),
        ).fetchone()
        out.append({
            "photo_id": pid,
            "position": order[pid] + 1,
            "cemetery": row["cemetery"],
            "language": row["language"],
            "full_name": row["full_name"],
            "annotation_status": row["ann_status"],
            "updated_at": row["updated_at"],
            "assignment": assignment_public(conn, a),
        })
    return out


def counts_for_user(conn: sqlite3.Connection, user_id: int, hide: set[int] | None = None) -> dict:
    counts = {s: 0 for s in ("assigned", "in_progress", "submitted", "returned", "approved", "revoked")}
    for r in conn.execute("SELECT photo_id, status FROM assignments WHERE user_id=?", (user_id,)):
        if hide and r["photo_id"] in hide:
            continue
        counts[r["status"]] += 1
    counts["open"] = counts["assigned"] + counts["in_progress"] + counts["returned"]
    counts["total"] = counts["open"] + counts["submitted"] + counts["approved"]
    return counts


def progress(conn: sqlite3.Connection) -> dict:
    users = conn.execute("SELECT * FROM users ORDER BY role, username COLLATE NOCASE").fetchall()
    last_activity = {
        r["user_id"]: r["at"]
        for r in conn.execute("SELECT user_id, MAX(saved_at) at FROM annotation_revisions"
                              " WHERE user_id IS NOT NULL GROUP BY user_id")
    }
    saves = {
        r["user_id"]: r["n"]
        for r in conn.execute("SELECT user_id, COUNT(*) n FROM annotation_revisions WHERE user_id IS NOT NULL"
                              " GROUP BY user_id")
    }
    per_user = []
    for u in users:
        per_user.append({
            "user_id": u["id"],
            "username": u["username"],
            "display_name": u["display_name"] or u["username"],
            "role": u["role"],
            "active": bool(u["active"]),
            "last_login_at": u["last_login_at"],
            "last_activity_at": last_activity.get(u["id"]),
            "revisions": saves.get(u["id"], 0),
            "counts": counts_for_user(conn, u["id"]),
        })
    totals = {s: 0 for s in ACTIVE_ASSIGNMENT_STATES}
    for r in conn.execute(f"SELECT status, COUNT(*) n FROM assignments WHERE status IN {_ACTIVE_SQL} GROUP BY status"):
        totals[r["status"]] = r["n"]
    totals["approved"] = conn.execute("SELECT COUNT(*) FROM assignments WHERE status='approved'").fetchone()[0]
    photos = conn.execute("SELECT COUNT(*) FROM photos").fetchone()[0]
    active = conn.execute(f"SELECT COUNT(DISTINCT photo_id) FROM assignments WHERE status IN {_ACTIVE_SQL}").fetchone()[0]
    ann = {r["status"]: r["n"] for r in conn.execute("SELECT status, COUNT(*) n FROM annotations GROUP BY status")}
    return {
        "users": per_user,
        "totals": {
            **totals,
            "photos": photos,
            "actively_assigned": active,
            "unassigned_open": len(assignable_photo_ids(conn, False, only_pending=False)),
            "assignable_to_annotators": len(assignable_photo_ids(conn, True)),
            "pending": ann.get("pending", 0),
            "in_progress_annotations": ann.get("in_progress", 0),
            "verified": ann.get("verified", 0),
        },
    }


def list_assignments(conn: sqlite3.Connection, user_id: int | None = None, status: str | None = None,
                     limit: int = 500) -> list[dict]:
    where, params = [], []
    if user_id is not None:
        where.append("a.user_id=?")
        params.append(user_id)
    if status == "active":
        where.append(f"a.status IN {_ACTIVE_SQL}")
    elif status:
        where.append("a.status=?")
        params.append(status)
    rows = conn.execute(
        "SELECT a.*, u.username, u.display_name, p.file_name, c.name cemetery, an.status ann_status"
        " FROM assignments a JOIN users u ON u.id=a.user_id JOIN photos p ON p.id=a.photo_id"
        " JOIN annotations an ON an.photo_id=p.id LEFT JOIN cemeteries c ON c.id=p.cemetery_id"
        f"{' WHERE ' + ' AND '.join(where) if where else ''} ORDER BY a.updated_at DESC, a.id DESC LIMIT ?",
        (*params, limit),
    ).fetchall()
    return [
        {**assignment_public(conn, r), "file_name": r["file_name"], "cemetery": r["cemetery"],  # type: ignore[dict-item]
         "annotation_status": r["ann_status"]}
        for r in rows
    ]
