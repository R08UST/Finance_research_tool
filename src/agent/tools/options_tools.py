# -*- coding: utf-8 -*-
"""Options chain reader + payoff calculator.

Three responsibilities:

1. Fetch the option chain (calls + puts) for an underlying + expiry via yfinance.
2. Pick the legs the caller specified (strikes / call-or-put / long-or-short).
3. Call ``options_payoff_service`` to compute the payoff curve.

A-share options (50ETF / 300ETF) via akshare would need a different path;
for now this skill is US-only.

Handler never raises.
"""

from __future__ import annotations

import logging
from datetime import datetime
from typing import Any, Dict, List, Optional, Tuple

logger = logging.getLogger(__name__)

STRATEGY_RUBRICS: Dict[str, str] = {
    "covered_call": (
        "covered call 策略要点：① 收 premium 作为收益增厚 ② 放弃 > strike 的上行 "
        "③ max profit = (K - S0) + premium ④ 适用：横盘 / 缓涨 view + 想拿股息收益 "
        "⑤ 风险：股价大跌时只 cushion 一个 premium，下跌不受保护"
    ),
    "cash_secured_put": (
        "cash-secured put 要点：① 收 premium，承诺以 K 接货 ② break-even = K - premium "
        "③ 适用：想低价吸筹 + 短期看不跌穿 K ④ 风险：S → 0 时损失 = (K - premium) × shares"
    ),
    "vertical_call": (
        "bull call spread：买 K1 call + 卖 K2 call (K1 < K2)。① 限定盈亏区间 "
        "② max profit = (K2 - K1) - net_debit ③ max loss = net_debit "
        "④ 适用：温和看涨 + 对冲单腿 call 时间价值衰减"
    ),
    "vertical_put": (
        "bear put spread：买 K1 put + 卖 K2 put (K1 > K2)。① max profit = (K1 - K2) - net_debit "
        "② 适用：温和看跌 + 限定保护成本"
    ),
    "straddle": (
        "straddle：同 K 买 call + put。① break-even = K ± total_premium "
        "② 适用：押财报 / 重大事件后**大幅波动**但方向不明 ③ 风险：IV 高时进很贵，event 后 IV 崩塌伤"
    ),
    "strangle": (
        "strangle：OTM call + OTM put (K_call > S > K_put)。① 比 straddle 便宜但需更大波动 "
        "② 适用：押方向不明但确定**爆走**"
    ),
    "collar": (
        "collar：持股 + 买 K_put 保护 + 卖 K_call 融成本。① max profit 上限 K_call "
        "② max loss 限 K_put ③ 适用：已有股票，想低成本对冲"
    ),
    "iron_condor": (
        "iron condor：双 vertical spread。① 收 net_credit ② 在 [K_short_put, K_short_call] 区间内全收 "
        "③ 风险：突破任一翼后亏 (spread_width - credit) ④ 适用：低波动 / 区间震荡"
    ),
}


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


def _fetch_option_chain(ticker: str, expiry: Optional[str]) -> Dict[str, Any]:
    """Return (chain_or_error, expiries_list, underlying_price)."""
    try:
        import yfinance as yf  # type: ignore
    except Exception as exc:  # noqa: BLE001
        return {"error": f"yfinance not installed: {exc}"}

    try:
        t = yf.Ticker(ticker)
        info = t.info or {}
        underlying = _safe_float(info.get("currentPrice") or info.get("regularMarketPrice"))
        expiries = list(getattr(t, "options", ()) or ())
    except Exception as exc:  # noqa: BLE001
        return {"error": f"yfinance Ticker init failed: {exc}"}

    if not expiries:
        return {"error": f"no option chain available for {ticker}"}

    chosen_expiry = expiry or expiries[0]
    if expiry and expiry not in expiries:
        return {
            "error": f"expiry {expiry} not in available list",
            "available_expiries": expiries[:20],
        }

    try:
        chain = t.option_chain(chosen_expiry)
    except Exception as exc:  # noqa: BLE001
        return {"error": f"option_chain({chosen_expiry}) failed: {exc}"}

    return {
        "ticker": ticker,
        "expiry": chosen_expiry,
        "underlying_price": underlying,
        "available_expiries": expiries[:20],
        "calls": chain.calls.to_dict("records") if hasattr(chain, "calls") else [],
        "puts": chain.puts.to_dict("records") if hasattr(chain, "puts") else [],
    }


def _pick_leg(chain_rows: List[Dict[str, Any]], strike: float) -> Optional[Dict[str, Any]]:
    """Find the row in the chain closest to the requested strike."""
    if not chain_rows:
        return None
    best = None
    best_diff = float("inf")
    for row in chain_rows:
        s = _safe_float(row.get("strike"))
        if s is None:
            continue
        diff = abs(s - strike)
        if diff < best_diff:
            best_diff = diff
            best = row
    return best


def _mid_price(row: Optional[Dict[str, Any]]) -> Optional[float]:
    if not row:
        return None
    bid = _safe_float(row.get("bid"))
    ask = _safe_float(row.get("ask"))
    if bid is not None and ask is not None and ask > 0:
        return (bid + ask) / 2.0
    last = _safe_float(row.get("lastPrice"))
    return last


def _liquidity_warning(row: Optional[Dict[str, Any]]) -> Optional[str]:
    if not row:
        return "leg missing"
    oi = _safe_float(row.get("openInterest")) or 0
    vol = _safe_float(row.get("volume")) or 0
    if oi < 50 and vol < 50:
        return f"low liquidity: openInterest={oi}, volume={vol}"
    return None


# ============================================================================
# Public handler
# ============================================================================


def _handle_get_options(
    ticker: str,
    strategy: str,
    expiry: Optional[str] = None,
    strike: Optional[float] = None,
    strike_long: Optional[float] = None,
    strike_short: Optional[float] = None,
    strike_put: Optional[float] = None,
    strike_call: Optional[float] = None,
    strikes: Optional[List[float]] = None,
) -> Dict[str, Any]:
    """Compute payoff for a given strategy on a given underlying + expiry."""
    ticker = (ticker or "").strip().upper()
    if not ticker:
        return {"error": "ticker is required"}

    strategy = strategy.lower().strip()
    from src.services.options_payoff_service import STRATEGY_REGISTRY

    if strategy not in STRATEGY_REGISTRY:
        return {
            "error": f"unknown strategy '{strategy}'",
            "available_strategies": sorted(STRATEGY_REGISTRY.keys()),
        }

    chain = _fetch_option_chain(ticker, expiry)
    if "error" in chain:
        return chain

    underlying = chain["underlying_price"]
    if underlying is None:
        return {"error": "underlying price not available"}

    calls = chain.get("calls", [])
    puts = chain.get("puts", [])
    legs_used: Dict[str, Any] = {}
    warnings: List[str] = []

    # Strategy dispatch
    try:
        if strategy == "covered_call":
            if strike is None:
                return {"error": "covered_call requires --strike"}
            call_row = _pick_leg(calls, strike)
            premium = _mid_price(call_row)
            if premium is None:
                return {"error": f"could not price call at strike {strike}"}
            w = _liquidity_warning(call_row)
            if w:
                warnings.append(f"call leg: {w}")
            legs_used["short_call"] = {"strike": call_row.get("strike"), "premium": premium, **(call_row or {})}
            result = STRATEGY_REGISTRY[strategy](underlying, call_row.get("strike", strike), premium)

        elif strategy == "cash_secured_put":
            if strike is None:
                return {"error": "cash_secured_put requires --strike"}
            put_row = _pick_leg(puts, strike)
            premium = _mid_price(put_row)
            if premium is None:
                return {"error": f"could not price put at strike {strike}"}
            w = _liquidity_warning(put_row)
            if w:
                warnings.append(f"put leg: {w}")
            legs_used["short_put"] = {"strike": put_row.get("strike"), "premium": premium}
            result = STRATEGY_REGISTRY[strategy](underlying, put_row.get("strike", strike), premium)

        elif strategy == "vertical_call":
            kl, ks = (strike_long, strike_short) if strike_long is not None and strike_short is not None else (
                (strikes[0], strikes[1]) if strikes and len(strikes) >= 2 else (None, None)
            )
            if kl is None or ks is None:
                return {"error": "vertical_call requires --strike-long and --strike-short (or --strikes K1,K2)"}
            long_row = _pick_leg(calls, kl)
            short_row = _pick_leg(calls, ks)
            p_long = _mid_price(long_row)
            p_short = _mid_price(short_row)
            if p_long is None or p_short is None:
                return {"error": "could not price both legs"}
            legs_used = {"long_call": long_row, "short_call": short_row}
            result = STRATEGY_REGISTRY[strategy](long_row["strike"], short_row["strike"], p_long, p_short, underlying)

        elif strategy == "vertical_put":
            kl, ks = (strike_long, strike_short) if strike_long is not None and strike_short is not None else (
                (strikes[0], strikes[1]) if strikes and len(strikes) >= 2 else (None, None)
            )
            if kl is None or ks is None:
                return {"error": "vertical_put requires --strike-long and --strike-short"}
            long_row = _pick_leg(puts, kl)
            short_row = _pick_leg(puts, ks)
            p_long = _mid_price(long_row)
            p_short = _mid_price(short_row)
            if p_long is None or p_short is None:
                return {"error": "could not price both legs"}
            legs_used = {"long_put": long_row, "short_put": short_row}
            result = STRATEGY_REGISTRY[strategy](long_row["strike"], short_row["strike"], p_long, p_short, underlying)

        elif strategy == "straddle":
            if strike is None:
                return {"error": "straddle requires --strike"}
            call_row = _pick_leg(calls, strike)
            put_row = _pick_leg(puts, strike)
            p_call = _mid_price(call_row)
            p_put = _mid_price(put_row)
            if p_call is None or p_put is None:
                return {"error": "could not price call + put at strike"}
            legs_used = {"long_call": call_row, "long_put": put_row}
            result = STRATEGY_REGISTRY[strategy](call_row["strike"], p_call, p_put, underlying)

        elif strategy == "strangle":
            kc = strike_call or (strikes[1] if strikes and len(strikes) >= 2 else None)
            kp = strike_put or (strikes[0] if strikes and len(strikes) >= 2 else None)
            if kc is None or kp is None:
                return {"error": "strangle requires --strike-call and --strike-put"}
            call_row = _pick_leg(calls, kc)
            put_row = _pick_leg(puts, kp)
            p_call = _mid_price(call_row)
            p_put = _mid_price(put_row)
            if p_call is None or p_put is None:
                return {"error": "could not price both legs"}
            legs_used = {"long_call": call_row, "long_put": put_row}
            result = STRATEGY_REGISTRY[strategy](call_row["strike"], put_row["strike"], p_call, p_put, underlying)

        elif strategy == "collar":
            kp = strike_put or (strikes[0] if strikes and len(strikes) >= 2 else None)
            kc = strike_call or (strikes[1] if strikes and len(strikes) >= 2 else None)
            if kp is None or kc is None:
                return {"error": "collar requires --strike-put and --strike-call"}
            put_row = _pick_leg(puts, kp)
            call_row = _pick_leg(calls, kc)
            p_put = _mid_price(put_row)
            p_call = _mid_price(call_row)
            if p_put is None or p_call is None:
                return {"error": "could not price both legs"}
            legs_used = {"long_put": put_row, "short_call": call_row}
            result = STRATEGY_REGISTRY[strategy](underlying, put_row["strike"], call_row["strike"], p_put, p_call)

        elif strategy == "iron_condor":
            if not strikes or len(strikes) != 4:
                return {"error": "iron_condor requires --strikes K_short_put,K_long_put,K_long_call,K_short_call (4 values, ascending)"}
            sp, lp, lc, sc = strikes
            sp_row = _pick_leg(puts, sp)
            lp_row = _pick_leg(puts, lp)
            lc_row = _pick_leg(calls, lc)
            sc_row = _pick_leg(calls, sc)
            p_sp = _mid_price(sp_row)
            p_lp = _mid_price(lp_row)
            p_lc = _mid_price(lc_row)
            p_sc = _mid_price(sc_row)
            if None in (p_sp, p_lp, p_lc, p_sc):
                return {"error": "could not price all four legs"}
            legs_used = {
                "short_put": sp_row, "long_put": lp_row,
                "long_call": lc_row, "short_call": sc_row,
            }
            result = STRATEGY_REGISTRY[strategy](
                sp_row["strike"], lp_row["strike"], lc_row["strike"], sc_row["strike"],
                p_sp, p_lp, p_lc, p_sc, underlying,
            )
        else:
            return {"error": f"strategy {strategy} not yet wired"}

    except Exception as exc:  # noqa: BLE001
        return {"error": f"{type(exc).__name__}: {exc}"}

    result["ticker"] = ticker
    result["expiry"] = chain["expiry"]
    result["available_expiries"] = chain.get("available_expiries", [])
    result["underlying_price"] = underlying
    result["legs"] = legs_used
    result["warnings"] = warnings
    result["rubric"] = STRATEGY_RUBRICS.get(strategy)
    result["as_of"] = datetime.now().strftime("%Y-%m-%dT%H:%M:%S")
    return result
