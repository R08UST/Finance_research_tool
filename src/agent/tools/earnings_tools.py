# -*- coding: utf-8 -*-
"""Earnings preview / recap reader.

Auto-detects mode based on distance to nearest earnings date:

- ``preview``: next earnings date within 14 days → return consensus + seasonality
- ``recap``: last earnings date within 14 days → return actuals + vs consensus
- otherwise: returns ``info`` slot saying no imminent earnings event

A-share path uses akshare endpoints (``stock_yjyg_em`` for preview, ``stock_yjbb_em``
/ ``stock_yjkb_em`` for actuals); US/HK fall back to ``yfinance.Ticker.earnings_dates``
and ``Ticker.earnings``.

Handler returns a dict shaped::

    {
      "code": "600519",
      "market": "cn",
      "mode": "preview" | "recap" | "between",
      "next_earnings_date": "2026-04-29" | None,
      "last_earnings_date": "2026-01-30" | None,
      "days_until": 5 | None,
      "days_since": None | 10,
      "consensus": {...} | {"info": "see analyze-estimates"},
      "preview": {...} | None,
      "recap": {...} | None,
      "rubric": "preview 重点：预期 vs 实际 + 季节性 + 修正方向"
    }

Handler never raises.
"""

from __future__ import annotations

import logging
from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional

logger = logging.getLogger(__name__)


def _classify_market(code: str) -> str:
    c = (code or "").strip().upper()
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


def _parse_date(value: Any) -> Optional[datetime]:
    if value is None:
        return None
    try:
        import pandas as pd  # type: ignore

        d = pd.to_datetime(value)
        if pd.isna(d):
            return None
        return d.to_pydatetime()
    except Exception:
        return None


# ============================================================================
# A-share path
# ============================================================================


def _fetch_a_share_earnings_calendar(symbol: str) -> Dict[str, Any]:
    """Try akshare endpoints to get next + last earnings disclosure date."""
    try:
        import akshare as ak
    except Exception as exc:  # noqa: BLE001
        return {"error": f"akshare not installed: {exc}"}

    target = symbol[-6:] if len(symbol) >= 6 else symbol
    candidates = [
        ("stock_yysj_em", {"symbol": target}),
        ("stock_yysj_em", {}),
        ("stock_yjbb_em", {"date": ""}),
    ]
    next_date: Optional[str] = None
    last_date: Optional[str] = None
    source: Optional[str] = None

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

        code_cols = [c for c in df.columns if any(k in str(c) for k in ("代码", "股票代码", "证券代码"))]
        date_cols = [c for c in df.columns if any(k in str(c) for k in ("披露", "公告", "日期", "预约"))]
        row = None
        for col in code_cols:
            try:
                matched = df[df[col].astype(str).str.endswith(target)]
                if not matched.empty:
                    row = matched.iloc[0]
                    break
            except Exception:
                continue

        if row is None:
            continue

        # Pick a date — try future first (predicted), then past (actual)
        now = datetime.now()
        for col in date_cols:
            val = row.get(col)
            d = _parse_date(val)
            if d is None:
                continue
            if d >= now and next_date is None:
                next_date = d.strftime("%Y-%m-%d")
            elif d < now and last_date is None:
                last_date = d.strftime("%Y-%m-%d")

        source = f"akshare:{func_name}"
        if next_date or last_date:
            break

    if not next_date and not last_date:
        return {"info": "no earnings calendar match"}

    return {
        "next_earnings_date": next_date,
        "last_earnings_date": last_date,
        "source": source,
    }


def _fetch_a_share_preview_data(symbol: str) -> Dict[str, Any]:
    """Pull stock_yjyg_em (业绩预告) — the 'company-published' forecast pre-earnings."""
    try:
        import akshare as ak
    except Exception as exc:  # noqa: BLE001
        return {"error": f"akshare not installed: {exc}"}

    fn = getattr(ak, "stock_yjyg_em", None)
    if fn is None:
        return {"error": "stock_yjyg_em not in this akshare build"}

    target = symbol[-6:] if len(symbol) >= 6 else symbol
    try:
        df = fn(date="")
    except Exception as exc:  # noqa: BLE001
        return {"error": f"stock_yjyg_em failed: {exc}"}

    if df is None or getattr(df, "empty", True):
        return {"info": "no yjyg dataset"}

    code_cols = [c for c in df.columns if any(k in str(c) for k in ("代码", "股票代码"))]
    row = None
    for col in code_cols:
        try:
            matched = df[df[col].astype(str).str.endswith(target)]
            if not matched.empty:
                row = matched.iloc[0]
                break
        except Exception:
            continue
    if row is None:
        return {"info": f"symbol {symbol} not in yjyg"}

    text_cols = [c for c in df.columns if any(k in str(c) for k in ("预告", "变动", "类型", "摘要"))]
    summary = None
    for col in text_cols:
        v = row.get(col)
        if v is not None and str(v).strip() not in ("", "nan", "None"):
            summary = str(v).strip()[:200]
            break

    return {
        "company_guidance_summary": summary,
        "report_period": str(row.get("报告期", "") or row.get("报告日期", "") or "").strip() or None,
        "source": "akshare:stock_yjyg_em",
    }


def _fetch_a_share_recap_data(symbol: str) -> Dict[str, Any]:
    """Pull stock_yjbb_em (业绩报表) — actual quarterly numbers."""
    try:
        import akshare as ak
    except Exception as exc:  # noqa: BLE001
        return {"error": f"akshare not installed: {exc}"}

    fn = getattr(ak, "stock_yjbb_em", None)
    if fn is None:
        return {"error": "stock_yjbb_em not in this akshare build"}

    target = symbol[-6:] if len(symbol) >= 6 else symbol
    try:
        df = fn(date="")
    except Exception as exc:  # noqa: BLE001
        return {"error": f"stock_yjbb_em failed: {exc}"}

    if df is None or getattr(df, "empty", True):
        return {"info": "no yjbb dataset"}

    code_cols = [c for c in df.columns if any(k in str(c) for k in ("代码", "股票代码"))]
    row = None
    for col in code_cols:
        try:
            matched = df[df[col].astype(str).str.endswith(target)]
            if not matched.empty:
                row = matched.iloc[0]
                break
        except Exception:
            continue
    if row is None:
        return {"info": f"symbol {symbol} not in yjbb"}

    def _pk(keywords: List[str]) -> Any:
        for col in df.columns:
            if any(k in str(col) for k in keywords):
                return row.get(col)
        return None

    return {
        "report_period": str(_pk(["报告期", "报告日期"]) or "").strip() or None,
        "revenue": _safe_float(_pk(["营业收入"])),
        "revenue_yoy_pct": _safe_float(_pk(["营业收入同比", "营收同比"])),
        "net_profit": _safe_float(_pk(["净利润"])),
        "net_profit_yoy_pct": _safe_float(_pk(["净利润同比", "净利同比"])),
        "eps": _safe_float(_pk(["每股收益", "基本每股"])),
        "roe": _safe_float(_pk(["净资产收益率", "ROE"])),
        "source": "akshare:stock_yjbb_em",
    }


# ============================================================================
# US/HK path (yfinance)
# ============================================================================


def _fetch_yfinance_earnings(ticker: str) -> Dict[str, Any]:
    try:
        import yfinance as yf  # type: ignore
    except Exception as exc:  # noqa: BLE001
        return {"error": f"yfinance not installed: {exc}"}

    yf_ticker = ticker
    if ticker.upper().startswith("HK") and len(ticker) >= 4:
        digits = ticker[2:].lstrip("0") or "0"
        yf_ticker = f"{digits}.HK"

    try:
        t = yf.Ticker(yf_ticker)
    except Exception as exc:  # noqa: BLE001
        return {"error": f"yfinance Ticker init failed: {exc}"}

    out: Dict[str, Any] = {}
    now = datetime.now()

    # Earnings dates
    try:
        ed = getattr(t, "earnings_dates", None)
        if ed is not None and not getattr(ed, "empty", True):
            # earnings_dates is indexed by datetime; pick nearest future and most recent past
            dates = sorted(ed.index.tolist())
            future = [d for d in dates if d.to_pydatetime().replace(tzinfo=None) >= now]
            past = [d for d in dates if d.to_pydatetime().replace(tzinfo=None) < now]
            if future:
                out["next_earnings_date"] = future[0].strftime("%Y-%m-%d")
            if past:
                out["last_earnings_date"] = past[-1].strftime("%Y-%m-%d")
                # Pick reported EPS / surprise from the last earnings row
                try:
                    row = ed.loc[past[-1]]
                    out["last_reported_eps"] = _safe_float(row.get("Reported EPS") or row.get("Reported"))
                    out["last_eps_estimate"] = _safe_float(row.get("EPS Estimate") or row.get("Estimate"))
                    out["last_surprise_pct"] = _safe_float(row.get("Surprise(%)") or row.get("Surprise%"))
                except Exception:
                    pass
            out["source"] = "yfinance:earnings_dates"
    except Exception as exc:  # noqa: BLE001
        logger.debug("yfinance earnings_dates failed: %s", exc)

    if not out:
        return {"info": "no earnings data available from yfinance"}
    return out


# ============================================================================
# Mode selection
# ============================================================================


def _decide_mode(next_d: Optional[str], last_d: Optional[str], threshold_days: int = 14) -> Dict[str, Any]:
    """Decide preview / recap / between based on calendar dates."""
    now = datetime.now()
    days_until: Optional[int] = None
    days_since: Optional[int] = None

    if next_d:
        try:
            days_until = (datetime.strptime(next_d, "%Y-%m-%d") - now).days
        except Exception:
            pass
    if last_d:
        try:
            days_since = (now - datetime.strptime(last_d, "%Y-%m-%d")).days
        except Exception:
            pass

    if days_until is not None and 0 <= days_until <= threshold_days:
        mode = "preview"
    elif days_since is not None and 0 <= days_since <= threshold_days:
        mode = "recap"
    else:
        mode = "between"

    return {
        "mode": mode,
        "days_until": days_until,
        "days_since": days_since,
    }


# ============================================================================
# Public handler
# ============================================================================


def _handle_get_earnings(code: str, mode: str = "auto") -> Dict[str, Any]:
    """Earnings preview/recap bundle."""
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
        cal = _fetch_a_share_earnings_calendar(code)
        next_d = cal.get("next_earnings_date") if isinstance(cal, dict) else None
        last_d = cal.get("last_earnings_date") if isinstance(cal, dict) else None
    else:
        yf_data = _fetch_yfinance_earnings(code)
        if isinstance(yf_data, dict) and ("error" in yf_data or "info" in yf_data) and "next_earnings_date" not in yf_data:
            next_d = None
            last_d = None
            cal = yf_data
        else:
            next_d = yf_data.get("next_earnings_date") if isinstance(yf_data, dict) else None
            last_d = yf_data.get("last_earnings_date") if isinstance(yf_data, dict) else None
            cal = yf_data

    out["next_earnings_date"] = next_d
    out["last_earnings_date"] = last_d

    decision = _decide_mode(next_d, last_d)
    chosen_mode = decision["mode"] if mode == "auto" else mode
    out["mode"] = chosen_mode
    out["days_until"] = decision["days_until"]
    out["days_since"] = decision["days_since"]
    out["calendar_source"] = cal.get("source") if isinstance(cal, dict) else None

    # Consensus pointer — explicit hand-off to analyze-estimates
    out["consensus"] = {"info": "see analyze-estimates for consensus EPS / revenue"}

    if chosen_mode == "preview":
        if market == "cn":
            out["preview"] = _fetch_a_share_preview_data(code)
        else:
            out["preview"] = {"info": "yfinance preview: see consensus from analyze-estimates"}
        out["recap"] = None
        out["rubric"] = (
            "preview 重点：① 一致预期（call analyze-estimates 拿 consensus EPS/revenue）"
            "② 公司业绩预告（preview slot 的 company_guidance_summary，A 股才有）"
            "③ 季节性 / YoY 同期增速 ④ 修正方向（analyze-estimates 的 revisions.trend）"
        )
    elif chosen_mode == "recap":
        if market == "cn":
            out["recap"] = _fetch_a_share_recap_data(code)
        else:
            out["recap"] = {
                "last_reported_eps": cal.get("last_reported_eps") if isinstance(cal, dict) else None,
                "last_eps_estimate": cal.get("last_eps_estimate") if isinstance(cal, dict) else None,
                "last_surprise_pct": cal.get("last_surprise_pct") if isinstance(cal, dict) else None,
                "source": "yfinance:earnings_dates",
            }
        out["preview"] = None
        out["rubric"] = (
            "recap 重点：① 实际 EPS / 营收 vs 一致预期 ② YoY / QoQ ③ surprise % "
            "④ 财报后 3 / 7 / 14 天股价反应（拿 analyze-stock 历史看）"
        )
    else:
        out["preview"] = None
        out["recap"] = None
        out["rubric"] = "between mode: 距上次 / 下次财报都 > 14 天，无 imminent event"

    return out
