# Launch Tombstone Studio (production mode: one server, built UI) and open the browser.
# Binds to 127.0.0.1 only. For access from other computers see docs\DEPLOYMENT.md (HTTPS is required).
param(
    [int]$Port = 8765,
    [switch]$NoBrowser
)
$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
$Py = Join-Path $Root "backend\.venv\Scripts\python.exe"
$Dist = Join-Path $Root "frontend\dist\index.html"

if (-not (Test-Path $Py)) { throw "Backend environment missing. Run: powershell -ExecutionPolicy Bypass -File scripts\setup.ps1" }
if (-not (Test-Path $Dist)) {
    Write-Host "Frontend not built yet; building..." -ForegroundColor Yellow
    Push-Location (Join-Path $Root "frontend"); try { npm run build } finally { Pop-Location }
}

$Url = "http://127.0.0.1:$Port"
Write-Host "Tombstone Studio -> $Url   (Ctrl+C to stop)" -ForegroundColor Green
$Bootstrap = Join-Path $Root "data\initial-admin-password.txt"
if (Test-Path $Bootstrap) {
    Write-Host "First administrator account: see $Bootstrap (one-time password; deleted after you change it)." -ForegroundColor Yellow
}
if (-not $NoBrowser) {
    Start-Job -ScriptBlock {
        param($u)
        for ($i = 0; $i -lt 60; $i++) {
            try { Invoke-WebRequest "$u/api/health" -UseBasicParsing -TimeoutSec 1 | Out-Null; Start-Process $u; return } catch { Start-Sleep -Milliseconds 500 }
        }
    } -ArgumentList $Url | Out-Null
}
& $Py -m uvicorn app.main:app --app-dir (Join-Path $Root "backend") --host 127.0.0.1 --port $Port
