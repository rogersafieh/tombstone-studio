"""Assignments, isolation, autosave attribution, concurrent editing, review workflow, backups (Phase 3)."""
from __future__ import annotations

import json
import sqlite3
from datetime import timedelta

import pytest

from app.db import closing_conn, connect, init_db
from app.services import auth, backups

from .conftest import FULL_ANNOTATION


@pytest.fixture
def photos(client, photo_dir) -> list[int]:
    r = client.post("/api/import", json={"folder": str(photo_dir), "recursive": True})
    assert r.status_code == 200, r.text
    return [p["id"] for p in client.get("/api/photos").json()]


def _uid(c) -> int:
    return c.get("/api/auth/me").json()["user"]["id"]


def _assign(client, c, ids, **kw):
    r = client.post("/api/admin/assignments", json={"user_id": _uid(c), "photo_ids": ids, **kw})
    assert r.status_code == 200, r.text
    return r.json()


def _save(c, pid, body, version=None):
    if version is None:
        version = c.get(f"/api/photos/{pid}/annotation").json()["version"]
    return c.put(f"/api/photos/{pid}/annotation", json={**body, "expected_version": version})


def test_annotators_only_reach_their_own_assignments(client, user_client, photos):
    a, b = user_client("aya", "annotator"), user_client("bilal", "annotator")
    p1, p2, p3, p4 = photos[:4]
    assert _assign(client, a, [p1, p2])["assigned"] == [p1, p2]
    _assign(client, b, [p3])
    assert [p["id"] for p in a.get("/api/photos").json()] == [p1, p2]
    assert [p["id"] for p in b.get("/api/photos").json()] == [p3]
    for pid in (p3, p4):  # someone else's photo, and an unassigned one
        assert a.get(f"/api/photos/{pid}").status_code == 404
        assert a.get(f"/api/photos/{pid}/image", params={"size": "thumb"}).status_code == 404
        assert a.get(f"/api/photos/{pid}/enhanced", params={"mode": "clahe"}).status_code == 404
        assert a.get(f"/api/photos/{pid}/annotation").status_code == 404
        assert a.get(f"/api/photos/{pid}/annotation/revisions").status_code == 404
        assert _save(a, pid, {"notes": "x"}, version=0).status_code == 404
        assert a.post(f"/api/photos/{pid}/lock").status_code == 404
    assert a.get(f"/api/photos/{p1}/image", params={"size": "thumb"}).status_code == 200
    d = a.get(f"/api/photos/{p1}").json()
    assert d["neighbors"]["total"] == 2 and d["neighbors"]["next_id"] == p2
    assert d["permissions"]["can_edit"] and d["permissions"]["can_submit"] and not d["permissions"]["can_verify"]


def test_photo_cannot_be_assigned_twice_without_reassign(client, user_client, photos):
    a, b = user_client("aya", "annotator"), user_client("bilal", "annotator")
    _assign(client, a, [photos[0]])
    r = _assign(client, b, [photos[0]])
    assert r["assigned"] == [] and "already assigned to aya" in r["skipped"][0]["reason"]
    r = _assign(client, b, [photos[0]], reassign=True)
    assert r["assigned"] == [photos[0]]
    assert a.get(f"/api/photos/{photos[0]}").status_code == 404


def _draft_benchmark(client, ids):
    b = client.post("/api/benchmarks", json={"name": "Pilot", "excluded_photo_ids": []})
    assert b.status_code == 201, b.text
    r = client.post(f"/api/benchmarks/{b.json()['id']}/items", json={"photo_ids": ids})
    assert r.status_code == 200, r.text
    return b.json()["id"]


def test_benchmark_photos_never_reach_annotators(client, user_client, photos):
    ann = user_client("aya", "annotator")
    res = user_client("rana", "researcher")
    _draft_benchmark(client, [photos[0]])
    r = _assign(client, ann, [photos[0], photos[1]])
    assert r["assigned"] == [photos[1]]
    assert "benchmark" in r["skipped"][0]["reason"]
    assert _assign(client, res, [photos[0]])["assigned"] == [photos[0]]  # staff may transcribe it
    # A photo that joins a benchmark (even a draft) after it was assigned disappears for the annotator.
    bid = client.get("/api/benchmarks").json()[0]["id"]
    client.post(f"/api/benchmarks/{bid}/items", json={"photo_ids": [photos[1]]})
    assert ann.get("/api/photos").json() == []
    assert ann.get(f"/api/photos/{photos[1]}").status_code == 404
    assert ann.get(f"/api/photos/{photos[1]}/image", params={"size": "thumb"}).status_code == 404
    batch = client.post("/api/admin/assignments", json={"user_id": _uid(ann), "count": 10}).json()
    assert not set(batch["assigned"]) & {photos[0], photos[1]}


def test_ai_or_legacy_assisted_photos_are_not_given_to_annotators(client, user_client, photos, settings):
    ann = user_client("aya", "annotator")
    with closing_conn(settings.db_path) as conn:
        conn.execute("INSERT INTO predictions(photo_id, provider, model, created_at) VALUES (?, 'x', 'x', 't')",
                     (photos[0],))
        conn.execute("INSERT INTO prediction_reviews(prediction_id, photo_id, field, source, decision, created_at)"
                     " VALUES (1, ?, 'full_name', 'full_name', 'accepted', 't')", (photos[0],))
        conn.commit()
    r = _assign(client, ann, [photos[0]])
    assert r["assigned"] == [] and "AI or legacy" in r["skipped"][0]["reason"]


def test_ai_and_legacy_values_cannot_be_applied_to_an_annotators_photo(client, user_client, photos, settings):
    ann = user_client("aya", "annotator")
    _assign(client, ann, [photos[0]])
    fields = {"full_name": {"value": "سارة", "state": "legible"}}
    with closing_conn(settings.db_path) as conn:
        cur = conn.execute("INSERT INTO predictions(photo_id, provider, model, fields_json, created_at)"
                           " VALUES (?, 'x', 'x', ?, 't')", (photos[0], json.dumps(fields)))
        conn.commit()
        pred = cur.lastrowid
    r = client.post(f"/api/predictions/{pred}/review",
                    json={"source": "full_name", "target": "full_name", "decision": "accepted", "expected_version": 0})
    assert r.status_code == 409 and r.json()["detail"]["assigned"]
    r = client.post(f"/api/photos/{photos[0]}/legacy/review", json={"item_key": "1:name", "decision": "accepted",
                                                                    "target": "full_name", "expected_version": 0})
    assert r.status_code == 409
    assert client.get(f"/api/photos/{photos[0]}/annotation").json()["full_name"]["value"] == ""


def test_autosave_records_who_and_moves_the_assignment(client, user_client, photos):
    ann = user_client("aya", "annotator")
    pid = photos[0]
    _assign(client, ann, [pid])
    assert ann.get(f"/api/photos/{pid}").json()["assignment"]["status"] == "assigned"
    r = _save(ann, pid, {"notes": "upper half eroded"})
    assert r.status_code == 200 and r.json()["annotator"] == "aya" and r.json()["status"] == "in_progress"
    assert ann.get(f"/api/photos/{pid}").json()["assignment"]["status"] == "in_progress"
    revs = ann.get(f"/api/photos/{pid}/annotation/revisions").json()
    assert revs[0]["saved_by"] == "aya" and revs[0]["action"] == "save" and revs[0]["saved_at"]
    hist = client.get(f"/api/admin/photos/{pid}/history").json()
    assert hist["revisions"][0]["username"] == "aya" and hist["assignments"][0]["assignee_username"] == "aya"


def test_rtl_arabic_and_hebrew_text_round_trips_unchanged(client, user_client, photos):
    ann = user_client("aya", "annotator")
    pid = photos[0]
    _assign(client, ann, [pid])
    text = "בס״ד\nهنا يرقد المرحوم أحمد ‏١٩٥٠"
    r = _save(ann, pid, {"language": "mixed", "inscription": {"value": text, "state": "legible"}})
    assert r.status_code == 200 and r.json()["inscription"]["value"] == text


def test_concurrent_editors_cannot_overwrite_each_other(client, user_client, photos, settings):
    r1, r2 = user_client("rana", "researcher"), user_client("rami", "researcher")
    pid = photos[0]
    assert _save(r1, pid, {"notes": "first"}).status_code == 200  # takes the editing lock
    lock = r2.get(f"/api/photos/{pid}").json()["lock"]
    assert lock["holder"] == "rana" and not lock["mine"]
    blocked = _save(r2, pid, {"notes": "second"}, version=1)
    assert blocked.status_code == 423 and blocked.json()["detail"]["locked_by"] == "rana"
    assert r2.post(f"/api/photos/{pid}/lock").status_code == 423
    # Lock released: a stale version is still refused (no silent overwrite) ...
    assert r1.delete(f"/api/photos/{pid}/lock").status_code == 200
    stale = _save(r2, pid, {"notes": "second"}, version=0)
    assert stale.status_code == 409 and stale.json()["detail"]["current_version"] == 1
    # ... and with the current version the change goes through.
    assert _save(r2, pid, {"notes": "second"}).status_code == 200
    # An abandoned lock (closed tab) expires on its own.
    with closing_conn(settings.db_path) as conn:
        conn.execute("UPDATE annotation_locks SET expires_at=?", (auth.iso(auth.utcnow() - timedelta(seconds=1)),))
        conn.commit()
    assert _save(r1, pid, {"notes": "third"}).status_code == 200


# Like a real photo (e.g. 16380): Grave ID was never touched (the editor no longer shows it) and the
# calendars are "unknown". None of that may block verification or submission.
NO_GRAVE_ID = {k: v for k, v in FULL_ANNOTATION.items() if k != "grave_id"} | {
    "birth_date": {"value": "1940", "state": "legible", "calendar": "unknown"},
    "death_date": {"value": "18/9/2020", "state": "legible", "calendar": "unknown"},
}


def test_admin_can_verify_without_grave_id_and_with_unknown_calendars(client, photos):
    pid = photos[0]
    assert _save(client, pid, NO_GRAVE_ID).status_code == 200
    ann = client.get(f"/api/photos/{pid}/annotation").json()
    assert ann["grave_id"]["state"] == "unset"
    r = client.post(f"/api/photos/{pid}/annotation/verify", json={"expected_version": ann["version"]})
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "verified"


def test_annotator_can_submit_and_reviewer_approve_without_grave_id(client, user_client, photos):
    ann, rev = user_client("aya", "annotator"), user_client("rana", "researcher")
    pid = photos[0]
    _assign(client, ann, [pid])
    assert _save(ann, pid, NO_GRAVE_ID).status_code == 200
    v = ann.get(f"/api/photos/{pid}/annotation").json()["version"]
    assert ann.post(f"/api/photos/{pid}/submit", json={"expected_version": v}).status_code == 200
    ok = rev.post(f"/api/photos/{pid}/review/approve", json={"expected_version": v})
    assert ok.status_code == 200, ok.text
    assert ok.json()["annotation"]["status"] == "verified"


def test_incomplete_errors_name_the_exact_field(client, user_client, photos):
    pid = photos[0]
    body = {**NO_GRAVE_ID, "language": "unset", "inscription": {"value": "", "state": "unset"}}
    assert _save(client, pid, body).status_code == 200
    v = client.get(f"/api/photos/{pid}/annotation").json()["version"]
    r = client.post(f"/api/photos/{pid}/annotation/verify", json={"expected_version": v})
    assert r.status_code == 422
    detail = r.json()["detail"]
    assert {p["field"] for p in detail["problems"]} == {"language", "inscription"}  # not grave_id
    assert detail["message"] != "Annotation is incomplete"
    assert "Language: choose" in detail["message"] and "Complete inscription: enter the text" in detail["message"]
    assert "Grave ID" not in detail["message"]
    # Submitting by an annotator reports the same specific reason.
    ann = user_client("aya", "annotator")
    pid2 = photos[1]
    _assign(client, ann, [pid2])
    assert _save(ann, pid2, body).status_code == 200
    v2 = ann.get(f"/api/photos/{pid2}/annotation").json()["version"]
    s = ann.post(f"/api/photos/{pid2}/submit", json={"expected_version": v2})
    assert s.status_code == 422 and "Language: choose" in s.json()["detail"]["message"]


def test_a_refused_save_leaves_no_lock_behind(client, user_client, photos):
    r1, r2 = user_client("rana", "researcher"), user_client("rami", "researcher")
    pid = photos[0]
    assert _save(r1, pid, {"notes": "first"}).status_code == 200
    r1.delete(f"/api/photos/{pid}/lock")
    assert _save(r2, pid, {"notes": "stale"}, version=0).status_code == 409
    assert client.get(f"/api/photos/{pid}").json()["lock"] is None
    assert _save(r1, pid, {"notes": "second"}).status_code == 200


def test_review_decision_frees_the_photo_for_the_annotator(client, user_client, photos):
    ann, rev = user_client("aya", "annotator"), user_client("rana", "researcher")
    pid = photos[0]
    _assign(client, ann, [pid])
    assert _save(ann, pid, FULL_ANNOTATION).status_code == 200
    v = ann.get(f"/api/photos/{pid}/annotation").json()["version"]
    assert ann.post(f"/api/photos/{pid}/submit", json={"expected_version": v}).status_code == 200
    assert _save(rev, pid, {**FULL_ANNOTATION, "notes": "reviewer fix"}).status_code == 200  # reviewer holds the lock
    assert rev.post(f"/api/photos/{pid}/review/return", json={"note": "Check line 2."}).status_code == 200
    assert _save(ann, pid, {**FULL_ANNOTATION, "notes": "corrected"}).status_code == 200  # no 423


def test_submit_return_resubmit_approve(client, user_client, photos):
    ann = user_client("aya", "annotator")
    rev = user_client("rana", "researcher")
    pid = photos[0]
    _assign(client, ann, [pid])
    assert _save(ann, pid, {"notes": "started"}).status_code == 200
    v = ann.get(f"/api/photos/{pid}/annotation").json()["version"]
    incomplete = ann.post(f"/api/photos/{pid}/submit", json={"expected_version": v})
    assert incomplete.status_code == 422 and incomplete.json()["detail"]["problems"]
    assert _save(ann, pid, FULL_ANNOTATION).status_code == 200
    v = ann.get(f"/api/photos/{pid}/annotation").json()["version"]
    # Annotators can never verify.
    assert ann.post(f"/api/photos/{pid}/annotation/verify", json={"expected_version": v}).status_code == 403
    sub = ann.post(f"/api/photos/{pid}/submit", json={"expected_version": v})
    assert sub.status_code == 200 and sub.json()["assignment"]["status"] == "submitted"
    ro = _save(ann, pid, {**FULL_ANNOTATION, "notes": "late edit"})
    assert ro.status_code == 409 and ro.json()["detail"]["read_only"]
    queue = rev.get("/api/review/queue").json()
    assert [q["photo_id"] for q in queue["submitted"]] == [pid]
    assert rev.post(f"/api/photos/{pid}/review/return", json={"note": " "}).status_code == 422
    ret = rev.post(f"/api/photos/{pid}/review/return", json={"note": "Line 2: check the father's name."})
    assert ret.status_code == 200 and ret.json()["assignment"]["status"] == "returned"
    d = ann.get(f"/api/photos/{pid}").json()
    assert d["assignment"]["review_note"].startswith("Line 2") and d["assignment"]["reviewer"] == "rana"
    assert d["annotation"]["status"] == "in_progress"
    assert _save(ann, pid, {**FULL_ANNOTATION, "notes": "corrected"}).status_code == 200
    v = ann.get(f"/api/photos/{pid}/annotation").json()["version"]
    assert ann.post(f"/api/photos/{pid}/submit", json={"expected_version": v}).status_code == 200
    ok = rev.post(f"/api/photos/{pid}/review/approve", json={"expected_version": v})
    assert ok.status_code == 200, ok.text
    a = ok.json()["annotation"]
    assert a["status"] == "verified" and a["verified_by"] == "rana" and a["annotator"] == "aya"
    assert ok.json()["assignment"]["status"] == "approved"
    # Still visible to the annotator, read-only.
    d = ann.get(f"/api/photos/{pid}").json()
    assert d["assignment"]["status"] == "approved" and not d["permissions"]["can_edit"]
    assert _save(ann, pid, {**FULL_ANNOTATION, "notes": "after approval"}).status_code == 409
    # Export carries both people.
    rec = json.loads(client.get("/api/export", params={"format": "jsonl"}).text.splitlines()[0])
    assert rec["annotation"]["annotator"] == "aya" and rec["annotation"]["verified_by"] == "rana"
    actions = {e["action"] for e in client.get("/api/admin/audit").json()["entries"]}
    assert {"assignment.create", "assignment.submit", "review.return", "review.approve"} <= actions


def test_nothing_is_verified_without_a_reviewer(client, user_client, photos):
    ann = user_client("aya", "annotator")
    pid = photos[0]
    _assign(client, ann, [pid])
    assert _save(ann, pid, FULL_ANNOTATION).status_code == 200
    v = ann.get(f"/api/photos/{pid}/annotation").json()["version"]
    # Not submitted yet: a reviewer cannot verify it directly ...
    r = client.post(f"/api/photos/{pid}/annotation/verify", json={"expected_version": v})
    assert r.status_code == 409
    ann.post(f"/api/photos/{pid}/submit", json={"expected_version": v})
    assert client.get(f"/api/photos/{pid}/annotation").json()["status"] == "in_progress"  # submit != verify
    # ... after submission, verify == approve.
    r = client.post(f"/api/photos/{pid}/annotation/verify", json={"expected_version": v})
    assert r.status_code == 200 and r.json()["status"] == "verified"


def test_reviewers_cannot_approve_their_own_submission(client, user_client, photos):
    res = user_client("rana", "researcher")
    pid = photos[0]
    _assign(client, res, [pid])
    assert _save(res, pid, FULL_ANNOTATION).status_code == 200
    v = res.get(f"/api/photos/{pid}/annotation").json()["version"]
    assert res.post(f"/api/photos/{pid}/submit", json={"expected_version": v}).status_code == 200
    assert res.post(f"/api/photos/{pid}/review/approve", json={"expected_version": v}).status_code == 403
    assert client.post(f"/api/photos/{pid}/review/approve", json={"expected_version": v}).status_code == 200


def test_revoking_keeps_the_work_and_removes_access(client, user_client, photos):
    ann = user_client("aya", "annotator")
    pid = photos[0]
    _assign(client, ann, [pid])
    _save(ann, pid, {"notes": "partial"})
    aid = client.get("/api/admin/assignments", params={"status": "active"}).json()[0]["id"]
    assert client.post("/api/admin/assignments/revoke", json={"assignment_ids": [aid]}).json()["revoked"] == 1
    assert ann.get(f"/api/photos/{pid}").status_code == 404
    assert client.get(f"/api/photos/{pid}/annotation").json()["notes"] == "partial"


def test_progress_and_batch_assignment(client, user_client, photos):
    ann = user_client("aya", "annotator")
    r = client.post("/api/admin/assignments", json={"user_id": _uid(ann), "count": 2}).json()
    assert len(r["assigned"]) == 2
    _save(ann, r["assigned"][0], {"notes": "x"})
    prog = client.get("/api/admin/progress").json()
    aya = next(u for u in prog["users"] if u["username"] == "aya")
    assert aya["counts"]["assigned"] == 1 and aya["counts"]["in_progress"] == 1 and aya["revisions"] == 1
    assert prog["totals"]["actively_assigned"] == 2 and prog["totals"]["photos"] == len(photos)
    mine = ann.get("/api/my/progress").json()
    assert mine["counts"]["open"] == 2 and mine["next_photo_id"] in r["assigned"]
    users = client.get("/api/admin/users").json()
    assert next(u for u in users if u["username"] == "aya")["counts"]["total"] == 2


def test_backups_create_list_download_and_restore(client, photos, settings):
    r = client.post("/api/admin/backups", json={"label": "manual"})
    assert r.status_code == 201, r.text
    b = r.json()
    assert b["integrity"] == "ok" and b["counts"]["photos"] == len(photos) and len(b["sha256"]) == 64
    names = [x["name"] for x in client.get("/api/admin/backups").json()["backups"]]
    assert b["name"] in names
    dl = client.get(f"/api/admin/backups/{b['name']}/download")
    assert dl.status_code == 200 and dl.content.startswith(b"SQLite format 3")
    for bad in ("..%2Ftombstone_studio.db", "nope.db", "x.txt"):
        assert client.get(f"/api/admin/backups/{bad}/download").status_code == 404
    # Change something, then restore the backup (the app would be stopped; the test calls the service).
    client.put(f"/api/photos/{photos[0]}/annotation", json={"notes": "after the backup", "expected_version": 0})
    rep = backups.restore(settings.db_path, settings.backup_dir / b["name"])
    assert rep["after"]["integrity"] == "ok" and rep["safety_backup"]
    with closing_conn(settings.db_path) as conn:
        assert conn.execute("SELECT notes FROM annotations WHERE photo_id=?", (photos[0],)).fetchone()[0] == ""
    with closing_conn(settings.backup_dir / rep["safety_backup"]) as conn:  # nothing is lost either way
        assert conn.execute("SELECT notes FROM annotations WHERE photo_id=?", (photos[0],)).fetchone()[0] == \
            "after the backup"


def test_restore_refuses_a_damaged_or_foreign_file(tmp_path, settings, client):
    bad = tmp_path / "bad.db"
    bad.write_bytes(b"not a database at all" * 100)
    with pytest.raises(backups.BackupError):
        backups.restore(settings.db_path, bad)
    other = tmp_path / "other.db"
    sqlite3.connect(other).execute("CREATE TABLE meta(key, value)").connection.commit()
    with pytest.raises(backups.BackupError):
        backups.restore(settings.db_path, other)


def test_automatic_backups_are_pruned_but_others_kept(tmp_path, settings, client):
    for i in range(4):
        p = settings.backup_dir / f"tombstone_studio_auto_2026010{i}_000000.db"
        p.write_bytes(b"x")
    (settings.backup_dir / "tombstone_studio_manual_20260101_000000.db").write_bytes(b"x")
    assert backups.prune_automatic(settings.backup_dir, keep=2) == 2
    assert len(list(settings.backup_dir.glob("*_auto_*.db"))) == 2
    assert (settings.backup_dir / "tombstone_studio_manual_20260101_000000.db").exists()


def test_manage_cli_creates_users_without_passwords_on_the_command_line(tmp_path, monkeypatch, capsys):
    from app import manage

    monkeypatch.setenv("TOMBSTONE_DATA_DIR", str(tmp_path / "cli-data"))
    assert manage.main(["create-user", "hiba", "--role", "annotator", "--name", "Hiba"]) == 0
    out = capsys.readouterr().out
    assert "One-time password:" in out
    assert manage.main(["list-users"]) == 0
    assert "hiba" in capsys.readouterr().out
    assert manage.main(["backup", "--label", "cli"]) == 0
    assert "integrity=ok" in capsys.readouterr().out


def test_migration_v5_to_v6_is_additive_and_backed_up(tmp_path):
    db = tmp_path / "data" / "tombstone_studio.db"
    db.parent.mkdir()
    init_db(db)
    con = sqlite3.connect(db)
    for t in ("audit_log", "annotation_locks", "assignments", "login_attempts", "sessions", "users"):
        con.execute(f"DROP TABLE {t}")
    for t, col in (("annotation_revisions", "user_id"), ("annotation_revisions", "username"),
                   ("annotation_revisions", "action"), ("annotations", "verified_by")):
        con.execute(f"ALTER TABLE {t} DROP COLUMN {col}")
    con.execute("UPDATE meta SET value='5' WHERE key='schema_version'")
    con.execute(
        "INSERT INTO photos(id, sha256, file_name, original_path, source_folder, relative_path,"
        " file_size, format, sort_key, imported_at) VALUES"
        f" (1, '{'d' * 64}', '1.jpg', 'C:/x/1.jpg', 'C:/x', '1.jpg', 10, 'JPEG', 'k', 't')"
    )
    con.execute("INSERT INTO annotations(photo_id, status, full_name, full_name_state, version, created_at,"
                " updated_at, annotator) VALUES (1, 'verified', 'أحمد', 'legible', 4, 't', 't', 'annotator')")
    con.execute("INSERT INTO annotation_revisions(photo_id, version, status, data, saved_at)"
                " VALUES (1, 4, 'verified', '{}', 't')")
    con.commit()
    before = [tuple(r) for r in con.execute("SELECT * FROM annotations")]
    con.close()

    init_db(db)

    con = connect(db)
    assert con.execute("SELECT value FROM meta WHERE key='schema_version'").fetchone()[0] == "7"
    after = con.execute("SELECT * FROM annotations").fetchone()
    assert tuple(after)[: len(before[0])] == before[0] and after["verified_by"] is None
    rev = con.execute("SELECT * FROM annotation_revisions").fetchone()
    assert rev["version"] == 4 and rev["username"] is None
    tables = {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert {"users", "sessions", "assignments", "annotation_locks", "audit_log", "login_attempts"} <= tables
    triggers = {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='trigger'")}
    assert {"trg_audit_no_update", "trg_audit_no_delete"} <= triggers
    con.close()
    assert list((db.parent / "backups").glob("tombstone_studio_v5_*.db"))
