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


def _try_akshare_notice(symbol: str) -> Optional[Dict[str, Any]]:
    """Try ``ak.stock_notice_report(symbol=...)`` style endpoints.

    akshare's exact function name has rotated over the years; we try a few.
    """
    try:
        import akshare as ak  # type: ignore
    except Exception as exc:  # noqa: BLE001
        logger.info("akshare unavailable: %s", exc)
        return None

    candidates = [
        ("stock_notice_report", {"symbol": symbol}),
        ("stock_zh_a_disclosure_report_cninfo", {"symbol": symbol}),
        ("stock_zh_a_disclosure_relation_cninfo", {"symbol": symbol}),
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

    result = _try_akshare_notice(symbol)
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
