from __future__ import annotations

from pathlib import Path

import pytest
from PIL import Image

from .conftest import REAL_PHOTO_DIR, hash_tree


def test_health(client):
    assert client.get("/api/health").json()["status"] == "ok"


def test_default_folder(client, photo_dir):
    r = client.get("/api/import/default").json()
    assert r["folder"] == str(photo_dir) and r["exists"] is True
    assert "collection" in r


def test_import_supported_formats_and_reports_errors(client, photo_dir):
    r = client.post("/api/import", json={"folder": str(photo_dir)})
    assert r.status_code == 200
    body = r.json()
    assert body["added"] == 3  # HEIC, JPG, PNG (non-recursive)
    assert body["unsupported"] == 1  # notes.txt
    assert [e["file"] for e in body["errors"]] == ["broken.jpg"]
    names = [p["file_name"] for p in client.get("/api/photos").json()]
    assert names == ["IMG_0001.HEIC", "IMG_0002.jpg", "IMG_0010.png"]  # natural order


def test_import_recursive(client, photo_dir):
    body = client.post("/api/import", json={"folder": str(photo_dir), "recursive": True}).json()
    assert body["added"] == 4


def test_reimport_is_idempotent(client, photo_dir):
    client.post("/api/import", json={"folder": str(photo_dir)})
    body = client.post("/api/import", json={"folder": str(photo_dir)}).json()
    assert body["added"] == 0 and body["duplicates"] == 3 and body["total_photos"] == 3


def test_import_relocated_folder_keeps_annotations(client, photo_dir, tmp_path):
    client.post("/api/import", json={"folder": str(photo_dir)})
    pid = client.get("/api/photos").json()[0]["id"]
    client.put(f"/api/photos/{pid}/annotation", json={"notes": "keep me"})
    moved = tmp_path / "moved"
    photo_dir.rename(moved)
    body = client.post("/api/import", json={"folder": str(moved)}).json()
    assert body["relocated"] == 3 and body["added"] == 0
    detail = client.get(f"/api/photos/{pid}").json()
    assert detail["file_available"] and detail["annotation"]["notes"] == "keep me"


@pytest.mark.parametrize("folder", ["C:/definitely/not/here", ""])
def test_import_bad_folder(client, folder):
    r = client.post("/api/import", json={"folder": folder})
    assert r.status_code in (400, 422)


def test_originals_never_modified(client, photo_dir):
    before = hash_tree(photo_dir)
    client.post("/api/import", json={"folder": str(photo_dir), "recursive": True})
    for p in client.get("/api/photos").json():
        for size in ("thumb", "preview", "full"):
            assert client.get(f"/api/photos/{p['id']}/image?size={size}").status_code == 200
        for mode in ("clahe", "gray_clahe", "sharpen", "threshold", "emboss"):
            assert client.get(f"/api/photos/{p['id']}/enhanced?mode={mode}").status_code == 200
        client.put(f"/api/photos/{p['id']}/annotation", json={"notes": "x"})
    assert hash_tree(photo_dir) == before
    integrity = client.post("/api/photos/integrity").json()
    assert integrity["ok"] == 4 and not integrity["missing"] and not integrity["modified"]


def test_derived_images_go_to_cache_only(client, imported, settings, photo_dir):
    r = client.get(f"/api/photos/{imported[0]['id']}/image?size=thumb")
    assert r.headers["content-type"] == "image/jpeg"
    cached = list(settings.cache_dir.rglob("*.jpg"))
    assert cached and all(settings.cache_dir in p.parents for p in cached)
    assert not any(p.suffix == ".jpg" and "_thumb" in p.name for p in photo_dir.rglob("*"))


def test_thumbnail_respects_size_and_heic_orientation(client, imported, settings):
    heic = next(p for p in imported if p["file_name"].endswith(".HEIC"))
    client.get(f"/api/photos/{heic['id']}/image?size=thumb")
    thumb = next(settings.cache_dir.rglob("*_thumb.jpg"))
    with Image.open(thumb) as img:
        assert max(img.size) == 128 and img.size[1] > img.size[0]  # portrait preserved


def test_missing_original_returns_clear_404(client, imported, photo_dir):
    pid = imported[0]["id"]
    (photo_dir / imported[0]["file_name"]).unlink()
    r = client.get(f"/api/photos/{pid}/image?size=preview")
    assert r.status_code == 404 and "not found" in r.json()["detail"].lower()
    assert client.get(f"/api/photos/{pid}").json()["file_available"] is False


def test_enhanced_rejects_thumb_and_unknown_mode(client, imported):
    pid = imported[0]["id"]
    assert client.get(f"/api/photos/{pid}/enhanced?mode=clahe&size=thumb").status_code == 400
    assert client.get(f"/api/photos/{pid}/enhanced?mode=magic").status_code == 422


def test_unknown_photo_404(client):
    assert client.get("/api/photos/999").status_code == 404
    assert client.get("/api/photos/999/image").status_code == 404


def test_neighbors(client, imported):
    ids = [p["id"] for p in imported]
    mid = client.get(f"/api/photos/{ids[1]}").json()["neighbors"]
    assert mid["prev_id"] == ids[0] and mid["next_id"] == ids[2]
    assert mid["position"] == 2 and mid["total"] == 3
    first = client.get(f"/api/photos/{ids[0]}").json()["neighbors"]
    assert first["prev_id"] is None and first["next_unverified_id"] == ids[1]


def test_search_and_filter(client, imported):
    pid = imported[2]["id"]
    client.put(f"/api/photos/{pid}/annotation", json={"full_name": {"value": "فاطمة", "state": "legible"}})
    assert [p["id"] for p in client.get("/api/photos", params={"q": "فاطمة"}).json()] == [pid]
    assert len(client.get("/api/photos?status=pending").json()) == 2
    assert len(client.get("/api/photos?status=in_progress").json()) == 1


@pytest.mark.skipif(not REAL_PHOTO_DIR.is_dir(), reason="real photo folder not present")
def test_real_heic_photo_decodes(tmp_path):
    """Smoke test against one real research photo (read-only)."""
    from app.services.imaging import ImageCache, ImageSize, probe, sha256_file

    src = sorted(REAL_PHOTO_DIR.glob("*.HEIC"))[0]
    before = sha256_file(src)
    info = probe(src)
    cache = ImageCache(tmp_path, 200, 800, 85)
    out = cache.derived(src, before, ImageSize.PREVIEW)
    with Image.open(out) as img:
        assert max(img.size) == 800
        assert (img.size[0] > img.size[1]) == (info["width"] > info["height"])
    assert sha256_file(src) == before
    assert Path(out).parent.parent == tmp_path
