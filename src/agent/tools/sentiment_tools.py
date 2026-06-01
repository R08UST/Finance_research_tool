# -*- coding: utf-8 -*-
"""Retail sentiment reader for A-shares.

Pulls heat / popularity rankings and per-code follower counts from akshare's
东财 / 雪球 / 百度 endpoints. None of these are deep NLP — they are crowd
counters (followers, vote tallies, hot-list rank). The agent reads the numbers
and trends as a soft sentiment proxy.

Returned shape::

    {
      "code": "600519",
      "signals": {
        "em_hot_rank":      {"rank": 12, "title": "贵州茅台"} | {"error": "..."},
        "xueqiu_followers": {"followers": 354123, "snapshot_at": "2026-05-08"} | {...},
        "baidu_vote":       {"bullish_pct": 68.4, "bearish_pct": 31.6} | {...}
      }
    }
"""

from __future__ import annotations

import logging
from datetime import datetime
from typing import Any, Dict, Optional

logger = logging.getLogger(__name__)


def _safe_call(fn, *args, **kwargs) -> Any:
    try:
        return fn(*args, **kwargs)
    except Exception as exc:  # noqa: BLE001
        return {"error": f"{type(exc).__name__}: {exc}"}


def _to_num(value: Any) -> Any:
    """Coerce akshare numeric-ish values (e.g. '3640753.0') to int/float."""
    try:
        f = float(value)
    except (TypeError, ValueError):
        return value
    return int(f) if f.is_integer() else f


def _to_pct(value: Any) -> Any:
    """Coerce a percentage cell like '68.4' or '68.4%' to a float."""
    if value is None:
        return None
    s = str(value).strip().replace("%", "")
    try:
        return float(s)
    except ValueError:
        return value


def _try_em_hot_rank(symbol: str) -> Dict[str, Any]:
    try:
        import akshare as ak  # type: ignore
    except Exception as exc:  # noqa: BLE001
        return {"error": f"akshare not installed: {exc}"}

    fn = getattr(ak, "stock_hot_rank_em", None)
    if fn is None:
        return {"error": "akshare.stock_hot_rank_em not available; upgrade akshare"}

    df = _safe_call(fn)
    if isinstance(df, dict) and "error" in df:
        return df
    if df is None or getattr(df, "empty", True):
        return {"error": "empty hot rank dataset"}

    code_col = next((c for c in df.columns if c in ("代码", "股票代码", "code")), None)
    name_col = next((c for c in df.columns if c in ("股票名称", "名称", "name")), None)
    rank_col = next((c for c in df.columns if c in ("当前排名", "排名", "rank")), None)

    if code_col is None:
        return {"error": "hot rank dataset missing code column"}

    target = symbol[-6:] if len(symbol) >= 6 and symbol[-6:].isdigit() else symbol
    matched = df[df[code_col].astype(str).str.endswith(target)]
    if matched.empty:
        return {"info": "not in current hot rank top list"}

    row = matched.iloc[0]
    return {
        "rank": int(row.get(rank_col)) if rank_col and str(row.get(rank_col)).isdigit() else row.get(rank_col),
        "title": str(row.get(name_col)) if name_col else None,
    }


def _try_xueqiu_followers(symbol: str) -> Dict[str, Any]:
    try:
        import akshare as ak  # type: ignore
    except Exception as exc:  # noqa: BLE001
        return {"error": f"akshare not installed: {exc}"}

    # akshare renamed this endpoint over releases. Current (1.18.x) name is
    # stock_hot_follow_xq; keep the legacy names as fallbacks.
    fn = (
        getattr(ak, "stock_hot_follow_xq", None)
        or getattr(ak, "stock_xueqiu_hot_follow", None)
        or getattr(ak, "stock_xueqiu_follow_em", None)
    )
    if fn is None:
        return {"error": "no xueqiu follower endpoint in this akshare build"}

    df = _safe_call(fn)
    if isinstance(df, dict) and "error" in df:
        return df
    if df is None or getattr(df, "empty", True):
        return {"error": "empty xueqiu follower dataset"}

    code_col = next((c for c in df.columns if c in ("代码", "股票代码", "code", "symbol")), None)
    # stock_hot_follow_xq exposes the follower count under 关注; older builds use 粉丝.
    follow_col = next(
        (c for c in df.columns if c in ("关注", "粉丝", "followers") or "粉丝" in c or "关注" in c),
        None,
    )

    if code_col is None or follow_col is None:
        return {"error": "xueqiu dataset missing required columns"}

    target = symbol[-6:] if len(symbol) >= 6 and symbol[-6:].isdigit() else symbol
    matched = df[df[code_col].astype(str).str.endswith(target)]
    if matched.empty:
        return {"info": "not in xueqiu hot follow list"}

    return {
        "followers": _to_num(matched.iloc[0][follow_col]),
        "snapshot_at": datetime.now().strftime("%Y-%m-%d"),
    }


def _try_baidu_vote(symbol: str) -> Dict[str, Any]:
    try:
        import akshare as ak  # type: ignore
    except Exception as exc:  # noqa: BLE001
        return {"error": f"akshare not installed: {exc}"}

    fn = getattr(ak, "stock_zh_vote_baidu", None)
    if fn is None:
        return {"error": "akshare.stock_zh_vote_baidu not available"}

    target = symbol[-6:] if len(symbol) >= 6 and symbol[-6:].isdigit() else symbol
    # akshare's valid indicators are {"指数", "股票"} (older "今日" is rejected
    # with a KeyError). An A-share quote is "股票".
    df = _safe_call(fn, symbol=target, indicator="股票")
    if isinstance(df, dict) and "error" in df:
        # last-ditch: default signature (indicator="指数")
        df = _safe_call(fn, symbol=target)
    if isinstance(df, dict) and "error" in df:
        return df
    if df is None or getattr(df, "empty", True):
        return {"info": "no baidu vote data for this symbol"}

    return _parse_baidu_vote(df)


def _parse_baidu_vote(df) -> Dict[str, Any]:
    """Parse the baidu gushitong vote frame into a sentiment dict.

    Current akshare schema is one row per period with columns
    ``周期 / 看涨 / 看跌 / 看涨比例 / 看跌比例``. We surface the weekly split as
    the headline bullish/bearish percentages and keep every period under
    ``by_period``. Falls back to a generic key/value flatten for older shapes.
    """
    cols = set(getattr(df, "columns", []))
    if {"看涨", "看跌"}.issubset(cols):
        periods: Dict[str, Any] = {}
        headline: Dict[str, Any] = {}
        for _, row in df.iterrows():
            period = str(row.get("周期", "")).strip()
            entry = {
                "bullish": _to_num(row.get("看涨")),
                "bearish": _to_num(row.get("看跌")),
                "bullish_pct": _to_pct(row.get("看涨比例")),
                "bearish_pct": _to_pct(row.get("看跌比例")),
            }
            if period:
                periods[period] = entry
            if period in ("week", "周", "本周") and not headline:
                headline = entry
        if not headline and periods:
            headline = next(iter(periods.values()))
        return {**headline, "by_period": periods} if headline else {"by_period": periods}

    # Fallback: generic key/value flatten (older / unknown schema)
    out: Dict[str, Any] = {}
    for _, row in df.iterrows():
        key = str(row.iloc[0]).strip() if len(row) > 0 else ""
        val = row.iloc[1] if len(row) > 1 else None
        if key:
            out[key] = val
    return out


def _handle_get_sentiment(code: str) -> Dict[str, Any]:
    code = (code or "").strip()
    if not code:
        return {"error": "code is required"}

    symbol = code
    if symbol.upper().startswith(("SH", "SZ")):
        symbol = symbol[2:]

    signals: Dict[str, Any] = {
        "em_hot_rank": _try_em_hot_rank(symbol),
        "xueqiu_followers": _try_xueqiu_followers(symbol),
        "baidu_vote": _try_baidu_vote(symbol),
    }

    return {
        "code": code,
        "as_of": datetime.now().strftime("%Y-%m-%dT%H:%M:%S"),
        "signals": signals,
    }
