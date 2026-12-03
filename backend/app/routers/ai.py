"""Local AI extraction: model status, background jobs, and human review of predictions."""
from __future__ import annotations

import sqlite3

from fastapi import APIRouter, Depends, HTTPException, Request

from ..deps import get_conn, get_settings
from ..security import STAFF
from ..services import workflow as wf
from ..services.auth import Principal
from ..predictions import ProviderUnavailable, registry
from ..predictions.llama_server import Cancelled, EngineError, system_memory
from ..predictions.qwen_local import MANIFEST, QwenLocalProvider
from ..schemas import ExtractRequest, PredictionReviewRequest
from ..services.annotations import NotFound, VersionConflict
from ..services.reviews import ReviewRejected, VerifiedLocked, review_prediction

router = APIRouter(prefix="/api", tags=["ai"], dependencies=[Depends(STAFF)])

DEFAULT_PROVIDER = MANIFEST["provider"]


def _jobs(request: Request):
    return request.app.state.inference


def _qwen() -> QwenLocalProvider:
    p = registry.get(DEFAULT_PROVIDER)
    assert isinstance(p, QwenLocalProvider)
    return p


@router.get("/ai/status")
def ai_status(request: Request, user: Principal = Depends(STAFF)) -> dict:
    settings = get_settings(request)
    p = _qwen()
    files = p.files()
    manifest_files = {f["role"]: f for f in MANIFEST["files"]}
    return {
        "provider": p.name,
        "display_name": p.display_name,
        "installed": p.is_available(),
        "missing": p.missing_files(),
        "install_command": "powershell -ExecutionPolicy Bypass -File scripts\\install-qwen.ps1",
        "model": MANIFEST["model"],
        "engine": {**MANIFEST["engine"], "path": str(files["engine"]) if user.is_admin else ""},
        "files": [
            {
                "role": role,
                "name": manifest_files[role]["name"],
                "size": manifest_files[role]["size"],
                "present": files[role].is_file(),
            }
            for role in ("model", "mmproj")
        ],
        "download_bytes": sum(f["size"] for f in MANIFEST["files"]),
        "server": p.server.info(),
        "system_memory": system_memory(),
        "settings": {
            "threads": p._spec().threads,
            "context": settings.vlm_ctx,
            "max_side": settings.vlm_max_side,
            "idle_unload_seconds": settings.vlm_idle_unload_s,
        },
        "active_jobs": [j.public(_jobs(request).ms_per_prompt_token) for j in _jobs(request).active()],
    }


@router.post("/ai/load")
def ai_load() -> dict:
    p = _qwen()
    if not p.is_available():
        raise HTTPException(503, f"Model not installed (missing: {', '.join(p.missing_files())}).")
    try:
        p.server.ensure_started()
    except (EngineError, Cancelled) as exc:
        raise HTTPException(503, str(exc)) from exc
    return p.server.info()


@router.post("/ai/unload")
def ai_unload(request: Request) -> dict:
    if _jobs(request).active():
        raise HTTPException(409, "An extraction is running. Cancel it before unloading the model.")
    p = _qwen()
    p.server.stop()
    return p.server.info()


@router.post("/ai/verify-files")
def ai_verify_files() -> dict:
    return _qwen().verify_files()


@router.post("/photos/{photo_id}/extract", status_code=202)
def extract(photo_id: int, body: ExtractRequest, request: Request) -> dict:
    jobs = _jobs(request)
    options = {"max_side": body.max_side} if body.max_side else {}
    try:
        job = jobs.submit(photo_id, body.provider or DEFAULT_PROVIDER, options, body.force)
    except ProviderUnavailable as exc:
        raise HTTPException(503, str(exc)) from exc
    except LookupError as exc:
        raise HTTPException(404, str(exc)) from exc
    return job.public(jobs.ms_per_prompt_token)


@router.get("/ai/jobs/{job_id}")
def get_job(job_id: str, request: Request) -> dict:
    jobs = _jobs(request)
    job = jobs.get(job_id)
    if job is None:
        raise HTTPException(404, "Job not found (it may have finished long ago).")
    return job.public(jobs.ms_per_prompt_token)


@router.post("/ai/jobs/{job_id}/cancel")
def cancel_job(job_id: str, request: Request) -> dict:
    jobs = _jobs(request)
    job = jobs.cancel(job_id)
    if job is None:
        raise HTTPException(404, "Job not found.")
    return job.public(jobs.ms_per_prompt_token)


@router.post("/predictions/{prediction_id}/review")
def review(
    prediction_id: int,
    body: PredictionReviewRequest,
    request: Request,
    user: Principal = Depends(STAFF),
    conn: sqlite3.Connection = Depends(get_conn),
) -> dict:
    try:
        if body.decision.value != "rejected":
            row = conn.execute("SELECT photo_id FROM predictions WHERE id=?", (prediction_id,)).fetchone()
            if row is not None:
                wf.guard_assisted_apply(conn, get_settings(request), user, row["photo_id"])
        return review_prediction(conn, prediction_id, body, user.username)
    except NotFound as exc:
        raise HTTPException(404, str(exc)) from exc
    except wf.WorkflowError as exc:
        raise HTTPException(exc.status, {"message": str(exc), **exc.extra}) from exc
    except VerifiedLocked as exc:
        raise HTTPException(409, {"message": str(exc), "verified": True}) from exc
    except VersionConflict as exc:
        raise HTTPException(
            409, {"message": str(exc), "current_version": exc.current_version}
        ) from exc
    except ReviewRejected as exc:
        raise HTTPException(422, str(exc)) from exc
