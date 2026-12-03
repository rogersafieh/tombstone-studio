"""Background AI extraction jobs.

One worker thread runs one inference at a time (a 4B model on a laptop CPU uses all cores),
so the API stays responsive. Jobs report phases and progress, can be cancelled at any point,
and results are cached in ``predictions`` keyed by image + model + prompt + parameters.

Results are written to ``predictions`` only. Nothing here touches ``annotations``.
"""
from __future__ import annotations

import logging
import queue
import threading
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path

from ..config import Settings
from ..db import closing_conn
from ..predictions import InferenceContext, PredictionFailed, PredictionOutput, ProviderUnavailable
from ..predictions.llama_server import Cancelled, EngineError
from ..predictions.registry import ProviderRegistry, cached_prediction, store_prediction
from .imaging import ImageDecodeError
from .importer import now_iso

log = logging.getLogger(__name__)

PHASE_LABELS = {
    "queued": "Waiting for the previous extraction to finish",
    "loading_model": "Loading the model into memory",
    "preparing_image": "Preparing the image",
    "reading_image": "Reading the image",
    "generating": "Writing the transcription",
    "done": "Done",
    "cached": "Loaded from cache",
    "cancelled": "Cancelled",
    "error": "Failed",
}

TERMINAL = {"done", "error", "cancelled"}


@dataclass
class Job:
    photo_id: int
    provider: str
    options: dict
    id: str = field(default_factory=lambda: uuid.uuid4().hex[:12])
    status: str = "queued"  # queued | running | done | error | cancelled
    phase: str = "queued"
    created_at: float = field(default_factory=time.time)
    started_at: float | None = None
    finished_at: float | None = None
    phase_started_at: float | None = None
    prompt_total: int | None = None
    prompt_processed: int | None = None
    generated_tokens: int = 0
    prediction_id: int | None = None
    cached: bool = False
    error: str | None = None
    cancel: threading.Event = field(default_factory=threading.Event, repr=False)

    def public(self, ms_per_prompt_token: float) -> dict:
        now = self.finished_at or time.time()
        progress = None
        eta = None
        if self.phase == "reading_image" and self.prompt_total and self.phase_started_at:
            # llama-server reports the image as one large chunk, so estimate from the rate
            # measured on earlier runs instead of waiting for a progress event.
            expected = self.prompt_total * ms_per_prompt_token / 1000
            spent = time.time() - self.phase_started_at
            progress = min(0.97, spent / expected) if expected else None
            eta = max(0.0, expected - spent)
        elif self.status == "done":
            progress = 1.0
        return {
            "id": self.id,
            "photo_id": self.photo_id,
            "provider": self.provider,
            "status": self.status,
            "phase": self.phase,
            "phase_label": PHASE_LABELS.get(self.phase, self.phase),
            "progress": progress,
            "eta_seconds": round(eta) if eta is not None else None,
            "elapsed_seconds": round(now - (self.started_at or self.created_at), 1),
            "prompt_tokens": self.prompt_total,
            "generated_tokens": self.generated_tokens,
            "prediction_id": self.prediction_id,
            "cached": self.cached,
            "error": self.error,
            "options": self.options,
        }


class InferenceJobs:
    def __init__(self, settings: Settings, registry: ProviderRegistry):
        self.settings = settings
        self.registry = registry
        self._jobs: dict[str, Job] = {}
        self._lock = threading.Lock()
        self._queue: queue.Queue[Job | None] = queue.Queue()
        self.ms_per_prompt_token = 46.0  # updated from each completed run
        self._stop = threading.Event()
        self._worker = threading.Thread(target=self._run, name="inference-worker", daemon=True)
        self._worker.start()
        self._idle = threading.Thread(target=self._idle_unloader, name="model-idle", daemon=True)
        self._idle.start()

    # -- public API -------------------------------------------------------------------
    def submit(self, photo_id: int, provider_name: str, options: dict, force: bool) -> Job:
        provider = self.registry.get(provider_name)  # raises ProviderUnavailable
        if not provider.is_available():
            hint = getattr(provider, "install_hint", "")
            raise ProviderUnavailable(f"{provider.display_name} is not installed. {hint}".strip())
        with self._lock:
            active = next(
                (j for j in self._jobs.values()
                 if j.photo_id == photo_id and j.status in ("queued", "running")),
                None,
            )
            if active:
                return active
        with closing_conn(self.settings.db_path) as conn:
            row = conn.execute(
                "SELECT sha256 FROM photos WHERE id=?", (photo_id,)
            ).fetchone()
            if row is None:
                raise LookupError(f"Photo {photo_id} not found")
            key = provider.cache_key(row["sha256"], options)
            hit = cached_prediction(conn, photo_id, key) if key and not force else None
        job = Job(photo_id=photo_id, provider=provider_name, options=options)
        if hit:
            job.status = job.phase = "done"
            job.cached = True
            job.prediction_id = hit
            job.started_at = job.finished_at = time.time()
            job.phase = "cached"
        with self._lock:
            self._jobs[job.id] = job
            self._prune()
        if not hit:
            self._queue.put(job)
        return job

    def get(self, job_id: str) -> Job | None:
        return self._jobs.get(job_id)

    def cancel(self, job_id: str) -> Job | None:
        job = self._jobs.get(job_id)
        if job and job.status in ("queued", "running"):
            job.cancel.set()
            if job.status == "queued":
                self._finish(job, "cancelled")
        return job

    def active(self) -> list[Job]:
        return [j for j in self._jobs.values() if j.status in ("queued", "running")]

    def shutdown(self) -> None:
        self._stop.set()
        for j in self.active():
            j.cancel.set()
        self._queue.put(None)
        for p in self.registry.all():
            server = getattr(p, "server", None)
            if server is not None:
                server.stop()

    # -- internals --------------------------------------------------------------------
    def _prune(self) -> None:
        done = [j for j in self._jobs.values() if j.status in TERMINAL]
        for j in sorted(done, key=lambda j: j.created_at)[:-50]:
            self._jobs.pop(j.id, None)

    def _finish(self, job: Job, status: str, error: str | None = None) -> None:
        job.status = status
        job.phase = status
        job.error = error
        job.finished_at = time.time()

    def _idle_unloader(self) -> None:
        while not self._stop.wait(30):
            if self.active():
                continue
            for p in self.registry.all():
                server = getattr(p, "server", None)
                if server is not None:
                    server.unload_if_idle(self.settings.vlm_idle_unload_s)

    def _run(self) -> None:
        while not self._stop.is_set():
            job = self._queue.get()
            if job is None:
                return
            if job.cancel.is_set() or job.status != "queued":
                continue
            try:
                self._execute(job)
            except Exception as exc:  # noqa: BLE001 - never let the worker die
                log.exception("Extraction job %s crashed", job.id)
                self._finish(job, "error", f"Unexpected error: {exc}")

    def _execute(self, job: Job) -> None:
        job.status = "running"
        job.started_at = time.time()
        provider = self.registry.get(job.provider)

        def report(phase: str, **info) -> None:
            if phase != job.phase:
                job.phase = phase
                job.phase_started_at = time.time()
            if info.get("prompt_total"):
                job.prompt_total = info["prompt_total"]
            if info.get("prompt_processed") is not None:
                job.prompt_processed = info["prompt_processed"]
            if "generated_tokens" in info:
                job.generated_tokens = info["generated_tokens"]

        ctx = InferenceContext(cancel=job.cancel, report=report)
        # One model in memory at a time: a second engine would not fit next to the first.
        for other in self.registry.all():
            server = getattr(other, "server", None)
            if other.name != provider.name and server is not None and server.is_ready():
                log.info("Unloading %s to make room for %s", other.name, provider.name)
                server.stop()
        with closing_conn(self.settings.db_path) as conn:
            row = conn.execute(
                "SELECT original_path, sha256 FROM photos WHERE id=?", (job.photo_id,)
            ).fetchone()
            if row is None:
                self._finish(job, "error", f"Photo {job.photo_id} no longer exists.")
                return
            path = Path(row["original_path"])
            if not path.is_file():
                self._finish(
                    job, "error",
                    f"The original photo was not found at {path}. Re-import its folder to relink it.",
                )
                return
            key = provider.cache_key(row["sha256"], job.options)
            try:
                out: PredictionOutput = provider.predict(path, ctx, job.options)
            except Cancelled:
                self._finish(job, "cancelled")
                return
            except PredictionFailed as exc:
                if exc.output is not None:  # keep the raw answer for inspection, never as cache
                    job.prediction_id = store_prediction(
                        conn, job.photo_id, provider.name, exc.output, now_iso(),
                        image_sha256=row["sha256"], error=str(exc),
                    )
                self._finish(job, "error", str(exc))
                return
            except (EngineError, ProviderUnavailable) as exc:
                self._finish(job, "error", str(exc))
                return
            except ImageDecodeError as exc:
                self._finish(job, "error", f"The photo could not be decoded: {exc}")
                return
            if job.cancel.is_set():
                self._finish(job, "cancelled")
                return
            job.prediction_id = store_prediction(
                conn, job.photo_id, provider.name, out, now_iso(),
                image_sha256=row["sha256"], cache_key=key,
            )
        rate = (out.stats or {}).get("prompt_tokens_per_s")
        if rate:
            self.ms_per_prompt_token = 1000 / rate
        self._finish(job, "done")
