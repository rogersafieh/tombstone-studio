"""Multi-cemetery collection: inventory, import, cemeteries, languages, migration."""
from __future__ import annotations

import json
import socket
import sqlite3
from pathlib import Path

import pytest

from app.db import connect, init_db, iphone_variant

from .conftest import FULL_ANNOTATION, hash_tree
from .legacy_schema_v1 import SCHEMA_V1


def _import(client, folder, **kw):
    r = client.post("/api/import", json={"folder": str(folder), "recursive": True, **kw})
    assert r.status_code == 200, r.text
    return r.json()


# --- inventory ------------------------------------------------------------------
def test_inventory_counts_per_cemetery(client, collection_dir):
    r = client.post("/api/inventory/scan", json={"folder": str(collection_dir)})
    assert r.status_code == 200, r.text
    rep = r.json()
    t = rep["totals"]
    assert t["photos"] == 7 and t["unique_photos"] == 5 and t["duplicate_copies"] == 2
    assert t["non_photo_files"] == 2 and t["non_photo_formats"] == {"AAE": 1, "MOV": 1}
    assert t["iphone_pairs"] == 1 and t["cemeteries"] == 2 and t["new_photos"] == 5
    cem = {c["name"]: c for c in rep["cemeteries"]}
    # "extra copies/Cem B" folds into the same cemetery as "Cem B"
    assert cem["Cem B"]["folders"] == ["Cem B", "extra copies/Cem B"]
    assert cem["Cem B"]["photos"] == 4 and cem["Cem B"]["unique_photos"] == 2
    assert cem["Cem A"]["formats"] == {"HEIC": 3} and cem["Cem A"]["edited_variants"] == 1
    assert cem["Cem A"]["bytes"] > cem["Cem A"]["photo_bytes"]
    groups = rep["duplicate_groups"]
    assert len(groups) == 1 and len(groups[0]["files"]) == 3 and groups[0]["different_names"]
    assert "AAE" in rep["notes"] and "MOV" in rep["notes"]
    assert client.get("/api/inventory/latest").json()["scan_id"] == rep["scan_id"]


def test_inventory_is_read_only_and_offline(client, collection_dir, monkeypatch):
    before = hash_tree(collection_dir)

    def no_network(*a, **k):
        raise AssertionError("inventory scan attempted a network connection")

    monkeypatch.setattr(socket.socket, "connect", no_network)
    monkeypatch.setattr(socket, "create_connection", no_network)
    client.post("/api/inventory/scan", json={"folder": str(collection_dir)})
    assert hash_tree(collection_dir) == before
    assert client.get("/api/photos").json() == []  # scanning imports nothing


def test_inventory_bad_folder(client):
    assert client.post("/api/inventory/scan", json={"folder": "C:/nope/never"}).status_code == 400


def test_inventory_reports_already_imported(client, collection_dir):
    _import(client, collection_dir, only_folders=["Cem A"])
    t = client.post("/api/inventory/scan", json={"folder": str(collection_dir)}).json()["totals"]
    assert t["already_in_library"] == 3 and t["new_photos"] == 2


# --- import -----------------------------------------------------------------------
def test_collection_import_assigns_cemeteries_and_dedupes(client, collection_dir):
    before = hash_tree(collection_dir)
    res = _import(client, collection_dir)
    assert res["added"] == 5 and res["duplicates"] == 2 and res["unsupported"] == 2
    assert res["sources_recorded"] == 7
    photos = client.get("/api/photos").json()
    assert {p["cemetery"] for p in photos} == {"Cem A", "Cem B"}
    cems = {c["name"]: c for c in client.get("/api/cemeteries").json()}
    assert cems["Cem A"]["photos"] == 3 and cems["Cem B"]["photos"] == 2
    # Same image found under three names: one photo, three recorded sources
    heb = next(p for p in photos if p["file_name"].startswith("100"))
    detail = client.get(f"/api/photos/{heb['id']}").json()
    assert len(detail["sources"]) == 3 and all(s["available"] for s in detail["sources"])
    assert hash_tree(collection_dir) == before


def test_reimport_never_duplicates(client, collection_dir):
    _import(client, collection_dir)
    again = _import(client, collection_dir)
    assert again["added"] == 0 and again["duplicates"] == 7 and again["sources_recorded"] == 0
    assert len(client.get("/api/photos").json()) == 5


def test_iphone_pairs_kept_and_linked(client, collection_dir):
    _import(client, collection_dir)
    photos = {p["file_name"]: p for p in client.get("/api/photos").json()}
    orig, edit = photos["IMG_0001.HEIC"], photos["IMG_E0001.HEIC"]  # neither discarded
    assert orig["edit_kind"] == "original" and edit["edit_kind"] == "edited"
    d = client.get(f"/api/photos/{orig['id']}").json()
    assert [c["file_name"] for c in d["counterparts"]] == ["IMG_E0001.HEIC"]
    assert client.get(f"/api/photos/{photos['IMG_0002.HEIC']['id']}").json()["counterparts"] == []
    visible = client.get("/api/photos", params={"hide_edited": True}).json()
    assert "IMG_E0001.HEIC" not in {p["file_name"] for p in visible} and len(visible) == 4


def test_only_selected_folders(client, collection_dir):
    res = _import(client, collection_dir, only_folders=["Cem B"])
    assert res["added"] == 2
    assert {p["cemetery"] for p in client.get("/api/photos").json()} == {"Cem B"}


def test_link_existing_only_assigns_cemetery_to_prior_import(client, collection_dir):
    # Simulates the original 118: imported earlier from a flat folder without a cemetery.
    _import(client, collection_dir / "Cem A", recursive=False, cemetery_mode="none")
    assert {p["cemetery"] for p in client.get("/api/photos").json()} == {None}
    res = _import(client, collection_dir, link_existing_only=True)
    assert res["added"] == 0 and res["skipped_new"] == 2 and res["cemeteries_assigned"] == 3
    assert {p["cemetery"] for p in client.get("/api/photos").json()} == {"Cem A"}


def test_existing_annotation_survives_cemetery_linking(client, collection_dir):
    _import(client, collection_dir / "Cem A", recursive=False, cemetery_mode="none")
    pid = client.get("/api/photos").json()[0]["id"]
    client.put(f"/api/photos/{pid}/annotation", json=FULL_ANNOTATION)
    client.post(f"/api/photos/{pid}/annotation/verify", json={})
    _import(client, collection_dir)
    ann = client.get(f"/api/photos/{pid}/annotation").json()
    assert ann["status"] == "verified" and ann["full_name"]["value"] == FULL_ANNOTATION["full_name"]["value"]


def test_fixed_cemetery_mode_requires_name(client, collection_dir):
    r = client.post("/api/import", json={"folder": str(collection_dir), "cemetery_mode": "fixed"})
    assert r.status_code == 422
    res = _import(client, collection_dir / "Cem B", recursive=False, cemetery_mode="fixed",
                  cemetery_name="Shfaram")
    assert res["added"] == 2
    assert {p["cemetery"] for p in client.get("/api/photos").json()} == {"Shfaram"}


# --- cemeteries & filters ---------------------------------------------------------
def test_cemetery_rename_and_merge(client, collection_dir):
    _import(client, collection_dir)
    cems = {c["name"]: c["id"] for c in client.get("/api/cemeteries").json()}
    r = client.patch(f"/api/cemeteries/{cems['Cem A']}", json={"name": "Nazareth (English Hospital)"})
    assert r.json() == {"id": cems["Cem A"], "name": "Nazareth (English Hospital)", "merged": False}
    r = client.patch(f"/api/cemeteries/{cems['Cem B']}", json={"name": "nazareth (english hospital)"})
    assert r.json()["merged"] is True
    names = [c["name"] for c in client.get("/api/cemeteries").json()]
    assert names == ["Nazareth (English Hospital)"]
    assert len(client.get("/api/photos", params={"cemetery": cems["Cem A"]}).json()) == 5


def test_set_photo_cemetery_and_unassigned_filter(client, collection_dir):
    _import(client, collection_dir)
    pid = client.get("/api/photos").json()[0]["id"]
    client.put(f"/api/photos/{pid}/cemetery", json={"name": None})
    assert [p["id"] for p in client.get("/api/photos", params={"cemetery": 0}).json()] == [pid]
    client.put(f"/api/photos/{pid}/cemetery", json={"name": "Yarka"})
    assert client.get(f"/api/photos/{pid}").json()["cemetery"] == "Yarka"


def test_language_filter_and_neighbors(client, collection_dir):
    _import(client, collection_dir)
    photos = client.get("/api/photos").json()
    heb = [p["id"] for p in photos[:2]]
    for pid in heb:
        client.put(f"/api/photos/{pid}/annotation", json={"language": "hebrew"})
    got = client.get("/api/photos", params={"language": "hebrew"}).json()
    assert [p["id"] for p in got] == heb
    assert len(client.get("/api/photos", params={"language": "unset"}).json()) == 3
    nb = client.get(f"/api/photos/{heb[0]}", params={"language": "hebrew"}).json()["neighbors"]
    assert nb["total"] == 2 and nb["next_id"] == heb[1]


# --- languages ----------------------------------------------------------------------
def test_hebrew_annotation_with_hebrew_calendar(client, imported):
    pid = imported[0]["id"]
    body = {
        "language": "hebrew",
        "full_name": {"value": "שרה בת אברהם", "state": "legible"},
        "birth_date": {"value": "", "state": "not_present", "calendar": "unknown"},
        "death_date": {"value": 'ט"ו בשבט תשפ"ג', "state": "legible", "calendar": "hebrew"},
        "inscription": {"value": "פ״נ\nשרה בת אברהם\nתנצב״ה", "state": "legible"},
        "grave_id": {"value": "", "state": "not_present"},
    }
    r = client.put(f"/api/photos/{pid}/annotation", json=body)
    assert r.status_code == 200, r.text
    assert r.json()["death_date"]["calendar"] == "hebrew"
    assert client.post(f"/api/photos/{pid}/annotation/verify", json={}).status_code == 200
    rec = json.loads(client.get("/api/export?format=jsonl").content.decode("utf-8"))
    assert rec["language"] == "hebrew" and rec["ground_truth"]["inscription"]["value"].startswith("פ״נ")


def test_verify_requires_language(client, imported):
    pid = imported[0]["id"]
    client.put(f"/api/photos/{pid}/annotation", json={**FULL_ANNOTATION, "language": "unset"})
    r = client.post(f"/api/photos/{pid}/annotation/verify", json={})
    assert r.status_code == 422
    assert [p["field"] for p in r.json()["detail"]["problems"]] == ["language"]


def test_invalid_language_rejected(client, imported):
    r = client.put(f"/api/photos/{imported[0]['id']}/annotation", json={"language": "latin"})
    assert r.status_code == 422


def test_export_filters_and_metadata(client, collection_dir):
    _import(client, collection_dir)
    photos = client.get("/api/photos").json()
    for p, lang in zip(photos[:2], ["arabic", "hebrew"]):
        client.put(f"/api/photos/{p['id']}/annotation", json={**FULL_ANNOTATION, "language": lang})
        client.post(f"/api/photos/{p['id']}/annotation/verify", json={})
    lines = client.get("/api/export?format=jsonl&language=arabic").content.decode().strip().split("\n")
    rec = json.loads(lines[0])
    assert len(lines) == 1 and rec["language"] == "arabic" and rec["cemetery"] == "Cem A"
    assert len(rec["id"]) == 16 and rec["schema_version"] == "1.5" and rec["split"] == "train"
    summary = client.get("/api/export/summary").json()
    assert summary["verified_by_language"] == {"arabic": 1, "hebrew": 1}
    # exported records never carry absolute local paths
    full = client.get("/api/export?format=json").text
    assert str(collection_dir) not in full and str(collection_dir).replace("\\", "\\\\") not in full


def test_dashboard_breakdowns(client, collection_dir):
    _import(client, collection_dir)
    d = client.get("/api/dashboard").json()
    assert d["languages"] == {"unset": 5}
    assert {c["name"]: c["total"] for c in d["by_cemetery"]} == {"Cem A": 3, "Cem B": 2}


# --- migration ----------------------------------------------------------------------
def test_iphone_variant():
    assert iphone_variant("IMG_E6365.HEIC") == ("IMG_6365", "edited")
    assert iphone_variant("img_6365.jpg") == ("IMG_6365", "original")
    assert iphone_variant("16404 - name.jpg") == (None, None)


def test_migration_v1_to_v2_preserves_annotations(tmp_path: Path):
    db = tmp_path / "data" / "tombstone_studio.db"
    db.parent.mkdir()
    con = sqlite3.connect(db)
    con.executescript(SCHEMA_V1)
    con.execute("INSERT INTO meta VALUES ('schema_version', '1')")
    con.execute(
        "INSERT INTO photos(id, sha256, file_name, original_path, source_folder, relative_path,"
        " file_size, format, sort_key, imported_at) VALUES"
        " (1, 'a'*64, 'IMG_6365.HEIC', 'C:/x/IMG_6365.HEIC', 'C:/x', 'IMG_6365.HEIC', 10, 'HEIF',"
        " 'k', 't')".replace("'a'*64", "'" + "a" * 64 + "'")
    )
    con.execute(
        "INSERT INTO annotations(photo_id, status, full_name, full_name_state, death_date,"
        " death_date_state, death_date_calendar, version, created_at, updated_at, verified_at)"
        " VALUES (1, 'verified', 'محمد', 'legible', '١٣٥٠', 'legible', 'hijri', 4, 't', 't', 'v')"
    )
    con.execute(
        "INSERT INTO annotation_revisions(photo_id, version, status, data, saved_at)"
        " VALUES (1, 4, 'verified', '{}', 't')"
    )
    con.commit()
    con.close()

    init_db(db)
    init_db(db)  # idempotent

    con = connect(db)
    a = con.execute("SELECT * FROM annotations WHERE photo_id=1").fetchone()
    assert (a["status"], a["full_name"], a["death_date_calendar"], a["version"]) == (
        "verified", "محمد", "hijri", 4,
    )
    assert a["language"] == "unset"
    p = con.execute("SELECT * FROM photos WHERE id=1").fetchone()
    assert (p["iphone_base"], p["edit_kind"], p["cemetery_id"]) == ("IMG_6365", "original", None)
    src = con.execute("SELECT path FROM photo_sources WHERE photo_id=1").fetchone()
    assert src["path"] == "C:/x/IMG_6365.HEIC"
    assert con.execute("SELECT COUNT(*) FROM annotation_revisions").fetchone()[0] == 1
    assert con.execute("SELECT value FROM meta WHERE key='schema_version'").fetchone()[0] == "7"
    # v4: benchmark tables and the same-grave links exist (empty) and frozen benchmarks are locked
    tables = {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert {"benchmarks", "benchmark_items", "benchmark_references", "benchmark_runs", "grave_links"} <= tables
    triggers = {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='trigger'")}
    assert len([t for t in triggers if "benchmark" in t]) == 5
    # v3: additional dates default to an empty list; predictions gained cache/stat columns
    assert con.execute("SELECT additional_dates FROM annotations").fetchone()[0] == "[]"
    pred_cols = {r[1] for r in con.execute("PRAGMA table_info(predictions)")}
    assert {"cache_key", "params_json", "stats_json", "duration_ms", "image_sha256"} <= pred_cols
    # Hebrew calendar now allowed by the CHECK constraint
    con.execute("UPDATE annotations SET birth_date_calendar='hebrew' WHERE photo_id=1")
    with pytest.raises(sqlite3.IntegrityError):
        con.execute("UPDATE annotations SET language='latin' WHERE photo_id=1")
    con.close()
    backups = list((db.parent / "backups").glob("*_v1_*.db"))
    assert len(backups) == 1
    old = sqlite3.connect(backups[0])
    assert old.execute("SELECT full_name FROM annotations").fetchone()[0] == "محمد"
    old.close()


def test_migration_v3_to_v4_is_additive_and_backed_up(tmp_path: Path):
    """A v3 database (Phase 3) gains the benchmark tables; annotations and predictions are untouched."""
    db = tmp_path / "data" / "tombstone_studio.db"
    db.parent.mkdir()
    init_db(db)
    con = sqlite3.connect(db)
    for t in ("benchmark_runs", "benchmark_references", "benchmark_imports", "benchmark_items", "benchmarks",
              "grave_links"):
        con.execute(f"DROP TABLE {t}")
    con.execute("UPDATE meta SET value='3' WHERE key='schema_version'")
    con.execute(
        "INSERT INTO photos(id, sha256, file_name, original_path, source_folder, relative_path,"
        " file_size, format, sort_key, imported_at) VALUES"
        f" (1, '{'b' * 64}', '1.jpg', 'C:/x/1.jpg', 'C:/x', '1.jpg', 10, 'JPEG', 'k', 't')"
    )
    con.execute("INSERT INTO annotations(photo_id, status, full_name, full_name_state, version, created_at,"
                " updated_at) VALUES (1, 'in_progress', 'فاطمة', 'legible', 2, 't', 't')")
    con.commit()
    before = con.execute("SELECT * FROM annotations").fetchall()
    assert len(before) == 1
    con.close()

    init_db(db)

    con = connect(db)
    assert con.execute("SELECT value FROM meta WHERE key='schema_version'").fetchone()[0] == "7"
    assert [tuple(r) for r in con.execute("SELECT * FROM annotations")] == [tuple(r) for r in before]
    assert con.execute("SELECT COUNT(*) FROM benchmarks").fetchone()[0] == 0
    con.close()
    assert len(list((db.parent / "backups").glob("*_v3_*.db"))) == 1
