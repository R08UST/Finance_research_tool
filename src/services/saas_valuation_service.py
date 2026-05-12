# -*- coding: utf-8 -*-
"""SaaS valuation compression math (pure functions).

Three core metrics:

- **EV/ARR**: enterprise value / annual recurring revenue. SaaS proxy:
  ARR ≈ last reported revenue × 4 if reported quarterly, or revenue TTM.
  No public company reports "ARR" verbatim except via earnings call commentary;
  this is a pragmatic approximation.
- **Rule of 40**: revenue_growth_pct + fcf_margin_pct (or operating_margin_pct).
  > 40 → 健康；30-40 → 合格；< 30 → 增长不足以补 burn。
- **Magic Number** (where data permits): ΔRevenue / S&M_spend — efficiency of
  sales spend. Often unavailable from yfinance.

Peer compression:
- Given a list of peer EV/ARR multiples, compute median + percentile of target.
- "Compression %" = (current_median - past_median) / past_median × 100
  (past_median needs to be passed in by caller; we don't time-series here).
"""

from __future__ import annotations

import statistics
from typing import Any, Dict, List, Optional


def compute_ev_arr(market_cap: float, total_debt: float, total_cash: float, revenue_ttm: float) -> Optional[float]:
    if revenue_ttm is None or revenue_ttm <= 0:
        return None
    ev = market_cap + (total_debt or 0) - (total_cash or 0)
    return ev / revenue_ttm


def compute_rule_of_40(revenue_growth_pct: Optional[float], fcf_margin_pct: Optional[float]) -> Optional[float]:
    if revenue_growth_pct is None and fcf_margin_pct is None:
        return None
    return (revenue_growth_pct or 0) + (fcf_margin_pct or 0)


def peer_compression_summary(
    target_ev_arr: Optional[float],
    peer_multiples: List[Optional[float]],
    peer_multiples_2y_ago: Optional[List[Optional[float]]] = None,
) -> Dict[str, Any]:
    """Return median + percentile of target in peer set; optional compression vs 2y ago."""
    clean = [m for m in peer_multiples if m is not None and m > 0]
    out: Dict[str, Any] = {
        "peer_count": len(clean),
        "peer_median_ev_arr_current": statistics.median(clean) if clean else None,
        "peer_p25_ev_arr_current": _percentile(clean, 0.25),
        "peer_p75_ev_arr_current": _percentile(clean, 0.75),
    }

    if target_ev_arr is not None and clean:
        # Percentile rank of target within peer set
        below = sum(1 for m in clean if m < target_ev_arr)
        out["target_percentile"] = round(below / len(clean) * 100, 1)
        out["target_vs_median_pct"] = round((target_ev_arr / out["peer_median_ev_arr_current"] - 1) * 100, 1) if out["peer_median_ev_arr_current"] else None

    if peer_multiples_2y_ago:
        clean_past = [m for m in peer_multiples_2y_ago if m is not None and m > 0]
        if clean_past:
            past_median = statistics.median(clean_past)
            out["peer_median_ev_arr_2y_ago"] = past_median
            if out.get("peer_median_ev_arr_current"):
                out["compression_pct"] = round(
                    (out["peer_median_ev_arr_current"] / past_median - 1) * 100, 1
                )

    return out


def _percentile(data: List[float], p: float) -> Optional[float]:
    if not data:
        return None
    s = sorted(data)
    idx = int(p * (len(s) - 1))
    return s[idx]
