# -*- coding: utf-8 -*-
"""Financial rigor — exact Decimal verification + fabrication checks.

Ported from xbtlin/ai-berkshire ``tools/financial_rigor.py`` (MIT) and reshaped
to this repo's data-layer contract: pure functions that return dicts (no prints),
so the calling agent reads structured numbers instead of parsing console text.

Why it exists: an LLM doing market-cap / valuation arithmetic in its head drifts
(float error, unit mix-ups, stale share counts). These helpers do the math in
exact ``Decimal`` and flag deviations, so a verdict rests on audited numbers.

Zero external dependencies (stdlib ``decimal`` / ``math`` only). Handlers never raise.
"""

from __future__ import annotations

import math
from decimal import Decimal, Context, ROUND_HALF_EVEN
from typing import Any, Dict, List, Optional

# 28-digit exact context, banker's rounding — no floating-point drift.
_CTX = Context(prec=28, rounding=ROUND_HALF_EVEN)


def _d(value: Any) -> Decimal:
    """Any numeric → exact Decimal (via str to dodge float traps)."""
    if isinstance(value, Decimal):
        return value
    return Decimal(str(value))


def _dev_pct(calc: Decimal, ref: Decimal) -> Optional[float]:
    """Signed-magnitude % deviation of ``calc`` from ``ref``; None if ref == 0."""
    if ref == 0:
        return None
    return abs(float(calc - ref) / float(ref)) * 100


# ---------------------------------------------------------------------------
# 1. Market cap = price × shares vs reported
# ---------------------------------------------------------------------------

def verify_market_cap(price: float, shares: float, reported: float,
                      currency: str = "") -> Dict[str, Any]:
    calc = _CTX.multiply(_d(price), _d(shares))
    dev = _dev_pct(calc, _d(reported))
    flags: List[str] = []
    if dev is None:
        ok = False
        flags.append("报告市值为 0，无法比较")
    elif dev > 5:
        ok = False
        flags.append(f"偏差 {dev:.1f}% > 5%：核对股本是否最新（回购/增发）、单位是否一致、股价是否最新")
    elif dev > 1:
        ok = True
        flags.append(f"偏差 {dev:.1f}% 在可接受范围（股价波动 / 股本微调）")
    else:
        ok = True
    return {
        "metric": "market_cap",
        "ok": ok,
        "currency": currency,
        "calculated": float(calc),
        "reported": float(reported),
        "deviation_pct": dev,
        "flags": flags,
    }


# ---------------------------------------------------------------------------
# 2. Valuation ratios from raw per-share inputs
# ---------------------------------------------------------------------------

def verify_valuation(price: float, eps: Optional[float] = None,
                     bvps: Optional[float] = None,
                     fcf_per_share: Optional[float] = None,
                     dividend: Optional[float] = None,
                     revenue_per_share: Optional[float] = None) -> Dict[str, Any]:
    p = _d(price)
    out: Dict[str, Any] = {}

    if eps is not None and _d(eps) != 0:
        e = _d(eps)
        out["pe"] = float(_CTX.divide(p, e))
        out["earnings_yield_pct"] = float(_CTX.divide(e, p) * 100)
    if bvps is not None and _d(bvps) != 0:
        b = _d(bvps)
        out["pb"] = float(_CTX.divide(p, b))
        if eps is not None and _d(eps) != 0:
            out["roe_pct"] = float(_CTX.divide(_d(eps), b) * 100)
    if fcf_per_share is not None and _d(fcf_per_share) != 0:
        f = _d(fcf_per_share)
        out["p_fcf"] = float(_CTX.divide(p, f))
        out["fcf_yield_pct"] = float(_CTX.divide(f, p) * 100)
    if dividend is not None and p != 0:
        out["dividend_yield_pct"] = float(_CTX.divide(_d(dividend), p) * 100)
    if revenue_per_share is not None and _d(revenue_per_share) != 0:
        out["ps"] = float(_CTX.divide(p, _d(revenue_per_share)))

    return {"metric": "valuation", "ok": bool(out), "price": float(p), "ratios": out}


# ---------------------------------------------------------------------------
# 3. Cross-source validation (median reference, tolerance flag)
# ---------------------------------------------------------------------------

def cross_validate(field: str, source_values: Dict[str, float], unit: str = "",
                   tolerance_pct: float = 2.0) -> Dict[str, Any]:
    if not source_values:
        return {"metric": "cross_validate", "field": field, "ok": False,
                "flags": ["无数据来源"], "sources": {}}

    vals = sorted(float(v) for v in source_values.values())
    n = len(vals)
    median = vals[n // 2] if n % 2 else (vals[n // 2 - 1] + vals[n // 2]) / 2

    sources: Dict[str, Any] = {}
    all_ok = True
    for src, raw in source_values.items():
        dev = abs(float(raw) - median) / median * 100 if median != 0 else None
        ok = dev is not None and dev <= tolerance_pct
        all_ok = all_ok and ok
        sources[src] = {"value": float(raw), "deviation_pct": dev, "ok": ok}

    flags: List[str] = []
    if not all_ok:
        flags.append(f"存在来源偏差 > {tolerance_pct}%，优先采用公司年报 / 交易所数据")
    return {
        "metric": "cross_validate",
        "field": field,
        "unit": unit,
        "ok": all_ok,
        "consensus": median,  # median as weighted-consensus reference
        "sources": sources,
        "flags": flags,
    }


# ---------------------------------------------------------------------------
# 4. Benford's Law leading-digit check (fabrication smell test)
# ---------------------------------------------------------------------------

_BENFORD = {d: math.log10(1 + 1 / d) for d in range(1, 10)}


def _leading_digit(v: float) -> Optional[int]:
    """First significant digit. String-based — ``int(10**frac)`` truncates exact
    powers wrong (10**log10(5) == 4.999... → 4), so read the mantissa instead."""
    v = abs(float(v))
    if v == 0 or v != v or v == float("inf"):  # zero / NaN / inf
        return None
    return int(f"{v:e}"[0])  # "5.000000e+02" → '5'


def benford_check(values: List[float]) -> Dict[str, Any]:
    digits = [d for d in (_leading_digit(v) for v in values) if d and 1 <= d <= 9]

    n = len(digits)
    if n < 50:
        return {"metric": "benford", "ok": None, "sample_size": n,
                "flags": [f"样本量 {n} < 50，Benford 分析不可靠"]}

    counts = {d: digits.count(d) for d in range(1, 10)}
    observed = {d: counts[d] / n for d in range(1, 10)}
    mad = sum(abs(observed[d] - _BENFORD[d]) for d in range(1, 10)) / 9
    chi2 = sum((counts[d] - _BENFORD[d] * n) ** 2 / (_BENFORD[d] * n) for d in range(1, 10))

    if mad < 0.006:
        conformity = "Close (高度符合)"
    elif mad < 0.012:
        conformity = "Acceptable (可接受)"
    elif mad < 0.015:
        conformity = "Marginally Acceptable (边缘)"
    else:
        conformity = "Nonconforming (不符合)"

    is_ok = mad < 0.015
    flags: List[str] = []
    if not is_ok:
        flags.append("首位数字分布异常，可能存在人为调整（不符合不等于造假，但值得深挖）")
    return {
        "metric": "benford",
        "ok": is_ok,
        "sample_size": n,
        "mad": mad,
        "chi2": chi2,
        "conformity": conformity,
        "observed": observed,
        "expected": _BENFORD,
        "flags": flags,
    }


# ---------------------------------------------------------------------------
# 5. Three-scenario target price (exact compounding)
# ---------------------------------------------------------------------------

def three_scenario(price: float, eps: float,
                   growth: List[float], pe: List[float],
                   years: int = 3, currency: str = "") -> Dict[str, Any]:
    p = _d(price)
    e = _d(eps)
    names = ["bull", "base", "bear"]
    scenarios = {}
    for name, g_raw, pe_raw in zip(names, growth, pe):
        g = _d(g_raw)
        future_eps = e
        for _ in range(years):
            future_eps = _CTX.multiply(future_eps, _CTX.add(Decimal("1"), g))
        target = _CTX.multiply(future_eps, _d(pe_raw))
        scenarios[name] = {
            "growth": float(g),
            "target_pe": float(_d(pe_raw)),
            "future_eps": float(future_eps),
            "target_price": float(target),
            "change_pct": float(target - p) / float(p) * 100 if p != 0 else None,
        }
    return {"metric": "three_scenario", "ok": True, "price": float(p),
            "eps": float(e), "years": years, "currency": currency,
            "scenarios": scenarios}


if __name__ == "__main__":  # ponytail: self-check, runs as `python -m src.agent.tools.rigor_tools`
    # Exact market cap: 510 × 9.11e9 = 4.6461e12, ~0.13% off a 4.65e12 report.
    mc = verify_market_cap(510, 9.11e9, 4.65e12, "HKD")
    assert mc["ok"] and mc["deviation_pct"] < 1, mc
    # PE = 510 / 23.5 ≈ 21.70 (float would give 21.7021...; Decimal is exact-rounded).
    val = verify_valuation(510, eps=23.5, bvps=120)
    assert abs(val["ratios"]["pe"] - 21.7021) < 0.001, val
    # Cross-validate: one outlier at 2.7% should trip the 2% tolerance.
    cv = cross_validate("revenue", {"年报": 7518, "Yahoo": 7500, "Outlier": 7700})
    assert cv["ok"] is False and cv["consensus"] == 7518, cv
    # Benford: synthetic Benford-distributed set conforms.
    sample = [d * 10 ** k for d in range(1, 10)
              for k in range(round(_BENFORD[d] * 1000))]
    bf = benford_check([float(x) for x in sample])
    assert bf["ok"], bf
    # Three-scenario: base 8% for 3y on EPS 23.5 → 29.6 EPS.
    ts = three_scenario(510, 23.5, [0.15, 0.08, 0.0], [25, 20, 15])
    assert abs(ts["scenarios"]["base"]["future_eps"] - 29.605) < 0.01, ts
    print("rigor_tools self-check OK")
