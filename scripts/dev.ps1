# Development mode: API with auto-reload (port 8765) + Vite dev server with HMR (port 5173).
$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
$Py = Join-Path $Root "backend\.venv\Scripts\python.exe"
$Backend = Join-Path $Root "backend"

$api = Start-Process -PassThru -NoNewWindow $Py -ArgumentList @(
    "-m", "uvicorn", "app.main:app", "--app-dir", $Backend, "--host", "127.0.0.1", "--port", "8765",
    "--reload", "--reload-dir", (Join-Path $Backend "app"))
try {
    Push-Location (Join-Path $Root "frontend")
    Write-Host "Open http://localhost:5173  (Ctrl+C to stop both)" -ForegroundColor Green
    npm run dev
} finally {
    Pop-Location
    if (-not $api.HasExited) { Stop-Process -Id $api.Id -Force }
}
