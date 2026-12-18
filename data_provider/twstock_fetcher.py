# -*- coding: utf-8 -*-
"""Taiwan stock (TWSE / TPEx) data fetcher — FinMind open API, stdlib only.

Covers the Taiwan-market monthly-revenue disclosure (``TaiwanStockMonthRevenue``,
mandatory by the ~10th of each month for the prior month) plus quotes,
valuation and 5-year annual financials.  All amounts are in **TWD** and every
function returns a plain dict; network / parsing failures are caught and
returned as ``{"error": ...}`` (never raised).

Token (optional, raises rate limits): env ``FINMIND_TOKEN``, else
``local/finmind_token.txt`` (ignored by git).
"""

from __future__ import annotations

import json
import os
import re
import urllib.parse
import urllib.request
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

_API = "https://api.finmindtrade.com/api/v4/data"
_TIMEOUT = 30
_REPO_ROOT = Path(__file__).resolve().parents[1]
_TOKEN_FILE = _REPO_ROOT / "local" / "finmind_token.txt"
_CST = timezone(timedelta(hours=8))
_CODE_RE = re.compile(r"^\d{4}$")

_IS_KEYS = {
    "Revenue": "revenue",
    "GrossProfit": "gross_profit",
    "OperatingIncome": "operating_income",
    "EquityAttributableToOwnersOfParent": "net_income",
    "EPS": "eps",
}


def _now_iso() -> str:
    return datetime.now(_CST).isoformat(timespec="seconds")


def _days_ago(n: int) -> str:
    return (date.today() - timedelta(days=n)).isoformat()


def _token() -> Optional[str]:
    t = os.environ.get("FINMIND_TOKEN", "").strip()
    if t:
        return t
    try:
        v = _TOKEN_FILE.read_text(encoding="utf-8").strip()
        return v or None
    except OSError:
        return None


def _fnum(value: Any) -> Optional[float]:
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        f = float(value)
        return f if f == f else None  # NaN check
    try:
        f = float(str(value).replace(",", "").strip())
    except (TypeError, ValueError):
        return None
    return f if f == f else None


def _round(v: Optional[float], nd: int = 2) -> Optional[float]:
    return round(v, nd) if v is not None else None


def _normalize_code(code: Any) -> Optional[str]:
    if code is None:
        return None
    s = str(code).strip().upper()
    for suffix in (".TW", ".TWO"):
        if s.endswith(suffix):
            s = s[: -len(suffix)]
    if s.startswith("TW") and len(s) == 6 and s[2:].isdigit():
        s = s[2:]
    return s if _CODE_RE.match(s) else None


def _http_json(url: str) -> Any:
    """Thin HTTP layer — tests patch ``urllib.request.urlopen`` or this fn."""
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req, timeout=_TIMEOUT) as resp:
        raw = resp.read()
    text = raw.decode("utf-8", errors="replace") if isinstance(raw, (bytes, bytearray)) else str(raw)
    return json.loads(text)


def _get(
    dataset: str,
    data_id: Optional[str] = None,
    start_date: Optional[str] = None,
    end_date: Optional[str] = None,
) -> List[Dict[str, Any]]:
    params: Dict[str, str] = {"dataset": dataset}
    if data_id:
        params["data_id"] = data_id
    if start_date:
        params["start_date"] = start_date
    if end_date:
        params["end_date"] = end_date
    token = _token()
    if token:
        params["token"] = token
    url = f"{_API}?{urllib.parse.urlencode(params)}"
    payload = _http_json(url)
    if not isinstance(payload, dict):
        raise ValueError(f"FinMind returned non-object payload ({dataset})")
    if payload.get("status") != 200:
        raise RuntimeError(f"FinMind request failed: {payload.get('msg')} ({dataset})")
    data = payload.get("data")
    return data if isinstance(data, list) else []


def _stock_info(code: str) -> Dict[str, Any]:
    """Best-effort name / board / industry; network failure degrades to code."""
    try:
        rows = _get("TaiwanStockInfo", data_id=code)
    except Exception:  # noqa: BLE001
        return {"name": code, "type": "", "board": "", "industries": []}
    industries: List[str] = []
    row = next((r for r in rows if isinstance(r, dict) and str(r.get("stock_id")) == code), None)
    if row is None and rows and isinstance(rows[0], dict):
        row = rows[0]
    if not row:
        return {"name": code, "type": "", "board": "", "industries": []}
    for r in rows:
        if not isinstance(r, dict):
            continue
        cat = str(r.get("industry_category") or "").strip()
        if cat and cat not in industries:
            industries.append(cat)
    typ = str(row.get("type") or "")
    board = {"twse": "上市", "tpex": "上柜"}.get(typ, typ)
    return {
        "name": str(row.get("stock_name") or code),
        "type": typ,
        "board": board,
        "industries": industries,
    }


# ---------------------------------------------------------------------------
# Public fetchers
# ---------------------------------------------------------------------------


def get_tw_quote(code: str) -> Dict[str, Any]:
    """Latest quote + valuation + market-cap check (currency = TWD)."""
    norm = _normalize_code(code)
    if not norm:
        return {"error": f"invalid Taiwan stock code: {code!r} (expected 4 digits, e.g. 2330)"}
    try:
        info = _stock_info(norm)
        prices = _get("TaiwanStockPrice", data_id=norm, start_date=_days_ago(20))
        prices = sorted(
            [r for r in prices if isinstance(r, dict) and r.get("date")],
            key=lambda r: str(r.get("date")),
        )
        if not prices:
            return {"error": f"no TaiwanStockPrice data for {norm}", "code": norm, "currency": "TWD"}
        p = prices[-1]
        prev_close = _fnum(prices[-2].get("close")) if len(prices) >= 2 else None
        close = _fnum(p.get("close"))
        open_ = _fnum(p.get("open"))
        high = _fnum(p.get("max", p.get("high")))
        low = _fnum(p.get("min", p.get("low")))
        volume = _fnum(p.get("Trading_Volume", p.get("volume")))
        turnover = _fnum(p.get("Trading_money", p.get("turnover")))
        change = (close - prev_close) if (close is not None and prev_close is not None) else None
        change_pct = (
            (change / prev_close * 100.0)
            if (change is not None and prev_close not in (None, 0)) else None
        )

        per_row: Dict[str, Any] = {}
        try:
            pers = _get("TaiwanStockPER", data_id=norm, start_date=_days_ago(20))
            pers = sorted(
                [r for r in pers if isinstance(r, dict) and r.get("date")],
                key=lambda r: str(r.get("date")),
            )
            if pers:
                per_row = pers[-1]
        except Exception:  # noqa: BLE001
            per_row = {}

        shares: Optional[float] = None
        try:
            sh_rows = _get("TaiwanStockShareholding", data_id=norm, start_date=_days_ago(21))
            sh_rows = [r for r in sh_rows if isinstance(r, dict)]
            if sh_rows:
                sh_rows.sort(key=lambda r: str(r.get("date") or ""))
                shares = _fnum(sh_rows[-1].get("NumberOfSharesIssued"))
        except Exception:  # noqa: BLE001
            shares = None

        market_cap = (close * shares) if (close is not None and shares is not None) else None
        return {
            "ok": True,
            "code": norm,
            "name": info["name"],
            "board": info["board"],
            "industries": info["industries"],
            "currency": "TWD",
            "date": p.get("date"),
            "close": close,
            "open": open_,
            "high": high,
            "low": low,
            "previous_close": prev_close,
            "change": _round(change, 4),
            "change_pct": _round(change_pct, 4),
            "volume_shares": volume,
            "turnover_twd": turnover,
            "per": _fnum(per_row.get("PER")),
            "pbr": _fnum(per_row.get("PBR")),
            "dividend_yield_pct": _fnum(per_row.get("dividend_yield")),
            "shares_issued": shares,
            "market_cap": market_cap,
            "market_cap_check": {
                "formula": "close * shares_issued",
                "computed_market_cap": market_cap,
                "currency": "TWD",
                "complete": market_cap is not None,
            },
            "source": "FinMind:TaiwanStockPrice",
            "observed_at": _now_iso(),
        }
    except Exception as exc:  # noqa: BLE001
        return {"error": f"{type(exc).__name__}: {exc}", "code": norm, "currency": "TWD"}


def _month_key_add(key: tuple, delta_months: int) -> tuple:
    y, m = key
    idx = y * 12 + (m - 1) + delta_months
    return idx // 12, idx % 12 + 1


def get_tw_monthly_revenue(code: str, months: int = 13) -> Dict[str, Any]:
    """Trailing monthly revenue with MoM / YoY / cumulative YoY (TWD)."""
    norm = _normalize_code(code)
    if not norm:
        return {"error": f"invalid Taiwan stock code: {code!r} (expected 4 digits, e.g. 2330)"}
    try:
        n_months = int(months)
    except (TypeError, ValueError):
        return {"error": f"months must be a positive integer (got {months!r})"}
    if n_months <= 0:
        return {"error": f"months must be a positive integer (got {months!r})"}
    try:
        info = _stock_info(norm)
        rows = _get("TaiwanStockMonthRevenue", data_id=norm, start_date=_days_ago(1100))
        if not rows:
            return {"error": f"no TaiwanStockMonthRevenue data for {norm}", "code": norm, "currency": "TWD"}
        by_month: Dict[tuple, float] = {}
        for r in rows:
            if not isinstance(r, dict):
                continue
            y = int(_fnum(r.get("revenue_year")) or 0)
            m = int(_fnum(r.get("revenue_month")) or 0)
            rev = _fnum(r.get("revenue"))
            if y <= 0 or m < 1 or m > 12 or rev is None:
                continue
            by_month[(y, m)] = rev
        if not by_month:
            return {"error": f"TaiwanStockMonthRevenue rows unparseable for {norm}", "code": norm, "currency": "TWD"}
        keys = sorted(by_month)
        selected = keys[-n_months:]
        out: List[Dict[str, Any]] = []
        for key in selected:
            y, m = key
            rev = by_month[key]
            prev_key = _month_key_add(key, -1)
            prev = by_month.get(prev_key)
            yoy_key = (y - 1, m)
            yoy_base = by_month.get(yoy_key)
            mom_pct = ((rev / prev - 1.0) * 100.0) if (prev not in (None, 0)) else None
            yoy_pct = ((rev / yoy_base - 1.0) * 100.0) if (yoy_base not in (None, 0)) else None
            # cumulative for year y through month m vs prior-year same months
            cur_cum = sum(by_month.get((y, mm), 0.0) for mm in range(1, m + 1))
            prev_cum = sum(by_month.get((y - 1, mm), 0.0) for mm in range(1, m + 1))
            cum_yoy = ((cur_cum / prev_cum - 1.0) * 100.0) if prev_cum else None
            out.append({
                "period": f"{y}-{m:02d}",
                "year": y,
                "month": m,
                "revenue": rev,
                "revenue_yi": _round(rev / 1e8, 3),
                "currency": "TWD",
                "mom_pct": _round(mom_pct, 2),
                "yoy_pct": _round(yoy_pct, 2),
                "cumulative_yoy_pct": _round(cum_yoy, 2),
            })

        latest = out[-1]
        ly, lm = latest["year"], latest["month"]
        cur_cum = sum(by_month.get((ly, mm), 0.0) for mm in range(1, lm + 1))
        prev_cum = sum(by_month.get((ly - 1, mm), 0.0) for mm in range(1, lm + 1))
        cumulative = {
            "year": ly,
            "through_month": lm,
            "months_count": lm,
            "revenue": cur_cum,
            "revenue_yi": _round(cur_cum / 1e8, 3),
            "prev_year_revenue": prev_cum,
            "yoy_pct": _round(((cur_cum / prev_cum - 1.0) * 100.0) if prev_cum else None, 2),
            "currency": "TWD",
        }
        return {
            "ok": True,
            "code": norm,
            "name": info["name"],
            "board": info["board"],
            "currency": "TWD",
            "months_requested": n_months,
            "months": out,
            "latest": latest,
            "cumulative": cumulative,
            "disclosure_rule": "台股上市公司每月约 10 日前强制披露上月营收",
            "source": "FinMind:TaiwanStockMonthRevenue",
            "observed_at": _now_iso(),
        }
    except Exception as exc:  # noqa: BLE001
        return {"error": f"{type(exc).__name__}: {exc}", "code": norm, "currency": "TWD"}


def get_tw_financials(code: str) -> Dict[str, Any]:
    """Near 5-year annual core financials (single quarters summed per year)."""
    norm = _normalize_code(code)
    if not norm:
        return {"error": f"invalid Taiwan stock code: {code!r} (expected 4 digits, e.g. 2330)"}
    try:
        info = _stock_info(norm)
        start = f"{date.today().year - 5}-01-01"
        rows = _get("TaiwanStockFinancialStatements", data_id=norm, start_date=start)
        if not rows:
            return {"error": f"no TaiwanStockFinancialStatements data for {norm}", "code": norm, "currency": "TWD"}
        years: Dict[str, Dict[str, Any]] = {}
        for r in rows:
            if not isinstance(r, dict):
                continue
            typ = str(r.get("type") or "")
            if typ not in _IS_KEYS:
                continue
            d = str(r.get("date") or "")
            if len(d) < 7:
                continue
            y = d[:4]
            bucket = years.setdefault(y, {"quarters": set()})
            bucket["quarters"].add(d[:10])
            val = _fnum(r.get("value")) or 0.0
            key = _IS_KEYS[typ]
            bucket[key] = bucket.get(key, 0.0) + val

        equity_by_year: Dict[str, float] = {}
        try:
            bs = _get("TaiwanStockBalanceSheet", data_id=norm, start_date=start)
            for r in bs:
                if not isinstance(r, dict):
                    continue
                d = str(r.get("date") or "")
                if r.get("type") == "EquityAttributableToOwnersOfParent" and len(d) >= 7 and d[5:7] == "12":
                    val = _fnum(r.get("value"))
                    if val is not None:
                        equity_by_year[d[:4]] = val
        except Exception:  # noqa: BLE001
            equity_by_year = {}

        out: List[Dict[str, Any]] = []
        for y in sorted(years, reverse=True):
            b = years[y]
            nq = len(b.get("quarters") or ())
            rev = b.get("revenue")
            gp = b.get("gross_profit")
            op = b.get("operating_income")
            ni = b.get("net_income")
            eps = b.get("eps")
            eq = equity_by_year.get(y)
            roe = ((ni / eq * 100.0) if (ni is not None and eq not in (None, 0) and nq == 4) else None)
            out.append({
                "year": y,
                "quarters_count": nq,
                "annualized": nq == 4,
                "revenue": rev,
                "gross_profit": gp,
                "gross_margin_pct": _round((gp / rev * 100.0) if (gp is not None and rev not in (None, 0)) else None, 2),
                "operating_income": op,
                "operating_margin_pct": _round((op / rev * 100.0) if (op is not None and rev not in (None, 0)) else None, 2),
                "net_income": ni,
                "net_margin_pct": _round((ni / rev * 100.0) if (ni is not None and rev not in (None, 0)) else None, 2),
                "eps": _round(eps, 4),
                "equity": eq,
                "roe_pct": _round(roe, 2),
                "currency": "TWD",
            })
        return {
            "ok": True,
            "code": norm,
            "name": info["name"],
            "board": info["board"],
            "currency": "TWD",
            "years": out,
            "source": "FinMind:TaiwanStockFinancialStatements",
            "observed_at": _now_iso(),
        }
    except Exception as exc:  # noqa: BLE001
        return {"error": f"{type(exc).__name__}: {exc}", "code": norm, "currency": "TWD"}


def search_tw_stock(query: str) -> Dict[str, Any]:
    """Search TWSE / TPEx stocks by 4-digit code or (traditional Chinese) name."""
    q = str(query or "").strip()
    if not q:
        return {"error": "query must be non-empty"}
    try:
        rows = _get("TaiwanStockInfo")
        seen: Dict[str, Dict[str, Any]] = {}
        ql = q.lower()
        for r in rows:
            if not isinstance(r, dict):
                continue
            sid = str(r.get("stock_id") or "").strip()
            name = str(r.get("stock_name") or "").strip()
            if not sid:
                continue
            if not (q == sid or q in name or ql in sid.lower()):
                continue
            entry = seen.setdefault(sid, {
                "code": sid,
                "name": name or sid,
                "type": str(r.get("type") or ""),
                "board": {"twse": "上市", "tpex": "上柜"}.get(str(r.get("type") or ""), str(r.get("type") or "")),
                "industries": [],
            })
            cat = str(r.get("industry_category") or "").strip()
            if cat and cat not in entry["industries"]:
                entry["industries"].append(cat)
        results = [seen[k] for k in sorted(seen)]
        return {
            "ok": True,
            "query": q,
            "count": len(results),
            "results": results,
            "source": "FinMind:TaiwanStockInfo",
            "observed_at": _now_iso(),
        }
    except Exception as exc:  # noqa: BLE001
        return {"error": f"{type(exc).__name__}: {exc}", "query": q}
