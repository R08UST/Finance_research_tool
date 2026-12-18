# -*- coding: utf-8 -*-
"""Quality screen — 7 hard de-risk metrics that exclude non-first-rate companies.

Methodology ported from xbtlin/ai-berkshire `skills/quality-screen.md` (MIT) and
reshaped to this repo's data-layer contract: a *pure* scorer (`score_quality`)
plus thin network fetchers, so the math is unit-tested offline and the agent
writes the verdict.

Philosophy (unchanged from source): **宁可漏网不可误杀** — never kill a great
company by mistake, but exclude the clearly non-first-rate. 7 hard metrics + a
strategic-investment exemption. Each metric returns pass / fail / unknown; a
single failed hard metric is a strong exclude signal, not an auto-reject — the
agent reads `flags` and writes the call.

Data depth is graded A/B/C (see [[verify-data]] sibling for the same confidence
idea): the long-run metrics ideally want 10y of statements, but free sources
(yfinance ~4y annual, akshare abstract) rarely give that — so we score over the
years actually returned and grade confidence honestly instead of faking depth.

Handlers never raise; missing inputs surface as `unknown`, not fabricated passes.
"""

from __future__ import annotations

import logging
from typing import Any, Dict, List, Optional

logger = logging.getLogger(__name__)

# 7 hard thresholds — exclude if breached (from quality-screen.md).
THRESHOLDS = {
    "avg_roe": 8.0,            # 10y avg ROE < 8%  → 资本效率不足
    "cum_fcf": 0.0,           # 5y cumulative FCF < 0 → 利润是纸面富贵
    "interest_coverage": 2.0,  # EBIT/利息 < 2x → 偿债不安全 (banks/insurers exempt)
    "gross_margin": 15.0,     # 长期毛利率 < 15% → 无定价权
    "ocf_to_ni": 0.7,         # 5y 经营现金流/净利润 < 0.7 → 利润质量差
    "net_margin": 5.0,        # 长期净利率 < 5% → 抗风险弱
    "share_dilution": 20.0,   # 5y 股本膨胀 > 20% (非并购) → 稀释股东
}


def _avg(xs: List[float]) -> Optional[float]:
    xs = [x for x in xs if x is not None]
    return sum(xs) / len(xs) if xs else None


def _verdict(passed: Optional[bool], value, threshold, what: str) -> Dict[str, Any]:
    status = "unknown" if passed is None else ("pass" if passed else "fail")
    return {"status": status, "value": value, "threshold": threshold, "measures": what}


def score_quality(fin: Dict[str, Any]) -> Dict[str, Any]:
    """Pure scorer. ``fin`` is a normalized multi-year financials dict; any key
    may be missing → that metric is ``unknown``. Returns the 7 verdicts, the
    strategic-investment exemption, a confidence grade, and an overall summary.
    """
    is_financial = bool(fin.get("is_bank_or_insurer"))
    m: Dict[str, Any] = {}

    # 1. 10y avg ROE — 资本效率
    roe = fin.get("roe_series") or []
    avg_roe = _avg(roe)
    m["roe"] = _verdict(None if avg_roe is None else avg_roe >= THRESHOLDS["avg_roe"],
                        avg_roe, THRESHOLDS["avg_roe"], "资本效率：股东的钱能否跑赢机会成本")

    # 2. 5y cumulative FCF — 真金白银
    fcf = [x for x in (fin.get("fcf_series") or []) if x is not None]
    cum_fcf = sum(fcf) if fcf else None
    m["cum_fcf"] = _verdict(None if cum_fcf is None else cum_fcf >= THRESHOLDS["cum_fcf"],
                           cum_fcf, THRESHOLDS["cum_fcf"], "真金白银：利润是否纸面富贵")

    # 3. Interest coverage — 偿债安全 (banks/insurers exempt per source rule)
    ic = fin.get("interest_coverage")
    if is_financial:
        m["interest_coverage"] = _verdict(None, ic, THRESHOLDS["interest_coverage"],
                                          "偿债安全（银行/保险豁免第3条）")
        m["interest_coverage"]["status"] = "exempt"
    else:
        m["interest_coverage"] = _verdict(None if ic is None else ic >= THRESHOLDS["interest_coverage"],
                                         ic, THRESHOLDS["interest_coverage"], "偿债安全：还利息的能力")

    # 4. 长期毛利率 — 定价权
    gm = _avg(fin.get("gross_margin_series") or [])
    m["gross_margin"] = _verdict(None if gm is None else gm >= THRESHOLDS["gross_margin"],
                                gm, THRESHOLDS["gross_margin"], "定价权：产品是否差异化")

    # 5. OCF/NI — 利润质量
    ocf = [x for x in (fin.get("ocf_series") or []) if x is not None]
    ni = [x for x in (fin.get("ni_series") or []) if x is not None]
    ratio = (sum(ocf) / sum(ni)) if ocf and ni and sum(ni) != 0 else None
    m["ocf_to_ni"] = _verdict(None if ratio is None else ratio >= THRESHOLDS["ocf_to_ni"],
                             ratio, THRESHOLDS["ocf_to_ni"], "利润质量：利润能否收回现金")

    # 6. 长期净利率 — 抗风险
    nm = _avg(fin.get("net_margin_series") or [])
    m["net_margin"] = _verdict(None if nm is None else nm >= THRESHOLDS["net_margin"],
                              nm, THRESHOLDS["net_margin"], "抗风险：收入波动时利润是否归零")

    # 7. 股本膨胀 — 股东利益 (dilution > 20% fails; higher is worse → invert)
    s0, s1 = fin.get("shares_start"), fin.get("shares_end")
    dilution = ((s1 - s0) / s0 * 100) if s0 and s1 and s0 != 0 else None
    m["share_dilution"] = _verdict(None if dilution is None else dilution <= THRESHOLDS["share_dilution"],
                                  dilution, THRESHOLDS["share_dilution"],
                                  "股东利益：管理层是否稀释你的权益（并购除外）")

    # 豁免A 战略投入期：上市<10y + 毛利率>30% + 最近2年OCF为正 → 豁免第1条ROE
    recent_ocf = [x for x in ocf[:2]] if ocf else []
    exempt_a = (
        fin.get("ipo_years") is not None and fin["ipo_years"] < 10
        and gm is not None and gm > 30
        and len(recent_ocf) >= 1 and all(x > 0 for x in recent_ocf)
    )
    exemptions = []
    if exempt_a and m["roe"]["status"] == "fail":
        m["roe"]["status"] = "exempt"
        m["roe"]["exemption"] = "豁免A 战略投入期：上市<10y + 毛利率>30% + 近2年经营现金流为正"
        exemptions.append("豁免A applied to ROE")

    fails = [k for k, v in m.items() if v["status"] == "fail"]
    unknowns = [k for k, v in m.items() if v["status"] == "unknown"]

    # Confidence by data depth (deepest long-run series available).
    depth = max(len(roe), len(fin.get("net_margin_series") or []),
                len(fin.get("gross_margin_series") or []))
    if depth >= 8 and not unknowns:
        grade = "A"
    elif depth >= 4:
        grade = "B"
    else:
        grade = "C"

    flags: List[str] = []
    if fails:
        flags.append(f"未通过 {len(fails)} 条硬指标：{', '.join(fails)} — 强排除信号，但读 value 再下结论")
    if unknowns:
        flags.append(f"{len(unknowns)} 条数据缺失（{', '.join(unknowns)}）— 缺失≠通过，按 C 级置信处理")
    if grade == "C":
        flags.append("数据深度不足（<4年）：本筛选为灰色地带，需补一手财报，不要据此否决")

    return {
        "metric": "quality_screen",
        "data_years": depth,
        "confidence": grade,  # A 数据充裕 / B 推算 / C 稀缺，见 [[verify-data]] 的同源分级
        "passed_all_hard": not fails,
        "fail_count": len(fails),
        "metrics": m,
        "exemptions": exemptions,
        "flags": flags,
    }


# ---------------------------------------------------------------------------
# Thin network fetchers → normalized financials dict (never raise)
# ---------------------------------------------------------------------------

def _series_map(df, *keywords, allow_substring: bool = False) -> Dict[Any, float]:
    """Match a DataFrame row and return ``{column: float}`` in column order.

    Matches exact row labels (case-insensitive) in keyword priority order FIRST
    so ``"Total Revenue"`` / ``"Operating Revenue"`` never accidentally match
    ``"Reconciled Cost Of Revenue"`` or ``"Cost Of Revenue"``.  Preserving the
    column key lets downstream ratio calculations align identical fiscal
    periods even when individual rows contain ``NaN``.
    """
    if df is None or getattr(df, "empty", True):
        return {}

    index_labels = list(df.index)
    lower_map = {str(lbl).strip().lower(): lbl for lbl in index_labels}

    matched_label = None
    for kw in keywords:
        hit = lower_map.get(kw.strip().lower())
        if hit is not None:
            matched_label = hit
            break

    if matched_label is None and allow_substring:
        for kw in keywords:
            kw_l = kw.strip().lower()
            for lbl in index_labels:
                if kw_l in str(lbl).strip().lower():
                    matched_label = lbl
                    break
            if matched_label is not None:
                break

    if matched_label is None:
        return {}

    try:
        row = df.loc[matched_label]
        # If duplicate index labels exist, pick the first row
        if getattr(row, "ndim", 1) > 1:
            row = row.iloc[0]
        out: Dict[Any, float] = {}
        for col, v in row.items():
            if v is not None and v == v:  # drop NaN
                out[col] = float(v)
        return out
    except Exception:
        return {}


def _series(df, *keywords, allow_substring: bool = False) -> List[float]:
    """First matching DataFrame row → values, most-recent-first."""
    return list(_series_map(df, *keywords, allow_substring=allow_substring).values())


def _aligned_pct(num_map: Dict[Any, float], den_map: Dict[Any, float]) -> List[float]:
    """Compute ``num / den * 100`` only across matching fiscal period columns."""
    if not num_map or not den_map:
        return []
    out: List[float] = []
    for col, num in num_map.items():
        den = den_map.get(col)
        if den:
            out.append(num / den * 100.0)
    return out


def _aligned_fcf(ocf_map: Dict[Any, float], capex_map: Dict[Any, float]) -> List[float]:
    """Compute ``ocf - abs(capex)`` across aligned columns (falls back to ocf)."""
    if not ocf_map:
        return []
    if not capex_map:
        return list(ocf_map.values())
    aligned = [ocf_map[col] - abs(capex_map[col]) for col in ocf_map if col in capex_map]
    return aligned if aligned else list(ocf_map.values())


def _aligned_latest_ratio(num_map: Dict[Any, float], den_map: Dict[Any, float]) -> Optional[float]:
    """Return ``num / abs(den)`` for the most recent period present in both maps."""
    for col, num in num_map.items():
        den = den_map.get(col)
        if den:
            return num / abs(den)
    return None


def _extract_yf_financials(inc, cf, bs, info: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """Pure extractor turning yfinance statement DataFrames into normalized metrics."""
    info = info or {}
    revenue_map = _series_map(inc, "Total Revenue", "Operating Revenue", "Revenue")
    ni_map = _series_map(
        inc,
        "Net Income",
        "Net Income Common Stockholders",
        "Net Income Including Noncontrolling Interests",
        "Net Income From Continuing Operation Net Minority Interest",
    )
    gp_map = _series_map(inc, "Gross Profit")
    ebit_map = _series_map(inc, "EBIT", "Operating Income", "Total Operating Income As Reported")
    interest_map = _series_map(inc, "Interest Expense", "Interest Expense Non Operating")
    equity_map = _series_map(
        bs,
        "Stockholders Equity",
        "Common Stock Equity",
        "Total Equity Gross Minority Interest",
        "Total Equity",
    )
    ocf_map = _series_map(
        cf,
        "Operating Cash Flow",
        "Cash Flow From Continuing Operating Activities",
        "Total Cash From Operating",
        allow_substring=True,
    )
    capex_map = _series_map(cf, "Capital Expenditure", "Capital Expenditures")
    shares = _series(bs, "Ordinary Shares Number", "Share Issued")

    ocf = list(ocf_map.values())
    net_income = list(ni_map.values())
    n = max(len(revenue_map), len(ni_map))

    sector = str(info.get("sector") or "")
    return {
        "roe_series": _aligned_pct(ni_map, equity_map),
        "fcf_series": _aligned_fcf(ocf_map, capex_map),
        "interest_coverage": _aligned_latest_ratio(ebit_map, interest_map),
        "gross_margin_series": _aligned_pct(gp_map, revenue_map),
        "ocf_series": ocf,
        "ni_series": net_income,
        "net_margin_series": _aligned_pct(ni_map, revenue_map),
        "shares_start": shares[-1] if shares else None,
        "shares_end": shares[0] if shares else None,
        "ipo_years": None,
        "is_bank_or_insurer": any(k in sector for k in ("Financial", "Bank", "Insurance")),
        "_n_years": n,
    }


def _fetch_yf_financials(ticker: str) -> Dict[str, Any]:
    try:
        import yfinance as yf  # type: ignore
    except Exception as exc:  # noqa: BLE001
        return {"error": f"yfinance not installed: {exc}"}

    yf_ticker = ticker
    if ticker.upper().startswith("HK") and len(ticker) >= 4:
        yf_ticker = f"{ticker[2:].lstrip('0') or '0'}.HK"
    try:
        t = yf.Ticker(yf_ticker)
        inc, cf, bs = t.financials, t.cashflow, t.balance_sheet
        info = t.info or {}
    except Exception as exc:  # noqa: BLE001
        return {"error": f"yfinance failed: {exc}"}

    return _extract_yf_financials(inc, cf, bs, info=info)


def _fetch_ashare_financials(code: str) -> Dict[str, Any]:
    """A-share via akshare ``stock_financial_abstract`` — multi-period but schema
    is messy; best-effort, lower confidence. ponytail: TTM-ish depth only; deepen
    with per-statement endpoints if A-share screening becomes a primary path."""
    try:
        import akshare as ak
    except Exception as exc:  # noqa: BLE001
        return {"error": f"akshare not installed: {exc}"}

    target = code[-6:] if len(code) >= 6 else code
    fn = getattr(ak, "stock_financial_abstract", None)
    if fn is None:
        return {"error": "stock_financial_abstract unavailable"}
    try:
        df = fn(symbol=target)
    except Exception as exc:  # noqa: BLE001
        return {"error": f"akshare failed: {exc}"}
    if df is None or getattr(df, "empty", True) or "指标" not in df.columns:
        return {"error": "empty / unexpected abstract schema"}

    # Period cols are date strings (newest first). Keep annual (年报, *1231) only —
    # quarterly ROE/margins are YTD-partial and would skew long-run averages.
    annual = [c for c in df.columns if str(c).endswith("1231")][:10]

    def _row_vals(*keys) -> List[float]:
        """Annual values (newest first) for the first 指标 row matching a keyword."""
        for _, r in df.iterrows():
            if any(k in str(r["指标"]) for k in keys):
                out = []
                for c in annual:
                    try:
                        out.append(float(str(r[c]).replace(",", "")))
                    except (ValueError, TypeError):
                        out.append(None)  # keep year alignment; _avg/sum drop None
                return [v for v in out if v is not None]
        return []

    roe = _row_vals("净资产收益率(ROE)", "净资产收益率")
    gm = _row_vals("毛利率")
    nm = _row_vals("销售净利率", "净利率")
    ocf = _row_vals("经营现金流量净额", "经营活动产生的现金流量净额")
    ni = _row_vals("归母净利润", "净利润")
    # No clean capex in the abstract, but per-share FCF row carries the sign of
    # cumulative FCF (shares > 0), so the cum_fcf metric is still testable.
    fcf_ps = _row_vals("每股企业自由现金流量", "每股股东自由现金流量")
    return {
        "roe_series": roe,
        "fcf_series": fcf_ps,  # per-share proxy; only its cumulative sign matters here
        "interest_coverage": None,  # not in abstract → unknown, not faked
        "gross_margin_series": gm,
        "ocf_series": ocf,
        "ni_series": ni,
        "net_margin_series": nm,
        "shares_start": None,  # abstract has no clean total-share series → dilution unknown
        "shares_end": None,
        "ipo_years": None,
        "is_bank_or_insurer": False,
        "_n_years": max(len(roe), len(nm)),
    }


def screen_quality(code: str) -> Dict[str, Any]:
    """Fetch + score one code. A-share (6-digit) → akshare, else yfinance."""
    c = (code or "").strip()
    is_ashare = c.isdigit() and len(c) == 6
    fin = _fetch_ashare_financials(c) if is_ashare else _fetch_yf_financials(c)
    if "error" in fin:
        return {"code": code, "error": fin["error"]}
    result = score_quality(fin)
    result["code"] = code
    result["source"] = "akshare" if is_ashare else "yfinance"
    return result


if __name__ == "__main__":  # ponytail: pure-scorer self-check, no network
    # A clearly first-rate company: high ROE/margins, positive FCF, low dilution.
    great = score_quality({
        "roe_series": [25, 28, 30, 27, 26, 29, 31, 28],
        "fcf_series": [10, 12, 11, 13, 14],
        "interest_coverage": 40, "gross_margin_series": [60, 62, 61, 63],
        "ocf_series": [11, 13, 12, 14], "ni_series": [10, 11, 10, 12],
        "net_margin_series": [25, 26, 24, 27],
        "shares_start": 100, "shares_end": 102, "ipo_years": 20,
    })
    assert great["passed_all_hard"] and great["confidence"] == "A", great

    # A clear exclude: negative cumulative FCF + thin margins + heavy dilution.
    junk = score_quality({
        "roe_series": [3, 2, 4, 1], "fcf_series": [-5, -3, -4],
        "interest_coverage": 1.2, "gross_margin_series": [8, 9, 7],
        "ocf_series": [1, 2], "ni_series": [5, 6],
        "net_margin_series": [2, 1], "shares_start": 100, "shares_end": 140,
    })
    assert not junk["passed_all_hard"] and junk["fail_count"] >= 4, junk

    # Strategic-investment exemption: young + high GM + recent positive OCF lifts low ROE.
    young = score_quality({
        "roe_series": [4, 3], "gross_margin_series": [45, 48],
        "ocf_series": [5, 4], "ni_series": [2, 1],
        "net_margin_series": [6, 7], "ipo_years": 5,
        "shares_start": 100, "shares_end": 105, "fcf_series": [3, 2],
        "interest_coverage": 10,
    })
    assert young["metrics"]["roe"]["status"] == "exempt", young["metrics"]["roe"]
    print("quality_tools self-check OK")
