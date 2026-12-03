"""Bulk AI transcription: a persistent background job that drafts annotations with Gemini or the local model.

What it does, and what it never does
------------------------------------
* A job is a list of photos fixed when it is started (``ai_jobs`` / ``ai_job_items``). Every state change
  is committed, so a closed browser, a stopped server or a rebooted computer loses at most the photo that
  was in flight. After a restart the job resumes (or waits for *Resume*, see ``bulk_autoresume``).
* The result of every request is stored untouched in ``predictions`` (raw answer, model, parameters,
  tokens). A *draft* is then written into the annotation through the normal save path, in the same
  transaction as an ``ai_drafts`` provenance row, as **In progress**. Nothing here can verify anything.
* A photo is drafted only if its annotation is completely empty (``pending``, every field unset, no notes).
  Verified or human-edited annotations are never touched, nor photos assigned to anyone, nor any photo that
  a benchmark protects (benchmark photos, same-grave groups, catalogue siblings), nor photos that already
  have a draft. These checks run when the job is created, again right before each request and again
  inside the write transaction (with the optimistic version check).
* Only pixels are sent to Gemini (see ``predictions/gemini.py``). No file name, reference data, legacy value
  or existing annotation is part of any request.
* Free-tier limits are enforced here: requests per minute (sliding window + even spacing) and requests per
  day (Pacific-time days, like Google). Every attempt is written to the ``ai_usage`` ledger. A daily 429 or an
  exhausted budget puts the job into ``quota_wait`` until the next reset; billing is never enabled.
"""
from __future__ import annotations

import json
import logging
import math
import sqlite3
import threading
import time
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

from pydantic import ValidationError

from ..config import Settings
from ..db import BULK_JOB_ACTIVE, TEXT_FIELDS, closing_conn
from ..predictions.base import InferenceContext, PredictionFailed, PredictionOutput, ProviderUnavailable
from ..predictions.extraction import PROMPT_VERSION
from ..predictions.gemini import GEMINI_MODELS, GeminiError, GeminiTranscriber, find_api_key
from ..predictions.llama_server import Cancelled, EngineError
from ..predictions.registry import cached_prediction, store_prediction
from ..schemas import AnnotationFields
from . import annotations as ann_svc
from .auth import Principal
from .imaging import ImageDecodeError

log = logging.getLogger(__name__)

PACIFIC = ZoneInfo("America/Los_Angeles")
LOCAL_MODEL = "qwen3_5_4b_local"
MAX_ATTEMPTS = 3  # requests per photo (initial + retries for transient errors)
BACKOFF_SECONDS = (5, 20, 60)
SAFE_SPACING = 0.3  # extra seconds between requests on top of 60 / rpm

SKIP_REASONS = {
    "protected": "Benchmark protection (benchmark photo, same grave or catalogue sibling)",
    "verified": "Already verified",
    "assigned": "Assigned to a person",
    "drafted": "Already has an AI draft",
    "human_content": "Already has entered values",
    "file_missing": "Original file not found",
    "changed": "Changed while the job was running",
}
STATUS_LABELS = {
    "running": "Running", "paused": "Paused", "quota_wait": "Waiting for the daily quota to reset",
    "stopped": "Stopped", "completed": "Completed",
}


class BulkError(Exception):
    def __init__(self, status: int, message: str, **extra):
        super().__init__(message)
        self.status = status
        self.extra = extra


# --- time ------------------------------------------------------------------------------------------
def pacific_day(ts: float) -> str:
    return datetime.fromtimestamp(ts, PACIFIC).strftime("%Y-%m-%d")


def next_reset(ts: float) -> float:
    """Epoch seconds of the next midnight in Pacific time (when Gemini daily quotas reset)."""
    d = datetime.fromtimestamp(ts, PACIFIC)
    return (d + timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0).timestamp()


def iso(ts: float) -> str:
    return datetime.fromtimestamp(ts, timezone.utc).isoformat(timespec="seconds")


def parse_iso(s: str | None) -> float | None:
    return datetime.fromisoformat(s).timestamp() if s else None


# --- eligibility -----------------------------------------------------------------------------------
def _pristine(row: sqlite3.Row) -> bool:
    """True when the annotation holds nothing a person (or an earlier draft) entered."""
    if row["status"] != "pending" or row["language"] != "unset" or (row["notes"] or ""):
        return False
    if (row["additional_dates"] or "[]").strip() not in ("[]", ""):
        return False
    return all(row[f"{f}_state"] == "unset" and not row[f] for f in TEXT_FIELDS)


def survey(conn: sqlite3.Connection) -> dict:
    """Which photos a bulk job may draft, and why the others are skipped. Read-only."""
    from .legacy import protected_photos  # local import: avoids an import cycle

    protected = protected_photos(conn)
    assigned = {r[0] for r in conn.execute(
        "SELECT DISTINCT photo_id FROM assignments WHERE status IN ('assigned','in_progress','submitted','returned')")}
    drafted = {r[0] for r in conn.execute("SELECT DISTINCT photo_id FROM ai_drafts")}
    rows = conn.execute(
        "SELECT p.id, p.original_path, a.* FROM photos p JOIN annotations a ON a.photo_id = p.id"
        " ORDER BY p.sort_key, p.id"
    ).fetchall()
    eligible: list[int] = []
    skipped: dict[str, int] = {}
    for r in rows:
        why = _why_not(r, protected, assigned, drafted)
        if why:
            skipped[why] = skipped.get(why, 0) + 1
        else:
            eligible.append(r["id"])
    return {
        "photos": len(rows),
        "eligible": eligible,
        "skipped": {k: {"count": v, "label": SKIP_REASONS[k]} for k, v in skipped.items()},
    }


def _why_not(row: sqlite3.Row, protected, assigned, drafted) -> str | None:
    pid = row["id"]
    if pid in protected:
        return "protected"
    if row["status"] == "verified":
        return "verified"
    if pid in assigned:
        return "assigned"
    if pid in drafted:
        return "drafted"
    if not _pristine(row):
        return "human_content"
    if not Path(row["original_path"]).is_file():
        return "file_missing"
    return None


def classify(conn: sqlite3.Connection, photo_id: int) -> str | None:
    """Fresh single-photo version of the same rules (run right before a request and inside the write)."""
    from .legacy import protected_photos

    row = conn.execute(
        "SELECT p.id, p.original_path, a.* FROM photos p JOIN annotations a ON a.photo_id = p.id WHERE p.id=?",
        (photo_id,)).fetchone()
    if row is None:
        return "file_missing"
    assigned = {r[0] for r in conn.execute(
        "SELECT photo_id FROM assignments WHERE photo_id=? AND status IN"
        " ('assigned','in_progress','submitted','returned')", (photo_id,))}
    drafted = {r[0] for r in conn.execute("SELECT photo_id FROM ai_drafts WHERE photo_id=?", (photo_id,))}
    return _why_not(row, protected_photos(conn), assigned, drafted)


# --- writing a draft -------------------------------------------------------------------------------
def build_fields(pf: dict) -> tuple[AnnotationFields, list[str]]:
    """Shape a parsed extraction like annotation fields. Values are copied, never altered or completed."""

    def text(key: str) -> dict:
        f = pf.get(key) or {}
        return {"value": f.get("value") or "", "state": f.get("state") or "unreadable"}

    def date(key: str) -> dict:
        f = pf.get(key) or {}
        return {**text(key), "calendar": f.get("calendar") or "unknown"}

    used = {f[key]["source"] for key in ("birth_date", "death_date") if (f := pf).get(key) and f[key].get("source")}
    extra = []
    for i, d in enumerate(pf.get("dates") or []):
        if f"dates[{i}]" in used:
            continue
        extra.append({"role": d.get("role") or "other", "calendar": d.get("calendar") or "unknown",
                      "value": d.get("value") or "", "state": d.get("state") or "unreadable"})
    fields = AnnotationFields.model_validate({
        "language": (pf.get("language") or {}).get("value") or "unknown",
        "full_name": text("full_name"),
        "birth_date": date("birth_date"),
        "death_date": date("death_date"),
        "inscription": text("inscription"),
        "additional_dates": extra[:12],
    })
    populated = ["language", "full_name", "birth_date", "death_date", "inscription"]
    if fields.additional_dates:
        populated.append("additional_dates")
    return fields, populated


def apply_draft(conn: sqlite3.Connection, photo_id: int, prediction_id: int, job_id: int | None,
                provider: str, model: str, pf: dict) -> tuple[bool, str | None]:
    """Write the draft into the annotation (In progress) and its provenance, in one transaction.

    Returns (written, reason_if_not). Never overwrites anything: it re-checks eligibility and uses the
    optimistic version check, so a person who started typing a moment ago always wins."""
    why = classify(conn, photo_id)
    if why:
        return False, why
    try:
        fields, populated = build_fields(pf)
    except ValidationError as exc:
        return False, f"invalid: {exc.errors()[0].get('msg', 'invalid draft')}"
    current = ann_svc.get_annotation(conn, photo_id)
    try:
        annotation = ann_svc.save_annotation(conn, photo_id, fields, current.version, f"AI draft ({model})",
                                             action="ai_draft", commit=False)
        conn.execute(
            "INSERT INTO ai_drafts(photo_id, prediction_id, job_id, provider, model, prompt_version, fields_json,"
            " applied_json, warnings_json, annotation_version, created_at) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
            (photo_id, prediction_id, job_id, provider, model, PROMPT_VERSION,
             json.dumps(populated), json.dumps(fields.model_dump(mode="json"), ensure_ascii=False),
             json.dumps(pf.get("warnings") or [], ensure_ascii=False), annotation.version, iso(time.time())),
        )
        conn.commit()
    except ann_svc.VersionConflict:
        conn.rollback()
        return False, "changed"
    except Exception:
        conn.rollback()
        raise
    return True, None


def ai_draft_info(conn: sqlite3.Connection, photo_id: int) -> dict | None:
    r = conn.execute("SELECT * FROM ai_drafts WHERE photo_id=? ORDER BY id DESC LIMIT 1", (photo_id,)).fetchone()
    if r is None:
        return None
    return {
        "model": r["model"], "provider": r["provider"], "created_at": r["created_at"],
        "fields": json.loads(r["fields_json"]), "prediction_id": r["prediction_id"],
        "warnings": json.loads(r["warnings_json"] or "[]"),
    }


def drafted_fields(conn: sqlite3.Connection) -> dict[int, set[str]]:
    """photo id -> fields that were written by an AI draft (for ``ai_assisted_fields`` in exports)."""
    out: dict[int, set[str]] = {}
    for r in conn.execute("SELECT photo_id, fields_json FROM ai_drafts"):
        out.setdefault(r["photo_id"], set()).update(json.loads(r["fields_json"]))
    return out


# --- usage ledger ----------------------------------------------------------------------------------
def usage_today(conn: sqlite3.Connection, model: str, now: float) -> int:
    return conn.execute("SELECT COUNT(*) FROM ai_usage WHERE model=? AND day=?", (model, pacific_day(now))).fetchone()[0]


def usage_window(conn: sqlite3.Connection, model: str, now: float) -> tuple[int, float | None, float | None]:
    """(requests in the last 60 s, oldest of them, most recent)."""
    r = conn.execute(
        "SELECT COUNT(*), MIN(requested_at), MAX(requested_at) FROM ai_usage WHERE model=? AND requested_at > ?",
        (model, now - 60)).fetchone()
    return r[0], r[1], r[2]


@dataclass
class _Limits:
    rpm: int
    rpd: int


# --- the manager -----------------------------------------------------------------------------------
class BulkTranscription:
    def __init__(self, settings: Settings, *, local_provider=None, inference=None, client_factory=None,
                 clock=time.time, sleeper=time.sleep):
        self.settings = settings
        self.local = local_provider
        self.inference = inference  # InferenceJobs: a local bulk job needs the engine to itself
        self._client_factory = client_factory
        self._clock = clock
        self._sleep = sleeper
        self._gemini: dict[str, GeminiTranscriber] = {}
        self._wake = threading.Event()
        self._halt = threading.Event()
        self._cancel = threading.Event()  # aborts a local generation when the job is paused or stopped
        self._thread: threading.Thread | None = None
        self._current: tuple[int, int] | None = None  # (job id, photo id) being processed

    # -- lifecycle ----------------------------------------------------------------------------------
    def start_worker(self) -> None:
        self.recover()
        if self.settings.bulk_worker and self._thread is None:
            self._thread = threading.Thread(target=self._loop, name="bulk-ai", daemon=True)
            self._thread.start()

    def shutdown(self) -> None:
        self._halt.set()
        self._cancel.set()
        self._wake.set()
        if self._thread:
            self._thread.join(timeout=5)

    def wake(self) -> None:
        self._wake.set()

    def recover(self) -> None:
        """After a restart: photos that were in flight go back to the queue; the job resumes or waits."""
        with closing_conn(self.settings.db_path) as conn:
            conn.execute("UPDATE ai_job_items SET status='pending', started_at=NULL WHERE status='running'")
            job = self._active(conn)
            if job is not None and job["status"] == "running" and not self.settings.bulk_autoresume:
                conn.execute("UPDATE ai_jobs SET status='paused', pause_reason=?, updated_at=? WHERE id=?",
                             ("The server was restarted. Press Resume to continue.", iso(self._clock()), job["id"]))
            conn.commit()

    def _loop(self) -> None:
        while not self._halt.is_set():
            try:
                result = self.step()
            except Exception:  # noqa: BLE001 - the worker must never die
                log.exception("Bulk AI worker error")
                result = "error"
            if result == "worked":
                continue
            self._wake.wait(5.0 if result == "error" else 2.0)
            self._wake.clear()

    # -- models -------------------------------------------------------------------------------------
    def _transcriber(self, model: str) -> GeminiTranscriber:
        if model not in self._gemini:
            self._gemini[model] = GeminiTranscriber(self.settings, model, self._client_factory)
        return self._gemini[model]

    def models(self, conn: sqlite3.Connection) -> list[dict]:
        now = self._clock()
        key, source = find_api_key(self.settings)
        out = []
        for mid, meta in GEMINI_MODELS.items():
            out.append({
                "id": mid, "label": meta["label"], "kind": "cloud", "available": key is not None,
                "rpm": meta["rpm"], "rpd": meta["rpd"],
                "requests_today": usage_today(conn, mid, now),
                "unavailable_reason": None if key else "No Gemini API key is configured.",
            })
        local_ok = bool(self.local and self.local.is_available())
        out.append({
            "id": LOCAL_MODEL, "label": "Qwen3.5-4B Local", "kind": "local", "available": local_ok,
            "rpm": None, "rpd": None, "requests_today": None,
            "unavailable_reason": None if local_ok else "The local model is not installed (see AI models).",
        })
        return out

    def key_status(self) -> dict:
        key, source = find_api_key(self.settings)
        return {"configured": key is not None, "source": source}

    # -- queries ------------------------------------------------------------------------------------
    def _active(self, conn: sqlite3.Connection) -> sqlite3.Row | None:
        marks = ",".join("?" * len(BULK_JOB_ACTIVE))
        return conn.execute(f"SELECT * FROM ai_jobs WHERE status IN ({marks}) LIMIT 1", BULK_JOB_ACTIVE).fetchone()

    def _limits(self, job: sqlite3.Row) -> _Limits:
        o = json.loads(job["options_json"] or "{}")
        meta = GEMINI_MODELS.get(job["model"], {})
        return _Limits(int(o.get("rpm") or meta.get("rpm") or 0), int(o.get("rpd") or meta.get("rpd") or 0))

    def current_job_id(self, conn: sqlite3.Connection) -> int | None:
        job = self._active(conn)
        if job is not None:
            return job["id"]
        r = conn.execute("SELECT id FROM ai_jobs ORDER BY id DESC LIMIT 1").fetchone()
        return r["id"] if r else None

    def job_public(self, conn: sqlite3.Connection, job_id: int) -> dict | None:
        job = conn.execute("SELECT * FROM ai_jobs WHERE id=?", (job_id,)).fetchone()
        if job is None:
            return None
        now = self._clock()
        counts = {s: 0 for s in ("pending", "running", "done", "failed", "skipped")}
        for r in conn.execute("SELECT status, COUNT(*) n FROM ai_job_items WHERE job_id=? GROUP BY status", (job_id,)):
            counts[r["status"]] = r["n"]
        total = sum(counts.values())
        cloud = job["model"] in GEMINI_MODELS
        lim = self._limits(job)
        usage = {"job_requests": 0, "prompt_tokens": 0, "output_tokens": 0}
        r = conn.execute("SELECT COUNT(*), COALESCE(SUM(prompt_tokens),0), COALESCE(SUM(output_tokens),0)"
                         " FROM ai_usage WHERE job_id=?", (job_id,)).fetchone()
        usage.update(job_requests=r[0], prompt_tokens=r[1], output_tokens=r[2])
        if cloud:
            n_min, _, _ = usage_window(conn, job["model"], now)
            used = usage_today(conn, job["model"], now)
            usage.update(requests_today=used, rpd=lim.rpd, requests_last_minute=n_min, rpm=lim.rpm,
                         quota_left_today=max(0, lim.rpd - used), resets_at=iso(next_reset(now)))
        # time estimate: mean time per processed photo (including rate-limit waits) x photos left
        durs = [
            parse_iso(x["finished_at"]) - parse_iso(x["started_at"])
            for x in conn.execute("SELECT started_at, finished_at FROM ai_job_items WHERE job_id=? AND status IN"
                                  " ('done','failed') AND started_at IS NOT NULL AND finished_at IS NOT NULL", (job_id,))
        ]
        avg = (sum(durs) / len(durs)) if durs else (60 / lim.rpm if cloud and lim.rpm else None)
        left = counts["pending"] + counts["running"]
        eta = extra_days = None
        if avg is not None and job["status"] in BULK_JOB_ACTIVE:
            today = min(left, usage["quota_left_today"]) if cloud else left
            eta = round(today * avg)
            extra_days = math.ceil((left - today) / lim.rpd) if cloud and lim.rpd and left > today else 0
        active = job["active_seconds"] + (0 if self._current is None or self._current[0] != job_id else 0)
        recent = [
            {"photo_id": x["photo_id"], "status": x["status"], "reason": x["reason"], "error_kind": x["error_kind"],
             "error": x["error"], "finished_at": x["finished_at"]}
            for x in conn.execute("SELECT * FROM ai_job_items WHERE job_id=? AND status IN ('done','failed','skipped')"
                                  " ORDER BY finished_at DESC, id DESC LIMIT 15", (job_id,))
        ]
        failed = [
            {"photo_id": x["photo_id"], "error_kind": x["error_kind"], "error": x["error"], "attempts": x["attempts"]}
            for x in conn.execute("SELECT * FROM ai_job_items WHERE job_id=? AND status='failed' ORDER BY id LIMIT 200",
                                  (job_id,))
        ]
        skipped: dict[str, int] = {}
        for x in conn.execute("SELECT reason, COUNT(*) n FROM ai_job_items WHERE job_id=? AND status='skipped'"
                              " GROUP BY reason", (job_id,)):
            skipped[x["reason"] or "other"] = x["n"]
        options = json.loads(job["options_json"] or "{}")
        label = GEMINI_MODELS.get(job["model"], {}).get("label", "Qwen3.5-4B Local")
        return {
            "id": job["id"], "model": job["model"], "model_label": label, "kind": "cloud" if cloud else "local",
            "status": job["status"], "status_label": STATUS_LABELS[job["status"]],
            "pause_reason": job["pause_reason"], "resume_at": job["resume_at"], "last_error": job["last_error"],
            "created_at": job["created_at"], "created_by": job["created_by"], "started_at": job["started_at"],
            "finished_at": job["finished_at"], "elapsed_seconds": round(active),
            "options": options, "counts": {**counts, "total": total, "processed": counts["done"] + counts["failed"]},
            "eta_seconds": eta, "extra_days": extra_days, "usage": usage,
            "current_photo_id": self._current[1] if self._current and self._current[0] == job_id else None,
            "recent": recent, "failed": failed,
            "skipped": {k: {"count": v, "label": SKIP_REASONS.get(k, k)} for k, v in skipped.items()},
        }

    def history(self, conn: sqlite3.Connection, limit: int = 10) -> list[dict]:
        return [
            {"id": r["id"], "model": r["model"], "status": r["status"], "created_at": r["created_at"],
             "created_by": r["created_by"]}
            for r in conn.execute("SELECT * FROM ai_jobs ORDER BY id DESC LIMIT ?", (limit,))
        ]

    # -- control (called by the API) -------------------------------------------------------------------
    def start(self, user: Principal, model: str, *, confirm_external: bool, rpm: int | None = None,
              rpd: int | None = None, limit: int | None = None) -> int:
        cloud = model in GEMINI_MODELS
        if not cloud and model != LOCAL_MODEL:
            raise BulkError(422, f"Unknown model '{model}'.")
        if cloud and not user.is_admin:
            raise BulkError(403, "Only an administrator may send photographs to an external service.")
        if cloud and not confirm_external:
            raise BulkError(422, "Confirm that photographs may be sent to Google (confirm_external).")
        if cloud and find_api_key(self.settings)[0] is None:
            raise BulkError(409, "No Gemini API key is configured.", needs_key=True)
        if not cloud:
            if self.local is None or not self.local.is_available():
                raise BulkError(409, "The local model is not installed.")
            if self.inference is not None and self.inference.active():
                raise BulkError(409, "A single-photo extraction is running. Wait for it to finish.")
        for name, v in (("rpm", rpm), ("rpd", rpd), ("limit", limit)):
            if v is not None and v < 1:
                raise BulkError(422, f"{name} must be at least 1.")
        with closing_conn(self.settings.db_path) as conn:
            if self._active(conn) is not None:
                raise BulkError(409, "A bulk job is already active. Stop it first.")
            ids = survey(conn)["eligible"]
            if limit:
                ids = ids[:limit]
            if not ids:
                raise BulkError(409, "No photograph is eligible: all are protected, assigned, verified or already "
                                     "have entered values or an AI draft.")
            now = iso(self._clock())
            options = {k: v for k, v in (("rpm", rpm), ("rpd", rpd), ("limit", limit)) if v}
            cur = conn.execute(
                "INSERT INTO ai_jobs(model, provider, status, options_json, created_at, created_by, started_at,"
                " updated_at) VALUES (?,?,?,?,?,?,?,?)",
                (model, "gemini" if cloud else LOCAL_MODEL, "running", json.dumps(options), now, user.username,
                 now, now))
            job_id = int(cur.lastrowid)
            conn.executemany("INSERT INTO ai_job_items(job_id, photo_id, position) VALUES (?,?,?)",
                             [(job_id, pid, i) for i, pid in enumerate(ids)])
            conn.commit()
        self.wake()
        return job_id

    def _set_status(self, job_id: int, new: str, *, only_from: tuple[str, ...], reason: str | None = None,
                    resume_at: float | None = None, error: str | None = None) -> bool:
        with closing_conn(self.settings.db_path) as conn:
            marks = ",".join("?" * len(only_from))
            now = iso(self._clock())
            cur = conn.execute(
                f"UPDATE ai_jobs SET status=?, pause_reason=?, resume_at=?, updated_at=?,"
                f" last_error=COALESCE(?, last_error),"
                f" finished_at=CASE WHEN ? IN ('stopped','completed') THEN ? ELSE finished_at END"
                f" WHERE id=? AND status IN ({marks})",
                (new, reason, iso(resume_at) if resume_at else None, now, error, new, now, job_id, *only_from))
            conn.commit()
            return cur.rowcount > 0

    def pause(self, job_id: int) -> None:
        if not self._set_status(job_id, "paused", only_from=("running", "quota_wait"), reason="Paused by an administrator."):
            raise BulkError(409, "The job is not running.")
        self._cancel.set()

    def resume(self, job_id: int) -> None:
        if not self._set_status(job_id, "running", only_from=("paused", "quota_wait")):
            raise BulkError(409, "The job is not paused.")
        self.wake()

    def stop(self, job_id: int) -> None:
        if not self._set_status(job_id, "stopped", only_from=BULK_JOB_ACTIVE):
            raise BulkError(409, "The job is already finished.")
        self._cancel.set()
        with closing_conn(self.settings.db_path) as conn:
            conn.execute("UPDATE ai_job_items SET status='pending', started_at=NULL WHERE job_id=? AND status='running'",
                         (job_id,))
            conn.commit()

    def retry_failed(self, job_id: int) -> int:
        with closing_conn(self.settings.db_path) as conn:
            job = conn.execute("SELECT * FROM ai_jobs WHERE id=?", (job_id,)).fetchone()
            if job is None:
                raise BulkError(404, "Job not found.")
            if job["status"] == "stopped":
                raise BulkError(409, "A stopped job cannot be continued. Start a new job: it picks up every photo "
                                     "that still has no draft.")
            if job["status"] == "completed" and self._active(conn) is not None:
                raise BulkError(409, "Another bulk job is active.")
            cur = conn.execute(
                "UPDATE ai_job_items SET status='pending', attempts=0, error=NULL, error_kind=NULL, reason=NULL,"
                " started_at=NULL, finished_at=NULL WHERE job_id=? AND status='failed'", (job_id,))
            n = cur.rowcount
            if n and job["status"] == "completed":
                conn.execute("UPDATE ai_jobs SET status='running', finished_at=NULL, pause_reason=NULL, updated_at=?"
                             " WHERE id=?", (iso(self._clock()), job_id))
            conn.commit()
        if n:
            self.wake()
        return n

    # -- the worker ---------------------------------------------------------------------------------
    def step(self) -> str:
        """Do one unit of work. Returns ``idle`` | ``waiting`` | ``worked``."""
        with closing_conn(self.settings.db_path) as conn:
            job = self._active(conn)
            if job is None or job["status"] == "paused":
                return "idle"
            if job["status"] == "quota_wait":
                resume = parse_iso(job["resume_at"]) or 0
                if self._clock() < resume:
                    return "waiting"
                conn.execute("UPDATE ai_jobs SET status='running', pause_reason=NULL, resume_at=NULL, updated_at=?"
                             " WHERE id=? AND status='quota_wait'", (iso(self._clock()), job["id"]))
                conn.commit()
                job = conn.execute("SELECT * FROM ai_jobs WHERE id=?", (job["id"],)).fetchone()
            item = conn.execute("SELECT * FROM ai_job_items WHERE job_id=? AND status='pending'"
                                " ORDER BY position LIMIT 1", (job["id"],)).fetchone()
            if item is None:
                self._set_status(job["id"], "completed", only_from=("running",))
                return "worked"
        t0 = self._clock()
        self._cancel.clear()
        self._current = (job["id"], item["photo_id"])
        try:
            self._process(job, item)
        finally:
            self._current = None
            with closing_conn(self.settings.db_path) as conn:
                conn.execute("UPDATE ai_jobs SET active_seconds = active_seconds + ?, updated_at=? WHERE id=?",
                             (max(0.0, self._clock() - t0), iso(self._clock()), job["id"]))
                conn.commit()
        return "worked"

    def run_until_idle(self, max_steps: int = 10_000) -> int:
        """Drive the worker synchronously (tests and scripts)."""
        n = 0
        while n < max_steps and self.step() == "worked":
            n += 1
        return n

    # -- one photo ----------------------------------------------------------------------------------
    def _job_running(self, job_id: int) -> bool:
        with closing_conn(self.settings.db_path) as conn:
            r = conn.execute("SELECT status FROM ai_jobs WHERE id=?", (job_id,)).fetchone()
        return bool(r and r["status"] == "running")

    def _wait_until(self, deadline: float, job_id: int) -> bool:
        """Sleep until ``deadline`` unless the job is paused or stopped meanwhile (False)."""
        while True:
            remaining = deadline - self._clock()
            if remaining <= 0:
                return True
            if self._halt.is_set() or not self._job_running(job_id):
                return False
            self._sleep(min(remaining, 0.5))

    def _finish_item(self, conn: sqlite3.Connection, item_id: int, status: str, *, reason: str | None = None,
                     kind: str | None = None, error: str | None = None, prediction_id: int | None = None) -> None:
        conn.execute("UPDATE ai_job_items SET status=?, reason=?, error_kind=?, error=?, prediction_id=?,"
                     " finished_at=? WHERE id=?",
                     (status, reason, kind, error, prediction_id, iso(self._clock()), item_id))
        conn.commit()

    def _requeue(self, conn: sqlite3.Connection, item_id: int) -> None:
        conn.execute("UPDATE ai_job_items SET status='pending', started_at=NULL,"
                     " attempts=MAX(attempts-1,0) WHERE id=?", (item_id,))
        conn.commit()

    def _process(self, job: sqlite3.Row, item: sqlite3.Row) -> None:
        job_id, pid = job["id"], item["photo_id"]
        cloud = job["model"] in GEMINI_MODELS
        with closing_conn(self.settings.db_path) as conn:
            conn.execute("UPDATE ai_job_items SET status='running', attempts=attempts+1, started_at=? WHERE id=?",
                         (iso(self._clock()), item["id"]))
            conn.commit()
            why = classify(conn, pid)
            if why:  # state changed since the job was created: never touch it, never send it
                self._finish_item(conn, item["id"], "skipped", reason=why)
                return
            photo = conn.execute("SELECT original_path, sha256 FROM photos WHERE id=?", (pid,)).fetchone()
            provider = self._transcriber(job["model"]) if cloud else self.local
            key = provider.cache_key(photo["sha256"]) if cloud else provider.cache_key(photo["sha256"], {})
            hit = cached_prediction(conn, pid, key) if key else None
            if hit:  # an identical earlier request exists: reuse it, send nothing
                row = conn.execute("SELECT fields_json FROM predictions WHERE id=?", (hit,)).fetchone()
                self._apply(conn, job, item, hit, json.loads(row["fields_json"]), job["provider"], job["model"])
                return
            if cloud:
                self._run_cloud(conn, job, item, photo, provider, key)
            else:
                self._run_local(conn, job, item, photo, provider, key)

    def _apply(self, conn, job, item, prediction_id: int, fields: dict, provider: str, model: str) -> None:
        written, why = apply_draft(conn, item["photo_id"], prediction_id, job["id"], provider, model, fields)
        if written:
            self._finish_item(conn, item["id"], "done", prediction_id=prediction_id)
        else:
            self._finish_item(conn, item["id"], "skipped", reason=why, prediction_id=prediction_id)

    # cloud ------------------------------------------------------------------------------------------
    def _gate(self, conn, job) -> tuple[str, float] | None:
        """Wait for a free request slot. None = go; ("quota", t) = daily budget used up until t;
        ("stop", 0) = the job was paused or stopped while waiting."""
        lim = self._limits(job)
        model = job["model"]
        while True:
            now = self._clock()
            if lim.rpd and usage_today(conn, model, now) >= lim.rpd:
                return "quota", next_reset(now)
            wait_until = now
            if lim.rpm:
                n, oldest, newest = usage_window(conn, model, now)
                if newest is not None:
                    wait_until = max(wait_until, newest + 60 / lim.rpm + SAFE_SPACING)
                if n >= lim.rpm and oldest is not None:
                    wait_until = max(wait_until, oldest + 60 + SAFE_SPACING)
            if wait_until <= now:
                return None
            if not self._wait_until(wait_until, job["id"]):
                return "stop", 0

    def _ledger(self, conn, job, pid: int, started: float, outcome: str, status: int | None = None,
                out: PredictionOutput | None = None) -> None:
        st = (out.stats if out else None) or {}
        conn.execute(
            "INSERT INTO ai_usage(model, job_id, photo_id, requested_at, day, outcome, http_status, prompt_tokens,"
            " output_tokens, seconds) VALUES (?,?,?,?,?,?,?,?,?,?)",
            (job["model"], job["id"], pid, started, pacific_day(started), outcome, status,
             st.get("prompt_tokens"), st.get("output_tokens"), round(self._clock() - started, 2)))
        conn.commit()

    def _run_cloud(self, conn, job, item, photo, tr: GeminiTranscriber, key: str) -> None:
        pid = item["photo_id"]
        if find_api_key(self.settings)[0] is None:
            self._requeue(conn, item["id"])
            self._set_status(job["id"], "paused", only_from=("running",), reason="The Gemini API key is missing.",
                             error="No Gemini API key is configured.")
            return
        for attempt in range(1, MAX_ATTEMPTS + 1):
            gate = self._gate(conn, job)
            if gate is not None:
                self._requeue(conn, item["id"])
                if gate[0] == "quota":
                    self._set_status(job["id"], "quota_wait", only_from=("running",), resume_at=gate[1],
                                     reason="The daily request quota is used up. The job resumes after the reset.")
                return
            started = self._clock()
            try:
                out = tr.predict(Path(photo["original_path"]))
            except ImageDecodeError as exc:
                self._ledger(conn, job, pid, started, "not_sent")
                self._finish_item(conn, item["id"], "failed", kind="image", error=f"The photo could not be decoded: {exc}")
                return
            except GeminiError as exc:
                self._ledger(conn, job, pid, started, exc.kind, exc.status, exc.output)
                if exc.kind == "quota_day":
                    self._requeue(conn, item["id"])
                    self._set_status(job["id"], "quota_wait", only_from=("running",), resume_at=next_reset(self._clock()),
                                     reason="Google reports the daily quota as used up. The job resumes after the reset.",
                                     error=str(exc))
                    return
                if exc.kind == "quota_minute":
                    if attempt >= MAX_ATTEMPTS:
                        self._requeue(conn, item["id"])
                        self._set_status(job["id"], "quota_wait", only_from=("running",),
                                         resume_at=self._clock() + 900,
                                         reason="The per-minute limit keeps being hit. The job tries again in 15 minutes.",
                                         error=str(exc))
                        return
                    if not self._wait_until(self._clock() + min(120.0, max(5.0, (exc.retry_after or 60) + 2)), job["id"]):
                        self._requeue(conn, item["id"])
                        return
                    continue
                if exc.kind == "transient":
                    if attempt >= MAX_ATTEMPTS:
                        self._finish_item(conn, item["id"], "failed", kind="transient",
                                          error=f"Temporary error after {attempt} attempts: {exc}")
                        return
                    if not self._wait_until(self._clock() + BACKOFF_SECONDS[attempt - 1], job["id"]):
                        self._requeue(conn, item["id"])
                        return
                    continue
                if exc.kind in ("auth", "model"):
                    self._requeue(conn, item["id"])
                    self._set_status(job["id"], "paused", only_from=("running",), error=str(exc),
                                     reason="Gemini rejected the key." if exc.kind == "auth"
                                     else "Gemini does not know this model ID.")
                    return
                # blocked / parse / request: keep what the model said, never apply it
                pred_id = None
                if exc.output is not None:
                    pred_id = store_prediction(conn, pid, "gemini", exc.output, iso(self._clock()),
                                               image_sha256=photo["sha256"], error=str(exc))
                self._finish_item(conn, item["id"], "failed", kind=exc.kind, error=str(exc), prediction_id=pred_id)
                return
            self._ledger(conn, job, pid, started, "ok", 200, out)
            pred_id = store_prediction(conn, pid, "gemini", out, iso(self._clock()), image_sha256=photo["sha256"],
                                       cache_key=key)
            self._apply(conn, job, item, pred_id, out.fields, "gemini", job["model"])
            return

    # local ------------------------------------------------------------------------------------------
    def _run_local(self, conn, job, item, photo, provider, key: str) -> None:
        pid = item["photo_id"]
        ctx = InferenceContext(cancel=self._cancel)
        try:
            out = provider.predict(Path(photo["original_path"]), ctx, {})
        except Cancelled:
            self._requeue(conn, item["id"])
            return
        except PredictionFailed as exc:
            pred_id = None
            if exc.output is not None:
                pred_id = store_prediction(conn, pid, provider.name, exc.output, iso(self._clock()),
                                           image_sha256=photo["sha256"], error=str(exc))
            self._finish_item(conn, item["id"], "failed", kind="parse", error=str(exc), prediction_id=pred_id)
            return
        except (EngineError, ProviderUnavailable) as exc:
            self._requeue(conn, item["id"])
            self._set_status(job["id"], "paused", only_from=("running",), error=str(exc),
                             reason="The local model could not run (see the message).")
            return
        except ImageDecodeError as exc:
            self._finish_item(conn, item["id"], "failed", kind="image", error=f"The photo could not be decoded: {exc}")
            return
        pred_id = store_prediction(conn, pid, provider.name, out, iso(self._clock()), image_sha256=photo["sha256"],
                                   cache_key=key)
        if self._cancel.is_set() and not self._job_running(job["id"]):
            pass  # finished just as it was paused: keep the result, it is already stored
        self._apply(conn, job, item, pred_id, out.fields, provider.name, out.model)
