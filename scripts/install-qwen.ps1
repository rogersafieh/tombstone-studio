# Downloads the pinned local VLM (Qwen3.5-4B, 4-bit GGUF) and the llama.cpp CPU engine, verifying SHA-256.
# Everything goes to <repo>\models and <repo>\engines (both git-ignored). Re-running resumes / skips verified files.
# Total download: ~3.7 GB. No account, API key or paid service is needed.
param([switch]$VerifyOnly)
$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
$Manifest = Get-Content -Raw -Encoding UTF8 (Join-Path $Root "backend\app\predictions\qwen_manifest.json") | ConvertFrom-Json

function Get-Sha256([string]$Path) { (Get-FileHash -Algorithm SHA256 -LiteralPath $Path).Hash.ToLower() }

foreach ($f in $Manifest.files) {
    $dir = Join-Path $Root $f.dest
    New-Item -ItemType Directory -Force $dir | Out-Null
    $target = Join-Path $dir $f.name
    if (Test-Path -LiteralPath $target) {
        if ((Get-Sha256 $target) -eq $f.sha256) { Write-Host "OK (verified)  $($f.name)"; continue }
        if ($f.size_exact -and (Get-Item -LiteralPath $target).Length -ge $f.size) {
            throw "Checksum mismatch for existing $target. Delete it and re-run."
        }
    }
    if ($VerifyOnly) { Write-Host "MISSING        $($f.name)"; continue }
    $partial = "$target.part"
    Write-Host "Downloading    $($f.name)  ($([math]::Round($f.size / 1MB)) MB)  from $($f.url)"
    # curl.exe ships with Windows 10+; -C - resumes an interrupted download.
    & curl.exe -L --fail --retry 5 --retry-delay 5 -C - -o $partial $f.url
    if ($LASTEXITCODE -ne 0) { throw "Download failed for $($f.name) (curl exit $LASTEXITCODE). Re-run to resume." }
    $hash = Get-Sha256 $partial
    if ($hash -ne $f.sha256) { Remove-Item -LiteralPath $partial; throw "SHA-256 mismatch for $($f.name): got $hash" }
    Move-Item -Force -LiteralPath $partial $target
    Write-Host "OK (verified)  $($f.name)"
}

$engineDir = Join-Path $Root $Manifest.engine.dir
$exe = Join-Path $engineDir $Manifest.engine.executable
$zip = Join-Path (Join-Path $Root "engines\downloads") ($Manifest.files | Where-Object role -eq "engine_zip").name
if (-not (Test-Path -LiteralPath $exe) -and -not $VerifyOnly) {
    New-Item -ItemType Directory -Force $engineDir | Out-Null
    Expand-Archive -LiteralPath $zip -DestinationPath $engineDir -Force
    if (-not (Test-Path -LiteralPath $exe)) {
        $found = Get-ChildItem -Recurse -Filter $Manifest.engine.executable $engineDir | Select-Object -First 1
        if (-not $found) { throw "llama-server.exe not found in $zip" }
        Get-ChildItem $found.Directory.FullName | Move-Item -Destination $engineDir -Force
    }
}
if (Test-Path -LiteralPath $exe) {
    Write-Host "Engine         $exe"
    # llama-server prints its version on stderr; PowerShell 5.1 would treat that as an error record.
    $ErrorActionPreference = "Continue"
    $version = (cmd /c "`"$exe`" --version 2>&1") | Select-Object -First 1
    Write-Host "               $version"
}
Write-Host "Done."
