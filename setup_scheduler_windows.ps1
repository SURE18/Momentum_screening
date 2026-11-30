# ==============================================================================
# Windows Task Scheduler Setup Helper for Nifty Momentum Scoring
# Registers a scheduled task to run after NSE market close (e.g., 16:30 Mon-Fri)
# ==============================================================================

[CmdletBinding()]
param(
    [string]$TaskName = "NiftyMomentumScoreEngine",
    [string]$DailyTime = "16:30",  # 4:30 PM IST (NSE closes at 3:30 PM IST)
    [string]$Universe = "sample_universes/nifty_50.csv",
    [string]$Tf1 = "12M",
    [string]$Tf2 = "6M",
    [switch]$RemoveExisting
)

$ScriptDir = Split-Path -Parent $MyInvocation.MyCommand.Definition
$BatchFile = Join-Path $ScriptDir "run_momentum.bat"

if (-not (Test-Path $BatchFile)) {
    Write-Error "Could not find batch runner at $BatchFile"
    exit 1
}

# Check if task already exists
$ExistingTask = Get-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue

if ($ExistingTask) {
    if ($RemoveExisting) {
        Write-Host "Unregistering existing task '$TaskName'..." -ForegroundColor Yellow
        Unregister-ScheduledTask -TaskName $TaskName -Confirm:$false
    } else {
        Write-Warning "Task '$TaskName' already exists. Use -RemoveExisting to recreate or specify a different -TaskName."
        exit 0
    }
}

Write-Host "Registering Scheduled Task '$TaskName'..." -ForegroundColor Cyan

# Action: Run run_momentum.bat with arguments
$ActionArgs = "--universe `"$Universe`" --tf1 $Tf1 --tf2 $Tf2"
$Action = New-ScheduledTaskAction -Execute $BatchFile -Argument $ActionArgs -WorkingDirectory $ScriptDir

# Trigger: Monday through Friday at specified time
$DaysOfWeek = @("Monday", "Tuesday", "Wednesday", "Thursday", "Friday")
$Trigger = New-ScheduledTaskTrigger -Weekly -DaysOfWeek $DaysOfWeek -At $DailyTime

# Settings: run whether user is logged on or not, stop if runs longer than 1 hour
$Settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -StartWhenAvailable -ExecutionTimeLimit (New-TimeSpan -Hours 1)

try {
    Register-ScheduledTask -TaskName $TaskName -Action $Action -Trigger $Trigger -Settings $Settings -Description "Automated Nifty Momentum Score computation after market close." | Out-Null
    Write-Host "Task successfully registered!" -ForegroundColor Green
    Write-Host "Task Name   : $TaskName"
    Write-Host "Schedule    : Mon-Fri at $DailyTime"
    Write-Host "Command     : $BatchFile $ActionArgs"
    Write-Host "`nTo manually trigger a test run immediately, run:" -ForegroundColor Gray
    Write-Host "Start-ScheduledTask -TaskName '$TaskName'" -ForegroundColor Yellow
    Write-Host "`nTo delete the task, run:" -ForegroundColor Gray
    Write-Host "Unregister-ScheduledTask -TaskName '$TaskName' -Confirm:`$false" -ForegroundColor Yellow
} catch {
    Write-Error "Failed to register scheduled task: $_"
    exit 1
}
