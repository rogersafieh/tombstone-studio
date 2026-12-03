# Restore the central database from a backup in data\backups (or any path).
#   powershell -ExecutionPolicy Bypass -File scripts\restore-db.ps1 -Backup tombstone_studio_manual_20261129_120000.db
#
# Safety: refuses while the server answers on -Port; checks the backup (integrity + it is a Tombstone Studio DB);
# copies the CURRENT database to data\backups\tombstone_studio_pre_restore_*.db first; then migrates the restored
# copy to the current schema. Photographs are never touched (they are not in the database).
param(
    [Parameter(Mandatory = $true)][string]$Backup,
    [int]$Port = 8765,
    [switch]$Yes
)
$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
$Py = Join-Path $Root "backend\.venv\Scripts\python.exe"
if (-not (Test-Path $Py)) { throw "Backend environment missing. Run: powershell -ExecutionPolicy Bypass -File scripts\setup.ps1" }
$Path = $Backup
if (-not (Test-Path $Path)) {
    $DataDir = if ($env:TOMBSTONE_DATA_DIR) { $env:TOMBSTONE_DATA_DIR } else { Join-Path $Root "data" }
    $Path = Join-Path $DataDir ("backups\" + $Backup)
}
if (-not (Test-Path $Path)) { throw "Backup not found: $Backup" }
$Path = (Resolve-Path $Path).Path
$Extra = @("--port", "$Port")
if ($Yes) { $Extra += "--yes" }
Push-Location (Join-Path $Root "backend")
try {
    & $Py -X utf8 -m app.manage restore $Path @Extra
    exit $LASTEXITCODE
} finally { Pop-Location }
