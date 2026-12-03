"""Read-only inventory of a photo collection (e.g. one folder per cemetery).

The scan only lists, stats and SHA-256-hashes files. It never decodes images,
never writes next to the originals, and makes no network / AI requests.
"""
from __future__ import annotations

import json
import os
import sqlite3
from collections import Counter, defaultdict
from dataclasses import dataclass
from pathlib import Path

from ..config import SUPPORTED_EXTENSIONS
from ..db import iphone_variant
from .imaging import sha256_file
from .importer import is_excluded, load_exclusions, now_iso

IPHONE_SIDECARS = {".aae": "iPhone edit instructions", ".mov": "Live Photo video clip"}


class InventoryError(ValueError):
    pass


def resolve_root(folder: str) -> Path:
    raw = os.path.expandvars(folder.strip().strip('"'))
    root = Path(raw).expanduser()
    if not root.exists():
        raise InventoryError(f"Folder does not exist: {root}")
    if not root.is_dir():
        raise InventoryError(f"Not a folder: {root}")
    return root.resolve()


def cemetery_from_folder(path: Path, root: Path) -> str:
    """Cemetery = name of the folder that directly contains the file.

    'root/Akko/x.jpg' and 'root/extra copies/Akko/x.jpg' both map to 'Akko'.
    Files directly in the root take the root folder's name.
    """
    parent = path.parent
    return (parent.name if parent != root else root.name).strip()


@dataclass
class _File:
    path: Path
    rel: str
    folder: str
    cemetery: str
    size: int
    ext: str
    is_photo: bool
    sha: str | None = None


def walk(root: Path) -> list[_File]:
    out: list[_File] = []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames.sort()
        for name in sorted(filenames):
            p = Path(dirpath) / name
            try:
                size = p.stat().st_size
            except OSError:
                continue
            ext = p.suffix.lower() or "(none)"
            rel_dir = Path(dirpath).relative_to(root).as_posix()
            out.append(
                _File(
                    path=p,
                    rel=p.relative_to(root).as_posix(),
                    folder="" if rel_dir == "." else rel_dir,
                    cemetery=cemetery_from_folder(p, root),
                    size=size,
                    ext=ext,
                    is_photo=ext in SUPPORTED_EXTENSIONS,
                )
            )
    return out


def scan(conn: sqlite3.Connection, folder: str) -> dict:
    root = resolve_root(folder)
    files = walk(root)
    exclusions = load_exclusions(conn)
    library = {r["sha256"]: r["id"] for r in conn.execute("SELECT id, sha256 FROM photos")}

    by_sha: dict[str, list[_File]] = defaultdict(list)
    errors: list[dict] = []
    for f in files:
        if f.is_photo:
            try:
                f.sha = sha256_file(f.path)
                by_sha[f.sha].append(f)
            except OSError as exc:
                errors.append({"file": f.rel, "error": str(exc)})

    first_copy = {sha: group[0].rel for sha, group in by_sha.items()}

    # iPhone original/edited pairs within the same folder.
    variants: dict[tuple[str, str], dict[str, _File]] = defaultdict(dict)
    for f in files:
        if f.is_photo:
            base, kind = iphone_variant(f.path.name)
            if base:
                variants[(f.folder, base)][kind] = f
    pairs = [
        {
            "cemetery": v["original"].cemetery,
            "folder": folder_,
            "base": base,
            "original": v["original"].rel,
            "edited": v["edited"].rel,
        }
        for (folder_, base), v in sorted(variants.items())
        if "original" in v and "edited" in v
    ]
    pairs_per_cem = Counter(p["cemetery"] for p in pairs)

    def summarise(group: list[_File]) -> dict:
        photos = [f for f in group if f.is_photo]
        others = [f for f in group if not f.is_photo]
        unique_here = {f.sha for f in photos if f.sha}
        redundant = sum(1 for f in photos if f.sha and first_copy[f.sha] != f.rel)
        return {
            "files": len(group),
            "photos": len(photos),
            "non_photo_files": len(others),
            "bytes": sum(f.size for f in group),
            "photo_bytes": sum(f.size for f in photos),
            "formats": dict(Counter(f.ext.lstrip(".").upper() for f in photos)),
            "non_photo_formats": dict(Counter(f.ext.lstrip(".").upper() for f in others)),
            "unique_photos": len(unique_here),
            "duplicate_copies": redundant,
            "already_in_library": sum(1 for s in unique_here if s in library),
            "new_photos": sum(
                1 for s in unique_here if s not in library and first_copy[s] in {f.rel for f in photos}
            ),
            "edited_variants": sum(
                1 for f in photos if iphone_variant(f.path.name)[1] == "edited"
            ),
        }

    cem_groups: dict[str, list[_File]] = defaultdict(list)
    folder_groups: dict[str, list[_File]] = defaultdict(list)
    for f in files:
        cem_groups[f.cemetery].append(f)
        folder_groups[f.folder].append(f)

    def excluded(group: list[_File]) -> bool:
        return all(is_excluded(f.path, exclusions) for f in group)

    cemeteries = []
    for name in sorted(cem_groups, key=str.casefold):
        g = cem_groups[name]
        cemeteries.append(
            {
                "name": name,
                "folders": sorted({f.folder for f in g}),
                **summarise(g),
                "iphone_pairs": pairs_per_cem.get(name, 0),
                "excluded": excluded(g),
            }
        )
    folders = [
        {
            "folder": k,
            "cemetery": v[0].cemetery,
            "path": str(v[0].path.parent),
            **summarise(v),
            "excluded": excluded(v),
        }
        for k, v in sorted(folder_groups.items())
        if any(f.is_photo for f in v)
    ]

    duplicate_groups = []
    for sha, group in by_sha.items():
        if len(group) > 1:
            stems = {f.path.stem.casefold() for f in group}
            duplicate_groups.append(
                {
                    "sha256": sha,
                    "files": [f.rel for f in group],
                    "different_names": len(stems) > 1,
                    "in_library": sha in library,
                }
            )
    duplicate_groups.sort(key=lambda d: d["files"][0])

    all_photos = [f for f in files if f.is_photo]
    non_photo = [f for f in files if not f.is_photo]
    report = {
        "root": str(root),
        "scanned_at": now_iso(),
        "totals": {
            "files": len(files),
            "photos": len(all_photos),
            "unique_photos": len(by_sha),
            "duplicate_copies": len(all_photos) - len(by_sha) - len(errors),
            "non_photo_files": len(non_photo),
            "bytes": sum(f.size for f in files),
            "formats": dict(Counter(f.ext.lstrip(".").upper() for f in all_photos)),
            "non_photo_formats": dict(Counter(f.ext.lstrip(".").upper() for f in non_photo)),
            "already_in_library": sum(1 for s in by_sha if s in library),
            "new_photos": sum(1 for s in by_sha if s not in library),
            "iphone_pairs": len(pairs),
            "cemeteries": len(cemeteries),
            "excluded_photos": sum(1 for f in all_photos if is_excluded(f.path, exclusions)),
            "importable_new_photos": len(
                {
                    f.sha
                    for f in all_photos
                    if f.sha and f.sha not in library and not is_excluded(f.path, exclusions)
                }
            ),
        },
        "notes": {
            ext.lstrip(".").upper(): desc
            for ext, desc in IPHONE_SIDECARS.items()
            if any(f.ext == ext for f in non_photo)
        },
        "cemeteries": cemeteries,
        "folders": folders,
        "duplicate_groups": duplicate_groups,
        "iphone_pairs": pairs,
        "errors": errors,
    }
    cur = conn.execute(
        "INSERT INTO inventory_scans(root, scanned_at, report) VALUES (?,?,?)",
        (str(root), report["scanned_at"], json.dumps(report, ensure_ascii=False)),
    )
    conn.commit()
    report["scan_id"] = cur.lastrowid
    return report


def latest(conn: sqlite3.Connection) -> dict | None:
    row = conn.execute(
        "SELECT id, report FROM inventory_scans ORDER BY id DESC LIMIT 1"
    ).fetchone()
    if not row:
        return None
    report = json.loads(row["report"])
    report["scan_id"] = row["id"]
    return report
