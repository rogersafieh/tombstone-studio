"""Benchmark section: selection, freezing, same-grave guard, blind ZIP, reference import, runs,
scoring, train/test separation and model provenance. No real model is used."""
from __future__ import annotations

import csv
import dataclasses
import io
import json
import sqlite3
import sys
import time
import zipfile
from pathlib import Path

import numpy as np
import pytest
from fastapi.testclient import TestClient
from PIL import Image

from app.benchmark import graves, provenance, scoring
from app.main import create_app
from .conftest import add_user, sign_in
from app.predictions.ocr_vlm import QARI_MANIFEST
from app.predictions.qwen_local import MANIFEST as QWEN_MANIFEST

from .conftest import FULL_ANNOTATION, hash_tree

FAKE = Path(__file__).with_name("fake_llama_server.py")


# -- fixtures --------------------------------------------------------------------------------------

def _noise(path: Path, seed: int, brighten: int = 0) -> None:
    rng = np.random.default_rng(seed)
    small = rng.integers(0, 255, (12, 9, 3), dtype=np.uint8)
    img = Image.fromarray(small).resize((360, 480), Image.Resampling.NEAREST)
    arr = np.clip(np.asarray(img).astype(int) + brighten, 0, 255).astype(np.uint8)
    Image.fromarray(arr).save(path, "JPEG", quality=95)


@pytest.fixture
def bench_dir(tmp_path: Path) -> Path:
    d = tmp_path / "bench_photos"
    d.mkdir()
    for i in range(8):
        _noise(d / f"{1000 + i} - name {i}.jpg", seed=i)
    _noise(d / "2000 - retake.jpg", seed=0, brighten=4)  # same grave as the first photo
    return d


def _install_qwen_dummy(root: Path) -> None:
    for f in QWEN_MANIFEST["files"]:
        if f["role"] in ("model", "mmproj"):
            p = root / f["dest"] / f["name"]
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_bytes(b"GGUF-dummy")


@pytest.fixture
def app_client(settings, tmp_path, monkeypatch):
    log = tmp_path / "fake.jsonl"
    monkeypatch.setenv("FAKE_LLAMA_LOG", str(log))
    monkeypatch.setenv("FAKE_LLAMA_MODE", "ok")
    _install_qwen_dummy(settings.models_root)
    s = dataclasses.replace(settings, vlm_server_cmd=(sys.executable, str(FAKE)), vlm_min_free_ram_gb=0)
    with TestClient(create_app(s)) as c:
        add_user(s, "tester", "admin")
        sign_in(c, "tester")
        c.settings = s
        yield c


@pytest.fixture
def photos(app_client, bench_dir) -> list[dict]:
    r = app_client.post("/api/import", json={"folder": str(bench_dir)})
    assert r.status_code == 200, r.text
    return sorted(app_client.get("/api/photos").json(), key=lambda p: p["file_name"])


def _ids(photos):
    by = {p["file_name"]: p["id"] for p in photos}
    return [by[f"{1000 + i} - name {i}.jpg"] for i in range(8)], by["2000 - retake.jpg"]


def _create(client, **kw):
    body = {"name": "pilot", "target_size": 5, "seed": 7, **kw}
    r = client.post("/api/benchmarks", json=body)
    assert r.status_code == 201, r.text
    return r.json()


def _ready_benchmark(client, photos) -> dict:
    ids, _ = _ids(photos)
    b = _create(client, excluded_photo_ids=[ids[7]])
    strata = ["clear_arabic", "weathered_arabic", "calligraphy", "hebrew", "mixed"]
    r = client.post(f"/api/benchmarks/{b['id']}/items", json={"photo_ids": ids[1:6]})
    assert r.status_code == 200, r.text
    for pid, st in zip(ids[1:6], strata):
        client.patch(f"/api/benchmarks/{b['id']}/items/{pid}",
                     json={"stratum": st, "multiple_calendars": st in ("hebrew", "mixed")})
    return b


def _with_min(monkeypatch):
    # The real rule (>= 2 photos per stratum) needs 10+ photos; scale it for a 5-photo test set.
    from app.benchmark import service
    monkeypatch.setattr(service, "MIN_PER_STRATUM", 1)


# -- scoring ---------------------------------------------------------------------------------------

def test_cer_wer_strict_vs_normalized():
    ref, hyp = "جميله مصطفى جابر", "جميلة مصطفى جابر"
    m = scoring.text_metrics(ref, hyp)
    assert m["strict"]["cer"]["edits"] == 1 and m["strict"]["wer"]["edits"] == 1
    assert m["normalized"]["cer"]["edits"] == 0  # ة/ه unified: the reading is right
    digits = scoring.text_metrics("ولدت ١٩٤١", "ولدت 1941")
    assert digits["strict"]["cer"]["edits"] == 4 and digits["normalized"]["cer"]["edits"] == 0
    assert scoring.text_metrics("سطر\nثان", "سطر ثان")["strict"]["cer"]["edits"] == 0  # layout not scored
    vowels = scoring.text_metrics("الفاتحة", "الفَاتِحَة")
    assert vowels["strict"]["cer"]["edits"] == 3 and vowels["normalized"]["cer"]["edits"] == 0


def test_illegible_marker_is_not_scored_and_empty_reference_has_no_rate():
    m = scoring.text_metrics("المرحوم [؟] محمد", "المرحوم محمد")
    assert m["strict"]["wer"]["edits"] == 0
    assert scoring.cer("", "abc").rate is None


def test_hallucination_separates_misreadings_from_invented_text():
    h = scoring.hallucinations("الفاتحة\nإنا لله وإنا إليه راجعون", "الفاقتة\nإلى الله تعالى المرحومة جميلة")
    assert "الفاقته" not in h["examples"]  # a misreading of a real word is an error, not invention
    assert "تعالي" in h["examples"] and h["invented_passages"]
    clean = scoring.hallucinations("فاطمة محمد", "فاطمة محمد")
    assert clean["hallucinated_words"] == 0


def test_dates_structured_and_text_only():
    ref = {
        "birth_date": {"value": "1/4/1941", "state": "legible", "calendar": "gregorian"},
        "death_date": {"value": "١٢/٥/٢٠١٨", "state": "legible", "calendar": "gregorian"},
        "additional_dates": [{"role": "death", "calendar": "hebrew", "value": 'ה\' באייר תשע"ט', "state": "legible"}],
    }
    pred = {"dates": [
        {"role": "birth", "calendar": "gregorian", "value": "1/4/1941"},
        {"role": "death", "calendar": "hijri", "value": "12/5/2018"},
        {"role": "death", "calendar": "gregorian", "value": "01-26-1939"},
    ]}
    d = scoring.date_metrics(ref, pred)
    assert d["matched"] == 2 and d["recall"] == round(2 / 3, 4)
    assert d["calendar_correct"] == 1 and d["role_correct"] == 2
    assert d["invented_dates"] == ["1 26 1939"]
    text_only = {"inscription": {"value": "ولدت في 1/4/1941\nتوفيت 2018", "state": None}}
    t = scoring.date_metrics(ref, text_only)
    assert not t["structured"] and t["matched"] == 2 and t["calendar_correct"] is None


def test_name_metrics_structured_text_only_and_invented():
    ref = {"full_name": {"value": "جميله مصطفى جابر", "state": "legible"}}
    s = scoring.name_metrics(ref, {"full_name": {"value": "جميلة مصطفى جابر", "state": "legible"}})
    assert not s["exact_strict"] and s["exact_normalized"]
    t = scoring.name_metrics(ref, {"inscription": {"value": "المرحومة\nجميله مصطفى جابر"}})
    assert t["exact_strict"] and not t["structured"]
    none = {"full_name": {"value": "", "state": "unreadable"}}
    assert scoring.name_metrics(none, {"full_name": {"value": "أحمد", "state": "legible"}})["invented"]


def test_score_photo_flags_overconfidence_loops_and_summarizes():
    ref = {"language": "arabic", "inscription": {"value": "لروح المرحومة فاطمة", "state": "legible"},
           "full_name": {"value": "فاطمة", "state": "legible"}}
    pred = {"language": {"value": "arabic"},
            "inscription": {"value": "الأقمتا مـر عـاي طـلـابـة", "state": "legible"},
            "full_name": {"value": "فاطمة", "state": "legible"}, "dates": []}
    s = scoring.score_photo(ref, pred, {"inference_seconds": 120.0, "engine_peak_working_set_gb": 5.7})
    assert s["overconfident_fields"] == ["inscription"] and s["language"]["correct"]
    loop = scoring.score_photo(ref, {"inscription": {"value": "2019" + "-01-26-1939" * 6}})
    assert loop["repetition_loop"]
    summary = scoring.summarize([s, loop, scoring.score_photo(ref, None)])
    assert summary["photos"] == 3 and summary["hallucination"]["empty_outputs"] == 1
    assert summary["time_seconds"]["median"] == 120.0 and summary["ram_gb"]["engine_peak_working_set_max"] == 5.7
    assert summary["cer"]["normalized"]["ci95"] is not None


# -- same-grave guard ------------------------------------------------------------------------------

def test_catalogue_name_parsing():
    assert graves.catalogue_name("16404 - וסים קבלאן.jpg") == "וסים קבלאן"
    assert graves.catalogue_name("16687.jpeg") == ""


def test_scan_links_retakes_and_groups_conservatively(app_client, photos):
    ids, retake = _ids(photos)
    r = app_client.post("/api/graves/scan").json()
    assert r["added"]["same"] >= 1
    g = app_client.get(f"/api/photos/{ids[0]}/grave").json()
    assert retake in g["group"] and g["split"] == "train"
    # A human decision always wins over the automatic link.
    app_client.post("/api/graves/links", json={"photo_a": ids[0], "photo_b": retake, "status": "different"})
    assert retake not in app_client.get(f"/api/photos/{ids[0]}/grave").json()["group"]
    # Conservative grouping: an undecided suggestion counts as the same grave.
    with sqlite3.connect(app_client.settings.db_path) as con:
        con.execute("INSERT INTO grave_links(photo_a, photo_b, status, method, created_at)"
                    " VALUES (?,?,'suggested','visual_features','now')", (ids[2], ids[3]))
    assert ids[3] in app_client.get(f"/api/photos/{ids[2]}/grave").json()["group"]


# -- benchmark lifecycle ---------------------------------------------------------------------------

def test_excluded_photos_and_their_graves_cannot_be_selected(app_client, photos):
    ids, retake = _ids(photos)
    app_client.post("/api/graves/scan")
    b = _create(app_client, excluded_photo_ids=[ids[0]])
    r = app_client.post(f"/api/benchmarks/{b['id']}/items", json={"photo_ids": [ids[0], retake]})
    assert r.status_code == 422
    problems = " ".join(r.json()["detail"]["problems"])
    assert "excluded" in problems and "same grave as excluded photo" in problems


def test_default_exclusions_are_the_development_photos(app_client):
    assert _create(app_client)["excluded_photo_ids"] == [60, 122, 281]


def test_freeze_requires_complete_strata_then_locks_everything(app_client, photos, bench_dir, monkeypatch):
    _with_min(monkeypatch)
    ids, _ = _ids(photos)
    b = _create(app_client, excluded_photo_ids=[ids[7]])
    app_client.post(f"/api/benchmarks/{b['id']}/items", json={"photo_ids": ids[1:6]})
    r = app_client.post(f"/api/benchmarks/{b['id']}/freeze")
    assert r.status_code == 422 and any("stratum" in p for p in r.json()["detail"]["problems"])
    before = hash_tree(bench_dir)
    b = _ready_benchmark_existing(app_client, b["id"], ids[1:6])
    r = app_client.post(f"/api/benchmarks/{b['id']}/freeze")
    assert r.status_code == 200, r.text
    frozen = r.json()["benchmark"]
    assert frozen["status"] == "frozen" and len(frozen["manifest_sha256"]) == 64
    assert sorted(it["code"] for it in frozen["items"]) == [f"BM-0{i}" for i in range(1, 6)]
    assert hash_tree(bench_dir) == before  # originals untouched
    # Immutable through the API ...
    assert app_client.patch(f"/api/benchmarks/{b['id']}/items/{ids[1]}", json={"stratum": "mixed"}).status_code == 409
    assert app_client.delete(f"/api/benchmarks/{b['id']}/items/{ids[1]}").status_code == 409
    assert app_client.delete(f"/api/benchmarks/{b['id']}").status_code == 409
    # ... and in the database itself.
    with sqlite3.connect(app_client.settings.db_path) as con:
        for sql in ("UPDATE benchmark_items SET stratum='mixed'", "DELETE FROM benchmark_items",
                    "UPDATE benchmarks SET status='draft'"):
            with pytest.raises(sqlite3.IntegrityError, match="frozen"):
                con.execute(sql)
    v = app_client.post(f"/api/benchmarks/{b['id']}/verify").json()
    assert v["manifest_ok"] and v["originals_ok"]


def _ready_benchmark_existing(client, bench_id, pids):
    strata = ["clear_arabic", "weathered_arabic", "calligraphy", "hebrew", "mixed"]
    for pid, st in zip(pids, strata):
        r = client.patch(f"/api/benchmarks/{bench_id}/items/{pid}",
                         json={"stratum": st, "multiple_calendars": st in ("hebrew", "mixed")})
        assert r.status_code == 200, r.text
    return client.get(f"/api/benchmarks/{bench_id}").json()


def test_two_photos_of_one_grave_cannot_both_be_selected(app_client, photos):
    ids, retake = _ids(photos)
    app_client.post("/api/graves/scan")
    b = _create(app_client, excluded_photo_ids=[])
    r = app_client.post(f"/api/benchmarks/{b['id']}/items", json={"photo_ids": [ids[0], retake]}).json()
    assert r["added"] == [ids[0]] and "same grave" in r["problems"][0]


def test_suggest_fills_to_target_without_excluded_or_duplicate_graves(app_client, photos):
    ids, retake = _ids(photos)
    b = _create(app_client, excluded_photo_ids=[ids[0]])
    r = app_client.post(f"/api/benchmarks/{b['id']}/suggest").json()
    chosen = [it["photo_id"] for it in r["benchmark"]["items"]]
    assert len(chosen) == 5 and ids[0] not in chosen and retake not in chosen


def _frozen(client, photos, monkeypatch) -> dict:
    _with_min(monkeypatch)
    b = _ready_benchmark(client, photos)
    r = client.post(f"/api/benchmarks/{b['id']}/freeze")
    assert r.status_code == 200, r.text
    return r.json()["benchmark"]


def test_zip_is_blind_and_contains_templates(app_client, photos, monkeypatch):
    b = _frozen(app_client, photos, monkeypatch)
    r = app_client.get(f"/api/benchmarks/{b['id']}/export.zip")
    assert r.status_code == 200
    zf = zipfile.ZipFile(io.BytesIO(r.content))
    names = set(zf.namelist())
    assert {"README.txt", "transcriptions.json", "transcriptions.csv", "manifest.json"} <= names
    assert sorted(n for n in names if n.startswith("images/")) == [f"images/BM-0{i}.jpg" for i in range(1, 6)]
    assert not any(n.startswith("originals/") for n in names)
    blob = b"".join(zf.read(n) for n in names if not n.startswith("images/")).decode("utf-8")
    for p in photos:  # no catalogue label, file name or stratum leaks into the package
        assert p["file_name"] not in blob and Path(p["file_name"]).stem not in blob
    assert "clear_arabic" not in blob
    img = Image.open(io.BytesIO(zf.read("images/BM-01.jpg")))
    assert not img.getexif()
    tpl = json.loads(zf.read("transcriptions.json"))
    assert tpl["manifest_sha256"] == b["manifest_sha256"] and len(tpl["items"]) == 5
    with_orig = zipfile.ZipFile(io.BytesIO(app_client.get(
        f"/api/benchmarks/{b['id']}/export.zip?include_originals=true").content))
    assert sum(n.startswith("originals/") for n in with_orig.namelist()) == 5


def _filled_template(b: dict, **override) -> dict:
    items = []
    for it in b["items"]:
        item = {"code": it["code"], "verified": True, **json.loads(json.dumps(FULL_ANNOTATION))}
        items.append(item)
    doc = {"template": "tombstone-benchmark-transcription-1", "manifest_sha256": b["manifest_sha256"],
           "annotator": "transcriber A", "items": items}
    doc.update(override)
    return doc


def test_import_is_validated_all_or_nothing_and_separate_from_annotations(app_client, photos, monkeypatch):
    b = _frozen(app_client, photos, monkeypatch)
    url = f"/api/benchmarks/{b['id']}/references/import"
    bad = _filled_template(b)
    bad["items"][2]["full_name"] = {"value": "ربما أحمد", "state": "unreadable"}
    r = app_client.post(url, json={"file_name": "t.json", "content": json.dumps(bad, ensure_ascii=False)})
    assert r.status_code == 422 and b["items"][2]["code"] in r.json()["detail"]["problems"][0]
    assert app_client.get(f"/api/benchmarks/{b['id']}/references").json()["annotators"] == []
    other = _filled_template(b, manifest_sha256="0" * 64)
    assert app_client.post(url, json={"file_name": "t.json", "content": json.dumps(other)}).status_code == 409
    good = _filled_template(b)
    good["items"][4]["verified"] = False
    r = app_client.post(url, json={"file_name": "t.json", "content": json.dumps(good, ensure_ascii=False)})
    assert r.status_code == 200, r.text
    assert r.json()["imported"] == 4 and r.json()["skipped_unverified"] == [b["items"][4]["code"]]
    # Training ground truth is untouched.
    for it in b["items"]:
        ann = app_client.get(f"/api/photos/{it['photo_id']}").json()["annotation"]
        assert ann["status"] == "pending" and ann["full_name"]["value"] == ""


def test_csv_import(app_client, photos, monkeypatch):
    b = _frozen(app_client, photos, monkeypatch)
    zf = zipfile.ZipFile(io.BytesIO(app_client.get(f"/api/benchmarks/{b['id']}/export.zip").content))
    rows = list(csv.DictReader(io.StringIO(zf.read("transcriptions.csv").decode("utf-8-sig"))))
    for row in rows:
        row.update(verified="yes", language="hebrew", full_name="שרה הדר", full_name_state="legible",
                   birth_date="1939", birth_date_state="legible", birth_date_calendar="gregorian",
                   death_date='ה\' באייר תשע"ט', death_date_state="legible", death_date_calendar="hebrew",
                   inscription="שרה הדר\n1939 - 2019", inscription_state="legible",
                   grave_id="", grave_id_state="not_present",
                   additional_dates_json='[{"role":"death","calendar":"gregorian","value":"2019","state":"legible"}]')
    buf = io.StringIO()
    w = csv.DictWriter(buf, fieldnames=list(rows[0]))
    w.writeheader()
    w.writerows(rows)
    r = app_client.post(f"/api/benchmarks/{b['id']}/references/import",
                        json={"file_name": "t.csv", "content": buf.getvalue(), "annotator": "transcriber B"})
    assert r.status_code == 200, r.text and r.json()["imported"] == 5


def _import_all(client, b, annotator="transcriber A"):
    doc = _filled_template(b, annotator=annotator)
    r = client.post(f"/api/benchmarks/{b['id']}/references/import",
                    json={"file_name": "t.json", "content": json.dumps(doc, ensure_ascii=False)})
    assert r.status_code == 200, r.text


def _wait_run(client, run_id, timeout=60):
    deadline = time.time() + timeout
    while time.time() < deadline:
        run = client.get(f"/api/benchmark-runs/{run_id}").json()
        if run["status"] != "running":
            return run
        time.sleep(0.1)
    raise AssertionError(run)


def test_run_requires_references_then_scores_without_touching_ground_truth(app_client, photos, monkeypatch):
    b = _frozen(app_client, photos, monkeypatch)
    url = f"/api/benchmarks/{b['id']}/runs"
    r = app_client.post(url, json={"provider": QWEN_MANIFEST["provider"]})
    assert r.status_code == 409 and "references" in r.json()["detail"]["message"]
    _import_all(app_client, b)
    run = app_client.post(url, json={"provider": QWEN_MANIFEST["provider"]})
    assert run.status_code == 202, run.text
    run = _wait_run(app_client, run.json()["id"])
    assert run["status"] == "done" and run["progress"]["done"] == 5
    s = app_client.get(f"/api/benchmarks/{b['id']}/score", params={"run_id": run["id"]}).json()
    assert s["reference"] == "transcriber A" and s["overall"]["photos"] == 5
    assert s["overall"]["cer"]["strict"]["micro"] is not None and set(s["by_stratum"]) == {
        "clear_arabic", "weathered_arabic", "calligraphy", "hebrew", "mixed"}
    assert s["overall"]["time_seconds"]["median"] is not None
    for it in b["items"]:
        ann = app_client.get(f"/api/photos/{it['photo_id']}").json()["annotation"]
        assert ann["status"] == "pending" and ann["version"] == 0
    # A second annotator can be scored against the first (inter-annotator agreement).
    _import_all(app_client, b, "transcriber B")
    agree = app_client.get(f"/api/benchmarks/{b['id']}/score",
                           params={"reference": "transcriber A", "against": "transcriber B"}).json()
    assert agree["overall"]["cer"]["strict"]["micro"] == 0.0


def _install_fake_qari(models_root: Path) -> None:
    out = models_root / QARI_MANIFEST["dest"]
    out.mkdir(parents=True, exist_ok=True)
    hashes = {}
    for f in QARI_MANIFEST["files"]:
        p = out / f["name"]
        p.write_bytes(f"dummy {f['role']}".encode())
        hashes[f["role"]] = {"file": f["name"], "sha256": provenance.sha256_file(p)}
    (out / "PROVENANCE.json").write_text(json.dumps({"all_checks_passed": True, "outputs": hashes}))


def test_plain_ocr_arm_needs_passed_provenance_and_stores_text_only(app_client, photos, monkeypatch):
    b = _frozen(app_client, photos, monkeypatch)
    _import_all(app_client, b)
    url = f"/api/benchmarks/{b['id']}/runs"
    r = app_client.post(url, json={"provider": QARI_MANIFEST["provider"]})
    assert r.status_code == 503 and "build-qari.ps1" in r.json()["detail"]
    _install_fake_qari(app_client.settings.models_root)
    run = _wait_run(app_client, app_client.post(url, json={"provider": QARI_MANIFEST["provider"]}).json()["id"])
    assert run["status"] == "done", run
    pid = next(iter(run["items"].values()))["prediction_id"]
    photo = next(iter(run["items"]))
    pred = next(p for p in app_client.get(f"/api/photos/{photo}/predictions").json() if p["id"] == pid)
    assert pred["fields"]["text_only"] and pred["fields"]["inscription"]["state"] is None
    s = app_client.get(f"/api/benchmarks/{b['id']}/score", params={"run_id": run["id"]}).json()
    assert s["photos"][0]["name"]["structured"] is False
    # Provenance that did not pass all checks makes the model unavailable again.
    prov = app_client.settings.models_root / QARI_MANIFEST["dest"] / "PROVENANCE.json"
    prov.write_text(json.dumps({"all_checks_passed": False, "outputs": {}}))
    assert app_client.post(url, json={"provider": QARI_MANIFEST["provider"]}).status_code == 503


def test_training_export_excludes_test_graves(app_client, photos, monkeypatch):
    ids, retake = _ids(photos)
    app_client.post("/api/graves/scan")
    for pid in (ids[1], ids[6], retake):
        saved = app_client.put(f"/api/photos/{pid}/annotation", json=FULL_ANNOTATION)
        assert saved.status_code == 200, saved.text
        v = app_client.post(f"/api/photos/{pid}/annotation/verify",
                            json={"expected_version": saved.json()["version"]})
        assert v.status_code == 200, v.text
    _with_min(monkeypatch)
    b = _create(app_client, excluded_photo_ids=[ids[7]])
    app_client.post(f"/api/benchmarks/{b['id']}/items", json={"photo_ids": [ids[0], *ids[1:5]]})
    _ready_benchmark_existing(app_client, b["id"], [ids[0], *ids[1:5]])
    assert app_client.post(f"/api/benchmarks/{b['id']}/freeze").status_code == 200
    train = app_client.get("/api/export", params={"format": "jsonl"}).text.splitlines()
    shas = {json.loads(line)["image"]["file_name"]: json.loads(line)["split"] for line in train}
    by_id = {p["id"]: p["file_name"] for p in photos}
    assert set(shas) == {by_id[ids[6]]} and set(shas.values()) == {"train"}
    everything = app_client.get("/api/export", params={"format": "jsonl", "split": "all"}).text.splitlines()
    split = {json.loads(line)["image"]["file_name"]: json.loads(line)["split"] for line in everything}
    # The retake of a test photo is test data too, although it is not in the benchmark itself.
    assert split[by_id[retake]] == "test" and split[by_id[ids[1]]] == "test"


# -- provenance ------------------------------------------------------------------------------------

def _lora_fixture(tmp_path: Path, scale_override: float | None = None):
    rng = np.random.default_rng(0)
    base_t = {"model.language_model.layers.0.self_attn.q_proj.weight": rng.normal(size=(8, 6)).astype(np.float32),
              "model.visual.blocks.0.attn.qkv.weight": rng.normal(size=(9, 6)).astype(np.float32),
              "model.language_model.norm.weight": rng.normal(size=(6,)).astype(np.float32)}
    r, alpha = 2, 4
    a1, b1 = rng.normal(size=(r, 6)).astype(np.float32), rng.normal(size=(8, r)).astype(np.float32) * 0.1
    a2, b2 = rng.normal(size=(r, 6)).astype(np.float32), rng.normal(size=(9, r)).astype(np.float32) * 0.1
    adapter = {
        "base_model.model.model.language_model.layers.0.self_attn.q_proj.lora_A.weight": a1,
        "base_model.model.model.language_model.layers.0.self_attn.q_proj.lora_B.weight": b1,
        "base_model.model.model.visual.blocks.0.attn.qkv.lora_A.weight": a2,
        "base_model.model.model.visual.blocks.0.attn.qkv.lora_B.weight": b2,
    }
    scale = scale_override if scale_override is not None else alpha / r
    base_bf = {k: (provenance.to_bf16(v).astype(np.uint32) << 16).view(np.float32) for k, v in base_t.items()}
    merged = dict(base_bf)
    merged["model.language_model.layers.0.self_attn.q_proj.weight"] = base_bf["model.language_model.layers.0.self_attn.q_proj.weight"] + scale * b1 @ a1
    merged["model.visual.blocks.0.attn.qkv.weight"] = base_bf["model.visual.blocks.0.attn.qkv.weight"] + scale * b2 @ a2
    dirs = {n: tmp_path / n for n in ("base", "adapter", "merged")}
    for d in dirs.values():
        d.mkdir(parents=True)
    bf = {k: "BF16" for k in base_t}
    provenance.write_safetensors(dirs["base"] / "model.safetensors", base_bf, bf)
    provenance.write_safetensors(dirs["merged"] / "model-00001-of-00001.safetensors", merged, bf)
    provenance.write_safetensors(dirs["adapter"] / "adapter_model.safetensors", adapter)
    (dirs["adapter"] / "adapter_config.json").write_text(json.dumps({"r": r, "lora_alpha": alpha}))
    return dirs, merged, bf


def test_verify_merge_accepts_a_correct_merge(tmp_path):
    dirs, _, _ = _lora_fixture(tmp_path)
    rep = provenance.verify_merge(dirs["base"], dirs["adapter"], dirs["merged"])
    assert rep["passed"], rep["problems"]
    assert rep["targeted_checked"] == 2 and rep["untouched_identical"] == 1


def test_verify_merge_rejects_wrong_scale_and_tampered_tensors(tmp_path):
    dirs, _, _ = _lora_fixture(tmp_path / "a", scale_override=0.5)
    assert not provenance.verify_merge(dirs["base"], dirs["adapter"], dirs["merged"])["passed"]
    dirs, merged, bf = _lora_fixture(tmp_path / "b")
    merged["model.language_model.norm.weight"] = merged["model.language_model.norm.weight"] + 1
    provenance.write_safetensors(dirs["merged"] / "model-00001-of-00001.safetensors", merged, bf)
    rep = provenance.verify_merge(dirs["base"], dirs["adapter"], dirs["merged"])
    assert not rep["passed"] and rep["untouched_different"] == 1


def test_verify_files_and_provenance_record(tmp_path):
    (tmp_path / "small.json").write_text('{"a": 1}')
    (tmp_path / "big.bin").write_bytes(b"x" * 1000)
    entries = [{"name": "small.json", "size": 8, "git_blob_sha1": provenance.git_blob_sha1(tmp_path / "small.json")},
               {"name": "big.bin", "size": 1000, "sha256": provenance.sha256_file(tmp_path / "big.bin")}]
    assert all(r["ok"] for r in provenance.verify_files(entries, tmp_path))
    (tmp_path / "big.bin").write_bytes(b"y" * 1000)
    assert not all(r["ok"] for r in provenance.verify_files(entries, tmp_path))
    # git blob SHA-1 matches git's own definition
    assert provenance.git_blob_sha1(tmp_path / "small.json") == __import__("hashlib").sha1(b"blob 8\0{\"a\": 1}").hexdigest()


def test_build_manifest_pins_official_sources():
    m = json.loads((Path(__file__).parents[2] / "tools" / "qari-build" / "build_manifest.json").read_text("utf-8"))
    assert m["base"]["repo"] == "Qwen/Qwen3-VL-4B-Instruct" and len(m["base"]["commit"]) == 40
    assert m["adapter"]["repo"] == "NAMAA-Space/Qari-OCR-0.4.0-VL-4B-Instruct" and len(m["adapter"]["commit"]) == 40
    assert m["declared_base"]["weights_identical_to_official"] is True
    assert m["llama_cpp"]["tag"] == "b12776"
    names = {f["name"] for f in m["adapter"]["files"]}
    assert "training_args.bin" not in names  # pickle: never downloaded
    for f in m["base"]["files"] + m["adapter"]["files"]:
        assert f.get("sha256") or f.get("git_blob_sha1")
    assert any(f["path"] == "convert_hf_to_gguf.py" for f in m["llama_cpp"]["files"])
