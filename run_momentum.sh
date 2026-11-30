#!/usr/bin/env bash
# ==============================================================================
# Non-Interactive Linux/macOS Shell Runner for Nifty Momentum Score Calculation
# Suitable for cron and headless automated server runs.
# ==============================================================================

set -euo pipefail

# Change to script directory
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$SCRIPT_DIR"

# Ensure logs directory exists
mkdir -p logs

TIMESTAMP="$(date +"%Y%m%d_%H%M%S")"
LOG_FILE="logs/momentum_cron_${TIMESTAMP}.log"

echo "[$TIMESTAMP] Starting Momentum Calculation Cron Job..." >> "$LOG_FILE"

# Detect Python inside local .venv or use uv run
if [ -f ".venv/bin/python" ]; then
    PYTHON_BIN=".venv/bin/python"
    "$PYTHON_BIN" momentum_score.py "$@" >> "$LOG_FILE" 2>&1
else
    uv run python momentum_score.py "$@" >> "$LOG_FILE" 2>&1
fi

EXIT_CODE=$?
END_TIME="$(date +"%Y%m%d_%H%M%S")"

if [ $EXIT_CODE -eq 0 ]; then
    echo "[$END_TIME] Momentum Cron Job completed successfully." >> "$LOG_FILE"
else
    echo "[$END_TIME] Momentum Cron Job failed with exit code $EXIT_CODE." >> "$LOG_FILE"
fi

exit $EXIT_CODE
