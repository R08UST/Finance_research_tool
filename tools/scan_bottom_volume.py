"""Backtest the 'bottom_volume' rule (strategies/bottom_volume.yaml) on price history.

Quantified entry conditions on candidate day T:
  1. Decline:  max(close[T-20..T-1]) -> min(close[T-20..T]) drawdown >= 15%
  2. Volume :  vol[T] >= 3.0 * mean(vol[T-5..T-1])
               AND mean(vol[T-5..T-1]) <= 0.8 * mean(vol[T-20..T-6])  (prior contraction)
  3. Green  :  close[T] > open[T]
               AND low[T] >= 0.99 * min(low[T-5..T-1])  (held the recent low)
After a trigger, sleep COOLDOWN_DAYS days before allowing another trigger.

For each trigger, evaluate forward window of FORWARD_DAYS bars:
  - forward_return = close[T+N]/close[T] - 1
  - max_gain / max_drawdown during hold
"""
from __future__ import annotations

import argparse
import json
import logging
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from data_provider import DataFetcherManager  # noqa: E402

LOG = logging.getLogger("scan_bottom_volume")

LOOKBACK_DAYS = 20
DECLINE_THRESHOLD = 0.15
VOL_SPIKE_MULT = 3.0
PRIOR_CONTRACTION_MULT = 0.8
HOLD_LOW_TOLERANCE = 0.99
COOLDOWN_DAYS = 5
FORWARD_DAYS = 30


def simulate_trade(forward: pd.DataFrame, entry: float, stop_loss: float,
                   take_profit: float, cost_per_side: float) -> Dict[str, Any]:
    """Walk forward bars day-by-day applying SL/TP/time-stop with conservative gap handling.

    SL/TP given as signed fractions, e.g. stop_loss=-0.08, take_profit=0.20.
    cost_per_side applied to entry and exit (e.g. 0.001 = 0.1% each).
    Conservative rules:
      - Same-day SL+TP both hit -> assume SL fired first (worst case).
      - Gap-down through SL -> exit at open (slippage-realistic).
      - Gap-up through TP   -> exit at open (capped, no fantasy fills above gap).
    """
    sl_price = entry * (1 + stop_loss)
    tp_price = entry * (1 + take_profit)
    exit_price = None
    exit_reason = "time_stop"
    exit_day = len(forward)

    for i in range(len(forward)):
        bar = forward.iloc[i]
        o, h, l = float(bar["open"]), float(bar["high"]), float(bar["low"])
        sl_hit = l <= sl_price
        tp_hit = h >= tp_price
        if sl_hit and tp_hit:
            exit_price = o if o <= sl_price else sl_price
            exit_reason = "stop_loss"
            exit_day = i + 1
            break
        if sl_hit:
            exit_price = o if o <= sl_price else sl_price
            exit_reason = "stop_loss"
            exit_day = i + 1
            break
        if tp_hit:
            exit_price = o if o >= tp_price else tp_price
            exit_reason = "take_profit"
            exit_day = i + 1
            break
    if exit_price is None:
        exit_price = float(forward.iloc[-1]["close"])

    gross_return = exit_price / entry - 1.0
    net_return = (exit_price / entry) * (1 - cost_per_side) ** 2 - 1.0
    return {
        "exit_price": round(exit_price, 4),
        "exit_reason": exit_reason,
        "exit_day": exit_day,
        "gross_return": round(gross_return, 4),
        "net_return": round(net_return, 4),
    }


def fetch_history(code: str, days: int = 1500) -> pd.DataFrame:
    mgr = DataFetcherManager()
    df, source = mgr.get_daily_data(stock_code=code, days=days)
    if df is None or df.empty:
        raise RuntimeError(f"no data for {code}")
    df = df.copy()
    df["date"] = pd.to_datetime(df["date"])
    df = df.sort_values("date").reset_index(drop=True)
    LOG.info("fetched %s rows for %s via %s (range %s -> %s)",
             len(df), code, source, df["date"].iloc[0].date(), df["date"].iloc[-1].date())
    return df


def scan_triggers(df: pd.DataFrame, *, stop_loss: float, take_profit: float,
                  cost_per_side: float) -> tuple[List[Dict[str, Any]], Dict[str, int]]:
    triggers: List[Dict[str, Any]] = []
    cooldown_until = -1
    diag = {"checked": 0, "pass_decline": 0, "pass_vol_spike": 0,
            "pass_prior_contract": 0, "pass_green": 0, "pass_hold_low": 0,
            "pass_all": 0, "skipped_no_forward": 0}

    n = len(df)
    if n < LOOKBACK_DAYS + FORWARD_DAYS + 5:
        LOG.warning("not enough rows: %s", n)
        return triggers, diag

    for t in range(LOOKBACK_DAYS, n):
        if t < cooldown_until:
            continue
        diag["checked"] += 1

        win = df.iloc[t - LOOKBACK_DAYS : t + 1]
        prev = df.iloc[t - LOOKBACK_DAYS : t]
        recent5 = df.iloc[t - 5 : t]
        prior15 = df.iloc[t - LOOKBACK_DAYS : t - 5]

        if len(recent5) < 5 or len(prior15) < 5:
            continue

        prior_peak = float(prev["close"].max())
        trough = float(win["low"].min())
        if prior_peak <= 0:
            continue
        decline = (prior_peak - trough) / prior_peak
        if decline < DECLINE_THRESHOLD:
            continue
        diag["pass_decline"] += 1

        avg5 = float(recent5["volume"].mean())
        avg_prior = float(prior15["volume"].mean())
        vol_t = float(df.iloc[t]["volume"])
        if avg5 <= 0 or avg_prior <= 0 or vol_t <= 0:
            continue
        if vol_t < VOL_SPIKE_MULT * avg5:
            continue
        diag["pass_vol_spike"] += 1
        if avg5 > PRIOR_CONTRACTION_MULT * avg_prior:
            continue
        diag["pass_prior_contract"] += 1

        row = df.iloc[t]
        close_t = float(row["close"])
        open_t = float(row["open"])
        low_t = float(row["low"])
        recent5_low = float(recent5["low"].min())
        if close_t <= open_t:
            continue
        diag["pass_green"] += 1
        if low_t < HOLD_LOW_TOLERANCE * recent5_low:
            continue
        diag["pass_hold_low"] += 1

        fwd_end = t + FORWARD_DAYS
        if fwd_end >= n:
            diag["skipped_no_forward"] += 1
            continue
        forward = df.iloc[t + 1 : fwd_end + 1]
        end_close = float(forward["close"].iloc[-1])
        max_high = float(forward["high"].max())
        min_low = float(forward["low"].min())
        fwd_return = end_close / close_t - 1.0
        max_gain = max_high / close_t - 1.0
        max_dd = min_low / close_t - 1.0

        sim = simulate_trade(forward, close_t, stop_loss, take_profit, cost_per_side)
        triggers.append({
            "trigger_date": str(row["date"].date()),
            "trigger_close": round(close_t, 4),
            "decline_before": round(decline, 4),
            "vol_mult_5d": round(vol_t / avg5, 2),
            "vol_5d_vs_prior15": round(avg5 / avg_prior, 2),
            "fwd_return_30d": round(fwd_return, 4),
            "max_gain_30d": round(max_gain, 4),
            "max_drawdown_30d": round(max_dd, 4),
            **sim,
        })
        diag["pass_all"] += 1
        cooldown_until = t + COOLDOWN_DAYS

    return triggers, diag


def aggregate(triggers: List[Dict[str, Any]]) -> Dict[str, Any]:
    if not triggers:
        return {"n": 0}
    # Naive forward 30-day stats (no SL/TP)
    rets = [r["fwd_return_30d"] for r in triggers]
    wins = [r for r in rets if r > 0]
    losses = [r for r in rets if r <= 0]
    pf = (sum(wins) / abs(sum(losses))) if losses and sum(losses) != 0 else (float("inf") if wins else 0.0)

    # Net stats with SL/TP/cost
    net_rets = [r["net_return"] for r in triggers]
    net_wins = [r for r in net_rets if r > 0]
    net_losses = [r for r in net_rets if r <= 0]
    net_pf = (sum(net_wins) / abs(sum(net_losses))) if net_losses and sum(net_losses) != 0 else (float("inf") if net_wins else 0.0)

    # Exit reason breakdown
    reasons: Dict[str, int] = {}
    for r in triggers:
        reasons[r["exit_reason"]] = reasons.get(r["exit_reason"], 0) + 1
    avg_exit_day = sum(r["exit_day"] for r in triggers) / len(triggers)

    return {
        "n": len(triggers),
        # naive (hold-30d) baseline
        "naive_win_rate": round(len(wins) / len(triggers), 4),
        "naive_avg_return": round(sum(rets) / len(rets), 4),
        "naive_profit_factor": round(pf, 2) if pf != float("inf") else None,
        # with SL/TP/cost
        "net_win_rate": round(len(net_wins) / len(triggers), 4),
        "net_avg_return": round(sum(net_rets) / len(net_rets), 4),
        "net_avg_win": round(sum(net_wins) / len(net_wins), 4) if net_wins else 0.0,
        "net_avg_loss": round(sum(net_losses) / len(net_losses), 4) if net_losses else 0.0,
        "net_best": round(max(net_rets), 4),
        "net_worst": round(min(net_rets), 4),
        "net_profit_factor": round(net_pf, 2) if net_pf != float("inf") else None,
        # exit behavior
        "exit_reasons": reasons,
        "avg_exit_day": round(avg_exit_day, 1),
    }


def run(codes: List[str], days: int, *, stop_loss: float, take_profit: float,
        cost_per_side: float) -> Dict[str, Any]:
    out: Dict[str, Any] = {
        "params": {"stop_loss": stop_loss, "take_profit": take_profit,
                   "cost_per_side": cost_per_side, "forward_days": FORWARD_DAYS},
        "codes": {},
    }
    for code in codes:
        try:
            df = fetch_history(code, days=days)
            triggers, diag = scan_triggers(df, stop_loss=stop_loss,
                                           take_profit=take_profit,
                                           cost_per_side=cost_per_side)
            out["codes"][code] = {
                "history_span": f"{df['date'].iloc[0].date()} -> {df['date'].iloc[-1].date()}",
                "history_rows": len(df),
                "diagnostics": diag,
                "summary": aggregate(triggers),
                "triggers": triggers,
            }
        except Exception as exc:
            LOG.exception("scan failed for %s", code)
            out["codes"][code] = {"error": str(exc)}
    return out


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--codes", required=True, help="comma-separated list, e.g. 689009,603529,hk01585,NIU")
    parser.add_argument("--days", type=int, default=1500, help="history depth in calendar days (default ~6yr)")
    parser.add_argument("--stop-loss", type=float, default=-0.08, help="signed fraction, e.g. -0.08 = -8%")
    parser.add_argument("--take-profit", type=float, default=0.20, help="signed fraction, e.g. 0.20 = +20%")
    parser.add_argument("--cost", type=float, default=0.001, help="per-side cost fraction (commission+tax+slippage)")
    parser.add_argument("--verbose", action="store_true")
    args = parser.parse_args()

    logging.basicConfig(
        level=logging.INFO if args.verbose else logging.WARNING,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
        stream=sys.stderr,
    )

    codes = [c.strip() for c in args.codes.split(",") if c.strip()]
    result = run(codes, days=args.days, stop_loss=args.stop_loss,
                 take_profit=args.take_profit, cost_per_side=args.cost)
    json.dump(result, sys.stdout, ensure_ascii=False, indent=2, default=str)
    sys.stdout.write("\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
