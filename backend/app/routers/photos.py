from __future__ import annotations

import sqlite3
from pathlib import Path

from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from ..config import Settings
from ..deps import get_cache, get_conn, get_settings
from ..security import ADMIN, ANY_ROLE, STAFF
from ..services import workflow as wf
from ..services.auth import Principal, audit
from ..schemas import (
    Annotation,
    AnnotationUpdate,
    Counterpart,
    ImportRequest,
    ImportResult,
    Language,
    Neighbors,
    PhotoDetail,
    PhotoSource,
    PhotoSummary,
    Status,
    VersionGuard,
)
from ..services import annotations as svc
from ..services import inventory
from ..services import legacy as legacy_svc
from ..services.ai_bulk import ai_draft_info
from ..services.imaging import (
    Enhancement,
    ImageCache,
    ImageDecodeError,
    ImageSize,
    OriginalMissingError,
    sha256_file,
)
from ..services.importer import (
    ImportFolderError,
    add_exclusion,
    get_or_create_cemetery,
    import_folder,
)

router = APIRouter(prefix="/api", tags=["photos"])

IMAGE_HEADERS = {"Cache-Control": "private, max-age=86400"}
UNASSIGNED = 0  # ?cemetery=0 selects photos without a cemetery

ORDER = "ORDER BY (c.name IS NULL), c.name COLLATE NOCASE, p.sort_key, p.id"
BASE_FROM = (
    " FROM photos p JOIN annotations a ON a.photo_id = p.id"
    " LEFT JOIN cemeteries c ON c.id = p.cemetery_id"
)


def _filters(
    cemetery: int | None, language: Language | None, hide_edited: bool = False
) -> tuple[str, list]:
    where, params = [], []
    if cemetery is not None:
        if cemetery == UNASSIGNED:
            where.append("p.cemetery_id IS NULL")
        else:
            where.append("p.cemetery_id = ?")
            params.append(cemetery)
    if language is not None:
        where.append("a.language = ?")
        params.append(language.value)
    if hide_edited:
        where.append("COALESCE(p.edit_kind, '') != 'edited'")
    return (" WHERE " + " AND ".join(where)) if where else "", params


def _photo_row(conn: sqlite3.Connection, photo_id: int) -> sqlite3.Row:
    row = conn.execute(
        "SELECT p.*, c.name AS cemetery_name FROM photos p"
        " LEFT JOIN cemeteries c ON c.id = p.cemetery_id WHERE p.id=?",
        (photo_id,),
    ).fetchone()
    if row is None:
        raise HTTPException(404, f"Photo {photo_id} not found")
    return row


def _assigned_neighbors(conn: sqlite3.Connection, user: Principal, photo_id: int) -> Neighbors:
    """Previous / next within the annotator's own assignments (work order)."""
    ids = wf.visible_photo_ids(conn, user) or [photo_id]
    if photo_id not in ids:
        ids = [photo_id]
    i, n = ids.index(photo_id), len(ids)
    open_ids = {
        r["photo_id"]
        for r in conn.execute(
            "SELECT photo_id FROM assignments WHERE user_id=? AND status IN ('assigned','in_progress','returned')",
            (user.id,),
        )
    }
    nxt = next((ids[(i + k) % n] for k in range(1, n) if ids[(i + k) % n] in open_ids), None)
    return Neighbors(
        prev_id=ids[i - 1] if i > 0 else None,
        next_id=ids[i + 1] if i < n - 1 else None,
        next_unverified_id=nxt,
        position=i + 1,
        total=n,
    )


def _neighbors(
    conn: sqlite3.Connection, photo_id: int, cemetery: int | None, language: Language | None
) -> Neighbors:
    where, params = _filters(cemetery, language)
    rows = conn.execute(f"SELECT p.id, a.status {BASE_FROM}{where} {ORDER}", params).fetchall()
    ids = [r["id"] for r in rows]
    if photo_id not in ids:  # photo outside the active filter: fall back to the full list
        rows = conn.execute(f"SELECT p.id, a.status {BASE_FROM} {ORDER}").fetchall()
        ids = [r["id"] for r in rows]
    i = ids.index(photo_id)
    n = len(ids)
    next_unverified = None
    for k in range(1, n):
        r = rows[(i + k) % n]
        if r["status"] != Status.VERIFIED.value:
            next_unverified = r["id"]
            break
    return Neighbors(
        prev_id=ids[i - 1] if i > 0 else None,
        next_id=ids[i + 1] if i < n - 1 else None,
        next_unverified_id=next_unverified,
        position=i + 1,
        total=n,
    )


# --- inventory & import -------------------------------------------------------
@router.get("/import/default", dependencies=[Depends(ADMIN)])
def default_folder(settings: Settings = Depends(get_settings)) -> dict:
    p, c = settings.default_photo_dir, settings.default_collection_dir
    return {
        "folder": str(p),
        "exists": p.is_dir(),
        "collection": str(c),
        "collection_exists": c.is_dir(),
    }


class InventoryRequest(BaseModel):
    folder: str = Field(min_length=1)


@router.post("/inventory/scan", dependencies=[Depends(ADMIN)])
def inventory_scan(body: InventoryRequest, conn: sqlite3.Connection = Depends(get_conn)) -> dict:
    try:
        return inventory.scan(conn, body.folder)
    except inventory.InventoryError as exc:
        raise HTTPException(400, str(exc)) from exc
    except PermissionError as exc:
        raise HTTPException(403, f"Permission denied: {exc}") from exc


@router.get("/inventory/latest", dependencies=[Depends(ADMIN)])
def inventory_latest(conn: sqlite3.Connection = Depends(get_conn)) -> dict | None:
    return inventory.latest(conn)


class ExclusionRequest(BaseModel):
    path: str = Field(min_length=1, max_length=1000)
    reason: str | None = Field(default=None, max_length=500)


@router.get("/exclusions", dependencies=[Depends(ADMIN)])
def list_exclusions(conn: sqlite3.Connection = Depends(get_conn)) -> list[dict]:
    return [dict(r) for r in conn.execute("SELECT * FROM import_exclusions ORDER BY path")]


@router.post("/exclusions", dependencies=[Depends(ADMIN)])
def create_exclusion(body: ExclusionRequest, conn: sqlite3.Connection = Depends(get_conn)) -> dict:
    """Never import anything under this folder. Already-imported photos are not affected."""
    return {"path": add_exclusion(conn, body.path, body.reason), "reason": body.reason}


@router.delete("/exclusions", dependencies=[Depends(ADMIN)])
def delete_exclusion(path: str, conn: sqlite3.Connection = Depends(get_conn)) -> dict:
    cur = conn.execute("DELETE FROM import_exclusions WHERE path = ?", (path,))
    conn.commit()
    if cur.rowcount == 0:
        raise HTTPException(404, "Exclusion not found")
    return {"deleted": path}


@router.post("/import", response_model=ImportResult, dependencies=[Depends(ADMIN)])
def run_import(
    body: ImportRequest,
    request: Request,
    user: Principal = Depends(ADMIN),
    conn: sqlite3.Connection = Depends(get_conn),
) -> ImportResult:
    try:
        result, new_items = import_folder(conn, body, user.username)
    except ImportFolderError as exc:
        raise HTTPException(400, str(exc)) from exc
    except PermissionError as exc:
        raise HTTPException(403, f"Permission denied: {exc}") from exc
    warmer = getattr(request.app.state, "warmer", None)
    if warmer and new_items:
        warmer.submit(new_items)
    return result


# --- cemeteries ---------------------------------------------------------------
@router.get("/cemeteries", dependencies=[Depends(STAFF)])
def list_cemeteries(conn: sqlite3.Connection = Depends(get_conn)) -> list[dict]:
    rows = conn.execute(
        "SELECT c.id, c.name, COUNT(p.id) AS photos,"
        " SUM(a.status='verified') AS verified, SUM(a.status='in_progress') AS in_progress,"
        " SUM(a.language='arabic') AS arabic, SUM(a.language='hebrew') AS hebrew,"
        " SUM(a.language='mixed') AS mixed"
        " FROM cemeteries c LEFT JOIN photos p ON p.cemetery_id = c.id"
        " LEFT JOIN annotations a ON a.photo_id = p.id"
        " GROUP BY c.id ORDER BY c.name COLLATE NOCASE"
    ).fetchall()
    out = [{k: (r[k] or 0) if k not in ("id", "name") else r[k] for k in r.keys()} for r in rows]
    unassigned = conn.execute("SELECT COUNT(*) FROM photos WHERE cemetery_id IS NULL").fetchone()[0]
    if unassigned:
        out.append({"id": UNASSIGNED, "name": None, "photos": unassigned})
    return out


class CemeteryRename(BaseModel):
    name: str = Field(min_length=1, max_length=200)


@router.patch("/cemeteries/{cemetery_id}", dependencies=[Depends(STAFF)])
def rename_cemetery(
    cemetery_id: int, body: CemeteryRename, conn: sqlite3.Connection = Depends(get_conn)
) -> dict:
    """Rename a cemetery. Renaming to an existing name merges the two."""
    if not conn.execute("SELECT 1 FROM cemeteries WHERE id=?", (cemetery_id,)).fetchone():
        raise HTTPException(404, "Cemetery not found")
    name = " ".join(body.name.split())
    other = conn.execute(
        "SELECT id FROM cemeteries WHERE name=? AND id != ?", (name, cemetery_id)
    ).fetchone()
    if other:
        conn.execute(
            "UPDATE photos SET cemetery_id=? WHERE cemetery_id=?", (other["id"], cemetery_id)
        )
        conn.execute("DELETE FROM cemeteries WHERE id=?", (cemetery_id,))
        conn.commit()
        return {"id": other["id"], "name": name, "merged": True}
    conn.execute("UPDATE cemeteries SET name=? WHERE id=?", (name, cemetery_id))
    conn.commit()
    return {"id": cemetery_id, "name": name, "merged": False}


class PhotoCemetery(BaseModel):
    name: str | None = Field(default=None, max_length=200)


@router.put("/photos/{photo_id}/cemetery", dependencies=[Depends(STAFF)])
def set_photo_cemetery(
    photo_id: int, body: PhotoCemetery, conn: sqlite3.Connection = Depends(get_conn)
) -> dict:
    _photo_row(conn, photo_id)
    name = (body.name or "").strip()
    cid = get_or_create_cemetery(conn, name) if name else None
    conn.execute("UPDATE photos SET cemetery_id=? WHERE id=?", (cid, photo_id))
    conn.commit()
    return {"cemetery_id": cid, "cemetery": name or None}


# --- browse -------------------------------------------------------------------
@router.get("/photos", response_model=list[PhotoSummary])
def list_photos(
    status: Status | None = None,
    q: str | None = Query(default=None, max_length=200),
    cemetery: int | None = None,
    language: Language | None = None,
    hide_edited: bool = False,
    legacy: Literal["with", "without"] | None = None,
    assignment: str | None = Query(default=None, max_length=20),
    ai: Literal["draft", "any", "none"] | None = None,
    user: Principal = Depends(ANY_ROLE),
    conn: sqlite3.Connection = Depends(get_conn),
) -> list[PhotoSummary]:
    """Staff: the whole library. Annotators: only their own assignments (no file names, no legacy
    counts, never a benchmark photo)."""
    visible = wf.visible_photo_ids(conn, user)
    if visible is not None:
        return _assigned_summaries(conn, user, visible, status, language)
    legacy_counts = legacy_svc.counts_per_photo(conn)
    drafted = {r[0] for r in conn.execute("SELECT DISTINCT photo_id FROM ai_drafts")}
    active = {
        r["photo_id"]: (r["status"], r["display_name"] or r["username"])
        for r in conn.execute(
            "SELECT a.photo_id, a.status, u.username, u.display_name FROM assignments a"
            " JOIN users u ON u.id=a.user_id WHERE a.status IN ('assigned','in_progress','submitted','returned')"
        )
    }
    rows = conn.execute(
        "SELECT p.id, p.file_name, p.relative_path, p.width, p.height, p.cemetery_id,"
        " p.edit_kind, c.name AS cemetery_name, a.status, a.language, a.full_name,"
        f" a.inscription, a.grave_id, a.updated_at {BASE_FROM} {ORDER}"
    ).fetchall()
    out = []
    needle = (q or "").strip().casefold()
    for pos, r in enumerate(rows, start=1):
        if assignment == "unassigned" and r["id"] in active:
            continue
        if assignment == "assigned" and r["id"] not in active:
            continue
        if assignment and assignment not in ("assigned", "unassigned") and active.get(r["id"], ("",))[0] != assignment:
            continue
        if status and r["status"] != status.value:
            continue
        if cemetery is not None and (r["cemetery_id"] or UNASSIGNED) != cemetery:
            continue
        if language and r["language"] != language.value:
            continue
        if hide_edited and r["edit_kind"] == "edited":
            continue
        if legacy == "with" and r["id"] not in legacy_counts:
            continue
        if legacy == "without" and r["id"] in legacy_counts:
            continue
        # "draft" = an AI draft that no person has verified yet (the review queue for bulk transcription)
        if ai == "draft" and not (r["id"] in drafted and r["status"] != "verified"):
            continue
        if ai == "any" and r["id"] not in drafted:
            continue
        if ai == "none" and r["id"] in drafted:
            continue
        if needle and not any(
            needle in (r[k] or "").casefold()
            for k in ("file_name", "full_name", "inscription", "grave_id", "cemetery_name")
        ):
            continue
        out.append(
            PhotoSummary(
                id=r["id"],
                legacy_records=legacy_counts.get(r["id"], 0),
                ai_draft=r["id"] in drafted,
                assignment_status=active.get(r["id"], (None, None))[0],
                assignee=active.get(r["id"], (None, None))[1],
                file_name=r["file_name"],
                relative_path=r["relative_path"],
                status=r["status"],
                language=r["language"],
                cemetery_id=r["cemetery_id"],
                cemetery=r["cemetery_name"],
                edit_kind=r["edit_kind"],
                full_name=r["full_name"],
                width=r["width"],
                height=r["height"],
                updated_at=r["updated_at"],
                position=pos,
            )
        )
    return out


def photo_label(photo_id: int) -> str:
    """What annotators see instead of the file name (file names carry catalogue labels: names)."""
    return f"Photo {photo_id}"


def _assigned_summaries(conn: sqlite3.Connection, user: Principal, visible: list[int],
                        status: Status | None, language: Language | None) -> list[PhotoSummary]:
    out = []
    for pos, pid in enumerate(visible, start=1):
        r = conn.execute(
            "SELECT p.id, p.width, p.height, p.cemetery_id, c.name AS cemetery_name, a.status, a.language,"
            f" a.full_name, a.updated_at {BASE_FROM} WHERE p.id=?",
            (pid,),
        ).fetchone()
        if (status and r["status"] != status.value) or (language and r["language"] != language.value):
            continue
        asg = wf.user_assignment(conn, user.id, pid)
        out.append(PhotoSummary(
            id=pid, file_name=photo_label(pid), relative_path="", status=r["status"], language=r["language"],
            cemetery_id=r["cemetery_id"], cemetery=r["cemetery_name"], edit_kind=None, full_name=r["full_name"],
            width=r["width"], height=r["height"], updated_at=r["updated_at"], position=pos,
            assignment_status=asg["status"] if asg else None, assignee=user.display_name,
        ))
    return out


def _counterparts(conn: sqlite3.Connection, row: sqlite3.Row) -> list[Counterpart]:
    if not row["iphone_base"]:
        return []
    rows = conn.execute(
        "SELECT p.id, p.file_name, p.edit_kind, p.captured_at, a.status FROM photos p"
        " JOIN annotations a ON a.photo_id = p.id"
        " WHERE p.iphone_base = ? AND p.id != ? AND p.cemetery_id IS ?"
        " AND p.edit_kind != ?",
        (row["iphone_base"], row["id"], row["cemetery_id"], row["edit_kind"]),
    ).fetchall()
    return [
        Counterpart(id=r["id"], file_name=r["file_name"], edit_kind=r["edit_kind"], status=r["status"])
        for r in rows
        # Same capture time when known: guards against iPhone counter wrap-around collisions.
        if not (r["captured_at"] and row["captured_at"]) or r["captured_at"] == row["captured_at"]
    ]


@router.get("/photos/{photo_id}", response_model=PhotoDetail)
def photo_detail(
    photo_id: int,
    cemetery: int | None = None,
    language: Language | None = None,
    user: Principal = Depends(ANY_ROLE),
    conn: sqlite3.Connection = Depends(get_conn),
) -> PhotoDetail:
    assignment = _visible(conn, user, photo_id)
    row = _photo_row(conn, photo_id)
    annotation = svc.get_annotation(conn, photo_id)
    extra = {
        "assignment": wf.assignment_public(conn, assignment),
        "lock": wf.lock_info(conn, photo_id, user),
        "permissions": wf.permissions(conn, user, photo_id, assignment, annotation.status == Status.VERIFIED),
    }
    available = Path(row["original_path"]).is_file()
    if not user.is_staff:
        # Annotators: pixels and their own work only. No file names (catalogue labels = names), no
        # paths, no hashes, no sibling files.
        return PhotoDetail(
            id=row["id"], sha256="", file_name=photo_label(row["id"]), original_path="", relative_path="",
            source_folder="", file_size=row["file_size"], format=row["format"], width=row["width"],
            height=row["height"], captured_at=row["captured_at"], imported_at=row["imported_at"],
            file_available=available, cemetery_id=row["cemetery_id"], cemetery=row["cemetery_name"],
            edit_kind=None, sources=[], counterparts=[], annotation=annotation,
            neighbors=_assigned_neighbors(conn, user, photo_id), **extra,
        )
    # Researchers see file names but no absolute paths of the host machine; administrators see all.
    full_paths = user.is_admin
    sources = [
        PhotoSource(
            path=s["path"] if full_paths else s["file_name"],
            file_name=s["file_name"],
            cemetery_name=s["cemetery_name"],
            first_seen_at=s["first_seen_at"],
            available=Path(s["path"]).is_file(),
        )
        for s in conn.execute(
            "SELECT * FROM photo_sources WHERE photo_id=? ORDER BY id", (photo_id,)
        )
    ]
    return PhotoDetail(
        id=row["id"],
        sha256=row["sha256"],
        file_name=row["file_name"],
        original_path=row["original_path"] if full_paths else "",
        relative_path=row["relative_path"],
        source_folder=row["source_folder"] if full_paths else "",
        file_size=row["file_size"],
        format=row["format"],
        width=row["width"],
        height=row["height"],
        captured_at=row["captured_at"],
        imported_at=row["imported_at"],
        file_available=available,
        cemetery_id=row["cemetery_id"],
        cemetery=row["cemetery_name"],
        edit_kind=row["edit_kind"],
        sources=sources,
        counterparts=_counterparts(conn, row),
        annotation=annotation,
        neighbors=_neighbors(conn, photo_id, cemetery, language),
        ai_draft=ai_draft_info(conn, photo_id),
        **extra,
    )


def _visible(conn: sqlite3.Connection, user: Principal, photo_id: int):
    try:
        return wf.check_read(conn, user, photo_id)
    except wf.PhotoHidden as exc:
        raise HTTPException(404, f"Photo {photo_id} not found") from exc


def _serve(fn, row: sqlite3.Row, user: Principal):
    try:
        path = fn()
    except OriginalMissingError as exc:
        where = f" at {row['original_path']}" if user.is_admin else ""
        raise HTTPException(404, f"Original photo not found{where}. Was it moved?") from exc
    except ImageDecodeError as exc:
        raise HTTPException(422, str(exc) if user.is_admin else "The image could not be decoded.") from exc
    return FileResponse(path, media_type="image/jpeg", headers=IMAGE_HEADERS)


@router.get("/photos/{photo_id}/image")
def photo_image(
    photo_id: int,
    size: ImageSize = ImageSize.PREVIEW,
    user: Principal = Depends(ANY_ROLE),
    conn: sqlite3.Connection = Depends(get_conn),
    cache: ImageCache = Depends(get_cache),
):
    _visible(conn, user, photo_id)
    row = _photo_row(conn, photo_id)
    return _serve(lambda: cache.derived(Path(row["original_path"]), row["sha256"], size), row, user)


@router.get("/photos/{photo_id}/enhanced")
def photo_enhanced(
    photo_id: int,
    mode: Enhancement,
    size: ImageSize = ImageSize.PREVIEW,
    user: Principal = Depends(ANY_ROLE),
    conn: sqlite3.Connection = Depends(get_conn),
    cache: ImageCache = Depends(get_cache),
):
    if size == ImageSize.THUMB:
        raise HTTPException(400, "Enhancements are available for preview and full sizes only")
    _visible(conn, user, photo_id)
    row = _photo_row(conn, photo_id)
    return _serve(
        lambda: cache.enhanced(Path(row["original_path"]), row["sha256"], mode, size), row, user
    )


@router.post("/photos/integrity", dependencies=[Depends(ADMIN)])
def integrity_check(conn: sqlite3.Connection = Depends(get_conn)) -> dict:
    """Re-hash every original and confirm it is unchanged since import."""
    missing, modified, ok = [], [], 0
    for r in conn.execute("SELECT id, file_name, original_path, sha256 FROM photos"):
        p = Path(r["original_path"])
        if not p.is_file():
            missing.append(r["file_name"])
        elif sha256_file(p) != r["sha256"]:
            modified.append(r["file_name"])
        else:
            ok += 1
    return {"checked": ok + len(missing) + len(modified), "ok": ok, "missing": missing,
            "modified": modified}


# --- annotations ----------------------------------------------------------------
def _ann_errors(fn):
    try:
        return fn()
    except (svc.NotFound, wf.PhotoHidden) as exc:
        raise HTTPException(404, str(exc)) from exc
    except wf.WorkflowError as exc:
        raise HTTPException(exc.status, {"message": str(exc), **exc.extra}) from exc
    except svc.VersionConflict as exc:
        raise HTTPException(
            409, {"message": str(exc), "current_version": exc.current_version}
        ) from exc
    except svc.VerificationFailed as exc:
        raise HTTPException(
            422,
            {"message": str(exc),
             "problems": [p.model_dump() for p in exc.problems]},
        ) from exc


@router.get("/photos/{photo_id}/annotation", response_model=Annotation)
def get_annotation(photo_id: int, user: Principal = Depends(ANY_ROLE),
                   conn: sqlite3.Connection = Depends(get_conn)):
    def run():
        wf.check_read(conn, user, photo_id)
        return svc.get_annotation(conn, photo_id)

    return _ann_errors(run)


@router.put("/photos/{photo_id}/annotation", response_model=Annotation)
def save_annotation(
    photo_id: int,
    body: AnnotationUpdate,
    user: Principal = Depends(ANY_ROLE),
    conn: sqlite3.Connection = Depends(get_conn),
    settings: Settings = Depends(get_settings),
):
    """Autosave. Checks, in order: may this user edit the photo now (assignment state), does someone
    else hold the editing lock (423), is the client's version current (409 = no silent overwrite)."""

    def run():
        assignment = wf.check_write(conn, user, photo_id)
        held_before = wf.lock_info(conn, photo_id)
        wf.acquire_lock(conn, settings, user, photo_id)
        try:
            saved = svc.save_annotation(conn, photo_id, body, body.expected_version, user.username, user_id=user.id)
        except Exception:
            # A refused save (stale version, invalid data) must not leave a fresh lock behind that blocks others.
            if held_before is None:
                wf.release_lock(conn, user, photo_id)
            raise
        wf.after_save(conn, user, assignment)
        return saved

    return _ann_errors(run)


@router.post("/photos/{photo_id}/annotation/verify", response_model=Annotation)
def verify(
    photo_id: int,
    body: VersionGuard,
    user: Principal = Depends(STAFF),
    conn: sqlite3.Connection = Depends(get_conn),
):
    """Reviewers only. An assigned photo is verified by approving its submission."""

    def run():
        if wf.verify_guard(conn, user, photo_id) is not None:
            return wf.approve(conn, user, photo_id, body.expected_version)
        return svc.verify_annotation(conn, photo_id, body.expected_version, user.username, user_id=user.id)

    return _ann_errors(run)


@router.post("/photos/{photo_id}/annotation/reopen", response_model=Annotation)
def reopen(
    photo_id: int,
    body: VersionGuard,
    user: Principal = Depends(STAFF),
    conn: sqlite3.Connection = Depends(get_conn),
):
    return _ann_errors(
        lambda: svc.reopen_annotation(conn, photo_id, body.expected_version, user.username, user_id=user.id)
    )


@router.get("/photos/{photo_id}/annotation/revisions")
def revisions(photo_id: int, user: Principal = Depends(ANY_ROLE), conn: sqlite3.Connection = Depends(get_conn)):
    def run():
        wf.check_read(conn, user, photo_id)
        return svc.list_revisions(conn, photo_id)

    return _ann_errors(run)
