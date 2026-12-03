"""Same-grave detection, so photos of one grave never end up in both training and test data.

Signals (all computed from cached thumbnails; originals are only read to create them):

* ``visual_near_identical`` - difference-hash distance <= 6 or >= 200 matched image features:
  a retake or burst shot. Recorded as **same** automatically.
* ``visual_features`` - >= 16 ORB features consistent with one homography (same stone from
  another angle, but also two stones of an identical template, e.g. military headstones).
  Recorded as a **suggestion** for a human to decide.
* ``catalogue_label`` - two photos in one cemetery whose catalogue labels carry the same name
  after the catalogue number. Recorded as a suggestion. (Labels are used for grouping only,
  never as transcriptions.)

Grouping is conservative: for the train/test guard an undecided suggestion counts as *same grave*
until a human marks it *different*. Over-grouping only removes a few photos from training; under-
grouping would leak test graves into training.
"""
from __future__ import annotations

import re
import sqlite3
import threading
import unicodedata
from pathlib import Path

import cv2
import numpy as np

from ..services.imaging import ImageCache, ImageSize
from ..services.importer import now_iso

NEAR_IDENTICAL_DHASH = 6
NEAR_IDENTICAL_INLIERS = 200
SUGGEST_INLIERS = 16
SUGGEST_DHASH = 20

_features: dict[str, tuple[np.ndarray, np.ndarray | None, np.ndarray | None]] = {}
_features_lock = threading.Lock()


def _thumb(cache: ImageCache, row: sqlite3.Row) -> np.ndarray:
    path = cache.derived(Path(row["original_path"]), row["sha256"], ImageSize.THUMB)
    img = cv2.imdecode(np.fromfile(str(path), dtype=np.uint8), cv2.IMREAD_GRAYSCALE)
    if img is None:
        raise ValueError(f"Unreadable thumbnail for photo {row['id']}")
    return img


def features(cache: ImageCache, row: sqlite3.Row):
    sha = row["sha256"]
    with _features_lock:
        hit = _features.get(sha)
    if hit is not None:
        return hit
    g = _thumb(cache, row)
    small = cv2.resize(g, (17, 16), interpolation=cv2.INTER_AREA).astype(np.int16)
    dhash = (small[:, 1:] > small[:, :-1]).flatten()
    kp, des = cv2.ORB_create(nfeatures=800).detectAndCompute(g, None)
    pts = np.float32([k.pt for k in kp]) if kp else None
    out = (dhash, pts, des)
    with _features_lock:
        _features[sha] = out
    return out


def _inliers(fa, fb) -> int:
    _, pa, da = fa
    _, pb, db = fb
    if da is None or db is None or len(da) < 10 or len(db) < 10:
        return 0
    matches = cv2.BFMatcher(cv2.NORM_HAMMING).knnMatch(da, db, k=2)
    good = [m[0] for m in matches if len(m) == 2 and m[0].distance < 0.75 * m[1].distance]
    if len(good) < 12:
        return 0
    src = pa[[g.queryIdx for g in good]]
    dst = pb[[g.trainIdx for g in good]]
    _, mask = cv2.findHomography(src, dst, cv2.RANSAC, 5.0)
    return int(mask.sum()) if mask is not None else 0


_CATALOGUE = re.compile(r"^\s*\d{2,7}\s*(?:\(\d+\))?\s*[-–]?\s*")


def catalogue_name(file_name: str) -> str:
    stem = Path(file_name).stem
    name = _CATALOGUE.sub("", stem)
    name = unicodedata.normalize("NFKC", name).casefold()
    return re.sub(r"\s+", " ", name).strip()


def _key(a: int, b: int) -> tuple[int, int]:
    return (a, b) if a < b else (b, a)


def _record(conn: sqlite3.Connection, a: int, b: int, status: str, method: str, score: float) -> bool:
    """Insert an automatic link unless one exists. Human decisions are never overwritten."""
    a, b = _key(a, b)
    cur = conn.execute(
        "INSERT OR IGNORE INTO grave_links(photo_a, photo_b, status, method, score, decided_by,"
        " created_at) VALUES (?,?,?,?,?,?,?)",
        (a, b, status, method, score, "auto" if status == "same" else None, now_iso()),
    )
    return cur.rowcount > 0


def scan(conn: sqlite3.Connection, cache: ImageCache, photo_ids: list[int] | None = None) -> dict:
    """Compare photos with every other photo of the same cemetery and record links.

    ``photo_ids`` limits the scan to pairs involving those photos (fast: used for benchmarks).
    """
    rows = conn.execute(
        "SELECT id, sha256, original_path, cemetery_id, file_name FROM photos"
    ).fetchall()
    by_id = {r["id"]: r for r in rows}
    labels: dict[int, set[str]] = {}
    for s in conn.execute("SELECT photo_id, file_name FROM photo_sources"):
        n = catalogue_name(s["file_name"])
        if n and not re.fullmatch(r"img_e?\d+", n):
            labels.setdefault(s["photo_id"], set()).add(n)
    targets = set(photo_ids) if photo_ids else set(by_id)
    by_cemetery: dict = {}
    for r in rows:
        by_cemetery.setdefault(r["cemetery_id"], []).append(r["id"])
    added = {"same": 0, "suggested": 0}
    compared = skipped = 0
    seen: set[tuple[int, int]] = set()
    for t in sorted(targets):
        if t not in by_id:
            continue
        for o in by_cemetery.get(by_id[t]["cemetery_id"], []):
            if o == t or _key(t, o) in seen:
                continue
            seen.add(_key(t, o))
            try:
                fa, fb = features(cache, by_id[t]), features(cache, by_id[o])
            except Exception:  # noqa: BLE001 - a missing original must not stop the scan
                skipped += 1
                continue
            compared += 1
            dist = int((fa[0] != fb[0]).sum())
            if dist <= NEAR_IDENTICAL_DHASH:
                added["same"] += _record(conn, t, o, "same", "visual_near_identical", dist)
                continue
            inl = _inliers(fa, fb)
            if inl >= NEAR_IDENTICAL_INLIERS:
                added["same"] += _record(conn, t, o, "same", "visual_near_identical", inl)
            elif inl >= SUGGEST_INLIERS or dist <= SUGGEST_DHASH:
                added["suggested"] += _record(conn, t, o, "suggested", "visual_features", inl)
            elif labels.get(t) and labels.get(o) and labels[t] & labels[o]:
                added["suggested"] += _record(conn, t, o, "suggested", "catalogue_label", 1.0)
    conn.commit()
    return {"compared_pairs": compared, "skipped_pairs": skipped, "added": added}


def decide(conn: sqlite3.Connection, a: int, b: int, status: str, annotator: str) -> None:
    if status not in ("same", "different"):
        raise ValueError("status must be 'same' or 'different'")
    if a == b:
        raise ValueError("A photo cannot be linked to itself")
    a, b = _key(a, b)
    ts = now_iso()
    conn.execute(
        "INSERT INTO grave_links(photo_a, photo_b, status, method, decided_by, created_at, decided_at)"
        " VALUES (?,?,?,?,?,?,?) ON CONFLICT(photo_a, photo_b) DO UPDATE SET status=excluded.status,"
        " decided_by=excluded.decided_by, decided_at=excluded.decided_at",
        (a, b, status, "manual", annotator, ts, ts),
    )
    conn.commit()


def links_for(conn: sqlite3.Connection, photo_ids: list[int]) -> list[dict]:
    if not photo_ids:
        return []
    marks = ",".join("?" * len(photo_ids))
    rows = conn.execute(
        f"SELECT * FROM grave_links WHERE photo_a IN ({marks}) OR photo_b IN ({marks})"
        " ORDER BY status, score DESC",
        [*photo_ids, *photo_ids],
    ).fetchall()
    return [dict(r) for r in rows]


def groups(conn: sqlite3.Connection, conservative: bool = True) -> dict[int, int]:
    """photo id -> group id (smallest photo id of its grave group). Photos without links are
    absent. ``conservative`` treats undecided suggestions as the same grave."""
    statuses = ("same", "suggested") if conservative else ("same",)
    parent: dict[int, int] = {}

    def find(x: int) -> int:
        parent.setdefault(x, x)
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    marks = ",".join("?" * len(statuses))
    for r in conn.execute(f"SELECT photo_a, photo_b FROM grave_links WHERE status IN ({marks})", statuses):
        ra, rb = find(r["photo_a"]), find(r["photo_b"])
        if ra != rb:
            parent[max(ra, rb)] = min(ra, rb)
    return {x: find(x) for x in list(parent)}


def group_members(conn: sqlite3.Connection, photo_ids: list[int], conservative: bool = True) -> dict[int, list[int]]:
    """photo id -> all photo ids of its grave group (including itself)."""
    g = groups(conn, conservative)
    members: dict[int, list[int]] = {}
    for pid, root in g.items():
        members.setdefault(root, []).append(pid)
    return {p: sorted(members.get(g.get(p, -1), [p])) for p in photo_ids}


def test_photo_ids(conn: sqlite3.Connection) -> set[int]:
    """Every photo of every grave held out by a frozen benchmark (conservative grouping)."""
    items = [
        r["photo_id"]
        for r in conn.execute(
            "SELECT i.photo_id FROM benchmark_items i JOIN benchmarks b ON b.id = i.benchmark_id"
            " WHERE b.status = 'frozen'"
        )
    ]
    out: set[int] = set()
    for members in group_members(conn, items).values():
        out.update(members)
    return out
