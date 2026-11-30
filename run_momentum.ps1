# ==============================================================================
# Non-Interactive PowerShell Runner for Nifty Momentum Score Calculation
# Suitable for Windows Task Scheduler, GitHub Actions, or Automated Orchestration.
# ==============================================================================

[CmdletBinding()]
param (
    [string]$Universe = "sample_universes/nifty_50.csv",
    [string]$Tf1 = "12M",
    [string]$Tf2 = "6M",
    [string]$TfWeights = "0.5,0.5",
    [int]$SkipRecentDays = 0,
    [string]$AsOf = "",
    [switch]$AnnualizeReturns,
    [string]$ScoreType = "zscore",
    [string]$OutputDir = "outputs",
    [string]$CacheDir = "data/cache",
    [switch]$ForceRefresh,
    [switch]$NoCache
)

$ErrorActionPreference = "Stop"
$ScriptDir = Split-Path -Parent $MyInvocation.MyCommand.Definition
Set-Location $ScriptDir

# Ensure logs directory exists
$LogDir = Join-Path $ScriptDir "logs"
if (-not (Test-Path $LogDir)) {
    New-Item -ItemType Directory -Path $LogDir -Force | Out-Null
}

$Timestamp = Get-Date -Format "yyyyMMdd_HHmmss"
$LogFile = Join-Path $LogDir "momentum_ps_$Timestamp.log"

Write-Host "[$Timestamp] Starting Momentum calculation job..." -ForegroundColor Cyan
"[$Timestamp] Starting Momentum calculation job..." | Out-File -FilePath $LogFile -Encoding utf8 -Append

# Locate Python in isolated .venv
$VenvPython = Join-Path $ScriptDir ".venv\Scripts\python.exe"

$Arguments = @(
    "momentum_score.py",
    "--universe", $Universe,
    "--tf1", $Tf1,
    "--tf2", $Tf2,
    "--tf-weights", $TfWeights,
    "--skip-recent-days", $SkipRecentDays,
    "--score-type", $ScoreType,
    "--output-dir", $OutputDir,
    "--cache-dir", $CacheDir
)

if ($AnnualizeReturns) {
    $Arguments += "--annualize-returns"
}
if ($AsOf) {
    $Arguments += "--as-of"
    $Arguments += $AsOf
}
if ($ForceRefresh) {
    $Arguments += "--force-refresh"
}
if ($NoCache) {
    $Arguments += "--no-cache"
}

if (Test-Path $VenvPython) {
    $Exe = $VenvPython
    $CallArgs = $Arguments
} else {
    $Exe = "uv"
    $CallArgs = @("run", "python") + $Arguments
}

Write-Host "Running: $Exe $CallArgs" -ForegroundColor Gray
"Running: $Exe $($CallArgs -join ' ')" | Out-File -FilePath $LogFile -Encoding utf8 -Append

try {
    & $Exe $CallArgs *>&1 | Tee-Object -FilePath $LogFile -Append
    $ExitCode = $LASTEXITCODE
} catch {
    Write-Error $_
    $ExitCode = 1
}

$EndTime = Get-Date -Format "yyyyMMdd_HHmmss"
if ($ExitCode -eq 0) {
    Write-Host "[$EndTime] Job completed successfully." -ForegroundColor Green
    "[$EndTime] Job completed successfully." | Out-File -FilePath $LogFile -Encoding utf8 -Append
} else {
    Write-Host "[$EndTime] Job failed with exit code $ExitCode." -ForegroundColor Red
    "[$EndTime] Job failed with exit code $ExitCode." | Out-File -FilePath $LogFile -Encoding utf8 -Append
}

exit $ExitCode
