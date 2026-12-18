# -*- coding: utf-8 -*-
"""Multi-source 'voice' reader — KOL × News × Crowd cross-view.

Three layers per query:

1. **KOL layer (signal)** — re-reads ``data/kol/digest/<date>.json`` files for
   the last N days, filters to items mentioning the ticker (cashtag /
   naked_ticker / text), groups by KOL category (macro / analyst / individual /
   live_trading / contrarian / permabull).
2. **News layer (facts)** — calls ``search_tools._handle_search_stock_news``
   for press-release / news-wire coverage.
3. **Crowd layer (noise / contrast)** — for A-share, calls
   ``sentiment_tools._handle_get_sentiment`` (东财热度 / 雪球粉丝 / 百度投票).
   For US/HK: not yet integrated; emits info slot.

Cross signals computed from the three layers:

- ``kol_silent_crowd_loud``: < 2 KOL mentions but A-share hot_rank in top 100
- ``kol_loud_crowd_silent``: ≥ 5 KOL mentions but not in any A-share hot list
- ``kol_bullish_crowd_bearish``: divergence between KOL action words and baidu_vote
- ``supply_chain_hits``: count of KOL action words matching supply-chain keywords

The skill is read-only — it reads existing digest files, not fetching fresh data.
For fresh data, run ``data_provider/kol/runner.py`` separately.

Handler never raises.
"""

from __future__ import annotations

import json
import logging
import re
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Dict, List, Optional

logger = logging.getLogger(__name__)

# Project root — derived from this file's location
_ROOT = Path(__file__).resolve().parents[3]
_DIGEST_DIR = _ROOT / "data" / "kol" / "digest"

SUPPLY_CHAIN_KEYWORDS = {
    "hbm", "dram", "nand", "ddr", "fab", "foundry", "wafer", "node",
    "capex", "hyperscaler", "hyperscalers",
    "bottleneck", "supply chain", "throughput", "lead time", "lead times",
    "scaling law", "scaling laws", "tariff", "tariffs",
    "export control", "export controls",
}


def _safe_call(fn, *args, **kwargs) -> Any:
    try:
        return fn(*args, **kwargs)
    except Exception as exc:  # noqa: BLE001
        return {"error": f"{type(exc).__name__}: {exc}"}


def _classify_market(code: str) -> str:
    c = (code or "").strip().upper()
    if c.startswith("HK") or c.endswith(".HK"):
        return "hk"
    if c.isdigit() and len(c) == 6:
        return "cn"
    if c.isalpha() and 1 <= len(c) <= 5:
        return "us"
    return "us"  # default for unrecognized → assume US ticker


def _matches_ticker(item: Dict[str, Any], ticker: str, aliases: Optional[List[str]] = None) -> bool:
    """Return True if item mentions the ticker via cashtag, naked ticker, or text alias."""
    tk = ticker.upper().strip()
    signal = item.get("signal", {}) or item.get("_signal", {})
    if tk in (signal.get("cashtags") or []):
        return True
    if tk in (signal.get("naked_tickers") or []):
        return True
    text = (item.get("text") or "").lower()
    if aliases:
        for a in aliases:
            if a.lower() in text:
                return True
    # last resort: literal ticker in text (case-sensitive to avoid common-word collisions)
    if re.search(rf"\b{re.escape(tk)}\b", item.get("text") or ""):
        return True
    return False


def _read_kol_digests(days: int) -> List[Dict[str, Any]]:
    """Read all digest files within the last ``days`` days."""
    out: List[Dict[str, Any]] = []
    if not _DIGEST_DIR.is_dir():
        return out
    cutoff = datetime.now().date() - timedelta(days=max(1, days))
    for path in sorted(_DIGEST_DIR.glob("*.json"), reverse=True):
        try:
            date_str = path.stem
            d = datetime.strptime(date_str, "%Y-%m-%d").date()
            if d < cutoff:
                break
            with path.open("r", encoding="utf-8") as f:
                data = json.load(f) or {}
            items = data.get("items", []) or []
            for item in items:
                # Inject digest date if missing
                item.setdefault("_digest_date", date_str)
            out.extend(items)
        except Exception as exc:  # noqa: BLE001
            logger.debug("read digest %s failed: %s", path, exc)
            continue
    return out


def _build_kol_layer(ticker: str, days: int, aliases: Optional[List[str]] = None) -> Dict[str, Any]:
    """Filter digest items to ticker matches and group by category."""
    all_items = _read_kol_digests(days)
    if not all_items:
        return {
            "info": f"no KOL digest files in last {days} days under {_DIGEST_DIR}; "
                    f"run `python -m data_provider.kol.runner --target all` to refresh",
            "total_mentions": 0,
            "by_category": {},
            "supply_chain_keyword_hits": [],
        }

    matched = [it for it in all_items if _matches_ticker(it, ticker, aliases)]

    by_category: Dict[str, List[Dict[str, Any]]] = {}
    supply_chain_hits: Dict[str, int] = {}
    for item in matched:
        cat = item.get("category", "unknown") or "unknown"
        signal = item.get("signal", {}) or item.get("_signal", {})
        compact = {
            "handle": item.get("handle"),
            "name": item.get("name"),
            "date": item.get("_digest_date") or item.get("created_at", "")[:10],
            "url": item.get("url"),
            "text_excerpt": (item.get("text") or "")[:300],
            "score": signal.get("score"),
            "actions": signal.get("actions", []),
        }
        by_category.setdefault(cat, []).append(compact)

        for action in signal.get("actions", []):
            if action in SUPPLY_CHAIN_KEYWORDS:
                supply_chain_hits[action] = supply_chain_hits.get(action, 0) + 1

    # Sort each category by score desc
    for cat in by_category:
        by_category[cat].sort(key=lambda x: x.get("score") or 0, reverse=True)

    return {
        "total_mentions": len(matched),
        "by_category": by_category,
        "supply_chain_keyword_hits": [
            {"keyword": k, "count": v}
            for k, v in sorted(supply_chain_hits.items(), key=lambda x: -x[1])
        ],
        "digest_window_days": days,
    }


_CACHE_MISS = object()


def _cache_get(cache: Any, key: str) -> Any:
    if cache is None:
        return _CACHE_MISS
    try:
        return cache.get(key, _CACHE_MISS)
    except Exception:  # noqa: BLE001
        return _CACHE_MISS


def _cache_set(cache: Any, key: str, value: Any) -> None:
    if cache is None:
        return
    try:
        cache[key] = value
    except Exception:  # noqa: BLE001
        pass


def _build_news_layer(
    ticker: str,
    name_hint: Optional[str] = None,
    cache: Any = None,
) -> Dict[str, Any]:
    """Call existing news search tool (reuses ``cache["news"]`` if provided)."""
    result = _cache_get(cache, "news")
    if result is _CACHE_MISS:
        try:
            from src.agent.tools.search_tools import _handle_search_stock_news
        except Exception as exc:  # noqa: BLE001
            result = {"error": f"news search not available: {exc}"}
        else:
            result = _safe_call(_handle_search_stock_news, ticker, name_hint or ticker)
        _cache_set(cache, "news", result)
    if isinstance(result, dict) and "error" in result:
        return result

    items = result.get("results", []) if isinstance(result, dict) else []
    return {"items": items[:10], "total": len(items)}


def _build_crowd_layer(ticker: str, market: str, cache: Any = None) -> Dict[str, Any]:
    """A-share: re-use sentiment_tools (reuses ``cache["sentiment"]``). US/HK: info slot."""
    if market != "cn":
        return {
            "info": "crowd layer not yet integrated for US/HK — Reddit/X public search planned for v2",
            "label": "noise — confirm only, do not use as signal",
        }

    result = _cache_get(cache, "sentiment")
    if result is _CACHE_MISS:
        try:
            from src.agent.tools.sentiment_tools import _handle_get_sentiment
        except Exception as exc:  # noqa: BLE001
            result = {"error": f"sentiment_tools import failed: {exc}"}
        else:
            result = _safe_call(_handle_get_sentiment, ticker)
        _cache_set(cache, "sentiment", result)
    if isinstance(result, dict) and "signals" in result:
        return {
            "signals": result["signals"],
            "label": "noise — confirm only, do not use as signal",
            "source": "akshare:sentiment_tools",
        }
    return result if isinstance(result, dict) else {"error": "unknown"}


def _compute_cross_signals(kol: Dict[str, Any], crowd: Dict[str, Any], market: str) -> List[Dict[str, Any]]:
    """Derive cross-layer flags."""
    signals: List[Dict[str, Any]] = []
    kol_mentions = kol.get("total_mentions", 0)
    sc_hits = sum(h.get("count", 0) for h in (kol.get("supply_chain_keyword_hits") or []))

    # Supply-chain structural flag
    if sc_hits >= 3:
        signals.append({
            "type": "supply_chain_structural",
            "flag": "structural_take_present",
            "explanation": f"{sc_hits} supply-chain keyword hits across KOL mentions — "
                           "structural / repricing angle is being discussed",
        })

    # Coverage gap signals (A-share only — crowd layer has hot_rank)
    if market == "cn" and isinstance(crowd, dict):
        crowd_signals = crowd.get("signals") or {}
        hot = crowd_signals.get("em_hot_rank") or {}
        hot_rank = hot.get("rank") if isinstance(hot, dict) else None

        if kol_mentions < 2 and isinstance(hot_rank, int) and hot_rank <= 100:
            signals.append({
                "type": "kol_silent_crowd_loud",
                "flag": "coverage_gap_or_noise",
                "kol_mentions": kol_mentions,
                "em_hot_rank": hot_rank,
                "explanation": "crowd is paying attention but our trusted KOLs aren't — "
                               "either roster gap or noise spike. Claude judges.",
            })

        if kol_mentions >= 5 and (hot is None or not isinstance(hot_rank, int)):
            signals.append({
                "type": "kol_loud_crowd_silent",
                "flag": "early_structural_take",
                "kol_mentions": kol_mentions,
                "explanation": "KOLs (esp. macro / supply-chain) talking; crowd hasn't caught up. "
                               "Possible leading signal.",
            })

        # Bullish / bearish divergence via baidu_vote
        baidu = crowd_signals.get("baidu_vote") or {}
        if isinstance(baidu, dict):
            bullish_pct = None
            for k, v in baidu.items():
                if "看涨" in str(k) or "bullish" in str(k).lower():
                    try:
                        bullish_pct = float(str(v).replace("%", "").strip())
                    except Exception:
                        pass
            if bullish_pct is not None:
                # Count KOL "buy / long" vs "sell / short" actions
                buy_words = {"bought", "buy", "long", "added", "loaded", "entering"}
                sell_words = {"sold", "sell", "short", "trimmed", "exiting"}
                buy_ct = 0
                sell_ct = 0
                for cat_items in (kol.get("by_category") or {}).values():
                    for it in cat_items:
                        for a in it.get("actions") or []:
                            if a in buy_words:
                                buy_ct += 1
                            elif a in sell_words:
                                sell_ct += 1
                kol_lean = "bullish" if buy_ct > sell_ct + 1 else "bearish" if sell_ct > buy_ct + 1 else "neutral"
                crowd_lean = "bullish" if bullish_pct > 60 else "bearish" if bullish_pct < 40 else "neutral"
                if kol_lean != "neutral" and crowd_lean != "neutral" and kol_lean != crowd_lean:
                    signals.append({
                        "type": f"kol_{kol_lean}_crowd_{crowd_lean}",
                        "flag": "potential_contrarian",
                        "kol_buy_count": buy_ct,
                        "kol_sell_count": sell_ct,
                        "crowd_bullish_pct": bullish_pct,
                        "explanation": f"KOL lean {kol_lean}, crowd lean {crowd_lean} — divergence.",
                    })

    return signals


# ============================================================================
# Public handler
# ============================================================================


def _handle_get_voice(
    ticker: str,
    days: int = 14,
    aliases: Optional[List[str]] = None,
    cache: Any = None,
) -> Dict[str, Any]:
    ticker = (ticker or "").strip()
    if not ticker:
        return {"error": "ticker is required"}

    market = _classify_market(ticker)
    name_hint = aliases[0] if aliases else None

    kol_layer = _build_kol_layer(ticker, days, aliases=aliases)
    news_layer = _build_news_layer(ticker, name_hint=name_hint, cache=cache)
    crowd_layer = _build_crowd_layer(ticker, market, cache=cache)
    cross = _compute_cross_signals(kol_layer, crowd_layer, market)

    return {
        "ticker": ticker,
        "market": market,
        "days": days,
        "as_of": datetime.now().strftime("%Y-%m-%dT%H:%M:%S"),
        "kol_layer": kol_layer,
        "news_layer": news_layer,
        "crowd_layer": crowd_layer,
        "cross_signals": cross,
    }
