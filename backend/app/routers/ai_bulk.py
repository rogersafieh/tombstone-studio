"""Bulk AI transcription API (the "AI Transcription" page).

Staff may view progress and run the *local* model. Anything that sends photographs to an external service
(Gemini) and the API key itself need an administrator. Nothing here can verify an annotation.
"""
from __future__ import annotations

import sqlite3

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field

from ..deps import get_conn, get_settings
from ..predictions.gemini import GEMINI_MODELS, GeminiError, GeminiTranscriber, delete_api_key, save_api_key
from ..security import ADMIN, STAFF, client_ip
from ..services import ai_bulk
from ..services.ai_bulk import BulkError, BulkTranscription
from ..services.auth import Principal, audit

router = APIRouter(prefix="/api/ai/bulk", tags=["ai-bulk"], dependencies=[Depends(STAFF)])


class StartRequest(BaseModel):
    model: str = Field(min_length=1, max_length=60)
    confirm_external: bool = False  # the administrator confirms that photographs are sent to Google
    rpm: int | None = Field(default=None, ge=1, le=1000)
    rpd: int | None = Field(default=None, ge=1, le=100000)
    limit: int | None = Field(default=None, ge=1, le=100000)  # at most this many photographs (a small test run)


class KeyRequest(BaseModel):
    key: str = Field(min_length=20, max_length=200)


def _bulk(request: Request) -> BulkTranscription:
    return request.app.state.bulk


def _fail(exc: BulkError) -> HTTPException:
    return HTTPException(exc.status, {"message": str(exc), **exc.extra})


def _authorize(user: Principal, model: str) -> None:
    if model in GEMINI_MODELS and not user.is_admin:
        raise HTTPException(403, {"message": "Only an administrator may control jobs that use an external service."})


def _job_model(conn: sqlite3.Connection, job_id: int) -> str:
    row = conn.execute("SELECT model FROM ai_jobs WHERE id=?", (job_id,)).fetchone()
    if row is None:
        raise HTTPException(404, {"message": "Job not found."})
    return row["model"]


@router.get("/overview")
def overview(request: Request, user: Principal = Depends(STAFF), conn: sqlite3.Connection = Depends(get_conn)) -> dict:
    bulk = _bulk(request)
    job_id = bulk.current_job_id(conn)
    return {
        "models": bulk.models(conn),
        "gemini_key": bulk.key_status(),
        "job": bulk.job_public(conn, job_id) if job_id else None,
        "history": bulk.history(conn),
        "can_use_cloud": user.is_admin,
        "pacific_note": "Gemini daily quotas reset at midnight Pacific time.",
    }


@router.get("/preview")
def preview(conn: sqlite3.Connection = Depends(get_conn)) -> dict:
    """What a job would process right now (read-only; nothing is sent anywhere)."""
    s = ai_bulk.survey(conn)
    return {"photos": s["photos"], "eligible": len(s["eligible"]), "skipped": s["skipped"]}


@router.post("/jobs", status_code=201)
def start_job(body: StartRequest, request: Request, user: Principal = Depends(STAFF),
              conn: sqlite3.Connection = Depends(get_conn)) -> dict:
    bulk = _bulk(request)
    try:
        job_id = bulk.start(user, body.model, confirm_external=body.confirm_external, rpm=body.rpm, rpd=body.rpd,
                            limit=body.limit)
    except BulkError as exc:
        raise _fail(exc) from exc
    job = bulk.job_public(conn, job_id)
    audit(conn, user, "ai.bulk.start", "ai_job", job_id,
          {"model": body.model, "photos": job["counts"]["total"], "limit": body.limit,
           "external": body.model in GEMINI_MODELS}, client_ip(request), 201)
    return job


@router.get("/jobs/{job_id}")
def get_job(job_id: int, request: Request, conn: sqlite3.Connection = Depends(get_conn)) -> dict:
    job = _bulk(request).job_public(conn, job_id)
    if job is None:
        raise HTTPException(404, {"message": "Job not found."})
    return job


def _control(action: str, job_id: int, request: Request, user: Principal, conn: sqlite3.Connection) -> dict:
    bulk = _bulk(request)
    _authorize(user, _job_model(conn, job_id))
    detail: dict = {}
    try:
        if action == "pause":
            bulk.pause(job_id)
        elif action == "resume":
            bulk.resume(job_id)
        elif action == "stop":
            bulk.stop(job_id)
        else:
            detail["requeued"] = bulk.retry_failed(job_id)
    except BulkError as exc:
        raise _fail(exc) from exc
    audit(conn, user, f"ai.bulk.{action}", "ai_job", job_id, detail, client_ip(request), 200)
    return bulk.job_public(conn, job_id)


@router.post("/jobs/{job_id}/pause")
def pause(job_id: int, request: Request, user: Principal = Depends(STAFF), conn: sqlite3.Connection = Depends(get_conn)):
    return _control("pause", job_id, request, user, conn)


@router.post("/jobs/{job_id}/resume")
def resume(job_id: int, request: Request, user: Principal = Depends(STAFF), conn: sqlite3.Connection = Depends(get_conn)):
    return _control("resume", job_id, request, user, conn)


@router.post("/jobs/{job_id}/stop")
def stop(job_id: int, request: Request, user: Principal = Depends(STAFF), conn: sqlite3.Connection = Depends(get_conn)):
    return _control("stop", job_id, request, user, conn)


@router.post("/jobs/{job_id}/retry-failed")
def retry_failed(job_id: int, request: Request, user: Principal = Depends(STAFF),
                 conn: sqlite3.Connection = Depends(get_conn)):
    return _control("retry_failed", job_id, request, user, conn)


# --- API key (administrator only; the value is write-only and never returned or logged) -------------
@router.put("/gemini-key")
def put_key(body: KeyRequest, request: Request, user: Principal = Depends(ADMIN),
            conn: sqlite3.Connection = Depends(get_conn)) -> dict:
    try:
        save_api_key(get_settings(request), body.key)
    except ValueError as exc:
        raise HTTPException(422, {"message": str(exc)}) from exc
    audit(conn, user, "ai.gemini_key.set", "secret", "gemini", {}, client_ip(request), 200)
    return _bulk(request).key_status()


@router.delete("/gemini-key")
def remove_key(request: Request, user: Principal = Depends(ADMIN), conn: sqlite3.Connection = Depends(get_conn)) -> dict:
    removed = delete_api_key(get_settings(request))
    audit(conn, user, "ai.gemini_key.remove", "secret", "gemini", {"removed": removed}, client_ip(request), 200)
    return _bulk(request).key_status()


@router.get("/gemini-models")
def check_models(request: Request, _: Principal = Depends(ADMIN)) -> dict:
    """Ask the API which model IDs it offers for this key (no photograph is sent, no generation quota used)."""
    bulk = _bulk(request)
    try:
        listed = set(bulk._transcriber(next(iter(GEMINI_MODELS))).list_model_ids())
    except GeminiError as exc:
        raise HTTPException(502 if exc.kind != "auth" else 409, {"message": str(exc), "kind": exc.kind}) from exc
    return {"models": {mid: mid in listed for mid in GEMINI_MODELS}, "listed_count": len(listed)}


__all__ = ["router", "GeminiTranscriber"]
