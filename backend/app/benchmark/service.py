"""Benchmark sets: draft selection, manual adjustment, freezing and integrity.

Lifecycle: a *draft* can be edited freely (add / remove photos, set strata). *Freezing* re-hashes
every original, assigns blind codes (BM-01...) in a seeded random order, writes a manifest and its
SHA-256, and from then on SQLite triggers refuse any change to the set. Every photo of a frozen
item's grave group is held out of training exports (see ``graves.test_photo_ids``).
"""
from __future__ import annotations

import hashlib
import json
import random
import sqlite3
from pathlib import Path

from ..db import STRATA
from ..services.imaging import ImageCache, sha256_file
from ..services.importer import now_iso
from . import graves

# Photos whose model output was already looked at during development (Phase 3 experiment).
DEVELOPMENT_PHOTOS = [60, 281, 122]

TARGET_QUOTAS = {
    "clear_arabic": 6,
    "weathered_arabic": 5,
    "calligraphy": 3,
    "hebrew": 3,
    "mixed": 3,
}
MIN_PER_STRATUM = 2
MIN_MULTIPLE_CALENDARS = 2

STRATUM_LABELS = {
    "unassigned": "Not assigned",
    "clear_arabic": "Clear Arabic",
    "weathered_arabic": "Weathered Arabic",
    "calligraphy": "Calligraphy",
    "hebrew": "Hebrew",
    "mixed": "Mixed (Arabic + Hebrew)",
}


class BenchmarkError(ValueError):
    """A request that conflicts with the benchmark's rules (HTTP 409/422)."""

    def __init__(self, message: str, problems: list[str] | None = None, status: int = 422):
        super().__init__(message)
        self.problems = problems or []
        self.status = status


class NotFound(LookupError):
    pass


def _bench(conn: sqlite3.Connection, bench_id: int) -> sqlite3.Row:
    row = conn.execute("SELECT * FROM benchmarks WHERE id=?", (bench_id,)).fetchone()
    if row is None:
        raise NotFound(f"Benchmark {bench_id} not found")
    return row


def _draft(conn: sqlite3.Connection, bench_id: int) -> sqlite3.Row:
    row = _bench(conn, bench_id)
    if row["status"] != "draft":
        raise BenchmarkError("This benchmark is frozen and can no longer be changed.", status=409)
    return row


def create(conn: sqlite3.Connection, name: str, target_size: int = 20, seed: int | None = None,
           excluded: list[int] | None = None, notes: str = "") -> int:
    name = name.strip()
    if not name:
        raise BenchmarkError("A benchmark needs a name.")
    if conn.execute("SELECT 1 FROM benchmarks WHERE name=?", (name,)).fetchone():
        raise BenchmarkError(f"A benchmark named '{name}' already exists.", status=409)
    seed = seed if seed is not None else random.SystemRandom().randrange(1, 2**31)
    excluded = sorted(set(DEVELOPMENT_PHOTOS if excluded is None else excluded))
    cur = conn.execute(
        "INSERT INTO benchmarks(name, target_size, seed, excluded_photo_ids, notes, created_at)"
        " VALUES (?,?,?,?,?,?)",
        (name, target_size, seed, json.dumps(excluded), notes, now_iso()),
    )
    conn.commit()
    return int(cur.lastrowid)


def _blocked(conn: sqlite3.Connection, bench: sqlite3.Row) -> dict[int, str]:
    """photo id -> reason it cannot join this benchmark."""
    out: dict[int, str] = {}
    excluded = json.loads(bench["excluded_photo_ids"])
    for pid, members in graves.group_members(conn, excluded).items():
        for m in members:
            out[m] = (
                f"photo {pid} is excluded from this benchmark (its model output was seen during development)"
                if m == pid else f"same grave as excluded photo {pid}"
            )
    # Graves already held out by another frozen benchmark stay test data for that benchmark.
    for pid in graves.test_photo_ids(conn):
        out.setdefault(pid, "already part of another frozen benchmark's test graves")
    return out


def add_items(conn: sqlite3.Connection, bench_id: int, photo_ids: list[int],
              stratum: str = "unassigned", added_by: str = "manual") -> dict:
    bench = _draft(conn, bench_id)
    if stratum not in STRATA:
        raise BenchmarkError(f"Unknown stratum '{stratum}'.")
    blocked = _blocked(conn, bench)
    current = {r["photo_id"] for r in conn.execute(
        "SELECT photo_id FROM benchmark_items WHERE benchmark_id=?", (bench_id,))}
    groups_now = graves.group_members(conn, list(current))
    taken = {m: pid for pid, ms in groups_now.items() for m in ms}
    added, problems = [], []
    for pid in photo_ids:
        row = conn.execute("SELECT id, sha256 FROM photos WHERE id=?", (pid,)).fetchone()
        if row is None:
            problems.append(f"Photo {pid} does not exist.")
        elif pid in current:
            problems.append(f"Photo {pid} is already in this benchmark.")
        elif pid in blocked:
            problems.append(f"Photo {pid} cannot be used: {blocked[pid]}.")
        elif pid in taken:
            problems.append(f"Photo {pid} shows the same grave as photo {taken[pid]}, which is already selected.")
        else:
            conn.execute(
                "INSERT INTO benchmark_items(benchmark_id, photo_id, stratum, sha256, added_by, added_at)"
                " VALUES (?,?,?,?,?,?)",
                (bench_id, pid, stratum, row["sha256"], added_by, now_iso()),
            )
            current.add(pid)
            for m in graves.group_members(conn, [pid])[pid]:
                taken[m] = pid
            added.append(pid)
    conn.commit()
    if problems and not added:
        raise BenchmarkError("No photo was added.", problems)
    return {"added": added, "problems": problems}


def update_item(conn: sqlite3.Connection, bench_id: int, photo_id: int, *, stratum: str | None = None,
                multiple_calendars: bool | None = None, note: str | None = None) -> None:
    _draft(conn, bench_id)
    if stratum is not None and stratum not in STRATA:
        raise BenchmarkError(f"Unknown stratum '{stratum}'.")
    sets, params = [], []
    for col, val in (("stratum", stratum), ("multiple_calendars", None if multiple_calendars is None else int(multiple_calendars)), ("note", note)):
        if val is not None:
            sets.append(f"{col}=?")
            params.append(val)
    if not sets:
        return
    cur = conn.execute(
        f"UPDATE benchmark_items SET {', '.join(sets)} WHERE benchmark_id=? AND photo_id=?",
        [*params, bench_id, photo_id],
    )
    if cur.rowcount == 0:
        raise NotFound(f"Photo {photo_id} is not in this benchmark")
    conn.commit()


def remove_item(conn: sqlite3.Connection, bench_id: int, photo_id: int) -> None:
    _draft(conn, bench_id)
    cur = conn.execute(
        "DELETE FROM benchmark_items WHERE benchmark_id=? AND photo_id=?", (bench_id, photo_id))
    if cur.rowcount == 0:
        raise NotFound(f"Photo {photo_id} is not in this benchmark")
    conn.commit()


def set_exclusions(conn: sqlite3.Connection, bench_id: int, excluded: list[int]) -> None:
    _draft(conn, bench_id)
    conn.execute("UPDATE benchmarks SET excluded_photo_ids=? WHERE id=?",
                 (json.dumps(sorted(set(excluded))), bench_id))
    conn.commit()


def suggest(conn: sqlite3.Connection, bench_id: int, cache: ImageCache) -> dict:
    """Fill the draft up to its target size with photos spread across cemeteries.

    Strata cannot be read from pixels without a model, so suggested photos come in as
    'unassigned' unless their (human) annotation already has a language. A person assigns the
    stratum of every photo before freezing.
    """
    bench = _draft(conn, bench_id)
    rng = random.Random(bench["seed"])
    have = [r["photo_id"] for r in conn.execute(
        "SELECT photo_id FROM benchmark_items WHERE benchmark_id=?", (bench_id,))]
    need = bench["target_size"] - len(have)
    if need <= 0:
        return {"added": [], "problems": []}
    if not conn.execute("SELECT 1 FROM grave_links LIMIT 1").fetchone():
        graves.scan(conn, cache, None)  # first use: find same-grave candidates library-wide (~20 s)
    blocked = _blocked(conn, bench)
    taken = {m for ms in graves.group_members(conn, have).values() for m in ms}
    rows = conn.execute(
        "SELECT p.id, p.cemetery_id, a.language FROM photos p JOIN annotations a ON a.photo_id = p.id"
        " ORDER BY p.id"
    ).fetchall()
    pool: dict = {}
    for r in rows:
        if r["id"] in blocked or r["id"] in taken:
            continue
        pool.setdefault(r["cemetery_id"], []).append(r)
    for lst in pool.values():
        rng.shuffle(lst)
    # Round-robin across cemeteries, larger cemeteries first, so small ones are represented too.
    order = sorted(pool, key=lambda c: (-len(pool[c]), c or 0))
    picked: list[sqlite3.Row] = []
    while len(picked) < need and any(pool[c] for c in order):
        for c in order:
            if pool[c] and len(picked) < need:
                cand = pool[c].pop()
                members = graves.group_members(conn, [cand["id"]])[cand["id"]]
                if taken & set(members):
                    continue
                taken.update(members)
                picked.append(cand)
    lang_stratum = {"hebrew": "hebrew", "mixed": "mixed"}
    added = []
    for r in picked:
        res = add_items(conn, bench_id, [r["id"]], lang_stratum.get(r["language"], "unassigned"), "suggestion")
        added += res["added"]
    return {"added": added, "problems": []}


def check(conn: sqlite3.Connection, bench_id: int) -> list[str]:
    """Problems that prevent freezing (empty list = ready)."""
    bench = _bench(conn, bench_id)
    items = conn.execute(
        "SELECT * FROM benchmark_items WHERE benchmark_id=?", (bench_id,)).fetchall()
    problems = []
    if len(items) != bench["target_size"]:
        problems.append(f"The benchmark needs exactly {bench['target_size']} photos (now {len(items)}).")
    counts = {s: 0 for s in STRATA}
    for it in items:
        counts[it["stratum"]] += 1
    if counts["unassigned"]:
        problems.append(f"{counts['unassigned']} photo(s) have no stratum yet.")
    for s in TARGET_QUOTAS:
        if counts[s] < MIN_PER_STRATUM:
            problems.append(f"'{STRATUM_LABELS[s]}' needs at least {MIN_PER_STRATUM} photos (now {counts[s]}).")
    multi = sum(it["multiple_calendars"] for it in items)
    if multi < MIN_MULTIPLE_CALENDARS:
        problems.append(f"At least {MIN_MULTIPLE_CALENDARS} photos must show dates in more than one calendar (now {multi}).")
    blocked = _blocked(conn, bench)
    for it in items:
        if it["photo_id"] in blocked:
            problems.append(f"Photo {it['photo_id']}: {blocked[it['photo_id']]}.")
    ids = [it["photo_id"] for it in items]
    groups = graves.group_members(conn, ids)
    for a in ids:
        for b in groups[a]:
            if b in ids and b > a:
                problems.append(f"Photos {a} and {b} show the same grave (or are an undecided same-grave suggestion).")
    return problems


def freeze(conn: sqlite3.Connection, bench_id: int, cache: ImageCache) -> dict:
    bench = _draft(conn, bench_id)
    ids = [r["photo_id"] for r in conn.execute(
        "SELECT photo_id FROM benchmark_items WHERE benchmark_id=?", (bench_id,))]
    graves.scan(conn, cache, ids)  # make sure same-grave candidates of every item are known
    problems = check(conn, bench_id)
    items = conn.execute(
        "SELECT i.*, p.original_path, p.sha256 AS photo_sha, p.width, p.height, p.format, c.name AS cemetery"
        " FROM benchmark_items i JOIN photos p ON p.id = i.photo_id"
        " LEFT JOIN cemeteries c ON c.id = p.cemetery_id WHERE i.benchmark_id=? ORDER BY i.photo_id",
        (bench_id,),
    ).fetchall()
    for it in items:
        path = Path(it["original_path"])
        if not path.is_file():
            problems.append(f"Photo {it['photo_id']}: original not found at {path}.")
        elif sha256_file(path) != it["photo_sha"]:
            problems.append(f"Photo {it['photo_id']}: original file changed since import (SHA-256 mismatch).")
    if problems:
        raise BenchmarkError("The benchmark cannot be frozen yet.", problems)
    order = list(items)
    random.Random(bench["seed"]).shuffle(order)  # codes reveal neither stratum nor cemetery
    width = max(2, len(str(len(order))))
    codes = {it["photo_id"]: f"BM-{i:0{width}d}" for i, it in enumerate(order, 1)}
    members = graves.group_members(conn, [it["photo_id"] for it in items])
    ts = now_iso()
    manifest = {
        "benchmark": bench["name"],
        "frozen_at": ts,
        "seed": bench["seed"],
        "excluded_photo_ids": json.loads(bench["excluded_photo_ids"]),
        "items": [
            {
                "code": codes[it["photo_id"]],
                "photo_id": it["photo_id"],
                "sha256": it["photo_sha"],
                "stratum": it["stratum"],
                "multiple_calendars": bool(it["multiple_calendars"]),
                "cemetery": it["cemetery"],
                "width": it["width"],
                "height": it["height"],
                "format": it["format"],
                "held_out_grave_group": members[it["photo_id"]],
            }
            for it in sorted(items, key=lambda r: codes[r["photo_id"]])
        ],
    }
    blob = json.dumps(manifest, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    digest = hashlib.sha256(blob.encode("utf-8")).hexdigest()
    conn.isolation_level = None
    conn.execute("BEGIN IMMEDIATE")
    try:
        for pid, code in codes.items():
            conn.execute("UPDATE benchmark_items SET code=? WHERE benchmark_id=? AND photo_id=?",
                         (code, bench_id, pid))
        conn.execute(
            "UPDATE benchmarks SET status='frozen', frozen_at=?, manifest_json=?, manifest_sha256=?"
            " WHERE id=?",
            (ts, blob, digest, bench_id),
        )
        conn.execute("COMMIT")
    except Exception:
        conn.execute("ROLLBACK")
        raise
    finally:
        conn.isolation_level = ""
    return {"manifest_sha256": digest, "codes": codes}


def verify(conn: sqlite3.Connection, bench_id: int) -> dict:
    """Re-hash the manifest and every original of a frozen benchmark."""
    bench = _bench(conn, bench_id)
    if bench["status"] != "frozen":
        raise BenchmarkError("Only a frozen benchmark has a manifest to verify.", status=409)
    blob = bench["manifest_json"]
    manifest_ok = hashlib.sha256(blob.encode("utf-8")).hexdigest() == bench["manifest_sha256"]
    manifest = json.loads(blob)
    results = []
    for it in manifest["items"]:
        row = conn.execute("SELECT original_path FROM photos WHERE id=?", (it["photo_id"],)).fetchone()
        path = Path(row["original_path"]) if row else None
        ok = bool(path and path.is_file() and sha256_file(path) == it["sha256"])
        results.append({"code": it["code"], "photo_id": it["photo_id"], "ok": ok})
    return {
        "manifest_ok": manifest_ok,
        "originals_ok": all(r["ok"] for r in results),
        "items": results,
    }


def detail(conn: sqlite3.Connection, bench_id: int) -> dict:
    bench = _bench(conn, bench_id)
    items = conn.execute(
        "SELECT i.*, p.file_name, p.format, p.width, p.height, c.name AS cemetery, a.status AS annotation_status,"
        " a.language AS annotation_language"
        " FROM benchmark_items i JOIN photos p ON p.id = i.photo_id"
        " LEFT JOIN cemeteries c ON c.id = p.cemetery_id LEFT JOIN annotations a ON a.photo_id = p.id"
        " WHERE i.benchmark_id=? ORDER BY COALESCE(i.code, ''), i.added_at, i.photo_id",
        (bench_id,),
    ).fetchall()
    ids = [it["photo_id"] for it in items]
    refs: dict[int, list[dict]] = {}
    for r in conn.execute(
        "SELECT id, photo_id, annotator, source, created_at FROM benchmark_references WHERE benchmark_id=?"
        " ORDER BY annotator", (bench_id,)
    ):
        refs.setdefault(r["photo_id"], []).append(dict(r))
    links = graves.links_for(conn, ids)
    members = graves.group_members(conn, ids)
    counts = {s: 0 for s in STRATA}
    for it in items:
        counts[it["stratum"]] += 1
    return {
        "id": bench["id"],
        "name": bench["name"],
        "status": bench["status"],
        "target_size": bench["target_size"],
        "seed": bench["seed"],
        "notes": bench["notes"],
        "excluded_photo_ids": json.loads(bench["excluded_photo_ids"]),
        "created_at": bench["created_at"],
        "frozen_at": bench["frozen_at"],
        "manifest_sha256": bench["manifest_sha256"],
        "quotas": TARGET_QUOTAS,
        "min_per_stratum": MIN_PER_STRATUM,
        "min_multiple_calendars": MIN_MULTIPLE_CALENDARS,
        "strata": STRATUM_LABELS,
        "stratum_counts": counts,
        "multiple_calendars_count": sum(it["multiple_calendars"] for it in items),
        "problems": check(conn, bench_id) if bench["status"] == "draft" else [],
        "items": [
            {
                "photo_id": it["photo_id"],
                "code": it["code"],
                "stratum": it["stratum"],
                "multiple_calendars": bool(it["multiple_calendars"]),
                "note": it["note"],
                "added_by": it["added_by"],
                "sha256": it["sha256"],
                "file_name": it["file_name"],
                "format": it["format"],
                "width": it["width"],
                "height": it["height"],
                "cemetery": it["cemetery"],
                "annotation_status": it["annotation_status"],
                "references": refs.get(it["photo_id"], []),
                "grave_group": members[it["photo_id"]],
                "grave_links": [
                    {**lk, "other": lk["photo_b"] if lk["photo_a"] == it["photo_id"] else lk["photo_a"]}
                    for lk in links
                    if it["photo_id"] in (lk["photo_a"], lk["photo_b"])
                ],
            }
            for it in items
        ],
    }


def list_benchmarks(conn: sqlite3.Connection) -> list[dict]:
    rows = conn.execute(
        "SELECT b.id, b.name, b.status, b.target_size, b.created_at, b.frozen_at, b.manifest_sha256,"
        " (SELECT COUNT(*) FROM benchmark_items i WHERE i.benchmark_id = b.id) AS items"
        " FROM benchmarks b ORDER BY b.id"
    ).fetchall()
    return [dict(r) for r in rows]


def delete_draft(conn: sqlite3.Connection, bench_id: int) -> None:
    _draft(conn, bench_id)
    conn.execute("DELETE FROM benchmarks WHERE id=?", (bench_id,))
    conn.commit()
