"""End-to-end AI extraction through the real job system and engine process management.

A fake llama-server (tests/fake_llama_server.py) stands in for llama.cpp so these tests are
fast and need no model download; everything else (subprocess lifecycle, streaming, progress,
cancellation, caching, review rules) is the production code path.
"""
from __future__ import annotations

import dataclasses
import json
import sqlite3
import sys
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.main import create_app
from .conftest import add_user, sign_in
from app.predictions.extraction import parse_extraction
from app.predictions.qwen_local import MANIFEST
from app.predictions.registry import store_prediction
from app.predictions.base import PredictionOutput

from .conftest import FULL_ANNOTATION

FAKE = Path(__file__).with_name("fake_llama_server.py")
PROVIDER = MANIFEST["provider"]


def _install_dummy_model(root: Path) -> None:
    for f in MANIFEST["files"]:
        if f["role"] in ("model", "mmproj"):
            p = root / f["dest"] / f["name"]
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_bytes(b"GGUF-dummy")


@pytest.fixture
def fake_log(tmp_path, monkeypatch) -> Path:
    log = tmp_path / "fake_llama.jsonl"
    monkeypatch.setenv("FAKE_LLAMA_LOG", str(log))
    monkeypatch.setenv("FAKE_LLAMA_MODE", "ok")
    return log


@pytest.fixture
def ai_client(settings, tmp_path, fake_log):
    _install_dummy_model(settings.models_root)
    s = dataclasses.replace(settings, vlm_server_cmd=(sys.executable, str(FAKE)), vlm_min_free_ram_gb=0)
    with TestClient(create_app(s)) as c:
        add_user(s, "tester", "admin")
        sign_in(c, "tester")
        yield c


@pytest.fixture
def photo(ai_client, photo_dir) -> dict:
    assert ai_client.post("/api/import", json={"folder": str(photo_dir)}).status_code == 200
    return ai_client.get("/api/photos").json()[0]


def _events(log: Path) -> list[dict]:
    if not log.exists():
        return []
    return [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines() if line]


def _wait(client, job_id, timeout=30, until=lambda j: j["status"] in ("done", "error", "cancelled")):
    deadline = time.time() + timeout
    while time.time() < deadline:
        job = client.get(f"/api/ai/jobs/{job_id}").json()
        if until(job):
            return job
        time.sleep(0.05)
    raise AssertionError(f"job did not reach the expected state: {job}")


def _extract(client, photo_id, **body) -> dict:
    r = client.post(f"/api/photos/{photo_id}/extract", json=body)
    assert r.status_code == 202, r.text
    return r.json()


# --- extraction -------------------------------------------------------------------------
def test_extraction_stores_prediction_and_never_touches_ground_truth(ai_client, photo, fake_log):
    before = ai_client.get(f"/api/photos/{photo['id']}/annotation").json()
    job = _wait(ai_client, _extract(ai_client, photo["id"])["id"])
    assert job["status"] == "done" and not job["cached"] and job["prediction_id"]

    preds = ai_client.get(f"/api/photos/{photo['id']}/predictions").json()
    f = preds[0]["fields"]
    assert f["language"] == {"value": "arabic"}
    assert f["full_name"] == {"value": "محمد [؟]", "state": "partially_legible"}
    assert [d["calendar"] for d in f["dates"]] == ["hijri", "gregorian"]
    assert f["death_date"]["source"] == "dates[0]"
    assert preds[0]["stats"]["prompt_tokens"] == 900 and preds[0]["duration_ms"] > 0
    assert preds[0]["params"]["prompt_version"] and preds[0]["params"]["thinking"] is False

    # Ground truth untouched: same version, still pending, nothing copied.
    assert ai_client.get(f"/api/photos/{photo['id']}/annotation").json() == before

    req = [e for e in _events(fake_log) if e["event"] == "request"][0]
    assert req["has_image"] and req["schema"] and req["thinking"] is False and req["temperature"] == 0


def test_engine_started_with_safe_arguments(ai_client, photo, fake_log):
    _wait(ai_client, _extract(ai_client, photo["id"])["id"])
    args = [e for e in _events(fake_log) if e["event"] == "start"][0]["args"]
    assert args[args.index("--host") + 1] == "127.0.0.1"  # never exposed on the network
    assert args[args.index("--reasoning") + 1] == "off"
    assert args[args.index("--cache-ram") + 1] == "0"
    assert "--mmproj" in args and "--no-webui" in args


def test_model_never_receives_file_name(ai_client, photo, fake_log, tmp_path):
    # The request body is logged by the fake; it must not contain the photo's file name.
    _wait(ai_client, _extract(ai_client, photo["id"])["id"])
    raw = fake_log.read_text(encoding="utf-8")
    assert photo["file_name"] not in raw


def test_repeat_extraction_is_served_from_cache(ai_client, photo, fake_log):
    first = _wait(ai_client, _extract(ai_client, photo["id"])["id"])
    again = _extract(ai_client, photo["id"])
    assert again["status"] == "done" and again["cached"] and again["prediction_id"] == first["prediction_id"]
    assert len([e for e in _events(fake_log) if e["event"] == "request"]) == 1

    forced = _wait(ai_client, _extract(ai_client, photo["id"], force=True)["id"])
    assert not forced["cached"] and forced["prediction_id"] != first["prediction_id"]
    other_size = _wait(ai_client, _extract(ai_client, photo["id"], max_side=1792)["id"])
    assert not other_size["cached"]  # different parameters are a different cache entry
    assert len([e for e in _events(fake_log) if e["event"] == "request"]) == 3


def test_cancel_during_inference_stores_nothing_and_app_stays_responsive(
    ai_client, photo, fake_log, monkeypatch
):
    monkeypatch.setenv("FAKE_LLAMA_MODE", "slow")
    job = _extract(ai_client, photo["id"])
    running = _wait(ai_client, job["id"], until=lambda j: j["prompt_tokens"] == 900)
    assert running["status"] == "running" and running["phase"] == "reading_image"
    assert running["eta_seconds"] is not None and 0 <= running["progress"] < 1

    t0 = time.time()
    assert ai_client.get("/api/dashboard").status_code == 200  # API responsive mid-inference
    assert time.time() - t0 < 2

    assert ai_client.post(f"/api/ai/jobs/{job['id']}/cancel").status_code == 200
    done = _wait(ai_client, job["id"], timeout=10)
    assert done["status"] == "cancelled" and done["prediction_id"] is None
    assert ai_client.get(f"/api/photos/{photo['id']}/predictions").json() == []
    deadline = time.time() + 5
    while time.time() < deadline and not any(
        e["event"] == "client_disconnected" for e in _events(fake_log)
    ):
        time.sleep(0.1)
    assert any(e["event"] == "client_disconnected" for e in _events(fake_log))


def test_invalid_model_output_is_a_clear_error_and_not_cached(ai_client, photo, monkeypatch):
    monkeypatch.setenv("FAKE_LLAMA_MODE", "invalid")
    job = _wait(ai_client, _extract(ai_client, photo["id"])["id"])
    assert job["status"] == "error" and "not valid JSON" in job["error"]
    pred = ai_client.get(f"/api/photos/{photo['id']}/predictions").json()[0]
    assert pred["error"] and pred["raw_response"] == "this is not JSON at all" and pred["fields"] is None
    again = _extract(ai_client, photo["id"])
    assert not again["cached"]  # failures are never served from the cache


def test_truncated_answer_is_reported(ai_client, photo, monkeypatch):
    monkeypatch.setenv("FAKE_LLAMA_MODE", "length")
    job = _wait(ai_client, _extract(ai_client, photo["id"])["id"])
    assert job["status"] == "error" and "cut off" in job["error"]


def test_engine_start_failure_gives_meaningful_message(ai_client, photo, monkeypatch):
    monkeypatch.setenv("FAKE_LLAMA_MODE", "crash")
    job = _wait(ai_client, _extract(ai_client, photo["id"])["id"])
    assert job["status"] == "error" and "Not enough memory" in job["error"]
    assert ai_client.get("/api/ai/status").json()["server"]["state"] == "failed"


def test_missing_model_files_return_install_hint(client, imported):
    r = client.post(f"/api/photos/{imported[0]['id']}/extract", json={})
    assert r.status_code == 503 and "install-qwen.ps1" in r.json()["detail"]
    st = client.get("/api/ai/status").json()
    assert st["installed"] is False and set(st["missing"]) >= {"model", "mmproj"}
    assert st["download_bytes"] > 3_500_000_000


def test_status_load_and_unload(ai_client, photo):
    assert ai_client.get("/api/ai/status").json()["server"]["state"] == "stopped"
    info = ai_client.post("/api/ai/load").json()
    assert info["state"] == "ready" and info["pid"]
    if sys.platform == "win32":
        assert info["memory"]["working_set_gb"] >= 0
    assert ai_client.post("/api/ai/unload").json()["state"] == "stopped"


def test_engine_restarts_after_crash(ai_client, photo, fake_log):
    from app.predictions import registry

    _wait(ai_client, _extract(ai_client, photo["id"])["id"])
    server = registry.get(PROVIDER).server
    server._proc.kill()  # simulate the engine dying (e.g. killed in Task Manager)
    server._proc.wait(5)
    job = _wait(ai_client, _extract(ai_client, photo["id"], force=True)["id"])
    assert job["status"] == "done", job
    assert len([e for e in _events(fake_log) if e["event"] == "start"]) == 2


def test_unknown_photo_404(ai_client):
    assert ai_client.post("/api/photos/99999/extract", json={}).status_code == 404


# --- review: accept / reject / correct ----------------------------------------------------
def _prediction(client, photo_id: int, settings_db: Path) -> int:
    raw = json.dumps(
        {
            "inscription": {"text": "الفاتحة\nالمرحوم محمد\nتوفي ١٤٠٠ هـ\n١٩٨٠ م", "state": "legible"},
            "language": "arabic",
            "full_name": {"text": "محمد", "state": "legible"},
            "dates": [
                {"role": "death", "calendar": "hijri", "text": "١٤٠٠ هـ", "state": "legible"},
                {"role": "death", "calendar": "gregorian", "text": "١٩٨٠ م", "state": "legible"},
            ],
        },
        ensure_ascii=False,
    )
    out = PredictionOutput(model="test", fields=parse_extraction(raw), raw_response=raw)
    con = sqlite3.connect(settings_db)
    con.row_factory = sqlite3.Row
    try:
        return store_prediction(con, photo_id, PROVIDER, out, "2026-11-26T00:00:00+00:00")
    finally:
        con.close()


@pytest.fixture
def pred(client, imported, settings) -> tuple[int, int]:
    pid = imported[0]["id"]
    return pid, _prediction(client, pid, settings.db_path)


def _review(client, pred_id, **body):
    return client.post(f"/api/predictions/{pred_id}/review", json=body)


def _ann(client, pid):
    return client.get(f"/api/photos/{pid}/annotation").json()


def test_accept_applies_value_as_in_progress_never_verified(client, pred):
    pid, pred_id = pred
    r = _review(client, pred_id, source="full_name", target="full_name", decision="accepted", expected_version=0)
    assert r.status_code == 200, r.text
    a = _ann(client, pid)
    assert a["full_name"] == {"value": "محمد", "state": "legible"}
    assert a["status"] == "in_progress" and a["version"] == 1 and a["verified_at"] is None
    revs = client.get(f"/api/photos/{pid}/annotation/revisions").json()
    assert revs[0]["data"]["full_name"]["value"] == "محمد"
    review = client.get(f"/api/photos/{pid}/predictions").json()[0]["reviews"][0]
    assert (review["source"], review["target"], review["decision"]) == ("full_name", "full_name", "accepted")


def test_accept_takes_value_from_stored_prediction_not_client(client, pred):
    pid, pred_id = pred
    _review(client, pred_id, source="full_name", target="full_name", decision="accepted",
            value={"value": "INJECTED", "state": "legible"})
    assert _ann(client, pid)["full_name"]["value"] == "محمد"


def test_dates_can_go_to_death_date_and_additional_dates(client, pred):
    pid, pred_id = pred
    assert _review(client, pred_id, source="dates[0]", target="death_date", decision="accepted").status_code == 200
    assert _review(client, pred_id, source="dates[1]", target="additional_dates", decision="accepted").status_code == 200
    a = _ann(client, pid)
    assert a["death_date"] == {"value": "١٤٠٠ هـ", "state": "legible", "calendar": "hijri"}
    assert a["additional_dates"] == [
        {"role": "death", "calendar": "gregorian", "value": "١٩٨٠ م", "state": "legible"}
    ]


def test_correct_applies_human_edit(client, pred):
    pid, pred_id = pred
    r = _review(client, pred_id, source="inscription", target="inscription", decision="corrected",
                value={"value": "الفاتحة\nالمرحوم محمد [؟]", "state": "partially_legible"})
    assert r.status_code == 200
    assert _ann(client, pid)["inscription"]["value"] == "الفاتحة\nالمرحوم محمد [؟]"


def test_correction_cannot_store_text_in_unreadable_field(client, pred):
    pid, pred_id = pred
    r = _review(client, pred_id, source="full_name", target="full_name", decision="corrected",
                value={"value": "guess", "state": "unreadable"})
    assert r.status_code == 422 and "must be empty" in r.json()["detail"]
    assert _ann(client, pid)["version"] == 0


def test_reject_changes_nothing_but_is_recorded(client, pred):
    pid, pred_id = pred
    assert _review(client, pred_id, source="language", target="language", decision="rejected").status_code == 200
    a = _ann(client, pid)
    assert a["language"] == "unset" and a["version"] == 0 and a["status"] == "pending"
    assert client.get(f"/api/photos/{pid}/predictions").json()[0]["reviews"][0]["decision"] == "rejected"


def test_verified_ground_truth_is_never_overwritten(client, pred):
    pid, pred_id = pred
    a = client.put(f"/api/photos/{pid}/annotation", json={**FULL_ANNOTATION, "expected_version": 0}).json()
    a = client.post(f"/api/photos/{pid}/annotation/verify", json={"expected_version": a["version"]}).json()
    r = _review(client, pred_id, source="full_name", target="full_name", decision="accepted",
                expected_version=a["version"])
    assert r.status_code == 409 and r.json()["detail"]["verified"] is True
    after = _ann(client, pid)
    assert after == a  # byte-for-byte unchanged, still verified
    assert _review(client, pred_id, source="full_name", target="full_name", decision="rejected").status_code == 200


def test_stale_version_and_incompatible_target_are_refused(client, pred):
    pid, pred_id = pred
    assert _review(client, pred_id, source="full_name", target="full_name", decision="accepted",
                   expected_version=7).status_code == 409
    assert _review(client, pred_id, source="full_name", target="death_date", decision="accepted").status_code == 422
    assert _review(client, pred_id, source="dates[9]", target="death_date", decision="accepted").status_code == 422
    assert _review(client, 999999, source="full_name", target="full_name", decision="accepted").status_code == 404


def test_export_flags_ai_assisted_fields_and_contains_only_ground_truth(client, pred):
    pid, pred_id = pred
    a = client.put(f"/api/photos/{pid}/annotation", json={**FULL_ANNOTATION, "expected_version": 0}).json()
    _review(client, pred_id, source="dates[1]", target="additional_dates", decision="accepted",
            expected_version=a["version"])
    _review(client, pred_id, source="language", target="language", decision="rejected")
    v = _ann(client, pid)["version"]
    assert client.post(f"/api/photos/{pid}/annotation/verify", json={"expected_version": v}).status_code == 200
    rec = json.loads(client.get("/api/export", params={"format": "jsonl"}).text.splitlines()[0])
    assert rec["annotation"]["ai_assisted_fields"] == ["additional_dates"]
    assert rec["ground_truth"]["additional_dates"][0]["calendar"] == "gregorian"
    assert rec["ground_truth"]["full_name"]["value"] == FULL_ANNOTATION["full_name"]["value"]
    assert "الفاتحة\nالمرحوم محمد\nتوفي" not in json.dumps(rec, ensure_ascii=False)  # unaccepted text


# --- additional dates in ground truth ------------------------------------------------------
def test_additional_dates_round_trip_and_rules(client, imported):
    pid = imported[0]["id"]
    body = {**FULL_ANNOTATION, "expected_version": 0, "additional_dates": [
        {"role": "death", "calendar": "gregorian", "value": "1931", "state": "legible"},
        {"role": "other", "calendar": "unknown", "value": "", "state": "unreadable"},
    ]}
    r = client.put(f"/api/photos/{pid}/annotation", json=body)
    assert r.status_code == 200, r.text
    assert len(r.json()["additional_dates"]) == 2
    bad = {**body, "expected_version": r.json()["version"], "additional_dates": [
        {"role": "death", "calendar": "hijri", "value": "guess", "state": "unreadable"}]}
    assert client.put(f"/api/photos/{pid}/annotation", json=bad).status_code == 422
