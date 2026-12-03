# Builds the two benchmark models from OFFICIAL weights with a verifiable chain of custody:
#   Qari-OCR 0.4.0  = NAMAA-Space LoRA adapter merged into Qwen/Qwen3-VL-4B-Instruct
#   Qwen3-VL-4B     = the same official base, converted the same way (control arm)
#
# Without -Execute this only prints the plan and checks prerequisites: NOTHING is downloaded.
#
# Steps (with -Execute):
#   1. isolated Python env  tools\qari-build\.venv  (pinned requirements.txt, CPU PyTorch)
#   2. download pinned files (Hugging Face at fixed commits, llama.cpp converter at the engine's commit)
#      and verify every file: SHA-256 for weights, git blob SHA-1 for small files
#   3. merge the adapter with peft (Qari only)
#   4. verify the merge independently with NumPy: untouched tensors byte-identical to the base,
#      targeted tensors = W + (alpha/r)*B@A
#   5. convert with llama.cpp's own convert_hf_to_gguf.py (BF16 text model, F16 vision projector)
#   6. quantize the text model to Q4_K_M with the pinned llama-quantize.exe
#   7. write PROVENANCE.json (inputs, hashes, tool versions, check results, output hashes)
#
# Usage:
#   powershell -ExecutionPolicy Bypass -File scripts\build-qari.ps1                 # plan only
#   powershell -ExecutionPolicy Bypass -File scripts\build-qari.ps1 -Execute        # build both
#   powershell -ExecutionPolicy Bypass -File scripts\build-qari.ps1 -Execute -Only qari
param(
    [switch]$Execute,
    [ValidateSet("all", "qari", "qwen3vl")][string]$Only = "all",
    [switch]$KeepIntermediate
)
$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
$Tools = Join-Path $Root "tools\qari-build"
$ManifestPath = Join-Path $Tools "build_manifest.json"
$M = Get-Content -Raw -Encoding UTF8 $ManifestPath | ConvertFrom-Json
$Work = Join-Path $Root "models\_build"
$Reports = Join-Path $Work "reports"
$AppPy = Join-Path $Root "backend\.venv\Scripts\python.exe"
$Venv = Join-Path $Tools ".venv"
$VenvPy = Join-Path $Venv "Scripts\python.exe"
$EngineDir = Join-Path $Root "engines\llama.cpp-b12776"
$Quantize = Join-Path $EngineDir "llama-quantize.exe"
$Arms = if ($Only -eq "all") { @("qari", "qwen3vl") } else { @($Only) }

function Step([string]$Text) { Write-Host ""; Write-Host "==> $Text" -ForegroundColor Cyan }
function Check-Exit([string]$What) { if ($LASTEXITCODE -ne 0) { throw "$What failed (exit $LASTEXITCODE)" } }

# ---------------------------------------------------------------------------------------- plan
$baseBytes = ($M.base.files | Measure-Object -Property size -Sum).Sum
$adapterBytes = ($M.adapter.files | Measure-Object -Property size -Sum).Sum
$free = (Get-PSDrive -Name (Split-Path -Qualifier $Root).TrimEnd(":")).Free
Step "Plan"
Write-Host ("  Base     {0} @ {1}  ({2:N2} GB)" -f $M.base.repo, $M.base.commit.Substring(0, 8), ($baseBytes / 1GB))
Write-Host ("  Adapter  {0} @ {1}  ({2:N2} GB)" -f $M.adapter.repo, $M.adapter.commit.Substring(0, 8), ($adapterBytes / 1GB))
Write-Host ("  Declared base {0}: weights identical to official = {1}" -f $M.declared_base.repo, $M.declared_base.weights_identical_to_official)
Write-Host ("  Converter llama.cpp {0} ({1}), {2} files" -f $M.llama_cpp.tag, $M.llama_cpp.commit.Substring(0, 9), $M.llama_cpp.files.Count)
Write-Host  "  Build env: PyTorch 2.11 CPU + transformers 4.57.6 + peft 0.17.1 (~1 GB, isolated venv)"
Write-Host ("  Arms: {0}   Outputs: Q4_K_M text model + F16 vision projector each (~3.3 GB per arm)" -f ($Arms -join ", "))
Write-Host ("  Disk: ~30 GB needed at peak (intermediate BF16 files are deleted afterwards); free now {0:N1} GB" -f ($free / 1GB))
Write-Host  "  RAM: ~10-12 GB during the merge; CPU time roughly 30-60 min after downloads"
$problems = @()
if (-not (Test-Path $AppPy)) { $problems += "App venv missing: run scripts\setup.ps1 first" }
if (-not (Test-Path $Quantize)) { $problems += "llama-quantize.exe missing: run scripts\install-qwen.ps1 first" }
if (-not (Get-Command py -ErrorAction SilentlyContinue)) { $problems += "Python launcher 'py' not found (need Python 3.12)" }
if ($free -lt 30GB) { $problems += ("Only {0:N1} GB free; ~30 GB needed" -f ($free / 1GB)) }
foreach ($p in $problems) { Write-Host "  PROBLEM: $p" -ForegroundColor Yellow }
if (-not $Execute) {
    Write-Host ""
    Write-Host "Nothing was downloaded. Re-run with -Execute to build." -ForegroundColor Green
    exit 0
}
if ($problems.Count) { throw "Prerequisites missing; nothing was done." }

New-Item -ItemType Directory -Force $Work, $Reports | Out-Null

# ----------------------------------------------------------------------------- 1. build env
Step "1/7 Isolated build environment"
if (-not (Test-Path $VenvPy)) { & py -3.12 -m venv $Venv; Check-Exit "venv" }
& $VenvPy -m pip install --disable-pip-version-check -q -r (Join-Path $Tools "requirements.txt"); Check-Exit "pip install"
(& $VenvPy -m pip freeze --disable-pip-version-check) | Set-Content -Encoding utf8 (Join-Path $Reports "pip-freeze.txt")

# ---------------------------------------------------------------------- 2. download + verify
function Get-Pinned([string]$Url, [string]$Dest) {
    if (Test-Path -LiteralPath $Dest) { return }
    New-Item -ItemType Directory -Force (Split-Path -Parent $Dest) | Out-Null
    & curl.exe -L --fail --retry 5 --retry-delay 5 -C - -o "$Dest.part" $Url
    Check-Exit "download $Url"
    Move-Item -Force -LiteralPath "$Dest.part" $Dest
}
function Get-Section([string]$Section, [string]$Dir, [scriptblock]$UrlOf) {
    $entries = $M.$Section.files
    foreach ($f in $entries) {
        $rel = if ($f.path) { $f.path } else { $f.name }
        Get-Pinned (& $UrlOf $rel) (Join-Path $Dir $rel)
    }
    Push-Location (Join-Path $Root "backend")
    & $AppPy -m app.benchmark.provenance verify-files $ManifestPath $Section $Dir --out (Join-Path $Reports "inputs-$Section.json")
    $code = $LASTEXITCODE
    Pop-Location
    if ($code -ne 0) { throw "Verification failed for $Section; see $Reports\inputs-$Section.json. Delete the bad file(s) and re-run." }
}
Step "2/7 Download and verify pinned inputs"
$BaseDir = Join-Path $Work "base"; $AdapterDir = Join-Path $Work "adapter"; $ConvDir = Join-Path $Work "llama.cpp"
Get-Section "llama_cpp" $ConvDir { param($p) "$($M.llama_cpp.raw_base)$p" }
Get-Section "base" $BaseDir { param($p) "https://huggingface.co/$($M.base.repo)/resolve/$($M.base.commit)/$p" }
if ($Arms -contains "qari") {
    Get-Section "adapter" $AdapterDir { param($p) "https://huggingface.co/$($M.adapter.repo)/resolve/$($M.adapter.commit)/$p" }
}

# ---------------------------------------------------------------------- 3-4. merge + verify
$MergedDir = Join-Path $Work "qari-merged"
if ($Arms -contains "qari") {
    Step "3/7 Merge the adapter into the official base (peft, CPU)"
    if (-not (Test-Path (Join-Path $MergedDir "MERGE_INFO.json"))) {
        & $VenvPy (Join-Path $Tools "merge_lora.py") --base $BaseDir --adapter $AdapterDir --out $MergedDir
        Check-Exit "merge"
    }
    Step "4/7 Verify the merge independently (NumPy)"
    Push-Location (Join-Path $Root "backend")
    & $AppPy -m app.benchmark.provenance verify-merge $BaseDir $AdapterDir $MergedDir --out (Join-Path $Reports "merge.json")
    $code = $LASTEXITCODE
    Pop-Location
    if ($code -ne 0) { throw "Merge verification failed; see $Reports\merge.json" }
}

# ---------------------------------------------------------------- 5-7. convert, quantize, record
$ErrorActionPreference = "Continue"
$engineVersion = (cmd /c "`"$(Join-Path $EngineDir 'llama-server.exe')`" --version 2>&1") | Select-Object -First 1
$ErrorActionPreference = "Stop"
foreach ($arm in $Arms) {
    $spec = $M.outputs.$arm
    $src = if ($arm -eq "qari") { $MergedDir } else { $BaseDir }
    $out = Join-Path $Root $spec.dir
    New-Item -ItemType Directory -Force $out | Out-Null
    $bf16 = Join-Path $Work "$arm-BF16.gguf"
    Step "5/7 [$arm] Convert with llama.cpp convert_hf_to_gguf.py"
    & $VenvPy (Join-Path $ConvDir "convert_hf_to_gguf.py") $src --outtype bf16 --outfile $bf16; Check-Exit "convert text model"
    & $VenvPy (Join-Path $ConvDir "convert_hf_to_gguf.py") $src --mmproj --outtype f16 --outfile (Join-Path $out $spec.mmproj); Check-Exit "convert vision projector"
    Step "6/7 [$arm] Quantize to Q4_K_M"
    & $Quantize $bf16 (Join-Path $out $spec.model) Q4_K_M; Check-Exit "quantize"
    Step "7/7 [$arm] Record provenance"
    Push-Location (Join-Path $Root "backend")
    & $AppPy -m app.benchmark.provenance record $ManifestPath $arm $Reports $out --engine-version "$engineVersion"
    $code = $LASTEXITCODE
    Pop-Location
    if ($code -ne 0) { throw "Provenance checks failed for $arm; the app will not use this model." }
    if (-not $KeepIntermediate) { Remove-Item -Force -LiteralPath $bf16 }
}
if (-not $KeepIntermediate -and (Test-Path $MergedDir)) { Remove-Item -Recurse -Force -LiteralPath $MergedDir }
Write-Host ""
Write-Host "Done. Downloaded inputs are kept in $Work (delete to free ~9 GB; re-running re-verifies them)." -ForegroundColor Green
