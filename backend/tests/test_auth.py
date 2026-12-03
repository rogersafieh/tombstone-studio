"""Authentication, sessions, CSRF, rate limiting, role enforcement and data exposure (Phase 3)."""
from __future__ import annotations

import dataclasses
import re
import sqlite3
from datetime import timedelta

import pytest
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient

from app.db import closing_conn
from app.main import create_app
from app.security import PUBLIC_API
from app.services import auth

from .conftest import PASSWORD, add_user, sign_in

# Endpoints an annotator may call. Everything else must answer 403 (or 401 before sign-in).
ANNOTATOR_ALLOWED = {
    ("GET", "/api/health"),
    ("POST", "/api/auth/login"),
    ("POST", "/api/auth/logout"),
    ("GET", "/api/auth/me"),
    ("POST", "/api/auth/change-password"),
    ("GET", "/api/photos"),
    ("GET", "/api/photos/{photo_id}"),
    ("GET", "/api/photos/{photo_id}/image"),
    ("GET", "/api/photos/{photo_id}/enhanced"),
    ("GET", "/api/photos/{photo_id}/annotation"),
    ("PUT", "/api/photos/{photo_id}/annotation"),
    ("GET", "/api/photos/{photo_id}/annotation/revisions"),
    ("POST", "/api/photos/{photo_id}/lock"),
    ("DELETE", "/api/photos/{photo_id}/lock"),
    ("POST", "/api/photos/{photo_id}/submit"),
    ("GET", "/api/my/assignments"),
    ("GET", "/api/my/progress"),
}
# Administrator-only (researchers get 403 too).
ADMIN_ONLY = re.compile(
    r"^/api/(admin/|import|inventory/|exclusions|photos/integrity|legacy/import)"
)


def _walk(routes):
    for r in routes:
        inner = getattr(r, "original_router", None)  # FastAPI keeps included routers un-flattened
        if inner is not None:
            yield from _walk(inner.routes)
        else:
            yield r


def _routes(app) -> list[tuple[str, str]]:
    out = []
    for r in _walk(app.routes):
        if isinstance(r, APIRoute) and r.path.startswith("/api"):
            for m in sorted(r.methods - {"HEAD", "OPTIONS"}):
                out.append((m, r.path))
    return out


def _call(c: TestClient, method: str, path: str):
    url = re.sub(r"\{[^}]+\}", "1", path)
    return c.request(method, url, json={} if method in ("POST", "PUT", "PATCH") else None)


def test_every_api_route_requires_sign_in(client, anon):
    routes = _routes(client.app)
    assert len(routes) > 60
    for method, path in routes:
        if (method, path) in PUBLIC_API:
            continue
        r = _call(anon, method, path)
        assert r.status_code == 401, f"{method} {path} answered {r.status_code} without a session"


def test_annotators_are_refused_everywhere_outside_their_allow_list(client, user_client):
    ann = user_client("amal", "annotator")
    checked = 0
    for method, path in _routes(client.app):
        if (method, path) in ANNOTATOR_ALLOWED:
            continue
        r = _call(ann, method, path)
        assert r.status_code == 403, f"annotator got {r.status_code} on {method} {path}"
        checked += 1
    assert checked > 50  # benchmark, legacy, AI, predictions, export, dashboard, admin, import, ...


def test_researchers_are_refused_administration(client, user_client):
    res = user_client("rana", "researcher")
    admin_routes = [(m, p) for m, p in _routes(client.app) if ADMIN_ONLY.match(p)]
    assert len(admin_routes) > 15
    for method, path in admin_routes:
        assert _call(res, method, path).status_code == 403, f"researcher reached {method} {path}"
    assert res.get("/api/dashboard").status_code == 200
    assert res.get("/api/benchmarks").status_code == 200


def test_there_is_no_public_registration(client, anon):
    paths = [p for _, p in _routes(client.app)]
    assert not [p for p in paths if re.search(r"regist|sign-?up", p)]
    r = anon.post("/api/admin/users", json={"username": "eve", "role": "admin"})
    assert r.status_code == 401


def test_login_logout_and_identical_failures(client, anon, settings):
    add_user(settings, "salma", "annotator")
    wrong = anon.post("/api/auth/login", json={"username": "salma", "password": "wrong password!"})
    unknown = anon.post("/api/auth/login", json={"username": "nobody", "password": "wrong password!"})
    assert wrong.status_code == unknown.status_code == 401
    assert wrong.json()["detail"]["message"] == unknown.json()["detail"]["message"] == "Invalid user name or password."
    body = sign_in(anon, "salma")
    assert body["user"]["role"] == "annotator" and body["csrf_token"]
    cookie = anon.cookies.get(auth.SESSION_COOKIE)
    assert cookie and len(cookie) >= 40
    me = anon.get("/api/auth/me")
    assert me.status_code == 200 and me.json()["user"]["username"] == "salma"
    assert anon.post("/api/auth/logout").status_code == 200
    assert anon.get("/api/auth/me").status_code == 401


def test_session_cookie_is_httponly_and_samesite_strict(anon, settings, client):
    add_user(settings, "hadi", "annotator")
    r = anon.post("/api/auth/login", json={"username": "hadi", "password": PASSWORD})
    sc = r.headers["set-cookie"].lower()
    assert "httponly" in sc and "samesite=strict" in sc and "path=/" in sc
    with closing_conn(settings.db_path) as conn:
        stored = conn.execute("SELECT s.token_hash FROM sessions s JOIN users u ON u.id=s.user_id"
                              " WHERE u.username='hadi'").fetchone()[0]
    token = anon.cookies.get(auth.SESSION_COOKIE)
    assert stored == auth.token_hash(token) and token not in stored  # only the hash is stored


def test_login_rate_limit_per_user(client, anon, settings):
    add_user(settings, "nour", "annotator")
    for _ in range(settings.login_max_failures_user):
        assert anon.post("/api/auth/login", json={"username": "nour", "password": "not it at all"}).status_code == 401
    r = anon.post("/api/auth/login", json={"username": "nour", "password": PASSWORD})  # even the right one
    assert r.status_code == 429 and int(r.headers["retry-after"]) > 0
    # An administrator's password reset lifts the lockout (the person gets a one-time password).
    uid = next(u["id"] for u in client.get("/api/admin/users").json() if u["username"] == "nour")
    temp = client.post(f"/api/admin/users/{uid}/reset-password").json()["temporary_password"]
    assert anon.post("/api/auth/login", json={"username": "nour", "password": temp}).status_code == 200
    anon.post("/api/auth/logout")
    add_user(settings, "nour2", "annotator")
    for _ in range(settings.login_max_failures_user):
        anon.post("/api/auth/login", json={"username": "nour2", "password": "not it at all"})
    # Once the window has passed the account works again.
    with closing_conn(settings.db_path) as conn:
        old = auth.iso(auth.utcnow() - timedelta(minutes=settings.login_window_minutes + 1))
        conn.execute("UPDATE login_attempts SET at=? WHERE username='nour2'", (old,))
        conn.commit()
    sign_in(anon, "nour2")


def test_login_rate_limit_per_address(client, anon, settings):
    for i in range(settings.login_max_failures_ip):
        anon.post("/api/auth/login", json={"username": f"guess{i}", "password": "not it at all"})
    add_user(settings, "zaid", "annotator")
    r = anon.post("/api/auth/login", json={"username": "zaid", "password": PASSWORD})
    assert r.status_code == 429 and "address" in r.json()["detail"]["message"]


def test_sessions_expire_when_idle_and_at_the_latest_after_max_hours(client, settings):
    me = client.get("/api/auth/me").json()
    assert me["session"]["idle_minutes"] == settings.session_idle_minutes
    with closing_conn(settings.db_path) as conn:
        idle = auth.iso(auth.utcnow() - timedelta(minutes=settings.session_idle_minutes + 1))
        conn.execute("UPDATE sessions SET last_seen_at=?", (idle,))
        conn.commit()
    r = client.get("/api/auth/me")
    assert r.status_code == 401 and r.json()["detail"]["auth"] == "expired"

    sign_in(client, "tester")
    with closing_conn(settings.db_path) as conn:
        conn.execute("UPDATE sessions SET expires_at=? WHERE revoked_at IS NULL",
                     (auth.iso(auth.utcnow() - timedelta(seconds=1)),))
        conn.commit()
    assert client.get("/api/photos").status_code == 401


def test_csrf_token_and_origin_are_required_for_changes(client, imported):
    pid = imported[0]["id"]
    token = client.headers.pop("X-CSRF-Token")
    r = client.put(f"/api/photos/{pid}/annotation", json={"notes": "x"})
    assert r.status_code == 403 and r.json()["detail"]["csrf"]
    r = client.put(f"/api/photos/{pid}/annotation", json={"notes": "x"}, headers={"X-CSRF-Token": "forged"})
    assert r.status_code == 403
    r = client.put(f"/api/photos/{pid}/annotation", json={"notes": "x"},
                   headers={"X-CSRF-Token": token, "Origin": "https://evil.example"})
    assert r.status_code == 403
    assert client.get(f"/api/photos/{pid}/annotation").status_code == 200  # reads need no token
    r = client.put(f"/api/photos/{pid}/annotation", json={"notes": "x"},
                   headers={"X-CSRF-Token": token, "Origin": "http://testserver"})
    assert r.status_code == 200


def test_login_from_a_foreign_origin_is_refused(client, anon):
    r = anon.post("/api/auth/login", json={"username": "tester", "password": PASSWORD},
                  headers={"Origin": "https://evil.example"})
    assert r.status_code == 403


def test_one_time_password_must_be_changed_first(client, anon):
    r = client.post("/api/admin/users", json={"username": "lina", "display_name": "Lina", "role": "annotator"})
    assert r.status_code == 201
    temp = r.json()["temporary_password"]
    assert temp and r.json()["user"]["must_change_password"]
    body = sign_in(anon, "lina", temp)
    assert body["user"]["must_change_password"]
    blocked = anon.get("/api/photos")
    assert blocked.status_code == 403 and blocked.json()["detail"]["password_change_required"]
    weak = anon.post("/api/auth/change-password", json={"current_password": temp, "new_password": "lina12345678"})
    assert weak.status_code == 422  # contains the user name
    ok = anon.post("/api/auth/change-password", json={"current_password": temp, "new_password": "olive tree 1948 stone"})
    assert ok.status_code == 200
    assert anon.get("/api/photos").status_code == 200
    other = TestClient(client.app)
    assert other.post("/api/auth/login", json={"username": "lina", "password": temp}).status_code == 401
    sign_in(other, "lina", "olive tree 1948 stone")
    other.close()


def test_disabling_an_account_ends_its_sessions(client, user_client, settings):
    ann = user_client("omar", "annotator")
    uid = ann.get("/api/auth/me").json()["user"]["id"]
    assert client.patch(f"/api/admin/users/{uid}", json={"active": False}).status_code == 200
    assert ann.get("/api/my/assignments").status_code == 401
    again = TestClient(client.app)
    assert again.post("/api/auth/login", json={"username": "omar", "password": PASSWORD}).status_code == 401
    again.close()


def test_admin_cannot_lock_themselves_or_the_team_out(client):
    me = client.get("/api/auth/me").json()["user"]
    assert client.patch(f"/api/admin/users/{me['id']}", json={"active": False}).status_code == 422
    assert client.patch(f"/api/admin/users/{me['id']}", json={"role": "researcher"}).status_code == 422


def test_reset_password_revokes_sessions_and_issues_a_one_time_password(client, user_client):
    ann = user_client("yara", "annotator")
    uid = ann.get("/api/auth/me").json()["user"]["id"]
    r = client.post(f"/api/admin/users/{uid}/reset-password")
    assert r.status_code == 200 and r.json()["temporary_password"]
    assert ann.get("/api/auth/me").status_code == 401


def test_passwords_are_scrypt_hashed_with_salt(settings):
    h1, h2 = auth.hash_password("same password 1", 2**10), auth.hash_password("same password 1", 2**10)
    assert h1.startswith("scrypt$1024$8$1$") and h1 != h2
    assert auth.verify_password("same password 1", h1) and not auth.verify_password("same password 2", h1)
    # NFC: a pre-composed and a decomposed accent are the same password.
    assert auth.verify_password("café au lait 99", auth.hash_password("café au lait 99", 2**10))
    assert auth.password_problems("short", "x") and auth.password_problems("password123", "x")
    assert not auth.password_problems(auth.generate_password(), "anyone")


def test_password_hash_is_upgraded_on_login(client, anon, settings):
    with closing_conn(settings.db_path) as conn:
        auth.create_user(conn, settings, "maya", "annotator", password=PASSWORD, must_change=False)
        conn.execute("UPDATE users SET password_hash=? WHERE username='maya'", (auth.hash_password(PASSWORD, 2**4),))
        conn.commit()
    sign_in(anon, "maya")
    with closing_conn(settings.db_path) as conn:
        stored = conn.execute("SELECT password_hash FROM users WHERE username='maya'").fetchone()[0]
    assert stored.startswith(f"scrypt${settings.password_hash_n}$")


def test_first_start_creates_admin_with_one_time_password_file(settings):
    s = dataclasses.replace(settings, bootstrap_admin=True)
    with TestClient(create_app(s)) as c:
        text = s.initial_password_file.read_text(encoding="utf-8")
        pw = re.search(r"One-time password:\s+(\S+)", text).group(1)
        body = sign_in(c, "admin", pw)
        assert body["user"]["must_change_password"] and body["user"]["role"] == "admin"
        r = c.post("/api/auth/change-password", json={"current_password": pw, "new_password": "cedar valley 2026"})
        assert r.status_code == 200
        assert not s.initial_password_file.exists()
    with TestClient(create_app(s)):
        assert not s.initial_password_file.exists()  # not created again once accounts exist


def test_paths_and_file_names_are_not_exposed(client, user_client, imported):
    pid = imported[0]["id"]
    admin_view = client.get(f"/api/photos/{pid}").json()
    assert admin_view["original_path"]  # administrators manage the collection
    res = user_client("rami", "researcher")
    view = res.get(f"/api/photos/{pid}").json()
    assert view["original_path"] == "" and view["source_folder"] == ""
    assert all(":" not in s["path"] and "\\" not in s["path"] and "/" not in s["path"] for s in view["sources"])
    assert res.get("/api/export/summary").json()["export_dir"] == "data/exports"
    ann = user_client("dana", "annotator")
    uid = ann.get("/api/auth/me").json()["user"]["id"]
    client.post("/api/admin/assignments", json={"user_id": uid, "photo_ids": [pid]})
    v = ann.get(f"/api/photos/{pid}").json()
    assert v["file_name"] == f"Photo {pid}" and v["original_path"] == v["relative_path"] == v["sha256"] == ""
    assert v["sources"] == [] and v["counterparts"] == []
    listing = ann.get("/api/photos").json()
    assert [p["file_name"] for p in listing] == [f"Photo {pid}"] and listing[0]["relative_path"] == ""


def test_missing_original_error_hides_the_path_from_non_admins(client, user_client, imported, photo_dir):
    pid = next(p["id"] for p in imported if p["file_name"] == "IMG_0002.jpg")
    res = user_client("rima", "researcher")
    (photo_dir / "IMG_0002.jpg").rename(photo_dir / "moved.jpg")  # test data only
    try:
        r = res.get(f"/api/photos/{pid}/image", params={"size": "full"})
        assert r.status_code == 404 and str(photo_dir) not in r.text and "IMG_0002" not in r.text
    finally:
        (photo_dir / "moved.jpg").rename(photo_dir / "IMG_0002.jpg")


def test_audit_trail_records_security_events_and_is_append_only(client, anon, user_client, settings):
    anon.post("/api/auth/login", json={"username": "tester", "password": "wrong password!"})
    ann = user_client("sami", "annotator")
    ann.get("/api/dashboard")  # refused
    client.post("/api/admin/users", json={"username": "newbie", "role": "researcher"})
    log = client.get("/api/admin/audit", params={"limit": 100}).json()
    actions = {e["action"] for e in log["entries"]}
    assert {"auth.login", "auth.login_failed", "denied", "user.create"} <= actions
    denied = next(e for e in log["entries"] if e["action"] == "denied")
    assert denied["username"] == "sami" and denied["target_id"] == "GET /api/dashboard"
    with closing_conn(settings.db_path) as conn:
        with pytest.raises(sqlite3.IntegrityError, match="append-only"):
            conn.execute("UPDATE audit_log SET action='x'")
        with pytest.raises(sqlite3.IntegrityError, match="append-only"):
            conn.execute("DELETE FROM audit_log")


def test_security_headers_and_no_api_docs(client):
    r = client.get("/api/auth/me")
    assert r.headers["x-content-type-options"] == "nosniff"
    assert r.headers["x-frame-options"] == "DENY"
    assert "frame-ancestors 'none'" in r.headers["content-security-policy"]
    assert r.headers["cache-control"] == "no-store"
    assert client.get("/openapi.json").status_code == 404
    assert client.get("/docs").status_code == 404
