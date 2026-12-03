"""Import exclusions: a folder marked excluded is never imported, by any import path."""
from __future__ import annotations

from .conftest import hash_tree


def _exclude(client, path, reason="superseded"):
    r = client.post("/api/exclusions", json={"path": str(path), "reason": reason})
    assert r.status_code == 200, r.text
    return r.json()["path"]


def test_excluded_folder_is_skipped_by_collection_import(client, collection_dir):
    before = hash_tree(collection_dir)
    _exclude(client, collection_dir / "Cem A")
    res = client.post("/api/import", json={"folder": str(collection_dir), "recursive": True}).json()
    assert res["added"] == 2 and res["excluded"] == 3
    assert {p["cemetery"] for p in client.get("/api/photos").json()} == {"Cem B"}
    assert hash_tree(collection_dir) == before


def test_excluded_folder_skipped_even_when_selected_or_imported_directly(client, collection_dir):
    _exclude(client, collection_dir / "Cem A")
    sel = client.post(
        "/api/import",
        json={"folder": str(collection_dir), "recursive": True, "only_folders": ["Cem A"]},
    ).json()
    direct = client.post("/api/import", json={"folder": str(collection_dir / "Cem A")}).json()
    assert sel["added"] == 0 and direct["added"] == 0 and direct["excluded"] == 3


def test_exclusion_is_case_insensitive_on_windows_paths(client, collection_dir):
    _exclude(client, str(collection_dir / "Cem A").upper())
    res = client.post("/api/import", json={"folder": str(collection_dir), "recursive": True}).json()
    assert res["excluded"] == 3


def test_exclusion_does_not_touch_already_imported_photos(client, collection_dir):
    client.post("/api/import", json={"folder": str(collection_dir), "recursive": True})
    _exclude(client, collection_dir / "Cem A")
    assert len(client.get("/api/photos").json()) == 5


def test_inventory_flags_excluded_and_importable_counts(client, collection_dir):
    _exclude(client, collection_dir / "Cem A")
    rep = client.post("/api/inventory/scan", json={"folder": str(collection_dir)}).json()
    cem = {c["name"]: c for c in rep["cemeteries"]}
    assert cem["Cem A"]["excluded"] is True and cem["Cem B"]["excluded"] is False
    assert rep["totals"]["excluded_photos"] == 3
    assert rep["totals"]["importable_new_photos"] == 2
    assert {f["folder"]: f["excluded"] for f in rep["folders"]}["Cem A"] is True


def test_exclusion_list_and_delete(client, collection_dir):
    stored = _exclude(client, collection_dir / "Cem A")
    assert [e["path"] for e in client.get("/api/exclusions").json()] == [stored]
    assert client.delete("/api/exclusions", params={"path": stored}).status_code == 200
    assert client.get("/api/exclusions").json() == []
    assert client.delete("/api/exclusions", params={"path": stored}).status_code == 404


def test_assign_cemetery_to_approved_set_without_reimport(client, collection_dir):
    """Mirrors the decision: approved photos are linked in place via a fixed cemetery name."""
    client.post("/api/import", json={"folder": str(collection_dir / "Cem A"), "cemetery_mode": "none"})
    res = client.post(
        "/api/import",
        json={
            "folder": str(collection_dir / "Cem A"),
            "cemetery_mode": "fixed",
            "cemetery_name": "Approved Cemetery",
            "link_existing_only": True,
        },
    ).json()
    assert res["added"] == 0 and res["cemeteries_assigned"] == 3 and res["sources_recorded"] == 0
    assert {p["cemetery"] for p in client.get("/api/photos").json()} == {"Approved Cemetery"}
