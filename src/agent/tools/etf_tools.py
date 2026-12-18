# -*- coding: utf-8 -*-
"""ETF-specific data slots: NAV / IOPV / premium / tracking error / share flow.

Handlers default to akshare (the only source the project already pulls from
for fund metadata). Each handler degrades to ``{"error": "..."}`` if the
underlying endpoint isn't available; the caller plugs the result into the
stock-data bundle for ``kind == "etf"`` codes.
"""

from __future__ import annotations

import logging
import math
from typing import Any, Dict, Optional

logger = logging.getLogger(__name__)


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


def _normalize_symbol(code: str) -> str:
    s = (code or "").strip()
    if s.upper().startswith(("SH", "SZ")):
        s = s[2:]
    return s


# ============================================================
# NAV / IOPV
# ============================================================

def _handle_get_etf_nav(code: str, days: int = 60) -> Dict[str, Any]:
    """Latest NAV / IOPV snapshot, plus a small recent NAV history."""
    try:
        import akshare as ak  # type: ignore
    except Exception as exc:  # noqa: BLE001
        return {"error": f"akshare unavailable: {exc}"}

    symbol = _normalize_symbol(code)

    spot_fn = getattr(ak, "fund_etf_spot_em", None)
    nav = None
    iopv = None
    discount_rate = None
    name = None

    if spot_fn:
        try:
            df = spot_fn()
            if df is not None and not df.empty:
                code_col = next(
                    (c for c in df.columns if c in ("代码", "基金代码", "code")),
                    None,
                )
                if code_col:
                    matched = df[df[code_col].astype(str).str.endswith(symbol)]
                    if not matched.empty:
                        row = matched.iloc[0]
                        for col, target in (
                            ("名称", "name"),
                            ("基金简称", "name"),
                            ("IOPV实时估值", "iopv"),
                            ("IOPV", "iopv"),
                            ("最新单位净值", "nav"),
                            ("单位净值", "nav"),
                            ("折价率", "discount_rate"),
                        ):
                            if col in df.columns and target == "name" and name is None:
                                name = str(row[col])
                            elif col in df.columns and target == "iopv":
                                iopv = _safe_float(row[col], 4)
                            elif col in df.columns and target == "nav":
                                nav = _safe_float(row[col], 4)
                            elif col in df.columns and target == "discount_rate":
                                discount_rate = _safe_float(row[col], 4)
        except Exception as exc:  # noqa: BLE001
            logger.info("etf spot fetch failed: %s", exc)

    # NAV history
    nav_history: Any = None
    hist_fn = getattr(ak, "fund_etf_fund_info_em", None)
    if hist_fn:
        try:
            hist = hist_fn(fund=symbol)
            if hist is not None and not hist.empty:
                tail = hist.tail(min(days, len(hist)))
                date_col = next((c for c in tail.columns if c in ("净值日期", "date")), None)
                nav_col = next((c for c in tail.columns if c in ("单位净值", "nav")), None)
                cum_col = next((c for c in tail.columns if c in ("累计净值", "cum_nav")), None)
                if date_col and nav_col:
                    nav_history = [
                        {
                            "date": str(row[date_col]),
                            "nav": _safe_float(row[nav_col], 4),
                            "cum_nav": _safe_float(row[cum_col], 4) if cum_col else None,
                        }
                        for _, row in tail.iterrows()
                    ]
        except Exception as exc:  # noqa: BLE001
            logger.info("etf nav history fetch failed: %s", exc)

    if nav is None and not nav_history:
        return {"error": f"no NAV/IOPV data for {code}"}

    return {
        "code": code,
        "name": name,
        "nav": nav,
        "iopv": iopv,
        "discount_rate_pct": discount_rate,
        "nav_history": nav_history,
        "history_days": days,
    }


# ============================================================
# Premium / discount (live)
# ============================================================

def _handle_get_etf_premium(code: str) -> Dict[str, Any]:
    """Live premium = (market_price - IOPV) / IOPV, using fund_etf_spot_em."""
    try:
        import akshare as ak  # type: ignore
    except Exception as exc:  # noqa: BLE001
        return {"error": f"akshare unavailable: {exc}"}

    fn = getattr(ak, "fund_etf_spot_em", None)
    if fn is None:
        return {"error": "akshare.fund_etf_spot_em not available"}

    symbol = _normalize_symbol(code)
    try:
        df = fn()
    except Exception as exc:  # noqa: BLE001
        return {"error": f"fund_etf_spot_em failed: {exc}"}
    if df is None or df.empty:
        return {"error": "empty etf spot dataset"}

    code_col = next(
        (c for c in df.columns if c in ("代码", "基金代码", "code")),
        None,
    )
    if not code_col:
        return {"error": "etf spot dataset missing code column"}

    matched = df[df[code_col].astype(str).str.endswith(symbol)]
    if matched.empty:
        return {"info": f"{code} not in etf spot list"}

    row = matched.iloc[0]
    price_col = next((c for c in df.columns if c in ("最新价", "price", "最新")), None)
    iopv_col = next((c for c in df.columns if c in ("IOPV实时估值", "IOPV", "iopv")), None)
    discount_col = next((c for c in df.columns if c in ("折价率", "贴水率")), None)

    price = _safe_float(row[price_col], 4) if price_col else None
    iopv = _safe_float(row[iopv_col], 4) if iopv_col else None

    premium_pct = None
    if price is not None and iopv:
        premium_pct = _safe_float((price - iopv) / iopv * 100, 3)

    return {
        "code": code,
        "price": price,
        "iopv": iopv,
        "premium_pct": premium_pct,                 # >0 = trading at premium
        "discount_rate_pct": (
            _safe_float(row[discount_col], 3) if discount_col else None
        ),
    }


# ============================================================
# Tracking error
# ============================================================

def _handle_get_etf_tracking_error(code: str, benchmark: Optional[str] = None,
                                   days: int = 120) -> Dict[str, Any]:
    """Annualized tracking error vs the benchmark (or its underlying index).

    Tracking error = stdev( etf_daily_return - benchmark_daily_return )
                     * sqrt(252)
    """
    from src.services.history_loader import load_history_df

    code = (code or "").strip()
    if not code:
        return {"error": "code is required"}

    bench_code = benchmark or _guess_benchmark_for_etf(code)
    if not bench_code:
        return {"error": "could not guess benchmark; pass benchmark= explicitly"}

    etf_df, _ = load_history_df(code, days=days)
    bench_df, _ = load_history_df(bench_code, days=days)
    if etf_df is None or etf_df.empty or bench_df is None or bench_df.empty:
        return {"error": "history missing for ETF or benchmark"}

    etf_close = etf_df["close"].astype(float)
    bench_close = bench_df["close"].astype(float)
    if "date" in etf_df.columns:
        etf_close.index = etf_df["date"]
    if "date" in bench_df.columns:
        bench_close.index = bench_df["date"]

    joined = (
        etf_close.pct_change().to_frame("etf")
        .join(bench_close.pct_change().to_frame("bench"), how="inner")
        .dropna()
    )
    if len(joined) < 30:
        return {"error": f"insufficient overlap ({len(joined)} days, need >= 30)"}

    diff = joined["etf"] - joined["bench"]
    te = float(diff.std()) * math.sqrt(252)

    return {
        "code": code,
        "benchmark": bench_code,
        "tracking_error_annualized": _safe_float(te, 4),
        "overlap_days": int(len(joined)),
        "mean_diff_daily": _safe_float(diff.mean(), 6),
    }


_ETF_BENCHMARK_GUESS = {
    "510300": "000300",  # 沪深 300
    "510500": "000905",  # 中证 500
    "510050": "000016",  # 上证 50
    "510310": "000300",
    "159919": "000300",
    "159915": "399006",  # 创业板
    "510880": "000015",  # 红利
    "513100": "QQQ",     # 纳指 ETF (US benchmark)
    "513500": "SPY",
    "518880": None,      # 黄金 ETF — no equity index
    "159949": "399006",
}


def _guess_benchmark_for_etf(code: str) -> Optional[str]:
    s = _normalize_symbol(code)
    return _ETF_BENCHMARK_GUESS.get(s)


# ============================================================
# Share flow (份额变化 / 资金净流入)
# ============================================================

def _handle_get_etf_share_flow(code: str, days: int = 30) -> Dict[str, Any]:
    """ETF share-count change & cumulative net subscription proxy.

    Uses akshare's ``fund_etf_fund_daily_em`` (or its rotated variants) when
    available. Reports net change in shares + estimated yuan flow.
    """
    try:
        import akshare as ak  # type: ignore
    except Exception as exc:  # noqa: BLE001
        return {"error": f"akshare unavailable: {exc}"}

    symbol = _normalize_symbol(code)

    # Try a couple of commonly-rotated names
    candidates = [
        ("fund_etf_fund_daily_em", {}),
        ("fund_etf_hist_em", {"symbol": symbol}),
    ]
    for fn_name, kwargs in candidates:
        fn = getattr(ak, fn_name, None)
        if fn is None:
            continue
        try:
            df = fn(**kwargs)
        except Exception as exc:  # noqa: BLE001
            logger.info("etf share flow %s failed: %s", fn_name, exc)
            continue
        if df is None or getattr(df, "empty", True):
            continue

        code_col = next(
            (c for c in df.columns if c in ("代码", "基金代码", "code")),
            None,
        )
        # If this is a market-wide table, slice to our code
        if code_col and code_col in df.columns:
            df = df[df[code_col].astype(str).str.endswith(symbol)]
            if df.empty:
                continue

        share_col = next(
            (c for c in df.columns if c in ("份额", "基金份额", "总份额", "shares")),
            None,
        )
        if share_col is None:
            continue

        latest_shares = _safe_float(df[share_col].iloc[-1], 0)
        if len(df) >= 2:
            first = _safe_float(df[share_col].iloc[max(0, len(df) - days)], 0)
        else:
            first = None
        share_change = (
            _safe_float(latest_shares - first, 0)
            if (latest_shares is not None and first is not None)
            else None
        )

        return {
            "code": code,
            "source": f"akshare:{fn_name}",
            "latest_shares": latest_shares,
            "share_change_window": share_change,
            "window_days": days,
        }

    return {"error": "no etf share-flow endpoint matched in this akshare build"}


# ============================================================
# ETF Cash Dividend History (场内 ETF 分红记录)
# ============================================================

def _handle_get_etf_dividend(code: str, max_events: int = 8) -> Dict[str, Any]:
    """Fetch historical & announced per-unit cash dividends for a China ETF."""
    from data_provider.fundamental_adapter import AkshareFundamentalAdapter

    symbol = _normalize_symbol(code)
    if not symbol:
        return {"error": "code is required"}
    try:
        return AkshareFundamentalAdapter().get_etf_dividend(symbol, max_events=max_events)
    except Exception as exc:  # noqa: BLE001
        return {"error": f"{type(exc).__name__}: {exc}"}
