from __future__ import annotations

import sqlite3
from typing import Literal
from datetime import datetime, timezone
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import Response

from ..config import Settings
from ..db import TEXT_FIELDS
from ..deps import get_conn, get_settings
from ..security import STAFF
from ..services.auth import Principal
from ..predictions import ProviderUnavailable, registry
from ..predictions.registry import list_predictions
from ..schemas import ExportFormat, Language
from ..services import legacy as legacy_svc
from ..services.export import render, verified_records, write_export
from ..services.importer import now_iso

router = APIRouter(prefix="/api", tags=["dashboard"])


@router.get("/health")
def health() -> dict:
    return {"status": "ok", "time": datetime.now(timezone.utc).isoformat(timespec="seconds")}


@router.get("/dashboard", dependencies=[Depends(STAFF)])
def dashboard(conn: sqlite3.Connection = Depends(get_conn)) -> dict:
    counts = {"pending": 0, "in_progress": 0, "verified": 0}
    for r in conn.execute("SELECT status, COUNT(*) n FROM annotations GROUP BY status"):
        counts[r["status"]] = r["n"]
    total = sum(counts.values())

    field_states: dict[str, dict[str, int]] = {}
    for f in TEXT_FIELDS:
        field_states[f] = {
            r["s"]: r["n"]
            for r in conn.execute(
                f"SELECT {f}_state s, COUNT(*) n FROM annotations WHERE status != 'pending'"
                f" GROUP BY {f}_state"
            )
        }

    recent = [
        dict(r)
        for r in conn.execute(
            "SELECT p.id, p.file_name, a.status, a.full_name, a.updated_at FROM annotations a"
            " JOIN photos p ON p.id=a.photo_id WHERE a.status != 'pending'"
            " ORDER BY a.updated_at DESC LIMIT 8"
        )
    ]
    per_day = [
        dict(r)
        for r in conn.execute(
            "SELECT substr(verified_at,1,10) day, COUNT(*) n FROM annotations"
            " WHERE status='verified' GROUP BY day ORDER BY day DESC LIMIT 14"
        )
    ]
    languages = {
        r["language"]: r["n"]
        for r in conn.execute("SELECT language, COUNT(*) n FROM annotations GROUP BY language")
    }
    by_cemetery = [
        {
            "id": r["id"] or 0,
            "name": r["name"],
            "total": r["total"],
            "verified": r["verified"] or 0,
            "in_progress": r["in_progress"] or 0,
        }
        for r in conn.execute(
            "SELECT c.id, c.name, COUNT(*) total, SUM(a.status='verified') verified,"
            " SUM(a.status='in_progress') in_progress FROM photos p"
            " JOIN annotations a ON a.photo_id=p.id LEFT JOIN cemeteries c ON c.id=p.cemetery_id"
            " GROUP BY c.id ORDER BY total DESC"
        )
    ]
    first_open = conn.execute(
        "SELECT p.id FROM photos p JOIN annotations a ON a.photo_id=p.id"
        " WHERE a.status != 'verified' ORDER BY (a.status='in_progress') DESC, p.sort_key, p.id"
        " LIMIT 1"
    ).fetchone()
    return {
        "total": total,
        "counts": counts,
        "percent_verified": round(100 * counts["verified"] / total, 1) if total else 0.0,
        "field_states": field_states,
        "recent": recent,
        "verified_per_day": per_day,
        "languages": languages,
        "by_cemetery": by_cemetery,
        "next_photo_id": first_open["id"] if first_open else None,
        "legacy": legacy_svc.summary(conn),
    }


# --- export -----------------------------------------------------------------
@router.get("/export/summary")
def export_summary(conn: sqlite3.Connection = Depends(get_conn),
                   settings: Settings = Depends(get_settings), user: Principal = Depends(STAFF)) -> dict:
    n = conn.execute("SELECT COUNT(*) FROM annotations WHERE status='verified'").fetchone()[0]
    by_language = {
        r["language"]: r["n"]
        for r in conn.execute(
            "SELECT language, COUNT(*) n FROM annotations WHERE status='verified' GROUP BY language"
        )
    }
    previous = sorted(
        (p for p in settings.export_dir.glob("ground_truth_*.json*")),
        key=lambda p: p.stat().st_mtime,
        reverse=True,
    )[:10]
    return {
        "verified": n,
        "verified_by_language": by_language,
        "export_dir": str(settings.export_dir) if user.is_admin else "data/exports",
        "previous": [{"file": p.name, "bytes": p.stat().st_size} for p in previous],
    }


@router.get("/export", dependencies=[Depends(STAFF)])
def export(
    format: ExportFormat = Query("jsonl"),
    language: Language | None = None,
    cemetery: int | None = None,
    split: Literal["train", "test", "all"] = Query("train"),
    conn: sqlite3.Connection = Depends(get_conn),
    settings: Settings = Depends(get_settings),
):
    # Default 'train': photos of graves held out by a frozen benchmark are never exported for
    # training by accident.
    records = verified_records(conn, language.value if language else None, cemetery, split)
    content = render(records, format)
    saved = write_export(settings.export_dir, content, format)
    media = "application/x-ndjson" if format == "jsonl" else "application/json"
    return Response(
        content=content.encode("utf-8"),
        media_type=f"{media}; charset=utf-8",
        headers={
            "Content-Disposition": f'attachment; filename="{saved.name}"',
            "X-Record-Count": str(len(records)),
            "X-Saved-Path": saved.name,
        },
    )


# --- predictions (Phase 2 hook) --------------------------------------------
@router.get("/predictions/providers", dependencies=[Depends(STAFF)])
def providers() -> list[dict]:
    return registry.describe()


@router.get("/photos/{photo_id}/predictions", dependencies=[Depends(STAFF)])
def photo_predictions(photo_id: int, conn: sqlite3.Connection = Depends(get_conn)):
    if conn.execute("SELECT 1 FROM photos WHERE id=?", (photo_id,)).fetchone() is None:
        raise HTTPException(404, f"Photo {photo_id} not found")
    return list_predictions(conn, photo_id)


@router.post("/photos/{photo_id}/predictions/{provider}", dependencies=[Depends(STAFF)])
def run_prediction(photo_id: int, provider: str, conn: sqlite3.Connection = Depends(get_conn)):
    row = conn.execute("SELECT original_path FROM photos WHERE id=?", (photo_id,)).fetchone()
    if row is None:
        raise HTTPException(404, f"Photo {photo_id} not found")
    try:
        pid = registry.run(conn, provider, photo_id, Path(row["original_path"]), now_iso())
    except ProviderUnavailable as exc:
        raise HTTPException(503, str(exc)) from exc
    return {"prediction_id": pid}
