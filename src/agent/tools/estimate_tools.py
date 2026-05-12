# -*- coding: utf-8 -*-
"""Analyst consensus & revisions reader.

Pulls forward EPS / revenue consensus and analyst rating breakdowns from:

- A-share: akshare ``stock_profit_forecast_em`` / ``stock_research_report_em`` /
  ``stock_zh_a_jcfx_em`` with capability probing.
- US / HK: ``yfinance`` ``Ticker.recommendations`` / ``Ticker.eps_trend`` /
  ``Ticker.eps_revisions``.

Returned shape::

    {
      "code": "600519",
      "market": "cn" | "us" | "hk",
      "as_of": "2026-05-12T...",
      "consensus": {
        "eps_current_fy": 75.2 | None,
        "eps_next_fy": 86.4 | None,
        "revenue_current_fy": 1.6e11 | None,
        "revenue_next_fy": 1.78e11 | None,
        "analyst_count": 32 | None,
        "source": "akshare:stock_profit_forecast_em"
      },
      "revisions": {
        "eps_30d_pct": +1.2 | None,
        "eps_90d_pct": +4.5 | None,
        "upgrades_30d": 5 | None,
        "downgrades_30d": 1 | None,
        "trend": "up" | "down" | "flat" | None
      },
      "rating_breakdown": {
        "strong_buy": 12, "buy": 15, "hold": 5, "sell": 0, "strong_sell": 0
      } | {"info": "..."}
    }

Handler never raises; partial failures surface as ``{"error": "..."}`` or
``{"info": "..."}`` inside the respective slot.
"""

from __future__ import annotations

import logging
from datetime import datetime
from typing import Any, Dict, List, Optional, Tuple

logger = logging.getLogger(__name__)


def _safe_call(fn, *args, **kwargs) -> Any:
    try:
        return fn(*args, **kwargs)
    except Exception as exc:  # noqa: BLE001
        return {"error": f"{type(exc).__name__}: {exc}"}


def _classify_market(code: str) -> str:
    """Return ``"cn" | "us" | "hk"`` from a code string."""
    c = (code or "").strip().upper()
    if not c:
        return "cn"
    if c.startswith("HK") or c.endswith(".HK"):
        return "hk"
    if c.isdigit() and len(c) == 6:
        return "cn"
    try:
        from data_provider.us_index_mapping import is_us_stock_code

        if is_us_stock_code(c):
            return "us"
    except Exception:
        pass
    # Default: looks alphabetic → assume US ticker
    if c.isalpha() and 1 <= len(c) <= 5:
        return "us"
    return "cn"


def _safe_float(value: Any) -> Optional[float]:
    if value is None:
        return None
    try:
        if isinstance(value, (int, float)):
            return float(value)
        s = str(value).strip().replace(",", "").replace("%", "")
        return float(s) if s else None
    except (TypeError, ValueError):
        return None


def _pick_keyword(row, keywords: List[str]) -> Any:
    """Return first non-empty value from a row whose column matches a keyword."""
    if row is None:
        return None
    try:
        for col in row.index:
            col_s = str(col)
            if any(k in col_s for k in keywords):
                val = row[col]
                if val is None:
                    continue
                if isinstance(val, float) and val != val:  # NaN
                    continue
                return val
    except Exception:
        return None
    return None


# ============================================================================
# A-share path
# ============================================================================


def _fetch_a_share_consensus(symbol: str) -> Dict[str, Any]:
    """Pull A-share consensus EPS/revenue from akshare profit-forecast endpoints."""
    try:
        import akshare as ak
    except Exception as exc:  # noqa: BLE001
        return {"error": f"akshare not installed: {exc}"}

    candidates = [
        ("stock_profit_forecast_em", {"symbol": symbol}),
        ("stock_profit_forecast_em", {}),
        ("stock_profit_forecast", {"symbol": symbol}),
        ("stock_profit_forecast", {}),
    ]

    for func_name, kwargs in candidates:
        fn = getattr(ak, func_name, None)
        if fn is None:
            continue
        try:
            df = fn(**kwargs)
        except Exception as exc:  # noqa: BLE001
            logger.debug("ak.%s failed: %s", func_name, exc)
            continue
        if df is None or getattr(df, "empty", True):
            continue
        # Try to find row matching our symbol
        target = symbol[-6:] if len(symbol) >= 6 else symbol
        code_cols = [c for c in df.columns if any(k in str(c) for k in ("代码", "股票代码", "证券代码"))]
        row = None
        for col in code_cols:
            try:
                matched = df[df[col].astype(str).str.endswith(target)]
                if not matched.empty:
                    row = matched.iloc[0]
                    break
            except Exception:
                continue
        if row is None and code_cols:
            return {"info": f"symbol {symbol} not in {func_name} result"}
        if row is None:
            row = df.iloc[0]

        return {
            "eps_current_fy": _safe_float(_pick_keyword(row, ["每股收益", "EPS", "今年EPS", "本年"])),
            "eps_next_fy": _safe_float(_pick_keyword(row, ["明年EPS", "下年", "次年"])),
            "revenue_current_fy": _safe_float(_pick_keyword(row, ["营业收入", "营收", "今年营收"])),
            "revenue_next_fy": _safe_float(_pick_keyword(row, ["明年营收", "下年营收"])),
            "analyst_count": _safe_float(_pick_keyword(row, ["机构数", "分析师数", "覆盖"])),
            "source": f"akshare:{func_name}",
        }

    return {"error": "no profit-forecast endpoint succeeded"}


def _fetch_a_share_research_reports(symbol: str) -> Dict[str, Any]:
    """Count recent upgrades/downgrades from research reports."""
    try:
        import akshare as ak
    except Exception as exc:  # noqa: BLE001
        return {"error": f"akshare not installed: {exc}"}

    fn = getattr(ak, "stock_research_report_em", None)
    if fn is None:
        return {"error": "stock_research_report_em not in this akshare build"}

    try:
        df = fn(symbol=symbol[-6:] if len(symbol) >= 6 else symbol)
    except Exception as exc:  # noqa: BLE001
        return {"error": f"stock_research_report_em failed: {exc}"}

    if df is None or getattr(df, "empty", True):
        return {"info": "no recent research reports"}

    rating_col = next((c for c in df.columns if "评级" in str(c)), None)
    date_col = next((c for c in df.columns if "日期" in str(c) or "时间" in str(c)), None)
    if rating_col is None:
        return {"info": "rating column not found in research reports"}

    now = datetime.now()
    upgrades_30d = 0
    downgrades_30d = 0
    ratings: List[str] = []
    for _, row in df.iterrows():
        rating = str(row.get(rating_col, "")).strip()
        ratings.append(rating)
        if date_col is not None:
            try:
                import pandas as pd  # type: ignore

                d = pd.to_datetime(row.get(date_col))
                if (now - d.to_pydatetime()).days <= 30:
                    if any(k in rating for k in ("增持", "买入", "推荐", "上调")):
                        upgrades_30d += 1
                    elif any(k in rating for k in ("减持", "卖出", "下调", "回避")):
                        downgrades_30d += 1
            except Exception:
                continue

    if upgrades_30d == 0 and downgrades_30d == 0 and not ratings:
        return {"info": "no parseable ratings"}

    # Simple bucket from latest ratings
    bucket = {"strong_buy": 0, "buy": 0, "hold": 0, "sell": 0, "strong_sell": 0}
    for r in ratings[:50]:
        if "强烈推荐" in r or "强买" in r:
            bucket["strong_buy"] += 1
        elif "买入" in r or "推荐" in r or "增持" in r:
            bucket["buy"] += 1
        elif "中性" in r or "持有" in r or "观望" in r:
            bucket["hold"] += 1
        elif "减持" in r or "回避" in r:
            bucket["sell"] += 1
        elif "卖出" in r or "强烈卖出" in r:
            bucket["strong_sell"] += 1

    trend: Optional[str]
    if upgrades_30d > downgrades_30d + 1:
        trend = "up"
    elif downgrades_30d > upgrades_30d + 1:
        trend = "down"
    elif upgrades_30d + downgrades_30d > 0:
        trend = "flat"
    else:
        trend = None

    return {
        "upgrades_30d": upgrades_30d,
        "downgrades_30d": downgrades_30d,
        "trend": trend,
        "rating_breakdown": bucket,
        "source": "akshare:stock_research_report_em",
    }


# ============================================================================
# US / HK path (yfinance)
# ============================================================================


def _fetch_yfinance_estimates(ticker: str) -> Tuple[Dict[str, Any], Dict[str, Any]]:
    """Return (consensus_slot, revisions_slot) for a yfinance-backed code."""
    try:
        import yfinance as yf  # type: ignore
    except Exception as exc:  # noqa: BLE001
        err = {"error": f"yfinance not installed: {exc}"}
        return err, err

    # Translate HK00700 -> 0700.HK for yfinance
    yf_ticker = ticker
    if ticker.upper().startswith("HK") and len(ticker) >= 4:
        digits = ticker[2:].lstrip("0") or "0"
        yf_ticker = f"{digits}.HK"

    try:
        t = yf.Ticker(yf_ticker)
    except Exception as exc:  # noqa: BLE001
        err = {"error": f"yfinance Ticker init failed: {exc}"}
        return err, err

    consensus: Dict[str, Any] = {}
    info: Dict[str, Any] = {}
    try:
        info = t.info or {}
    except Exception as exc:  # noqa: BLE001
        info = {}
        logger.debug("yfinance info failed for %s: %s", yf_ticker, exc)

    if info:
        consensus = {
            "eps_current_fy": _safe_float(info.get("forwardEps")),
            "eps_next_fy": None,  # yfinance.info only exposes forwardEps; per-year split would need eps_trend
            "revenue_current_fy": _safe_float(info.get("revenueEstimate")) or _safe_float(info.get("totalRevenue")),
            "revenue_next_fy": None,
            "analyst_count": _safe_float(info.get("numberOfAnalystOpinions")),
            "source": "yfinance:info",
        }

    # Try eps_trend (forward-looking growth)
    try:
        eps_trend = getattr(t, "eps_trend", None)
        if eps_trend is not None and not getattr(eps_trend, "empty", True):
            # eps_trend rows: 0q, +1q, 0y, +1y. Columns: current/7days/30days/60days/90days
            row_0y = eps_trend.loc["0y"] if "0y" in eps_trend.index else None
            row_1y = eps_trend.loc["+1y"] if "+1y" in eps_trend.index else None
            if row_0y is not None and consensus.get("eps_current_fy") is None:
                consensus["eps_current_fy"] = _safe_float(row_0y.get("current"))
            if row_1y is not None:
                consensus["eps_next_fy"] = _safe_float(row_1y.get("current"))
    except Exception as exc:  # noqa: BLE001
        logger.debug("yfinance eps_trend failed: %s", exc)

    # Revisions
    revisions: Dict[str, Any] = {}
    try:
        rev = getattr(t, "eps_revisions", None)
        if rev is not None and not getattr(rev, "empty", True):
            row_0y = rev.loc["0y"] if "0y" in rev.index else None
            if row_0y is not None:
                revisions["upgrades_30d"] = _safe_float(row_0y.get("upLast30days"))
                revisions["downgrades_30d"] = _safe_float(row_0y.get("downLast30days"))
                ups = revisions.get("upgrades_30d") or 0
                downs = revisions.get("downgrades_30d") or 0
                if ups > downs + 0.5:
                    revisions["trend"] = "up"
                elif downs > ups + 0.5:
                    revisions["trend"] = "down"
                elif ups + downs > 0:
                    revisions["trend"] = "flat"
                else:
                    revisions["trend"] = None
            revisions["source"] = "yfinance:eps_revisions"
    except Exception as exc:  # noqa: BLE001
        logger.debug("yfinance eps_revisions failed: %s", exc)

    # Also pull recommendation summary for rating breakdown
    try:
        rec_summary = getattr(t, "recommendations_summary", None)
        if rec_summary is not None and not getattr(rec_summary, "empty", True):
            latest = rec_summary.iloc[0]
            revisions.setdefault("rating_breakdown", {
                "strong_buy": int(_safe_float(latest.get("strongBuy")) or 0),
                "buy": int(_safe_float(latest.get("buy")) or 0),
                "hold": int(_safe_float(latest.get("hold")) or 0),
                "sell": int(_safe_float(latest.get("sell")) or 0),
                "strong_sell": int(_safe_float(latest.get("strongSell")) or 0),
            })
    except Exception as exc:  # noqa: BLE001
        logger.debug("yfinance recommendations_summary failed: %s", exc)

    if not consensus:
        consensus = {"error": "yfinance returned no estimate data"}
    if not revisions:
        revisions = {"info": "no revision data available"}

    return consensus, revisions


# ============================================================================
# Public handler
# ============================================================================


def _handle_get_estimates(code: str) -> Dict[str, Any]:
    """Return consensus + revisions + rating breakdown for a stock code."""
    code = (code or "").strip()
    if not code:
        return {"error": "code is required"}

    market = _classify_market(code)
    out: Dict[str, Any] = {
        "code": code,
        "market": market,
        "as_of": datetime.now().strftime("%Y-%m-%dT%H:%M:%S"),
    }

    if market == "cn":
        consensus = _fetch_a_share_consensus(code)
        research = _fetch_a_share_research_reports(code)

        out["consensus"] = consensus
        # Split research into revisions + rating_breakdown shape
        if isinstance(research, dict) and ("upgrades_30d" in research or "downgrades_30d" in research):
            out["revisions"] = {
                k: v for k, v in research.items()
                if k in ("upgrades_30d", "downgrades_30d", "trend", "source")
            }
            out["rating_breakdown"] = research.get("rating_breakdown", {"info": "no rating data"})
        else:
            out["revisions"] = research if isinstance(research, dict) else {"error": "unknown"}
            out["rating_breakdown"] = {"info": "no rating data"}
    else:
        consensus, revisions = _fetch_yfinance_estimates(code)
        out["consensus"] = consensus
        if isinstance(revisions, dict) and "rating_breakdown" in revisions:
            out["rating_breakdown"] = revisions.pop("rating_breakdown")
        else:
            out["rating_breakdown"] = {"info": "no rating data"}
        out["revisions"] = revisions

    return out
