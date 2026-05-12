# -*- coding: utf-8 -*-
"""Valuation math service.

Pure functions; no I/O. The tool handler (`valuation_tools.py`) is responsible
for fetching the inputs (FCF, WACC default, consensus EPS, industry PE/PB) and
calling these functions to produce numeric scenarios.

Three methods:

- ``dcf_scenarios(fcf_ttm, growth_5y, terminal_g, wacc, shares_outstanding)``
- ``relative_valuation(consensus_eps, peer_median_pe, current_bps_per_share, peer_median_pb)``
- ``sotp_triangulate(segments)`` — accepts hand-curated segment list; returns sum
  + per-segment breakdown. If only one segment, returns "single-segment" info.

All scenarios are bracketed (bear / base / bull) by ±200 bps WACC and ±500 bps
growth perturbations on the base case.
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional


def _safe_div(a: Optional[float], b: Optional[float]) -> Optional[float]:
    if a is None or b is None or b == 0:
        return None
    return a / b


def dcf_two_stage(
    fcf_ttm: float,
    growth_5y: float,
    terminal_g: float,
    wacc: float,
    explicit_years: int = 5,
) -> float:
    """Two-stage DCF — explicit 5y growth + perpetual terminal.

    Returns enterprise value (NOT per share). Caller divides by shares.

    Math:
        PV(explicit) = sum_{t=1..5} FCF_t / (1+WACC)^t
            where FCF_t = FCF_TTM * (1 + g)^t
        PV(terminal) = FCF_5 * (1 + g_T) / (WACC - g_T) / (1+WACC)^5
        EV = PV(explicit) + PV(terminal)
    """
    if wacc <= terminal_g:
        # Avoid divide-by-zero / negative; bump terminal_g down
        terminal_g = max(0.0, wacc - 0.01)

    pv_explicit = 0.0
    fcf_t = fcf_ttm
    for t in range(1, explicit_years + 1):
        fcf_t = fcf_t * (1 + growth_5y)
        pv_explicit += fcf_t / ((1 + wacc) ** t)

    terminal_value = fcf_t * (1 + terminal_g) / (wacc - terminal_g)
    pv_terminal = terminal_value / ((1 + wacc) ** explicit_years)
    return pv_explicit + pv_terminal


def dcf_scenarios(
    fcf_ttm: Optional[float],
    growth_5y: float = 0.08,
    terminal_g: float = 0.025,
    wacc: float = 0.09,
    shares_outstanding: Optional[float] = None,
    net_cash: float = 0.0,
) -> Dict[str, Any]:
    """Return DCF scenarios as a dict shaped::

        {
          "inputs": {...},
          "scenarios": {
              "bear": {"ev": ..., "equity_value": ..., "per_share": ...},
              "base": {...},
              "bull": {...}
          }
        }

    Returns ``{"info": "insufficient inputs"}`` if any required input is missing.
    """
    if fcf_ttm is None or fcf_ttm <= 0:
        return {"info": "insufficient inputs: fcf_ttm missing or non-positive"}

    inputs = {
        "fcf_ttm": fcf_ttm,
        "growth_5y_base": growth_5y,
        "terminal_g": terminal_g,
        "wacc_base": wacc,
        "shares_outstanding": shares_outstanding,
        "net_cash": net_cash,
    }

    scenarios: Dict[str, Dict[str, Any]] = {}
    # Bear: lower growth, higher WACC
    # Base: as given
    # Bull: higher growth, lower WACC
    perturb = [
        ("bear", growth_5y - 0.05, wacc + 0.02),
        ("base", growth_5y, wacc),
        ("bull", growth_5y + 0.05, wacc - 0.02),
    ]
    for label, g, w in perturb:
        ev = dcf_two_stage(fcf_ttm, max(-0.05, g), terminal_g, max(0.04, w))
        equity_value = ev + net_cash
        per_share = _safe_div(equity_value, shares_outstanding) if shares_outstanding else None
        scenarios[label] = {
            "ev": ev,
            "equity_value": equity_value,
            "per_share": per_share,
            "growth_5y_used": max(-0.05, g),
            "wacc_used": max(0.04, w),
        }

    return {"inputs": inputs, "scenarios": scenarios}


def relative_valuation(
    consensus_eps_fwd: Optional[float],
    current_pe: Optional[float],
    peer_median_pe: Optional[float],
    book_value_per_share: Optional[float] = None,
    current_pb: Optional[float] = None,
    peer_median_pb: Optional[float] = None,
    peer_universe: Optional[List[str]] = None,
) -> Dict[str, Any]:
    """Compute implied price under peer-median PE and PB."""
    out: Dict[str, Any] = {
        "peer_universe": peer_universe or [],
        "current_pe": current_pe,
        "peer_median_pe": peer_median_pe,
        "current_pb": current_pb,
        "peer_median_pb": peer_median_pb,
    }

    if consensus_eps_fwd is not None and peer_median_pe:
        out["implied_price_pe"] = consensus_eps_fwd * peer_median_pe
        if current_pe:
            out["pe_premium_pct"] = (current_pe / peer_median_pe - 1) * 100
    else:
        out["implied_price_pe"] = None

    if book_value_per_share is not None and peer_median_pb:
        out["implied_price_pb"] = book_value_per_share * peer_median_pb
        if current_pb:
            out["pb_premium_pct"] = (current_pb / peer_median_pb - 1) * 100
    else:
        out["implied_price_pb"] = None

    if out["implied_price_pe"] is None and out["implied_price_pb"] is None:
        return {"info": "insufficient peer/consensus inputs for relative valuation"}

    return out


def sotp_triangulate(segments: Optional[List[Dict[str, Any]]]) -> Dict[str, Any]:
    """SOTP — sum each segment value and return breakdown.

    Each segment dict shape::

        {"name": "...", "method": "PE|EV/EBITDA|book", "value": float, "note": "..."}

    For most stocks SOTP isn't applicable (single-segment), returns info slot.
    """
    if not segments:
        return {
            "info": "SOTP not applicable: no segments provided (single-segment business or data unavailable)",
        }

    total = 0.0
    breakdown: List[Dict[str, Any]] = []
    for seg in segments:
        value = seg.get("value")
        if value is None:
            continue
        try:
            value = float(value)
        except (TypeError, ValueError):
            continue
        total += value
        breakdown.append({
            "name": seg.get("name") or "unknown",
            "method": seg.get("method"),
            "value": value,
            "note": seg.get("note"),
        })

    if not breakdown:
        return {"info": "SOTP: no valid segment values"}

    return {
        "total_value": total,
        "segments": breakdown,
        "weight_breakdown": [
            {"name": s["name"], "weight_pct": (s["value"] / total) * 100 if total else 0}
            for s in breakdown
        ],
    }
