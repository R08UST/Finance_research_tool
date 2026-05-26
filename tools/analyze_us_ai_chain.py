"""One-shot AI value-chain rotation analysis.

Pulls ~6 months daily prices from yfinance, computes cross-sectional
relative strength across AI capex sub-sectors, classifies rotation phase.

Does NOT write to stock_daily — runs entirely in memory.
"""
from __future__ import annotations

import sys
import warnings
from datetime import date, timedelta

import numpy as np
import pandas as pd
import yfinance as yf

warnings.filterwarnings("ignore")

CHAIN: dict[str, list[str]] = {
    "1_GPU/ASIC":        ["NVDA", "AMD", "AVGO", "MRVL"],
    "2_CPU":             ["INTC", "ARM"],
    "3_Memory":          ["MU", "WDC", "STX", "SNDK"],
    "4_WFE":             ["ASML", "AMAT", "LRCX", "KLAC"],
    "5_Optics/Network":  ["ANET", "CIEN", "LITE", "COHR", "AAOI", "GLW"],
    "6_CPO/Photonics":   ["HIMX", "IPGP"],
    "7_Timing":          ["SITM"],
    "8_Power/Cooling":   ["VRT", "ETN", "GEV", "EMR"],
    "9_Nuclear":         ["CEG", "VST", "SMR", "OKLO", "NNE"],
    "A_Hyperscaler":     ["MSFT", "GOOGL", "META", "AMZN", "ORCL"],
    "B_NeoCloud":        ["IREN", "CIFR", "WULF", "CORZ", "NBIS", "APLD"],
    "C_Materials":       ["MP", "FCX", "AA"],
    "D_Defense/Space":   ["KTOS", "AVAV", "LMT", "RKLB", "ASTS"],
    "E_Robotics":        ["TSLA", "SYM", "PATH"],
}
BENCH = ["SPY", "QQQ", "SMH", "XLK"]


def fetch() -> pd.DataFrame:
    tickers = sorted({t for arr in CHAIN.values() for t in arr} | set(BENCH))
    end = date.today()
    start = end - timedelta(days=200)
    print(f"[fetch] {len(tickers)} tickers, {start} -> {end}", file=sys.stderr)
    df = yf.download(
        tickers, start=start.isoformat(), end=end.isoformat(),
        auto_adjust=True, progress=False, threads=True, group_by="ticker",
    )
    if isinstance(df.columns, pd.MultiIndex):
        close = df.xs("Close", axis=1, level=1)
    else:
        close = df["Close"].to_frame(tickers[0])
    close = close.dropna(how="all").ffill(limit=2)
    print(f"[fetch] got {close.shape[0]} bars x {close.shape[1]} tickers", file=sys.stderr)
    return close


def returns(close: pd.DataFrame) -> pd.DataFrame:
    last = close.iloc[-1]
    out = pd.DataFrame(index=close.columns)
    for label, n in [("r5", 5), ("r21", 21), ("r63", 63), ("r126", 126)]:
        if len(close) > n:
            out[label] = (last / close.iloc[-1 - n] - 1) * 100
    out["vol21"] = close.pct_change().tail(21).std() * np.sqrt(252) * 100
    return out


def classify(r: pd.DataFrame) -> pd.DataFrame:
    universe = [t for arr in CHAIN.values() for t in arr]
    u = r.loc[r.index.intersection(universe)].copy()
    for c in ("r5", "r21", "r63", "r126"):
        if c in u:
            u[f"{c}_rk"] = u[c].rank(pct=True) * 100
    return u


def sector_table(u: pd.DataFrame) -> pd.DataFrame:
    rows = []
    for grp, tickers in CHAIN.items():
        sub = u.loc[u.index.intersection(tickers)]
        if sub.empty:
            continue
        rows.append({
            "sector": grp,
            "n": len(sub),
            "med_r21": sub["r21"].median(),
            "med_r63": sub["r63"].median(),
            "med_r126": sub["r126"].median() if "r126" in sub else np.nan,
            "med_r5": sub["r5"].median(),
            "med_rk21": sub["r21_rk"].median(),
            "top_decile_n": int((sub["r21_rk"] >= 90).sum()),
            "accel_5_vs_21": sub["r5_rk"].median() - sub["r21_rk"].median(),
        })
    return pd.DataFrame(rows).sort_values("med_rk21", ascending=False)


def phase(row) -> str:
    rk21 = row["med_rk21"]
    accel = row["accel_5_vs_21"]
    if rk21 >= 75 and accel <= 0:
        return "LATE  (consensus, may distribute)"
    if rk21 >= 75 and accel > 0:
        return "EXTEND (still accelerating)"
    if 50 <= rk21 < 75 and accel >= 5:
        return "INFLECT (rotation candidate)"
    if 30 <= rk21 < 50 and accel >= 10:
        return "EARLY  (turning up)"
    if rk21 < 30 and accel < 0:
        return "LAGGARD"
    if rk21 < 50:
        return "WEAK"
    return "NEUTRAL"


def main():
    close = fetch()
    r = returns(close)

    print("\n=== BENCHMARKS (6M ret %) ===")
    bench = r.loc[r.index.intersection(BENCH)].sort_values("r126", ascending=False)
    print(bench[["r5", "r21", "r63", "r126", "vol21"]].round(1).to_string())

    u = classify(r)
    sect = sector_table(u)
    sect["phase"] = sect.apply(phase, axis=1)

    print("\n=== AI CHAIN SUB-SECTOR TABLE (sorted by 21d cross-sectional rank) ===")
    print(sect.round(1).to_string(index=False))

    print("\n=== TOP 10 ABSOLUTE 63D MOMENTUM (individual names) ===")
    top = u.sort_values("r63", ascending=False).head(10)
    print(top[["r5", "r21", "r63", "r126", "r21_rk", "vol21"]].round(1).to_string())

    print("\n=== TOP 10 SHORT-TERM ACCELERATING (5d_rank - 21d_rank, gating r21_rk>=40) ===")
    cand = u[u["r21_rk"] >= 40].copy()
    cand["accel"] = cand["r5_rk"] - cand["r21_rk"]
    print(cand.sort_values("accel", ascending=False).head(10)[
        ["r5", "r21", "r63", "r5_rk", "r21_rk", "accel"]
    ].round(1).to_string())

    print("\n=== LAGGARDS (potential mean-reversion / next rotation target) ===")
    lag = u[u["r21_rk"] <= 30].sort_values("r21_rk").head(10)
    print(lag[["r5", "r21", "r63", "r126", "r21_rk"]].round(1).to_string())

    print("\nLATEST DATE:", close.index[-1].strftime("%Y-%m-%d"))


if __name__ == "__main__":
    main()
