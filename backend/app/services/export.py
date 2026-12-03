"""Export verified ground truth as JSON or JSONL.

Only rows from the ``annotations`` table with status ``verified`` are exported.
AI predictions are never read here. Every record carries ``split``: ``test`` for every photo of a
grave held out by a frozen benchmark (see ``app.benchmark.graves``), otherwise ``train``. The API
exports only ``train`` records unless asked otherwise, so test graves never leak into training.
Fields marked unreadable / not present
are exported with ``value: null`` so downstream training code can never
mistake them for real text.
"""
from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

from ..db import DATE_FIELDS, TEXT_FIELDS
from ..schemas import EMPTY_STATES, FieldState, Language
from .annotations import _row_to_annotation

EXPORT_SCHEMA_VERSION = "1.5"


def _record(
    photo: sqlite3.Row,
    source_names: list[str],
    ai_fields: list[str],
    split: str = "train",
    legacy_fields: list[str] | None = None,
) -> dict:
    ann = _row_to_annotation(photo)
    gt: dict = {}
    for f in TEXT_FIELDS:
        fv = getattr(ann, f)
        if f == "grave_id" and fv.state == FieldState.UNSET:
            continue  # no longer collected: absent = "not recorded" (never exported as an invented "not_present")
        entry: dict = {
            "value": None if fv.state in EMPTY_STATES else fv.value,
            "state": fv.state.value,
        }
        if f in DATE_FIELDS:
            entry["calendar"] = fv.calendar.value
        gt[f] = entry
    gt["additional_dates"] = [
        {
            "role": d.role.value,
            "calendar": d.calendar.value,
            "value": d.value or None,
            "state": d.state,
        }
        for d in ann.additional_dates
    ]
    return {
        # Content-derived id: unique across cemeteries even when file names repeat.
        "id": photo["sha256"][:16],
        "schema_version": EXPORT_SCHEMA_VERSION,
        "source": "manual_ground_truth",
        "split": split,
        "cemetery": photo["cemetery_name"],
        "language": ann.language.value,
        "image": {
            "file_name": photo["file_name"],
            "relative_path": photo["relative_path"].replace("\\", "/"),
            "sha256": photo["sha256"],
            "width": photo["width"],
            "height": photo["height"],
            "format": photo["format"],
            "iphone_variant": photo["edit_kind"],
            # Other file names with byte-identical content (exact duplicates). Names only:
            # absolute paths would leak local user/folder names into the dataset.
            "duplicate_file_names": sorted(set(source_names) - {photo["file_name"]}),
        },
        "ground_truth": gt,
        "notes": ann.notes or None,
        "annotation": {
            "annotator": ann.annotator,
            # Reviewer who verified the record (1.5). Transcriber and verifier are different people for
            # photos that went through the assignment workflow.
            "verified_by": ann.verified_by,
            "version": ann.version,
            "verified_at": ann.verified_at,
            # Fields whose value was taken from (or corrected from) an AI suggestion and then
            # verified by a human. Lets training code measure or exclude AI-assisted labels.
            "ai_assisted_fields": ai_fields,
            # Fields whose value a human took (accepted / edited) from the unverified legacy ground-truth
            # file. Never filled automatically; listed so training code can measure or exclude them.
            "legacy_assisted_fields": legacy_fields or [],
        },
    }


def verified_records(
    conn: sqlite3.Connection,
    language: str | None = None,
    cemetery_id: int | None = None,
    split: str = "all",
) -> list[dict]:
    from ..benchmark.graves import test_photo_ids  # local import: avoids an import cycle
    from .legacy import assisted_fields, protected_photos

    # Test = every photo of a frozen benchmark's graves, plus every photo of a *draft* benchmark, its
    # grave groups and its catalogue-number siblings (a draft becomes a frozen set later).
    protected = set(protected_photos(conn))
    test_ids = test_photo_ids(conn) | protected
    benchmark_shas = {r[0] for r in conn.execute("SELECT sha256 FROM benchmark_items")}
    legacy_assisted = assisted_fields(conn)
    where, params = ["a.status = 'verified'"], []
    if language:
        where.append("a.language = ?")
        params.append(language)
    if cemetery_id is not None:
        where.append("p.cemetery_id = ?")
        params.append(cemetery_id)
    rows = conn.execute(
        "SELECT p.*, a.*, c.name AS cemetery_name FROM photos p"
        " JOIN annotations a ON a.photo_id = p.id LEFT JOIN cemeteries c ON c.id = p.cemetery_id"
        f" WHERE {' AND '.join(where)} ORDER BY c.name, p.sort_key, p.id",
        params,
    ).fetchall()
    names: dict[int, list[str]] = {}
    for r in conn.execute("SELECT photo_id, file_name FROM photo_sources"):
        names.setdefault(r["photo_id"], []).append(r["file_name"])
    assisted: dict[int, set[str]] = {}
    for r in conn.execute(
        "SELECT photo_id, field FROM prediction_reviews WHERE decision IN ('accepted','corrected')"
    ):
        assisted.setdefault(r["photo_id"], set()).add(r["field"])
    # Fields written by a bulk AI draft count as AI-assisted for good, even after a person corrected them.
    from .ai_bulk import drafted_fields  # local import: avoids an import cycle

    for pid, fields in drafted_fields(conn).items():
        assisted.setdefault(pid, set()).update(fields)
    records = [
        _record(r, names.get(r["id"], []), sorted(assisted.get(r["id"], ())),
                "test" if r["id"] in test_ids else "train", sorted(legacy_assisted.get(r["id"], ())))
        for r in rows
    ]
    # Leak guard (defence in depth): a photo of a benchmark must never be offered as training data.
    for row, rec in zip(rows, records):
        if rec["split"] == "train" and (row["id"] in protected or row["sha256"] in benchmark_shas):
            raise RuntimeError(f"Benchmark photo {row['id']} would be exported as training data")
    if split != "all":
        records = [rec for rec in records if rec["split"] == split]
    # Defensive: a verified record must never contain an unset field.
    for rec in records:
        for f, entry in rec["ground_truth"].items():
            if isinstance(entry, dict) and entry["state"] == FieldState.UNSET.value:
                raise RuntimeError(f"Verified record {rec['id']} has unset field {f}")
    return records


def render(records: list[dict], fmt: str) -> str:
    if fmt == "jsonl":
        return "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in records)
    doc = {
        "dataset": "Tombstone Studio - Arabic tombstone ground truth",
        "schema_version": EXPORT_SCHEMA_VERSION,
        "exported_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "record_count": len(records),
        "field_states": [s.value for s in FieldState if s != FieldState.UNSET],
        "languages": [lang.value for lang in Language if lang != Language.UNSET],
        "records": records,
    }
    return json.dumps(doc, ensure_ascii=False, indent=2) + "\n"


def write_export(export_dir: Path, content: str, fmt: str) -> Path:
    export_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    path = export_dir / f"ground_truth_{stamp}.{fmt}"
    path.write_text(content, encoding="utf-8", newline="\n")
    return path
