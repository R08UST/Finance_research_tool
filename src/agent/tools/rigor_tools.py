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

import hashlib
import math
import random
import re
from decimal import Decimal, Context, ROUND_HALF_EVEN
from typing import Any, Dict, List, Optional, Tuple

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
        return {
            "metric": "cross_validate",
            "field": field,
            "unit": unit,
            "ok": False,
            "consensus": None,
            "sources": {},
            "spread_pct": None,
            "tier": "fail",
            "flags": ["无数据来源"],
        }

    vals = sorted(float(v) for v in source_values.values())
    n = len(vals)
    median = vals[n // 2] if n % 2 else (vals[n // 2 - 1] + vals[n // 2]) / 2
    lo, hi = vals[0], vals[-1]

    all_zero = all(v == 0 for v in vals)
    has_zero = any(v == 0 for v in vals)

    # Two-source spread on an absolute scale. All-zero is a valid zero spread;
    # mixing zero and non-zero means the denominator/base is ambiguous → fail.
    if all_zero:
        spread_pct: Optional[float] = 0.0
    elif has_zero:
        spread_pct = None
    else:
        base = max(abs(lo), abs(hi))
        spread_pct = (hi - lo) / base * 100 if base != 0 else None

    sources: Dict[str, Any] = {}
    sources_ok = True
    for src, raw in source_values.items():
        v = float(raw)
        if median == 0:
            if all_zero:
                dev: Optional[float] = 0.0
                ok = True
            else:
                dev = None
                ok = False
        else:
            # Absolute denominator so negative medians (losses / negative FCF)
            # still produce a positive deviation magnitude.
            dev = abs(v - median) / abs(median) * 100
            ok = dev <= tolerance_pct
        sources_ok = sources_ok and ok
        sources[src] = {"value": v, "deviation_pct": dev, "ok": ok}

    spread_ok = spread_pct is not None and spread_pct <= tolerance_pct
    all_ok = sources_ok and spread_ok

    if spread_pct is None:
        tier = "fail"
    elif spread_pct <= 1.0:
        tier = "pass"
    elif spread_pct <= 5.0:
        tier = "warn"
    else:
        tier = "fail"

    flags: List[str] = []
    if spread_pct is None:
        flags.append("来源中存在零与非零混合，无法计算极差占比；请核查数据缺失 / 单位口径")
    elif spread_pct > tolerance_pct:
        flags.append(
            f"双源极差 {spread_pct:.2f}% > {tolerance_pct}% 容差，"
            "优先采用公司年报 / 交易所数据"
        )
    if tier == "warn":
        flags.append(f"双源差异 {spread_pct:.2f}% (1%–5%)：标注差异原因（口径 / 报告期 / 单位）")
    elif tier == "fail" and spread_pct is not None:
        flags.append(f"双源差异 {spread_pct:.2f}% > 5%：必须回查原始财报 / 交易所数据")
    if not sources_ok:
        flags.append(f"存在来源相对中位数偏差 > {tolerance_pct}%")

    return {
        "metric": "cross_validate",
        "field": field,
        "unit": unit,
        "ok": all_ok,
        "consensus": median,  # median as weighted-consensus reference
        "sources": sources,
        "spread_pct": spread_pct,
        "tier": tier,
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


# ---------------------------------------------------------------------------
# 6. Report audit — risk-tiered numeric extraction + verdict
# ---------------------------------------------------------------------------

_LOAD_BEARING_CN = (
    "股本", "总股本", "市值", "营收", "营业收入", "收入", "净利润", "归母",
    "扣非", "每股收益", "目标价", "止损", "生死线", "触发价", "跌破", "站上",
    "现价", "股价", "收盘价", "收盘", "价格", "买点", "卖点", "估值",
    "毛利率", "净利率", "股息率", "分红", "经营现金流", "自由现金流", "现金流",
    "总资产", "净资产", "负债率", "成本线", "筹码底", "平均成本", "生命线",
    "支撑", "压力", "发行价", "招股价", "每股", "市值", "PE", "PB", "PS",
)
_LOAD_BEARING_ASCII_RE = re.compile(
    r"(?<![A-Za-z0-9])(?:EPS|PE|P/E|PB|P/B|PS|P/S|ROE|ROIC|FCF|EBITDA|DCF|"
    r"MA5|MA10|MA20|MA60|MA120)(?![A-Za-z0-9])",
    re.IGNORECASE,
)

_UNIT_PATTERN = (
    r"万亿元|万亿|亿元|亿股|万股|万元|港元|港币|美元|元/股|元/份|元|万|亿|"
    r"%|％|倍|x|X|bn|mn|B|M|T"
)
_FIN_NUM_RE = re.compile(
    r"(?:(?P<cur>HK\$|US\$|\$|¥|￥)\s?)?"
    r"(?P<num>[+-]?(?:(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?|\.\d+))"
    r"(?:[ \u00a0]?(?P<unit>" + _UNIT_PATTERN + r"))?"
)
_TABLE_SEP_RE = re.compile(r"^:?-{2,}:?$")
_NON_FINANCIAL_NEXT = "年月日号周天小时分钟秒个条家次只套人名"
_STOCK_CODE_PREFIXES = (
    "60", "68", "00", "30", "83", "87", "43", "92", "51", "52", "56", "58",
    "15", "16", "18", "11", "12", "20", "27",
)


def _clean_md_label(text: str) -> str:
    s = re.sub(r"[*_`#>]", "", str(text or "")).strip()
    return re.sub(r"\s+", " ", s)[:80]


def _is_load_bearing_context(text: str) -> bool:
    if any(kw in text for kw in _LOAD_BEARING_CN):
        return True
    return bool(_LOAD_BEARING_ASCII_RE.search(text or ""))


def _normalize_unit(unit: Optional[str]) -> str:
    if not unit:
        return ""
    if unit == "％":
        return "%"
    if unit == "X":
        return "x"
    return unit


def _match_to_number_item(
    line: str,
    match: "re.Match[str]",
    *,
    line_no: int,
    source: str,
    label: str,
) -> Optional[Dict[str, Any]]:
    """Validate one regex match and turn it into a structured number item."""
    raw = match.group(0).strip()
    if not raw:
        return None
    num_text = match.group("num")
    cur = (match.group("cur") or "").strip()
    unit = _normalize_unit(match.group("unit"))
    start, end = match.start(), match.end()

    # Reject matches embedded inside identifiers / longer numbers / paths.
    if start > 0:
        prev = line[start - 1]
        if prev.isalnum() or prev in "_.":
            return None
    after = line[end:]
    if after:
        nxt = after[0]
        if nxt in "_":
            return None
        if not cur and not unit and nxt.isalnum():
            return None
        # dates / ratios such as 2026-06-02, 6/1, 3-4
        if nxt in "-/–—~" and len(after) > 1 and (after[1].isdigit() or after[1] == "."):
            return None
    if not cur and not unit:
        rest = after.lstrip()
        if rest and rest[0] in _NON_FINANCIAL_NEXT:
            return None
        digits = num_text.lstrip("+-").replace(",", "")
        if "." not in digits and len(digits) == 6 and digits[:2] in _STOCK_CODE_PREFIXES:
            return None

    try:
        value = float(num_text.replace(",", ""))
    except (TypeError, ValueError):
        return None
    if not math.isfinite(value):
        return None

    return {
        "raw": raw,
        "value": value,
        "unit": unit,
        "currency": cur,
        "label": _clean_md_label(label),
        "context": line.strip()[:240],
        "source": source,
        "line": line_no,
    }


def audit_report_extract(
    md_text: str,
    ratio: float = 0.15,
    seed: Optional[int] = None,
) -> Dict[str, Any]:
    """Extract financial numbers from Markdown tables/prose with risk-tier sampling.

    - ``load_bearing`` numbers (label keywords 股本/市值/营收/净利/EPS/PE/目标价/
      止损/生死线/触发价/跌破/站上 ...) are always 100% selected for audit.
    - ``general`` numbers are random-sampled at ``ratio`` (default 15%, min 3,
      max 30 when the pool allows).
    - When ``seed`` is None a deterministic seed is derived from the report's
      SHA-256 prefix, so re-auditing the same report picks the same sample.

    Covers A-share units (万元 / 亿元 / 万亿 / 元/股 / 元 / % / x / 倍) and
    US/HK units (B / M / T / $ / HK$). Zero external dependencies.
    """
    text = str(md_text or "")
    try:
        ratio_f = float(ratio)
    except (TypeError, ValueError):
        ratio_f = 0.15
    if not math.isfinite(ratio_f) or ratio_f <= 0:
        ratio_f = 0.15
    if ratio_f > 1:
        ratio_f = 1.0

    if seed is None:
        derived_seed = int(hashlib.sha256(text.encode("utf-8")).hexdigest()[:8], 16)
        seed_source = "content_sha256"
    else:
        derived_seed = int(seed)
        seed_source = "explicit"

    items: List[Dict[str, Any]] = []
    in_fence = False
    for line_no, line in enumerate(text.splitlines(), start=1):
        stripped = line.strip()
        if stripped.startswith("```"):
            in_fence = not in_fence
            continue
        if in_fence or not stripped:
            continue

        is_table = stripped.startswith("|") and stripped.count("|") >= 2
        if is_table:
            cells = [c.strip() for c in stripped.strip("|").split("|")]
            if cells and all(not c or _TABLE_SEP_RE.match(c.replace(" ", "")) for c in cells):
                continue
            label = next((c for c in cells if c), "")
            source = "table"
        else:
            label = ""
            source = "prose"

        for m in _FIN_NUM_RE.finditer(line):
            item = _match_to_number_item(
                line, m, line_no=line_no, source=source, label=label or "",
            )
            if item is None:
                continue
            if not item["label"]:
                if source == "prose":
                    snippet = line[max(0, m.start() - 30): min(len(line), m.end() + 30)]
                    item["label"] = _clean_md_label(snippet)
                else:
                    item["label"] = _clean_md_label(line)
            scope_text = line if source == "table" else line[max(0, m.start() - 40): min(len(line), m.end() + 40)]
            item["tier"] = "load_bearing" if _is_load_bearing_context(scope_text) else "general"
            item["id"] = f"N{len(items) + 1:04d}"
            items.append(item)

    load_bearing = [it for it in items if it["tier"] == "load_bearing"]
    general = [it for it in items if it["tier"] == "general"]

    rng = random.Random(derived_seed)
    if general:
        if ratio_f >= 1.0:
            k = len(general)
        else:
            k = max(3, int(math.ceil(len(general) * ratio_f - 1e-9)))
            k = min(k, 30, len(general))
        chosen_idx = set(rng.sample(range(len(general)), k))
    else:
        chosen_idx = set()
    for i, it in enumerate(general):
        it["selected"] = i in chosen_idx
    for it in load_bearing:
        it["selected"] = True

    selected = [it for it in items if it["selected"]]
    general_sample = [it for it in general if it["selected"]]
    return {
        "metric": "audit_report_extract",
        "seed": derived_seed,
        "seed_source": seed_source,
        "ratio": ratio_f,
        "total_extracted": len(items),
        "load_bearing_count": len(load_bearing),
        "general_count": len(general),
        "general_selected_count": len(general_sample),
        "selected_count": len(selected),
        "load_bearing": load_bearing,
        "general_sample": general_sample,
        "items": items,
    }


def _audit_num(v: Any) -> Optional[float]:
    if isinstance(v, bool) or v is None:
        return None
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return f if math.isfinite(f) else None


def _abs_deviation_pct(calc: float, reported: float) -> Optional[float]:
    """Deviation on an absolute scale (safe for negative / zero baselines)."""
    if reported == 0:
        return 0.0 if calc == 0 else None
    return abs((calc - reported) / reported) * 100.0


def _evaluate_audit_item(
    raw: Dict[str, Any],
    tolerance_pct: float,
) -> Dict[str, Any]:
    item = dict(raw) if isinstance(raw, dict) else {"value": raw}
    tier = "load_bearing" if item.get("tier") == "load_bearing" else "general"
    item_id = str(item.get("id") or "")
    label = str(item.get("label") or "")

    flags: List[str] = []
    error = item.get("error")
    verified_flag: Optional[bool] = None
    for key in ("verified", "ok", "passed", "pass"):
        if isinstance(item.get(key), bool):
            verified_flag = item[key]
            break
    status_raw = str(item.get("status") or item.get("verification_status") or "").lower()
    explicit_failure = (
        bool(error)
        or status_raw in ("fail", "failed", "error")
        or verified_flag is False
    )

    dev = _audit_num(item.get("deviation_pct"))
    if dev is None:
        dev = _audit_num(item.get("deviation"))
    if dev is not None:
        dev = abs(dev)
        verified_flag = True if verified_flag is None else verified_flag

    reported = None
    for key in ("value", "reported", "stated"):
        if _audit_num(item.get(key)) is not None:
            reported = _audit_num(item.get(key))
            break
    calc = None
    for key in ("calculated", "actual", "verified_value", "computed", "expected"):
        if _audit_num(item.get(key)) is not None:
            calc = _audit_num(item.get(key))
            break

    if dev is None and reported is not None and calc is not None:
        dev = _abs_deviation_pct(calc, reported)
        if dev is None:
            explicit_failure = True
            flags.append("基准数为 0 而计算值非 0，无法计算相对偏差")
        else:
            verified_flag = True if verified_flag is None else verified_flag

    has_verification = (
        verified_flag is not None
        or dev is not None
        or explicit_failure
    )
    if not has_verification:
        explicit_failure = True
        flags.append("缺少验算结果（需提供 deviation_pct / calculated / verified）")

    status = "PASS"
    reason = ""
    if explicit_failure:
        status = "FAIL"
        if error and str(error) not in flags:
            flags.append(f"验算失败: {error}")
        elif not flags:
            flags.append("验算失败（verified=false / error）")
        reason = "; ".join(flags)
    elif tier == "load_bearing":
        if dev is None:
            # verified=true without a numeric deviation: accept as verified by caller.
            status = "PASS" if verified_flag else "FAIL"
            if status == "FAIL":
                flags.append("承重数字缺少偏差值")
                reason = "; ".join(flags)
        elif dev > 5.0:
            status = "FAIL"
            msg = f"承重数字偏差 {dev:.2f}% > 5%"
            flags.append(msg)
            reason = msg
        elif dev > 1.0:
            status = "REVIEW"
            msg = f"承重数字偏差 {dev:.2f}% 在 1%–5% 区间，需复核"
            flags.append(msg)
            reason = msg
    else:
        if dev is None:
            if verified_flag is True:
                status = "PASS"
            else:
                status = "FAIL"
                flags.append("一般数字缺少偏差值且未标记 verified")
                reason = "; ".join(flags)
        elif dev > tolerance_pct:
            status = "FAIL"
            msg = f"一般数字偏差 {dev:.2f}% > {tolerance_pct}%"
            flags.append(msg)
            reason = msg

    item.update({
        "id": item_id,
        "tier": tier,
        "label": label,
        "deviation_pct": dev,
        "status": status,
        "reason": reason,
        "flags": flags,
    })
    return item


def audit_report_verdict(
    results: List[Dict[str, Any]],
    tolerance_pct: float = 2.0,
    report_name: str = "",
) -> Dict[str, Any]:
    """Aggregate risk-tiered audit results into PASS / REVIEW / FAIL.

    Rules:
    - Any ``load_bearing`` item with deviation > 5% or verification failure → FAIL.
    - Any ``load_bearing`` item with deviation in 1%–5% → REVIEW (unless FAIL).
    - ``general`` items use ``tolerance_pct`` (default 2%); overall general pass
      rate < 70% → FAIL, 70%–90% → REVIEW. Unverified items count as failures.
    - Deviation is computed on an absolute scale, safe for negatives and zero.
    """
    raw_items: Any = results
    if isinstance(raw_items, dict):
        raw_items = raw_items.get("items", raw_items.get("results", []))
    if raw_items is None:
        raw_items = []
    if not isinstance(raw_items, list):
        raise ValueError("results must be a list of audit items")

    try:
        tol = float(tolerance_pct)
    except (TypeError, ValueError):
        tol = 2.0
    if not math.isfinite(tol) or tol < 0:
        tol = 2.0

    # If extract output is passed directly, only selected items are audited.
    has_selected_flags = any(isinstance(r, dict) and "selected" in r for r in raw_items)
    items = [
        r for r in raw_items
        if not (has_selected_flags and isinstance(r, dict) and r.get("selected") is False)
    ]
    evaluated = [_evaluate_audit_item(r, tol) for r in items]

    lb = [it for it in evaluated if it["tier"] == "load_bearing"]
    gen = [it for it in evaluated if it["tier"] == "general"]
    lb_fail = [it for it in lb if it["status"] == "FAIL"]
    lb_review = [it for it in lb if it["status"] == "REVIEW"]
    lb_pass = [it for it in lb if it["status"] == "PASS"]
    gen_pass = [it for it in gen if it["status"] == "PASS"]
    gen_fail = [it for it in gen if it["status"] != "PASS"]
    gen_rate = (len(gen_pass) / len(gen)) if gen else None

    flags: List[str] = []
    lb_flags: List[str] = []
    for it in lb_fail:
        lb_flags.append(
            f"{it['id']} {it['label']}: FAIL ({it['reason'] or 'verification failed'})"
        )
    for it in lb_review:
        lb_flags.append(
            f"{it['id']} {it['label']}: REVIEW ({it['reason']})"
        )
    flags.extend(lb_flags)

    if not evaluated:
        flags.append("未提取到可审计数字（空报告或无可验算条目）")

    verdict = "PASS"
    if lb_fail:
        verdict = "FAIL"
    elif lb_review:
        verdict = "REVIEW"
    elif gen:
        if gen_rate is not None and gen_rate < 0.7:
            verdict = "FAIL"
        elif gen_rate is not None and gen_rate < 0.9:
            verdict = "REVIEW"

    if gen:
        flags.append(
            f"一般数字抽样通过率 {len(gen_pass)}/{len(gen)}"
            f"（{gen_rate * 100:.1f}%，容差 {tol}%）"
        )
        if gen_rate is not None and gen_rate < 0.7:
            flags.append("一般数字通过率 < 70% → FAIL")
        elif gen_rate is not None and gen_rate < 0.9:
            flags.append("一般数字通过率 70%–90% → REVIEW")

    return {
        "metric": "audit_report_verdict",
        "report_name": str(report_name or ""),
        "verdict": verdict,
        "ok": verdict == "PASS",
        "tolerance_pct": tol,
        "summary": {
            "total": len(evaluated),
            "load_bearing_total": len(lb),
            "load_bearing_passed": len(lb_pass),
            "load_bearing_review": len(lb_review),
            "load_bearing_failed": len(lb_fail),
            "general_total": len(gen),
            "general_passed": len(gen_pass),
            "general_failed": len(gen_fail),
            "general_pass_rate": gen_rate,
        },
        "items": evaluated,
        "load_bearing_flags": lb_flags,
        "flags": flags,
    }


# ---------------------------------------------------------------------------
# Terminal value — 3D sensitivity / conclusion-flip (Phase 3)
# ---------------------------------------------------------------------------

_ROIC_JUDGMENT_WARNING = (
    "稳态 ROIC 属于核心主观判断值（尤其对周期/制造业标的），公式不替代商业判断："
    "请用周期中枢 / 增量回报假设做交叉验证，不要把单年景气高点当作永续 ROIC。"
)

_TERMINAL_FORMULA = "PE_exit = (1 - g / ROIC) / (r - g)"


def _dec_finite(value: Any) -> Optional[Decimal]:
    try:
        d = _d(value)
    except Exception:  # noqa: BLE001
        return None
    if not d.is_finite():
        return None
    return d


def _round_float(value: Optional[Decimal], nd: int = 6) -> Optional[float]:
    if value is None:
        return None
    try:
        return round(float(value), nd)
    except Exception:  # noqa: BLE001
        return None


def _terminal_exit_pe(roic: Decimal, g: Decimal, r: Decimal) -> Tuple[Optional[Decimal], Optional[str]]:
    """Decimal core ratio with explicit boundary validation (never raises)."""
    if roic <= 0:
        return None, f"ROIC must be > 0 (got {roic})"
    if r <= 0:
        return None, f"r must be > 0 (got {r})"
    if r <= g:
        return None, f"r must be > g for a finite Gordon exit PE (got r={r}, g={g})"
    if g >= roic:
        return None, (
            f"g must be < ROIC: sustainable growth cannot exceed return on capital "
            f"(got g={g}, ROIC={roic})"
        )
    payout = Decimal(1) - (g / roic)
    spread = r - g
    return _CTX.divide(payout, spread), None


def _terminal_irr(
    exit_pe: Decimal,
    *,
    years: int,
    current_mcap: Decimal,
    terminal_profit: Decimal,
    payout_ratio: Optional[Decimal],
) -> Tuple[Optional[float], Optional[float], Optional[float]]:
    """Return ``(price_cagr, total_irr, terminal_mcap_float)``.

    ``price_cagr`` is pure price compounding:
    ``(terminal_profit * exit_pe / current_mcap) ** (1 / years) - 1``.
    If ``payout_ratio`` is provided, ``total_irr = price_cagr + payout_ratio``
    (simple additive cash-yield口径, dividends are NOT reinvested).
    """
    if current_mcap <= 0 or terminal_profit <= 0 or years <= 0:
        return None, None, None
    terminal_mcap = terminal_profit * exit_pe
    multiple = float(terminal_mcap / current_mcap)
    if multiple <= 0:
        return None, None, float(terminal_mcap)
    price_cagr = multiple ** (1.0 / years) - 1.0
    total_irr = price_cagr
    if payout_ratio is not None:
        total_irr = price_cagr + float(payout_ratio)
    return price_cagr, total_irr, float(terminal_mcap)


def terminal_value_analysis(
    roic: Any,
    g: Any,
    r: Any,
    *,
    years: int = 10,
    current_mcap: Any = None,
    terminal_profit: Any = None,
    payout_ratio: Any = None,
    delta_roic: Any = 0.03,
    delta_g: Any = 0.01,
    delta_r: Any = 0.01,
    target_irr: Any = None,
    cyclical_note: bool = True,
) -> Dict[str, Any]:
    """Gordon terminal exit-PE with 3-dimension (ROIC / g / r) flip matrix.

    All rates are **decimals** (``0.20`` means 20%).  Invalid model boundaries
    (``r <= g``, ``ROIC <= 0``, ``g >= ROIC``, ``r <= 0``) return
    ``ok: False`` + ``model_invalid_reason`` instead of raising or emitting an
    absurd negative PE.  Core ratios use exact ``Decimal`` arithmetic.
    """
    def _invalid(reason: str, inputs: Dict[str, Any]) -> Dict[str, Any]:
        return {
            "metric": "terminal_value",
            "ok": False,
            "model_invalid_reason": reason,
            "formula": _TERMINAL_FORMULA,
            "inputs": inputs,
            "exit_pe": None,
            "reinvestment_rate": None,
            "implied_payout": None,
            "implied_returns": None,
            "flip": None,
            "roic_judgment_warning": _ROIC_JUDGMENT_WARNING,
        }

    raw_inputs = {
        "roic": roic, "g": g, "r": r, "years": years,
        "current_mcap": current_mcap, "terminal_profit": terminal_profit,
        "payout_ratio": payout_ratio, "delta_roic": delta_roic,
        "delta_g": delta_g, "delta_r": delta_r, "target_irr": target_irr,
    }
    d_roic = _dec_finite(roic)
    d_g = _dec_finite(g)
    d_r = _dec_finite(r)
    d_droic = _dec_finite(delta_roic)
    d_dg = _dec_finite(delta_g)
    d_dr = _dec_finite(delta_r)
    if None in (d_roic, d_g, d_r):
        return _invalid("roic, g and r must be finite numbers (decimals, e.g. 0.20)", raw_inputs)
    if None in (d_droic, d_dg, d_dr):
        return _invalid("delta_roic / delta_g / delta_r must be finite numbers", raw_inputs)
    # Strict decimal convention: |rate| > 1 is almost certainly a percentage
    # passed by mistake (e.g. 20 instead of 0.20). Reject loudly — never
    # silently divide by 100 and return a plausible-looking but wrong PE.
    if abs(d_roic) > 1 or abs(d_g) > 1 or d_r > 1:
        return _invalid(
            "ROIC, g and r must be decimals (0.20 = 20%, 0.04 = 4%), "
            f"not percentage points; got ROIC={roic}, g={g}, r={r}",
            raw_inputs,
        )
    if abs(d_droic) > 1 or abs(d_dg) > 1 or abs(d_dr) > 1:
        return _invalid(
            "delta_roic / delta_g / delta_r must be decimals (e.g. 0.03), "
            f"got {delta_roic}, {delta_g}, {delta_r}",
            raw_inputs,
        )
    if not isinstance(years, int) or isinstance(years, bool) or years <= 0:
        return _invalid(f"years must be a positive integer (got {years!r})", raw_inputs)

    d_mcap = _dec_finite(current_mcap) if current_mcap is not None else None
    d_profit = _dec_finite(terminal_profit) if terminal_profit is not None else None
    if current_mcap is not None and d_mcap is None:
        return _invalid(f"current_mcap must be numeric (got {current_mcap!r})", raw_inputs)
    if terminal_profit is not None and d_profit is None:
        return _invalid(f"terminal_profit must be numeric (got {terminal_profit!r})", raw_inputs)
    d_payout = _dec_finite(payout_ratio) if payout_ratio is not None else None
    if payout_ratio is not None and d_payout is None:
        return _invalid(f"payout_ratio must be numeric (got {payout_ratio!r})", raw_inputs)
    d_target = _dec_finite(target_irr) if target_irr is not None else None
    if target_irr is not None and d_target is None:
        return _invalid(f"target_irr must be numeric (got {target_irr!r})", raw_inputs)
    if d_target is not None and abs(d_target) > 1:
        return _invalid(
            f"target_irr must be a decimal (0.10 = 10%), got {target_irr}", raw_inputs,
        )

    exit_pe, reason = _terminal_exit_pe(d_roic, d_g, d_r)
    if exit_pe is None:
        return _invalid(reason or "invalid model inputs", raw_inputs)

    retention = _CTX.divide(d_g, d_roic)
    payout = Decimal(1) - retention
    spread = d_r - d_g
    target_eff = d_target if d_target is not None else d_r

    implied: Optional[Dict[str, Any]] = None
    base_irr: Optional[float] = None
    irr_note: Optional[str] = None
    if d_mcap is not None and d_profit is not None:
        if d_mcap <= 0 or d_profit <= 0:
            irr_note = "current_mcap and terminal_profit must be > 0 to compute implied IRR"
        else:
            price_cagr, total_irr, term_mcap = _terminal_irr(
                exit_pe, years=years, current_mcap=d_mcap,
                terminal_profit=d_profit, payout_ratio=d_payout,
            )
            base_irr = total_irr
            if price_cagr is not None and total_irr is not None:
                implied = {
                    "current_mcap": _round_float(d_mcap, 2),
                    "terminal_profit": _round_float(d_profit, 2),
                    "terminal_mcap": _round_float(term_mcap, 2),
                    "years": years,
                    "price_cagr": round(price_cagr, 6),
                    "price_cagr_pct": round(price_cagr * 100.0, 4),
                    "dividend_payout_ratio_assumption": _round_float(d_payout, 6),
                    "total_irr": None if base_irr is None else round(base_irr, 6),
                    "total_irr_pct": None if base_irr is None else round(base_irr * 100.0, 4),
                    "payout_included": d_payout is not None,
                    "meets_target_irr": bool(base_irr >= float(target_eff)),
                    "payout_note": (
                        "价格复利 = (terminal_profit × exit_pe / current_mcap)^(1/years) - 1；"
                        "total_irr = 价格复利 + payout_ratio（简化加总口径，未计股息再投资复利）"
                        if d_payout is not None else
                        "价格复利 = (terminal_profit × exit_pe / current_mcap)^(1/years) - 1；"
                        "未提供 payout_ratio，total_irr 仅含价格复利（不含分红贡献）"
                    ),
                }
    else:
        irr_note = (
            "current_mcap and terminal_profit are both required to compute implied IRR"
        )

    # --- 3D flip matrix: ROIC / g / r each perturbed by ±delta ---------------
    def _run_perturb(
        dim: str, direction: str, param_val: Decimal,
        p_roic: Decimal, p_g: Decimal, p_r: Decimal,
    ) -> Dict[str, Any]:
        pe_new, why = _terminal_exit_pe(p_roic, p_g, p_r)
        row: Dict[str, Any] = {
            "dimension": dim,
            "direction": direction,
            "param_value": _round_float(param_val, 6),
            "valid": pe_new is not None,
            "model_invalid_reason": why,
            "exit_pe": None,
            "exit_pe_change_pct": None,
            "implied_irr": None,
            "irr_change_pp": None,
            "flips_conclusion": None,
        }
        if pe_new is None:
            return row
        pe_base_f = float(exit_pe)
        pe_new_f = float(pe_new)
        row["exit_pe"] = round(pe_new_f, 4)
        row["exit_pe_change_pct"] = round((pe_new_f / pe_base_f - 1.0) * 100.0, 3)
        if implied is not None and base_irr is not None and d_mcap is not None and d_profit is not None:
            _, new_irr, _ = _terminal_irr(
                pe_new, years=years, current_mcap=d_mcap,
                terminal_profit=d_profit, payout_ratio=d_payout,
            )
            if new_irr is not None:
                row["implied_irr"] = round(new_irr, 6)
                row["irr_change_pp"] = round((new_irr - base_irr) * 100.0, 3)
                base_ok = bool(base_irr >= float(target_eff))
                new_ok = bool(new_irr >= float(target_eff))
                row["flips_conclusion"] = base_ok != new_ok
        return row

    dims_spec = (
        ("roic", d_roic, d_droic),
        ("g", d_g, d_dg),
        ("r", d_r, d_dr),
    )
    dimensions: List[Dict[str, Any]] = []
    flipping_dims: List[str] = []
    for dim, base_val, delta in dims_spec:
        scenarios: List[Dict[str, Any]] = []
        for direction, sign in (("down", Decimal(-1)), ("up", Decimal(1))):
            param_val = base_val + sign * delta
            p_roic, p_g, p_r = d_roic, d_g, d_r
            if dim == "roic":
                p_roic = param_val
            elif dim == "g":
                p_g = param_val
            else:
                p_r = param_val
            scenarios.append(_run_perturb(dim, direction, param_val, p_roic, p_g, p_r))
        flips_any = any(s.get("flips_conclusion") is True for s in scenarios)
        if flips_any:
            flipping_dims.append(dim)
        dimensions.append({
            "dimension": dim,
            "base": _round_float(base_val, 6),
            "delta": _round_float(delta, 6),
            "scenarios": scenarios,
            "flips_conclusion": flips_any,
        })

    if implied is None:
        flip_conclusion = (
            "未提供 current_mcap + terminal_profit（或两者非正），"
            "无法计算隐含 IRR，flip 仅给出各维扰动后的 exit_pe 变化。"
        )
    elif flipping_dims:
        flip_conclusion = (
            f"以 target_irr={round(float(target_eff) * 100, 2)}% 为门槛，"
            f"±delta 扰动会翻转结论的维度：{', '.join(flipping_dims)}"
        )
    else:
        flip_conclusion = (
            f"以 target_irr={round(float(target_eff) * 100, 2)}% 为门槛，"
            "在所设 ±delta 扰动内没有单一维度翻转结论（仍然可能对多维度同向变化敏感）"
        )

    warnings: List[str] = []
    if spread < Decimal("0.05"):
        warnings.append(
            f"分母 r-g 仅 {round(float(spread) * 100, 2)}pct（<5pct 有效性下限）："
            "g 或 r 的小幅变动会极度放大终值 PE，谨慎单点结论。"
        )
    warnings_out = list(warnings)
    if cyclical_note:
        warnings_out.append(
            "周期 / 制造业标的请以周期中枢 ROIC 与正常化增速重算，避免把景气高点外推为永续。"
        )

    return {
        "metric": "terminal_value",
        "ok": True,
        "model_invalid_reason": None,
        "formula": _TERMINAL_FORMULA,
        "inputs": {
            "roic": round(float(d_roic), 6),
            "g": round(float(d_g), 6),
            "r": round(float(d_r), 6),
            "years": years,
            "delta_roic": round(float(d_droic), 6),
            "delta_g": round(float(d_dg), 6),
            "delta_r": round(float(d_dr), 6),
            "target_irr": None if d_target is None else round(float(d_target), 6),
            "rate_convention": "decimals (0.20 = 20%)",
        },
        "exit_pe": round(float(exit_pe), 6),
        "reinvestment_rate": round(float(retention), 6),
        "implied_payout": round(float(payout), 6),
        "spread": round(float(spread), 6),
        "spread_warning": (
            f"r-g < 5pct ({round(float(spread) * 100, 2)}pct)"
            if spread < Decimal("0.05") else None
        ),
        "implied_returns": implied,
        "implied_returns_note": irr_note,
        "flip": {
            "target_irr": round(float(target_eff), 6),
            "target_irr_source": "explicit" if d_target is not None else "default_r",
            "base_meets_target_irr": (
                None if base_irr is None else bool(base_irr >= float(target_eff))
            ),
            "dimensions": dimensions,
            "flipping_dimensions": flipping_dims,
            "conclusion": flip_conclusion,
        },
        "warnings": warnings_out,
        "roic_judgment_warning": _ROIC_JUDGMENT_WARNING,
    }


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
