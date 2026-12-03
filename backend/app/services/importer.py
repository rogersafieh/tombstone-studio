"""Register photographs from a folder. Read-only with respect to the originals.

Every image is identified by its SHA-256. Importing the same bytes again (from the
same or another folder) never creates a second photo: the extra location is
recorded in ``photo_sources`` and, if the photo had no cemetery yet, the cemetery
is filled in.
"""
from __future__ import annotations

import os
import re
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

from ..config import SUPPORTED_EXTENSIONS
from ..db import iphone_variant
from ..schemas import CemeteryMode, ImportError_, ImportRequest, ImportResult
from .imaging import ImageDecodeError, probe, sha256_file


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def natural_key(text: str) -> str:
    """Zero-pad digit runs so IMG_99 sorts before IMG_100."""
    return re.sub(r"\d+", lambda m: m.group(0).zfill(12), text.lower())


class ImportFolderError(ValueError):
    pass


def _rel_dir(path: Path, root: Path) -> str:
    rel = path.parent.relative_to(root).as_posix()
    return "" if rel == "." else rel


def scan(
    folder: Path, recursive: bool, only_folders: list[str] | None = None
) -> tuple[list[Path], int]:
    pattern = folder.rglob("*") if recursive else folder.iterdir()
    wanted = {f.strip("/\\").replace("\\", "/") for f in only_folders} if only_folders else None
    files, unsupported = [], 0
    for p in pattern:
        if not p.is_file():
            continue
        if wanted is not None and _rel_dir(p, folder) not in wanted:
            continue
        if p.suffix.lower() in SUPPORTED_EXTENSIONS:
            files.append(p)
        elif not p.name.startswith("."):
            unsupported += 1
    files.sort(key=lambda p: natural_key(str(p.relative_to(folder))))
    return files, unsupported


def _norm(path: str | Path) -> str:
    return os.path.normcase(os.path.abspath(str(path))).rstrip("\\/")


def load_exclusions(conn: sqlite3.Connection) -> list[str]:
    return [_norm(r["path"]) for r in conn.execute("SELECT path FROM import_exclusions")]


def is_excluded(path: Path, exclusions: list[str]) -> bool:
    p = _norm(path)
    return any(p == e or p.startswith(e + os.sep) for e in exclusions)


def add_exclusion(conn: sqlite3.Connection, path: str, reason: str | None) -> str:
    norm = os.path.abspath(os.path.expandvars(path.strip().strip('"')))
    conn.execute(
        "INSERT INTO import_exclusions(path, reason, created_at) VALUES (?,?,?)"
        " ON CONFLICT(path) DO UPDATE SET reason=excluded.reason",
        (norm, reason, now_iso()),
    )
    conn.commit()
    return norm


def get_or_create_cemetery(conn: sqlite3.Connection, name: str) -> int:
    name = " ".join(name.split())
    row = conn.execute("SELECT id FROM cemeteries WHERE name = ?", (name,)).fetchone()
    if row:
        return row["id"]
    return int(
        conn.execute(
            "INSERT INTO cemeteries(name, created_at) VALUES (?, ?)", (name, now_iso())
        ).lastrowid
    )


def _cemetery_name(path: Path, root: Path, req: ImportRequest) -> str | None:
    if req.cemetery_mode == CemeteryMode.FIXED:
        return (req.cemetery_name or "").strip() or None
    if req.cemetery_mode == CemeteryMode.FOLDER:
        return path.parent.name if path.parent != root else root.name
    return None


def _record_source(conn, photo_id: int, path: Path, cemetery: str | None) -> bool:
    cur = conn.execute(
        "INSERT OR IGNORE INTO photo_sources(photo_id, path, file_name, cemetery_name, first_seen_at)"
        " VALUES (?,?,?,?,?)",
        (photo_id, str(path), path.name, cemetery, now_iso()),
    )
    return cur.rowcount > 0


def import_folder(
    conn: sqlite3.Connection, req: ImportRequest, annotator: str
) -> tuple[ImportResult, list[tuple[Path, str]]]:
    """Import a folder. Returns the result and (path, sha) of newly added photos."""
    folder = Path(req.folder.strip().strip('"')).expanduser()
    if not folder.exists():
        raise ImportFolderError(f"Folder does not exist: {folder}")
    if not folder.is_dir():
        raise ImportFolderError(f"Not a folder: {folder}")
    folder = folder.resolve()

    files, unsupported = scan(folder, req.recursive, req.only_folders)
    exclusions = load_exclusions(conn)
    excluded = sum(1 for p in files if is_excluded(p, exclusions))
    files = [p for p in files if not is_excluded(p, exclusions)]
    added = relocated = duplicates = assigned = sources = 0
    skipped_new: set[str] = set()  # unique images not added (link-only mode)
    errors: list[ImportError_] = []
    new_items: list[tuple[Path, str]] = []
    cem_cache: dict[str, int] = {}

    def cem_id(name: str | None) -> int | None:
        if not name:
            return None
        if name not in cem_cache:
            cem_cache[name] = get_or_create_cemetery(conn, name)
        return cem_cache[name]

    for path in files:
        rel = path.relative_to(folder).as_posix()
        cemetery = _cemetery_name(path, folder, req)
        try:
            sha = sha256_file(path)
            existing = conn.execute(
                "SELECT id, original_path, cemetery_id FROM photos WHERE sha256 = ?", (sha,)
            ).fetchone()
            if existing:
                duplicates += 1
                if existing["original_path"] != str(path) and not Path(
                    existing["original_path"]
                ).exists():
                    # Same bytes, old location gone: the folder was moved. Keep the annotation.
                    conn.execute(
                        "UPDATE photos SET original_path=?, source_folder=?, relative_path=? "
                        "WHERE id=?",
                        (str(path), str(folder), rel, existing["id"]),
                    )
                    relocated += 1
                    duplicates -= 1
                if existing["cemetery_id"] is None and cemetery:
                    conn.execute(
                        "UPDATE photos SET cemetery_id=? WHERE id=?",
                        (cem_id(cemetery), existing["id"]),
                    )
                    assigned += 1
                sources += _record_source(conn, existing["id"], path, cemetery)
                continue

            if req.link_existing_only:
                skipped_new.add(sha)
                continue

            info = probe(path)
            base, kind = iphone_variant(path.name)
            ts = now_iso()
            cur = conn.execute(
                "INSERT INTO photos(sha256, file_name, original_path, source_folder, relative_path,"
                " file_size, format, width, height, captured_at, sort_key, imported_at,"
                " cemetery_id, iphone_base, edit_kind)"
                " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    sha,
                    path.name,
                    str(path),
                    str(folder),
                    rel,
                    path.stat().st_size,
                    info["format"],
                    info["width"],
                    info["height"],
                    info["captured_at"],
                    natural_key(path.name),
                    ts,
                    cem_id(cemetery),
                    base,
                    kind,
                ),
            )
            photo_id = int(cur.lastrowid)
            conn.execute(
                "INSERT INTO annotations(photo_id, status, annotator, created_at, updated_at)"
                " VALUES (?, 'pending', ?, ?, ?)",
                (photo_id, annotator, ts, ts),
            )
            sources += _record_source(conn, photo_id, path, cemetery)
            added += 1
            new_items.append((path, sha))
        except ImageDecodeError as exc:
            errors.append(ImportError_(file=rel, error=str(exc)))
        except OSError as exc:
            errors.append(ImportError_(file=rel, error=f"File access error: {exc}"))
    conn.commit()

    total = conn.execute("SELECT COUNT(*) FROM photos").fetchone()[0]
    result = ImportResult(
        folder=str(folder),
        scanned=len(files),
        added=added,
        relocated=relocated,
        duplicates=duplicates,
        skipped_new=len(skipped_new),
        excluded=excluded,
        cemeteries_assigned=assigned,
        sources_recorded=sources,
        unsupported=unsupported,
        errors=errors,
        total_photos=total,
    )
    return result, new_items
