# -*- coding: utf-8 -*-
"""
Fund tools — pure-data handlers for open-end mutual funds (no LLM).

Open-end funds (519xxx, 110xxx, 000xxx etc.) only expose unit NAV (单位净值),
not OHLCV — so the stock-side handlers (quote / trend / volume / pattern)
do not apply. This module provides fund-shaped equivalents:

- get_fund_nav         — NAV history + computed period returns
- get_fund_info        — name / type / scale / manager / strategy / benchmark
- get_fund_holdings    — most recent quarter's top stock holdings

Handlers follow the same protocol as ``data_tools`` / ``analysis_tools``:
return a dict, never raise; failures surface as ``{"error": ...}``.
"""

import datetime as _dt
import logging
from typing import Any, Dict, List, Optional

from src.agent.tools.registry import ToolDefinition, ToolParameter

logger = logging.getLogger(__name__)


def _import_ak():
    """Lazy import — keep ``import ak_cli`` cheap when funds aren't requested."""
    import akshare as ak  # noqa: WPS433
    return ak


# ============================================================
# get_fund_nav
# ============================================================


def _pct_return(latest: float, baseline: float) -> Optional[float]:
    if baseline in (None, 0) or latest is None:
        return None
    try:
        return round((latest / baseline - 1.0) * 100.0, 2)
    except Exception:  # noqa: BLE001
        return None


def _handle_get_fund_nav(fund_code: str, days: int = 120) -> Dict[str, Any]:
    """Open-fund NAV history + period returns computed from unit NAV.

    Source: ``ak.fund_open_fund_info_em(symbol=code, indicator='单位净值走势')``.
    """
    if not (fund_code and str(fund_code).strip()):
        return {"error": "fund_code is required"}

    try:
        ak = _import_ak()
        df = ak.fund_open_fund_info_em(symbol=fund_code, indicator="单位净值走势")
    except Exception as exc:  # noqa: BLE001
        logger.warning("fund_open_fund_info_em failed for %s: %s", fund_code, exc)
        return {"error": f"NAV fetch failed: {type(exc).__name__}: {exc}"}

    if df is None or df.empty:
        return {"error": f"No NAV history for {fund_code}"}

    # Normalize column names (may differ across akshare versions)
    rename = {"净值日期": "date", "单位净值": "unit_nav", "日增长率": "daily_return_pct"}
    df = df.rename(columns={k: v for k, v in rename.items() if k in df.columns})

    if "date" not in df or "unit_nav" not in df:
        return {"error": f"unexpected NAV schema, columns={list(df.columns)}"}

    df = df.sort_values("date").reset_index(drop=True)

    # Truncate to requested window
    tail = df.tail(max(int(days), 30))

    series: List[Dict[str, Any]] = []
    for _, row in tail.iterrows():
        date_v = row.get("date")
        if hasattr(date_v, "isoformat"):
            date_v = date_v.isoformat()
        series.append({
            "date": str(date_v),
            "unit_nav": float(row["unit_nav"]) if row.get("unit_nav") is not None else None,
            "daily_return_pct": (
                float(row["daily_return_pct"])
                if "daily_return_pct" in df and row.get("daily_return_pct") is not None
                else None
            ),
        })

    # Computed period returns from unit NAV
    latest_nav = series[-1]["unit_nav"] if series else None
    full = df.set_index("date") if "date" in df else df

    def _baseline_n_days_ago(n: int) -> Optional[float]:
        if len(df) <= n:
            return None
        return float(df["unit_nav"].iloc[-1 - n])

    returns = {
        "1d": _pct_return(latest_nav, _baseline_n_days_ago(1)),
        "1w": _pct_return(latest_nav, _baseline_n_days_ago(5)),
        "1m": _pct_return(latest_nav, _baseline_n_days_ago(22)),
        "3m": _pct_return(latest_nav, _baseline_n_days_ago(66)),
        "6m": _pct_return(latest_nav, _baseline_n_days_ago(132)),
        "1y": _pct_return(latest_nav, _baseline_n_days_ago(252)),
    }

    return {
        "code": fund_code,
        "rows": len(series),
        "latest_date": series[-1]["date"] if series else None,
        "latest_unit_nav": latest_nav,
        "returns_pct": returns,
        "data": series,
    }


get_fund_nav_tool = ToolDefinition(
    name="get_fund_nav",
    description="Get open-end fund unit NAV history and period returns. "
                "Returns NAV time series + 1d/1w/1m/3m/6m/1y returns. Open-end "
                "funds have no OHLCV; this is the trend signal.",
    parameters=[
        ToolParameter(name="fund_code", type="string",
                      description="Open-end fund code, e.g. '519066'"),
        ToolParameter(name="days", type="integer", required=False, default=120,
                      description="Lookback window in trading days"),
    ],
    handler=_handle_get_fund_nav,
    category="fund",
)


# ============================================================
# get_fund_info
# ============================================================


_INFO_KEY_MAP = {
    "基金代码": "code",
    "基金名称": "name",
    "基金全称": "full_name",
    "成立时间": "inception_date",
    "最新规模": "scale",
    "基金公司": "company",
    "基金经理": "manager",
    "托管银行": "custodian",
    "基金类型": "type",
    "评级机构": "rating_agency",
    "基金评级": "rating",
    "投资策略": "strategy",
    "投资目标": "objective",
    "业绩比较基准": "benchmark",
}


def _handle_get_fund_info(fund_code: str) -> Dict[str, Any]:
    """Open-fund metadata: name, scale, manager, type, strategy, benchmark.

    Source: ``ak.fund_individual_basic_info_xq(symbol=code)`` (xueqiu).
    """
    if not (fund_code and str(fund_code).strip()):
        return {"error": "fund_code is required"}

    try:
        ak = _import_ak()
        df = ak.fund_individual_basic_info_xq(symbol=fund_code)
    except Exception as exc:  # noqa: BLE001
        logger.warning("fund_individual_basic_info_xq failed for %s: %s", fund_code, exc)
        return {"error": f"info fetch failed: {type(exc).__name__}: {exc}"}

    if df is None or df.empty:
        return {"error": f"No info for {fund_code}"}

    info: Dict[str, Any] = {"code": fund_code}
    # df has columns: item, value
    if {"item", "value"}.issubset(df.columns):
        for _, row in df.iterrows():
            label = str(row["item"]).strip()
            value = row["value"]
            if value is None or (hasattr(value, "is_") and value is None):
                continue
            mapped = _INFO_KEY_MAP.get(label)
            if mapped:
                info[mapped] = None if str(value) == "<NA>" else str(value)
            else:
                # Keep unknown columns under raw_<label> to avoid silent loss
                info.setdefault("extras", {})[label] = str(value)
    else:
        return {"error": f"unexpected info schema, columns={list(df.columns)}"}

    return info


get_fund_info_tool = ToolDefinition(
    name="get_fund_info",
    description="Get open-end fund metadata: name, scale, manager, type, "
                "investment strategy and performance benchmark.",
    parameters=[
        ToolParameter(name="fund_code", type="string",
                      description="Open-end fund code, e.g. '519066'"),
    ],
    handler=_handle_get_fund_info,
    category="fund",
)


# ============================================================
# get_fund_holdings
# ============================================================


def _handle_get_fund_holdings(fund_code: str, top_n: int = 10) -> Dict[str, Any]:
    """Most recent quarter's top stock holdings.

    Source: ``ak.fund_portfolio_hold_em(symbol=code, date=YEAR)``. The API
    returns multiple quarters; we filter to the latest one available.
    """
    if not (fund_code and str(fund_code).strip()):
        return {"error": "fund_code is required"}

    current_year = _dt.date.today().year
    df = None
    last_exc: Optional[BaseException] = None
    # Try current year, then previous (early-year edge case before Q1 reports)
    for year in (current_year, current_year - 1):
        try:
            ak = _import_ak()
            df = ak.fund_portfolio_hold_em(symbol=fund_code, date=str(year))
            if df is not None and not df.empty:
                break
        except Exception as exc:  # noqa: BLE001
            last_exc = exc
            logger.warning("fund_portfolio_hold_em(%s, %s) failed: %s", fund_code, year, exc)
            df = None

    if df is None or df.empty:
        msg = f"holdings fetch failed: {last_exc}" if last_exc else f"no holdings for {fund_code}"
        return {"error": msg}

    rename = {
        "股票代码": "stock_code",
        "股票名称": "stock_name",
        "占净值比例": "weight_pct",
        "持股数": "shares",
        "持仓市值": "market_value",
        "季度": "quarter",
    }
    df = df.rename(columns={k: v for k, v in rename.items() if k in df.columns})

    if "quarter" not in df:
        return {"error": f"unexpected holdings schema, columns={list(df.columns)}"}

    # Most recent quarter (sort lexically; "2025年4季度..." > "2025年3季度...")
    latest_q = sorted(df["quarter"].dropna().unique())[-1] if df["quarter"].notna().any() else None
    if latest_q is None:
        return {"error": "no recognizable quarter labels in holdings data"}

    sub = df[df["quarter"] == latest_q]
    sub = sub.sort_values("weight_pct", ascending=False).head(int(top_n))

    holdings: List[Dict[str, Any]] = []
    for _, row in sub.iterrows():
        holdings.append({
            "stock_code": str(row.get("stock_code", "")),
            "stock_name": str(row.get("stock_name", "")),
            "weight_pct": float(row["weight_pct"]) if row.get("weight_pct") is not None else None,
        })

    total_top_weight = round(sum(h["weight_pct"] for h in holdings if h["weight_pct"] is not None), 2)

    return {
        "code": fund_code,
        "as_of_quarter": str(latest_q),
        "top_n": len(holdings),
        "top_holdings_weight_total_pct": total_top_weight,
        "top_holdings": holdings,
    }


get_fund_holdings_tool = ToolDefinition(
    name="get_fund_holdings",
    description="Get the top stock holdings (latest quarterly report) of an "
                "open-end fund. Returns rank, stock code/name, weight%.",
    parameters=[
        ToolParameter(name="fund_code", type="string",
                      description="Open-end fund code, e.g. '519066'"),
        ToolParameter(name="top_n", type="integer", required=False, default=10,
                      description="Number of top holdings"),
    ],
    handler=_handle_get_fund_holdings,
    category="fund",
)


ALL_FUND_TOOLS = [
    get_fund_nav_tool,
    get_fund_info_tool,
    get_fund_holdings_tool,
]
