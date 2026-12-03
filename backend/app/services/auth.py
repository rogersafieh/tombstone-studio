"""Accounts, password hashing, sessions, login rate limiting and the audit trail.

Security model
--------------
* There is no public registration. Accounts are created by an administrator (or by the
  ``app.manage`` command line); a new or reset account gets a one-time password that must be changed
  at the first login.
* Passwords are hashed with scrypt (stdlib ``hashlib.scrypt``; N=2^15, r=8, p=1, 16-byte salt). The
  hash string records its parameters, so the cost can be raised later (hashes are upgraded on login).
* A session is a random 256-bit token in an HttpOnly, SameSite=Strict cookie. Only its SHA-256 is
  stored. Sessions end after ``session_idle_minutes`` without a request and at the latest
  ``session_max_hours`` after login; logout, password changes, password resets and disabling an
  account revoke them.
* Every state-changing request must carry the session's CSRF token (``X-CSRF-Token``), and a
  cross-site ``Origin`` is refused (see ``app.security``).
* Failed logins are recorded; after ``login_max_failures_user`` failures for one user name (or
  ``login_max_failures_ip`` from one address) within ``login_window_minutes`` further attempts are
  refused (HTTP 429) until the window has passed. Unknown user names, wrong passwords and disabled
  accounts get the same answer and take the same time.
* ``audit_log`` is append-only (SQLite triggers).
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import re
import secrets
import sqlite3
import unicodedata
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from ..config import Settings
from ..db import ROLES

STAFF_ROLES = frozenset({"admin", "researcher"})
ROLE_LABELS = {"admin": "Administrator", "researcher": "Researcher", "annotator": "Annotator"}
SESSION_COOKIE = "ts_session"
MIN_PASSWORD_LENGTH = 10
MAX_PASSWORD_LENGTH = 256
USERNAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{1,39}$")
# A short deny-list of the most common choices; length and the username check do the rest.
COMMON_PASSWORDS = {
    "password", "password1", "password12", "password123", "1234567890", "12345678910",
    "qwertyuiop", "qwerty1234", "iloveyou12", "letmein123", "welcome123", "admin12345",
    "administrator", "changeme123", "tombstone1", "tombstones", "gravestone", "abcdefghij",
}
_SEEN_UPDATE_SECONDS = 60  # last_seen_at is written at most once a minute per session


class AuthError(Exception):
    status = 400


class LoginFailed(AuthError):
    status = 401


class RateLimited(AuthError):
    status = 429

    def __init__(self, message: str, retry_after: int):
        super().__init__(message)
        self.retry_after = retry_after


class PolicyError(AuthError):
    status = 422


class UserNotFound(AuthError):
    status = 404


# --- time -----------------------------------------------------------------------------------------
def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def iso(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).isoformat(timespec="seconds")


def parse_ts(s: str) -> datetime:
    dt = datetime.fromisoformat(s)
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


# --- password hashing ------------------------------------------------------------------------------
def _b64(b: bytes) -> str:
    return base64.b64encode(b).decode("ascii")


def _ub64(s: str) -> bytes:
    return base64.b64decode(s.encode("ascii"))


def _normalize_pw(pw: str) -> bytes:
    # The same password typed on different keyboards (e.g. Arabic/Hebrew layouts) hashes the same.
    return unicodedata.normalize("NFC", pw).encode("utf-8")


def _maxmem(n: int, r: int) -> int:
    return 128 * r * n * 2 + 2 * 1024 * 1024


def hash_password(pw: str, n: int = 2**15) -> str:
    salt = secrets.token_bytes(16)
    dk = hashlib.scrypt(_normalize_pw(pw), salt=salt, n=n, r=8, p=1, maxmem=_maxmem(n, 8), dklen=32)
    return f"scrypt${n}$8$1${_b64(salt)}${_b64(dk)}"


def verify_password(pw: str, stored: str) -> bool:
    try:
        algo, n, r, p, salt, dk = stored.split("$")
        if algo != "scrypt":
            return False
        expected = _ub64(dk)
        calc = hashlib.scrypt(
            _normalize_pw(pw), salt=_ub64(salt), n=int(n), r=int(r), p=int(p),
            maxmem=_maxmem(int(n), int(r)), dklen=len(expected),
        )
    except (ValueError, TypeError):
        return False
    return hmac.compare_digest(calc, expected)


def _hash_cost(stored: str) -> int:
    try:
        return int(stored.split("$")[1])
    except (IndexError, ValueError):
        return 0


_dummy_hashes: dict[int, str] = {}


def _dummy_hash(n: int) -> str:
    """A real hash of a random password: unknown user names cost as much time as wrong passwords."""
    if n not in _dummy_hashes:
        _dummy_hashes[n] = hash_password(secrets.token_urlsafe(16), n)
    return _dummy_hashes[n]


def password_problems(pw: str, username: str) -> list[str]:
    problems = []
    if len(pw) < MIN_PASSWORD_LENGTH:
        problems.append(f"Use at least {MIN_PASSWORD_LENGTH} characters.")
    if len(pw) > MAX_PASSWORD_LENGTH:
        problems.append(f"Use at most {MAX_PASSWORD_LENGTH} characters.")
    folded = pw.casefold()
    if username and username.casefold() in folded:
        problems.append("The password must not contain the user name.")
    if folded in COMMON_PASSWORDS:
        problems.append("This password is too common.")
    if len(set(pw)) < 5:
        problems.append("Use more varied characters.")
    return problems


_ALPHABET = "abcdefghjkmnpqrstuvwxyzABCDEFGHJKLMNPQRSTUVWXYZ23456789"


def generate_password() -> str:
    """One-time password, e.g. ``k7Qm-x2Pd-9hTe-Wn4c`` (about 91 bits, no look-alike characters)."""
    while True:
        groups = ["".join(secrets.choice(_ALPHABET) for _ in range(4)) for _ in range(4)]
        pw = "-".join(groups)
        if not password_problems(pw, ""):
            return pw


# --- users -----------------------------------------------------------------------------------------
def public_user(row: sqlite3.Row) -> dict:
    return {
        "id": row["id"],
        "username": row["username"],
        "display_name": row["display_name"] or row["username"],
        "role": row["role"],
        "role_label": ROLE_LABELS[row["role"]],
        "active": bool(row["active"]),
        "must_change_password": bool(row["must_change_password"]),
        "created_at": row["created_at"],
        "created_by": row["created_by"],
        "last_login_at": row["last_login_at"],
        "password_changed_at": row["password_changed_at"],
    }


def get_user(conn: sqlite3.Connection, user_id: int) -> sqlite3.Row:
    row = conn.execute("SELECT * FROM users WHERE id=?", (user_id,)).fetchone()
    if row is None:
        raise UserNotFound(f"User {user_id} not found")
    return row


def _validate_identity(username: str, role: str) -> str:
    username = (username or "").strip()
    if not USERNAME_RE.match(username):
        raise PolicyError(
            "User name: 2-40 characters, letters, digits, '.', '_' or '-', starting with a letter or digit."
        )
    if role not in ROLES:
        raise PolicyError(f"Role must be one of: {', '.join(ROLES)}.")
    return username


def create_user(
    conn: sqlite3.Connection,
    settings: Settings,
    username: str,
    role: str,
    display_name: str = "",
    password: str | None = None,
    created_by: str | None = None,
    must_change: bool = True,
) -> tuple[dict, str | None]:
    """Create an account. Returns (user, generated one-time password or None)."""
    username = _validate_identity(username, role)
    generated = None
    if password is None:
        password = generated = generate_password()
    problems = password_problems(password, username)
    if problems:
        raise PolicyError(" ".join(problems))
    if conn.execute("SELECT 1 FROM users WHERE username=?", (username,)).fetchone():
        raise PolicyError(f"The user name '{username}' is already taken.")
    ts = iso(utcnow())
    cur = conn.execute(
        "INSERT INTO users(username, display_name, role, password_hash, active, must_change_password,"
        " created_at, created_by, updated_at, password_changed_at) VALUES (?,?,?,?,1,?,?,?,?,?)",
        (username, (display_name or "").strip()[:120], role, hash_password(password, settings.password_hash_n),
         1 if must_change else 0, ts, created_by, ts, None if must_change else ts),
    )
    conn.commit()
    return public_user(get_user(conn, int(cur.lastrowid))), generated


def active_admins(conn: sqlite3.Connection) -> int:
    return conn.execute("SELECT COUNT(*) FROM users WHERE role='admin' AND active=1").fetchone()[0]


def update_user(
    conn: sqlite3.Connection,
    user_id: int,
    actor_id: int,
    display_name: str | None = None,
    role: str | None = None,
    active: bool | None = None,
) -> dict:
    row = get_user(conn, user_id)
    if role is not None and role not in ROLES:
        raise PolicyError(f"Role must be one of: {', '.join(ROLES)}.")
    losing_admin = row["role"] == "admin" and row["active"] and (
        (role is not None and role != "admin") or active is False
    )
    if losing_admin and user_id == actor_id:
        raise PolicyError("You cannot remove your own administrator access or disable your own account.")
    if losing_admin and active_admins(conn) <= 1:
        raise PolicyError("At least one active administrator must remain.")
    sets, params = ["updated_at=?"], [iso(utcnow())]
    if display_name is not None:
        sets.append("display_name=?")
        params.append(display_name.strip()[:120])
    if role is not None:
        sets.append("role=?")
        params.append(role)
    if active is not None:
        sets.append("active=?")
        params.append(1 if active else 0)
    conn.execute(f"UPDATE users SET {', '.join(sets)} WHERE id=?", (*params, user_id))
    if active is False or (role is not None and role != row["role"]):
        # Permissions are read per request, but end the sessions anyway: the person signs in again.
        revoke_user_sessions(conn, user_id)
    conn.commit()
    return public_user(get_user(conn, user_id))


def reset_password(conn: sqlite3.Connection, settings: Settings, user_id: int) -> str:
    row = get_user(conn, user_id)
    pw = generate_password()
    conn.execute(
        "UPDATE users SET password_hash=?, must_change_password=1, updated_at=? WHERE id=?",
        (hash_password(pw, settings.password_hash_n), iso(utcnow()), user_id),
    )
    revoke_user_sessions(conn, user_id)
    # A reset also lifts a per-account sign-in lockout (someone may have locked the account on purpose by
    # guessing). Failures per address are kept, so guessing from one address stays limited.
    conn.execute("DELETE FROM login_attempts WHERE username=? AND success=0", (row["username"],))
    conn.commit()
    return pw


def change_password(
    conn: sqlite3.Connection,
    settings: Settings,
    user_id: int,
    current: str,
    new: str,
    keep_session: str | None,
) -> dict:
    row = get_user(conn, user_id)
    if not verify_password(current, row["password_hash"]):
        raise LoginFailed("The current password is not correct.")
    problems = password_problems(new, row["username"])
    if verify_password(new, row["password_hash"]):
        problems.append("Choose a password different from the current one.")
    if problems:
        raise PolicyError(" ".join(problems))
    ts = iso(utcnow())
    conn.execute(
        "UPDATE users SET password_hash=?, must_change_password=0, password_changed_at=?, updated_at=?"
        " WHERE id=?",
        (hash_password(new, settings.password_hash_n), ts, ts, user_id),
    )
    revoke_user_sessions(conn, user_id, except_hash=keep_session)
    conn.commit()
    if row["created_by"] == "bootstrap" and settings.initial_password_file.exists():
        settings.initial_password_file.unlink()  # the one-time password is no longer valid
    return public_user(get_user(conn, user_id))


# --- sessions ---------------------------------------------------------------------------------------
def token_hash(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class Principal:
    """The signed-in user of one request (read fresh from the database on every request)."""

    id: int
    username: str
    display_name: str
    role: str
    must_change_password: bool
    session_hash: str
    csrf_token: str
    expires_at: str
    idle_expires_at: str

    @property
    def is_staff(self) -> bool:
        return self.role in STAFF_ROLES

    @property
    def is_admin(self) -> bool:
        return self.role == "admin"

    def public(self) -> dict:
        return {
            "id": self.id,
            "username": self.username,
            "display_name": self.display_name or self.username,
            "role": self.role,
            "role_label": ROLE_LABELS[self.role],
            "must_change_password": self.must_change_password,
        }


def create_session(
    conn: sqlite3.Connection, settings: Settings, user_id: int, ip: str | None, user_agent: str | None
) -> tuple[str, str]:
    token = secrets.token_urlsafe(32)
    csrf = secrets.token_urlsafe(32)
    now = utcnow()
    conn.execute(
        "INSERT INTO sessions(token_hash, user_id, csrf_token, created_at, last_seen_at, expires_at, ip,"
        " user_agent) VALUES (?,?,?,?,?,?,?,?)",
        (token_hash(token), user_id, csrf, iso(now), iso(now),
         iso(now + timedelta(hours=settings.session_max_hours)), ip, (user_agent or "")[:300]),
    )
    conn.commit()
    return token, csrf


def resolve_session(conn: sqlite3.Connection, settings: Settings, token: str) -> Principal | str:
    """The session's user, or why there is none: 'invalid', 'revoked', 'expired', 'disabled'."""
    h = token_hash(token)
    row = conn.execute(
        "SELECT s.*, u.username, u.display_name, u.role, u.active, u.must_change_password"
        " FROM sessions s JOIN users u ON u.id = s.user_id WHERE s.token_hash=?",
        (h,),
    ).fetchone()
    if row is None:
        return "invalid"
    if row["revoked_at"]:
        return "revoked"
    now = utcnow()
    last_seen = parse_ts(row["last_seen_at"])
    idle_end = last_seen + timedelta(minutes=settings.session_idle_minutes)
    if now >= parse_ts(row["expires_at"]) or now >= idle_end:
        conn.execute("UPDATE sessions SET revoked_at=? WHERE token_hash=?", (iso(now), h))
        conn.commit()
        return "expired"
    if not row["active"]:
        return "disabled"
    if (now - last_seen).total_seconds() >= _SEEN_UPDATE_SECONDS:
        conn.execute("UPDATE sessions SET last_seen_at=? WHERE token_hash=?", (iso(now), h))
        conn.commit()
        last_seen = now
    return Principal(
        id=row["user_id"],
        username=row["username"],
        display_name=row["display_name"] or row["username"],
        role=row["role"],
        must_change_password=bool(row["must_change_password"]),
        session_hash=h,
        csrf_token=row["csrf_token"],
        expires_at=row["expires_at"],
        idle_expires_at=iso(min(last_seen + timedelta(minutes=settings.session_idle_minutes),
                                parse_ts(row["expires_at"]))),
    )


def revoke_session(conn: sqlite3.Connection, session_hash: str) -> None:
    conn.execute(
        "UPDATE sessions SET revoked_at=? WHERE token_hash=? AND revoked_at IS NULL",
        (iso(utcnow()), session_hash),
    )
    conn.commit()


def revoke_user_sessions(conn: sqlite3.Connection, user_id: int, except_hash: str | None = None) -> int:
    cur = conn.execute(
        "UPDATE sessions SET revoked_at=? WHERE user_id=? AND revoked_at IS NULL AND token_hash IS NOT ?",
        (iso(utcnow()), user_id, except_hash),
    )
    return cur.rowcount


def active_sessions(conn: sqlite3.Connection, settings: Settings) -> dict[int, int]:
    """user id -> number of sessions that are neither revoked nor past their absolute/idle end."""
    now = utcnow()
    idle_cut = iso(now - timedelta(minutes=settings.session_idle_minutes))
    return {
        r["user_id"]: r["n"]
        for r in conn.execute(
            "SELECT user_id, COUNT(*) n FROM sessions WHERE revoked_at IS NULL AND expires_at > ?"
            " AND last_seen_at > ? GROUP BY user_id",
            (iso(now), idle_cut),
        )
    }


def purge_stale(conn: sqlite3.Connection) -> None:
    """Forget sessions and login attempts older than 30 days (the audit log keeps the events)."""
    cut = iso(utcnow() - timedelta(days=30))
    conn.execute("DELETE FROM sessions WHERE expires_at < ?", (cut,))
    conn.execute("DELETE FROM login_attempts WHERE at < ?", (cut,))
    conn.commit()


# --- login -----------------------------------------------------------------------------------------
def _retry_after(conn: sqlite3.Connection, where: str, params: tuple, window: timedelta) -> int:
    first = conn.execute(f"SELECT MIN(at) FROM login_attempts WHERE {where}", params).fetchone()[0]
    if not first:
        return 60
    return max(1, int((parse_ts(first) + window - utcnow()).total_seconds()))


def login(
    conn: sqlite3.Connection,
    settings: Settings,
    username: str,
    password: str,
    ip: str | None,
    user_agent: str | None,
) -> tuple[dict, str, str]:
    """Check the credentials. Returns (user, session token, CSRF token)."""
    username = (username or "").strip()[:80]
    now = utcnow()
    window = timedelta(minutes=settings.login_window_minutes)
    since = iso(now - window)
    last_ok = conn.execute(
        "SELECT MAX(at) FROM login_attempts WHERE username=? AND success=1", (username,)
    ).fetchone()[0]
    since_user = max(since, last_ok) if last_ok else since
    user_fail = (
        "username=? AND success=0 AND at > ?", (username, since_user)
    )
    n_user = conn.execute(f"SELECT COUNT(*) FROM login_attempts WHERE {user_fail[0]}", user_fail[1]).fetchone()[0]
    if n_user >= settings.login_max_failures_user:
        wait = _retry_after(conn, *user_fail, window)
        raise RateLimited(
            f"Too many failed sign-in attempts for this account. Try again in {max(1, round(wait / 60))} minute(s).",
            wait,
        )
    if ip:
        ip_fail = ("ip=? AND success=0 AND at > ?", (ip, since))
        n_ip = conn.execute(f"SELECT COUNT(*) FROM login_attempts WHERE {ip_fail[0]}", ip_fail[1]).fetchone()[0]
        if n_ip >= settings.login_max_failures_ip:
            wait = _retry_after(conn, *ip_fail, window)
            raise RateLimited(
                f"Too many failed sign-in attempts from this address. Try again in {max(1, round(wait / 60))} minute(s).",
                wait,
            )

    row = conn.execute("SELECT * FROM users WHERE username=?", (username,)).fetchone()
    ok = verify_password(password or "", row["password_hash"] if row else _dummy_hash(settings.password_hash_n))
    if not (row and ok and row["active"]):
        conn.execute(
            "INSERT INTO login_attempts(username, ip, success, at) VALUES (?,?,0,?)", (username, ip, iso(now))
        )
        conn.commit()
        raise LoginFailed("Invalid user name or password.")

    conn.execute("INSERT INTO login_attempts(username, ip, success, at) VALUES (?,?,1,?)", (username, ip, iso(now)))
    sets, params = ["last_login_at=?"], [iso(now)]
    if _hash_cost(row["password_hash"]) != settings.password_hash_n:
        sets.append("password_hash=?")  # upgrade the stored hash to the configured cost
        params.append(hash_password(password, settings.password_hash_n))
    conn.execute(f"UPDATE users SET {', '.join(sets)} WHERE id=?", (*params, row["id"]))
    conn.commit()
    token, csrf = create_session(conn, settings, row["id"], ip, user_agent)
    return public_user(get_user(conn, row["id"])), token, csrf


# --- bootstrap ---------------------------------------------------------------------------------------
def bootstrap_admin(conn: sqlite3.Connection, settings: Settings) -> str | None:
    """First start without accounts: create 'admin' with a one-time password written to
    ``<data>/initial-admin-password.txt`` (deleted automatically when the password is changed)."""
    if not settings.bootstrap_admin:
        return None
    if conn.execute("SELECT COUNT(*) FROM users").fetchone()[0]:
        return None
    user, pw = create_user(conn, settings, "admin", "admin", "Administrator", created_by="bootstrap")
    settings.initial_password_file.write_text(
        "Tombstone Studio - first administrator account\n\n"
        f"User name:          {user['username']}\n"
        f"One-time password:  {pw}\n\n"
        "Sign in at the app and choose a new password (required at the first sign-in).\n"
        "This file is deleted automatically once the password has been changed.\n",
        encoding="utf-8",
    )
    audit(conn, None, "user.bootstrap", "user", user["id"], {"username": user["username"]})
    return pw


# --- audit -------------------------------------------------------------------------------------------
def audit(
    conn: sqlite3.Connection,
    actor: Principal | None,
    action: str,
    target_type: str | None = None,
    target_id: object = None,
    detail: dict | None = None,
    ip: str | None = None,
    status_code: int | None = None,
    username: str | None = None,
    commit: bool = True,
) -> None:
    conn.execute(
        "INSERT INTO audit_log(at, user_id, username, role, action, target_type, target_id, detail_json, ip,"
        " status_code) VALUES (?,?,?,?,?,?,?,?,?,?)",
        (
            iso(utcnow()),
            actor.id if actor else None,
            actor.username if actor else username,
            actor.role if actor else None,
            action,
            target_type,
            None if target_id is None else str(target_id),
            json.dumps(detail or {}, ensure_ascii=False, default=str),
            ip,
            status_code,
        ),
    )
    if commit:
        conn.commit()
