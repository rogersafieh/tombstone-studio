# One-time setup: Python venv + backend deps, frontend deps + production build.
$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
$Py = Join-Path $Root "backend\.venv\Scripts\python.exe"

Write-Host "==> Backend: Python virtual environment" -ForegroundColor Cyan
if (-not (Test-Path $Py)) {
    py -3.12 -m venv (Join-Path $Root "backend\.venv")
    if ($LASTEXITCODE -ne 0) { python -m venv (Join-Path $Root "backend\.venv") }
}
& $Py -m pip install --upgrade pip --quiet
& $Py -m pip install -r (Join-Path $Root "backend\requirements.txt") --quiet
if ($LASTEXITCODE -ne 0) { throw "pip install failed" }

Write-Host "==> Frontend: npm install + build" -ForegroundColor Cyan
Push-Location (Join-Path $Root "frontend")
try {
    npm install --no-audit --no-fund
    if ($LASTEXITCODE -ne 0) { throw "npm install failed" }
    npm run build
    if ($LASTEXITCODE -ne 0) { throw "frontend build failed" }
} finally { Pop-Location }

Write-Host "`nSetup complete. Launch with:  powershell -ExecutionPolicy Bypass -File scripts\start.ps1" -ForegroundColor Green
