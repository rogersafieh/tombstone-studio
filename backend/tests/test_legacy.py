"""Legacy ground truth: import, panel data, human review, benchmark safeguards, filters, coverage."""
from __future__ import annotations

import json
import sqlite3
from pathlib import Path

import numpy as np
import pytest
from PIL import Image

from app.db import connect, init_db
from app.services import legacy as legacy_svc
from app.services.legacy_checks import check_record, hebrew_to_gregorian, hebrew_number
from app.services.legacy import parse_text

from .conftest import FULL_ANNOTATION, hash_tree


def _noise(path: Path, seed: int) -> None:
    rng = np.random.default_rng(seed)
    small = rng.integers(0, 255, (12, 9, 3), dtype=np.uint8)
    Image.fromarray(small).resize((90, 120), Image.Resampling.NEAREST).save(path, "JPEG", quality=95)


GT_TEXT = """\ufeffimage: arabic gravestones/Cem B/100 - שרה.jpg
groundtruth: firstName: שרה | lastName: כהן  | fatherName: דוד | deathDay: 4 | deathMonth: 7 | deathYear: 1950 | jewishDeathDay: כ | jewishDeathMonth: ניסן | jewishDeathYear: תשי | epitaph: פ"נ שרה

image: arabic gravestones/Cem B/101 - سارة.jpg
groundtruth: firstName: سارة | lastName: احمد | age: 40 | birthYear: 1900 | deathYear: 1950

image: arabic gravestones extra/Cem B/100_2 - שרה.jpg
groundtruth: firstName: שרה | lastName: כהן  | fatherName: דוד | deathDay: 4 | deathMonth: 7 | deathYear: 1950 | jewishDeathDay: כ | jewishDeathMonth: ניסן | jewishDeathYear: תשי | epitaph: פ"נ שרה

image: arabic gravestones/Cem B/300 - אחד.jpg
groundtruth: firstName: אחד | lastName: ראשון | epitaph: الله يرحمك מרחמים

image: arabic gravestones/Cem B/300_2 - אחד.jpg
groundtruth: firstName: אחד | lastName: ראשון | deathYear: 1999

image: arabic gravestones/Cem B/400 - בדיקה.jpg
groundtruth: does not contain text

image: arabic gravestones/Cem A/IMG_0002.jpg
groundtruth: firstName: Bob | lastName: Smith | deathYear: 2001 | symbols: Cross

image: arabic gravestones/Cem C/999 - nowhere.jpg
groundtruth: firstName: X
"""


@pytest.fixture
def lib(client, tmp_path):
    root = tmp_path / "collection"
    b, a = root / "Cem B", root / "Cem A"
    b.mkdir(parents=True)
    a.mkdir(parents=True)
    _noise(b / "100 - שרה.jpg", 1)
    (b / "101 - سارة.jpg").write_bytes((b / "100 - שרה.jpg").read_bytes())  # same bytes, other catalogue name
    _noise(b / "300 - אחד.jpg", 2)
    _noise(b / "300_2 - אחד.jpg", 3)
    _noise(b / "400 - בדיקה.jpg", 4)
    _noise(b / "500 - ללא.jpg", 5)  # no legacy record
    _noise(a / "IMG_0002.jpg", 6)
    r = client.post("/api/import", json={"folder": str(root), "recursive": True})
    assert r.status_code == 200, r.text
    gt = tmp_path / "legacy.txt"
    gt.write_text(GT_TEXT, encoding="utf-8", newline="")
    client.gt_path = gt
    return client


def _import(c):
    r = c.post("/api/legacy/import", json={"path": str(c.gt_path)})
    assert r.status_code == 200, r.text
    return r.json()


def _db(c) -> sqlite3.Connection:
    con = sqlite3.connect(c.app.state.settings.db_path)
    con.row_factory = sqlite3.Row
    return con


def _pid(c, gt_file_name: str) -> int:
    with _db(c) as con:
        return con.execute("SELECT photo_id FROM legacy_records WHERE gt_file_name=?", (gt_file_name,)).fetchone()[0]


def _item(panel: dict, file_prefix: str, slug: str) -> dict:
    rec = next(r for r in panel["records"] if r["gt_file_name"].startswith(file_prefix))
    return next(i for i in panel["items"] if i["key"] == f"{rec['id']}:{slug}")


def _review(c, pid, key, decision, **kw):
    body = {"item_key": key, "decision": decision, **kw}
    return c.post(f"/api/photos/{pid}/legacy/review", json=body)


def _annotation(c, pid):
    return c.get(f"/api/photos/{pid}/annotation").json()


# ---- import ---------------------------------------------------------------------------------------
def test_import_matches_by_name_and_keeps_every_field_verbatim(lib):
    before = _db(lib).execute("SELECT * FROM annotations ORDER BY photo_id").fetchall()
    n_photos = lib.get("/api/photos").json().__len__()
    res = _import(lib)
    assert res["records"] == 8 and res["matched"] == 6 and res["unmatched"] == 2
    assert res["already_imported"] is False and res["backup"] and Path(res["backup"]).is_file()
    assert "pre_legacy_import" in res["backup"]
    with _db(lib) as con:
        recs = con.execute("SELECT * FROM legacy_records ORDER BY image_line").fetchall()
        assert [r["match_tier"][:2] for r in recs] == ["T1", "T1", "no", "T1", "T1", "T1", "T1", "no"]
        assert recs[0]["raw_text"].startswith("firstName: שרה | lastName: כהן  | fatherName")
        # the same bytes under two catalogue names -> one photo, two records
        assert recs[0]["photo_id"] == recs[1]["photo_id"]
        # every parsed field is stored, in order, byte for byte (double space kept)
        parsed = parse_text(GT_TEXT)
        for rec, p in zip(recs, parsed):
            stored = [(f["key"], f["value"]) for f in con.execute(
                "SELECT key, value FROM legacy_fields WHERE record_id=? ORDER BY field_order", (rec["id"],))]
            assert stored == p["fields"]
        assert con.execute("SELECT value FROM legacy_fields WHERE key='lastName' LIMIT 1").fetchone()[0] == "כהן "
        assert con.execute("SELECT value FROM legacy_fields WHERE key='does not contain text'").fetchone()[0] is None
    # no annotation, prediction or benchmark data was touched
    assert [tuple(r) for r in _db(lib).execute("SELECT * FROM annotations ORDER BY photo_id")] == [tuple(r) for r in before]
    assert len(lib.get("/api/photos").json()) == n_photos
    with _db(lib) as con:
        for t in ("predictions", "prediction_reviews", "benchmark_references", "annotation_revisions"):
            assert con.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0] == 0


def test_import_is_idempotent_and_never_replaces_records(lib):
    _import(lib)
    again = _import(lib)
    assert again["already_imported"] is True and again["backup"] is None
    with _db(lib) as con:
        assert con.execute("SELECT COUNT(*) FROM legacy_records").fetchone()[0] == 8
        assert con.execute("SELECT COUNT(*) FROM legacy_batches").fetchone()[0] == 1


def test_import_missing_file_is_404(lib):
    r = lib.post("/api/legacy/import", json={"path": str(lib.gt_path.with_name("nope.txt"))})
    assert r.status_code == 404


def test_legacy_rows_are_immutable_in_the_database(lib):
    _import(lib)
    with _db(lib) as con:
        for sql in (
            "UPDATE legacy_fields SET value='x'", "DELETE FROM legacy_fields",
            "UPDATE legacy_records SET raw_text='x'", "DELETE FROM legacy_records",
        ):
            with pytest.raises(sqlite3.IntegrityError, match="immutable"):
                con.execute(sql)
        # relinking a record to another photo stays possible; its text does not change
        con.execute("UPDATE legacy_records SET photo_id=photo_id")


# ---- panel ---------------------------------------------------------------------------------------------
def test_panel_items_flags_multiple_records_and_siblings(lib):
    _import(lib)
    pid = _pid(lib, "100 - שרה.jpg")
    p = lib.get(f"/api/photos/{pid}/legacy").json()
    assert p["has_legacy"] and not p["protected"] and p["split"] == "train" and p["record_count"] == 2
    name = _item(p, "100 - ", "name")
    assert name["value"] == "שרה כהן" and name["default_target"] == "full_name"
    death = _item(p, "100 - ", "death")
    assert death["value"] == "4/7/1950" and death["calendar"] == "unknown"
    heb = _item(p, "100 - ", "hebrew_death")
    assert heb["value"] == "כ ניסן תשי" and heb["calendar"] == "hebrew" and heb["default_target"] == "additional_dates"
    # 20 Nisan 5710 = 7 April 1950, so "4/7/1950" has day and month swapped
    codes = {f["code"]: f["severity"] for f in death["flags"]}
    assert codes["day_month_swapped"] == "contradiction"
    assert any(f["code"] == "day_month_swapped" for f in heb["flags"])
    # the two records for one photo differ
    assert {c["key"] for c in p["conflicts"]} >= {"firstName", "lastName"}
    assert any(f["code"] == "records_differ" for f in name["flags"]) and name["other_values"]
    # the unmatched _2 sibling is listed, identical to a record
    assert len(p["siblings"]) == 1 and p["siblings"][0]["identical_to_a_record"] is True
    # biography/other fields are single-field items that can only go to the notes
    father = _item(p, "100 - ", [i["key"].split(":")[1] for i in p["items"] if i["label"] == "Father's name"][0])
    assert father["targets"] == ["notes"]
    assert all(r["raw_text"] for r in p["records"])


def test_photo_without_legacy_and_before_import(lib):
    pid = _pid_before = lib.get("/api/photos").json()[0]["id"]
    p = lib.get(f"/api/photos/{pid}/legacy").json()
    assert p["has_legacy"] is False and p["items"] == []
    _import(lib)
    with _db(lib) as con:
        none = con.execute("SELECT id FROM photos WHERE file_name LIKE '500%'").fetchone()[0]
    assert lib.get(f"/api/photos/{none}/legacy").json()["has_legacy"] is False
    assert lib.get("/api/photos/99999/legacy").status_code == 404


def test_statement_only_record_is_shown_but_not_a_field_state(lib):
    _import(lib)
    pid = _pid(lib, "400 - בדיקה.jpg")
    p = lib.get(f"/api/photos/{pid}/legacy").json()
    assert [i["label"] for i in p["items"]] == ["Legacy statement"]
    # accepting it can only add a note; it never sets a state such as not_present
    r = _review(lib, pid, p["items"][0]["key"], "accepted")
    assert r.status_code == 200
    a = _annotation(lib, pid)
    assert a["inscription"]["state"] == "unset" and "does not contain text" in a["notes"]


# ---- review ----------------------------------------------------------------------------------------------
def test_accept_applies_stored_value_audits_and_never_verifies(lib):
    _import(lib)
    pid = _pid(lib, "100 - שרה.jpg")
    p = lib.get(f"/api/photos/{pid}/legacy").json()
    key = _item(p, "100 - ", "name")["key"]
    # a value sent by the client is ignored for "accepted"
    r = _review(lib, pid, key, "accepted", value={"value": "FORGED"}, expected_version=0)
    assert r.status_code == 200, r.text
    a = r.json()["annotation"]
    assert a["full_name"] == {"value": "שרה כהן", "state": "legible"}
    assert a["status"] == "in_progress" and a["version"] == 1 and a["verified_at"] is None
    assert a["language"] == "unset"  # language is never set from legacy data
    with _db(lib) as con:
        row = con.execute("SELECT * FROM legacy_reviews").fetchone()
        assert (row["decision"], row["target"], row["annotator"]) == ("accepted", "full_name", "tester")
        assert json.loads(row["legacy_json"])["value"] == "שרה כהן"
        assert con.execute("SELECT COUNT(*) FROM prediction_reviews").fetchone()[0] == 0
        assert con.execute("SELECT COUNT(*) FROM predictions").fetchone()[0] == 0
    p2 = lib.get(f"/api/photos/{pid}/legacy").json()
    assert _item(p2, "100 - ", "name")["decision"]["decision"] == "accepted"


def test_dates_additional_dates_and_notes_targets(lib):
    _import(lib)
    pid = _pid(lib, "100 - שרה.jpg")
    p = lib.get(f"/api/photos/{pid}/legacy").json()
    r = _review(lib, pid, _item(p, "100 - ", "hebrew_death")["key"], "accepted")
    assert r.status_code == 200, r.text
    a = r.json()["annotation"]
    assert a["additional_dates"] == [{"role": "death", "calendar": "hebrew", "value": "כ ניסן תשי", "state": "legible"}]
    assert a["death_date"]["state"] == "unset"
    # the contradictory Gregorian date can be corrected by the human before it is applied
    r = _review(lib, pid, _item(p, "100 - ", "death")["key"], "edited", value={"value": "7/4/1950", "calendar": "gregorian"})
    assert r.status_code == 200, r.text
    assert r.json()["annotation"]["death_date"] == {"value": "7/4/1950", "state": "legible", "calendar": "gregorian"}
    father = next(i for i in p["items"] if i["label"] == "Father's name")
    r = _review(lib, pid, father["key"], "accepted")
    assert r.json()["annotation"]["notes"] == "Legacy Father's name: דוד"
    # invalid target for the item
    r = _review(lib, pid, father["key"], "accepted", target="full_name")
    assert r.status_code == 422


def test_mixed_script_values_must_be_edited_before_they_are_applied(lib):
    _import(lib)
    pid = _pid(lib, "300 - אחד.jpg")
    p = lib.get(f"/api/photos/{pid}/legacy").json()
    ep = _item(p, "300 - ", "epitaph")
    assert ep["requires_edit"] and any(f["code"] == "epitaph_mixed_scripts" for f in ep["flags"])
    r = _review(lib, pid, ep["key"], "accepted")
    assert r.status_code == 422 and "mixes scripts" in r.json()["detail"]
    r = _review(lib, pid, ep["key"], "edited", value={"value": "الله يرحمك", "state": "legible"})
    assert r.status_code == 200
    assert r.json()["annotation"]["inscription"]["value"] == "الله يرحمك"


def test_overwriting_a_different_value_needs_confirmation(lib):
    _import(lib)
    pid = _pid(lib, "100 - שרה.jpg")
    p = lib.get(f"/api/photos/{pid}/legacy").json()
    k1, k2 = _item(p, "100 - ", "name")["key"], _item(p, "101 - ", "name")["key"]
    assert _review(lib, pid, k1, "accepted").status_code == 200
    r = _review(lib, pid, k2, "accepted")
    assert r.status_code == 409 and r.json()["detail"]["would_overwrite"] and r.json()["detail"]["current"] == "שרה כהן"
    assert _annotation(lib, pid)["full_name"]["value"] == "שרה כהן"
    assert _review(lib, pid, k2, "accepted", replace=True).status_code == 200
    assert _annotation(lib, pid)["full_name"]["value"] == "سارة احمد"
    # re-applying the identical value is not an overwrite
    assert _review(lib, pid, k2, "accepted").status_code == 200


def test_reject_changes_nothing_and_can_be_withdrawn(lib):
    _import(lib)
    pid = _pid(lib, "100 - שרה.jpg")
    p = lib.get(f"/api/photos/{pid}/legacy").json()
    key = _item(p, "100 - ", "name")["key"]
    before = _annotation(lib, pid)
    r = _review(lib, pid, key, "rejected")
    assert r.status_code == 200 and r.json()["review"]["decision"] == "rejected"
    assert _annotation(lib, pid) == before  # same version, same status, nothing written
    assert _item(lib.get(f"/api/photos/{pid}/legacy").json(), "100 - ", "name")["decision"]["decision"] == "rejected"
    assert _review(lib, pid, key, "reset").status_code == 200
    assert _item(lib.get(f"/api/photos/{pid}/legacy").json(), "100 - ", "name")["decision"] is None
    with _db(lib) as con:  # append-only: both decisions are still on file
        assert [r[0] for r in con.execute("SELECT decision FROM legacy_reviews ORDER BY id")] == ["rejected", "reset"]
        with pytest.raises(sqlite3.IntegrityError, match="append-only"):
            con.execute("DELETE FROM legacy_reviews")


def test_verified_annotations_are_never_overwritten(lib):
    _import(lib)
    pid = _pid(lib, "100 - שרה.jpg")
    lib.put(f"/api/photos/{pid}/annotation", json=FULL_ANNOTATION)
    assert lib.post(f"/api/photos/{pid}/annotation/verify", json={}).status_code == 200
    p = lib.get(f"/api/photos/{pid}/legacy").json()
    key = _item(p, "100 - ", "name")["key"]
    r = _review(lib, pid, key, "accepted", replace=True)
    assert r.status_code == 409 and r.json()["detail"]["verified"] is True
    assert _annotation(lib, pid)["status"] == "verified"
    assert _annotation(lib, pid)["full_name"]["value"] == FULL_ANNOTATION["full_name"]["value"]
    assert _review(lib, pid, key, "rejected").status_code == 200  # rejecting writes no annotation


def test_stale_version_is_refused(lib):
    _import(lib)
    pid = _pid(lib, "100 - שרה.jpg")
    key = _item(lib.get(f"/api/photos/{pid}/legacy").json(), "100 - ", "name")["key"]
    lib.put(f"/api/photos/{pid}/annotation", json={"notes": "x"})
    assert _review(lib, pid, key, "accepted", expected_version=0).status_code == 409


# ---- benchmark safeguards ---------------------------------------------------------------------------------
def _draft_benchmark(c, pids):
    r = c.post("/api/benchmarks", json={"name": "pilot", "target_size": 5, "seed": 1})
    assert r.status_code == 201, r.text
    bid = r.json()["id"]
    r = c.post(f"/api/benchmarks/{bid}/items", json={"photo_ids": pids})
    assert r.status_code == 200, r.text
    return bid


def test_benchmark_photos_siblings_and_groups_are_withheld_and_test(lib):
    _import(lib)
    p300, p300_2, p100 = _pid(lib, "300 - אחד.jpg"), _pid(lib, "300_2 - אחד.jpg"), _pid(lib, "100 - שרה.jpg")
    assert lib.get(f"/api/photos/{p300}/legacy").json()["split"] == "train"
    _draft_benchmark(lib, [p300])  # still a DRAFT: protected from the moment a photo is selected
    a = lib.get(f"/api/photos/{p300}/legacy").json()
    assert a["protected"] and a["split"] == "test" and a["items"] == [] and a["records"] == [] and a["record_count"] == 1
    assert "benchmark photo" in a["protected_reason"]
    b = lib.get(f"/api/photos/{p300_2}/legacy").json()  # _2 sibling of the same stone (catalogue number 300)
    assert b["protected"] and "catalogue sibling" in b["protected_reason"] and b["items"] == []
    assert lib.get(f"/api/photos/{p100}/legacy").json()["protected"] is False
    # no value of a protected photo appears anywhere in the response
    assert "ראשון" not in json.dumps(a, ensure_ascii=False) + json.dumps(b, ensure_ascii=False)
    # and nothing can be applied or rejected
    for pid in (p300, p300_2):
        r = _review(lib, pid, "1:name", "accepted")
        assert r.status_code == 403 and r.json()["detail"]["protected"] is True
    assert _annotation(lib, p300)["status"] == "pending" and _annotation(lib, p300)["version"] == 0
    # a same-grave decision made later extends the protection to the group (undecided counts as same)
    with _db(lib) as con:
        a_, b_ = sorted((p300, p100))
        con.execute("INSERT INTO grave_links(photo_a, photo_b, status, method, created_at)"
                    " VALUES (?,?, 'suggested', 'visual_features', 'now')", (a_, b_))
        con.commit()
    assert lib.get(f"/api/photos/{p100}/legacy").json()["protected"] is True
    assert lib.get("/api/legacy/summary").json()["protected_photos"] == 3


def test_draft_benchmark_photos_are_test_in_the_training_export(lib):
    _import(lib)
    p300, p100 = _pid(lib, "300 - אחד.jpg"), _pid(lib, "100 - שרה.jpg")
    for pid in (p300, p100):
        lib.put(f"/api/photos/{pid}/annotation", json=FULL_ANNOTATION)
        assert lib.post(f"/api/photos/{pid}/annotation/verify", json={}).status_code == 200
    _draft_benchmark(lib, [p300])
    train = lib.get("/api/export?format=jsonl&split=train")
    assert train.headers["x-record-count"] == "1"
    assert json.loads(train.content.decode().strip())["image"]["file_name"] != "300 - אחד.jpg"
    test = json.loads(lib.get("/api/export?format=jsonl&split=test").content.decode().strip())
    assert test["image"]["file_name"] == "300 - אחד.jpg" and test["split"] == "test"


def test_export_guard_refuses_to_emit_a_benchmark_photo_as_training(lib, monkeypatch):
    from app.services import export as export_svc

    p300 = _pid_after_import = (_import(lib), _pid(lib, "300 - אחד.jpg"))[1]
    lib.put(f"/api/photos/{p300}/annotation", json=FULL_ANNOTATION)
    lib.post(f"/api/photos/{p300}/annotation/verify", json={})
    _draft_benchmark(lib, [p300])
    # even if the protection lookup failed, the SHA-256 guard stops the leak
    monkeypatch.setattr(legacy_svc, "protected_photos", lambda conn: {})
    with connect(lib.app.state.settings.db_path) as con:
        with pytest.raises(RuntimeError, match="would be exported as training data"):
            export_svc.verified_records(con, split="train")


def test_export_lists_legacy_assisted_fields_and_never_verifies(lib):
    _import(lib)
    pid = _pid(lib, "100 - שרה.jpg")
    key = _item(lib.get(f"/api/photos/{pid}/legacy").json(), "100 - ", "name")["key"]
    _review(lib, pid, key, "accepted")
    a = _annotation(lib, pid)
    assert a["status"] == "in_progress"  # accepting never verifies
    full = {**FULL_ANNOTATION, "full_name": a["full_name"]}
    lib.put(f"/api/photos/{pid}/annotation", json={**full, "expected_version": a["version"]})
    assert lib.post(f"/api/photos/{pid}/annotation/verify", json={}).status_code == 200
    rec = json.loads(lib.get("/api/export?format=jsonl&split=all").content.decode().strip())
    assert rec["schema_version"] == "1.5"
    assert rec["annotation"]["legacy_assisted_fields"] == ["full_name"]
    assert rec["annotation"]["ai_assisted_fields"] == []
    assert rec["source"] == "manual_ground_truth"
    assert "שרה" not in json.dumps(rec["ground_truth"]["inscription"], ensure_ascii=False)


def test_unverified_legacy_values_never_reach_the_export_without_a_decision(lib):
    _import(lib)
    pid = _pid(lib, "300_2 - אחד.jpg")
    lib.put(f"/api/photos/{pid}/annotation", json=FULL_ANNOTATION)
    lib.post(f"/api/photos/{pid}/annotation/verify", json={})
    text = lib.get("/api/export?format=jsonl&split=all").content.decode()
    assert "ראשון" not in text and "1999" not in text


def test_model_inference_and_benchmark_code_never_read_legacy_data():
    """Predictions, inference jobs and the benchmark package (incl. the blind ZIP) are legacy-free."""
    app = Path(__file__).resolve().parents[1] / "app"
    offenders = []
    for path in [*(app / "predictions").glob("*.py"), *(app / "benchmark").glob("*.py"),
                 app / "services" / "inference.py", app / "services" / "imaging.py"]:
        text = path.read_text(encoding="utf-8").lower()
        if "legacy" in text:
            offenders.append(path.name)
    assert offenders == []


# ---- coverage, filters, summary ------------------------------------------------------------------------------
def test_library_filter_and_counts(lib):
    assert lib.get("/api/photos?legacy=with").json() == []  # before the import nothing has legacy data
    _import(lib)
    allp = lib.get("/api/photos").json()
    with_ = lib.get("/api/photos?legacy=with").json()
    without = lib.get("/api/photos?legacy=without").json()
    assert len(allp) == 6 and len(with_) == 5 and len(without) == 1
    assert without[0]["file_name"].startswith("500")
    assert {p["legacy_records"] for p in with_} == {1, 2}
    assert next(p for p in allp if p["id"] == _pid(lib, "100 - שרה.jpg"))["legacy_records"] == 2


def test_dashboard_and_summary_coverage(lib):
    d0 = lib.get("/api/dashboard").json()["legacy"]
    assert d0["imported"] is False and d0["photos_without"] == 6 and d0["coverage_percent"] == 0.0
    _import(lib)
    pid = _pid(lib, "100 - שרה.jpg")
    key = _item(lib.get(f"/api/photos/{pid}/legacy").json(), "100 - ", "name")["key"]
    _review(lib, pid, key, "accepted")
    _review(lib, pid, _item(lib.get(f"/api/photos/{pid}/legacy").json(), "101 - ", "name")["key"], "rejected")
    s = lib.get("/api/dashboard").json()["legacy"]
    assert s["imported"] and s["photos_total"] == 6 and s["photos_with"] == 5 and s["photos_without"] == 1
    assert s["coverage_percent"] == 83.3
    assert (s["records"], s["records_matched"], s["records_unmatched"]) == (8, 6, 2)
    assert s["photos_with_multiple_records"] == 1
    assert s["records_with_contradictions"] >= 1 and s["photos_with_contradictions"] >= 1
    assert s["decisions"] == {"accepted": 1, "edited": 0, "rejected": 1}
    assert {c["name"]: (c["total"], c["with_legacy"]) for c in s["by_cemetery"]} == {"Cem A": (1, 1), "Cem B": (5, 4)}
    assert lib.get("/api/legacy/summary").json()["batch"]["source_name"] == "legacy.txt"


def test_import_never_touches_originals(lib, tmp_path):
    before = hash_tree(tmp_path / "collection")
    _import(lib)
    pid = _pid(lib, "100 - שרה.jpg")
    _review(lib, pid, _item(lib.get(f"/api/photos/{pid}/legacy").json(), "100 - ", "name")["key"], "accepted")
    assert hash_tree(tmp_path / "collection") == before


# ---- checks ------------------------------------------------------------------------------------------------------
def test_hebrew_calendar_conversion_is_correct():
    import datetime as dt

    assert hebrew_to_gregorian(5785, 7, 1) == dt.date(2024, 10, 3)
    assert hebrew_to_gregorian(5760, 7, 1) == dt.date(1999, 9, 11)
    assert hebrew_to_gregorian(5710, 1, 20) == dt.date(1950, 4, 7)
    assert hebrew_to_gregorian(5784, 13, 14) == dt.date(2024, 3, 24)
    assert hebrew_to_gregorian(5711, 10, 28) == dt.date(1951, 1, 6)
    assert hebrew_number("כ\"ה") == 25 and hebrew_number("תשי") == 710 and hebrew_number("abc") is None


def _codes(fields, label=""):
    return {f.code: f.severity for f in check_record(fields, label)}


def test_checks_find_contradictions_and_leave_clean_records_alone():
    clean = [("firstName", "x"), ("lastName", "y"), ("birthYear", "1950"), ("deathYear", "2010"), ("age", "60")]
    assert _codes(clean) == {}
    assert _codes([("firstName", "x"), ("age", "70"), ("birthYear", "1950"), ("deathYear", "2010")])["age_mismatch"] == "contradiction"
    assert _codes([("firstName", "x"), ("birthYear", "2000"), ("deathYear", "1990")])["death_before_birth"] == "contradiction"
    assert _codes([("firstName", "x"), ("deathDay", "31"), ("deathMonth", "2"), ("deathYear", "1990")])["impossible_date"] == "contradiction"
    assert _codes([("firstName", "x"), ("deathMonth", "13"), ("deathYear", "1990")])["invalid_month"] == "contradiction"
    assert "year_looks_hijri" in _codes([("firstName", "x"), ("deathYear", "1387")])
    # a Hebrew date that is simply different from the Gregorian one
    other = _codes([("firstName", "x"), ("jewishDeathDay", "כח"), ("jewishDeathMonth", "טבת"), ("jewishDeathYear", "תשיא"),
                    ("deathDay", "17"), ("deathMonth", "12"), ("deathYear", "1950")])
    assert other["hebrew_gregorian_mismatch"] == "contradiction"
    ok = _codes([("firstName", "x"), ("jewishDeathDay", "כ"), ("jewishDeathMonth", "ניסן"), ("jewishDeathYear", "תשי"),
                 ("deathDay", "7"), ("deathMonth", "4"), ("deathYear", "1950")])
    assert not any(c.startswith(("day_month", "hebrew_g")) for c in ok)
    assert "multi_script_name" in _codes([("firstName", "shafeka,شفية,שפיקה")])
    assert "name_equals_catalogue_label" in _codes([("firstName", "שרה"), ("lastName", "כהן")], "שרה כהן")
    assert "no_first_name" not in _codes([("does not contain text", None)])


# ---- migration -------------------------------------------------------------------------------------------------------
def test_migration_v4_to_v5_is_additive_and_backed_up(tmp_path: Path):
    db = tmp_path / "data" / "tombstone_studio.db"
    db.parent.mkdir()
    init_db(db)
    con = sqlite3.connect(db)
    for t in ("legacy_reviews", "legacy_fields", "legacy_records", "legacy_batches"):
        con.execute(f"DROP TABLE {t}")
    con.execute("UPDATE meta SET value='4' WHERE key='schema_version'")
    con.execute(
        "INSERT INTO photos(id, sha256, file_name, original_path, source_folder, relative_path,"
        " file_size, format, sort_key, imported_at) VALUES"
        f" (1, '{'c' * 64}', '1.jpg', 'C:/x/1.jpg', 'C:/x', '1.jpg', 10, 'JPEG', 'k', 't')"
    )
    con.execute("INSERT INTO annotations(photo_id, status, full_name, full_name_state, version, created_at,"
                " updated_at) VALUES (1, 'verified', 'فاطمة', 'legible', 3, 't', 't')")
    con.commit()
    before = con.execute("SELECT * FROM annotations").fetchall()
    con.close()

    init_db(db)

    con = connect(db)
    assert con.execute("SELECT value FROM meta WHERE key='schema_version'").fetchone()[0] == "7"
    assert [tuple(r) for r in con.execute("SELECT * FROM annotations")] == [tuple(r) for r in before]
    tables = {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert {"legacy_batches", "legacy_records", "legacy_fields", "legacy_reviews"} <= tables
    triggers = {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='trigger'")}
    assert len([t for t in triggers if "legacy" in t]) == 6
    assert con.execute("SELECT COUNT(*) FROM legacy_records").fetchone()[0] == 0
    con.close()
    backups = list((db.parent / "backups").glob("*_v4_*.db"))
    assert len(backups) == 1
    old = sqlite3.connect(backups[0])
    assert old.execute("SELECT full_name, status FROM annotations").fetchone() == ("فاطمة", "verified")
    old.close()


def test_summary_counts_exclude_protected_photos(lib):
    _import(lib)
    p100 = _pid(lib, "100 - שרה.jpg")  # two records, a contradiction (swapped day and month)
    s = lib.get("/api/legacy/summary").json()
    assert s["photos_with_multiple_records"] == 1 and s["photos_with_contradictions"] == 1
    _draft_benchmark(lib, [p100])
    s = lib.get("/api/legacy/summary").json()
    assert s["photos_with_multiple_records"] == 0 and s["photos_with_contradictions"] == 0
    assert s["photos_with"] == 5 and s["protected_photos"] == 1
