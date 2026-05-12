# -*- coding: utf-8 -*-
"""SaaS valuation compression reader.

Pulls revenue, margins, market cap, debt, cash for the target + peer ticker list.
Computes EV/ARR + Rule of 40 + peer percentile.

US-only. ARR is approximated by revenue_ttm (no public co reports ARR cleanly
in machine-readable form; this is the standard pragmatic proxy).

Handler never raises.
"""

from __future__ import annotations

import logging
from datetime import datetime
from typing import Any, Dict, List, Optional

logger = logging.getLogger(__name__)

# Curated SaaS peer universe — pick representative names, not every SaaS stock.
DEFAULT_SAAS_PEERS = [
    "CRM", "NOW", "WDAY", "ADBE", "ORCL", "SAP",
    "SNOW", "DDOG", "NET", "MDB", "CRWD", "ZS", "PANW",
    "TEAM", "OKTA", "HUBS", "TWLO", "DOCN", "PD", "DBX",
    "VEEV", "ZM", "BILL", "MNDY",
]

SAAS_RUBRIC = (
    "SaaS 估值三角：① EV/ARR (revenue proxy) vs peer median — 看百分位 "
    "② Rule of 40 = growth% + fcf_margin% — > 40 健康 / 30-40 合格 / < 30 增长不撑 burn "
    "③ peer compression — 当前中位 vs 2 年前中位（caller pass past data） "
    "估值压缩通常发生在 利率上行 + 增长降速 + 盈利路径不清晰 的组合事件中"
)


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


def _fetch_one(ticker: str) -> Dict[str, Any]:
    """Single-ticker financials snapshot via yfinance."""
    try:
        import yfinance as yf  # type: ignore
    except Exception as exc:  # noqa: BLE001
        return {"error": f"yfinance not installed: {exc}"}

    try:
        t = yf.Ticker(ticker)
        info = t.info or {}
    except Exception as exc:  # noqa: BLE001
        return {"error": f"yfinance failed: {exc}"}

    out: Dict[str, Any] = {
        "ticker": ticker.upper(),
        "market_cap": _safe_float(info.get("marketCap")),
        "total_debt": _safe_float(info.get("totalDebt")) or 0.0,
        "total_cash": _safe_float(info.get("totalCash")) or 0.0,
        "revenue_ttm": _safe_float(info.get("totalRevenue")),
        "revenue_growth_pct": _safe_float(info.get("revenueGrowth")),  # decimal, e.g. 0.18
        "fcf_ttm": _safe_float(info.get("freeCashflow")),
        "operating_margin": _safe_float(info.get("operatingMargins")),  # decimal
        "profit_margin": _safe_float(info.get("profitMargins")),
        "ebitda_margin": _safe_float(info.get("ebitdaMargins")),
    }

    # Normalize revenueGrowth to percent
    if out["revenue_growth_pct"] is not None and abs(out["revenue_growth_pct"]) <= 5:
        out["revenue_growth_pct"] = out["revenue_growth_pct"] * 100

    # FCF margin
    if out["fcf_ttm"] is not None and out["revenue_ttm"]:
        out["fcf_margin_pct"] = (out["fcf_ttm"] / out["revenue_ttm"]) * 100
    else:
        out["fcf_margin_pct"] = None

    # EV/ARR (revenue proxy)
    if out["market_cap"] and out["revenue_ttm"]:
        from src.services.saas_valuation_service import compute_ev_arr

        out["ev_arr"] = compute_ev_arr(
            out["market_cap"], out["total_debt"], out["total_cash"], out["revenue_ttm"]
        )
    else:
        out["ev_arr"] = None

    return out


def _handle_get_saas_valuation(
    ticker: str,
    peers: Optional[List[str]] = None,
) -> Dict[str, Any]:
    ticker = (ticker or "").strip().upper()
    if not ticker:
        return {"error": "ticker is required"}

    # Defensive: US-only
    if ticker.isdigit() and len(ticker) == 6:
        return {"error": "saas-valuation-data is US-only; A-share SaaS data is too sparse for this method"}
    if ticker.upper().startswith("HK"):
        return {"error": "saas-valuation-data is US-only"}

    target = _fetch_one(ticker)
    if "error" in target:
        return target

    from src.services.saas_valuation_service import compute_rule_of_40, peer_compression_summary

    rule40 = compute_rule_of_40(
        target.get("revenue_growth_pct"),
        target.get("fcf_margin_pct"),
    )

    peer_tickers = peers or DEFAULT_SAAS_PEERS
    # Exclude self from peer set
    peer_tickers = [p for p in peer_tickers if p.upper() != ticker]
    peer_rows: List[Dict[str, Any]] = []
    for p in peer_tickers[:30]:  # cap to avoid runaway API calls
        row = _fetch_one(p)
        if "error" in row:
            continue
        peer_rows.append(row)

    peer_multiples = [r.get("ev_arr") for r in peer_rows]
    compression = peer_compression_summary(
        target_ev_arr=target.get("ev_arr"),
        peer_multiples=peer_multiples,
    )

    return {
        "ticker": ticker,
        "as_of": datetime.now().strftime("%Y-%m-%dT%H:%M:%S"),
        "metrics": {
            "ev_arr": target.get("ev_arr"),
            "revenue_ttm": target.get("revenue_ttm"),
            "revenue_growth_pct": target.get("revenue_growth_pct"),
            "fcf_margin_pct": target.get("fcf_margin_pct"),
            "operating_margin_pct": target.get("operating_margin") * 100 if target.get("operating_margin") is not None else None,
            "rule_of_40": rule40,
        },
        "peer_compression": compression,
        "peer_universe_used": [r["ticker"] for r in peer_rows],
        "rubric": SAAS_RUBRIC,
        "notes": [
            "ARR is approximated by revenue_ttm (yfinance doesn't expose ARR explicitly)",
            "Rule of 40 uses FCF margin; replace with operating margin if FCF unavailable",
            "peer_median is current snapshot only — historical compression requires caller to pass past peer data",
        ],
    }
