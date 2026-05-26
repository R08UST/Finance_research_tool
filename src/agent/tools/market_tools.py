# -*- coding: utf-8 -*-
"""
Market tools — wraps DataFetcherManager market-level methods as agent tools.

Tools:
- get_market_indices: major market index data
- get_sector_rankings: sector performance rankings
- get_commodities: futures (SHFE 主连 + COMEX/NYMEX 日线)
"""

import logging
from typing import Any, Dict, List, Optional, Tuple

from src.agent.tools.registry import ToolParameter, ToolDefinition

logger = logging.getLogger(__name__)


def _get_fetcher_manager():
    """Lazy import to avoid circular deps."""
    from data_provider import DataFetcherManager
    return DataFetcherManager()


# ============================================================
# get_market_indices
# ============================================================

def _handle_get_market_indices(region: str = "cn") -> dict:
    """Get major market indices."""
    manager = _get_fetcher_manager()
    indices = manager.get_main_indices(region=region)

    if not indices:
        return {"error": f"No market index data available for region '{region}'"}

    return {
        "region": region,
        "indices_count": len(indices),
        "indices": indices,
    }


get_market_indices_tool = ToolDefinition(
    name="get_market_indices",
    description="Get major market indices (e.g., Shanghai Composite, Shenzhen Component, "
                "CSI 300 for China; S&P 500, Nasdaq, Dow for US). Provides market overview.",
    parameters=[
        ToolParameter(
            name="region",
            type="string",
            description="Market region: 'cn' for China A-shares, 'us' for US stocks (default: 'cn')",
            required=False,
            default="cn",
            enum=["cn", "us"],
        ),
    ],
    handler=_handle_get_market_indices,
    category="market",
)


# ============================================================
# get_sector_rankings
# ============================================================

def _handle_get_sector_rankings(top_n: int = 10) -> dict:
    """Get sector performance rankings."""
    manager = _get_fetcher_manager()
    result = manager.get_sector_rankings(n=top_n)

    if result is None:
        return {"error": "No sector ranking data available"}

    # get_sector_rankings returns Tuple[List[Dict], List[Dict]]
    # (top_sectors, bottom_sectors)
    if isinstance(result, tuple) and len(result) == 2:
        top_sectors, bottom_sectors = result
        return {
            "top_sectors": top_sectors,
            "bottom_sectors": bottom_sectors,
        }
    elif isinstance(result, list):
        return {"sectors": result}
    else:
        return {"data": str(result)}


get_sector_rankings_tool = ToolDefinition(
    name="get_sector_rankings",
    description="Get sector/industry performance rankings. Returns top N and bottom N "
                "sectors by daily change percentage. Useful for sector rotation analysis.",
    parameters=[
        ToolParameter(
            name="top_n",
            type="integer",
            description="Number of top/bottom sectors to return (default: 10)",
            required=False,
            default=10,
        ),
    ],
    handler=_handle_get_sector_rankings,
    category="market",
)


# ============================================================
# get_commodities
# ============================================================
#
# Why this exists separate from get_market_indices: commodity futures use a
# different akshare entry-point (futures_zh_realtime / futures_foreign_hist)
# that no project fetcher wraps. Rather than thread it through every fetcher
# in the multi-source manager, we call akshare directly here — same shape as
# news/intel slots.
#
# Two slots per commodity:
#  - "domestic": SHFE 主力连续合约实时报价 (实时, 元/吨 或 元/克)
#  - "foreign":  COMEX/NYMEX 日线最后一根 K (futures_foreign_realtime 当前坏)
#
# Groups:
#  - "metals":  铜/铝/锌/镍/锡/铅/金/银 (SHFE) + HG/GC/SI (COMEX)
#  - "energy":  原油/燃料油 (SHFE/INE) + CL (NYMEX)

# (display_name, akshare_symbol, unit) - SHFE/INE realtime
# akshare symbol names for `futures_zh_realtime` are *not* the exchange code
# (黄金, not 沪金 / AU). Empirically verified against akshare 1.18.x.
_DOMESTIC_BY_GROUP: Dict[str, List[Tuple[str, str, str]]] = {
    "metals": [
        ("沪铜", "沪铜", "元/吨"),
        ("沪铝", "沪铝", "元/吨"),
        ("沪锌", "沪锌", "元/吨"),
        ("沪镍", "沪镍", "元/吨"),
        ("沪锡", "沪锡", "元/吨"),
        ("沪铅", "沪铅", "元/吨"),
        ("黄金", "黄金", "元/克"),
        ("白银", "白银", "元/千克"),
    ],
    "energy": [
        ("INE 原油", "原油", "元/桶"),
    ],
}

# (display_name, akshare_symbol, unit) - foreign daily
_FOREIGN_BY_GROUP: Dict[str, List[Tuple[str, str, str]]] = {
    "metals": [
        ("COMEX 铜", "HG", "美分/磅"),
        ("COMEX 金", "GC", "美元/盎司"),
        ("COMEX 银", "SI", "美元/盎司"),
    ],
    "energy": [
        ("WTI 原油", "CL", "美元/桶"),
    ],
}


def _fetch_domestic_continuous(symbol: str) -> Optional[Dict[str, Any]]:
    """Pull SHFE 主连 行情 via akshare. Returns the continuous row (symbol ending 0)."""
    import akshare as ak  # local import: keep module import-cheap

    df = ak.futures_zh_realtime(symbol=symbol)
    if df is None or df.empty:
        return None

    # Pick the row whose contract code ends in "0" (continuous).
    cont = df[df["symbol"].str.endswith("0")]
    if cont.empty:
        cont = df.iloc[[0]]  # fall back to row 0
    row = cont.iloc[0].to_dict()

    return {
        "symbol": row.get("symbol"),
        "exchange": row.get("exchange"),
        "name": row.get("name"),
        "price": float(row["trade"]) if row.get("trade") else None,
        "open": float(row["open"]) if row.get("open") else None,
        "high": float(row["high"]) if row.get("high") else None,
        "low": float(row["low"]) if row.get("low") else None,
        "prev_settlement": float(row["presettlement"]) if row.get("presettlement") else None,
        "change_pct": round(float(row["changepercent"]) * 100, 4) if row.get("changepercent") is not None else None,
        "volume": int(row["volume"]) if row.get("volume") is not None else None,
        "open_interest": int(row["position"]) if row.get("position") is not None else None,
        "tick_time": str(row.get("ticktime") or ""),
        "trade_date": str(row.get("tradedate") or ""),
    }


def _fetch_foreign_eod(symbol: str) -> Optional[Dict[str, Any]]:
    """Pull last EOD bar from COMEX/NYMEX via akshare futures_foreign_hist."""
    import akshare as ak

    df = ak.futures_foreign_hist(symbol=symbol)
    if df is None or df.empty or len(df) < 2:
        return None

    last = df.iloc[-1]
    prev = df.iloc[-2]
    last_close = float(last["close"]) if last.get("close") else None
    prev_close = float(prev["close"]) if prev.get("close") else None
    chg = None
    if last_close and prev_close:
        chg = round((last_close - prev_close) / prev_close * 100, 4)

    return {
        "symbol": symbol,
        "date": str(last.get("date", ""))[:10],
        "open": float(last["open"]) if last.get("open") else None,
        "high": float(last["high"]) if last.get("high") else None,
        "low": float(last["low"]) if last.get("low") else None,
        "close": last_close,
        "prev_close": prev_close,
        "change_pct": chg,
    }


def _handle_get_commodities(groups: str = "metals,energy") -> dict:
    """Get futures (SHFE 主连 + COMEX/NYMEX EOD) for the given groups.

    `groups` is comma-separated: subset of {metals, energy, all}.
    """
    requested = {g.strip().lower() for g in groups.split(",") if g.strip()}
    if not requested or "all" in requested:
        requested = set(_DOMESTIC_BY_GROUP.keys())

    domestic: List[Dict[str, Any]] = []
    foreign: List[Dict[str, Any]] = []
    errors: List[Dict[str, str]] = []

    for grp in sorted(requested):
        for display, sym, unit in _DOMESTIC_BY_GROUP.get(grp, []):
            try:
                row = _fetch_domestic_continuous(sym)
                if row:
                    row["display_name"] = display
                    row["unit"] = unit
                    row["group"] = grp
                    domestic.append(row)
                else:
                    errors.append({"slot": f"domestic:{display}", "message": "empty"})
            except Exception as exc:  # noqa: BLE001
                logger.warning("commodities domestic %s failed: %s", sym, exc)
                errors.append({"slot": f"domestic:{display}", "message": f"{type(exc).__name__}: {exc}"})

        for display, sym, unit in _FOREIGN_BY_GROUP.get(grp, []):
            try:
                row = _fetch_foreign_eod(sym)
                if row:
                    row["display_name"] = display
                    row["unit"] = unit
                    row["group"] = grp
                    foreign.append(row)
                else:
                    errors.append({"slot": f"foreign:{display}", "message": "empty"})
            except Exception as exc:  # noqa: BLE001
                logger.warning("commodities foreign %s failed: %s", sym, exc)
                errors.append({"slot": f"foreign:{display}", "message": f"{type(exc).__name__}: {exc}"})

    if not domestic and not foreign:
        return {
            "error": "No commodity data available",
            "groups": sorted(requested),
            "errors": errors,
        }

    return {
        "groups": sorted(requested),
        "domestic": domestic,
        "foreign": foreign,
        "errors": errors,
    }


get_commodities_tool = ToolDefinition(
    name="get_commodities",
    description="Get commodity futures (SHFE 主力连续合约实时 + COMEX/NYMEX EOD). "
                "Useful for anchoring 有色/贵金属/能源类股票的基本面方向。",
    parameters=[
        ToolParameter(
            name="groups",
            type="string",
            description="Comma-separated groups: 'metals', 'energy', or 'all' (default: 'metals,energy')",
            required=False,
            default="metals,energy",
        ),
    ],
    handler=_handle_get_commodities,
    category="market",
)


ALL_MARKET_TOOLS = [
    get_market_indices_tool,
    get_sector_rankings_tool,
    get_commodities_tool,
]
