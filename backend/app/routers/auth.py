"""Sign in / out, the current user, and password changes. There is no registration endpoint."""
from __future__ import annotations

import sqlite3

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, Field

from ..config import Settings
from ..deps import get_conn, get_settings
from ..security import ANY_ROLE, client_ip
from ..services import auth
from ..services.auth import Principal

router = APIRouter(prefix="/api/auth", tags=["auth"])


class LoginRequest(BaseModel):
    username: str = Field(min_length=1, max_length=80)
    password: str = Field(min_length=1, max_length=auth.MAX_PASSWORD_LENGTH)


class PasswordChange(BaseModel):
    current_password: str = Field(min_length=1, max_length=auth.MAX_PASSWORD_LENGTH)
    new_password: str = Field(min_length=1, max_length=auth.MAX_PASSWORD_LENGTH)


def _session_info(user: Principal, settings: Settings) -> dict:
    return {
        "expires_at": user.expires_at,
        "idle_expires_at": user.idle_expires_at,
        "idle_minutes": settings.session_idle_minutes,
    }


def _set_cookie(response: Response, token: str, settings: Settings) -> None:
    response.set_cookie(
        auth.SESSION_COOKIE,
        token,
        max_age=settings.session_max_hours * 3600,
        httponly=True,
        secure=settings.cookie_secure,
        samesite="strict",
        path="/",
    )


@router.post("/login")
def login(
    body: LoginRequest,
    request: Request,
    response: Response,
    conn: sqlite3.Connection = Depends(get_conn),
    settings: Settings = Depends(get_settings),
) -> dict:
    ip = client_ip(request)
    try:
        user, token, csrf = auth.login(
            conn, settings, body.username, body.password, ip, request.headers.get("user-agent")
        )
    except auth.RateLimited as exc:
        auth.audit(conn, None, "auth.login_blocked", "user", None, {"username": body.username[:80]}, ip, 429,
                   username=body.username[:80])
        raise HTTPException(429, {"message": str(exc), "retry_after": exc.retry_after},
                            headers={"Retry-After": str(exc.retry_after)}) from exc
    except auth.LoginFailed as exc:
        auth.audit(conn, None, "auth.login_failed", "user", None, {"username": body.username[:80]}, ip, 401,
                   username=body.username[:80])
        raise HTTPException(401, {"message": str(exc)}) from exc
    _set_cookie(response, token, settings)
    principal = auth.resolve_session(conn, settings, token)
    assert isinstance(principal, Principal)
    auth.audit(conn, principal, "auth.login", "user", user["id"], None, ip, 200)
    auth.purge_stale(conn)
    return {"user": principal.public(), "csrf_token": csrf, "session": _session_info(principal, settings)}


@router.post("/logout")
def logout(
    request: Request,
    response: Response,
    user: Principal = Depends(ANY_ROLE),
    conn: sqlite3.Connection = Depends(get_conn),
) -> dict:
    auth.revoke_session(conn, user.session_hash)
    auth.audit(conn, user, "auth.logout", "user", user.id, None, client_ip(request), 200)
    response.delete_cookie(auth.SESSION_COOKIE, path="/")
    return {"ok": True}


@router.get("/me")
def me(user: Principal = Depends(ANY_ROLE), settings: Settings = Depends(get_settings)) -> dict:
    return {"user": user.public(), "csrf_token": user.csrf_token, "session": _session_info(user, settings)}


@router.post("/change-password")
def change_password(
    body: PasswordChange,
    request: Request,
    user: Principal = Depends(ANY_ROLE),
    conn: sqlite3.Connection = Depends(get_conn),
    settings: Settings = Depends(get_settings),
) -> dict:
    try:
        updated = auth.change_password(conn, settings, user.id, body.current_password, body.new_password,
                                       keep_session=user.session_hash)
    except auth.LoginFailed as exc:
        auth.audit(conn, user, "auth.password_change_failed", "user", user.id, None, client_ip(request), 401)
        raise HTTPException(403, {"message": str(exc)}) from exc
    except auth.PolicyError as exc:
        raise HTTPException(422, {"message": str(exc)}) from exc
    auth.audit(conn, user, "auth.password_changed", "user", user.id, None, client_ip(request), 200)
    return {"user": {**user.public(), "must_change_password": updated["must_change_password"]}}
