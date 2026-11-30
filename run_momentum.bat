@echo off
setlocal enabledelayedexpansion

REM ==============================================================================
REM Non-Interactive Windows Batch Runner for Nifty Momentum Score Calculation
REM Suitable for Windows Task Scheduler and automated scheduled runs.
REM ==============================================================================

REM Change to script directory
cd /d "%~dp0"

REM Ensure logs directory exists
if not exist "logs" mkdir logs

REM Timestamp for log file (YYYYMMDD_HHMMSS)
for /f "tokens=2 delims==" %%I in ('wmic os get localdatetime /value') do set dt=%%I
set LOG_DATE=!dt:~0,8!_!dt:~8,6!
set LOG_FILE=logs\momentum_run_!LOG_DATE!.log

echo [!DATE! !TIME!] Starting Nifty Momentum Job >> "%LOG_FILE%"

REM Check for virtual environment python
if exist ".venv\Scripts\python.exe" (
    set "PYTHON_EXE=.venv\Scripts\python.exe"
) else (
    REM Fallback to uv run python
    set "PYTHON_EXE=uv run python"
)

REM Execute non-interactively and log output
echo Executing: %PYTHON_EXE% momentum_score.py %* >> "%LOG_FILE%"
%PYTHON_EXE% momentum_score.py %* >> "%LOG_FILE%" 2>&1
set EXIT_CODE=%ERRORLEVEL%

if %EXIT_CODE% equ 0 (
    echo [!DATE! !TIME!] Momentum Job completed successfully. >> "%LOG_FILE%"
) else (
    echo [!DATE! !TIME!] Momentum Job failed with exit code %EXIT_CODE%. >> "%LOG_FILE%"
)

exit /b %EXIT_CODE%
