# -*- coding: utf-8 -*-
"""Valuation reader — pulls inputs from akshare / yfinance + calls valuation_service.

Three methods supported (any subset via the ``methods`` argument):

- ``dcf``: pulls FCF_TTM + shares + net_cash, runs two-stage DCF with scenarios.
- ``relative``: pulls current PE/PB + industry median PE/PB; combined with
  forward EPS (from estimate_tools if available) for implied price.
- ``sotp``: returns info slot unless segments are provided (this skill doesn't
  auto-detect segments — handed off to Claude with rubric).

Handler returns bundle shaped::

    {
      "code": "600519",
      "market": "cn",
      "current_price": 1685.0 | None,
      "methods": {
        "dcf":      {"rubric": "...", "inputs": {...}, "scenarios": {...}} | {"info": ...} | {"error": ...},
        "relative": {"rubric": "...", "peer_median_pe": ...} | {"info": ...} | {"error": ...},
        "sotp":     {"rubric": "...", "info": "..."}
      }
    }

Handler never raises.
"""

from __future__ import annotations

import logging
from datetime import datetime
from typing import Any, Dict, List, Optional

logger = logging.getLogger(__name__)

DCF_RUBRIC = (
    "DCF 三段：① FCF_TTM (经营现金流 - 资本支出 of last 4 quarters) "
    "② 5 年显性增长 g_5y (默认 8%；用 analyze-estimates 的 next_fy EPS 增速校准) "
    "③ 永续增长 g_T (默认 2.5%，接近长期 GDP) "
    "④ WACC 默认 9%；scenarios 用 (g±5%, WACC±2%) 框出 bear/base/bull"
)
RELATIVE_RUBRIC = (
    "相对估值：拿同行业中位 PE / PB × 自身 forward EPS / BVPS = implied price。"
    "重点看溢价幅度 (current_pe / peer_median_pe - 1)：高于 30% 偏贵；低于 -20% 看是不是有结构性折价（治理 / 周期）"
)
SOTP_RUBRIC = (
    "SOTP 适用于多业务集团（如腾讯的游戏/广告/金融科技、阿里的电商/云）。"
    "本 skill 不自动拆——给定 segments 列表（每段含 name / method / value）才算总和。"
    "单业务公司返回 info: not applicable"
)


def _safe_call(fn, *args, **kwargs) -> Any:
    try:
        return fn(*args, **kwargs)
    except Exception as exc:  # noqa: BLE001
        return {"error": f"{type(exc).__name__}: {exc}"}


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


# ============================================================================
# A-share input fetchers
# ============================================================================


def _fetch_a_share_dcf_inputs(symbol: str) -> Dict[str, Any]:
    """Pull FCF, shares, net cash, current price for A-share."""
    try:
        import akshare as ak
    except Exception as exc:  # noqa: BLE001
        return {"error": f"akshare not installed: {exc}"}

    target = symbol[-6:] if len(symbol) >= 6 else symbol
    out: Dict[str, Any] = {}

    # Cash flow + financial summary
    for func_name in ("stock_financial_abstract", "stock_financial_abstract_ths"):
        fn = getattr(ak, func_name, None)
        if fn is None:
            continue
        try:
            df = fn(symbol=target)
        except Exception:
            try:
                df = fn(stock=target)
            except Exception as exc:  # noqa: BLE001
                logger.debug("ak.%s failed: %s", func_name, exc)
                continue
        if df is None or getattr(df, "empty", True):
            continue

        # Look for operating cash flow & capex
        # Schema varies; try direct fields
        for col in df.columns:
            colstr = str(col)
            if "经营" in colstr and "现金" in colstr and "净额" in colstr:
                try:
                    val = df[col].iloc[0]
                    out["operating_cash_flow"] = _safe_float(val)
                except Exception:
                    pass
            if "资本" in colstr and ("支出" in colstr or "开支" in colstr):
                try:
                    val = df[col].iloc[0]
                    out["capex"] = _safe_float(val)
                except Exception:
                    pass
        break

    # Current price + shares outstanding from stock_individual_info_em
    fn = getattr(ak, "stock_individual_info_em", None)
    if fn is not None:
        try:
            df = fn(symbol=target)
            if df is not None and not df.empty:
                kv = dict(zip(df["item"].astype(str), df["value"]))
                out["shares_outstanding"] = _safe_float(kv.get("总股本"))
                out["current_price"] = _safe_float(kv.get("最新"))
                out["market_cap"] = _safe_float(kv.get("总市值"))
        except Exception as exc:  # noqa: BLE001
            logger.debug("stock_individual_info_em failed: %s", exc)

    # Compute FCF_TTM as best-effort
    ocf = out.get("operating_cash_flow")
    capex = out.get("capex")
    if ocf is not None:
        # capex may already be negative; take absolute
        fcf = ocf - abs(capex) if capex is not None else ocf
        out["fcf_ttm"] = fcf

    return out


def _fetch_a_share_relative_inputs(symbol: str) -> Dict[str, Any]:
    """Pull current PE/PB + industry median PE/PB."""
    try:
        import akshare as ak
    except Exception as exc:  # noqa: BLE001
        return {"error": f"akshare not installed: {exc}"}

    target = symbol[-6:] if len(symbol) >= 6 else symbol
    out: Dict[str, Any] = {}

    # Current PE/PB from stock_individual_info_em
    fn = getattr(ak, "stock_individual_info_em", None)
    if fn is not None:
        try:
            df = fn(symbol=target)
            if df is not None and not df.empty:
                kv = dict(zip(df["item"].astype(str), df["value"]))
                out["current_pe"] = _safe_float(kv.get("市盈率(动)") or kv.get("市盈率"))
                out["current_pb"] = _safe_float(kv.get("市净率"))
                industry = kv.get("行业")
                if industry:
                    out["industry"] = str(industry).strip()
        except Exception as exc:  # noqa: BLE001
            logger.debug("stock_individual_info_em failed: %s", exc)

    # Industry median PE — try stock_industry_pe_ratio_cninfo
    industry = out.get("industry")
    if industry:
        for func_name in ("stock_industry_pe_ratio_cninfo", "stock_a_indicator_lg"):
            fn = getattr(ak, func_name, None)
            if fn is None:
                continue
            try:
                today = datetime.now().strftime("%Y%m%d")
                df = fn(symbol="证监会行业分类", date=today) if "cninfo" in func_name else fn(symbol=target)
            except Exception:
                continue
            if df is None or getattr(df, "empty", True):
                continue
            # Find row matching the industry
            for col in df.columns:
                if "行业" in str(col) or "名称" in str(col):
                    try:
                        matched = df[df[col].astype(str).str.contains(industry, na=False)]
                        if not matched.empty:
                            pe_col = next((c for c in df.columns if "市盈率" in str(c) or "PE" in str(c)), None)
                            if pe_col:
                                out["peer_median_pe"] = _safe_float(matched.iloc[0][pe_col])
                                out["peer_median_source"] = f"akshare:{func_name}"
                            break
                    except Exception:
                        continue
            if out.get("peer_median_pe"):
                break

    return out


# ============================================================================
# US/HK input fetchers (yfinance)
# ============================================================================


def _fetch_yfinance_inputs(ticker: str) -> Dict[str, Any]:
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
        info = t.info or {}
    except Exception as exc:  # noqa: BLE001
        return {"error": f"yfinance failed: {exc}"}

    out: Dict[str, Any] = {
        "current_price": _safe_float(info.get("currentPrice") or info.get("regularMarketPrice")),
        "shares_outstanding": _safe_float(info.get("sharesOutstanding")),
        "market_cap": _safe_float(info.get("marketCap")),
        "current_pe": _safe_float(info.get("trailingPE")),
        "forward_pe": _safe_float(info.get("forwardPE")),
        "current_pb": _safe_float(info.get("priceToBook")),
        "fcf_ttm": _safe_float(info.get("freeCashflow")),
        "operating_cash_flow": _safe_float(info.get("operatingCashflow")),
        "total_cash": _safe_float(info.get("totalCash")),
        "total_debt": _safe_float(info.get("totalDebt")),
        "industry": info.get("industry"),
        "sector": info.get("sector"),
    }
    if out["total_cash"] is not None and out["total_debt"] is not None:
        out["net_cash"] = out["total_cash"] - out["total_debt"]

    # forward EPS for relative valuation
    out["forward_eps"] = _safe_float(info.get("forwardEps"))
    out["book_value_per_share"] = _safe_float(info.get("bookValue"))

    return out


# ============================================================================
# Public handler
# ============================================================================


def _handle_get_valuation(code: str, methods: Optional[List[str]] = None) -> Dict[str, Any]:
    """Run the requested valuation methods and return scenarios + rubric."""
    code = (code or "").strip()
    if not code:
        return {"error": "code is required"}

    methods = methods or ["dcf", "relative", "sotp"]
    market = _classify_market(code)

    if market == "cn":
        dcf_inputs = _fetch_a_share_dcf_inputs(code) if "dcf" in methods else {}
        rel_inputs = _fetch_a_share_relative_inputs(code) if "relative" in methods else {}
    else:
        yf_data = _fetch_yfinance_inputs(code)
        dcf_inputs = yf_data if "dcf" in methods else {}
        rel_inputs = yf_data if "relative" in methods else {}

    bundle: Dict[str, Any] = {
        "code": code,
        "market": market,
        "as_of": datetime.now().strftime("%Y-%m-%dT%H:%M:%S"),
        "current_price": dcf_inputs.get("current_price") or rel_inputs.get("current_price"),
        "methods": {},
    }

    if "dcf" in methods:
        from src.services.valuation_service import dcf_scenarios

        fcf = dcf_inputs.get("fcf_ttm")
        shares = dcf_inputs.get("shares_outstanding")
        net_cash = dcf_inputs.get("net_cash") or 0.0
        dcf_result = dcf_scenarios(
            fcf_ttm=fcf,
            shares_outstanding=shares,
            net_cash=net_cash,
        )
        dcf_result["rubric"] = DCF_RUBRIC
        bundle["methods"]["dcf"] = dcf_result

    if "relative" in methods:
        from src.services.valuation_service import relative_valuation

        rel_result = relative_valuation(
            consensus_eps_fwd=rel_inputs.get("forward_eps"),
            current_pe=rel_inputs.get("current_pe"),
            peer_median_pe=rel_inputs.get("peer_median_pe"),
            book_value_per_share=rel_inputs.get("book_value_per_share"),
            current_pb=rel_inputs.get("current_pb"),
            peer_median_pb=rel_inputs.get("peer_median_pb"),
            peer_universe=[],
        )
        rel_result["rubric"] = RELATIVE_RUBRIC
        bundle["methods"]["relative"] = rel_result

    if "sotp" in methods:
        from src.services.valuation_service import sotp_triangulate

        sotp_result = sotp_triangulate(segments=None)  # auto-segment not implemented
        sotp_result["rubric"] = SOTP_RUBRIC
        bundle["methods"]["sotp"] = sotp_result

    return bundle
