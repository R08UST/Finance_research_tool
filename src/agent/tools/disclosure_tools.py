# -*- coding: utf-8 -*-
"""Disclosure / corporate filings reader.

Pulls 公告 listings for an A-share / HK / US code. Tries multiple akshare
endpoints with graceful fallback so a single missing API surface doesn't
poison the bundle.

Returned shape::

    {
      "code": "600519",
      "source": "akshare:stock_notice_report",
      "items": [
        {"date": "2026-04-30", "title": "...", "type": "...", "url": "..."},
        ...
      ],
      "total": 12
    }

Or, on full failure::

    {"error": "..."}
"""

from __future__ import annotations

import logging
from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional

logger = logging.getLogger(__name__)


def _normalize_date(val: Any) -> Optional[str]:
    if val is None:
        return None
    s = str(val).strip()
    if not s or s.lower() in {"nan", "nat"}:
        return None
    # akshare returns mixed date formats; pass through if already YYYY-MM-DD
    if len(s) >= 10 and s[4] in "-/":
        return s[:10].replace("/", "-")
    return s


def _filter_by_days(items: List[Dict[str, Any]], days: int) -> List[Dict[str, Any]]:
    if not days or days <= 0:
        return items
    cutoff = datetime.now().date() - timedelta(days=days)
    out: List[Dict[str, Any]] = []
    for item in items:
        date_str = item.get("date")
        if not date_str:
            out.append(item)
            continue
        try:
            d = datetime.strptime(date_str[:10], "%Y-%m-%d").date()
        except ValueError:
            out.append(item)
            continue
        if d >= cutoff:
            out.append(item)
    return out


def _try_akshare_notice(symbol: str, days: int = 90) -> Optional[Dict[str, Any]]:
    """Try akshare per-stock disclosure endpoints with sensible date windows.

    History / gotchas:
    - ``stock_notice_report`` is NOT a per-stock endpoint despite the name —
      its ``symbol`` argument is a category label ('全部' / '财务报告' / '资产
      重组' / etc.), so passing a 6-digit stock code throws KeyError. Removed
      from the candidate list.
    - ``stock_zh_a_disclosure_report_cninfo`` accepts a code, but its default
      ``start_date`` / ``end_date`` are hardcoded to 2023-06-18 → 2023-12-19
      in akshare. Without explicit dates it silently returns stale/empty
      data. We now derive the window from ``days``.
    - ``stock_individual_notice_report`` (东财) takes ``security=<code>`` and
      returns the richest schema (includes 公告类型). Make it the primary
      source; fall back to cninfo only if eastmoney is down.
    """
    try:
        import akshare as ak  # type: ignore
    except Exception as exc:  # noqa: BLE001
        logger.info("akshare unavailable: %s", exc)
        return None

    end_date = datetime.now().strftime("%Y%m%d")
    start_date = (datetime.now() - timedelta(days=max(days, 1))).strftime("%Y%m%d")

    candidates = [
        # Eastmoney per-stock notices — preferred (has 公告类型 column).
        # akshare API: stock_individual_notice_report(security, symbol='全部',
        # begin_date=None, end_date=None). 'symbol' here is the category filter.
        (
            "stock_individual_notice_report",
            {"security": symbol, "symbol": "全部",
             "begin_date": start_date, "end_date": end_date},
        ),
        # Cninfo fallback — schema lacks 公告类型 but coverage is broad.
        (
            "stock_zh_a_disclosure_report_cninfo",
            {"symbol": symbol, "market": "沪深京",
             "start_date": start_date, "end_date": end_date},
        ),
    ]

    for fn_name, kwargs in candidates:
        fn = getattr(ak, fn_name, None)
        if fn is None:
            continue
        try:
            df = fn(**kwargs)
        except Exception as exc:  # noqa: BLE001
            logger.info("akshare %s(%s) failed: %s", fn_name, kwargs, exc)
            continue
        if df is None or getattr(df, "empty", True):
            continue

        items: List[Dict[str, Any]] = []
        cols = {c.lower(): c for c in df.columns}

        def _col(*names: str) -> Optional[str]:
            for n in names:
                if n in df.columns:
                    return n
                if n.lower() in cols:
                    return cols[n.lower()]
            return None

        title_col = _col("公告标题", "标题", "title", "报告标题")
        date_col = _col("公告日期", "日期", "date", "公告时间")
        type_col = _col("公告类型", "类型", "type")
        url_col = _col("链接", "url", "公告链接", "下载地址")

        for _, row in df.iterrows():
            items.append({
                "date": _normalize_date(row.get(date_col)) if date_col else None,
                "title": str(row.get(title_col)).strip() if title_col else None,
                "type": str(row.get(type_col)).strip() if type_col else None,
                "url": str(row.get(url_col)).strip() if url_col else None,
            })

        return {"source": f"akshare:{fn_name}", "items": items}

    return None


def _handle_get_disclosures(code: str, days: int = 90, limit: int = 30) -> Dict[str, Any]:
    code = (code or "").strip()
    if not code:
        return {"error": "code is required"}

    # Normalize: akshare's notice endpoints want bare 6-digit symbols for A-share.
    symbol = code
    if symbol.upper().startswith(("SH", "SZ")):
        symbol = symbol[2:]

    result = _try_akshare_notice(symbol, days=days)
    if result is None:
        return {
            "error": (
                "no disclosure source available; install latest akshare "
                "(`pip install -U akshare`) and try again, or check that "
                "the code is a valid A-share."
            ),
            "code": code,
        }

    items = result["items"]
    items = _filter_by_days(items, days)
    if limit and len(items) > limit:
        items = items[:limit]

    return {
        "code": code,
        "source": result["source"],
        "items": items,
        "total": len(items),
        "window_days": days,
    }
