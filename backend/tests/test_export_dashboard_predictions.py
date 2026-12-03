from __future__ import annotations

import json
from pathlib import Path

import pytest

from app.predictions import PredictionOutput, PredictionProvider, registry

from .conftest import FULL_ANNOTATION


def _verify(client, pid):
    client.put(f"/api/photos/{pid}/annotation", json=FULL_ANNOTATION)
    r = client.post(f"/api/photos/{pid}/annotation/verify", json={})
    assert r.status_code == 200, r.text


def test_dashboard_counts(client, imported):
    _verify(client, imported[0]["id"])
    client.put(f"/api/photos/{imported[1]['id']}/annotation", json={"notes": "wip"})
    d = client.get("/api/dashboard").json()
    assert d["total"] == 3
    assert d["counts"] == {"pending": 1, "in_progress": 1, "verified": 1}
    assert d["percent_verified"] == 33.3
    assert d["field_states"]["death_date"]["unreadable"] == 1
    assert d["next_photo_id"] == imported[1]["id"]  # in-progress first
    assert len(d["verified_per_day"]) == 1


def test_dashboard_empty(client):
    d = client.get("/api/dashboard").json()
    assert d["total"] == 0 and d["percent_verified"] == 0.0 and d["next_photo_id"] is None


def test_export_jsonl_only_verified(client, imported, settings):
    _verify(client, imported[1]["id"])
    client.put(f"/api/photos/{imported[0]['id']}/annotation", json=FULL_ANNOTATION)  # not verified
    r = client.get("/api/export?format=jsonl")
    assert r.status_code == 200
    assert r.headers["x-record-count"] == "1"
    lines = r.content.decode("utf-8").strip().split("\n")
    assert len(lines) == 1
    rec = json.loads(lines[0])
    assert rec["image"]["file_name"] == imported[1]["file_name"]
    assert rec["source"] == "manual_ground_truth"
    gt = rec["ground_truth"]
    assert gt["full_name"] == {"value": "محمد بن أحمد الهاشمي", "state": "legible"}
    assert gt["death_date"] == {"value": None, "state": "unreadable", "calendar": "unknown"}
    assert gt["grave_id"]["value"] is None
    assert len(rec["image"]["sha256"]) == 64
    # A copy is saved in the export directory
    assert (settings.export_dir / r.headers["x-saved-path"]).is_file()


def test_export_json_document(client, imported):
    for p in imported:
        _verify(client, p["id"])
    doc = client.get("/api/export?format=json").json()
    assert doc["record_count"] == 3 and len(doc["records"]) == 3
    assert "unset" not in doc["field_states"]


def test_export_empty_and_bad_format(client, imported):
    assert client.get("/api/export?format=jsonl").content == b""
    assert client.get("/api/export?format=csv").status_code == 422
    assert client.get("/api/export/summary").json()["verified"] == 0


class _FakeProvider(PredictionProvider):
    name = "fake"
    display_name = "Fake OCR"

    def is_available(self) -> bool:
        return True

    def predict(self, image_path: Path) -> PredictionOutput:
        assert image_path.is_file()
        return PredictionOutput(
            model="fake-1", fields={"full_name": {"value": "اسم متوقع", "state": "legible"}}
        )


@pytest.fixture
def fake_provider():
    registry.register(_FakeProvider())
    yield
    registry.unregister("fake")


def test_providers_list_without_installed_models(client):
    names = {p["name"]: p for p in client.get("/api/predictions/providers").json()}
    assert {"qwen3_5_4b_local", "gemini", "classical_ocr"} <= names.keys()
    assert names["qwen3_5_4b_local"]["planned"] is False  # implemented, but files not installed
    assert not any(p["available"] for p in names.values())


def test_unavailable_provider_503(client, imported):
    assert client.post(f"/api/photos/{imported[0]['id']}/predictions/gemini").status_code == 503


def test_predictions_are_kept_separate_from_ground_truth(client, imported, fake_provider):
    pid = imported[0]["id"]
    assert client.post(f"/api/photos/{pid}/predictions/fake").status_code == 200
    preds = client.get(f"/api/photos/{pid}/predictions").json()
    assert preds[0]["fields"]["full_name"]["value"] == "اسم متوقع"
    ann = client.get(f"/api/photos/{pid}/annotation").json()
    assert ann["full_name"]["value"] == "" and ann["status"] == "pending"
    _verify(client, pid)
    exported = client.get("/api/export?format=jsonl").content.decode("utf-8")
    assert "اسم متوقع" not in exported
