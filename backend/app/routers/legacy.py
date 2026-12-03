"""Legacy ground truth: import, per-photo panel data, human review and coverage.

Nothing here runs a model, and nothing here marks an annotation verified. Staff only: annotators
never see legacy data (router-level dependency); importing a file from the server is admin-only.
"""
from __future__ import annotations

import os
import sqlite3
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException

from ..config import Settings
from ..deps import get_conn, get_settings
from ..schemas import LegacyImportRequest, LegacyReviewRequest
from ..security import ADMIN, STAFF
from ..services import legacy as svc
from ..services import workflow as wf
from ..services.annotations import NotFound, VersionConflict
from ..services.auth import Principal
from ..services.reviews import ReviewRejected, VerifiedLocked

router = APIRouter(prefix="/api", tags=["legacy"], dependencies=[Depends(STAFF)])


@router.post("/legacy/import")
def import_legacy(
    body: LegacyImportRequest,
    user: Principal = Depends(ADMIN),
    conn: sqlite3.Connection = Depends(get_conn),
    settings: Settings = Depends(get_settings),
) -> dict:
    """Import the legacy ground-truth file (idempotent per file content). A database backup is
    written first. Only ``legacy_*`` tables are written."""
    path = Path(os.path.expandvars(body.path)) if body.path else settings.legacy_file
    try:
        return svc.import_file(conn, path, settings.db_path, user.username)
    except FileNotFoundError as exc:
        raise HTTPException(404, str(exc)) from exc
    except (ValueError, UnicodeDecodeError) as exc:
        raise HTTPException(400, str(exc)) from exc


@router.get("/legacy/summary")
def legacy_summary(conn: sqlite3.Connection = Depends(get_conn)) -> dict:
    return svc.summary(conn)


@router.get("/photos/{photo_id}/legacy")
def photo_legacy(photo_id: int, conn: sqlite3.Connection = Depends(get_conn)) -> dict:
    try:
        return svc.photo_legacy(conn, photo_id)
    except NotFound as exc:
        raise HTTPException(404, str(exc)) from exc


@router.post("/photos/{photo_id}/legacy/review")
def review_legacy(
    photo_id: int,
    body: LegacyReviewRequest,
    user: Principal = Depends(STAFF),
    conn: sqlite3.Connection = Depends(get_conn),
    settings: Settings = Depends(get_settings),
) -> dict:
    try:
        if body.decision in ("accepted", "edited"):
            wf.guard_assisted_apply(conn, settings, user, photo_id)
        return svc.review_item(
            conn, photo_id, body.item_key, body.decision, body.target, body.value,
            body.expected_version, body.replace, user.username,
        )
    except NotFound as exc:
        raise HTTPException(404, str(exc)) from exc
    except wf.WorkflowError as exc:
        raise HTTPException(exc.status, {"message": str(exc), **exc.extra}) from exc
    except svc.LegacyProtected as exc:
        raise HTTPException(403, {"message": str(exc), "protected": True}) from exc
    except VerifiedLocked as exc:
        raise HTTPException(409, {"message": str(exc), "verified": True}) from exc
    except svc.WouldOverwrite as exc:
        raise HTTPException(
            409, {"message": f"{exc} Confirm to replace it.", "would_overwrite": True, "current": exc.current}
        ) from exc
    except VersionConflict as exc:
        raise HTTPException(409, {"message": str(exc), "current_version": exc.current_version}) from exc
    except ReviewRejected as exc:
        raise HTTPException(422, str(exc)) from exc
