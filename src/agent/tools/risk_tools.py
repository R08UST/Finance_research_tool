# -*- coding: utf-8 -*-
"""Risk / liquidity / correlation tools.

Computed entirely from existing OHLCV via ``history_loader.load_history_df``
— no new data sources, no new dependencies.

Handlers
--------
- ``_handle_get_correlation``: rolling correlation vs benchmarks, beta,
  downside beta, annualized volatility, max drawdown.
- ``_handle_get_liquidity``: avg turnover (20/60d), turnover-rate proxy,
  Amihud illiquidity, extreme volume days, naive impact-cost estimate.
"""

from __future__ import annotations

import logging
import math
from typing import Any, Dict, List, Optional

logger = logging.getLogger(__name__)

# A-share market benchmark codes (passed through to the same fetcher chain
# stocks use; akshare / efinance know these as index tickers).
_DEFAULT_BENCHMARKS_CN = ["000300", "000905", "000001"]   # CSI300, CSI500, SSE
_DEFAULT_BENCHMARKS_US = ["SPY", "QQQ"]
_TRADING_DAYS_PER_YEAR = 252


def _is_us_ticker(code: str) -> bool:
    s = (code or "").strip()
    return bool(s) and s.isascii() and not s.isdigit() and not s.upper().startswith("HK")


def _default_benchmarks(code: str) -> List[str]:
    return _DEFAULT_BENCHMARKS_US if _is_us_ticker(code) else _DEFAULT_BENCHMARKS_CN


def _load_close(code: str, days: int):
    """Return a Pandas Series of close prices indexed by date, or None."""
    from src.services.history_loader import load_history_df

    df, _ = load_history_df(code, days=days)
    if df is None or df.empty:
        return None
    if "close" not in df.columns:
        return None
    s = df["close"].astype(float)
    if "date" in df.columns:
        s.index = df["date"]
    return s.dropna()


def _pct_returns(series) -> Any:
    return series.pct_change().dropna()


def _safe_float(x: Any, ndigits: int = 4) -> Optional[float]:
    try:
        if x is None:
            return None
        v = float(x)
        if math.isnan(v) or math.isinf(v):
            return None
        return round(v, ndigits)
    except (TypeError, ValueError):
        return None


# ============================================================
# correlation
# ============================================================

def _handle_get_correlation(
    code: str,
    days: int = 120,
    benchmarks: Optional[List[str]] = None,
    rolling_windows: Optional[List[int]] = None,
) -> Dict[str, Any]:
    code = (code or "").strip()
    if not code:
        return {"error": "code is required"}

    bench_codes = list(benchmarks) if benchmarks else _default_benchmarks(code)
    windows = list(rolling_windows) if rolling_windows else [20, 60]

    target = _load_close(code, days=days)
    if target is None or len(target) < 30:
        return {"error": f"insufficient history for {code} (need >= 30 days)"}

    target_ret = _pct_returns(target)

    # --- per-name self stats ---
    vol_annual = _safe_float(target_ret.std() * math.sqrt(_TRADING_DAYS_PER_YEAR), 4)
    cum = (1 + target_ret).cumprod()
    running_peak = cum.cummax()
    drawdown = (cum / running_peak) - 1
    max_dd = _safe_float(drawdown.min(), 4)

    # --- per-benchmark stats ---
    benchmark_results: Dict[str, Any] = {}
    for bench in bench_codes:
        bench_close = _load_close(bench, days=days)
        if bench_close is None or len(bench_close) < 30:
            benchmark_results[bench] = {"error": "insufficient benchmark history"}
            continue

        # Align on index intersection
        joined = target_ret.to_frame("t").join(_pct_returns(bench_close).to_frame("b"), how="inner")
        if len(joined) < 20:
            benchmark_results[bench] = {"error": "insufficient overlap"}
            continue

        t, b = joined["t"], joined["b"]
        var_b = b.var()
        beta_full = (t.cov(b) / var_b) if var_b else None

        # Downside beta: only on benchmark-down days
        down_mask = b < 0
        if down_mask.sum() >= 10:
            t_d, b_d = t[down_mask], b[down_mask]
            var_b_down = b_d.var()
            downside_beta = (t_d.cov(b_d) / var_b_down) if var_b_down else None
        else:
            downside_beta = None

        full_corr = t.corr(b)

        rolling_corr_summary: Dict[str, Any] = {}
        for w in windows:
            if len(joined) < w + 5:
                rolling_corr_summary[f"r{w}"] = None
                continue
            rc = t.rolling(w).corr(b).dropna()
            if rc.empty:
                rolling_corr_summary[f"r{w}"] = None
            else:
                rolling_corr_summary[f"r{w}"] = {
                    "latest": _safe_float(rc.iloc[-1], 4),
                    "min":    _safe_float(rc.min(),    4),
                    "max":    _safe_float(rc.max(),    4),
                    "mean":   _safe_float(rc.mean(),   4),
                }

        benchmark_results[bench] = {
            "full_corr":     _safe_float(full_corr,     4),
            "beta":          _safe_float(beta_full,     3),
            "downside_beta": _safe_float(downside_beta, 3),
            "rolling_corr":  rolling_corr_summary,
            "overlap_days":  int(len(joined)),
        }

    return {
        "code": code,
        "window_days": int(days),
        "self": {
            "annualized_vol":  vol_annual,
            "max_drawdown":    max_dd,
            "sample_returns":  int(len(target_ret)),
        },
        "benchmarks":   benchmark_results,
        "benchmark_ids": bench_codes,
    }


# ============================================================
# liquidity
# ============================================================

def _handle_get_liquidity(code: str, days: int = 120) -> Dict[str, Any]:
    """Liquidity proxies built from price * volume.

    Output fields
    -------------
    avg_amount_20d / 60d : average daily turnover (price * volume)
    turnover_rate_proxy_20d : rough share-turnover proxy (volume / mean(volume_20d))
    amihud_illiquidity : mean(|return| / amount) * 1e6 — higher = less liquid
    extreme_volume_days_30d : days with vol > 2× rolling-20d avg, last 30d
    impact_cost_bp_estimate : naive |return| / volume_ratio × 10_000 (basis points)
    """
    from src.services.history_loader import load_history_df

    code = (code or "").strip()
    if not code:
        return {"error": "code is required"}

    df, source = load_history_df(code, days=days)
    if df is None or df.empty:
        return {"error": f"no history for {code}"}
    if "close" not in df.columns or "volume" not in df.columns:
        return {"error": "history dataframe missing close/volume columns"}

    close = df["close"].astype(float)
    volume = df["volume"].astype(float)

    # Turnover series (yuan) — close * volume; volume is in shares from the
    # fetcher chain (akshare/efinance return shares for A-share OHLCV).
    amount = (close * volume).rename("amount")

    avg_amount_20 = _safe_float(amount.tail(20).mean(), 0)
    avg_amount_60 = _safe_float(amount.tail(min(60, len(amount))).mean(), 0)

    # Turnover-rate proxy (volume vs its 20d mean).
    vol_ma20 = volume.rolling(20).mean()
    turnover_proxy_latest = None
    if len(volume) >= 20 and vol_ma20.iloc[-1]:
        turnover_proxy_latest = _safe_float(volume.iloc[-1] / vol_ma20.iloc[-1], 3)

    # Amihud illiquidity: mean(|r| / amount) * 1e6
    rets = close.pct_change().abs()
    valid = (amount > 0)
    if valid.sum() > 5:
        amihud = (rets[valid] / amount[valid]).mean() * 1e6
        amihud_val = _safe_float(amihud, 6)
    else:
        amihud_val = None

    # Extreme volume days in last 30 trading days
    last30 = volume.tail(30)
    rolling_avg = volume.rolling(20).mean().tail(30)
    extreme_count = int((last30 > rolling_avg * 2).sum())
    shrunk_count = int((last30 < rolling_avg * 0.5).sum())

    # Naive impact-cost estimate (basis points): |today's return| / today's
    # volume-ratio × 10_000. Big number = small move costs lots of volume.
    last_ret = close.pct_change().iloc[-1] if len(close) >= 2 else None
    impact_bp = None
    if last_ret is not None and turnover_proxy_latest and not math.isnan(last_ret):
        denom = turnover_proxy_latest if turnover_proxy_latest > 0 else None
        if denom:
            impact_bp = _safe_float(abs(last_ret) / denom * 10_000, 2)

    return {
        "code": code,
        "source": source,
        "window_days": int(days),
        "avg_amount_20d": avg_amount_20,
        "avg_amount_60d": avg_amount_60,
        "turnover_rate_proxy_20d": turnover_proxy_latest,
        "amihud_illiquidity": amihud_val,
        "extreme_volume_days_30d": extreme_count,
        "shrunk_volume_days_30d": shrunk_count,
        "impact_cost_bp_estimate": impact_bp,
        "notes": (
            "Amihud is in 1e-6 units; turnover_rate_proxy is "
            "today's volume / 20d mean (>1 = active). Impact-cost is a rough "
            "single-day proxy and should not drive sizing alone."
        ),
    }
