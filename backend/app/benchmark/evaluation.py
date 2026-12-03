"""Benchmark runs (model over a frozen set) and scoring against independent references.

A run may only start once every photo has a verified reference, so references are always
created blind (before any model output for those photos exists in a run). Runs go through the
normal background job queue, one photo at a time; outputs are stored in ``predictions`` like any
other suggestion and are linked to the run by prediction id.
"""
from __future__ import annotations

import json
import sqlite3

from ..services.importer import now_iso
from . import scoring
from .service import BenchmarkError, _bench


def _references(conn: sqlite3.Connection, bench_id: int) -> dict[int, dict[str, dict]]:
    out: dict[int, dict[str, dict]] = {}
    for r in conn.execute(
        "SELECT photo_id, annotator, fields_json FROM benchmark_references WHERE benchmark_id=?", (bench_id,)
    ):
        out.setdefault(r["photo_id"], {})[r["annotator"]] = json.loads(r["fields_json"])
    return out


def _items(conn: sqlite3.Connection, bench_id: int) -> list[sqlite3.Row]:
    return conn.execute(
        "SELECT photo_id, code, stratum, multiple_calendars FROM benchmark_items WHERE benchmark_id=?"
        " ORDER BY code", (bench_id,)
    ).fetchall()


def reference_status(conn: sqlite3.Connection, bench_id: int) -> dict:
    items = _items(conn, bench_id)
    refs = _references(conn, bench_id)
    annotators = sorted({a for per in refs.values() for a in per})
    return {
        "annotators": annotators,
        "complete_for": [a for a in annotators if all(a in refs.get(i["photo_id"], {}) for i in items)],
        "photos_without_reference": [i["code"] for i in items if not refs.get(i["photo_id"])],
    }


def start_run(conn: sqlite3.Connection, bench_id: int, provider: str, options: dict, jobs) -> dict:
    bench = _bench(conn, bench_id)
    if bench["status"] != "frozen":
        raise BenchmarkError("Freeze the benchmark before running a model on it.", status=409)
    status = reference_status(conn, bench_id)
    if status["photos_without_reference"]:
        raise BenchmarkError(
            "Import the verified reference transcriptions first, so references are made without seeing "
            "model output. Missing: " + ", ".join(status["photos_without_reference"]),
            status=409,
        )
    if conn.execute(
        "SELECT 1 FROM benchmark_runs WHERE benchmark_id=? AND status='running'", (bench_id,)
    ).fetchone():
        raise BenchmarkError("A run on this benchmark is already in progress.", status=409)
    items = {}
    for it in _items(conn, bench_id):
        job = jobs.submit(it["photo_id"], provider, options, force=False)  # raises ProviderUnavailable
        items[str(it["photo_id"])] = {"job_id": job.id, "prediction_id": job.prediction_id,
                                      "status": job.status, "error": job.error}
    cur = conn.execute(
        "INSERT INTO benchmark_runs(benchmark_id, provider, options_json, status, created_at, items_json)"
        " VALUES (?,?,?,?,?,?)",
        (bench_id, provider, json.dumps(options), "running", now_iso(), json.dumps(items)),
    )
    conn.commit()
    return refresh_run(conn, int(cur.lastrowid), jobs)


def refresh_run(conn: sqlite3.Connection, run_id: int, jobs) -> dict:
    run = conn.execute("SELECT * FROM benchmark_runs WHERE id=?", (run_id,)).fetchone()
    if run is None:
        raise BenchmarkError("Run not found.", status=404)
    items = json.loads(run["items_json"])
    status = run["status"]
    if status == "running":
        for entry in items.values():
            if entry["status"] in ("done", "error", "cancelled"):
                continue
            job = jobs.get(entry["job_id"]) if jobs else None
            if job is None:  # app restarted while the run was going
                entry["status"] = "interrupted"
                continue
            entry.update(status=job.status, prediction_id=job.prediction_id, error=job.error)
        states = {e["status"] for e in items.values()}
        if not states & {"queued", "running"}:
            status = "interrupted" if "interrupted" in states else "done"
        conn.execute(
            "UPDATE benchmark_runs SET items_json=?, status=?, finished_at=? WHERE id=?",
            (json.dumps(items), status, now_iso() if status != "running" else None, run_id),
        )
        conn.commit()
    done = sum(e["status"] == "done" for e in items.values())
    return {
        "id": run["id"],
        "benchmark_id": run["benchmark_id"],
        "provider": run["provider"],
        "options": json.loads(run["options_json"]),
        "status": status,
        "created_at": run["created_at"],
        "finished_at": run["finished_at"],
        "progress": {"done": done, "failed": sum(e["status"] == "error" for e in items.values()), "total": len(items)},
        "items": items,
    }


def cancel_run(conn: sqlite3.Connection, run_id: int, jobs) -> dict:
    run = refresh_run(conn, run_id, jobs)
    if run["status"] != "running":
        return run
    for entry in run["items"].values():
        if entry["status"] in ("queued", "running"):
            jobs.cancel(entry["job_id"])
            entry["status"] = "cancelled"
    conn.execute("UPDATE benchmark_runs SET status='cancelled', finished_at=?, items_json=? WHERE id=?",
                 (now_iso(), json.dumps(run["items"]), run_id))
    conn.commit()
    return refresh_run(conn, run_id, jobs)


def list_runs(conn: sqlite3.Connection, bench_id: int, jobs) -> list[dict]:
    ids = [r["id"] for r in conn.execute(
        "SELECT id FROM benchmark_runs WHERE benchmark_id=? ORDER BY id DESC", (bench_id,))]
    return [refresh_run(conn, i, jobs) for i in ids]


def _prediction(conn: sqlite3.Connection, pred_id: int | None) -> sqlite3.Row | None:
    if pred_id is None:
        return None
    return conn.execute("SELECT * FROM predictions WHERE id=?", (pred_id,)).fetchone()


def score(conn: sqlite3.Connection, bench_id: int, *, run_id: int | None = None,
          reference: str | None = None, against: str | None = None) -> dict:
    """Score a run (``run_id``) or a second annotator (``against``) against ``reference``.

    ``reference`` defaults to the first annotator whose references cover every photo.
    """
    items = _items(conn, bench_id)
    refs = _references(conn, bench_id)
    status = reference_status(conn, bench_id)
    reference = reference or (status["complete_for"][0] if status["complete_for"] else None)
    if reference is None:
        raise BenchmarkError("No annotator has verified references for every photo yet.", status=409)
    if (run_id is None) == (against is None):
        raise BenchmarkError("Score either a run or a second annotator.")
    run = None
    if run_id is not None:
        r = conn.execute("SELECT * FROM benchmark_runs WHERE id=? AND benchmark_id=?", (run_id, bench_id)).fetchone()
        if r is None:
            raise BenchmarkError("Run not found.", status=404)
        run = json.loads(r["items_json"])
    rows = []
    for it in items:
        ref = refs.get(it["photo_id"], {}).get(reference)
        if ref is None:
            continue
        if run is not None:
            entry = run.get(str(it["photo_id"]), {})
            pred = _prediction(conn, entry.get("prediction_id"))
            fields = json.loads(pred["fields_json"]) if pred and pred["fields_json"] and not pred["error"] else None
            stats = json.loads(pred["stats_json"]) if pred and pred["stats_json"] else None
            source = {"prediction_id": entry.get("prediction_id"), "error": (pred["error"] if pred else entry.get("error"))}
        else:
            other = refs.get(it["photo_id"], {}).get(against)
            if other is None:
                continue
            fields = _as_prediction(other)
            stats = None
            source = {"annotator": against}
        s = scoring.score_photo(ref, fields, stats)
        rows.append({"code": it["code"], "photo_id": it["photo_id"], "stratum": it["stratum"],
                     "multiple_calendars": bool(it["multiple_calendars"]), "source": source,
                     "failed": fields is None, **s})
    by_stratum: dict[str, list] = {}
    for r in rows:
        by_stratum.setdefault(r["stratum"], []).append(r)
    return {
        "reference": reference,
        "run_id": run_id,
        "against": against,
        "overall": scoring.summarize(rows),
        "by_stratum": {k: scoring.summarize(v) for k, v in sorted(by_stratum.items())},
        "multiple_calendars": scoring.summarize([r for r in rows if r["multiple_calendars"]]),
        "failed_photos": [r["code"] for r in rows if r["failed"]],
        "photos": rows,
    }


def _as_prediction(ref: dict) -> dict:
    """A second human reference, shaped like structured prediction fields (for agreement)."""
    dates = []
    for role, key in (("birth", "birth_date"), ("death", "death_date")):
        f = ref.get(key) or {}
        if f.get("value"):
            dates.append({"role": role, "calendar": f.get("calendar"), "value": f["value"], "state": f.get("state")})
    for d in ref.get("additional_dates") or []:
        if d.get("value"):
            dates.append(d)
    return {
        "inscription": {"value": (ref.get("inscription") or {}).get("value") or None,
                        "state": (ref.get("inscription") or {}).get("state")},
        "full_name": {"value": (ref.get("full_name") or {}).get("value") or None,
                      "state": (ref.get("full_name") or {}).get("state")},
        "language": {"value": ref.get("language")},
        "dates": dates,
    }
