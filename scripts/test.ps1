# Run all automated tests: backend (pytest) + frontend (typecheck + vitest).
$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
$Py = Join-Path $Root "backend\.venv\Scripts\python.exe"

Write-Host "==> Backend tests" -ForegroundColor Cyan
Push-Location (Join-Path $Root "backend")
try { & $Py -m pytest; $be = $LASTEXITCODE } finally { Pop-Location }

Write-Host "==> Frontend typecheck + tests" -ForegroundColor Cyan
Push-Location (Join-Path $Root "frontend")
try { npm run typecheck; $tc = $LASTEXITCODE; npm test; $fe = $LASTEXITCODE } finally { Pop-Location }

if ($be -or $tc -or $fe) { Write-Host "Some tests FAILED" -ForegroundColor Red; exit 1 }
Write-Host "All tests passed" -ForegroundColor Green
