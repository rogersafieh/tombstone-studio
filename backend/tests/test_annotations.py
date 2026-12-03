from __future__ import annotations

import copy

import pytest

from app.schemas import FieldValue, normalize_text

from .conftest import FULL_ANNOTATION


def _url(pid: int) -> str:
    return f"/api/photos/{pid}/annotation"


def test_new_photo_is_pending_with_unset_fields(client, imported):
    ann = client.get(_url(imported[0]["id"])).json()
    assert ann["status"] == "pending" and ann["version"] == 0
    assert ann["full_name"] == {"value": "", "state": "unset"}
    assert ann["birth_date"]["calendar"] == "unknown"


def test_save_moves_to_in_progress_and_persists_arabic(client, imported):
    pid = imported[0]["id"]
    r = client.put(_url(pid), json=FULL_ANNOTATION)
    assert r.status_code == 200, r.text
    ann = r.json()
    assert ann["status"] == "in_progress" and ann["version"] == 1
    assert ann["full_name"]["value"] == "محمد بن أحمد الهاشمي"
    assert ann["inscription"]["value"].split("\n")[1] == "هذا قبر المرحوم [؟]"
    # Survives a fresh read (persistence)
    assert client.get(_url(pid)).json()["inscription"] == ann["inscription"]


def test_identical_save_is_noop(client, imported):
    pid = imported[0]["id"]
    v1 = client.put(_url(pid), json=FULL_ANNOTATION).json()["version"]
    v2 = client.put(_url(pid), json=FULL_ANNOTATION).json()["version"]
    assert v1 == v2 == 1


@pytest.mark.parametrize("state", ["unreadable", "not_present"])
def test_cannot_store_text_for_unreadable_or_missing(client, imported, state):
    r = client.put(_url(imported[0]["id"]), json={"full_name": {"value": "guess", "state": state}})
    assert r.status_code == 422
    assert "must be empty" in r.text


def test_typing_into_unset_field_marks_legible(client, imported):
    ann = client.put(_url(imported[0]["id"]), json={"grave_id": {"value": "A-12"}}).json()
    assert ann["grave_id"] == {"value": "A-12", "state": "legible"}


def test_verify_requires_every_field_resolved(client, imported):
    pid = imported[0]["id"]
    client.put(_url(pid), json={"full_name": {"value": "علي", "state": "legible"}})
    r = client.post(f"{_url(pid)}/verify", json={})
    assert r.status_code == 422
    fields = {p["field"] for p in r.json()["detail"]["problems"]}
    assert fields == {"language", "birth_date", "death_date", "inscription"}  # Grave ID is optional
    assert client.get(_url(pid)).json()["status"] == "in_progress"


def test_verify_rejects_empty_legible_field(client, imported):
    pid = imported[0]["id"]
    data = copy.deepcopy(FULL_ANNOTATION)
    data["full_name"] = {"value": "   ", "state": "legible"}
    client.put(_url(pid), json=data)
    r = client.post(f"{_url(pid)}/verify", json={})
    assert r.status_code == 422
    assert [p["field"] for p in r.json()["detail"]["problems"]] == ["full_name"]


def test_verify_then_edit_revokes_verification(client, imported):
    pid = imported[0]["id"]
    v = client.put(_url(pid), json=FULL_ANNOTATION).json()["version"]
    ver = client.post(f"{_url(pid)}/verify", json={"expected_version": v}).json()
    assert ver["status"] == "verified" and ver["verified_at"]
    edited = copy.deepcopy(FULL_ANNOTATION)
    edited["notes"] = "changed"
    after = client.put(_url(pid), json={**edited, "expected_version": ver["version"]}).json()
    assert after["status"] == "in_progress" and after["verified_at"] is None


def test_reopen(client, imported):
    pid = imported[0]["id"]
    client.put(_url(pid), json=FULL_ANNOTATION)
    client.post(f"{_url(pid)}/verify", json={})
    r = client.post(f"{_url(pid)}/reopen", json={}).json()
    assert r["status"] == "in_progress" and r["full_name"]["value"]


def test_version_conflict(client, imported):
    pid = imported[0]["id"]
    client.put(_url(pid), json={"notes": "first", "expected_version": 0})
    r = client.put(_url(pid), json={"notes": "stale tab", "expected_version": 0})
    assert r.status_code == 409
    assert r.json()["detail"]["current_version"] == 1


def test_revisions_are_recorded(client, imported):
    pid = imported[0]["id"]
    client.put(_url(pid), json={"notes": "a"})
    client.put(_url(pid), json={"notes": "b"})
    revs = client.get(f"{_url(pid)}/revisions").json()
    assert [r["version"] for r in revs] == [2, 1]
    assert revs[0]["data"]["notes"] == "b"


def test_invalid_enum_rejected(client, imported):
    r = client.put(_url(imported[0]["id"]), json={"birth_date": {"value": "1990", "calendar": "julian"}})
    assert r.status_code == 422


def test_normalize_text_preserves_arabic_characters():
    s = "  أَحْمَد  \r\nإبراهيم   \n"
    assert normalize_text(s) == "أَحْمَد\nإبراهيم"


def test_field_value_model_rules():
    assert FieldValue(value="x").state.value == "legible"
    with pytest.raises(ValueError):
        FieldValue(value="x", state="unreadable")
