"""Request-level security: authentication (default deny), CSRF, role checks, audit, headers.

Every ``/api/...`` route requires a valid session except the few listed in ``PUBLIC_API``. This is an
application-wide dependency, so a new route is protected even if its author forgets to add a role
check; ``tests/test_auth.py`` additionally walks every route and proves that annotators are refused
everywhere except the explicit allow-list.
"""
from __future__ import annotations

import hmac
import logging
import re
from urllib.parse import urlsplit

from fastapi import HTTPException, Request
from starlette.concurrency import run_in_threadpool

from .db import ROLES, closing_conn
from .services import auth
from .services.auth import Principal

log = logging.getLogger("tombstone.security")

PUBLIC_API = {("POST", "/api/auth/login"), ("GET", "/api/health")}
PASSWORD_CHANGE_ALLOWED = {"/api/auth/me", "/api/auth/logout", "/api/auth/change-password"}
UNSAFE_METHODS = {"POST", "PUT", "PATCH", "DELETE"}
# The Vite dev server (scripts/dev.ps1) proxies /api from another port.
DEV_ORIGINS = {"http://localhost:5173", "http://127.0.0.1:5173"}


def client_ip(request: Request) -> str | None:
    settings = request.app.state.settings
    if settings.trust_proxy_headers:
        fwd = request.headers.get("x-forwarded-for")
        if fwd:
            return fwd.split(",")[0].strip()[:64]
    return request.client.host if request.client else None


def _same_origin(origin: str, request: Request) -> bool:
    if origin in DEV_ORIGINS:
        return True
    try:
        o = urlsplit(origin)
    except ValueError:
        return False
    host = (request.headers.get("host") or "").lower()
    # Scheme is not compared: behind a TLS-terminating proxy the app itself sees plain HTTP.
    return bool(o.netloc) and o.netloc.lower() == host


def _deny(status: int, message: str, **extra) -> HTTPException:
    return HTTPException(status, {"message": message, **extra})


def authenticate(request: Request) -> None:
    """Application-wide dependency. Sets ``request.state.user`` (a ``Principal``)."""
    path = request.url.path
    if not path.startswith("/api/") and path != "/api":
        return
    method = request.method
    if method in UNSAFE_METHODS:
        origin = request.headers.get("origin")
        if origin and not _same_origin(origin, request):
            raise _deny(403, "Cross-site request refused.", csrf=True)
    if (method, path) in PUBLIC_API:
        return
    settings = request.app.state.settings
    token = request.cookies.get(auth.SESSION_COOKIE)
    if not token:
        raise _deny(401, "Please sign in.", auth="required")
    with closing_conn(settings.db_path) as conn:
        res = auth.resolve_session(conn, settings, token)
    if isinstance(res, str):
        msg = "Your session has expired. Please sign in again." if res == "expired" else "Please sign in again."
        raise _deny(401, msg, auth=res)
    if method in UNSAFE_METHODS:
        sent = request.headers.get("x-csrf-token", "")
        if not hmac.compare_digest(sent.encode(), res.csrf_token.encode()):
            raise _deny(403, "Missing or invalid CSRF token. Reload the page and try again.", csrf=True)
    if res.must_change_password and path not in PASSWORD_CHANGE_ALLOWED:
        raise _deny(403, "Choose a new password before continuing.", password_change_required=True)
    request.state.user = res
    request.scope["ts_user"] = res


def require_roles(*roles: str):
    allowed = frozenset(roles)
    assert allowed <= set(ROLES)

    def dependency(request: Request) -> Principal:
        user: Principal | None = getattr(request.state, "user", None)
        if user is None:
            raise _deny(401, "Please sign in.", auth="required")
        if user.role not in allowed:
            raise _deny(403, "You do not have permission for this action.", forbidden=True)
        return user

    dependency.__name__ = "require_" + "_or_".join(sorted(allowed))
    return dependency


ANY_ROLE = require_roles(*ROLES)
STAFF = require_roles("admin", "researcher")  # research functions; reviewers who may verify
ADMIN = require_roles("admin")


def current_user(request: Request) -> Principal:
    return ANY_ROLE(request)


# --- audit middleware ------------------------------------------------------------------------------
# Autosaves are recorded per revision (annotation_revisions), lock heartbeats are noise, and logins /
# logouts write their own, more detailed entries.
_NOT_AUDITED = [
    re.compile(r"^PUT /api/photos/\d+/annotation$"),
    re.compile(r"^(POST|DELETE) /api/photos/\d+/lock$"),
    re.compile(r"^POST /api/auth/(login|logout)$"),
]
# Reads that hand out data in bulk are audited too.
_AUDITED_READS = [
    re.compile(r"^GET /api/export$"),
    re.compile(r"^GET /api/benchmarks/\d+/export\.zip$"),
    re.compile(r"^GET /api/admin/backups/[^/]+/download$"),
]


def _audited(method: str, path: str, status: int) -> bool:
    key = f"{method} {path}"
    if status == 403:
        return True  # refused access is always worth recording
    if method in UNSAFE_METHODS:
        return not any(p.match(key) for p in _NOT_AUDITED)
    return any(p.match(key) for p in _AUDITED_READS) and status < 400


class AuditMiddleware:
    def __init__(self, app, settings):
        self.app = app
        self.settings = settings

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or not scope["path"].startswith("/api/"):
            return await self.app(scope, receive, send)
        status: dict[str, int] = {}

        async def _send(message):
            if message["type"] == "http.response.start":
                status["code"] = message["status"]
            await send(message)

        await self.app(scope, receive, _send)
        code = status.get("code", 0)
        method, path = scope["method"], scope["path"]
        if not _audited(method, path, code):
            return
        user = scope.get("ts_user")
        query = scope.get("query_string", b"").decode("latin-1")[:300]
        client = scope.get("client")
        ip = client[0] if client else None
        if self.settings.trust_proxy_headers:
            for k, v in scope.get("headers", []):
                if k == b"x-forwarded-for":
                    ip = v.decode("latin-1").split(",")[0].strip()[:64]

        def write():
            try:
                with closing_conn(self.settings.db_path) as conn:
                    auth.audit(conn, user, "denied" if code == 403 else "request", "endpoint", f"{method} {path}",
                               {"query": query} if query else None, ip, code)
            except Exception:  # noqa: BLE001 - auditing must never break a response already sent
                log.exception("Could not write audit entry for %s %s", method, path)

        await run_in_threadpool(write)


# --- security headers --------------------------------------------------------------------------------
CSP = (
    "default-src 'self'; img-src 'self' data: blob:; style-src 'self' 'unsafe-inline'; "
    "script-src 'self'; connect-src 'self'; font-src 'self' data:; object-src 'none'; "
    "frame-ancestors 'none'; base-uri 'self'; form-action 'self'"
)


class SecurityHeadersMiddleware:
    def __init__(self, app, settings):
        self.app = app
        self.settings = settings

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        path = scope["path"]
        docs = path in ("/docs", "/redoc", "/openapi.json") or path.startswith("/docs/")

        async def _send(message):
            if message["type"] == "http.response.start":
                headers = list(message.get("headers", []))
                names = {k.lower() for k, _ in headers}

                def add(k: str, v: str):
                    if k.encode() not in names:
                        headers.append((k.encode(), v.encode()))

                add("x-content-type-options", "nosniff")
                add("x-frame-options", "DENY")
                add("referrer-policy", "same-origin")
                add("permissions-policy", "camera=(), microphone=(), geolocation=()")
                add("cross-origin-opener-policy", "same-origin")
                if not docs:
                    add("content-security-policy", CSP)
                if self.settings.cookie_secure:
                    add("strict-transport-security", "max-age=31536000")
                if path.startswith("/api/") and "/image" not in path and "/enhanced" not in path:
                    add("cache-control", "no-store")
                message["headers"] = headers
            await send(message)

        await self.app(scope, receive, _send)
