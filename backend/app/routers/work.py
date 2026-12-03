"""Assigned work: my assignments, editing locks, submitting for review, and the review queue."""
from __future__ import annotations

import sqlite3

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from ..config import Settings
from ..deps import get_conn, get_settings
from ..security import ANY_ROLE, STAFF
from ..services import annotations as ann_svc
from ..services import workflow as wf
from ..services.auth import Principal

router = APIRouter(prefix="/api", tags=["work"])


class SubmitRequest(BaseModel):
    expected_version: int | None = None


class ReturnRequest(BaseModel):
    note: str = Field(min_length=1, max_length=4000)


def raise_http(exc: Exception) -> HTTPException:
    if isinstance(exc, wf.PhotoHidden):
        return HTTPException(404, {"message": str(exc)})
    if isinstance(exc, wf.WorkflowError):
        return HTTPException(exc.status, {"message": str(exc), **exc.extra})
    if isinstance(exc, ann_svc.VersionConflict):
        return HTTPException(409, {"message": str(exc), "current_version": exc.current_version})
    if isinstance(exc, ann_svc.VerificationFailed):
        return HTTPException(422, {"message": str(exc),
                                   "problems": [p.model_dump() for p in exc.problems]})
    if isinstance(exc, ann_svc.NotFound):
        return HTTPException(404, {"message": str(exc)})
    raise exc


@router.get("/my/assignments")
def my_assignments(user: Principal = Depends(ANY_ROLE), conn: sqlite3.Connection = Depends(get_conn)) -> list[dict]:
    return wf.my_assignments(conn, user)


@router.get("/my/progress")
def my_progress(user: Principal = Depends(ANY_ROLE), conn: sqlite3.Connection = Depends(get_conn)) -> dict:
    hidden = set(wf._protected(conn)) if not user.is_staff else None
    items = wf.my_assignments(conn, user)
    returned = [i for i in items if i["assignment"] and i["assignment"]["status"] == "returned"]
    nxt = next((i["photo_id"] for i in items if i["assignment"] and i["assignment"]["status"] == "returned"), None)
    nxt = nxt or next((i["photo_id"] for i in items if i["assignment"]
                       and i["assignment"]["status"] in ("in_progress", "assigned")), None)
    return {"counts": wf.counts_for_user(conn, user.id, hidden), "returned": len(returned), "next_photo_id": nxt}


@router.post("/photos/{photo_id}/lock")
def acquire_lock(photo_id: int, user: Principal = Depends(ANY_ROLE), conn: sqlite3.Connection = Depends(get_conn),
                 settings: Settings = Depends(get_settings)) -> dict:
    """Take or renew the editing lock (the editor renews it while the photo is open)."""
    try:
        wf.check_write(conn, user, photo_id)
        return wf.acquire_lock(conn, settings, user, photo_id)
    except Exception as exc:  # noqa: BLE001
        raise raise_http(exc) from exc


@router.delete("/photos/{photo_id}/lock")
def release_lock(photo_id: int, user: Principal = Depends(ANY_ROLE),
                 conn: sqlite3.Connection = Depends(get_conn)) -> dict:
    try:
        wf.check_read(conn, user, photo_id)
    except Exception as exc:  # noqa: BLE001
        raise raise_http(exc) from exc
    wf.release_lock(conn, user, photo_id)
    return {"released": True}


@router.post("/photos/{photo_id}/submit")
def submit(photo_id: int, body: SubmitRequest, user: Principal = Depends(ANY_ROLE),
           conn: sqlite3.Connection = Depends(get_conn)) -> dict:
    try:
        assignment = wf.submit(conn, user, photo_id, body.expected_version)
    except Exception as exc:  # noqa: BLE001
        raise raise_http(exc) from exc
    return {"assignment": assignment, "annotation": ann_svc.get_annotation(conn, photo_id).model_dump(mode="json")}


@router.get("/review/queue", dependencies=[Depends(STAFF)])
def review_queue(conn: sqlite3.Connection = Depends(get_conn)) -> dict:
    return {
        "submitted": list(reversed(wf.list_assignments(conn, status="submitted"))),
        "returned": wf.list_assignments(conn, status="returned"),
        "recently_approved": wf.list_assignments(conn, status="approved", limit=30),
    }


@router.post("/photos/{photo_id}/review/approve")
def approve(photo_id: int, body: SubmitRequest, user: Principal = Depends(STAFF),
            conn: sqlite3.Connection = Depends(get_conn)) -> dict:
    try:
        annotation = wf.approve(conn, user, photo_id, body.expected_version)
    except Exception as exc:  # noqa: BLE001
        raise raise_http(exc) from exc
    return {"annotation": annotation.model_dump(mode="json"),
            "assignment": wf.assignment_public(conn, conn.execute(
                "SELECT a.*, u.username, u.display_name FROM assignments a JOIN users u ON u.id=a.user_id"
                " WHERE a.photo_id=? ORDER BY a.id DESC LIMIT 1", (photo_id,)).fetchone())}


@router.post("/photos/{photo_id}/review/return")
def return_for_correction(photo_id: int, body: ReturnRequest, user: Principal = Depends(STAFF),
                          conn: sqlite3.Connection = Depends(get_conn)) -> dict:
    try:
        return {"assignment": wf.return_for_correction(conn, user, photo_id, body.note)}
    except Exception as exc:  # noqa: BLE001
        raise raise_http(exc) from exc
