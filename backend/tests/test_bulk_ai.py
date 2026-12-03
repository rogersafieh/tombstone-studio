"""Bulk AI transcription (Gemini + local) with a mocked API: no network, no real key, no real model.

Covers the whole workflow: authorisation, what is sent, drafts as In progress with provenance,
protection of existing / assigned / benchmark / verified work, rate limit and daily quota, retries,
pause / resume / stop, restart recovery and that the API key never leaks.
"""
from __future__ import annotations

import dataclasses
import io
import json
import time
from dataclasses import dataclass, field
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from google.genai import errors
from PIL import Image

from app.db import closing_conn, connect, init_db
from app.main import create_app
from app.predictions.base import PredictionOutput
from app.predictions.extraction import SYSTEM_PROMPT, USER_PROMPT, parse_extraction
from app.services import ai_bulk
from app.services.ai_bulk import BulkTranscription, next_reset, pacific_day

from .conftest import FULL_ANNOTATION, add_user, sign_in

KEY = "AIzaSyTESTKEY0123456789abcdefghijk"
T0 = 1_800_000_000.0  # fake clock start

GOOD = {
    "inscription": {"text": "بسم الله الرحمن الرحيم\nهذا قبر فاطمة", "state": "legible"},
    "language": "arabic",
    "full_name": {"text": "فاطمة بنت علي", "state": "legible"},
    "dates": [
        {"role": "death", "calendar": "hijri", "text": "١٤٠٢ هـ", "state": "legible"},
        {"role": "death", "calendar": "gregorian", "text": "1982", "state": "legible"},
    ],
}


def response(payload=GOOD, *, text=None, finish="STOP"):
    return SimpleNamespace(
        text=text if text is not None else json.dumps(payload, ensure_ascii=False),
        usage_metadata=SimpleNamespace(prompt_token_count=1200, candidates_token_count=300,
                                       thoughts_token_count=0, total_token_count=1500),
        candidates=[SimpleNamespace(finish_reason=SimpleNamespace(name=finish))],
        prompt_feedback=None, model_version="test-1",
    )


def api_error(code: int, message: str, status: str):
    cls = errors.ServerError if code >= 500 else errors.ClientError
    return cls(code, {"error": {"code": code, "message": message, "status": status}})


class FakeGemini:
    """Stands in for ``genai.Client``. ``script`` entries: a response, an exception or a callable."""

    def __init__(self):
        self.calls: list[dict] = []
        self.script: list = []
        self.keys: list[str] = []
        self.models = SimpleNamespace(generate_content=self._generate, list=self._list)

    def factory(self, key: str):
        self.keys.append(key)
        return self

    def _generate(self, *, model, contents, config):
        self.calls.append({"model": model, "contents": contents, "config": config})
        item = self.script.pop(0) if self.script else response()
        if isinstance(item, Exception):
            raise item
        if callable(item):
            item = item()
        return item

    def _list(self):
        return [SimpleNamespace(name="models/gemini-3.5-flash-lite"), SimpleNamespace(name="models/gemini-3.6-flash")]


class Clock:
    def __init__(self):
        self.t = T0

    def now(self) -> float:
        return self.t

    def sleep(self, seconds: float) -> None:
        self.t += seconds


@dataclass
class Env:
    client: TestClient
    app: object
    settings: object
    bulk: BulkTranscription
    fake: FakeGemini
    clock: Clock
    photos: list[int] = field(default_factory=list)

    def db(self):
        return closing_conn(self.settings.db_path)

    # Extra browsers share the running app (a second lifespan would replace app.state.bulk).
    def user(self, username: str, role: str = "annotator") -> TestClient:
        add_user(self.settings, username, role)
        c = TestClient(self.app)
        sign_in(c, username)
        return c

    def anon(self) -> TestClient:
        return TestClient(self.app)

    def start(self, model="gemini-3.5-flash-lite", **kw):
        body = {"model": model, "confirm_external": True, **kw}
        r = self.client.post("/api/ai/bulk/jobs", json=body)
        assert r.status_code == 201, r.text
        return r.json()

    def job(self, job_id: int) -> dict:
        r = self.client.get(f"/api/ai/bulk/jobs/{job_id}")
        assert r.status_code == 200, r.text
        return r.json()

    def annotation(self, pid: int) -> dict:
        return self.client.get(f"/api/photos/{pid}/annotation").json()


@pytest.fixture
def env(app_instance, settings, monkeypatch):
    fake, clock = FakeGemini(), Clock()
    app_instance.state.gemini_client_factory = fake.factory
    monkeypatch.setenv("GEMINI_API_KEY", KEY)
    with TestClient(app_instance) as c:
        add_user(settings, "tester", "admin")
        sign_in(c, "tester")
        r = c.post("/api/import", json={"folder": str(settings.default_photo_dir), "recursive": True})
        assert r.status_code == 200, r.text
        bulk = app_instance.state.bulk
        bulk._clock, bulk._sleep = clock.now, clock.sleep
        yield Env(c, app_instance, settings, bulk, fake, clock, [p["id"] for p in c.get("/api/photos").json()])


# --- authorisation and the key -------------------------------------------------------------------------------
def test_only_administrators_start_cloud_jobs_and_must_confirm(env):
    res = env.user("rana", "researcher")
    assert res.post("/api/ai/bulk/jobs", json={"model": "gemini-3.5-flash-lite", "confirm_external": True}).status_code == 403
    r = env.client.post("/api/ai/bulk/jobs", json={"model": "gemini-3.5-flash-lite"})
    assert r.status_code == 422 and "Confirm" in r.json()["detail"]["message"]
    r = env.client.post("/api/ai/bulk/jobs", json={"model": "no-such-model", "confirm_external": True})
    assert r.status_code == 422
    assert env.fake.calls == []  # nothing was sent anywhere


def test_researchers_may_watch_but_not_control_cloud_jobs(env):
    job = env.start(limit=2)
    res = env.user("rana", "researcher")
    assert res.get("/api/ai/bulk/overview").status_code == 200
    assert res.get(f"/api/ai/bulk/jobs/{job['id']}").status_code == 200
    for action in ("pause", "resume", "stop", "retry-failed"):
        assert res.post(f"/api/ai/bulk/jobs/{job['id']}/{action}").status_code == 403
    assert res.put("/api/ai/bulk/gemini-key", json={"key": KEY}).status_code == 403
    assert res.delete("/api/ai/bulk/gemini-key").status_code == 403


def test_annotators_and_anonymous_users_have_no_access(env):
    ann = env.user("aya", "annotator")
    assert ann.get("/api/ai/bulk/overview").status_code == 403
    assert ann.post("/api/ai/bulk/jobs", json={"model": "gemini-3.5-flash-lite", "confirm_external": True}).status_code == 403
    assert env.anon().get("/api/ai/bulk/overview").status_code == 401


def test_start_needs_a_key(env, monkeypatch):
    monkeypatch.delenv("GEMINI_API_KEY")
    r = env.client.post("/api/ai/bulk/jobs", json={"model": "gemini-3.5-flash-lite", "confirm_external": True})
    assert r.status_code == 409 and r.json()["detail"]["needs_key"]
    assert env.client.get("/api/ai/bulk/overview").json()["gemini_key"] == {"configured": False, "source": None}


def test_key_is_found_in_a_local_env_file_and_never_returned(env, tmp_path, monkeypatch):
    monkeypatch.delenv("GEMINI_API_KEY")
    envfile = tmp_path / "earlier-project" / ".env"
    envfile.parent.mkdir()
    envfile.write_text(f'OTHER=1\nGEMINI_API_KEY="{KEY}"  \n', encoding="utf-8")
    s = dataclasses.replace(env.settings, env_files=(envfile,))
    env.bulk.settings = s
    for tr in env.bulk._gemini.values():
        tr.settings = s
    status = env.bulk.key_status()
    assert status["configured"] and str(envfile) in status["source"]
    assert KEY not in json.dumps(status) and KEY not in json.dumps(env.client.get("/api/ai/bulk/overview").json())


def test_admin_can_store_and_remove_a_key_write_only(env, monkeypatch):
    monkeypatch.delenv("GEMINI_API_KEY")
    assert env.client.put("/api/ai/bulk/gemini-key", json={"key": "not a key!!!!!!!!!!!!!!!!!!!!"}).status_code == 422
    r = env.client.put("/api/ai/bulk/gemini-key", json={"key": KEY})
    assert r.status_code == 200 and r.json()["configured"] and KEY not in r.text
    assert env.settings.gemini_key_file.read_text(encoding="utf-8") == KEY
    assert env.client.get("/api/ai/bulk/overview").json()["gemini_key"]["source"] == "key file in the data folder"
    assert env.client.delete("/api/ai/bulk/gemini-key").json()["configured"] is False
    assert not env.settings.gemini_key_file.exists()
    with env.db() as conn:  # the audit trail records that it happened, never the value
        text = json.dumps([dict(r) for r in conn.execute("SELECT * FROM audit_log")])
    assert "ai.gemini_key.set" in text and KEY not in text


def test_model_ids_are_checked_against_the_api_listing(env):
    r = env.client.get("/api/ai/bulk/gemini-models")
    assert r.status_code == 200 and r.json()["models"] == {"gemini-3.5-flash-lite": True, "gemini-3.6-flash": True}
    assert env.fake.calls == []  # listing models sends no photograph and no generation request


# --- the happy path -----------------------------------------------------------------------------------------
def test_bulk_job_drafts_every_eligible_photo_as_in_progress_with_provenance(env):
    job = env.start()
    assert job["counts"]["total"] == len(env.photos) == 4 and job["status"] == "running"
    env.bulk.run_until_idle()
    done = env.job(job["id"])
    assert done["status"] == "completed" and done["counts"]["done"] == 4 and done["counts"]["failed"] == 0
    assert done["usage"]["job_requests"] == 4 and done["usage"]["prompt_tokens"] == 4800
    pid = env.photos[0]
    a = env.annotation(pid)
    assert a["status"] == "in_progress" and a["verified_at"] is None and a["verified_by"] is None
    assert a["language"] == "arabic" and a["annotator"] == "AI draft (gemini-3.5-flash-lite)"
    assert a["full_name"] == {"value": "فاطمة بنت علي", "state": "legible"}
    assert a["inscription"]["value"] == "بسم الله الرحمن الرحيم\nهذا قبر فاطمة" and a["inscription"]["state"] == "legible"
    assert a["birth_date"] == {"value": "", "state": "not_present", "calendar": "unknown"}
    assert a["death_date"] == {"value": "١٤٠٢ هـ", "state": "legible", "calendar": "hijri"}
    assert a["additional_dates"] == [{"role": "death", "calendar": "gregorian", "value": "1982", "state": "legible"}]
    assert a["notes"] == "" and a["grave_id"]["state"] == "unset"
    with env.db() as conn:
        d = conn.execute("SELECT * FROM ai_drafts WHERE photo_id=?", (pid,)).fetchone()
        p = conn.execute("SELECT * FROM predictions WHERE id=?", (d["prediction_id"],)).fetchone()
        rev = conn.execute("SELECT action, username FROM annotation_revisions WHERE photo_id=? ORDER BY version DESC",
                           (pid,)).fetchone()
    assert json.loads(d["fields_json"]) == ["language", "full_name", "birth_date", "death_date", "inscription",
                                            "additional_dates"]
    assert d["model"] == "gemini-3.5-flash-lite" and d["job_id"] == job["id"]
    # the untouched original answer and the model provenance are kept in `predictions`
    assert json.loads(p["raw_response"]) == GOOD and p["provider"] == "gemini" and p["model"] == "gemini-3.5-flash-lite"
    params = json.loads(p["params_json"])
    assert params["prompt_version"] and params["sdk_version"] and params["model"] == "gemini-3.5-flash-lite"
    assert json.loads(p["stats_json"])["prompt_tokens"] == 1200
    assert rev["action"] == "ai_draft"


def test_what_is_sent_to_gemini_is_pixels_and_the_fixed_prompt_only(env):
    env.start(limit=1)
    env.bulk.run_until_idle()
    call = env.fake.calls[0]
    parts = call["contents"]
    assert len(parts) == 2 and parts[1] == USER_PROMPT  # one image, the fixed instruction, nothing else
    data = parts[0].inline_data.data
    img = Image.open(io.BytesIO(data))
    assert img.format == "JPEG" and not dict(img.getexif())  # re-encoded: no EXIF / GPS / names
    assert call["config"].system_instruction == SYSTEM_PROMPT
    assert call["model"] == "gemini-3.5-flash-lite"
    blob = repr(call["config"]) + parts[1]
    for secret in ("IMG_000", ".jpg", ".HEIC", str(env.settings.default_photo_dir), "legacy", "ground truth"):
        assert secret not in blob
    assert env.fake.keys == [KEY]


def test_the_api_key_never_appears_in_responses_database_or_logs(env, caplog):
    caplog.set_level("DEBUG")
    env.fake.script = [api_error(500, f"boom while using {KEY}", "INTERNAL")] * 3  # an error text that echoes the key
    job = env.start(limit=1)
    env.bulk.run_until_idle()
    out = json.dumps(env.job(job["id"]))
    out += json.dumps(env.client.get("/api/ai/bulk/overview").json())
    with env.db() as conn:
        for t in ("ai_job_items", "ai_jobs", "ai_usage", "predictions", "audit_log", "ai_drafts"):
            out += json.dumps([dict(r) for r in conn.execute(f"SELECT * FROM {t}")], default=str)
    assert KEY not in out and KEY not in caplog.text
    assert "[API key]" in out  # the scrubbed placeholder is what was stored


def test_a_person_can_verify_the_draft_after_checking_it(env):
    env.start(limit=1)
    env.bulk.run_until_idle()
    pid = env.photos[0]
    v = env.annotation(pid)["version"]
    r = env.client.post(f"/api/photos/{pid}/annotation/verify", json={"expected_version": v})
    assert r.status_code == 200 and r.json()["status"] == "verified" and r.json()["verified_by"] == "tester"
    exported = env.client.get("/api/export?format=jsonl&split=all")
    assert exported.status_code == 200, exported.text  # regression: a verified record without Grave ID must export
    rec = json.loads(exported.text.splitlines()[0])
    assert "grave_id" not in rec["ground_truth"]  # never collected: absent, not an invented "not_present"
    assert set(rec["annotation"]["ai_assisted_fields"]) == {
        "language", "full_name", "birth_date", "death_date", "inscription", "additional_dates"}
    assert rec["annotation"]["annotator"] == "AI draft (gemini-3.5-flash-lite)" and rec["annotation"]["verified_by"] == "tester"


def test_a_corrected_draft_stays_marked_as_ai_assisted(env):
    env.start(limit=1)
    env.bulk.run_until_idle()
    pid = env.photos[0]
    body = {**FULL_ANNOTATION, "full_name": {"value": "فاطمة بنت عليّ", "state": "legible"},
            "expected_version": env.annotation(pid)["version"]}
    assert env.client.put(f"/api/photos/{pid}/annotation", json=body).status_code == 200
    v = env.annotation(pid)["version"]
    assert env.client.post(f"/api/photos/{pid}/annotation/verify", json={"expected_version": v}).status_code == 200
    lines = env.client.get("/api/export?format=jsonl&split=all").text.splitlines()
    rec = json.loads(lines[0])
    assert rec["ground_truth"]["full_name"]["value"] == "فاطمة بنت عليّ"
    assert "full_name" in rec["annotation"]["ai_assisted_fields"] and rec["annotation"]["annotator"] == "tester"


def test_library_filter_and_detail_flag_ai_drafts_awaiting_verification(env):
    env.start(limit=2)
    env.bulk.run_until_idle()
    drafted = [p["id"] for p in env.client.get("/api/photos?ai=draft").json()]
    assert drafted == env.photos[:2]
    assert {p["id"] for p in env.client.get("/api/photos?ai=none").json()} == set(env.photos[2:])
    assert all(p["ai_draft"] for p in env.client.get("/api/photos?ai=any").json())
    d = env.client.get(f"/api/photos/{drafted[0]}").json()
    assert d["ai_draft"]["model"] == "gemini-3.5-flash-lite" and "full_name" in d["ai_draft"]["fields"]
    v = env.annotation(drafted[0])["version"]
    env.client.post(f"/api/photos/{drafted[0]}/annotation/verify", json={"expected_version": v})
    assert [p["id"] for p in env.client.get("/api/photos?ai=draft").json()] == [drafted[1]]  # verified ones leave the queue


def test_annotators_never_get_ai_drafted_photos(env):
    env.start(limit=1)
    env.bulk.run_until_idle()
    ann = env.user("aya", "annotator")
    uid = ann.get("/api/auth/me").json()["user"]["id"]
    r = env.client.post("/api/admin/assignments", json={"user_id": uid, "photo_ids": [env.photos[0]]}).json()
    assert r["assigned"] == [] and "AI or legacy" in r["skipped"][0]["reason"]


# --- protecting existing work -------------------------------------------------------------------------------
def test_verified_edited_assigned_and_benchmark_photos_are_never_drafted(env):
    p_verified, p_edited, p_assigned, p_bench = env.photos
    c = env.client
    c.put(f"/api/photos/{p_verified}/annotation", json=FULL_ANNOTATION)
    assert c.post(f"/api/photos/{p_verified}/annotation/verify", json={}).status_code == 200
    c.put(f"/api/photos/{p_edited}/annotation", json={"notes": "my own note"})
    ann = env.user("aya", "annotator")
    uid = ann.get("/api/auth/me").json()["user"]["id"]
    assert c.post("/api/admin/assignments", json={"user_id": uid, "photo_ids": [p_assigned]}).json()["assigned"] == [p_assigned]
    b = c.post("/api/benchmarks", json={"name": "Pilot", "excluded_photo_ids": []}).json()
    assert c.post(f"/api/benchmarks/{b['id']}/items", json={"photo_ids": [p_bench]}).status_code == 200
    before = {p: env.annotation(p) for p in env.photos}

    prev = c.get("/api/ai/bulk/preview").json()
    assert prev["eligible"] == 0
    assert {k: v["count"] for k, v in prev["skipped"].items()} == {
        "verified": 1, "human_content": 1, "assigned": 1, "protected": 1}
    r = c.post("/api/ai/bulk/jobs", json={"model": "gemini-3.5-flash-lite", "confirm_external": True})
    assert r.status_code == 409  # nothing eligible: no job, no request
    assert env.fake.calls == [] and {p: env.annotation(p) for p in env.photos} == before


def test_a_photo_that_changes_after_the_job_started_is_skipped_without_a_request(env):
    job = env.start()
    first, second = env.photos[0], env.photos[1]
    env.client.put(f"/api/photos/{first}/annotation", json={"notes": "typed after the job was created"})
    ann = env.user("aya", "annotator")
    uid = ann.get("/api/auth/me").json()["user"]["id"]
    env.client.post("/api/admin/assignments", json={"user_id": uid, "photo_ids": [second]})
    env.bulk.run_until_idle()
    done = env.job(job["id"])
    assert done["counts"]["skipped"] == 2 and done["counts"]["done"] == 2
    assert done["skipped"]["human_content"]["count"] == 1 and done["skipped"]["assigned"]["count"] == 1
    assert len(env.fake.calls) == 2  # only the two untouched photos were ever sent
    assert env.annotation(first)["notes"] == "typed after the job was created"
    assert env.annotation(first)["status"] == "in_progress" and env.annotation(first)["full_name"]["state"] == "unset"


def test_a_person_typing_during_the_request_always_wins(env):
    pid = env.photos[0]

    def human_saves_meanwhile():
        r = env.client.put(f"/api/photos/{pid}/annotation", json={"full_name": {"value": "اسم يدوي", "state": "legible"}})
        assert r.status_code == 200
        return response()

    env.fake.script = [human_saves_meanwhile]
    job = env.start(limit=1)
    env.bulk.run_until_idle()
    a = env.annotation(pid)
    assert a["full_name"]["value"] == "اسم يدوي" and a["inscription"]["state"] == "unset"  # draft was not applied
    done = env.job(job["id"])
    assert done["counts"]["skipped"] == 1 and done["skipped"]["human_content"]["count"] == 1
    with env.db() as conn:  # the model's answer is still kept, separately
        assert conn.execute("SELECT COUNT(*) FROM predictions WHERE photo_id=? AND error IS NULL", (pid,)).fetchone()[0] == 1
        assert conn.execute("SELECT COUNT(*) FROM ai_drafts WHERE photo_id=?", (pid,)).fetchone()[0] == 0


def test_an_identical_earlier_answer_is_reused_without_a_new_request(env):
    pid = env.photos[0]
    with env.db() as conn:
        sha = conn.execute("SELECT sha256 FROM photos WHERE id=?", (pid,)).fetchone()["sha256"]
        tr = env.bulk._transcriber("gemini-3.5-flash-lite")
        out = PredictionOutput(model="gemini-3.5-flash-lite", fields=parse_extraction(json.dumps(GOOD)),
                               raw_response=json.dumps(GOOD), prompt_version="tombstone-extract-v1")
        from app.predictions.registry import store_prediction
        store_prediction(conn, pid, "gemini", out, "2026-12-01T00:00:00+00:00", image_sha256=sha, cache_key=tr.cache_key(sha))
    job = env.start(limit=1)
    env.bulk.run_until_idle()
    assert env.fake.calls == [] and env.job(job["id"])["counts"]["done"] == 1
    assert env.annotation(pid)["full_name"]["value"] == "فاطمة بنت علي"


def test_only_one_job_at_a_time_and_a_finished_job_leaves_nothing_to_redo(env):
    env.start(limit=1)
    r = env.client.post("/api/ai/bulk/jobs", json={"model": "gemini-3.6-flash", "confirm_external": True})
    assert r.status_code == 409 and "already active" in r.json()["detail"]["message"]
    env.bulk.run_until_idle()
    env.start()  # the remaining three
    env.bulk.run_until_idle()
    n = len(env.fake.calls)
    assert n == 4
    r = env.client.post("/api/ai/bulk/jobs", json={"model": "gemini-3.5-flash-lite", "confirm_external": True})
    assert r.status_code == 409 and len(env.fake.calls) == n  # no duplicate processing, no extra requests


# --- rate limit and quota -----------------------------------------------------------------------------------
def test_requests_are_spaced_to_the_per_minute_limit(env):
    env.start(model="gemini-3.6-flash", limit=3)  # 5 per minute
    env.bulk.run_until_idle()
    with env.db() as conn:
        times = [r[0] for r in conn.execute("SELECT requested_at FROM ai_usage ORDER BY id")]
    gaps = [b - a for a, b in zip(times, times[1:])]
    assert len(times) == 3 and all(g >= 12.0 for g in gaps)  # 60 / 5


def test_daily_budget_pauses_the_job_until_the_pacific_midnight_reset(env):
    job = env.start(rpd=2)
    assert env.bulk.step() == "worked" and env.bulk.step() == "worked"
    assert env.bulk.step() == "worked"  # the third attempt finds the budget used up and parks the job
    j = env.job(job["id"])
    assert j["status"] == "quota_wait" and j["counts"]["done"] == 2 and j["counts"]["pending"] == 2
    assert len(env.fake.calls) == 2  # no request was wasted on the exhausted day
    reset = next_reset(env.clock.now())
    assert j["resume_at"].startswith(time.strftime("%Y-%m-%dT%H", time.gmtime(reset))[:13])
    assert j["usage"]["requests_today"] == 2 and j["usage"]["quota_left_today"] == 0
    assert env.bulk.step() == "waiting"
    env.clock.t = reset + 5  # next day
    assert pacific_day(env.clock.now()) != pacific_day(T0)
    env.bulk.run_until_idle()
    j = env.job(job["id"])
    assert j["status"] == "completed" and j["counts"]["done"] == 4 and len(env.fake.calls) == 4


def test_a_daily_429_from_google_parks_the_job_and_loses_nothing(env):
    env.fake.script = [response(), api_error(429, "Quota exceeded: GenerateRequestsPerDayPerProjectPerModel-FreeTier",
                                             "RESOURCE_EXHAUSTED")]
    job = env.start()
    env.bulk.run_until_idle()
    j = env.job(job["id"])
    assert j["status"] == "quota_wait" and j["counts"]["done"] == 1 and j["counts"]["pending"] == 3
    assert j["counts"]["failed"] == 0  # the photo that hit the limit goes back to the queue, not to "failed"
    assert env.bulk.step() == "waiting"
    r = env.client.post(f"/api/ai/bulk/jobs/{job['id']}/resume")  # manual resume is allowed too
    assert r.status_code == 200 and r.json()["status"] == "running"
    env.bulk.run_until_idle()
    assert env.job(job["id"])["counts"]["done"] == 4


def test_a_per_minute_429_waits_and_retries_the_same_photo(env):
    env.fake.script = [api_error(429, "Quota exceeded per minute. Please retry in 20.5s", "RESOURCE_EXHAUSTED")]
    job = env.start(limit=1)
    t = env.clock.now()
    env.bulk.run_until_idle()
    j = env.job(job["id"])
    assert j["counts"]["done"] == 1 and len(env.fake.calls) == 2 and j["usage"]["job_requests"] == 2  # both count
    assert env.clock.now() - t >= 22  # waited the advised delay


def test_temporary_errors_are_retried_then_marked_failed_and_can_be_retried_later(env):
    env.fake.script = [api_error(503, "overloaded", "UNAVAILABLE")] * 3
    job = env.start(limit=2)
    env.bulk.run_until_idle()
    j = env.job(job["id"])
    assert j["status"] == "completed" and j["counts"]["failed"] == 1 and j["counts"]["done"] == 1
    assert j["failed"][0]["error_kind"] == "transient" and j["failed"][0]["attempts"] == 1
    failed_pid = j["failed"][0]["photo_id"]
    assert env.annotation(failed_pid)["status"] == "pending"  # a failure never touches the annotation
    r = env.client.post(f"/api/ai/bulk/jobs/{job['id']}/retry-failed")
    assert r.status_code == 200 and r.json()["status"] == "running"
    env.bulk.run_until_idle()
    j = env.job(job["id"])
    assert j["status"] == "completed" and j["counts"]["done"] == 2 and j["counts"]["failed"] == 0
    assert env.annotation(failed_pid)["status"] == "in_progress"


def test_unusable_answers_are_kept_but_never_applied(env):
    env.fake.script = [response(text="this is not json"), response(finish="MAX_TOKENS", text='{"inscri'),
                       response({**GOOD, "inscription": {"text": "ابجد هوز " * 12, "state": "legible"}})]
    job = env.start(limit=3)
    env.bulk.run_until_idle()
    j = env.job(job["id"])
    assert j["counts"]["failed"] == 3 and {f["error_kind"] for f in j["failed"]} == {"parse"}
    assert all(env.annotation(p)["status"] == "pending" for p in env.photos[:3])
    with env.db() as conn:
        rows = conn.execute("SELECT raw_response, error FROM predictions ORDER BY id").fetchall()
    assert len(rows) == 3 and all(r["error"] for r in rows) and rows[0]["raw_response"] == "this is not json"
    assert "repeats" in j["failed"][2]["error"]


def test_a_rejected_key_pauses_the_job_without_failing_any_photo(env):
    env.fake.script = [api_error(400, "API key not valid. Please pass a valid API key.", "INVALID_ARGUMENT")]
    job = env.start()
    env.bulk.run_until_idle()
    j = env.job(job["id"])
    assert j["status"] == "paused" and "rejected the key" in j["pause_reason"]
    assert j["counts"]["failed"] == 0 and j["counts"]["pending"] == 4
    assert KEY not in json.dumps(j)


# --- control and persistence --------------------------------------------------------------------------------
def test_pause_resume_and_stop(env):
    job = env.start()
    assert env.bulk.step() == "worked"
    assert env.client.post(f"/api/ai/bulk/jobs/{job['id']}/pause").json()["status"] == "paused"
    assert env.bulk.step() == "idle" and env.job(job["id"])["counts"]["done"] == 1
    assert env.client.post(f"/api/ai/bulk/jobs/{job['id']}/pause").status_code == 409
    assert env.client.post(f"/api/ai/bulk/jobs/{job['id']}/resume").json()["status"] == "running"
    assert env.bulk.step() == "worked"
    assert env.client.post(f"/api/ai/bulk/jobs/{job['id']}/stop").json()["status"] == "stopped"
    assert env.bulk.step() == "idle" and env.job(job["id"])["counts"]["done"] == 2
    assert env.client.post(f"/api/ai/bulk/jobs/{job['id']}/retry-failed").status_code == 409
    # a new job picks up exactly the photographs that still have no draft
    new = env.start()
    assert new["counts"]["total"] == 2
    actions = {r["action"] for r in env.client.get("/api/admin/audit?limit=200").json()["entries"]}
    assert {"ai.bulk.start", "ai.bulk.pause", "ai.bulk.resume", "ai.bulk.stop"} <= actions


def test_every_photo_is_saved_immediately_so_a_restart_loses_nothing(env, settings, monkeypatch):
    job = env.start()
    env.bulk.step()
    env.bulk.step()
    with env.db() as conn:  # simulate a crash while photo 3 was in flight
        conn.execute("UPDATE ai_job_items SET status='running' WHERE job_id=? AND status='pending'"
                     " AND position=2", (job["id"],))
        conn.commit()
    calls_before = len(env.fake.calls)
    # a brand-new server process on the same database
    app2 = create_app(settings)
    app2.state.gemini_client_factory = env.fake.factory
    with TestClient(app2):
        b2 = app2.state.bulk
        b2._clock, b2._sleep = env.clock.now, env.clock.sleep
        with closing_conn(settings.db_path) as conn:
            st = {r["position"]: r["status"] for r in conn.execute("SELECT * FROM ai_job_items WHERE job_id=?", (job["id"],))}
            jstatus = conn.execute("SELECT status FROM ai_jobs WHERE id=?", (job["id"],)).fetchone()["status"]
        assert st == {0: "done", 1: "done", 2: "pending", 3: "pending"} and jstatus == "running"
        b2.run_until_idle()
        with closing_conn(settings.db_path) as conn:
            assert conn.execute("SELECT status FROM ai_jobs WHERE id=?", (job["id"],)).fetchone()["status"] == "completed"
    assert len(env.fake.calls) == calls_before + 2  # only the two unfinished photos were sent again


def test_without_autoresume_a_restarted_job_waits_for_resume(env, settings):
    job = env.start()
    env.bulk.step()
    s2 = dataclasses.replace(settings, bulk_autoresume=False)
    app2 = create_app(s2)
    with TestClient(app2):
        with closing_conn(settings.db_path) as conn:
            j = conn.execute("SELECT status, pause_reason FROM ai_jobs WHERE id=?", (job["id"],)).fetchone()
        assert j["status"] == "paused" and "restarted" in j["pause_reason"]
        assert app2.state.bulk.step() == "idle"


def test_the_background_worker_finishes_a_job_without_any_browser(settings, monkeypatch):
    """No client polls or keeps the page open: the server-side thread does all the work."""
    monkeypatch.setenv("GEMINI_API_KEY", KEY)
    s = dataclasses.replace(settings, bulk_worker=True)
    app = create_app(s)
    fake = FakeGemini()
    app.state.gemini_client_factory = fake.factory
    with TestClient(app) as c:
        add_user(s, "tester", "admin")
        sign_in(c, "tester")
        assert c.post("/api/import", json={"folder": str(s.default_photo_dir), "recursive": True}).status_code == 200
        r = c.post("/api/ai/bulk/jobs", json={"model": "gemini-3.5-flash-lite", "confirm_external": True, "rpm": 600})
        assert r.status_code == 201
        job_id = r.json()["id"]
        # From here on nothing talks to the API: the server-side thread does all the work. The progress is
        # read straight from the database, like a page reload after reopening the browser would.
        deadline = time.time() + 30
        with closing_conn(s.db_path) as conn:
            while time.time() < deadline:
                st = conn.execute("SELECT status FROM ai_jobs WHERE id=?", (job_id,)).fetchone()["status"]
                if st == "completed":
                    break
                time.sleep(0.3)
        assert st == "completed" and len(fake.calls) == 4
        done = c.get(f"/api/ai/bulk/jobs/{job_id}").json()
        assert done["counts"]["done"] == 4 and all(
            c.get(f"/api/photos/{p['id']}/annotation").json()["status"] == "in_progress"
            for p in c.get("/api/photos").json())


# --- local model ----------------------------------------------------------------------------------------------
class FakeLocal:
    name = "qwen3_5_4b_local"

    def __init__(self):
        self.calls = 0

    def is_available(self):
        return True

    def cache_key(self, sha, options=None):
        return f"local-{sha}"

    def predict(self, path, ctx=None, options=None):
        self.calls += 1
        return PredictionOutput(model="Qwen3.5-4B Q4_K_M", fields=parse_extraction(json.dumps(GOOD)),
                                raw_response=json.dumps(GOOD), prompt_version="tombstone-extract-v1")


def test_local_model_jobs_need_no_key_no_confirmation_and_no_quota(env):
    local = FakeLocal()
    env.bulk.local = local
    res = env.user("rana", "researcher")
    r = res.post("/api/ai/bulk/jobs", json={"model": "qwen3_5_4b_local", "limit": 2})
    assert r.status_code == 201, r.text
    env.bulk.run_until_idle()
    j = env.job(r.json()["id"])
    assert j["kind"] == "local" and j["counts"]["done"] == 2 and local.calls == 2 and env.fake.calls == []
    a = env.annotation(env.photos[0])
    assert a["status"] == "in_progress" and a["annotator"] == "AI draft (Qwen3.5-4B Q4_K_M)"
    assert j["usage"]["job_requests"] == 0  # nothing went to an external service


def test_pausing_a_local_job_cancels_the_generation_and_requeues_the_photo(env):
    from app.predictions.llama_server import Cancelled

    class Slow(FakeLocal):
        def predict(self, path, ctx=None, options=None):
            raise Cancelled()

    env.bulk.local = Slow()
    r = env.client.post("/api/ai/bulk/jobs", json={"model": "qwen3_5_4b_local", "limit": 1})
    env.bulk.step()
    j = env.job(r.json()["id"])
    assert j["counts"]["pending"] == 1 and j["counts"]["failed"] == 0 and env.annotation(env.photos[0])["status"] == "pending"


# --- isolation from reference data ----------------------------------------------------------------------------
def test_bulk_ai_code_never_reads_the_reference_data_tables():
    app = Path(__file__).resolve().parents[1] / "app"
    for path in (app / "services" / "ai_bulk.py", app / "predictions" / "gemini.py", app / "routers" / "ai_bulk.py"):
        text = path.read_text(encoding="utf-8")
        for table in ("legacy_fields", "legacy_records", "legacy_reviews", "legacy_batches"):
            assert table not in text, f"{path.name} touches {table}"


def test_pacific_day_boundaries_follow_daylight_saving_time():
    from datetime import datetime, timezone

    # 2026-12-01 07:59 UTC = 23:59 PST (UTC-8): the quota day is still Nov 30; one minute later it is Dec 1.
    t = datetime(2026, 12, 1, 7, 59, tzinfo=timezone.utc).timestamp()
    assert pacific_day(t) == "2026-11-30" and pacific_day(t + 60) == "2026-12-01"
    assert next_reset(t) == t + 60
    # 2026-07-01 06:59 UTC = 23:59 PDT (UTC-7)
    s = datetime(2026, 7, 1, 6, 59, tzinfo=timezone.utc).timestamp()
    assert pacific_day(s) == "2026-06-30" and next_reset(s) == s + 60


# --- schema ---------------------------------------------------------------------------------------------------
def test_migration_v6_to_v7_is_additive_and_ai_drafts_are_append_only(tmp_path):
    import sqlite3

    db = tmp_path / "data" / "tombstone_studio.db"
    db.parent.mkdir()
    init_db(db)
    con = sqlite3.connect(db)
    for t in ("ai_drafts", "ai_usage", "ai_job_items", "ai_jobs"):
        con.execute(f"DROP TABLE {t}")
    con.execute("UPDATE meta SET value='6' WHERE key='schema_version'")
    con.execute(
        "INSERT INTO photos(id, sha256, file_name, original_path, source_folder, relative_path, file_size, format,"
        f" sort_key, imported_at) VALUES (1, '{'e' * 64}', '1.jpg', 'C:/x/1.jpg', 'C:/x', '1.jpg', 10, 'JPEG', 'k', 't')")
    con.execute("INSERT INTO annotations(photo_id, status, version, created_at, updated_at, annotator)"
                " VALUES (1, 'verified', 7, 't', 't', 'someone')")
    con.commit()
    con.close()
    init_db(db)
    c = connect(db)
    assert c.execute("SELECT value FROM meta WHERE key='schema_version'").fetchone()[0] == "7"
    assert c.execute("SELECT status, version, annotator FROM annotations").fetchone()[:] == ("verified", 7, "someone")
    assert {r[0] for r in c.execute("SELECT name FROM sqlite_master WHERE type='table'")} >= {
        "ai_jobs", "ai_job_items", "ai_usage", "ai_drafts"}
    assert list((db.parent / "backups").glob("tombstone_studio_v6_*.db"))
    c.execute("INSERT INTO predictions(id, photo_id, provider, model, created_at) VALUES (1, 1, 'gemini', 'm', 't')")
    c.execute("INSERT INTO ai_drafts(photo_id, prediction_id, provider, model, fields_json, applied_json,"
              " annotation_version, created_at) VALUES (1, 1, 'gemini', 'm', '[]', '{}', 1, 't')")
    for stmt in ("UPDATE ai_drafts SET model='x'", "DELETE FROM ai_drafts"):
        with pytest.raises(sqlite3.IntegrityError, match="append-only"):
            c.execute(stmt)
    # only one job may be active at a time (database-level guarantee)
    c.execute("INSERT INTO ai_jobs(model, provider, status, created_at, created_by, updated_at)"
              " VALUES ('m','p','running','t','u','t')")
    with pytest.raises(sqlite3.IntegrityError):
        c.execute("INSERT INTO ai_jobs(model, provider, status, created_at, created_by, updated_at)"
                  " VALUES ('m','p','paused','t','u','t')")
    c.close()
