# Nifty Momentum Score Engine

A non-interactive, scheduler-friendly Python engine built strictly with free, open-source libraries (`yfinance`, `pandas`, `numpy`, `python-dateutil`, `openpyxl`). It computes Nifty Momentum-style scores (modeled on the **Nifty Midcap150 Momentum 50** and **Nifty200 Momentum 30** index methodologies published by NSE Indices) for any user-supplied NSE stock universe locally, exporting all stocks sorted from highest to lowest score.

---

## Table of Contents
1. [Core Architecture & Philosophy](#core-architecture--philosophy)
2. [Isolated `uv` Virtual Environment Setup](#isolated-uv-virtual-environment-setup)
3. [Methodology & Mathematical Formulas](#methodology--mathematical-formulas)
4. [Listing History, Age Tiers & Eligibility Checks](#listing-history-age-tiers--eligibility-checks)
5. [Dynamic Timeframe Lookbacks & On-Demand Runs](#dynamic-timeframe-lookbacks--on-demand-runs)
6. [Local Caching & Rate-Limit Resilience](#local-caching--rate-limit-resilience)
7. [Output Files & Complete Column Dictionary](#output-files--complete-column-dictionary)
8. [Scheduler & Automation Guide (Task Scheduler / Cron)](#scheduler--automation-guide)
9. [CLI Reference & Example Commands](#cli-reference--example-commands)

---

## 1. Core Architecture & Philosophy

- **Zero Proprietary Feeds**: Completely free and open-source. Requires no paid subscriptions, commercial API keys, or closed-source packages.
- **Isolated `uv` Stack**: Managed strictly via `uv` inside a dedicated local `.venv` so that system or user Python packages are never altered or polluted.
- **Non-Interactive & Headless**: Zero console prompts, zero `input()` calls, and zero GUI popups. Can be executed seamlessly from Windows Task Scheduler, Linux `cron`, or CI/CD pipelines.
- **Full Universe Output (No Buy/Sell Cutoffs)**: Does not enforce arbitrary stock count cutoffs (e.g. top 30 or top 50) or automatic buy/sell signals. It ranks and outputs the entire supplied universe with complete auditability, allowing you to select your desired portfolio size and weighting scheme.
- **Split & Bonus Adjusted**: Downloads corporate-action-adjusted prices (`auto_adjust=True`) from Yahoo Finance so stock splits, bonus shares, and dividends are accurately reflected.

---

## 2. Isolated `uv` Virtual Environment Setup

This project uses [`uv`](https://github.com/astral-sh/uv), the fast Python package and project manager.

### Step 1: Install `uv` (if not already installed)
- **Windows (PowerShell)**:
  ```powershell
  powershell -ExecutionPolicy ByPass -c "irm https://astral.sh/uv/install.ps1 | iex"
  ```
- **Linux / macOS**:
  ```bash
  curl -LsSf https://astral.sh/uv/install.sh | sh
  ```

### Step 2: Initialize & Install Dependencies Inside Project
From within `Momentum_index/`:
```bash
# Create dedicated virtual environment inside .venv
uv venv

# Synchronize / install required open-source packages
uv sync
```
*Alternatively, add packages explicitly:*
```bash
uv add yfinance pandas numpy python-dateutil openpyxl requests
```

### Step 3: Run the Engine
You can execute via `uv run` (which automatically selects the local `.venv`):
```bash
uv run python momentum_score.py --universe sample_universes/nifty_50.csv --tf1 12M --tf2 6M
```
Or invoke the dedicated virtual environment Python executable directly:
- **Windows**:
  ```powershell
  .\.venv\Scripts\python.exe momentum_score.py --universe sample_universes/nifty_50.csv --tf1 12M --tf2 6M
  ```
- **Linux / macOS**:
  ```bash
  ./.venv/bin/python momentum_score.py --universe sample_universes/nifty_50.csv --tf1 12M --tf2 6M
  ```

---

## 3. Methodology & Mathematical Formulas

The engine follows the quantitative framework published in the official NSE whitepaper for the **Nifty Midcap150 Momentum 50** and **Nifty200 Momentum 30** indices.

### Step 3.1: Cumulative Period Return
For a given lookback window bounded by start price $P_{\text{start}}$ and end price $P_{\text{end}}$:

$$\text{Period Return} = \frac{P_{\text{end}}}{P_{\text{start}}} - 1$$

*Note: In accordance with official NSE methodology, returns in the numerator are unannualized pure cumulative price returns across all timeframes.*

### Step 3.2: Daily Log Returns & Annualized Volatility
NSE computes price volatility using the standard deviation of daily logarithmic returns scaled to an annual basis by $\sqrt{252}$ across all timeframes (12M, 6M, 3M, 1M):
1. Daily log return for bar $t \in [1, \dots, N-1]$:
   $$r_t = \ln\left(\frac{P_t}{P_{t-1}}\right)$$
2. Daily log return standard deviation (sample standard deviation with Bessel correction `ddof=1`):
   $$\sigma_{\text{daily}} = \sqrt{\frac{1}{N - 2} \sum_{t=1}^{N-1} (r_t - \bar{r})^2}$$
3. Annualized Volatility:
   $$\sigma_{\text{annual}} = \sigma_{\text{daily}} \times \sqrt{252}$$

### Step 3.3: Volatility-Adjusted Momentum Ratio
For each timeframe $k \in \{\text{tf1}, \text{tf2}\}$:
$$\text{Momentum Ratio}_k = \frac{\text{Period Return}_k}{\sigma_{\text{annual}, k}}$$
*(If $\sigma_{\text{annual}, k} < 10^{-6}$ or is NaN, the ratio is safely recorded as NaN to prevent division by zero).*

### Step 3.4: Normalised Momentum Score (NSE Z-Score Method)
In the official Nifty Momentum methodology, momentum ratios across different time horizons are normalized via standard Z-scores across all eligible stocks in the universe:
1. Timeframe 1 Z-Score:
   $$Z_1 = \frac{\text{Ratio}_1 - \mu_1}{s_1}$$
2. Timeframe 2 Z-Score:
   $$Z_2 = \frac{\text{Ratio}_2 - \mu_2}{s_2}$$
   where $\mu_k$ and $s_k$ are the sample mean and sample standard deviation (`ddof=1`) of the momentum ratio for timeframe $k$ across the eligible universe.
3. Composite Normalised Momentum Score:
   $$\text{Normalised Momentum Score} = w_1 \cdot Z_1 + w_2 \cdot Z_2$$
   *(Default weights $w_1 = 0.5, w_2 = 0.5$, configurable via `--tf-weights 0.5,0.5`).*

### Step 3.5: Reference Weights (Market Cap Note)
In the official NSE index, constituent stock weights are determined by multiplying the Normalised Momentum Score by the stock's Free-Float Market Cap (with an individual stock weight cap of 5%).

Because reliable, point-in-time Free-Float / Investible Weight Factors (IWF) for all NSE stocks are not publicly exposed by free open-source APIs like `yfinance`, this engine computes two practical, transparent reference weighting benchmarks:
1. **`score_weight_pct`**: Proportional weighting over stocks with positive momentum scores:
   $$\text{Weight}_i = \frac{\max(\text{Momentum Score}_i, 0)}{\sum_j \max(\text{Momentum Score}_j, 0)} \times 100\%$$
2. **`equal_weight_pct`**: Equal weighting across all eligible stocks:
   $$\text{Weight}_i = \frac{100\%}{N_{\text{eligible}}}$$

---

## 4. Listing History, Age Tiers & Eligibility Checks

Newly listed stocks (IPOs) often lack sufficient trading history for long lookback windows. If included without checks, their windows are either arbitrarily truncated or crash the statistical standardization of the universe.

### Age Classification Tiers
For every stock, the engine computes `first_trade_date`, `last_trade_date`, `total_trading_days`, and decimal calendar age in months:
$$\text{Listing Age (Months)} = \text{Years} \times 12 + \text{Months} + \frac{\text{Days}}{30.4375}$$
Stocks are categorized into one of four tiers:
- **`12M+`**: Listing age $\ge 12.0$ months (qualified for $12\text{M}/6\text{M}$ and all shorter timeframes)
- **`6M-12M`**: Listing age between $6.0$ and $12.0$ months (qualified for $6\text{M}/3\text{M}$ and $3\text{M}/1\text{M}$)
- **`3M-6M`**: Listing age between $3.0$ and $6.0$ months (qualified for $3\text{M}/1\text{M}$)
- **`<3M`**: Listing age $< 3.0$ months (requires further trading history)

### Eligibility Separation
- **`ELIGIBLE`**: The stock has continuous trading history spanning **both** requested timeframes (`tf1` and `tf2`) without prolonged trading halts.
- **`INSUFFICIENT_HISTORY`**: The stock's listing date is after the required lookback start date. These stocks are **not silently truncated**; they are separated, documented with the exact start date needed and first traded date, and placed on a separate "Excluded Stocks" tab in Excel.
- **`DATA_ERROR` / `INACTIVE_OR_SUSPENDED`**: Stocks that are delisted, renamed, or have had no trades within 14 calendar days of the evaluation date.

---

## 5. Dynamic Timeframe Lookbacks & On-Demand Runs

The engine supports arbitrary dynamic timeframes passed via `--tf1` and `--tf2`:
- **Month-based**: `12M`, `6M`, `3M`, `1M`, `9M`, etc.
  - Slices back using `dateutil.relativedelta(months=M)` and snaps to the nearest preceding NSE trading day.
- **Day-based**: `252D`, `126D`, `63D`, `21D`, etc.
  - Steps back the exact number of trading bars.
- **Dynamic $N$**: The engine calculates and logs the exact count of trading bars ($N$) for each stock and timeframe individually.
- **Skip Recent Days (`--skip-recent-days k`)**: Drops the most recent $k$ trading days (e.g. `5` days) from the reference date to avoid short-term bid-ask bounce or mean-reversion noise.
- **Point-in-Time Evaluation (`--as-of YYYY-MM-DD`)**: Allows backtesting or auditing momentum scores as of any historical date.

---

## 6. Local Caching & Rate-Limit Resilience

To ensure rapid daily scheduler execution and prevent Yahoo Finance rate limits:
1. **Persistent CSV Cache**: Downloaded price series are saved to `data/cache/{SYMBOL}.csv`.
2. **Freshness Validation**: If the cached data was updated within `--cache-expiry-days` (default 1 day), the engine reads directly from disk without hitting the network.
3. **Negative Caching**: Symbols identified as invalid, delisted, or renamed are recorded with an `.unavailable` marker. Subsequent runs skip network retries for these symbols, ensuring sub-second runtimes.
4. **Polite Batching & Exponential Backoff**: Downloads are requested in configurable batches (`--batch-size 50`) with fallback to single-ticker retries (up to 3 attempts with exponential backoff).
5. **Cache Overrides**:
   - `--force-refresh`: Forces re-download and overwrites all local caches.
   - `--no-cache`: Disables reading and writing to disk cache.

---

## 7. Output Files & Complete Column Dictionary

Each run creates two files in the `outputs/` directory:
1. `momentum_{universe}_{tf1}_{tf2}_{timestamp}.csv` (and a symlink/copy `momentum_latest.csv`)
2. `momentum_{universe}_{tf1}_{tf2}_{timestamp}.xlsx` (and a symlink/copy `momentum_latest.xlsx`)

The Excel file contains three structured worksheets:
- **`Momentum Rankings`**: All `ELIGIBLE` stocks sorted by `rank` (1 = highest score), formatted with navy headers, zebra striping, and percentage formatting.
- **`Excluded Stocks`**: Stocks excluded due to `INSUFFICIENT_HISTORY`, inactivity, or data errors, with explicit explanatory reasons.
- **`Run Metadata`**: High-level execution summary, universe source, timestamps, weights, and stock counts.

### Column Reference Dictionary

| Column Name | Type | Description |
| :--- | :--- | :--- |
| `rank` | Integer | Overall momentum rank (1 = highest score). Only assigned to `ELIGIBLE` stocks. |
| `symbol` | String | Clean NSE stock ticker (e.g. `RELIANCE`, `TCS`). |
| `status` | String | Classification: `ELIGIBLE`, `INSUFFICIENT_HISTORY`, or `DATA_ERROR`. |
| `momentum_score` | Float | Final score used for ranking (Normalized Z-score or Raw Composite). |
| `score_weight_pct` | Float (%) | Proportional reference weight over stocks with positive momentum scores. |
| `equal_weight_pct` | Float (%) | Equal reference weight ($100 / N_{\text{eligible}}$). |
| `listing_tier` | String | Listing age bucket: `12M+`, `6M-12M`, `3M-6M`, `<3M`. |
| `listing_age_months` | Float | Decimal calendar months between first and last recorded trading days. |
| `first_trade_date` | Date | Earliest price observation date available in history. |
| `last_trade_date` | Date | Most recent trading date for this stock on or before evaluation date. |
| `total_trading_days` | Integer | Total trading bars available up to the evaluation date. |
| `tf1_window` | String | Timeframe 1 label (e.g. `12M`). |
| `tf1_start_date` | Date | Exact snapped start date for timeframe 1. |
| `tf1_end_date` | Date | Exact end date for timeframe 1. |
| `tf1_N_days` | Integer | Exact count of trading bars in timeframe 1 window. |
| `tf1_period_return` | Float (%) | Cumulative price return: $(P_{\text{end}} / P_{\text{start}}) - 1$. |
| `tf1_annualized_return` | Float (%) | Annualized return over $N$ bars: $(P_{\text{end}} / P_{\text{start}})^{(252/N)} - 1$. |
| `tf1_daily_log_vol` | Float (%) | Daily standard deviation of logarithmic returns (`ddof=1`). |
| `tf1_annual_vol` | Float (%) | Annualized volatility: $\sigma_{\text{daily}} \times \sqrt{252}$. |
| `tf1_raw_ratio` | Float | Volatility-adjusted return ratio: $\text{Return} / \sigma_{\text{annual}}$. |
| `tf1_z_score` | Float | Standardized Z-Score of timeframe 1 ratio across eligible stocks. |
| `tf2_window` | String | Timeframe 2 label (e.g. `6M`). |
| `tf2_start_date` | Date | Exact snapped start date for timeframe 2. |
| `tf2_end_date` | Date | Exact end date for timeframe 2. |
| `tf2_N_days` | Integer | Exact count of trading bars in timeframe 2 window. |
| `tf2_period_return` | Float (%) | Cumulative price return for timeframe 2. |
| `tf2_annualized_return` | Float (%) | Annualized return for timeframe 2. |
| `tf2_daily_log_vol` | Float (%) | Daily standard deviation of logarithmic returns for timeframe 2. |
| `tf2_annual_vol` | Float (%) | Annualized volatility for timeframe 2. |
| `tf2_raw_ratio` | Float | Volatility-adjusted return ratio for timeframe 2. |
| `tf2_z_score` | Float | Standardized Z-Score of timeframe 2 ratio across eligible stocks. |
| `raw_composite_score` | Float | Weighted average of raw ratios: $w_1 \cdot \text{Ratio}_1 + w_2 \cdot \text{Ratio}_2$. |
| `normalized_momentum_score`| Float | Weighted average of Z-Scores: $w_1 \cdot Z_1 + w_2 \cdot Z_2$. |
| `status_reason` | String | Explicit explanation if stock is ineligible or encountered errors. |

---

## 8. Scheduler & Automation Guide

The engine is engineered specifically for hands-off scheduled runs.

### Option A: Windows Task Scheduler via Helper Script (Recommended)
A PowerShell helper script is included to register the task in Windows Task Scheduler with a single command:
```powershell
powershell -ExecutionPolicy Bypass -File .\setup_scheduler_windows.ps1 -DailyTime "16:30" -Universe "sample_universes/nifty_50.csv" -Tf1 "12M" -Tf2 "6M"
```
- Schedules the task to run Monday through Friday at 4:30 PM IST (NSE closes at 3:30 PM IST).
- Writes execution logs to `logs/momentum_run_YYYYMMDD_HHMMSS.log`.
- To test immediately:
  ```powershell
  Start-ScheduledTask -TaskName "NiftyMomentumScoreEngine"
  ```
- To remove the scheduled task:
  ```powershell
  Unregister-ScheduledTask -TaskName "NiftyMomentumScoreEngine" -Confirm:$false
  ```

### Option B: Windows Task Scheduler via GUI
1. Open **Task Scheduler** (`taskschd.msc`).
2. Click **Create Basic Task...** and name it `Nifty Momentum Engine`.
3. Set Trigger to **Weekly** -> select Monday through Friday at `16:30`.
4. Set Action to **Start a program**:
   - **Program/script**: `C:\Users\<user>\Desktop\Momentum_index\run_momentum.bat`
   - **Add arguments**: `--universe sample_universes/nifty_50.csv --tf1 12M --tf2 6M`
   - **Start in**: `C:\Users\<user>\Desktop\Momentum_index\`
5. Check **Run whether user is logged on or not** and save.

### Option C: Linux / macOS `cron`
Open crontab:
```bash
crontab -e
```
Add the following line to run at 16:30 IST (11:00 UTC) every weekday:
```cron
0 11 * * 1-5 /path/to/Momentum_index/run_momentum.sh --universe sample_universes/nifty_50.csv --tf1 12M --tf2 6M
```

---

## 9. CLI Reference & Example Commands

### 1. Standard 12M / 6M Momentum (Official Nifty Momentum 50 Style)
```bash
uv run python momentum_score.py --universe sample_universes/nifty_50.csv --tf1 12M --tf2 6M
```

### 2. Medium / Short 6M / 3M Momentum
```bash
uv run python momentum_score.py --universe sample_universes/nifty_midcap150_sample.csv --tf1 6M --tf2 3M
```

### 3. Short / Ultra-Short 3M / 1M Momentum (Agile Rotation with Annualized Returns)
```bash
uv run python momentum_score.py --universe sample_universes/nifty_50.csv --tf1 3M --tf2 1M --annualize-returns
```

### 4. Skip Recent 5 Trading Days (Mitigate 1-Week Reversal Noise)
```bash
uv run python momentum_score.py --universe sample_universes/nifty_50.csv --tf1 12M --tf2 6M --skip-recent-days 5
```

### 5. Historical Point-in-Time Audit
```bash
uv run python momentum_score.py --universe sample_universes/nifty_50.csv --tf1 12M --tf2 6M --as-of 2025-12-31
```

### 6. Custom Weights (e.g. 60% Weight to 12M, 40% Weight to 6M)
```bash
uv run python momentum_score.py --universe sample_universes/nifty_50.csv --tf1 12M --tf2 6M --tf-weights 0.6,0.4
```

### 7. Plain Text Universe Input
```bash
uv run python momentum_score.py --universe sample_universes/sample_tickers.txt --tf1 12M --tf2 6M
```
