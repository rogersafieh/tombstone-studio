"""Hand a frozen benchmark to independent transcribers (ZIP) and import their verified work.

The ZIP is *blind*: images are named by code (BM-01.jpg ...), carry no metadata (they are
re-encoded from pixels, so no EXIF / GPS), and nothing in it reveals catalogue labels, cemetery
names, strata or model output. Originals are only included on request (they keep their EXIF,
which may contain GPS coordinates) and are copied byte-for-byte, never modified.

Imported transcriptions go to ``benchmark_references`` only. They never touch ``annotations``
(training ground truth) or ``predictions``.
"""
from __future__ import annotations

import csv
import hashlib
import io
import json
import sqlite3
import zipfile
from datetime import datetime
from pathlib import Path

from pydantic import ValidationError

from ..schemas import AnnotationFields
from ..services.annotations import _row_to_annotation, validate_complete
from ..services.imaging import ImageCache, ImageSize, sha256_file
from ..services.importer import now_iso
from .service import BenchmarkError, _bench

TEMPLATE_VERSION = "tombstone-benchmark-transcription-1"

README = """Tombstone Studio - independent transcription of benchmark {name}
=====================================================================

You received {n} photographs named by code only (BM-01 ...). Please transcribe each one
independently: do not use any other source, catalogue, or AI tool, and do not discuss the
photos with other transcribers.

Fill in transcriptions.json (preferred) or transcriptions.csv (UTF-8) and return it.

Rules (the same as for the project's ground truth)
--------------------------------------------------
1. Copy the text exactly as carved, in its original script. Do not translate, transliterate,
   correct spelling, or add vowel marks that are not carved. Keep Arabic-Indic or Western digits
   as carved.
2. One carved line = one line of text (use real line breaks).
3. Replace any part you cannot read with [؟] and set the state to "partially_legible".
4. States: "legible", "partially_legible", "unreadable" (carved but cannot be read: leave the
   text EMPTY), "not_present" (not on the stone: leave the text EMPTY). Never guess.
5. language: "arabic", "hebrew", "mixed" (more than one script) or "unknown".
6. full_name: the deceased's name as carved, without formulas such as المرحوم / פ"נ / ז"ל.
7. Dates: birth_date and death_date with their calendar ("hijri", "gregorian", "hebrew",
   "unknown"). Put any further date (e.g. the same date in a second calendar) in
   additional_dates as {{"role": "birth|death|other", "calendar": "...", "value": "...",
   "state": "legible|partially_legible|unreadable"}}.
8. inscription: the complete inscription, all lines, including verses and formulas.
9. grave_id: a grave / plot number carved or attached to the stone, if any.
10. Set "verified": true only for photos you have finished and checked. Only verified photos
    are imported.

Manifest SHA-256 of this benchmark: {digest}
"""


def _items(conn: sqlite3.Connection, bench_id: int) -> list[sqlite3.Row]:
    return conn.execute(
        "SELECT i.code, i.photo_id, i.sha256, p.original_path, p.format FROM benchmark_items i"
        " JOIN photos p ON p.id = i.photo_id WHERE i.benchmark_id=? ORDER BY i.code",
        (bench_id,),
    ).fetchall()


def _frozen(conn: sqlite3.Connection, bench_id: int) -> sqlite3.Row:
    bench = _bench(conn, bench_id)
    if bench["status"] != "frozen":
        raise BenchmarkError("Freeze the benchmark first; transcriptions must refer to a fixed set.", status=409)
    return bench


def empty_item(code: str) -> dict:
    return {
        "code": code,
        "verified": False,
        "language": "",
        "full_name": {"value": "", "state": ""},
        "birth_date": {"value": "", "state": "", "calendar": "unknown"},
        "death_date": {"value": "", "state": "", "calendar": "unknown"},
        "inscription": {"value": "", "state": ""},
        "grave_id": {"value": "", "state": ""},
        "additional_dates": [],
        "notes": "",
    }


CSV_COLUMNS = [
    "code", "verified", "language",
    "full_name", "full_name_state",
    "birth_date", "birth_date_state", "birth_date_calendar",
    "death_date", "death_date_state", "death_date_calendar",
    "inscription", "inscription_state",
    "grave_id", "grave_id_state",
    "additional_dates_json", "notes",
]


def export_zip(conn: sqlite3.Connection, bench_id: int, cache: ImageCache, dest_dir: Path,
               include_originals: bool = False) -> Path:
    bench = _frozen(conn, bench_id)
    items = _items(conn, bench_id)
    dest_dir.mkdir(parents=True, exist_ok=True)
    safe = "".join(ch if ch.isalnum() or ch in "-_" else "_" for ch in bench["name"])
    path = dest_dir / f"benchmark_{safe}_{datetime.now():%Y%m%d_%H%M%S}.zip"
    manifest_items = []
    with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_STORED) as zf:
        for it in items:
            original = Path(it["original_path"])
            if sha256_file(original) != it["sha256"]:
                raise BenchmarkError(f"{it['code']}: the original changed since freezing; export stopped.", status=409)
            jpg = cache.derived(original, it["sha256"], ImageSize.FULL)  # orientation applied, no EXIF
            data = jpg.read_bytes()
            zf.writestr(f"images/{it['code']}.jpg", data)
            entry = {"code": it["code"], "image": f"images/{it['code']}.jpg",
                     "image_sha256": hashlib.sha256(data).hexdigest(), "original_sha256": it["sha256"]}
            if include_originals:
                ext = original.suffix.lower()
                zf.write(original, f"originals/{it['code']}{ext}")
                entry["original"] = f"originals/{it['code']}{ext}"
            manifest_items.append(entry)
        template = {
            "template": TEMPLATE_VERSION,
            "benchmark": bench["name"],
            "manifest_sha256": bench["manifest_sha256"],
            "annotator": "",
            "items": [empty_item(it["code"]) for it in items],
        }
        zf.writestr("transcriptions.json", json.dumps(template, ensure_ascii=False, indent=2) + "\n")
        buf = io.StringIO()
        w = csv.writer(buf)
        w.writerow(CSV_COLUMNS)
        for it in items:
            w.writerow([it["code"], "false", "", "", "", "", "", "unknown", "", "", "unknown", "", "", "", "", "[]", ""])
        zf.writestr("transcriptions.csv", "﻿" + buf.getvalue())  # BOM so Excel reads UTF-8
        zf.writestr("manifest.json", json.dumps({
            "benchmark": bench["name"], "manifest_sha256": bench["manifest_sha256"],
            "photos": manifest_items,
        }, indent=2) + "\n")
        zf.writestr("README.txt", README.format(name=bench["name"], n=len(items), digest=bench["manifest_sha256"]))
    return path


# -- import -------------------------------------------------------------------------------------

def _truthy(v) -> bool:
    return v is True or str(v).strip().lower() in ("true", "1", "yes", "y", "x")


def _from_csv(text: str) -> dict:
    reader = csv.DictReader(io.StringIO(text.lstrip("﻿")))
    missing = set(CSV_COLUMNS) - set(reader.fieldnames or [])
    if missing:
        raise BenchmarkError(f"The CSV is missing columns: {', '.join(sorted(missing))}.")
    items = []
    for row in reader:
        try:
            extra = json.loads(row["additional_dates_json"] or "[]")
        except json.JSONDecodeError as exc:
            raise BenchmarkError(f"{row['code']}: additional_dates_json is not valid JSON ({exc.msg}).") from exc
        items.append({
            "code": row["code"].strip(),
            "verified": row["verified"],
            "language": row["language"].strip(),
            "full_name": {"value": row["full_name"], "state": row["full_name_state"].strip()},
            "birth_date": {"value": row["birth_date"], "state": row["birth_date_state"].strip(),
                           "calendar": row["birth_date_calendar"].strip() or "unknown"},
            "death_date": {"value": row["death_date"], "state": row["death_date_state"].strip(),
                           "calendar": row["death_date_calendar"].strip() or "unknown"},
            "inscription": {"value": row["inscription"], "state": row["inscription_state"].strip()},
            "grave_id": {"value": row["grave_id"], "state": row["grave_id_state"].strip()},
            "additional_dates": extra,
            "notes": row["notes"],
        })
    return {"items": items}


def _clean_item(raw: dict) -> dict:
    """Template blanks ('' state / language) mean 'not filled in' -> unset."""
    out = {k: raw.get(k) for k in ("language", "full_name", "birth_date", "death_date", "inscription",
                                   "grave_id", "additional_dates", "notes") if raw.get(k) is not None}
    if not out.get("language"):
        out["language"] = "unset"
    for f in ("full_name", "birth_date", "death_date", "inscription", "grave_id"):
        v = dict(out.get(f) or {})
        if not v.get("state"):
            v["state"] = "unset"
        v["value"] = v.get("value") or ""
        out[f] = v
    return out


def import_references(conn: sqlite3.Connection, bench_id: int, content: bytes, file_name: str,
                      annotator: str | None = None) -> dict:
    """All-or-nothing: if any verified item is invalid, nothing is imported."""
    bench = _frozen(conn, bench_id)
    text = content.decode("utf-8-sig")
    if file_name.lower().endswith(".csv"):
        doc = _from_csv(text)
    else:
        try:
            doc = json.loads(text)
        except json.JSONDecodeError as exc:
            raise BenchmarkError(f"The file is not valid JSON ({exc.msg}, line {exc.lineno}).") from exc
        if doc.get("manifest_sha256") and doc["manifest_sha256"] != bench["manifest_sha256"]:
            raise BenchmarkError("This file belongs to a different benchmark (manifest SHA-256 differs).", status=409)
    annotator = (annotator or doc.get("annotator") or "").strip()
    if not annotator:
        raise BenchmarkError("Enter the transcriber's name (annotator).")
    if annotator.lower().startswith("app:"):
        raise BenchmarkError("Annotator names starting with 'app:' are reserved.")
    codes = {r["code"]: r["photo_id"] for r in _items(conn, bench_id)}
    problems: list[str] = []
    valid: list[tuple[int, dict]] = []
    skipped: list[str] = []
    seen: set[str] = set()
    for raw in doc.get("items") or []:
        code = str(raw.get("code", "")).strip()
        if code not in codes:
            problems.append(f"{code or '(no code)'}: not a photo of this benchmark.")
            continue
        if code in seen:
            problems.append(f"{code}: appears twice in the file.")
            continue
        seen.add(code)
        if not _truthy(raw.get("verified")):
            skipped.append(code)
            continue
        try:
            fields = AnnotationFields(**_clean_item(raw))
        except ValidationError as exc:
            msgs = "; ".join(e["msg"].replace("Value error, ", "") for e in exc.errors())
            problems.append(f"{code}: {msgs}")
            continue
        incomplete = validate_complete(fields)
        if incomplete:
            problems.append(f"{code}: " + "; ".join(p.message for p in incomplete))
            continue
        valid.append((codes[code], fields.model_dump(mode="json")))
    if problems:
        raise BenchmarkError("Nothing was imported. Fix these problems and import the file again.", problems)
    if not valid:
        raise BenchmarkError("The file contains no photo marked as verified.")
    ts = now_iso()
    summary = {"imported": len(valid), "skipped_unverified": skipped}
    cur = conn.execute(
        "INSERT INTO benchmark_imports(benchmark_id, annotator, file_name, file_sha256, imported_at, summary_json)"
        " VALUES (?,?,?,?,?,?)",
        (bench_id, annotator, Path(file_name).name, hashlib.sha256(content).hexdigest(), ts, json.dumps(summary)),
    )
    import_id = cur.lastrowid
    replaced = 0
    for photo_id, fields in valid:
        replaced += conn.execute(
            "DELETE FROM benchmark_references WHERE benchmark_id=? AND photo_id=? AND annotator=?",
            (bench_id, photo_id, annotator),
        ).rowcount
        conn.execute(
            "INSERT INTO benchmark_references(benchmark_id, photo_id, annotator, source, fields_json, import_id,"
            " created_at) VALUES (?,?,?,?,?,?,?)",
            (bench_id, photo_id, annotator, "import", json.dumps(fields, ensure_ascii=False), import_id, ts),
        )
    conn.commit()
    return {**summary, "replaced": replaced, "annotator": annotator, "import_id": import_id}


def snapshot_app_annotations(conn: sqlite3.Connection, bench_id: int) -> dict:
    """Copy *verified* app annotations of benchmark photos as references (a snapshot: later edits
    in the app do not change the benchmark). Annotator is recorded as 'app:<name>'."""
    _frozen(conn, bench_id)
    rows = conn.execute(
        "SELECT a.* FROM annotations a JOIN benchmark_items i ON i.photo_id = a.photo_id"
        " WHERE i.benchmark_id=? AND a.status='verified'",
        (bench_id,),
    ).fetchall()
    ts = now_iso()
    n = 0
    for r in rows:
        ann = _row_to_annotation(r)
        fields = AnnotationFields(**ann.model_dump(include=set(AnnotationFields.model_fields))).model_dump(mode="json")
        who = f"app:{ann.annotator or 'annotator'}"
        conn.execute(
            "DELETE FROM benchmark_references WHERE benchmark_id=? AND photo_id=? AND annotator=?",
            (bench_id, r["photo_id"], who),
        )
        conn.execute(
            "INSERT INTO benchmark_references(benchmark_id, photo_id, annotator, source, fields_json, created_at)"
            " VALUES (?,?,?,?,?,?)",
            (bench_id, r["photo_id"], who, "app_annotation", json.dumps(fields, ensure_ascii=False), ts),
        )
        n += 1
    conn.commit()
    total = conn.execute("SELECT COUNT(*) FROM benchmark_items WHERE benchmark_id=?", (bench_id,)).fetchone()[0]
    return {"copied": n, "not_verified_in_app": total - n}


def delete_reference(conn: sqlite3.Connection, bench_id: int, ref_id: int) -> None:
    _frozen(conn, bench_id)
    if conn.execute("DELETE FROM benchmark_references WHERE id=? AND benchmark_id=?", (ref_id, bench_id)).rowcount == 0:
        raise BenchmarkError("Reference not found.", status=404)
    conn.commit()
