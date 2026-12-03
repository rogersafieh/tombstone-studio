"""Legacy ground truth: an externally supplied, *unverified* metadata file.

What it is
----------
A fourth kind of data, next to verified ground truth (``annotations``), AI output
(``predictions``) and independent benchmark transcriptions (``benchmark_references``). Its
records are stored verbatim (``legacy_records`` / ``legacy_fields``, immutable) and are only a
*hint* for the human annotator.

Guarantees
----------
* Nothing is ever copied into ``annotations`` without an explicit human decision on that one
  value (accept / edit). Such a decision goes through the normal save path (version check,
  revision history), can at most move the annotation to ``in_progress`` and is refused on a
  verified annotation. Nothing is ever marked verified here.
* Rejections are recorded too (append-only ``legacy_reviews``) and change nothing else.
* Benchmark safeguard: legacy values of any photo in a benchmark (draft or frozen), of its
  same-grave group and of its catalogue-number siblings are neither served nor reviewable. Such
  photos are ``split = test``. See :func:`protected_photos`.
* The legacy tables are read by this module and the legacy router only. Prediction providers,
  the inference jobs, the benchmark ZIP and the exports never touch them (a test enforces it).
"""
from __future__ import annotations

import hashlib
import json
import re
import sqlite3
import unicodedata
from collections import defaultdict
from pathlib import Path

from pydantic import ValidationError

from ..db import backup_named
from ..schemas import AdditionalDate, AnnotationFields, Status
from .annotations import NotFound, _check_version, get_annotation, save_annotation
from .importer import now_iso
from .legacy_checks import check_record
from .reviews import ReviewRejected, VerifiedLocked

SOURCE_KIND = "legacy_ground_truth"


class LegacyProtected(RuntimeError):
    """The photo belongs to a benchmark: its legacy values are hidden and cannot be applied."""


class WouldOverwrite(RuntimeError):
    """Applying would replace a different value the annotator already entered."""

    def __init__(self, target: str, current: str):
        super().__init__(f"{target} already contains a different value.")
        self.target, self.current = target, current


# ---- file parsing ---------------------------------------------------------------------------------
def parse_text(text: str) -> list[dict]:
    """Records of ``image: <path>`` + ``groundtruth: k: v | k: v`` pairs, values kept verbatim."""
    lines = text.lstrip("﻿").replace("\r", "").split("\n")
    recs: list[dict] = []
    for i, line in enumerate(lines):
        if not line.startswith("image:"):
            continue
        j = i + 1
        while j < len(lines) and not lines[j].strip():
            j += 1
        raw, gt_line = None, None
        if j < len(lines) and lines[j].startswith("groundtruth:"):
            raw, gt_line = lines[j][len("groundtruth:"):].lstrip(" "), j + 1
        fields: list[tuple[str, str | None]] = []
        for part in (raw or "").split(" | "):
            if not part.strip():
                continue
            if ":" in part:
                k, v = part.split(":", 1)
                fields.append((k.strip(), v[1:] if v.startswith(" ") else v))
            else:
                fields.append((part.strip(), None))  # statement without value, e.g. "does not contain text"
        recs.append({"image_line": i + 1, "gt_line": gt_line, "image": line[len("image:"):].strip(),
                     "raw": raw, "fields": fields})
    return recs


def _nfc(s: str) -> str:
    return unicodedata.normalize("NFC", s)


def _norm(s: str) -> str:
    return re.sub(r"\s+", " ", _nfc(s).replace("\\", "/")).strip().casefold()


def _stem(name: str) -> str:
    return re.sub(r"\.[A-Za-z0-9]+$", "", name)


def catalogue_base(file_name: str) -> str | None:
    """'16242_2 - name.jpg' -> '16242' (the catalogue number without a _n suffix)."""
    m = re.match(r"^\s*(\d+)", file_name)
    return m.group(1) if m else None


def catalogue_label(file_name: str) -> str:
    stem = _stem(file_name)
    return stem.split(" - ", 1)[1] if " - " in stem else ""


# ---- import ---------------------------------------------------------------------------------------
def _source_index(conn: sqlite3.Connection):
    exact, stem = defaultdict(set), defaultdict(set)
    paths: dict[tuple[str, int], str] = {}
    for r in conn.execute("SELECT photo_id, path FROM photo_sources"):
        parts = r["path"].replace("\\", "/").split("/")
        if len(parts) < 2:
            continue
        folder, name = parts[-2], parts[-1]
        exact[_norm(f"{folder}/{name}")].add(r["photo_id"])
        stem[_norm(f"{folder}/{_stem(name)}").replace(" ", "")].add(r["photo_id"])
        paths[(_norm(f"{folder}/{name}"), r["photo_id"])] = r["path"]
    return exact, stem, paths


def import_file(conn: sqlite3.Connection, path: Path, db_path: Path | None, annotator: str) -> dict:
    """Import the legacy file. Idempotent per file content (SHA-256). Writes only ``legacy_*``.

    A consistent database backup is written first (when ``db_path`` is given)."""
    path = Path(path)
    if not path.is_file():
        raise FileNotFoundError(f"Legacy ground-truth file not found: {path}")
    data = path.read_bytes()
    sha = hashlib.sha256(data).hexdigest()
    existing = conn.execute("SELECT * FROM legacy_batches WHERE source_sha256=?", (sha,)).fetchone()
    if existing:
        return {**_batch_public(existing), "already_imported": True, "backup": None}
    records = parse_text(data.decode("utf-8"))
    if not records:
        raise ValueError("The file contains no 'image:' records.")
    backup = backup_named(conn, db_path, "pre_legacy_import") if db_path else None

    exact, stem, paths = _source_index(conn)
    matched = fields_total = 0
    tiers: dict[str, int] = defaultdict(int)
    ts = now_iso()
    try:
        cur = conn.execute(
            "INSERT INTO legacy_batches(source_name, source_path, source_sha256, source_bytes, imported_at,"
            " imported_by, records, matched, unmatched, fields) VALUES (?,?,?,?,?,?,0,0,0,0)",
            (path.name, str(path), sha, len(data), ts, annotator),
        )
        batch_id = int(cur.lastrowid)
        for r in records:
            parts = r["image"].replace("\\", "/").split("/")
            folder, name = (parts[-2] if len(parts) >= 2 else ""), parts[-1]
            key = _norm(f"{folder}/{name}")
            skey = _norm(f"{folder}/{_stem(name)}").replace(" ", "")
            tier, ids = "none", set()
            if len(exact.get(key, ())) == 1:
                tier, ids = "T1 exact folder + file name", exact[key]
            elif len(stem.get(skey, ())) == 1 and not exact.get(key):
                tier, ids = "T2 folder + name, extension differs", stem[skey]
            photo_id = next(iter(ids)) if ids else None
            tiers[tier] += 1
            matched += photo_id is not None
            rc = conn.execute(
                "INSERT INTO legacy_records(batch_id, photo_id, image_line, gt_line, gt_image_path, gt_folder,"
                " gt_file_name, catalogue_base, raw_text, match_tier, matched_source_path, created_at)"
                " VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                (batch_id, photo_id, r["image_line"], r["gt_line"], r["image"], folder, name,
                 catalogue_base(name), r["raw"], tier, paths.get((key, photo_id)) if photo_id else None, ts),
            )
            rid = int(rc.lastrowid)
            for order, (k, v) in enumerate(r["fields"], start=1):
                conn.execute(
                    "INSERT INTO legacy_fields(record_id, field_order, key, value) VALUES (?,?,?,?)",
                    (rid, order, k, v),
                )
            fields_total += len(r["fields"])
        conn.execute(
            "UPDATE legacy_batches SET records=?, matched=?, unmatched=?, fields=?, summary_json=? WHERE id=?",
            (len(records), matched, len(records) - matched, fields_total, json.dumps({"tiers": tiers}), batch_id),
        )
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    batch = conn.execute("SELECT * FROM legacy_batches WHERE id=?", (batch_id,)).fetchone()
    return {**_batch_public(batch), "already_imported": False,
            "backup": str(backup) if backup else None}


def _batch_public(b: sqlite3.Row) -> dict:
    return {"batch_id": b["id"], "source_name": b["source_name"], "source_sha256": b["source_sha256"],
            "imported_at": b["imported_at"], "records": b["records"], "matched": b["matched"],
            "unmatched": b["unmatched"], "fields": b["fields"]}


def active_batch(conn: sqlite3.Connection) -> sqlite3.Row | None:
    return conn.execute("SELECT * FROM legacy_batches ORDER BY id DESC LIMIT 1").fetchone()


# ---- benchmark protection ---------------------------------------------------------------------------
def protected_photos(conn: sqlite3.Connection) -> dict[int, str]:
    """photo id -> why its legacy data is withheld (and its split is ``test``).

    Covers every photo of every benchmark (draft *and* frozen), the same-grave group of each
    (undecided suggestions count as the same grave) and every photo whose legacy record shares
    folder + catalogue number with a record of such a photo (``_2`` siblings of the same stone).
    """
    from ..benchmark.graves import group_members  # local import: avoids an import cycle

    items = conn.execute(
        "SELECT i.photo_id, b.name FROM benchmark_items i JOIN benchmarks b ON b.id = i.benchmark_id"
    ).fetchall()
    out: dict[int, str] = {}
    for r in items:
        out.setdefault(r["photo_id"], f"benchmark photo ({r['name']})")
    ids = sorted(out)
    for pid, members in group_members(conn, ids).items():
        for m in members:
            out.setdefault(m, f"same grave as benchmark photo {pid}")
    base_owner: dict[tuple[str, str], int] = {}
    rows = conn.execute(
        "SELECT photo_id, gt_folder, catalogue_base FROM legacy_records"
        " WHERE photo_id IS NOT NULL AND catalogue_base IS NOT NULL"
    ).fetchall()
    for r in rows:
        if r["photo_id"] in out:
            base_owner.setdefault((r["gt_folder"], r["catalogue_base"]), r["photo_id"])
    for r in rows:
        owner = base_owner.get((r["gt_folder"], r["catalogue_base"]))
        if owner is not None and r["photo_id"] not in out:
            out[r["photo_id"]] = f"catalogue sibling of benchmark photo {owner}"
    return out


def split_of(conn: sqlite3.Connection, photo_id: int) -> str:
    return "test" if photo_id in protected_photos(conn) else "train"


# ---- items offered to the annotator --------------------------------------------------------------------
LABELS = {
    "firstName": "First name", "lastName": "Last name", "fatherName": "Father's name",
    "motherName": "Mother's name", "maidenName": "Maiden name", "nickname": "Nickname", "age": "Age",
    "epitaph": "Epitaph", "secondaryGrave": "Secondary grave text", "location": "Plot / location",
    "locationBirth": "Place of birth", "placeOfDeath": "Place of death",
    "deathCircumstances": "Circumstances of death", "profession": "Profession",
    "personalMemories": "Personal memories", "paintingOrSculptures": "Painting / sculpture",
    "symbols": "Symbols", "immigrationYear": "Immigration year", "immigrationMonth": "Immigration month",
    "immigrationDay": "Immigration day", "deathTextDay": "Death day (in words)",
    "deathTextMonth": "Death month (in words)", "deathTextYear": "Death year (in words)",
    "does not contain text": "Legacy statement",
}
# What kind of statement a field is. A labelling aid, not a finding about the stone.
FIELD_CLASS = {
    "firstName": "name", "lastName": "name", "fatherName": "name", "motherName": "name",
    "maidenName": "name", "nickname": "name",
    "epitaph": "stone_text_candidate", "secondaryGrave": "stone_text_candidate",
    "location": "plot", "symbols": "visual", "paintingOrSculptures": "visual",
    "age": "date", "does not contain text": "statement",
}
for _k in ("birthDay", "birthMonth", "birthYear", "deathDay", "deathMonth", "deathYear"):
    FIELD_CLASS[_k] = "date"
for _p in ("jewishBirth", "jewishDeath"):
    for _s in ("Day", "Month", "Year"):
        FIELD_CLASS[_p + _s] = "date"
for _k in ("locationBirth", "placeOfDeath", "deathCircumstances", "profession", "personalMemories",
           "immigrationYear", "immigrationMonth", "immigrationDay", "deathTextDay", "deathTextMonth",
           "deathTextYear"):
    FIELD_CLASS[_k] = "biographical"


def field_class(key: str) -> str:
    return FIELD_CLASS.get(key, "other")


COMPOSED = {
    "name": ("Name", ["firstName", "lastName"], "full_name", ["full_name", "notes"]),
    "birth": ("Birth date", ["birthDay", "birthMonth", "birthYear"], "birth_date",
              ["birth_date", "additional_dates", "notes"]),
    "death": ("Death date", ["deathDay", "deathMonth", "deathYear"], "death_date",
              ["death_date", "additional_dates", "notes"]),
    "hebrew_birth": ("Birth date (Hebrew calendar)", ["jewishBirthDay", "jewishBirthMonth", "jewishBirthYear"],
                     "birth_date", ["birth_date", "additional_dates", "notes"]),
    "hebrew_death": ("Death date (Hebrew calendar)", ["jewishDeathDay", "jewishDeathMonth", "jewishDeathYear"],
                     "death_date", ["death_date", "additional_dates", "notes"]),
}
SINGLE_TARGETS = {"epitaph": ("inscription", ["inscription", "notes"]),
                  "location": ("grave_id", ["grave_id", "notes"])}
TEXT_TARGETS = {"full_name", "inscription", "grave_id"}
DATE_TARGETS = {"birth_date", "death_date"}


def _collapse(s: str) -> str:
    return re.sub(r"\s+", " ", s).strip()


def _records_of(conn: sqlite3.Connection, photo_id: int, batch_id: int) -> list[dict]:
    recs = []
    for r in conn.execute(
        "SELECT * FROM legacy_records WHERE photo_id=? AND batch_id=? ORDER BY image_line", (photo_id, batch_id)
    ):
        fields = [
            {"id": f["id"], "order": f["field_order"], "key": f["key"], "value": f["value"],
             "cls": field_class(f["key"])}
            for f in conn.execute(
                "SELECT * FROM legacy_fields WHERE record_id=? ORDER BY field_order", (r["id"],)
            )
        ]
        recs.append({"id": r["id"], "image_line": r["image_line"], "gt_line": r["gt_line"],
                     "gt_image_path": r["gt_image_path"], "match_tier": r["match_tier"],
                     "raw_text": r["raw_text"], "gt_file_name": r["gt_file_name"], "fields": fields})
    return recs


def _items_for_record(rec: dict) -> list[dict]:
    by_key = {f["key"]: f for f in rec["fields"] if f["value"] is not None}
    flags = [f.as_dict() for f in check_record(
        [(f["key"], f["value"]) for f in rec["fields"]], catalogue_label(rec["gt_file_name"]))]
    items: list[dict] = []
    used: set[str] = set()

    def flags_for(keys: list[str]) -> list[dict]:
        return [f for f in flags if set(f["keys"]) & set(keys)]

    def make(slug: str, label: str, value: str, keys: list[str], field_ids: list[int], default: str,
             targets: list[str], calendar: str = "unknown", cls: str = "other") -> None:
        fl = flags_for(keys)
        requires_edit = (
            (default == "inscription" and any(f["code"] == "epitaph_mixed_scripts" for f in fl))
            or (default == "full_name" and any(f["code"] == "multi_script_name" for f in fl))
        )
        items.append({"key": f"{rec['id']}:{slug}", "record_id": rec["id"], "label": label, "value": value,
                      "calendar": calendar, "targets": targets, "default_target": default,
                      "field_ids": field_ids, "source_keys": keys, "cls": cls, "flags": fl,
                      "requires_edit": requires_edit, "other_values": [], "decision": None})

    for slug, (label, keys, default, targets) in COMPOSED.items():
        present = [k for k in keys if k in by_key and by_key[k]["value"].strip()]
        if not present:
            continue
        used.update(present)
        ids = [by_key[k]["id"] for k in present]
        gregorian = slug in ("birth", "death")
        parts = [_collapse(by_key[k]["value"]) for k in present]
        # Gregorian-style dates read D/M/Y (only the parts the file has); names and Hebrew dates use spaces.
        value = ("/" if gregorian else " ").join(parts)
        cal = "hebrew" if slug.startswith("hebrew") else "unknown"
        d = default
        if slug.startswith("hebrew"):
            greg = "death" if slug.endswith("death") else "birth"
            has_greg = any(f"{greg}{p}" in by_key for p in ("Day", "Month", "Year"))
            d = "additional_dates" if has_greg else default
        make(slug, label, value, keys, ids, d, targets, cal, "name" if slug == "name" else "date")
    for key, (default, targets) in SINGLE_TARGETS.items():
        if key in by_key and by_key[key]["value"].strip():
            used.add(key)
            make(key, LABELS[key], by_key[key]["value"], [key], [by_key[key]["id"]], default, targets,
                 cls=field_class(key))
    for f in rec["fields"]:
        if f["key"] in used or (f["key"] in SINGLE_TARGETS):
            continue
        if f["key"] in {k for _, ks, _, _ in COMPOSED.values() for k in ks}:
            continue
        shown = f["value"] if f["value"] is not None else f["key"]
        if f["value"] is not None and not f["value"].strip():
            continue
        make(f"f{f['id']}", LABELS.get(f["key"], f["key"]), shown, [f["key"]], [f["id"]], "notes", ["notes"],
             cls=field_class(f["key"]))
    return items


def _decisions(conn: sqlite3.Connection, photo_id: int) -> dict[str, dict]:
    out: dict[str, dict] = {}
    for r in conn.execute("SELECT * FROM legacy_reviews WHERE photo_id=? ORDER BY id", (photo_id,)):
        if r["decision"] == "reset":
            out.pop(r["item_key"], None)
        else:
            out[r["item_key"]] = {
                "decision": r["decision"], "target": r["target"], "created_at": r["created_at"],
                "applied": json.loads(r["applied_json"]) if r["applied_json"] else None,
                "annotation_version": r["annotation_version"],
            }
    return out


def _norm_value(v: str | None) -> str:
    return _collapse(_nfc(v or ""))


def photo_legacy(conn: sqlite3.Connection, photo_id: int) -> dict:
    """Everything the annotation panel shows for one photo (values withheld for protected photos)."""
    if conn.execute("SELECT 1 FROM photos WHERE id=?", (photo_id,)).fetchone() is None:
        raise NotFound(f"Photo {photo_id} not found")
    batch = active_batch(conn)
    base = {"photo_id": photo_id, "source": SOURCE_KIND, "has_legacy": False, "protected": False,
            "split": "train", "batch": None, "records": [], "items": [], "conflicts": [], "siblings": [],
            "record_count": 0}
    if batch is None:
        return base
    n = conn.execute(
        "SELECT COUNT(*) FROM legacy_records WHERE photo_id=? AND batch_id=?", (photo_id, batch["id"])
    ).fetchone()[0]
    protected = protected_photos(conn)
    if photo_id in protected:
        return {**base, "has_legacy": n > 0, "protected": True, "split": "test", "record_count": n,
                "protected_reason": protected[photo_id]}
    if n == 0:
        return base
    records = _records_of(conn, photo_id, batch["id"])
    items: list[dict] = []
    for rec in records:
        rec["flags"] = [f.as_dict() for f in check_record(
            [(f["key"], f["value"]) for f in rec["fields"]], catalogue_label(rec["gt_file_name"]))]
        items.extend(_items_for_record(rec))

    # multiple records for one photo: list differing fields, mark the items concerned
    conflicts = []
    if len(records) > 1:
        keys = []
        for rec in records:
            for f in rec["fields"]:
                if f["key"] not in keys:
                    keys.append(f["key"])
        for k in keys:
            vals = []
            for rec in records:
                v = next((f["value"] for f in rec["fields"] if f["key"] == k), None)
                vals.append({"record_id": rec["id"], "value": v})
            if len({_norm_value(x["value"]) if x["value"] is not None else None for x in vals}) > 1:
                conflicts.append({"key": k, "values": vals})
        for it in items:
            for c in conflicts:
                if c["key"] in it["source_keys"]:
                    it["other_values"] = [x for x in c["values"] if x["record_id"] != it["record_id"]]
                    it["flags"].append({
                        "code": "records_differ", "severity": "warning", "keys": [c["key"]],
                        "message": f"Another legacy record for this photo has a different {c['key']}."})
                    break

    decisions = _decisions(conn, photo_id)
    for it in items:
        it["decision"] = decisions.get(it["key"])

    siblings = []
    bases = {(r["gt_folder"], r["catalogue_base"]) for r in conn.execute(
        "SELECT gt_folder, catalogue_base FROM legacy_records WHERE photo_id=? AND batch_id=?",
        (photo_id, batch["id"]))}
    for s in conn.execute(
        "SELECT * FROM legacy_records WHERE photo_id IS NULL AND batch_id=? ORDER BY image_line", (batch["id"],)
    ):
        if (s["gt_folder"], s["catalogue_base"]) in bases:
            sf = [(f["key"], f["value"]) for f in conn.execute(
                "SELECT key, value FROM legacy_fields WHERE record_id=? ORDER BY field_order", (s["id"],))]
            same = any(sf == [(f["key"], f["value"]) for f in rec["fields"]] for rec in records)
            siblings.append({"id": s["id"], "gt_image_path": s["gt_image_path"], "identical_to_a_record": same})
    return {**base, "has_legacy": True, "record_count": len(records), "batch": _batch_public(batch),
            "records": records, "items": items, "conflicts": conflicts, "siblings": siblings}


# ---- human review ----------------------------------------------------------------------------------------
def _append_note(current: str, line: str) -> str:
    if line in current:
        return current
    return f"{current}\n{line}" if current else line


def review_item(
    conn: sqlite3.Connection,
    photo_id: int,
    item_key: str,
    decision: str,
    target: str | None,
    value: dict | None,
    expected_version: int | None,
    replace: bool,
    annotator: str,
) -> dict:
    """Record one human decision on one legacy value.

    ``accepted`` applies the value from the stored record (never one sent by the client),
    ``edited`` applies ``value`` as typed by the human, ``rejected`` / ``reset`` change nothing else.
    """
    if decision not in ("accepted", "edited", "rejected", "reset"):
        raise ReviewRejected(f"Unknown decision '{decision}'.")
    if photo_id in protected_photos(conn):
        raise LegacyProtected(
            "This photo belongs to a benchmark. Its legacy values are hidden and cannot be applied.")
    panel = photo_legacy(conn, photo_id)
    item = next((i for i in panel["items"] if i["key"] == item_key), None)
    if item is None:
        raise NotFound(f"Legacy item '{item_key}' not found for photo {photo_id}.")
    annotation = get_annotation(conn, photo_id)
    applied: object = None
    chosen = target if decision in ("accepted", "edited") else None

    if decision in ("accepted", "edited"):
        chosen = target or item["default_target"]
        if chosen not in item["targets"]:
            raise ReviewRejected(f"'{item['label']}' cannot be applied to '{chosen}'.")
        if annotation.status == Status.VERIFIED:
            raise VerifiedLocked(
                "This annotation is verified. Legacy values never overwrite verified ground truth: "
                "reopen it first if you want to change it.")
        _check_version(annotation, expected_version)
        if decision == "accepted" and item["requires_edit"] and chosen in ("inscription", "full_name"):
            raise ReviewRejected(
                "This value mixes scripts (stone text with translations or several spellings). "
                "Edit it down to what is carved before applying it.")
        content = annotation.model_dump(mode="json", include=set(AnnotationFields.model_fields))
        value = value or {}
        text = item["value"] if decision == "accepted" else str(value.get("value", ""))
        if decision == "edited" and not text.strip() and chosen != "additional_dates":
            raise ReviewRejected("An edited value cannot be empty.")
        if chosen in TEXT_TARGETS | DATE_TARGETS:
            cur = content[chosen]
            if cur["value"] and _norm_value(cur["value"]) != _norm_value(text) and not replace:
                raise WouldOverwrite(chosen, cur["value"])
            entry = {"value": text, "state": value.get("state") or "legible"}
            if chosen in DATE_TARGETS:
                entry["calendar"] = value.get("calendar") or item["calendar"]
            content[chosen] = entry
            applied = entry
        elif chosen == "additional_dates":
            role = "birth" if item["key"].endswith(("birth", "hebrew_birth")) else "death"
            entry = {"role": value.get("role") or role, "calendar": value.get("calendar") or item["calendar"],
                     "value": text, "state": value.get("state") or "legible"}
            try:
                AdditionalDate.model_validate(entry)
            except ValidationError as exc:
                raise ReviewRejected(_first_error(exc)) from exc
            if entry not in content["additional_dates"]:
                content["additional_dates"] = [*content["additional_dates"], entry]
            applied = entry
        else:  # notes
            line = text if decision == "edited" else f"Legacy {item['label']}: {text}"
            content["notes"] = _append_note(content["notes"], line)
            applied = {"value": line}
        try:
            new_fields = AnnotationFields.model_validate(content)
        except ValidationError as exc:
            raise ReviewRejected(_first_error(exc)) from exc
        annotation = save_annotation(conn, photo_id, new_fields, expected_version, annotator, action="legacy_review")
    elif decision == "reset":
        if item["decision"] is None:
            return {"annotation": annotation.model_dump(mode="json"), "review": None}

    cur = conn.execute(
        "INSERT INTO legacy_reviews(photo_id, item_key, target, decision, field_ids, legacy_json, applied_json,"
        " annotation_version, annotator, created_at) VALUES (?,?,?,?,?,?,?,?,?,?)",
        (photo_id, item_key, chosen, decision, json.dumps(item["field_ids"]),
         json.dumps({"label": item["label"], "value": item["value"], "calendar": item["calendar"],
                     "source_keys": item["source_keys"]}, ensure_ascii=False),
         json.dumps(applied, ensure_ascii=False) if applied is not None else None,
         annotation.version, annotator, now_iso()),
    )
    conn.commit()
    return {"annotation": annotation.model_dump(mode="json"),
            "review": {"id": int(cur.lastrowid), "item_key": item_key, "decision": decision,
                       "target": chosen, "applied": applied, "annotation_version": annotation.version}}


def _first_error(exc: ValidationError) -> str:
    return str(exc.errors()[0].get("msg", "Invalid value")).replace("Value error, ", "")


# ---- aggregates ---------------------------------------------------------------------------------------------
def counts_per_photo(conn: sqlite3.Connection) -> dict[int, int]:
    b = active_batch(conn)
    if b is None:
        return {}
    return {r["photo_id"]: r["n"] for r in conn.execute(
        "SELECT photo_id, COUNT(*) n FROM legacy_records WHERE batch_id=? AND photo_id IS NOT NULL"
        " GROUP BY photo_id", (b["id"],))}


def assisted_fields(conn: sqlite3.Connection) -> dict[int, set[str]]:
    """Annotation fields whose value came from a legacy record (accepted or edited by a human)."""
    out: dict[int, set[str]] = defaultdict(set)
    for r in conn.execute("SELECT photo_id, target, item_key FROM legacy_reviews WHERE decision IN ('accepted','edited')"):
        out[r["photo_id"]].add(r["target"])
    # a later reset does not undo an applied value; the audit trail stays complete
    return out


def summary(conn: sqlite3.Connection) -> dict:
    """Coverage numbers for the dashboard."""
    total = conn.execute("SELECT COUNT(*) FROM photos").fetchone()[0]
    b = active_batch(conn)
    if b is None:
        return {"imported": False, "photos_total": total, "photos_with": 0, "photos_without": total,
                "coverage_percent": 0.0}
    per_photo = counts_per_photo(conn)
    protected = protected_photos(conn)
    contradictions = multi = flagged_photos = 0
    flagged_ids: set[int] = set()
    fields = defaultdict(list)
    for f in conn.execute(
        "SELECT r.id rid, r.photo_id, r.gt_file_name, f.key, f.value FROM legacy_records r"
        " JOIN legacy_fields f ON f.record_id = r.id WHERE r.batch_id=? AND r.photo_id IS NOT NULL"
        " ORDER BY r.id, f.field_order", (b["id"],)):
        fields[(f["rid"], f["photo_id"], f["gt_file_name"])].append((f["key"], f["value"]))
    for (rid, pid, fname), fl in fields.items():
        if pid in protected:  # benchmark photos contribute nothing beyond "has a record"
            continue
        if any(x.severity == "contradiction" for x in check_record(fl, catalogue_label(fname))):
            contradictions += 1
            flagged_ids.add(pid)
    multi = sum(1 for pid, n in per_photo.items() if n > 1 and pid not in protected)
    flagged_photos = len(flagged_ids)
    by_cem = [dict(r) for r in conn.execute(
        "SELECT COALESCE(c.name, '(no cemetery)') AS name, COUNT(p.id) AS total,"
        " SUM(CASE WHEN p.id IN (SELECT photo_id FROM legacy_records WHERE batch_id=? AND photo_id IS NOT NULL)"
        " THEN 1 ELSE 0 END) AS with_legacy FROM photos p LEFT JOIN cemeteries c ON c.id = p.cemetery_id"
        " GROUP BY c.id ORDER BY total DESC", (b["id"],))]
    decisions = {"accepted": 0, "edited": 0, "rejected": 0}
    latest: dict[tuple[int, str], str] = {}
    for r in conn.execute("SELECT photo_id, item_key, decision FROM legacy_reviews ORDER BY id"):
        latest[(r["photo_id"], r["item_key"])] = r["decision"]
    for d in latest.values():
        if d in decisions:
            decisions[d] += 1
    with_ = len(per_photo)
    return {
        "imported": True, "batch": _batch_public(b), "photos_total": total, "photos_with": with_,
        "photos_without": total - with_, "coverage_percent": round(100 * with_ / total, 1) if total else 0.0,
        "records": b["records"], "records_matched": b["matched"], "records_unmatched": b["unmatched"],
        "fields": b["fields"], "photos_with_multiple_records": multi,
        "records_with_contradictions": contradictions, "photos_with_contradictions": flagged_photos,
        "protected_photos": len(protected), "decisions": decisions, "by_cemetery": by_cem,
    }
