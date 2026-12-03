# Tombstone Studio administration from the command line (works while the server is stopped or running).
#   powershell -ExecutionPolicy Bypass -File scripts\manage.ps1 list-users
#   ... create-user <name> --role admin|researcher|annotator --name "Full Name"   (prints a one-time password)
#   ... reset-password <name> | enable <name> | disable <name>
#   ... backup [--label before_x] | list-backups | verify-backup <file>
#   ... restore <file>   (server must be stopped; use scripts\restore-db.ps1)
# Passwords are never passed on the command line: new accounts always get a generated one-time password.
$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
$Py = Join-Path $Root "backend\.venv\Scripts\python.exe"
if (-not (Test-Path $Py)) { throw "Backend environment missing. Run: powershell -ExecutionPolicy Bypass -File scripts\setup.ps1" }
Push-Location (Join-Path $Root "backend")
try {
    & $Py -X utf8 -m app.manage @args
    exit $LASTEXITCODE
} finally { Pop-Location }
