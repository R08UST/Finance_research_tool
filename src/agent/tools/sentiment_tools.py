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
        "baidu_vote":       {"bullish_pct": 68.4, "bearish_pct": 31.6} | {...},
        "margin_financing": {"as_of": "2026-12-17", "margin_balance": ..., "margin_net_buy": ...} | {...}
      }
    }
"""

from __future__ import annotations

import logging
import time
from datetime import datetime
from typing import Any, Dict, List, Optional

logger = logging.getLogger(__name__)

# A real browser UA + Referer. Eastmoney's emappdata host tolerates header-less
# requests but throttles them; Baidu's gushitong WAF blocks on TLS fingerprint
# (see _fetch_baidu_vote_raw) so the UA alone is not enough there.
_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
)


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


def _fetch_em_hot_rank_list() -> List[Dict[str, Any]]:
    """Return the 东财人气榜 top-100 as a list of ``{"sc": "SH600519", "rk": 72}``.

    akshare's ``stock_hot_rank_em`` makes a second GET to
    ``push2.eastmoney.com/api/qt/ulist.np/get`` (with a malformed, oversized
    ``secids`` query) purely to decorate the list with prices/names. That host
    rate-limits and drops the connection (``RemoteDisconnected``), so the whole
    call fails even though the rank itself lives in this first POST. We hit the
    ranking endpoint directly and resolve names locally instead.
    """
    import requests  # akshare hard-depends on it, so it's always importable

    url = "https://emappdata.eastmoney.com/stockrank/getAllCurrentList"
    payload = {
        "appId": "appId01",
        "globalId": "786e4c21-70dc-435a-93bb-38",
        "marketType": "",
        "pageNo": 1,
        "pageSize": 100,
    }
    headers = {"User-Agent": _UA, "Referer": "https://guba.eastmoney.com/rank/"}

    last_exc: Optional[Exception] = None
    for attempt in range(3):  # the host throttles; a couple of retries clears it
        try:
            r = requests.post(url, json=payload, headers=headers, timeout=15)
            r.raise_for_status()
            data = (r.json() or {}).get("data") or []
            if data:
                return data
        except Exception as exc:  # noqa: BLE001
            last_exc = exc
        time.sleep(0.6 * (attempt + 1))
    if last_exc is not None:
        raise last_exc
    return []


def _try_em_hot_rank(symbol: str) -> Dict[str, Any]:
    try:
        rows = _fetch_em_hot_rank_list()
    except Exception as exc:  # noqa: BLE001
        return {"error": f"{type(exc).__name__}: {exc}"}

    if not rows:
        return {"error": "empty hot rank dataset"}

    target = symbol[-6:] if len(symbol) >= 6 and symbol[-6:].isdigit() else symbol
    matched = next((row for row in rows if str(row.get("sc", "")).endswith(target)), None)
    if matched is None:
        return {"info": "not in current hot rank top list"}

    rank = matched.get("rk")
    return {
        "rank": _to_num(rank),
        "title": _resolve_name(target),
    }


def _resolve_name(code: str) -> Optional[str]:
    """Best-effort code -> name from the shared static map (rank, not name, is
    the signal; push2 enrichment is too flaky to depend on)."""
    try:
        from src.data.stock_mapping import STOCK_NAME_MAP  # type: ignore

        return STOCK_NAME_MAP.get(code)
    except Exception:  # noqa: BLE001
        return None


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


def _fetch_baidu_vote_raw(symbol: str, finance_type: str = "stock") -> List[Dict[str, Any]]:
    """Return Baidu gushitong's raw ``voteRes`` list for one symbol.

    Baidu's ``finance.pae.baidu.com/vapi/v1/*`` WAF blocks the stdlib
    ``requests`` TLS/JA3 fingerprint with a header-proof ``403`` (empty body),
    which is why akshare's ``stock_zh_vote_baidu`` now fails with a
    ``JSONDecodeError``. curl_cffi impersonates a real Chrome handshake and
    sails through (akshare's own news_baidu already does this). A single call
    returns all of day/week/month/year.
    """
    from curl_cffi import requests as creq  # type: ignore

    url = "https://finance.pae.baidu.com/vapi/v1/stockvoterecords"
    params = {
        "code": symbol,
        "market": "ab",
        "finance_type": finance_type,
        "select_type": "week",
        "from_smart_app": "0",
        "method": "query",
        "finClientType": "pc",
    }
    headers = {
        "User-Agent": _UA,
        "Accept": "application/vnd.finance-web.v1+json, application/json",
        "Referer": f"https://gushitong.baidu.com/stock/ab-{symbol}",
    }
    r = creq.get(url, params=params, headers=headers, impersonate="chrome110", timeout=20)
    r.raise_for_status()
    data_json = r.json() or {}
    return (
        data_json.get("Result", {})
        .get("voteRecords", {})
        .get("voteRes", [])
    )


def _try_baidu_vote(symbol: str) -> Dict[str, Any]:
    target = symbol[-6:] if len(symbol) >= 6 and symbol[-6:].isdigit() else symbol

    # Primary path: hit the endpoint directly with a Chrome TLS fingerprint.
    try:
        vote_res = _fetch_baidu_vote_raw(target)
        if vote_res:
            parsed = _parse_baidu_vote_raw(vote_res)
            if parsed:
                return parsed
    except Exception as primary_exc:  # noqa: BLE001
        logger.debug("baidu vote direct fetch failed: %s", primary_exc)
        # Fall back to akshare (works only on builds that already impersonate).
        fallback = _try_baidu_vote_akshare(target)
        if "error" not in fallback:
            return fallback
        return {"error": f"{type(primary_exc).__name__}: {primary_exc}"}

    return {"info": "no baidu vote data for this symbol"}


def _try_baidu_vote_akshare(target: str) -> Dict[str, Any]:
    try:
        import akshare as ak  # type: ignore
    except Exception as exc:  # noqa: BLE001
        return {"error": f"akshare not installed: {exc}"}

    fn = getattr(ak, "stock_zh_vote_baidu", None)
    if fn is None:
        return {"error": "akshare.stock_zh_vote_baidu not available"}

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


def _parse_baidu_vote_raw(vote_res: List[Dict[str, Any]]) -> Dict[str, Any]:
    """Parse Baidu's raw ``voteRes`` (``voteUp / voteDown / voteUpRate /
    voteDownRate`` per ``type`` in day/week/month/year) into our sentiment dict.

    The weekly split is the headline; every period is kept under ``by_period``
    keyed by the English ``type`` to match the legacy akshare-parsed shape.
    """
    periods: Dict[str, Any] = {}
    headline: Dict[str, Any] = {}
    for item in vote_res:
        period = str(item.get("type", "")).strip()
        entry = {
            "bullish": _to_num(item.get("voteUp")),
            "bearish": _to_num(item.get("voteDown")),
            "bullish_pct": _to_pct(item.get("voteUpRate")),
            "bearish_pct": _to_pct(item.get("voteDownRate")),
        }
        if period:
            periods[period] = entry
        if period == "week" and not headline:
            headline = entry
    if not headline and periods:
        headline = next(iter(periods.values()))
    return {**headline, "by_period": periods} if headline else {}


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


def _fetch_margin_financing_payload(symbol: str) -> Dict[str, Any]:
    """Fetch A-share margin financing & securities lending snapshot (融资融券)."""
    from data_provider.fundamental_adapter import AkshareFundamentalAdapter

    return AkshareFundamentalAdapter().get_margin_financing(symbol)


def _try_margin_financing(symbol: str) -> Dict[str, Any]:
    target = (symbol or "").strip().upper()
    if "." in target:
        target = target.split(".", 1)[0]
    if target.startswith(("SH", "SZ", "BJ")):
        target = target[2:]
    res = _safe_call(_fetch_margin_financing_payload, target)
    if not isinstance(res, dict):
        return {"error": "unexpected margin financing response"}
    return res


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
        "margin_financing": _try_margin_financing(symbol),
    }

    return {
        "code": code,
        "as_of": datetime.now().strftime("%Y-%m-%dT%H:%M:%S"),
        "signals": signals,
    }
