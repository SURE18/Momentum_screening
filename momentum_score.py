#!/usr/bin/env python3
"""
Nifty Momentum Score Calculator
================================
A non-interactive, scheduler-friendly Python script built strictly with open-source
libraries (yfinance, pandas, numpy, python-dateutil, openpyxl) that computes
Nifty Momentum-style scores (modeled on the Nifty Midcap150 Momentum 50 methodology)
for any user-supplied NSE stock universe locally, and exports all stocks sorted
from highest to lowest score.

Methodology Highlights:
- Timeframe Momentum Ratios:
    Ratio_1 = Return_1 / Annualized_Volatility_1
    Ratio_2 = Return_2 / Annualized_Volatility_2
  Where Volatility is computed from daily log returns scaled by sqrt(252).
- Normalised Momentum Score (NSE Standard):
    Z_1 = (Ratio_1 - Mean(Ratio_1)) / Std(Ratio_1)
    Z_2 = (Ratio_2 - Mean(Ratio_2)) / Std(Ratio_2)
    Normalised Momentum Score = w1 * Z_1 + w2 * Z_2  (default 50% each)
- Listing History & Eligibility Checks:
    Stocks must have sufficient trading history spanning both timeframes.
    Stocks with insufficient history (e.g. recent IPOs) are classified into tiers
    (12M+, 6M-12M, 3M-6M, <3M) and cleanly separated rather than truncated.
- Full Universe Output:
    Outputs all stocks ranked descending with complete auditability of every
    intermediate step (returns, volatilities, raw ratios, z-scores, dates, N).
"""

from __future__ import annotations

import argparse
import datetime
import logging
import os
import sys
import time
from pathlib import Path
from typing import Dict, List, Optional, Tuple, Any

import numpy as np
import pandas as pd
from dateutil.relativedelta import relativedelta
import yfinance as yf

# Configure logger
logger = logging.getLogger("momentum_score")


def setup_logger(log_level: str = "INFO") -> None:
    """Configures structured, non-interactive logging to stdout."""
    level = getattr(logging, log_level.upper(), logging.INFO)
    logger.setLevel(level)
    handler = logging.StreamHandler(sys.stdout)
    formatter = logging.Formatter(
        fmt="[%(asctime)s] [%(levelname)s] %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )
    handler.setFormatter(formatter)
    logger.handlers.clear()
    logger.addHandler(handler)


def parse_timeframe(tf_str: str) -> Tuple[str, int]:
    """
    Parses timeframe strings like '12M', '6M', '3M', '1M', '252D', '126D', '63D', '21D'.
    Returns:
        (unit, value): unit is 'M' (months) or 'D' (trading days).
    """
    tf_clean = tf_str.strip().upper()
    if tf_clean.endswith("M"):
        try:
            val = int(tf_clean[:-1])
            if val <= 0:
                raise ValueError
            return "M", val
        except ValueError:
            raise ValueError(f"Invalid month timeframe: '{tf_str}'. Expected format like '12M', '6M', '3M'.")
    elif tf_clean.endswith("D"):
        try:
            val = int(tf_clean[:-1])
            if val <= 0:
                raise ValueError
            return "D", val
        except ValueError:
            raise ValueError(f"Invalid day timeframe: '{tf_str}'. Expected format like '252D', '126D'.")
    else:
        try:
            val = int(tf_clean)
            return "M", val
        except ValueError:
            raise ValueError(
                f"Unrecognized timeframe format '{tf_str}'. Use 'NM' for months (e.g. 12M) or 'ND' for days (e.g. 252D)."
            )


def load_universe(file_path: str) -> List[str]:
    """
    Loads stock symbols from a CSV or TXT file.
    Supports clean NSE symbols (e.g., RELIANCE, TCS) or Yahoo tickers (e.g., RELIANCE.NS).
    Strips comments, whitespace, and deduplicates while preserving order.
    """
    p = Path(file_path)
    if not p.is_file():
        raise FileNotFoundError(f"Universe file not found: {file_path}")

    symbols: List[str] = []

    if p.suffix.lower() == ".txt":
        with open(p, "r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line or line.startswith("#"):
                    continue
                parts = [token.strip() for token in line.split(",") if token.strip()]
                for token in parts:
                    clean = token.upper()
                    if clean.endswith(".NS") or clean.endswith(".BO"):
                        clean = clean.split(".")[0]
                    if clean:
                        symbols.append(clean)
    else:
        try:
            df = pd.read_csv(p)
        except Exception as e:
            raise ValueError(f"Failed to read CSV universe file '{file_path}': {e}")

        candidate_cols = ["symbol", "ticker", "nse_symbol", "stock", "code", "symbol_name"]
        matched_col = None
        for col in df.columns:
            if str(col).strip().lower() in candidate_cols:
                matched_col = col
                break

        if matched_col is not None:
            raw_symbols = df[matched_col].dropna().astype(str).tolist()
        else:
            first_col = df.columns[0]
            first_header = str(first_col).strip().upper()
            raw_symbols = []
            if len(first_header) <= 15 and first_header.isalnum():
                raw_symbols.append(first_header)
            raw_symbols.extend(df[first_col].dropna().astype(str).tolist())

        for token in raw_symbols:
            clean = token.strip().upper()
            if not clean or clean.startswith("#"):
                continue
            if clean.endswith(".NS") or clean.endswith(".BO"):
                clean = clean.split(".")[0]
            if clean:
                symbols.append(clean)

    unique_symbols = list(dict.fromkeys(symbols))
    if not unique_symbols:
        raise ValueError(f"No valid stock symbols extracted from {file_path}")

    return unique_symbols


class PriceCacheManager:
    """
    Manages fetching and saving of corporate-action-adjusted stock price history.
    - Always downloads fresh data directly from Yahoo Finance by default.
    - Saves/replaces each stock's CSV in cache_dir.
    - Supports --delete-cache to automatically clean up all downloaded stock CSVs after calculation.
    - Supports optional --use-cache flag if offline/cached execution is ever explicitly requested.
    """

    def __init__(
        self,
        cache_dir: str = "data/cache",
        history_period: str = "3y",
        use_cache: bool = False,
        delete_cache: bool = False,
    ):
        self.cache_dir = Path(cache_dir)
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        self.history_period = history_period
        self.use_cache = use_cache
        self.delete_cache = delete_cache

    def _get_cache_path(self, clean_symbol: str) -> Path:
        return self.cache_dir / f"{clean_symbol}.csv"

    def _get_unavailable_marker_path(self, clean_symbol: str) -> Path:
        return self.cache_dir / f"{clean_symbol}.unavailable"

    def load_from_cache(self, clean_symbol: str) -> Optional[pd.Series]:
        """Loads adjusted Close price series from cache if present."""
        if not self.use_cache:
            return None

        # Check negative cache
        if self._get_unavailable_marker_path(clean_symbol).is_file():
            return None

        cache_path = self._get_cache_path(clean_symbol)
        if not cache_path.is_file():
            return None
        try:
            df = pd.read_csv(cache_path, parse_dates=["Date"], index_col="Date")
            if "Close" in df.columns:
                series = df["Close"].dropna().sort_index()
                if series.index.tz is not None:
                    series.index = series.index.tz_localize(None)
                return series
        except Exception as e:
            logger.debug(f"Failed to read cache for {clean_symbol}: {e}")
        return None

    def save_to_cache(self, clean_symbol: str, series: Optional[pd.Series]) -> None:
        """Saves or replaces stock price series to local CSV, or records an unavailable marker."""
        try:
            if series is None or series.empty:
                marker = self._get_unavailable_marker_path(clean_symbol)
                marker.touch()
            else:
                cache_path = self._get_cache_path(clean_symbol)
                df = pd.DataFrame({"Close": series})
                df.index.name = "Date"
                df.to_csv(cache_path)
                # Clear negative marker if it existed
                marker = self._get_unavailable_marker_path(clean_symbol)
                if marker.is_file():
                    marker.unlink()
        except Exception as e:
            logger.warning(f"Failed to write cache for {clean_symbol}: {e}")

    def cleanup_cache(self) -> None:
        """Deletes all downloaded stock CSVs and cache markers when delete_cache is True."""
        if not self.delete_cache:
            return
        logger.info(f"Deleting downloaded stock data from '{self.cache_dir}' (--delete-cache is set)...")
        deleted_count = 0
        for p in self.cache_dir.glob("*"):
            if p.is_file() and (p.suffix in [".csv", ".unavailable"] or p.name.endswith(".csv")):
                try:
                    p.unlink()
                    deleted_count += 1
                except Exception as e:
                    logger.debug(f"Could not delete {p}: {e}")
        logger.info(f"Cleaned up {deleted_count} files from '{self.cache_dir}'.")

    def fetch_universe_data(
        self,
        symbols: List[str],
        batch_size: int = 50,
        as_of: Optional[datetime.date] = None,
    ) -> Dict[str, Optional[pd.Series]]:
        """
        Retrieves adjusted price series for all symbols.
        Always downloads fresh data from Yahoo Finance and replaces local CSVs,
        unless --use-cache is explicitly specified.
        """
        results: Dict[str, Optional[pd.Series]] = {}
        to_download: List[str] = []

        if self.use_cache:
            for sym in symbols:
                cached = self.load_from_cache(sym)
                if cached is not None and not cached.empty:
                    results[sym] = cached
                    continue
                to_download.append(sym)
        else:
            to_download = list(symbols)

        cached_valid_count = sum(1 for v in results.values() if v is not None)
        logger.info(
            f"Universe size: {len(symbols)} stocks | "
            f"Cached: {cached_valid_count} | "
            f"Downloading fresh from Yahoo: {len(to_download)}"
        )

        if not to_download:
            return results

        # Process in batches
        for i in range(0, len(to_download), batch_size):
            batch = to_download[i : i + batch_size]
            yf_tickers = [f"{s}.NS" for s in batch]
            logger.info(
                f"Downloading batch {i // batch_size + 1}/{(len(to_download) - 1) // batch_size + 1} "
                f"({len(batch)} tickers from Yahoo Finance)..."
            )

            batch_data = None
            try:
                batch_data = yf.download(
                    yf_tickers,
                    period=self.history_period,
                    auto_adjust=True,
                    progress=False,
                    threads=True,
                )
            except Exception as e:
                logger.warning(f"Batch download failed: {e}. Falling back to individual downloads.")

            for sym, yf_tick in zip(batch, yf_tickers):
                series = None
                if batch_data is not None and not batch_data.empty and "Close" in batch_data:
                    close_df = batch_data["Close"]
                    if isinstance(close_df, pd.DataFrame) and yf_tick in close_df.columns:
                        s = close_df[yf_tick].dropna().sort_index()
                        if not s.empty:
                            series = s
                    elif isinstance(close_df, pd.Series):
                        s = close_df.dropna().sort_index()
                        if not s.empty:
                            series = s

                if series is None or series.empty:
                    series = self._download_single_with_retry(sym, yf_tick)

                if series is not None and not series.empty:
                    if series.index.tz is not None:
                        series.index = series.index.tz_localize(None)
                    results[sym] = series
                    self.save_to_cache(sym, series)  # Replaces existing CSV
                else:
                    logger.warning(f"[{sym}] No price data available from Yahoo Finance.")
                    results[sym] = None
                    self.save_to_cache(sym, None)

            if i + batch_size < len(to_download):
                time.sleep(0.5)

        return results

    def _download_single_with_retry(
        self, clean_symbol: str, yf_ticker: str, max_retries: int = 3
    ) -> Optional[pd.Series]:
        """Downloads an individual ticker with exponential backoff retry."""
        for attempt in range(1, max_retries + 1):
            try:
                df = yf.download(
                    yf_ticker,
                    period=self.history_period,
                    auto_adjust=True,
                    progress=False,
                )
                if df is not None and not df.empty and "Close" in df:
                    close_df = df["Close"]
                    if isinstance(close_df, pd.DataFrame):
                        s = close_df.iloc[:, 0].dropna().sort_index()
                    else:
                        s = close_df.dropna().sort_index()
                    if not s.empty:
                        return s
            except Exception as e:
                logger.debug(f"Attempt {attempt}/{max_retries} for {clean_symbol} failed: {e}")
                if attempt < max_retries:
                    time.sleep(1.0 * (2 ** (attempt - 1)))
        return None


def calculate_listing_age(
    first_date: datetime.date, last_date: datetime.date
) -> Tuple[float, str]:
    """
    Computes approximate listing age in calendar months and assigns listing tier.
    Tiers: '12M+', '6M-12M', '3M-6M', '<3M'.
    """
    delta = relativedelta(last_date, first_date)
    age_months = round(delta.years * 12 + delta.months + delta.days / 30.4375, 1)

    if age_months >= 12.0:
        tier = "12M+"
    elif age_months >= 6.0:
        tier = "6M-12M"
    elif age_months >= 3.0:
        tier = "3M-6M"
    else:
        tier = "<3M"

    return age_months, tier


def slice_timeframe(
    price_series: pd.Series,
    ref_end_date: datetime.date,
    tf_unit: str,
    tf_val: int,
) -> Tuple[bool, Optional[pd.Series], Dict[str, Any]]:
    """
    Slices the price series for a given timeframe ending at ref_end_date.
    Determines start date, dynamic N (trading days), and validates listing sufficiency.
    """
    info: Dict[str, Any] = {
        "start_date": None,
        "end_date": None,
        "N": 0,
        "reason": "",
    }

    available = price_series[price_series.index.date <= ref_end_date]
    if available.empty:
        info["reason"] = f"No price observations available on or before {ref_end_date}"
        return False, None, info

    actual_end_date = available.index[-1].date()
    info["end_date"] = actual_end_date

    if tf_unit == "M":
        target_start = actual_end_date - relativedelta(months=tf_val)
        candidates = available[available.index.date <= target_start]
        if candidates.empty:
            first_date = available.index[0].date()
            if first_date > target_start + datetime.timedelta(days=5):
                info["reason"] = (
                    f"First trade date ({first_date}) is after required timeframe start ({target_start})"
                )
                return False, None, info
            snapped_start_idx = 0
        else:
            snapped_start_idx = available.index.get_loc(candidates.index[-1])
            if not isinstance(snapped_start_idx, int):
                snapped_start_idx = snapped_start_idx.stop - 1

        window_series = available.iloc[snapped_start_idx:]
    elif tf_unit == "D":
        if len(available) < tf_val + 1:
            info["reason"] = (
                f"Requires {tf_val + 1} trading bars, but only {len(available)} bars exist up to {actual_end_date}"
            )
            return False, None, info
        window_series = available.iloc[-(tf_val + 1) :]
    else:
        info["reason"] = f"Unsupported timeframe unit: {tf_unit}"
        return False, None, info

    if len(window_series) < 2:
        info["reason"] = "Window contains fewer than 2 trading bars; return cannot be computed"
        return False, None, info

    info["start_date"] = window_series.index[0].date()
    info["N"] = len(window_series)

    if tf_unit == "M":
        expected_bars = tf_val * 20
        if len(window_series) < int(expected_bars * 0.70):
            info["reason"] = (
                f"Sparse trading data in window: only {len(window_series)} bars found (expected >= {int(expected_bars * 0.70)})"
            )
            return False, None, info

    return True, window_series, info


def compute_timeframe_metrics(
    window_series: pd.Series,
) -> Dict[str, float]:
    """
    Computes cumulative period return, daily log returns,
    annualized volatility, and volatility-adjusted momentum ratio.
    Modeled strictly on NSE Nifty Momentum Index methodology:
        Period Return = (P_end / P_start) - 1
        r_t = ln(P_t / P_{t-1})
        sigma_annual = std(r_t, ddof=1) * sqrt(252)
        Ratio = Period Return / sigma_annual
    """
    p_start = float(window_series.iloc[0])
    p_end = float(window_series.iloc[-1])

    # 1. Period Return: (P_end / P_start) - 1 (unannualized cumulative return)
    if p_start <= 0:
        period_return = 0.0
    else:
        period_return = (p_end / p_start) - 1.0

    # 2. Daily Log Returns: r_t = ln(P_t / P_{t-1})
    daily_prices = window_series.values
    with np.errstate(divide="ignore", invalid="ignore"):
        log_returns = np.diff(np.log(daily_prices))
    log_returns = log_returns[np.isfinite(log_returns)]

    # 3. Volatility Scaling (NSE-style): sigma_annual = std(r_t, ddof=1) * sqrt(252)
    if len(log_returns) > 1:
        daily_vol = float(np.std(log_returns, ddof=1))
        annual_vol = daily_vol * np.sqrt(252.0)
    else:
        daily_vol = 0.0
        annual_vol = 0.0

    # 4. Volatility-Adjusted Momentum Ratio: Return / Annualized Volatility
    if annual_vol < 1e-6 or np.isnan(annual_vol):
        raw_ratio = np.nan
    else:
        raw_ratio = period_return / annual_vol

    return {
        "p_start": p_start,
        "p_end": p_end,
        "period_return": period_return,
        "daily_log_vol": daily_vol,
        "annual_vol": annual_vol,
        "raw_ratio": raw_ratio,
    }


def compute_universe_momentum(
    universe_symbols: List[str],
    price_data: Dict[str, Optional[pd.Series]],
    tf1: str = "12M",
    tf2: str = "6M",
    tf_weights: Tuple[float, float] = (0.5, 0.5),
    skip_recent_days: int = 0,
    as_of: Optional[datetime.date] = None,
    score_type: str = "zscore",
) -> pd.DataFrame:
    """
    Evaluates momentum scores for the entire universe.
    Separates ELIGIBLE stocks from INSUFFICIENT_HISTORY / DATA_ERROR stocks.
    Normalizes scores via Z-score (NSE standard) or raw score average.
    """
    tf1_unit, tf1_val = parse_timeframe(tf1)
    tf2_unit, tf2_val = parse_timeframe(tf2)

    # Determine common reference evaluation date across available data
    all_dates = set()
    for series in price_data.values():
        if series is not None and not series.empty:
            if as_of is not None:
                sub = series[series.index.date <= as_of]
                all_dates.update(sub.index.date)
            else:
                all_dates.update(series.index.date)

    if not all_dates:
        raise ValueError("No price dates found for any stock in the universe.")

    sorted_dates = sorted(all_dates)
    if skip_recent_days > 0:
        if len(sorted_dates) <= skip_recent_days:
            raise ValueError(
                f"skip_recent_days ({skip_recent_days}) exceeds total available trading dates ({len(sorted_dates)})"
            )
        ref_date = sorted_dates[-(skip_recent_days + 1)]
    else:
        ref_date = sorted_dates[-1]

    logger.info(f"Evaluation Reference Date (T_end): {ref_date} (skip_recent_days={skip_recent_days})")

    records: List[Dict[str, Any]] = []

    for sym in universe_symbols:
        series = price_data.get(sym)

        rec: Dict[str, Any] = {
            "rank": np.nan,
            "symbol": sym,
            "status": "ELIGIBLE",
            "momentum_score": np.nan,
            "score_weight_pct": np.nan,
            "equal_weight_pct": np.nan,
            "listing_tier": "",
            "listing_age_months": np.nan,
            "first_trade_date": None,
            "last_trade_date": None,
            "total_trading_days": 0,
            # TF1
            "tf1_window": tf1,
            "tf1_start_date": None,
            "tf1_end_date": None,
            "tf1_N_days": 0,
            "tf1_period_return": np.nan,
            "tf1_daily_log_vol": np.nan,
            "tf1_annual_vol": np.nan,
            "tf1_raw_ratio": np.nan,
            "tf1_z_score": np.nan,
            # TF2
            "tf2_window": tf2,
            "tf2_start_date": None,
            "tf2_end_date": None,
            "tf2_N_days": 0,
            "tf2_period_return": np.nan,
            "tf2_daily_log_vol": np.nan,
            "tf2_annual_vol": np.nan,
            "tf2_raw_ratio": np.nan,
            "tf2_z_score": np.nan,
            # Composites & Explanations
            "raw_composite_score": np.nan,
            "normalized_momentum_score": np.nan,
            "status_reason": "",
        }

        if series is None or series.empty:
            rec["status"] = "DATA_ERROR"
            rec["status_reason"] = "No price data downloaded or cached (symbol may be delisted or invalid)"
            records.append(rec)
            continue

        series_avail = series[series.index.date <= ref_date]
        if series_avail.empty:
            rec["status"] = "DATA_ERROR"
            rec["status_reason"] = f"No trading bars on or before {ref_date}"
            records.append(rec)
            continue

        first_date = series_avail.index[0].date()
        last_date = series_avail.index[-1].date()
        total_bars = len(series_avail)
        age_months, tier = calculate_listing_age(first_date, last_date)

        rec["first_trade_date"] = first_date
        rec["last_trade_date"] = last_date
        rec["total_trading_days"] = total_bars
        rec["listing_age_months"] = age_months
        rec["listing_tier"] = tier

        # Check recency of last trading day
        days_gap = (ref_date - last_date).days
        if days_gap > 14:
            rec["status"] = "INACTIVE_OR_SUSPENDED"
            rec["status_reason"] = f"Last trade date {last_date} is {days_gap} calendar days before {ref_date}"
            records.append(rec)
            continue

        # Slice TF1 & TF2
        ok1, series_tf1, info1 = slice_timeframe(series_avail, ref_date, tf1_unit, tf1_val)
        ok2, series_tf2, info2 = slice_timeframe(series_avail, ref_date, tf2_unit, tf2_val)

        rec["tf1_start_date"] = info1["start_date"]
        rec["tf1_end_date"] = info1["end_date"]
        rec["tf1_N_days"] = info1["N"]

        rec["tf2_start_date"] = info2["start_date"]
        rec["tf2_end_date"] = info2["end_date"]
        rec["tf2_N_days"] = info2["N"]

        if not ok1 or not ok2:
            reasons = []
            if not ok1:
                reasons.append(f"TF1 ({tf1}): {info1['reason']}")
            if not ok2:
                reasons.append(f"TF2 ({tf2}): {info2['reason']}")
            rec["status"] = "INSUFFICIENT_HISTORY"
            rec["status_reason"] = " | ".join(reasons)
            records.append(rec)
            continue

        # Compute metrics for TF1
        m1 = compute_timeframe_metrics(series_tf1)
        rec["tf1_period_return"] = m1["period_return"]
        rec["tf1_daily_log_vol"] = m1["daily_log_vol"]
        rec["tf1_annual_vol"] = m1["annual_vol"]
        rec["tf1_raw_ratio"] = m1["raw_ratio"]

        # Compute metrics for TF2
        m2 = compute_timeframe_metrics(series_tf2)
        rec["tf2_period_return"] = m2["period_return"]
        rec["tf2_daily_log_vol"] = m2["daily_log_vol"]
        rec["tf2_annual_vol"] = m2["annual_vol"]
        rec["tf2_raw_ratio"] = m2["raw_ratio"]

        if np.isnan(m1["raw_ratio"]) or np.isnan(m2["raw_ratio"]):
            rec["status"] = "ZERO_OR_INVALID_VOLATILITY"
            rec["status_reason"] = "Annualized volatility is zero or invalid"
            records.append(rec)
            continue

        records.append(rec)

    df_out = pd.DataFrame(records)

    # Normalize and compute Composite Scores for ELIGIBLE stocks
    mask_eligible = df_out["status"] == "ELIGIBLE"
    eligible_count = int(mask_eligible.sum())

    if eligible_count > 0:
        w1, w2 = tf_weights
        tot_w = w1 + w2
        w1, w2 = w1 / tot_w, w2 / tot_w

        r1 = df_out.loc[mask_eligible, "tf1_raw_ratio"].values
        r2 = df_out.loc[mask_eligible, "tf2_raw_ratio"].values

        mean1 = float(np.mean(r1))
        std1 = float(np.std(r1, ddof=1)) if eligible_count > 1 else 1.0
        if std1 < 1e-9:
            std1 = 1.0

        mean2 = float(np.mean(r2))
        std2 = float(np.std(r2, ddof=1)) if eligible_count > 1 else 1.0
        if std2 < 1e-9:
            std2 = 1.0

        z1 = (r1 - mean1) / std1
        z2 = (r2 - mean2) / std2

        norm_score = w1 * z1 + w2 * z2
        raw_composite = w1 * r1 + w2 * r2

        df_out.loc[mask_eligible, "tf1_z_score"] = z1
        df_out.loc[mask_eligible, "tf2_z_score"] = z2
        df_out.loc[mask_eligible, "normalized_momentum_score"] = norm_score
        df_out.loc[mask_eligible, "raw_composite_score"] = raw_composite

        if score_type == "raw":
            final_score = raw_composite
        else:
            final_score = norm_score

        df_out.loc[mask_eligible, "momentum_score"] = final_score

        # Rank descending: 1 = highest score
        ranks = pd.Series(final_score, index=df_out[mask_eligible].index).rank(
            ascending=False, method="min"
        )
        df_out.loc[mask_eligible, "rank"] = ranks.astype(int)

        # Reference Weights
        pos_scores = np.maximum(final_score, 0.0)
        sum_pos = np.sum(pos_scores)
        if sum_pos > 0:
            score_weights = (pos_scores / sum_pos) * 100.0
        else:
            score_weights = np.full(eligible_count, 100.0 / eligible_count)

        df_out.loc[mask_eligible, "score_weight_pct"] = score_weights
        df_out.loc[mask_eligible, "equal_weight_pct"] = 100.0 / eligible_count

    # Sort output: Eligible stocks by Rank ascending, followed by non-eligible
    df_eligible = df_out[mask_eligible].sort_values("rank", ascending=True)
    df_non_eligible = df_out[~mask_eligible].sort_values(["status", "symbol"], ascending=[True, True])
    df_final = pd.concat([df_eligible, df_non_eligible], ignore_index=True)

    return df_final


def export_results(
    df: pd.DataFrame,
    universe_name: str,
    tf1: str,
    tf2: str,
    output_dir: str = "outputs",
    metadata: Optional[Dict[str, Any]] = None,
) -> Tuple[Path, Optional[Path]]:
    """
    Exports results to CSV and formatted Excel workbook with separate tabs.
    Also creates un-timestamped 'latest' copies for scheduled automated pipelines.
    """
    out_path = Path(output_dir)
    out_path.mkdir(parents=True, exist_ok=True)

    timestamp_str = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
    clean_univ = universe_name.replace(" ", "_").lower()
    base_name = f"momentum_{clean_univ}_{tf1}_{tf2}_{timestamp_str}"

    csv_file = out_path / f"{base_name}.csv"
    latest_csv = out_path / "momentum_latest.csv"

    # Export CSV
    df.to_csv(csv_file, index=False)
    try:
        df.to_csv(latest_csv, index=False)
    except Exception as e:
        logger.debug(f"Could not write latest CSV copy: {e}")

    # Export Excel if openpyxl is installed
    excel_file = out_path / f"{base_name}.xlsx"
    latest_excel = out_path / "momentum_latest.xlsx"

    try:
        import openpyxl
        from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
        from openpyxl.utils import get_column_letter

        wb = openpyxl.Workbook()
        wb.remove(wb.active)

        # Style definitions
        header_fill = PatternFill(start_color="1F4E78", end_color="1F4E78", fill_type="solid")
        header_font = Font(name="Calibri", size=11, bold=True, color="FFFFFF")
        regular_font = Font(name="Calibri", size=10)
        zebra_fill = PatternFill(start_color="F9FAFB", end_color="F9FAFB", fill_type="solid")
        thin_border = Border(
            left=Side(style="thin", color="E5E7EB"),
            right=Side(style="thin", color="E5E7EB"),
            top=Side(style="thin", color="E5E7EB"),
            bottom=Side(style="thin", color="E5E7EB"),
        )

        # Sheet 1: Momentum Rankings (Eligible stocks)
        ws_rankings = wb.create_sheet(title="Momentum Rankings")
        df_eligible = df[df["status"] == "ELIGIBLE"].copy()

        cols = list(df.columns)
        ws_rankings.append(cols)
        for col_idx, col_name in enumerate(cols, 1):
            cell = ws_rankings.cell(row=1, column=col_idx)
            cell.fill = header_fill
            cell.font = header_font
            cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)

        for row_idx, row in enumerate(df_eligible.itertuples(index=False), 2):
            row_vals = list(row)
            if not np.isnan(row_vals[0]):
                row_vals[0] = int(row_vals[0])
            ws_rankings.append(row_vals)
            fill_to_apply = zebra_fill if row_idx % 2 == 0 else PatternFill(fill_type=None)
            for col_idx in range(1, len(cols) + 1):
                cell = ws_rankings.cell(row=row_idx, column=col_idx)
                cell.font = regular_font
                cell.border = thin_border
                if fill_to_apply.fill_type:
                    cell.fill = fill_to_apply

                col_name = cols[col_idx - 1]
                if "return" in col_name or "vol" in col_name or "pct" in col_name:
                    cell.number_format = "0.00%"
                elif "score" in col_name or "ratio" in col_name:
                    cell.number_format = "0.0000"
                elif col_name in ["rank", "tf1_N_days", "tf2_N_days", "total_trading_days"]:
                    cell.number_format = "#,##0"

        # Sheet 2: Excluded & Insufficient History Stocks
        ws_excluded = wb.create_sheet(title="Excluded Stocks")
        df_excluded = df[df["status"] != "ELIGIBLE"].copy()
        ws_excluded.append(cols)
        for col_idx in range(1, len(cols) + 1):
            cell = ws_excluded.cell(row=1, column=col_idx)
            cell.fill = PatternFill(start_color="843C0C", end_color="843C0C", fill_type="solid")
            cell.font = header_font
            cell.alignment = Alignment(horizontal="center", vertical="center")

        for row_idx, row in enumerate(df_excluded.itertuples(index=False), 2):
            ws_excluded.append(list(row))
            for col_idx in range(1, len(cols) + 1):
                cell = ws_excluded.cell(row=row_idx, column=col_idx)
                cell.font = regular_font
                cell.border = thin_border

        # Sheet 3: Run Metadata & Parameters
        ws_meta = wb.create_sheet(title="Run Metadata")
        ws_meta.column_dimensions["A"].width = 28
        ws_meta.column_dimensions["B"].width = 45

        ws_meta.append(["Parameter / Metric", "Value"])
        ws_meta.cell(row=1, column=1).font = header_font
        ws_meta.cell(row=1, column=1).fill = header_fill
        ws_meta.cell(row=1, column=2).font = header_font
        ws_meta.cell(row=1, column=2).fill = header_fill

        if metadata:
            for k, v in metadata.items():
                ws_meta.append([str(k), str(v)])

        # Auto-adjust column widths
        for ws in wb.worksheets:
            for col in ws.columns:
                max_len = 0
                col_letter = get_column_letter(col[0].column)
                for cell in col:
                    val_str = str(cell.value or "")
                    if "\n" in val_str:
                        val_str = max(val_str.split("\n"), key=len)
                    max_len = max(max_len, len(val_str))
                ws.column_dimensions[col_letter].width = max(max_len + 3, 12)

        wb.save(excel_file)
        try:
            wb.save(latest_excel)
        except Exception:
            pass

    except ImportError:
        logger.warning("openpyxl is not installed. Excel export skipped.")
        excel_file = None

    return csv_file, excel_file


def print_run_summary(
    universe_file: str,
    total_tickers: int,
    eligible_count: int,
    excluded_count: int,
    tf1: str,
    tf2: str,
    ref_date: datetime.date,
    csv_file: Path,
    excel_file: Optional[Path],
    df: pd.DataFrame,
    elapsed_sec: float,
) -> None:
    """Prints a clean, informative console summary designed for scheduler logs."""
    border = "=" * 80
    print("\n" + border)
    print(" NIFTY MOMENTUM SCORE ENGINE - EXECUTION SUMMARY")
    print(border)
    print(f" Universe File       : {universe_file}")
    print(f" Reference Date      : {ref_date}")
    print(f" Timeframe 1 (TF1)   : {tf1}")
    print(f" Timeframe 2 (TF2)   : {tf2}")
    print(f" Total Stocks Input  : {total_tickers}")
    print(f" Eligible Stocks     : {eligible_count} ({eligible_count / max(total_tickers, 1) * 100:.1f}%)")
    print(f" Excluded / Waitlist : {excluded_count}")
    print(f" Execution Duration  : {elapsed_sec:.2f} seconds")
    print(f" Output CSV Path     : {csv_file}")
    if excel_file:
        print(f" Output Excel Path   : {excel_file}")
    print(border)

    # Top 5 Preview
    df_eligible = df[df["status"] == "ELIGIBLE"]
    if not df_eligible.empty:
        print("\n TOP 5 MOMENTUM LEADERS:")
        preview_cols = [
            "rank",
            "symbol",
            "momentum_score",
            "tf1_period_return",
            "tf1_annual_vol",
            "tf2_period_return",
            "tf2_annual_vol",
            "score_weight_pct",
        ]
        top5 = df_eligible.head(5)[preview_cols].copy()
        top5["rank"] = top5["rank"].astype(int)
        top5.columns = ["Rank", "Symbol", "Score", f"Ret_{tf1}", f"Vol_{tf1}", f"Ret_{tf2}", f"Vol_{tf2}", "Weight%"]
        top5[f"Ret_{tf1}"] = top5[f"Ret_{tf1}"].apply(lambda x: f"{x * 100:.2f}%")
        top5[f"Vol_{tf1}"] = top5[f"Vol_{tf1}"].apply(lambda x: f"{x * 100:.2f}%")
        top5[f"Ret_{tf2}"] = top5[f"Ret_{tf2}"].apply(lambda x: f"{x * 100:.2f}%")
        top5[f"Vol_{tf2}"] = top5[f"Vol_{tf2}"].apply(lambda x: f"{x * 100:.2f}%")
        top5["Score"] = top5["Score"].apply(lambda x: f"{x:.4f}")
        top5["Weight%"] = top5["Weight%"].apply(lambda x: f"{x:.2f}%")
        print(top5.to_string(index=False))

    df_insufficient = df[df["status"] == "INSUFFICIENT_HISTORY"]
    if not df_insufficient.empty:
        print(f"\n INSUFFICIENT HISTORY STOCKS ({len(df_insufficient)} found, e.g. recent IPOs):")
        ex_preview = df_insufficient.head(5)[["symbol", "listing_tier", "listing_age_months", "first_trade_date", "status_reason"]]
        print(ex_preview.to_string(index=False))

    print(border + "\n")


def build_arg_parser() -> argparse.ArgumentParser:
    """Builds the comprehensive CLI parser."""
    parser = argparse.ArgumentParser(
        description="Nifty Momentum Score Calculator (Nifty Midcap150 Momentum 50 style)",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Examples of On-Demand Timeframe Runs:
  1. Standard 12M / 6M Momentum (Default Nifty Momentum methodology):
     uv run python momentum_score.py --universe sample_universes/nifty_50.csv --tf1 12M --tf2 6M

  2. Medium / Short 6M / 3M Momentum:
     uv run python momentum_score.py --universe sample_universes/nifty_midcap150_sample.csv --tf1 6M --tf2 3M

  3. Short / Ultra-Short 3M / 1M Momentum (Ideal for agile rotation & newer listings):
     uv run python momentum_score.py --universe sample_universes/nifty_50.csv --tf1 3M --tf2 1M --annualize-returns

  4. Historical Point-in-Time Evaluation:
     uv run python momentum_score.py --universe sample_universes/nifty_50.csv --as-of 2025-12-31

  5. Skip Recent 5 Days to Avoid Short-Term Reversal:
     uv run python momentum_score.py --universe sample_universes/nifty_50.csv --skip-recent-days 5
        """,
    )

    parser.add_argument(
        "--universe",
        "-u",
        type=str,
        default="sample_universes/nifty_50.csv",
        help="Path to universe file (CSV or TXT of NSE symbols). Default: sample_universes/nifty_50.csv",
    )
    parser.add_argument(
        "--tf1",
        type=str,
        default="12M",
        help="Timeframe 1 lookback (e.g. 12M, 6M, 3M, 1M, 252D). Default: 12M",
    )
    parser.add_argument(
        "--tf2",
        type=str,
        default="6M",
        help="Timeframe 2 lookback (e.g. 6M, 3M, 1M, 126D). Default: 6M",
    )
    parser.add_argument(
        "--tf-weights",
        type=str,
        default="0.5,0.5",
        help="Comma-separated weights for TF1 and TF2. Default: '0.5,0.5'",
    )
    parser.add_argument(
        "--skip-recent-days",
        type=int,
        default=0,
        help="Number of most recent trading days to skip from evaluation end date (e.g. 0 or 5). Default: 0",
    )
    parser.add_argument(
        "--as-of",
        type=str,
        default=None,
        help="Evaluation reference date in YYYY-MM-DD format. Default: latest available market date.",
    )
    parser.add_argument(
        "--score-type",
        choices=["zscore", "raw"],
        default="zscore",
        help="Score normalization: 'zscore' (standard NSE Normalised Momentum Score) or 'raw' (raw ratio average). Default: zscore",
    )
    parser.add_argument(
        "--output-dir",
        "-o",
        type=str,
        default="outputs",
        help="Directory to save exported CSV and Excel files. Default: outputs",
    )
    parser.add_argument(
        "--cache-dir",
        type=str,
        default="data/cache",
        help="Directory for local downloaded price files. Default: data/cache",
    )
    parser.add_argument(
        "--delete-cache",
        action="store_true",
        default=False,
        help="Delete all downloaded stock CSV files after calculation completes.",
    )
    parser.add_argument(
        "--use-cache",
        action="store_true",
        default=False,
        help="Reuse existing cached CSV files if present (offline mode). Default is False (always downloads fresh from Yahoo Finance).",
    )
    parser.add_argument(
        "--history-period",
        type=str,
        default="3y",
        help="yfinance download period (e.g. 2y, 3y, 5y, max). Default: 3y",
    )
    parser.add_argument(
        "--batch-size",
        type=int,
        default=50,
        help="Batch size for parallel yfinance downloading. Default: 50",
    )
    parser.add_argument(
        "--log-level",
        choices=["DEBUG", "INFO", "WARNING", "ERROR"],
        default="INFO",
        help="Logging verbosity level. Default: INFO",
    )

    return parser


def main() -> int:
    """Main CLI entrypoint for non-interactive and scheduler execution."""
    start_time = time.time()
    parser = build_arg_parser()
    args = parser.parse_args()

    setup_logger(args.log_level)
    logger.info("Starting Nifty Momentum Score Engine...")

    # Parse weights
    try:
        w_parts = [float(x.strip()) for x in args.tf_weights.split(",")]
        if len(w_parts) != 2:
            raise ValueError
        tf_weights = (w_parts[0], w_parts[1])
    except Exception:
        logger.error(f"Invalid --tf-weights: '{args.tf_weights}'. Expected two comma-separated floats like '0.5,0.5'.")
        return 1

    # Parse as_of date if given
    as_of_date = None
    if args.as_of:
        try:
            as_of_date = datetime.datetime.strptime(args.as_of, "%Y-%m-%d").date()
        except ValueError:
            logger.error(f"Invalid --as-of date: '{args.as_of}'. Expected format YYYY-MM-DD.")
            return 1

    # 1. Load Universe
    try:
        symbols = load_universe(args.universe)
        logger.info(f"Loaded {len(symbols)} unique stock symbols from '{args.universe}'")
    except Exception as e:
        logger.error(f"Failed to load universe: {e}")
        return 1

    # 2. Fetch / Load Price Data
    cache_mgr = PriceCacheManager(
        cache_dir=args.cache_dir,
        history_period=args.history_period,
        use_cache=args.use_cache,
        delete_cache=args.delete_cache,
    )

    try:
        price_data = cache_mgr.fetch_universe_data(
            symbols=symbols,
            batch_size=args.batch_size,
            as_of=as_of_date,
        )
    except Exception as e:
        logger.error(f"Failed to fetch market data: {e}")
        return 1

    # 3. Compute Momentum Scores
    try:
        df_results = compute_universe_momentum(
            universe_symbols=symbols,
            price_data=price_data,
            tf1=args.tf1,
            tf2=args.tf2,
            tf_weights=tf_weights,
            skip_recent_days=args.skip_recent_days,
            as_of=as_of_date,
            score_type=args.score_type,
        )
    except Exception as e:
        logger.exception(f"Error computing momentum scores: {e}")
        return 1

    # 4. Prepare Metadata
    univ_name = Path(args.universe).stem
    eligible_count = int((df_results["status"] == "ELIGIBLE").sum())
    excluded_count = len(df_results) - eligible_count

    meta = {
        "Universe File": args.universe,
        "Total Symbols": len(symbols),
        "Eligible Symbols": eligible_count,
        "Excluded / Waitlist": excluded_count,
        "Timeframe 1": args.tf1,
        "Timeframe 2": args.tf2,
        "TF Weights": f"{tf_weights[0]:.2f}, {tf_weights[1]:.2f}",
        "Score Type": args.score_type,
        "Skip Recent Days": args.skip_recent_days,
        "As Of Date Requested": args.as_of or "Latest Available",
        "Evaluation Timestamp": datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "Execution Duration Sec": round(time.time() - start_time, 2),
    }

    # 5. Export CSV & Excel
    try:
        csv_file, excel_file = export_results(
            df=df_results,
            universe_name=univ_name,
            tf1=args.tf1,
            tf2=args.tf2,
            output_dir=args.output_dir,
            metadata=meta,
        )
    except Exception as e:
        logger.error(f"Failed to export results: {e}")
        return 1

    # 6. Console Summary
    ref_date_used = df_results["tf1_end_date"].dropna().iloc[0] if not df_results["tf1_end_date"].dropna().empty else datetime.date.today()
    print_run_summary(
        universe_file=args.universe,
        total_tickers=len(symbols),
        eligible_count=eligible_count,
        excluded_count=excluded_count,
        tf1=args.tf1,
        tf2=args.tf2,
        ref_date=ref_date_used,
        csv_file=csv_file,
        excel_file=excel_file,
        df=df_results,
        elapsed_sec=time.time() - start_time,
    )

    # 7. Delete Cache if --delete-cache is set
    cache_mgr.cleanup_cache()

    logger.info("Momentum run completed successfully.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
