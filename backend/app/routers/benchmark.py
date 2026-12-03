"""Benchmark section: build and freeze evaluation sets, exchange transcriptions, run and score."""
from __future__ import annotations

import sqlite3

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from ..benchmark import evaluation, graves, service, transfer
from ..benchmark.service import BenchmarkError, NotFound
from ..config import Settings
from ..deps import get_cache, get_conn, get_settings
from ..predictions import ProviderUnavailable
from ..services.imaging import ImageCache
from ..security import STAFF
from ..services.auth import Principal

router = APIRouter(prefix="/api", tags=["benchmark"], dependencies=[Depends(STAFF)])


class CreateBenchmark(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    target_size: int = Field(default=20, ge=5, le=200)
    seed: int | None = None
    excluded_photo_ids: list[int] | None = None
    notes: str = ""


class AddItems(BaseModel):
    photo_ids: list[int] = Field(min_length=1, max_length=200)
    stratum: str = "unassigned"


class UpdateItem(BaseModel):
    stratum: str | None = None
    multiple_calendars: bool | None = None
    note: str | None = Field(default=None, max_length=2000)


class Exclusions(BaseModel):
    photo_ids: list[int]


class GraveDecision(BaseModel):
    photo_a: int
    photo_b: int
    status: str = Field(pattern="^(same|different)$")


class ImportFile(BaseModel):
    file_name: str = Field(min_length=1, max_length=300)
    content: str = Field(max_length=20_000_000)
    annotator: str | None = Field(default=None, max_length=120)


class StartRun(BaseModel):
    provider: str
    max_side: int | None = Field(default=None, ge=512, le=3072)


def _err(exc: Exception) -> HTTPException:
    if isinstance(exc, NotFound):
        return HTTPException(404, str(exc))
    if isinstance(exc, BenchmarkError):
        return HTTPException(exc.status, {"message": str(exc), "problems": exc.problems})
    if isinstance(exc, ProviderUnavailable):
        return HTTPException(503, str(exc))
    if isinstance(exc, sqlite3.IntegrityError) and "frozen" in str(exc):
        return HTTPException(409, "This benchmark is frozen and can no longer be changed.")
    raise exc


def _jobs(request: Request):
    return request.app.state.inference


@router.get("/benchmarks")
def list_benchmarks(conn: sqlite3.Connection = Depends(get_conn)) -> list[dict]:
    return service.list_benchmarks(conn)


@router.post("/benchmarks", status_code=201)
def create_benchmark(body: CreateBenchmark, conn: sqlite3.Connection = Depends(get_conn)) -> dict:
    try:
        bid = service.create(conn, body.name, body.target_size, body.seed, body.excluded_photo_ids, body.notes)
        return service.detail(conn, bid)
    except Exception as exc:  # noqa: BLE001
        raise _err(exc) from exc


@router.get("/benchmarks/{bench_id}")
def get_benchmark(bench_id: int, conn: sqlite3.Connection = Depends(get_conn)) -> dict:
    try:
        return service.detail(conn, bench_id)
    except Exception as exc:  # noqa: BLE001
        raise _err(exc) from exc


@router.delete("/benchmarks/{bench_id}", status_code=204)
def delete_benchmark(bench_id: int, conn: sqlite3.Connection = Depends(get_conn)) -> None:
    try:
        service.delete_draft(conn, bench_id)
    except Exception as exc:  # noqa: BLE001
        raise _err(exc) from exc


@router.post("/benchmarks/{bench_id}/items")
def add_items(bench_id: int, body: AddItems, conn: sqlite3.Connection = Depends(get_conn)) -> dict:
    try:
        res = service.add_items(conn, bench_id, body.photo_ids, body.stratum)
        return {**res, "benchmark": service.detail(conn, bench_id)}
    except Exception as exc:  # noqa: BLE001
        raise _err(exc) from exc


@router.patch("/benchmarks/{bench_id}/items/{photo_id}")
def update_item(bench_id: int, photo_id: int, body: UpdateItem,
                conn: sqlite3.Connection = Depends(get_conn)) -> dict:
    try:
        service.update_item(conn, bench_id, photo_id, stratum=body.stratum,
                            multiple_calendars=body.multiple_calendars, note=body.note)
        return service.detail(conn, bench_id)
    except Exception as exc:  # noqa: BLE001
        raise _err(exc) from exc


@router.delete("/benchmarks/{bench_id}/items/{photo_id}")
def remove_item(bench_id: int, photo_id: int, conn: sqlite3.Connection = Depends(get_conn)) -> dict:
    try:
        service.remove_item(conn, bench_id, photo_id)
        return service.detail(conn, bench_id)
    except Exception as exc:  # noqa: BLE001
        raise _err(exc) from exc


@router.put("/benchmarks/{bench_id}/exclusions")
def set_exclusions(bench_id: int, body: Exclusions, conn: sqlite3.Connection = Depends(get_conn)) -> dict:
    try:
        service.set_exclusions(conn, bench_id, body.photo_ids)
        return service.detail(conn, bench_id)
    except Exception as exc:  # noqa: BLE001
        raise _err(exc) from exc


@router.post("/benchmarks/{bench_id}/suggest")
def suggest(bench_id: int, conn: sqlite3.Connection = Depends(get_conn),
            cache: ImageCache = Depends(get_cache)) -> dict:
    try:
        res = service.suggest(conn, bench_id, cache)
        return {**res, "benchmark": service.detail(conn, bench_id)}
    except Exception as exc:  # noqa: BLE001
        raise _err(exc) from exc


@router.post("/benchmarks/{bench_id}/scan-graves")
def scan_benchmark_graves(bench_id: int, conn: sqlite3.Connection = Depends(get_conn),
                          cache: ImageCache = Depends(get_cache)) -> dict:
    try:
        ids = [it["photo_id"] for it in service.detail(conn, bench_id)["items"]]
        res = graves.scan(conn, cache, ids)
        return {**res, "benchmark": service.detail(conn, bench_id)}
    except Exception as exc:  # noqa: BLE001
        raise _err(exc) from exc


@router.post("/graves/scan")
def scan_all_graves(conn: sqlite3.Connection = Depends(get_conn),
                    cache: ImageCache = Depends(get_cache)) -> dict:
    return graves.scan(conn, cache, None)


@router.post("/graves/links")
def decide_grave_link(body: GraveDecision, conn: sqlite3.Connection = Depends(get_conn),
                      user: Principal = Depends(STAFF)) -> dict:
    try:
        # Same-grave decisions are human decisions, logged under the signed-in reviewer's name.
        graves.decide(conn, body.photo_a, body.photo_b, body.status, user.username)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    return {"ok": True, "group": graves.group_members(conn, [body.photo_a])[body.photo_a]}


@router.get("/photos/{photo_id}/grave")
def photo_grave(photo_id: int, conn: sqlite3.Connection = Depends(get_conn)) -> dict:
    return {
        "group": graves.group_members(conn, [photo_id])[photo_id],
        "links": graves.links_for(conn, [photo_id]),
        "split": "test" if photo_id in graves.test_photo_ids(conn) else "train",
    }


@router.post("/benchmarks/{bench_id}/freeze")
def freeze(bench_id: int, conn: sqlite3.Connection = Depends(get_conn),
           cache: ImageCache = Depends(get_cache)) -> dict:
    try:
        res = service.freeze(conn, bench_id, cache)
        return {**res, "benchmark": service.detail(conn, bench_id)}
    except Exception as exc:  # noqa: BLE001
        raise _err(exc) from exc


@router.post("/benchmarks/{bench_id}/verify")
def verify(bench_id: int, conn: sqlite3.Connection = Depends(get_conn)) -> dict:
    try:
        return service.verify(conn, bench_id)
    except Exception as exc:  # noqa: BLE001
        raise _err(exc) from exc


@router.get("/benchmarks/{bench_id}/export.zip")
def export_zip(bench_id: int, include_originals: bool = False,
               conn: sqlite3.Connection = Depends(get_conn), cache: ImageCache = Depends(get_cache),
               settings: Settings = Depends(get_settings)):
    try:
        path = transfer.export_zip(conn, bench_id, cache, settings.export_dir, include_originals)
    except Exception as exc:  # noqa: BLE001
        raise _err(exc) from exc
    return FileResponse(path, media_type="application/zip", filename=path.name,
                        headers={"X-Saved-Path": path.name})


@router.get("/benchmarks/{bench_id}/references")
def references(bench_id: int, conn: sqlite3.Connection = Depends(get_conn)) -> dict:
    try:
        service.detail(conn, bench_id)
        return evaluation.reference_status(conn, bench_id)
    except Exception as exc:  # noqa: BLE001
        raise _err(exc) from exc


@router.post("/benchmarks/{bench_id}/references/import")
def import_references(bench_id: int, body: ImportFile, conn: sqlite3.Connection = Depends(get_conn)) -> dict:
    try:
        res = transfer.import_references(conn, bench_id, body.content.encode("utf-8"), body.file_name, body.annotator)
        return {**res, "benchmark": service.detail(conn, bench_id)}
    except Exception as exc:  # noqa: BLE001
        raise _err(exc) from exc


@router.post("/benchmarks/{bench_id}/references/from-app")
def references_from_app(bench_id: int, conn: sqlite3.Connection = Depends(get_conn)) -> dict:
    try:
        res = transfer.snapshot_app_annotations(conn, bench_id)
        return {**res, "benchmark": service.detail(conn, bench_id)}
    except Exception as exc:  # noqa: BLE001
        raise _err(exc) from exc


@router.delete("/benchmarks/{bench_id}/references/{ref_id}")
def delete_reference(bench_id: int, ref_id: int, conn: sqlite3.Connection = Depends(get_conn)) -> dict:
    try:
        transfer.delete_reference(conn, bench_id, ref_id)
        return service.detail(conn, bench_id)
    except Exception as exc:  # noqa: BLE001
        raise _err(exc) from exc


@router.get("/benchmarks/{bench_id}/runs")
def runs(bench_id: int, request: Request, conn: sqlite3.Connection = Depends(get_conn)) -> list[dict]:
    return evaluation.list_runs(conn, bench_id, _jobs(request))


@router.post("/benchmarks/{bench_id}/runs", status_code=202)
def start_run(bench_id: int, body: StartRun, request: Request,
              conn: sqlite3.Connection = Depends(get_conn)) -> dict:
    options = {"max_side": body.max_side} if body.max_side else {}
    try:
        return evaluation.start_run(conn, bench_id, body.provider, options, _jobs(request))
    except Exception as exc:  # noqa: BLE001
        raise _err(exc) from exc


@router.get("/benchmark-runs/{run_id}")
def get_run(run_id: int, request: Request, conn: sqlite3.Connection = Depends(get_conn)) -> dict:
    try:
        return evaluation.refresh_run(conn, run_id, _jobs(request))
    except Exception as exc:  # noqa: BLE001
        raise _err(exc) from exc


@router.post("/benchmark-runs/{run_id}/cancel")
def cancel_run(run_id: int, request: Request, conn: sqlite3.Connection = Depends(get_conn)) -> dict:
    try:
        return evaluation.cancel_run(conn, run_id, _jobs(request))
    except Exception as exc:  # noqa: BLE001
        raise _err(exc) from exc


@router.get("/benchmarks/{bench_id}/score")
def score(bench_id: int, run_id: int | None = None, reference: str | None = None, against: str | None = None,
          conn: sqlite3.Connection = Depends(get_conn)) -> dict:
    try:
        return evaluation.score(conn, bench_id, run_id=run_id, reference=reference, against=against)
    except Exception as exc:  # noqa: BLE001
        raise _err(exc) from exc
