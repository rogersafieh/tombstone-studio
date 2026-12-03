"""Database backups and restoration.

* A backup is a consistent copy made with SQLite's online backup API (safe while the app runs and
  people are saving), followed by ``PRAGMA integrity_check`` on the copy and a SHA-256 side file.
* Automatic backups (``backup_interval_hours``) are named ``*_auto_*.db``; only those are pruned
  (``backup_keep``). Manual, migration and pre-import backups are never deleted by the app.
* Restoring replaces the live database with a backup. It is only done from the command line with
  the app stopped (``python -m app.manage restore``; ``scripts/restore-db.ps1``), after checking the
  backup, and after taking a ``pre_restore`` backup of the current database.
"""
from __future__ import annotations

import hashlib
import logging
import re
import sqlite3
import threading
from datetime import datetime
from pathlib import Path

from ..db import SCHEMA_VERSION, backup_named, closing_conn, init_db

log = logging.getLogger("tombstone.backups")

NAME_RE = re.compile(r"^[A-Za-z0-9._-]+\.db$")


class BackupError(Exception):
    pass


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def inspect(path: Path) -> dict:
    """Open a backup read-only and report integrity, schema version and row counts."""
    if not path.is_file():
        raise BackupError(f"No such file: {path.name}")
    try:
        conn = sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)
        try:
            integrity = conn.execute("PRAGMA integrity_check").fetchone()[0]
            version = conn.execute("SELECT value FROM meta WHERE key='schema_version'").fetchone()
            counts = {}
            for t in ("photos", "annotations", "legacy_records", "benchmark_items", "users"):
                try:
                    counts[t] = conn.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0]
                except sqlite3.OperationalError:
                    counts[t] = None
            verified = conn.execute("SELECT COUNT(*) FROM annotations WHERE status='verified'").fetchone()[0]
        finally:
            conn.close()
    except sqlite3.DatabaseError as exc:
        raise BackupError(f"{path.name} is not a readable Tombstone Studio database: {exc}") from exc
    return {
        "integrity": integrity,
        "schema_version": int(version[0]) if version else None,
        "counts": counts,
        "verified": verified,
    }


def create(db_path: Path, label: str = "manual") -> dict:
    label = re.sub(r"[^A-Za-z0-9_-]+", "_", label)[:40] or "manual"
    with closing_conn(db_path) as conn:
        dest = backup_named(conn, db_path, label)
    info = inspect(dest)
    if info["integrity"] != "ok":
        raise BackupError(f"Integrity check of the new backup failed: {info['integrity']}")
    sha = _sha256(dest)
    dest.with_suffix(".db.sha256").write_text(f"{sha}  {dest.name}\n", encoding="ascii")
    return {"name": dest.name, "bytes": dest.stat().st_size, "sha256": sha, **info}


def list_backups(backup_dir: Path) -> list[dict]:
    if not backup_dir.is_dir():
        return []
    out = []
    for p in sorted(backup_dir.glob("*.db"), key=lambda p: p.stat().st_mtime, reverse=True):
        side = p.with_suffix(".db.sha256")
        kind = ("automatic" if "_auto_" in p.name else "migration" if re.search(r"_v\d+_\d{8}_", p.name)
                else "pre_restore" if "_pre_restore_" in p.name else "manual" if "_manual_" in p.name
                else "before change")
        out.append({
            "name": p.name,
            "bytes": p.stat().st_size,
            "created_at": datetime.fromtimestamp(p.stat().st_mtime).astimezone().isoformat(timespec="seconds"),
            "kind": kind,
            "sha256": side.read_text(encoding="ascii").split()[0] if side.is_file() else None,
        })
    return out


def resolve(backup_dir: Path, name: str) -> Path:
    """A backup file by name, refusing anything that is not a plain file name in the backup folder."""
    if not NAME_RE.match(name or ""):
        raise BackupError("Invalid backup name.")
    p = (backup_dir / name).resolve()
    if p.parent != backup_dir.resolve() or not p.is_file():
        raise BackupError("Backup not found.")
    return p


def prune_automatic(backup_dir: Path, keep: int) -> int:
    autos = sorted(backup_dir.glob("*_auto_*.db"), key=lambda p: p.stat().st_mtime, reverse=True)
    removed = 0
    for p in autos[max(keep, 1):]:
        p.unlink(missing_ok=True)
        p.with_suffix(".db.sha256").unlink(missing_ok=True)
        removed += 1
    return removed


def restore(db_path: Path, backup: Path) -> dict:
    """Replace the live database with ``backup`` (app must be stopped). Returns a report."""
    info = inspect(backup)
    if info["integrity"] != "ok":
        raise BackupError(f"The backup failed its integrity check: {info['integrity']}")
    if info["schema_version"] is None or info["schema_version"] > SCHEMA_VERSION:
        raise BackupError(
            f"The backup has schema version {info['schema_version']}; this app supports up to {SCHEMA_VERSION}."
        )
    if info["counts"].get("photos") is None:
        raise BackupError("The backup has no photos table; it is not a Tombstone Studio database.")
    safety = None
    if db_path.exists():
        safety = create(db_path, "pre_restore")["name"]
    src = sqlite3.connect(backup.resolve().as_uri() + "?mode=ro", uri=True)
    dest = sqlite3.connect(db_path)
    try:
        src.backup(dest)  # page-by-page copy into the live file (works in WAL mode)
    finally:
        dest.close()
        src.close()
    init_db(db_path)  # migrates an older backup to the current schema (with its own backup first)
    after = inspect(db_path)
    return {"restored_from": backup.name, "safety_backup": safety, "before": info, "after": after}


class AutoBackup:
    """Background thread: one automatic backup every ``interval_hours`` (first one after 1 minute)."""

    def __init__(self, db_path: Path, backup_dir: Path, interval_hours: float, keep: int):
        self.db_path, self.backup_dir = db_path, backup_dir
        self.interval = interval_hours * 3600
        self.keep = keep
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, name="auto-backup", daemon=True)

    def start(self) -> None:
        if self.interval > 0:
            self._thread.start()

    def _due(self) -> bool:
        autos = sorted(self.backup_dir.glob("*_auto_*.db"), key=lambda p: p.stat().st_mtime)
        if not autos:
            return True
        return (datetime.now().timestamp() - autos[-1].stat().st_mtime) >= self.interval

    def _run(self) -> None:
        if self._stop.wait(60):
            return
        while not self._stop.is_set():
            try:
                if self._due():
                    info = create(self.db_path, "auto")
                    removed = prune_automatic(self.backup_dir, self.keep)
                    log.info("Automatic backup %s (%d old automatic backups pruned)", info["name"], removed)
            except Exception:  # noqa: BLE001
                log.exception("Automatic backup failed")
            if self._stop.wait(min(self.interval, 3600)):
                return

    def shutdown(self) -> None:
        self._stop.set()
