# -*- coding: utf-8 -*-
"""Options payoff math at expiration (pure functions, no Greeks).

Each strategy computes P&L at a grid of underlying prices and returns:

    {
      "strategy": "<name>",
      "params": {...},
      "payoff_curve": [{"underlying": S, "pnl": P}],
      "break_even": [...],
      "max_profit": float | None,    # None = unlimited
      "max_loss": float | None       # None = unlimited
    }

Convention: positive P&L = profit; assumes 100 shares per contract is folded
into the premium quote (so we work with per-share dollars throughout — caller
multiplies by 100 if presenting contract-level numbers).
"""

from __future__ import annotations

from typing import Any, Callable, Dict, List, Optional


def _grid(center: float, width_pct: float = 0.30, points: int = 41) -> List[float]:
    """Symmetric grid around ``center`` from ``(1-width)·center`` to ``(1+width)·center``."""
    low = center * (1 - width_pct)
    high = center * (1 + width_pct)
    step = (high - low) / (points - 1)
    return [low + i * step for i in range(points)]


def _payoff_long_call(S: float, K: float, premium: float) -> float:
    return max(S - K, 0.0) - premium


def _payoff_short_call(S: float, K: float, premium: float) -> float:
    return premium - max(S - K, 0.0)


def _payoff_long_put(S: float, K: float, premium: float) -> float:
    return max(K - S, 0.0) - premium


def _payoff_short_put(S: float, K: float, premium: float) -> float:
    return premium - max(K - S, 0.0)


def _evaluate(payoff_fn: Callable[[float], float], grid: List[float]) -> List[Dict[str, float]]:
    return [{"underlying": round(S, 4), "pnl": round(payoff_fn(S), 4)} for S in grid]


def _find_break_evens(curve: List[Dict[str, float]]) -> List[float]:
    """Linear-interpolate zeros from the payoff curve."""
    bes: List[float] = []
    for i in range(1, len(curve)):
        y0, y1 = curve[i - 1]["pnl"], curve[i]["pnl"]
        x0, x1 = curve[i - 1]["underlying"], curve[i]["underlying"]
        if y0 == 0:
            bes.append(round(x0, 4))
        if y0 * y1 < 0:
            # linear interp: x* = x0 - y0 * (x1 - x0) / (y1 - y0)
            x_star = x0 - y0 * (x1 - x0) / (y1 - y0)
            bes.append(round(x_star, 4))
    return bes


def _curve_summary(curve: List[Dict[str, float]], max_profit_bounded: bool, max_loss_bounded: bool) -> Dict[str, Optional[float]]:
    pnls = [pt["pnl"] for pt in curve]
    return {
        "max_profit": round(max(pnls), 4) if max_profit_bounded else None,
        "max_loss": round(min(pnls), 4) if max_loss_bounded else None,
    }


# ============================================================================
# Strategies
# ============================================================================


def covered_call(underlying_price: float, strike: float, premium: float) -> Dict[str, Any]:
    """Long stock + short call. P/L = (S - S0) + premium - max(S - K, 0)."""
    def fn(S: float) -> float:
        return (S - underlying_price) + premium - max(S - strike, 0.0)

    grid = _grid(underlying_price)
    curve = _evaluate(fn, grid)
    summary = _curve_summary(curve, max_profit_bounded=True, max_loss_bounded=False)
    # Max profit: at S = K, pnl = (K - S0) + premium. Capped above K.
    summary["max_profit"] = round((strike - underlying_price) + premium, 4)
    # Max loss = unlimited downside (stock can go to 0): pnl_at_zero = -S0 + premium
    summary["max_loss_at_zero"] = round(-underlying_price + premium, 4)
    return {
        "strategy": "covered_call",
        "params": {"underlying_price": underlying_price, "strike": strike, "premium": premium},
        "payoff_curve": curve,
        "break_even": _find_break_evens(curve),
        **summary,
    }


def cash_secured_put(underlying_price: float, strike: float, premium: float) -> Dict[str, Any]:
    """Cash + short put. P/L = premium - max(K - S, 0). Capped at K (cash backed)."""
    def fn(S: float) -> float:
        return premium - max(strike - S, 0.0)

    grid = _grid(underlying_price)
    curve = _evaluate(fn, grid)
    return {
        "strategy": "cash_secured_put",
        "params": {"underlying_price": underlying_price, "strike": strike, "premium": premium},
        "payoff_curve": curve,
        "break_even": [round(strike - premium, 4)],
        "max_profit": round(premium, 4),
        "max_loss_at_zero": round(premium - strike, 4),  # if assigned at K, S→0
        "annualized_yield_static": None,  # caller computes given DTE
    }


def vertical_call_spread(strike_long: float, strike_short: float,
                          premium_long: float, premium_short: float,
                          underlying_price: float) -> Dict[str, Any]:
    """Bull call spread: long call K_long + short call K_short, K_long < K_short."""
    net_debit = premium_long - premium_short

    def fn(S: float) -> float:
        return (max(S - strike_long, 0) - premium_long) + (premium_short - max(S - strike_short, 0))

    grid = _grid(underlying_price)
    curve = _evaluate(fn, grid)
    return {
        "strategy": "vertical_call_spread",
        "params": {
            "strike_long": strike_long, "strike_short": strike_short,
            "premium_long": premium_long, "premium_short": premium_short,
            "net_debit": round(net_debit, 4),
        },
        "payoff_curve": curve,
        "break_even": [round(strike_long + net_debit, 4)],
        "max_profit": round((strike_short - strike_long) - net_debit, 4),
        "max_loss": round(-net_debit, 4),
    }


def vertical_put_spread(strike_long: float, strike_short: float,
                         premium_long: float, premium_short: float,
                         underlying_price: float) -> Dict[str, Any]:
    """Bear put spread: long put K_long + short put K_short, K_long > K_short."""
    net_debit = premium_long - premium_short

    def fn(S: float) -> float:
        return (max(strike_long - S, 0) - premium_long) + (premium_short - max(strike_short - S, 0))

    grid = _grid(underlying_price)
    curve = _evaluate(fn, grid)
    return {
        "strategy": "vertical_put_spread",
        "params": {
            "strike_long": strike_long, "strike_short": strike_short,
            "premium_long": premium_long, "premium_short": premium_short,
            "net_debit": round(net_debit, 4),
        },
        "payoff_curve": curve,
        "break_even": [round(strike_long - net_debit, 4)],
        "max_profit": round((strike_long - strike_short) - net_debit, 4),
        "max_loss": round(-net_debit, 4),
    }


def straddle(strike: float, premium_call: float, premium_put: float,
             underlying_price: float) -> Dict[str, Any]:
    """Long call + long put, same strike."""
    total_premium = premium_call + premium_put

    def fn(S: float) -> float:
        return (max(S - strike, 0) - premium_call) + (max(strike - S, 0) - premium_put)

    grid = _grid(underlying_price, width_pct=0.40)
    curve = _evaluate(fn, grid)
    return {
        "strategy": "straddle",
        "params": {
            "strike": strike, "premium_call": premium_call, "premium_put": premium_put,
            "total_premium": round(total_premium, 4),
        },
        "payoff_curve": curve,
        "break_even": [round(strike - total_premium, 4), round(strike + total_premium, 4)],
        "max_profit": None,  # unlimited upside
        "max_loss": round(-total_premium, 4),
    }


def strangle(strike_call: float, strike_put: float,
             premium_call: float, premium_put: float,
             underlying_price: float) -> Dict[str, Any]:
    """Long OTM call + long OTM put. K_call > underlying > K_put."""
    total_premium = premium_call + premium_put

    def fn(S: float) -> float:
        return (max(S - strike_call, 0) - premium_call) + (max(strike_put - S, 0) - premium_put)

    grid = _grid(underlying_price, width_pct=0.45)
    curve = _evaluate(fn, grid)
    return {
        "strategy": "strangle",
        "params": {
            "strike_call": strike_call, "strike_put": strike_put,
            "premium_call": premium_call, "premium_put": premium_put,
            "total_premium": round(total_premium, 4),
        },
        "payoff_curve": curve,
        "break_even": [round(strike_put - total_premium, 4), round(strike_call + total_premium, 4)],
        "max_profit": None,
        "max_loss": round(-total_premium, 4),
    }


def collar(underlying_price: float, strike_put: float, strike_call: float,
           premium_put: float, premium_call: float) -> Dict[str, Any]:
    """Long stock + long put K_put + short call K_call. K_put < S0 < K_call."""
    net_premium = premium_put - premium_call

    def fn(S: float) -> float:
        return (S - underlying_price) + (max(strike_put - S, 0) - premium_put) + (premium_call - max(S - strike_call, 0))

    grid = _grid(underlying_price)
    curve = _evaluate(fn, grid)
    return {
        "strategy": "collar",
        "params": {
            "underlying_price": underlying_price,
            "strike_put": strike_put, "strike_call": strike_call,
            "premium_put": premium_put, "premium_call": premium_call,
            "net_premium": round(net_premium, 4),
        },
        "payoff_curve": curve,
        "break_even": [round(underlying_price + net_premium, 4)],
        "max_profit": round((strike_call - underlying_price) - net_premium, 4),
        "max_loss": round((strike_put - underlying_price) - net_premium, 4),
    }


def iron_condor(strike_short_put: float, strike_long_put: float,
                strike_long_call: float, strike_short_call: float,
                premium_short_put: float, premium_long_put: float,
                premium_long_call: float, premium_short_call: float,
                underlying_price: float) -> Dict[str, Any]:
    """Short put K1 - long put K2 (K2 < K1) + long call K3 - short call K4 (K3 < K4).

    Net credit = (sp_premium - lp_premium) + (sc_premium - lc_premium)
    """
    net_credit = (premium_short_put - premium_long_put) + (premium_short_call - premium_long_call)

    def fn(S: float) -> float:
        return (
            premium_short_put - max(strike_short_put - S, 0)
            + max(strike_long_put - S, 0) - premium_long_put
            + max(S - strike_long_call, 0) - premium_long_call
            + premium_short_call - max(S - strike_short_call, 0)
        )

    grid = _grid(underlying_price, width_pct=0.35)
    curve = _evaluate(fn, grid)
    return {
        "strategy": "iron_condor",
        "params": {
            "K_short_put": strike_short_put, "K_long_put": strike_long_put,
            "K_long_call": strike_long_call, "K_short_call": strike_short_call,
            "net_credit": round(net_credit, 4),
        },
        "payoff_curve": curve,
        "break_even": [round(strike_short_put - net_credit, 4), round(strike_short_call + net_credit, 4)],
        "max_profit": round(net_credit, 4),
        "max_loss": round(
            -(max(strike_short_put - strike_long_put, strike_short_call - strike_long_call) - net_credit), 4
        ),
    }


STRATEGY_REGISTRY: Dict[str, Callable[..., Dict[str, Any]]] = {
    "covered_call": covered_call,
    "cash_secured_put": cash_secured_put,
    "vertical_call": vertical_call_spread,
    "vertical_put": vertical_put_spread,
    "straddle": straddle,
    "strangle": strangle,
    "collar": collar,
    "iron_condor": iron_condor,
}
