"""Command-line administration (run with the backend venv from the ``backend`` folder):

    python -m app.manage list-users
    python -m app.manage create-user <username> --role admin|researcher|annotator [--name "Full Name"]
    python -m app.manage reset-password <username>
    python -m app.manage enable <username> | disable <username>
    python -m app.manage backup [--label manual]
    python -m app.manage list-backups
    python -m app.manage verify-backup <file>
    python -m app.manage restore <file> [--yes] [--port 8765]

Passwords are never accepted on the command line (they would land in the shell history): accounts get
a one-time password that is printed once and must be changed at the first sign-in. ``restore`` refuses
to run while the app answers on its port.
"""
from __future__ import annotations

import argparse
import sys
import urllib.request
from pathlib import Path

from .config import load_settings
from .db import closing_conn, init_db
from .services import auth, backups


def _server_running(port: int) -> bool:
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/health", timeout=1.5) as r:  # noqa: S310
            return r.status == 200
    except OSError:
        return False


def _user(conn, username: str):
    row = conn.execute("SELECT * FROM users WHERE username=?", (username,)).fetchone()
    if row is None:
        sys.exit(f"No user named {username!r}.")
    return row


def _resolve_backup(settings, name: str) -> Path:
    p = Path(name)
    if not p.is_file():
        p = settings.backup_dir / name
    if not p.is_file():
        sys.exit(f"Backup not found: {name}")
    return p


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m app.manage", description="Tombstone Studio administration")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("list-users")
    c = sub.add_parser("create-user")
    c.add_argument("username")
    c.add_argument("--role", required=True, choices=["admin", "researcher", "annotator"])
    c.add_argument("--name", default="")
    for name in ("reset-password", "enable", "disable"):
        sub.add_parser(name).add_argument("username")
    b = sub.add_parser("backup")
    b.add_argument("--label", default="manual")
    sub.add_parser("list-backups")
    sub.add_parser("verify-backup").add_argument("file")
    r = sub.add_parser("restore")
    r.add_argument("file")
    r.add_argument("--yes", action="store_true", help="do not ask for confirmation")
    r.add_argument("--port", type=int, default=8765)
    args = ap.parse_args(argv)

    settings = load_settings()
    settings.ensure_dirs()

    if args.cmd in ("list-backups", "verify-backup", "restore"):
        if args.cmd == "list-backups":
            for bk in backups.list_backups(settings.backup_dir):
                print(f"{bk['created_at']}  {bk['bytes']:>10}  {bk['kind']:<13} {bk['name']}")
            return 0
        path = _resolve_backup(settings, args.file)
        info = backups.inspect(path)
        print(f"{path.name}: integrity={info['integrity']} schema=v{info['schema_version']} counts={info['counts']}"
              f" verified={info['verified']}")
        if args.cmd == "verify-backup":
            return 0 if info["integrity"] == "ok" else 1
        if _server_running(args.port):
            sys.exit(f"Tombstone Studio is running on port {args.port}. Stop it first (Ctrl+C in its window).")
        if not args.yes:
            answer = input(f"Replace the live database {settings.db_path} with {path.name}? Type 'restore': ")
            if answer.strip() != "restore":
                print("Cancelled.")
                return 1
        rep = backups.restore(settings.db_path, path)
        print(f"Restored from {rep['restored_from']}. The previous database was saved as {rep['safety_backup']}.")
        print(f"Now: integrity={rep['after']['integrity']} schema=v{rep['after']['schema_version']} "
              f"counts={rep['after']['counts']}")
        return 0

    init_db(settings.db_path)
    if args.cmd == "backup":
        info = backups.create(settings.db_path, args.label)
        print(f"{info['name']}  {info['bytes']} bytes  integrity={info['integrity']}  sha256={info['sha256']}")
        return 0
    with closing_conn(settings.db_path) as conn:
        if args.cmd == "list-users":
            for u in conn.execute("SELECT * FROM users ORDER BY role, username"):
                print(f"{u['id']:>4}  {u['username']:<24} {u['role']:<11} {'active' if u['active'] else 'DISABLED':<9}"
                      f" last login {u['last_login_at'] or '-'}")
            return 0
        if args.cmd == "create-user":
            try:
                user, pw = auth.create_user(conn, settings, args.username, args.role, args.name, created_by="cli")
            except auth.AuthError as exc:
                sys.exit(str(exc))
            auth.audit(conn, None, "user.create", "user", user["id"], {"username": user["username"],
                       "role": user["role"], "via": "cli"}, username="cli")
            print(f"Created {user['username']} ({user['role_label']}). One-time password: {pw}")
            print("It must be changed at the first sign-in.")
            return 0
        row = _user(conn, args.username)
        if args.cmd == "reset-password":
            pw = auth.reset_password(conn, settings, row["id"])
            auth.audit(conn, None, "user.reset_password", "user", row["id"], {"username": row["username"],
                       "via": "cli"}, username="cli")
            print(f"New one-time password for {row['username']}: {pw}")
            return 0
        if args.cmd in ("enable", "disable"):
            active = args.cmd == "enable"
            if not active and row["role"] == "admin" and auth.active_admins(conn) <= 1:
                sys.exit("At least one active administrator must remain.")
            conn.execute("UPDATE users SET active=? WHERE id=?", (1 if active else 0, row["id"]))
            if not active:
                auth.revoke_user_sessions(conn, row["id"])
            conn.commit()
            auth.audit(conn, None, f"user.{args.cmd}", "user", row["id"], {"username": row["username"], "via": "cli"},
                       username="cli")
            print(f"{row['username']} {'enabled' if active else 'disabled'}.")
            return 0
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
