from __future__ import annotations

import hashlib
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from PIL import Image, ImageDraw
from pillow_heif import register_heif_opener

from app.config import Settings
from app.db import closing_conn
from app.main import create_app
from app.services import auth

register_heif_opener()

PASSWORD = "correct horse battery"  # test accounts only


def add_user(settings: Settings, username: str, role: str, password: str = PASSWORD,
             must_change: bool = False) -> dict:
    with closing_conn(settings.db_path) as conn:
        row = conn.execute("SELECT * FROM users WHERE username=?", (username,)).fetchone()
        if row is not None:
            return auth.public_user(row)
        user, _ = auth.create_user(conn, settings, username, role, password=password, created_by="test",
                                   must_change=must_change)
    return user


def sign_in(c: TestClient, username: str, password: str = PASSWORD) -> dict:
    r = c.post("/api/auth/login", json={"username": username, "password": password})
    assert r.status_code == 200, r.text
    c.headers["X-CSRF-Token"] = r.json()["csrf_token"]
    return r.json()

REAL_PHOTO_DIR = Path(r"C:\TombstoneAI\photos final")


def _make_image(path: Path, fmt: str, size=(640, 480), color=(120, 110, 100)) -> None:
    img = Image.new("RGB", size, color)
    d = ImageDraw.Draw(img)
    d.rectangle([40, 40, size[0] - 40, size[1] - 40], outline=(20, 20, 20), width=6)
    d.line([60, size[1] // 2, size[0] - 60, size[1] // 2], fill=(10, 10, 10), width=4)
    img.save(path, fmt)


def hash_tree(folder: Path) -> dict[str, tuple[str, float]]:
    return {
        p.name: (hashlib.sha256(p.read_bytes()).hexdigest(), p.stat().st_mtime)
        for p in folder.rglob("*")
        if p.is_file()
    }


@pytest.fixture
def photo_dir(tmp_path: Path) -> Path:
    d = tmp_path / "photos"
    (d / "sub").mkdir(parents=True)
    _make_image(d / "IMG_0002.jpg", "JPEG")
    _make_image(d / "IMG_0010.png", "PNG", color=(90, 90, 90))
    _make_image(d / "IMG_0001.HEIC", "HEIF", size=(480, 640), color=(150, 140, 120))
    _make_image(d / "sub" / "IMG_0003.jpeg", "JPEG", color=(60, 70, 80))
    (d / "notes.txt").write_text("not an image", encoding="utf-8")
    (d / "broken.jpg").write_bytes(b"this is not a jpeg")
    return d


@pytest.fixture
def settings(tmp_path: Path, photo_dir: Path) -> Settings:
    return Settings(
        data_dir=tmp_path / "data",
        default_photo_dir=photo_dir,
        frontend_dist=tmp_path / "no-frontend",
        annotator="tester",
        thumb_size=128,
        preview_size=400,
        warm_cache_on_import=False,
        models_root=tmp_path / "models",  # never touch the real downloaded model in tests
        vlm_idle_unload_s=0,
        password_hash_n=2**10,  # fast hashing in tests (production: 2**15)
        bootstrap_admin=False,
        backup_interval_hours=0,
        bulk_worker=False,  # tests drive the bulk AI worker step by step (BulkTranscription.step)
    )


@pytest.fixture(autouse=True)
def _no_real_gemini_key(monkeypatch):
    """Tests must never find (or use) a real API key from the developer's environment."""
    for name in ("TOMBSTONE_GEMINI_API_KEY", "GEMINI_API_KEY", "GOOGLE_API_KEY"):
        monkeypatch.delenv(name, raising=False)


@pytest.fixture
def app_instance(settings: Settings):
    return create_app(settings)


@pytest.fixture
def client(app_instance, settings: Settings):
    """Signed in as the administrator 'tester' (CSRF header set)."""
    with TestClient(app_instance) as c:
        add_user(settings, "tester", "admin")
        sign_in(c, "tester")
        yield c


@pytest.fixture
def anon(app_instance, client):
    """A second browser with no session (the app is already started by ``client``)."""
    c = TestClient(app_instance)
    yield c
    c.close()


@pytest.fixture
def user_client(app_instance, settings: Settings, client):
    """Factory: a separate signed-in browser for a (new) user of the given role."""
    made: list[TestClient] = []

    def make(username: str, role: str = "annotator") -> TestClient:
        add_user(settings, username, role)
        c = TestClient(app_instance)
        sign_in(c, username)
        made.append(c)
        return c

    yield make
    for c in made:
        c.close()


@pytest.fixture
def imported(client: TestClient, photo_dir: Path) -> list[dict]:
    r = client.post("/api/import", json={"folder": str(photo_dir)})
    assert r.status_code == 200, r.text
    return client.get("/api/photos").json()


FULL_ANNOTATION = {
    "language": "arabic",
    "full_name": {"value": "محمد بن أحمد الهاشمي", "state": "legible"},
    "birth_date": {"value": "١٣٥٠ هـ", "state": "legible", "calendar": "hijri"},
    "death_date": {"value": "", "state": "unreadable", "calendar": "unknown"},
    "inscription": {
        "value": "بسم الله الرحمن الرحيم\nهذا قبر المرحوم [؟]",
        "state": "partially_legible",
    },
    "grave_id": {"value": "", "state": "not_present"},
    "notes": "Lower third eroded.",
}


@pytest.fixture
def collection_dir(tmp_path: Path) -> Path:
    """Multi-cemetery collection mirroring the real layout (iPhone pairs, sidecars, extra copies)."""
    root = tmp_path / "collection"
    a, b, extra_b = root / "Cem A", root / "Cem B", root / "extra copies" / "Cem B"
    for d in (a, b, extra_b):
        d.mkdir(parents=True)
    _make_image(a / "IMG_0001.HEIC", "HEIF", size=(480, 640), color=(150, 140, 120))
    _make_image(a / "IMG_E0001.HEIC", "HEIF", size=(480, 640), color=(170, 160, 140))  # edited copy
    _make_image(a / "IMG_0002.HEIC", "HEIF", size=(480, 640), color=(90, 80, 70))
    (a / "IMG_0001.AAE").write_text("<plist/>", encoding="utf-8")
    (a / "IMG_0001.MOV").write_bytes(bytes(64))
    _make_image(b / "100 - שרה.jpg", "JPEG", color=(60, 70, 80))  # Hebrew file name
    (b / "101 - سارة.jpg").write_bytes((b / "100 - שרה.jpg").read_bytes())
    (extra_b / "100 - שרה.jpg").write_bytes((b / "100 - שרה.jpg").read_bytes())
    _make_image(b / "200.png", "PNG", color=(20, 90, 20))
    return root
