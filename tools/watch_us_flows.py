#!/usr/bin/env python3
"""Weekly US institutional-positioning snapshot -> JSON on stdout.

Sources (all free, no API key):
- CFTC COT via Socrata (publicreporting.cftc.gov), released Friday 15:30 ET:
    * gold managed-money net position (Disaggregated Futures-Only)
    * E-mini S&P 500 asset-manager / leveraged-funds net (TFF Futures-Only)
- SPDR GLD holdings (tonnes) via akshare macro_cons_gold (daily)
- COMEX gold (GC) daily closes via akshare futures_foreign_hist

Each block fails independently and reports an "error" field instead of crashing,
so the downstream claude -p prompt can flag data credibility.
"""
import json
import sys

import requests

UA = {"User-Agent": "Mozilla/5.0 (watch_us_flows)"}
CFTC = "https://publicreporting.cftc.gov/resource"
# dataset ids: disaggregated futures-only / traders-in-financial-futures futures-only
DISAGG = "72hh-3qpy"
TFF = "gpe5-46if"


def pick(rec: dict, *subs):
    """First value whose key contains all substrings (case-insensitive)."""
    for k, v in rec.items():
        lk = k.lower()
        if all(s in lk for s in subs):
            return v
    return None


def num(x):
    try:
        return float(x)
    except (TypeError, ValueError):
        return None


def cftc_rows(dataset: str, market_like: str, weeks: int):
    url = f"{CFTC}/{dataset}.json"
    params = {
        "$where": f"market_and_exchange_names like '{market_like}%'",
        "$order": "report_date_as_yyyy_mm_dd DESC",
        "$limit": weeks,
    }
    r = requests.get(url, params=params, headers=UA, timeout=30)
    r.raise_for_status()
    return r.json()


def cot_gold(weeks=8):
    rows = cftc_rows(DISAGG, "GOLD - COMMODITY EXCHANGE", weeks)
    out = []
    for rec in rows:
        long_ = num(pick(rec, "m_money", "long"))
        short = num(pick(rec, "m_money", "short"))
        out.append({
            "date": str(pick(rec, "report_date"))[:10],
            "mm_long": long_,
            "mm_short": short,
            "mm_net": (long_ - short) if long_ is not None and short is not None else None,
            "open_interest": num(pick(rec, "open_interest")),
        })
    return out


def cot_es(weeks=8):
    rows = cftc_rows(TFF, "E-MINI S&P 500 - ", weeks)
    out = []
    for rec in rows:
        am_l, am_s = num(pick(rec, "asset_mgr", "long")), num(pick(rec, "asset_mgr", "short"))
        lv_l, lv_s = num(pick(rec, "lev_money", "long")), num(pick(rec, "lev_money", "short"))
        out.append({
            "date": str(pick(rec, "report_date"))[:10],
            "asset_mgr_net": (am_l - am_s) if am_l is not None and am_s is not None else None,
            "lev_funds_net": (lv_l - lv_s) if lv_l is not None and lv_s is not None else None,
            "open_interest": num(pick(rec, "open_interest")),
        })
    return out


def gld_holdings(rows=15):
    import akshare as ak
    df = ak.macro_cons_gold()
    df = df.tail(rows)
    recs = []
    for _, r in df.iterrows():
        rec = {str(k): (None if str(v) == "nan" else str(v)) for k, v in r.items()}
        recs.append(rec)
    return recs


def comex_gold(days=260):
    import akshare as ak
    df = ak.futures_foreign_hist(symbol="GC").tail(days)
    closes = [(str(r["date"])[:10], num(r["close"])) for _, r in df.iterrows()
              if num(r["close"]) is not None]
    if not closes:
        raise ValueError("no rows from futures_foreign_hist")
    last_d, last = closes[-1]
    hi_d, hi = max(closes, key=lambda t: t[1])
    def chg(n):
        return round((last / closes[-n - 1][1] - 1) * 100, 2) if len(closes) > n else None
    return {
        "date": last_d, "close": last,
        "chg_5d_pct": chg(5), "chg_20d_pct": chg(20),
        "high_52w": hi, "high_52w_date": hi_d,
        "drawdown_from_high_pct": round((last / hi - 1) * 100, 2),
        "recent_closes": [{"date": d, "close": c} for d, c in closes[-10:]],
    }


def main():
    out = {}
    for key, fn in [("cot_gold_mm", cot_gold), ("cot_es_tff", cot_es),
                    ("gld_holdings", gld_holdings), ("comex_gold", comex_gold)]:
        try:
            out[key] = fn()
        except Exception as e:  # ponytail: block-level catch — partial data beats no report
            out[key] = {"error": f"{type(e).__name__}: {e}"}
    json.dump(out, sys.stdout, ensure_ascii=False)


if __name__ == "__main__":
    main()
