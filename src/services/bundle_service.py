# -*- coding: utf-8 -*-
"""Composite fetch engine for the ``ai_cli bundle`` command.

One research request = one shared in-call snapshot:

- A per-call cache keyed by ``(code, slot_key)`` guarantees each underlying
  data source is fetched at most once per code, even when several slots need
  the same raw data.
- History is fetched once at the longest window needed by the profile; the
  ``trend`` slot is computed from that same DataFrame instead of re-fetching
  K-line data inside ``analysis_tools``.
- ``voice`` receives a cache adapter so its internal ``sentiment`` / ``news``
  calls reuse (and populate) the same per-call cache used by the top-level
  ``sentiment`` slot.

Every slot carries a ``slot_meta`` entry (status / source / observed_at /
fetched_at / retryable / recovery) and each profile result has a
``sufficiency`` block (complete / degraded / insufficient).
"""

from __future__ import annotations

import inspect
import json
import logging
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

logger = logging.getLogger(__name__)

_CST = timezone(timedelta(hours=8))

# Same classifier constants as ai_cli.cli (kept local to avoid a circular import).
_ETF_PREFIXES = ("51", "52", "56", "58", "15", "16", "18")
_OPEN_FUND_PREFIXES = (
    "519", "110", "070", "040", "080", "090", "217", "270", "320",
    "470", "481", "540", "590",
)

DETAIL_LEVELS = ("summary", "evidence", "full")

PROFILES: Dict[str, Dict[str, Any]] = {
    "snapshot": {
        "description": "快速看价：quote + trend（内部共用一次 60d 历史拉取）",
        "slots": ["quote", "trend"],
        "history_days": 60,
        "critical": ["quote"],
        "slot_days": {},
    },
    "watch": {
        "description": "每日盯盘：quote + 70d history + trend + chip + 30d disclosure + sentiment",
        "slots": ["quote", "history", "trend", "chip", "disclosure", "sentiment"],
        "history_days": 70,
        "critical": ["quote", "chip", "disclosure"],
        "slot_days": {"disclosure": 30},
    },
    "screen": {
        "description": "快筛：quote + quality_screen + valuation + 30d disclosure",
        "slots": ["quote", "quality_screen", "valuation", "disclosure"],
        "history_days": 0,
        "critical": ["quote", "quality_screen", "valuation"],
        "slot_days": {"disclosure": 30},
    },
    "pulse": {
        "description": "异动归因：quote + 65d history + trend + capital_flow + chip + 14d disclosure + sentiment + voice + benchmark",
        "slots": [
            "quote", "history", "trend", "capital_flow", "chip",
            "disclosure", "sentiment", "voice", "benchmark",
        ],
        "history_days": 65,
        "critical": ["quote", "history", "benchmark"],
        "slot_days": {"disclosure": 14},
    },
    "earnings": {
        "description": "财报：quote + earnings + estimates + 60d disclosure（A 股）或 SEC filings（美股）",
        "slots": ["quote", "earnings", "estimates", "disclosure", "funda"],
        "history_days": 0,
        "critical": ["quote", "earnings", "estimates", "disclosure", "funda"],
        "slot_days": {"disclosure": 60},
    },
    "deep": {
        "description": "深研：quote + 252d history + trend + quality_screen + valuation + estimates + earnings + disclosure/funda + sentiment/voice",
        "slots": [
            "quote", "history", "trend", "quality_screen", "valuation",
            "estimates", "earnings", "disclosure", "funda", "sentiment", "voice",
        ],
        "history_days": 252,
        "critical": ["quote", "history", "trend", "valuation", "quality_screen"],
        "slot_days": {"disclosure": 60},
    },
}

DEFAULT_SOURCE: Dict[str, str] = {
    "quote": "fetcher_manager:realtime_quote",
    "history": "history_loader",
    "trend": "stock_analyzer",
    "chip": "fetcher_manager:chip_distribution",
    "disclosure": "akshare:disclosure",
    "sentiment": "akshare:sentiment",
    "voice": "kol_digest+news+sentiment",
    "benchmark": "market_tools:indices",
    "capital_flow": "fetcher_manager:capital_flow",
    "quality_screen": "quality_tools",
    "valuation": "valuation_service",
    "estimates": "estimate_tools",
    "earnings": "earnings_tools",
    "funda": "sec_edgar",
}

_RECOVERY_FAILED = (
    "稍后重试；检查网络/代理或数据源限流（可运行 scripts/fin doctor --offline 自检）"
)
_RECOVERY_MISSING = (
    "未取得数据：核对代码/市场，或补跑对应原子子命令（scripts/fin describe <subcommand>）"
)

_MISSING = object()


def _now_iso() -> str:
    return datetime.now(_CST).isoformat(timespec="seconds")


# ---------------------------------------------------------------------------
# Code classification
# ---------------------------------------------------------------------------


def classify_kind(code: str) -> str:
    c = (code or "").strip()
    if not (c.isdigit() and len(c) == 6):
        return "stock"
    if c.startswith(_OPEN_FUND_PREFIXES):
        return "fund"
    if c.startswith(_ETF_PREFIXES):
        return "etf"
    return "stock"


def classify_market(code: str) -> str:
    c = (code or "").strip().upper()
    if c.startswith("HK") or c.endswith(".HK"):
        return "hk"
    if c.isdigit() and len(c) == 6:
        return "cn"
    return "us"


def profile_descriptions() -> List[Dict[str, Any]]:
    """Metadata exposed through ``fin capabilities`` (no heavy imports)."""
    out: List[Dict[str, Any]] = []
    for name, spec in PROFILES.items():
        out.append({
            "name": name,
            "description": spec["description"],
            "slots": list(spec["slots"]),
            "history_days": spec["history_days"],
            "critical_slots": list(spec["critical"]),
            "slot_days": dict(spec.get("slot_days") or {}),
            "default_detail": "summary",
            "detail_levels": list(DETAIL_LEVELS),
        })
    return out


# ---------------------------------------------------------------------------
# Shared in-call cache
# ---------------------------------------------------------------------------


class _SlotCacheView:
    """Dict-like adapter over the per-call cache for a single code.

    ``voice_tools`` reads/writes ``"sentiment"`` and ``"news"``; both map to
    the same ``(code, slot_key)`` entries used by the bundle engine itself.
    """

    def __init__(self, cache: Dict[Tuple[str, str], Any], code: str) -> None:
        self._cache = cache
        self._code = code

    def get(self, key: str, default: Any = None) -> Any:
        return self._cache.get((self._code, key), default)

    def __contains__(self, key: object) -> bool:
        return (self._code, key) in self._cache

    def __getitem__(self, key: str) -> Any:
        return self._cache[(self._code, key)]

    def __setitem__(self, key: str, value: Any) -> None:
        self._cache[(self._code, key)] = value


class _BundleContext:
    """Per-code fetch context with an in-call shared cache."""

    def __init__(
        self,
        code: str,
        kind: str,
        market: str,
        profile: str,
        history_days: int,
    ) -> None:
        self.code = code
        self.kind = kind
        self.market = market
        self.profile = profile
        self.history_days = int(history_days or 0)
        self.cache: Dict[Tuple[str, str], Any] = {}

    @staticmethod
    def _safe(fn: Callable[[], Any]) -> Any:
        try:
            return fn()
        except Exception as exc:  # noqa: BLE001
            logger.warning("bundle fetch raised: %s", exc, exc_info=True)
            return {"error": f"{type(exc).__name__}: {exc}"}

    def _cached(self, slot_key: str, fn: Callable[[], Any]) -> Any:
        key = (self.code, slot_key)
        if key in self.cache:
            return self.cache[key]
        result = self._safe(fn)
        self.cache[key] = result
        return result

    # -- raw handlers (resolved lazily so monkeypatching works) ------------

    def _raw_quote(self) -> Any:
        from src.agent.tools import data_tools
        return data_tools._handle_get_realtime_quote(self.code)

    def _raw_history(self) -> Any:
        from src.agent.tools import data_tools
        return data_tools._handle_get_daily_history(self.code, days=self.history_days)

    def _raw_chip(self) -> Any:
        from src.agent.tools import data_tools
        return data_tools._handle_get_chip_distribution(self.code)

    def _raw_capital_flow(self) -> Any:
        from src.agent.tools import data_tools
        return data_tools._handle_get_capital_flow(self.code)

    def _raw_disclosure(self, days: int) -> Any:
        from src.agent.tools import disclosure_tools
        return disclosure_tools._handle_get_disclosures(self.code, days=days, limit=30)

    def _raw_sentiment(self) -> Any:
        from src.agent.tools import sentiment_tools
        return sentiment_tools._handle_get_sentiment(self.code)

    def _raw_quality(self) -> Any:
        from src.agent.tools import quality_tools
        return quality_tools.screen_quality(self.code)

    def _raw_valuation(self) -> Any:
        from src.agent.tools import valuation_tools
        return valuation_tools._handle_get_valuation(self.code)

    def _raw_estimates(self) -> Any:
        from src.agent.tools import estimate_tools
        return estimate_tools._handle_get_estimates(self.code)

    def _raw_earnings(self) -> Any:
        from src.agent.tools import earnings_tools
        return earnings_tools._handle_get_earnings(self.code, mode="auto")

    def _raw_funda(self) -> Any:
        from src.agent.tools import funda_tools
        return funda_tools._handle_get_sec_filings(
            self.code, types=["10-K", "10-Q", "8-K"], limit=10,
        )

    def _raw_benchmark(self) -> Any:
        from src.agent.tools import market_tools
        region = "us" if self.market == "us" else "cn"
        return market_tools._handle_get_market_indices(region=region)

    def _raw_voice(self) -> Any:
        from src.agent.tools import voice_tools
        fn = voice_tools._handle_get_voice
        view = _SlotCacheView(self.cache, self.code)
        if _accepts_kw(fn, "cache"):
            return fn(self.code, cache=view)
        return fn(self.code)

    def _raw_trend(self, history_raw: Any) -> Any:
        from src.agent.tools import analysis_tools
        fn = analysis_tools._handle_analyze_trend
        df = _history_to_df(history_raw)
        if df is None or df.empty:
            if isinstance(history_raw, dict) and history_raw.get("error"):
                return {"error": history_raw.get("error")}
            return {"error": f"No historical data available for trend analysis on {self.code}"}
        if _accepts_kw(fn, "df"):
            return fn(self.code, df=df)
        return fn(self.code)

    # -- cached slot fetchers ---------------------------------------------

    def _history_raw(self) -> Any:
        return self._cached("history", self._raw_history)

    def fetch_slot(self, slot: str) -> Any:
        if slot == "quote":
            return self._cached("quote", self._raw_quote)
        if slot == "history":
            return self._cached("history", self._raw_history)
        if slot == "trend":
            history_raw = self._cached("history", self._raw_history)
            return self._cached("trend", lambda: self._raw_trend(history_raw))
        if slot == "chip":
            return self._cached("chip", self._raw_chip)
        if slot == "capital_flow":
            return self._cached("capital_flow", self._raw_capital_flow)
        if slot == "disclosure":
            days = int((PROFILES.get(self.profile, {}).get("slot_days") or {}).get("disclosure", 90))
            return self._cached("disclosure", lambda: self._raw_disclosure(days))
        if slot == "sentiment":
            return self._cached("sentiment", self._raw_sentiment)
        if slot == "voice":
            return self._cached("voice", self._raw_voice)
        if slot == "benchmark":
            return self._cached("benchmark", self._raw_benchmark)
        if slot == "quality_screen":
            return self._cached("quality_screen", self._raw_quality)
        if slot == "valuation":
            return self._cached("valuation", self._raw_valuation)
        if slot == "estimates":
            return self._cached("estimates", self._raw_estimates)
        if slot == "earnings":
            return self._cached("earnings", self._raw_earnings)
        if slot == "funda":
            return self._cached("funda", self._raw_funda)
        return {"error": f"unknown bundle slot: {slot}"}


def _accepts_kw(fn: Callable[..., Any], name: str) -> bool:
    try:
        sig = inspect.signature(fn)
    except (TypeError, ValueError):
        return False
    for p in sig.parameters.values():
        if p.kind == inspect.Parameter.VAR_KEYWORD:
            return True
        if p.name == name and p.kind in (
            inspect.Parameter.POSITIONAL_OR_KEYWORD,
            inspect.Parameter.KEYWORD_ONLY,
        ):
            return True
    return False


def _history_to_df(history_raw: Any) -> Any:
    if not isinstance(history_raw, dict):
        return None
    records = history_raw.get("data")
    if not isinstance(records, list) or not records:
        return None
    try:
        import pandas as pd
        rows = [r for r in records if isinstance(r, dict)]
        if not rows:
            return None
        df = pd.DataFrame(rows)
        if df.empty or "date" not in df.columns or "close" not in df.columns:
            return None
        for col in ("open", "high", "low", "close", "volume"):
            if col in df.columns:
                df[col] = pd.to_numeric(df[col], errors="coerce")
        df["date"] = df["date"].astype(str)
        return df.dropna(subset=["close"]).reset_index(drop=True)
    except Exception:  # noqa: BLE001
        logger.warning("bundle: failed to build trend DataFrame", exc_info=True)
        return None


# ---------------------------------------------------------------------------
# Slot applicability / status / metadata
# ---------------------------------------------------------------------------


def _not_applicable_reason(slot: str, market: str, kind: str) -> Optional[str]:
    if kind == "fund":
        return (
            "开放式基金（kind=fund）没有 OHLCV / 技术面 / 股票财务字段；"
            "请用 scripts/fin stock-data --codes <fund> 查看 nav / holdings"
        )
    if slot in ("quote", "history", "trend"):
        return None
    if slot == "chip":
        if market != "cn" or kind != "stock":
            return f"{slot} 仅支持 A 股个股"
        return None
    if slot == "capital_flow":
        if market != "cn" or kind not in ("stock", "etf"):
            return "capital_flow 仅支持 A 股个股 / 场内 ETF"
        return None
    if slot in ("disclosure", "sentiment"):
        if market != "cn" or kind != "stock":
            return f"{slot} 仅支持 A 股个股"
        return None
    if slot in ("valuation", "quality_screen", "estimates", "earnings"):
        if kind != "stock":
            return f"{slot} 仅支持个股（ETF / 基金无对应财务字段）"
        return None
    if slot == "funda":
        if market != "us" or kind != "stock":
            return "SEC EDGAR（funda）仅支持美股个股"
        return None
    if slot == "voice":
        if kind != "stock":
            return "voice（KOL × News × Crowd）仅支持个股 / 主题"
        return None
    if slot == "benchmark":
        return None
    return None


def _valuation_has_usable_method(raw: Dict[str, Any]) -> bool:
    """True when at least one valuation method returned real output (not empty/info-only)."""
    methods = raw.get("methods")
    if not isinstance(methods, dict) or not methods:
        return False
    for mval in methods.values():
        if not isinstance(mval, dict) or mval.get("error"):
            continue
        if isinstance(mval.get("scenarios"), dict) and mval["scenarios"]:
            return True
        useful_keys = [
            k for k, v in mval.items()
            if k not in ("info", "status", "inputs", "scenarios", "rubric", "note", "notes")
            and v not in (None, "", [], {})
        ]
        if useful_keys:
            return True
    return False


def _detect_status(slot: str, raw: Any) -> str:
    if not isinstance(raw, dict) or not raw:
        return "missing"
    if raw.get("error"):
        return "failed"
    if raw.get("not_applicable"):
        return "not_applicable"
    if slot == "history":
        data = raw.get("data")
        return "ok" if isinstance(data, list) and data else "missing"
    if slot == "benchmark":
        indices = raw.get("indices")
        return "ok" if isinstance(indices, list) and indices else "missing"
    if slot == "valuation" and not _valuation_has_usable_method(raw):
        return "missing"
    if raw.get("status") == "not_supported":
        return "not_applicable"
    if slot in ("capital_flow",) and raw.get("status") == "not_supported":
        return "not_applicable"
    # A pure informational placeholder (no payload) = missing data.
    payload_keys = [
        k for k in raw.keys()
        if k not in ("code", "as_of", "ticker", "market", "days", "info")
    ]
    if not payload_keys:
        return "missing"
    if slot == "quote" and raw.get("price") is None and not raw.get("name"):
        return "missing"
    return "ok"


def _extract_source(slot: str, raw: Any) -> Optional[str]:
    if isinstance(raw, dict):
        for key in ("source", "calendar_source"):
            val = raw.get(key)
            if isinstance(val, str) and val:
                return val
        if slot == "voice":
            crowd = raw.get("crowd_layer")
            if isinstance(crowd, dict) and isinstance(crowd.get("source"), str):
                return crowd["source"]
        if slot == "sentiment":
            return "akshare:sentiment"
    return DEFAULT_SOURCE.get(slot)


def _extract_observed_at(slot: str, raw: Any, fetched_at: str) -> Optional[str]:
    if isinstance(raw, dict):
        for key in ("as_of", "date", "snapshot_at", "updated_at", "timestamp"):
            val = raw.get(key)
            if isinstance(val, str) and val:
                return val
        if slot == "history":
            data = raw.get("data")
            if isinstance(data, list) and data and isinstance(data[-1], dict):
                val = data[-1].get("date")
                if val:
                    return str(val)
        if slot == "disclosure":
            items = raw.get("items")
            if isinstance(items, list) and items and isinstance(items[0], dict):
                val = items[0].get("date")
                if val:
                    return str(val)
    return fetched_at


def _slot_meta(
    slot: str,
    raw: Any,
    status: str,
    fetched_at: str,
    recovery_override: Optional[str] = None,
) -> Dict[str, Any]:
    if status == "failed":
        retryable = True
        recovery = recovery_override or _RECOVERY_FAILED
    elif status == "missing":
        retryable = False
        recovery = recovery_override or _RECOVERY_MISSING
    elif status == "stale":
        retryable = True
        recovery = recovery_override or "数据可能过期；重新运行该 profile 拉取最新数据"
    elif status == "not_applicable":
        retryable = False
        recovery = recovery_override or "该标的类型 / 市场不适用此数据槽"
    else:
        retryable = False
        recovery = None
    return {
        "status": status,
        "source": _extract_source(slot, raw),
        "observed_at": _extract_observed_at(slot, raw, fetched_at),
        "fetched_at": fetched_at,
        "retryable": retryable,
        "recovery": recovery,
    }


def _compute_sufficiency(
    slots: List[str],
    slot_meta: Dict[str, Dict[str, Any]],
    critical: List[str],
) -> Dict[str, Any]:
    critical_set = set(critical)
    missing_critical: List[str] = []
    missing_optional: List[str] = []
    ok_count = 0
    for slot in slots:
        status = (slot_meta.get(slot) or {}).get("status")
        if status == "ok":
            ok_count += 1
        if status in ("missing", "failed", "stale"):
            if slot in critical_set:
                missing_critical.append(slot)
            else:
                missing_optional.append(slot)
    if ok_count == 0:
        level = "insufficient"
    elif missing_critical or missing_optional:
        level = "degraded"
    else:
        level = "complete"
    return {
        "level": level,
        "missing_critical": missing_critical,
        "missing_optional": missing_optional,
        "critical_slots": [s for s in slots if s in critical_set],
    }


# ---------------------------------------------------------------------------
# Full bundle builder
# ---------------------------------------------------------------------------


def build_code_bundle(
    code: str,
    profile: str = "snapshot",
    days: Optional[int] = None,
) -> Dict[str, Any]:
    """Build the full (unshaped) bundle for one code."""
    profile = (profile or "snapshot").strip().lower()
    if profile not in PROFILES:
        raise ValueError(f"unknown bundle profile: {profile}")
    code = (code or "").strip()
    spec = PROFILES[profile]
    kind = classify_kind(code)
    market = classify_market(code)

    window = int(spec.get("history_days") or 0)
    if days and window > 0:
        window = max(window, int(days))

    ctx = _BundleContext(code, kind, market, profile, window)
    slots_list = list(spec["slots"])
    fetched_at = _now_iso()
    slots: Dict[str, Any] = {}
    slot_meta: Dict[str, Dict[str, Any]] = {}

    for slot in slots_list:
        reason = _not_applicable_reason(slot, market, kind)
        if reason:
            raw = {"not_applicable": reason}
            slots[slot] = raw
            slot_meta[slot] = _slot_meta(
                slot, raw, "not_applicable", fetched_at, recovery_override=reason,
            )
            continue
        raw = ctx.fetch_slot(slot)
        slots[slot] = raw
        status = _detect_status(slot, raw)
        slot_meta[slot] = _slot_meta(slot, raw, status, fetched_at)

    sufficiency = _compute_sufficiency(slots_list, slot_meta, list(spec["critical"]))
    return {
        "code": code,
        "kind": kind,
        "market": market,
        "profile": profile,
        "slots": slots,
        "slot_meta": slot_meta,
        "sufficiency": sufficiency,
    }


# ---------------------------------------------------------------------------
# Detail shaping (summary / evidence / full)
# ---------------------------------------------------------------------------


def _pick(d: Any, keys: Tuple[str, ...]) -> Dict[str, Any]:
    if not isinstance(d, dict):
        return {}
    return {k: d[k] for k in keys if k in d}


def _trim(obj: Any, max_list: int, max_str: int, max_depth: int, depth: int = 0) -> Any:
    if depth >= max_depth:
        if isinstance(obj, dict):
            return _pick(obj, ("status", "error", "value", "verdict", "label")) or {}
        if isinstance(obj, list):
            return obj[:max_list]
    if isinstance(obj, dict):
        out: Dict[str, Any] = {}
        for k, v in obj.items():
            if k in ("rubric",):
                continue
            out[str(k)] = _trim(v, max_list, max_str, max_depth, depth + 1)
        return out
    if isinstance(obj, list):
        return [_trim(v, max_list, max_str, max_depth, depth + 1) for v in obj[:max_list]]
    if isinstance(obj, str):
        if len(obj) > max_str:
            return obj[: max_str - 1] + "…"
        return obj
    return obj


def _history_core(raw: Any, detail: str) -> Any:
    if not isinstance(raw, dict) or raw.get("error"):
        err = raw.get("error") if isinstance(raw, dict) else str(raw)
        return {"error": err}
    records = raw.get("data") or []
    closes: List[Dict[str, Any]] = []
    for r in records:
        if not isinstance(r, dict):
            continue
        try:
            c = float(r.get("close"))
        except (TypeError, ValueError):
            continue
        closes.append({"date": str(r.get("date")), "close": c})

    last_n = 5 if detail == "summary" else 10
    last = closes[-last_n:]
    stats: Dict[str, Any] = {
        "records": len(records),
        "closes_count": len(closes),
    }
    if closes:
        vals = [x["close"] for x in closes]
        stats["last_date"] = closes[-1]["date"]
        stats["last_close"] = closes[-1]["close"]
        stats["period_high"] = max(vals)
        stats["period_low"] = min(vals)
        if len(vals) >= 2 and vals[0]:
            stats["period_return_pct"] = round((vals[-1] / vals[0] - 1.0) * 100.0, 2)
    if detail == "summary":
        return {"last_5_closes": last, "stats": stats}
    return {"recent_closes": last, "stats": stats, "source": raw.get("source")}


def _shape_slot(slot: str, raw: Any, detail: str) -> Any:
    if isinstance(raw, dict) and raw.get("not_applicable"):
        return {"not_applicable": raw.get("not_applicable")}
    if isinstance(raw, dict) and raw.get("error"):
        return {"error": raw.get("error")}
    if not isinstance(raw, dict):
        return raw

    if slot == "quote":
        return _pick(raw, (
            "code", "name", "price", "change_pct", "change_amount", "volume",
            "amount", "turnover_rate", "volume_ratio", "amplitude", "open",
            "high", "low", "pre_close", "pe_ratio", "pb_ratio", "total_mv",
            "circ_mv", "change_60d",
        ))

    if slot == "history":
        return _history_core(raw, detail)

    if slot == "trend":
        base = _pick(raw, (
            "code", "trend_status", "ma_alignment", "trend_strength",
            "current_price", "ma5", "ma10", "ma20", "ma60", "bias_ma5",
            "bias_ma10", "bias_ma20", "volume_status", "volume_ratio_5d",
            "macd_status", "macd_bar", "rsi_status", "rsi_6", "rsi_12",
            "buy_signal", "signal_score",
        ))
        if detail == "evidence":
            base["signal_reasons"] = (raw.get("signal_reasons") or [])[:5]
            base["risk_factors"] = (raw.get("risk_factors") or [])[:5]
        return base

    if slot == "chip":
        keys = (
            "code", "date", "profit_ratio", "avg_cost",
            "cost_90_low", "cost_90_high", "concentration_90",
        )
        if detail != "summary":
            keys = keys + ("cost_70_low", "cost_70_high", "concentration_70")
        return _pick(raw, keys)

    if slot == "disclosure":
        items = raw.get("items") or []
        limit = 3 if detail == "summary" else 10
        recent = [_pick(it, ("date", "title", "type", "url"))
                  for it in items[:limit] if isinstance(it, dict)]
        return {
            "code": raw.get("code"),
            "total": raw.get("total", len(items)),
            "window_days": raw.get("window_days"),
            "source": raw.get("source"),
            "recent": recent,
        }

    if slot == "sentiment":
        return _pick(raw, ("code", "as_of", "signals"))

    if slot == "voice":
        kol = raw.get("kol_layer") if isinstance(raw.get("kol_layer"), dict) else {}
        news = raw.get("news_layer") if isinstance(raw.get("news_layer"), dict) else {}
        crowd = raw.get("crowd_layer") if isinstance(raw.get("crowd_layer"), dict) else {}
        out: Dict[str, Any] = {
            "ticker": raw.get("ticker"),
            "market": raw.get("market"),
            "days": raw.get("days"),
            "kol_mentions": kol.get("total_mentions"),
            "news_total": news.get("total"),
            "cross_signals": raw.get("cross_signals") or [],
            "crowd_signals": crowd.get("signals") if crowd else None,
        }
        if detail == "evidence":
            out["kol_supply_chain_hits"] = kol.get("supply_chain_keyword_hits") or []
            out["kol_category_counts"] = {
                k: len(v) for k, v in (kol.get("by_category") or {}).items()
            }
            out["news_items"] = (news.get("items") or [])[:3]
            out["as_of"] = raw.get("as_of")
        return out

    if slot == "benchmark":
        indices = raw.get("indices") or []
        slim = [
            _pick(it, ("code", "name", "current", "price", "change", "change_pct", "volume", "amount"))
            for it in indices if isinstance(it, dict)
        ]
        return {
            "region": raw.get("region"),
            "indices_count": raw.get("indices_count", len(indices)),
            "indices": slim,
        }

    if slot == "capital_flow":
        return _pick(raw, (
            "stock_code", "status", "latest_date", "main_net_inflow",
            "main_net_inflow_pct", "inflow_5d", "inflow_10d",
            "super_large_net_inflow", "large_net_inflow",
            "medium_net_inflow", "small_net_inflow", "sector_rankings",
        ))

    if slot == "quality_screen":
        metrics = raw.get("metrics") if isinstance(raw.get("metrics"), dict) else {}
        if detail == "summary":
            compact = {
                k: _pick(v, ("status", "value"))
                for k, v in metrics.items() if isinstance(v, dict)
            }
        else:
            compact = {
                k: _trim(v, max_list=5, max_str=200, max_depth=2)
                for k, v in metrics.items()
            }
        return {
            "code": raw.get("code"),
            "source": raw.get("source"),
            "confidence": raw.get("confidence"),
            "data_years": raw.get("data_years"),
            "passed_all_hard": raw.get("passed_all_hard"),
            "fail_count": raw.get("fail_count"),
            "exemptions": raw.get("exemptions"),
            "flags": raw.get("flags"),
            "metrics": compact,
        }

    if slot == "valuation":
        methods = raw.get("methods") if isinstance(raw.get("methods"), dict) else {}
        shaped_methods: Dict[str, Any] = {}
        for mname, mval in methods.items():
            if not isinstance(mval, dict):
                shaped_methods[mname] = mval
                continue
            if mname == "dcf":
                scenarios = mval.get("scenarios") if isinstance(mval.get("scenarios"), dict) else {}
                if detail == "summary":
                    shaped_methods["dcf"] = {
                        "scenarios": {
                            sk: _pick(sv, ("per_share", "growth_5y_used", "wacc_used"))
                            for sk, sv in scenarios.items() if isinstance(sv, dict)
                        },
                        **({"info": mval["info"]} if "info" in mval else {}),
                        **({"error": mval["error"]} if "error" in mval else {}),
                    }
                else:
                    shaped_methods["dcf"] = {
                        k: v for k, v in mval.items() if k != "rubric"
                    }
            else:
                shaped_methods[mname] = {
                    k: v for k, v in mval.items() if k != "rubric"
                }
        return {
            "code": raw.get("code"),
            "market": raw.get("market"),
            "as_of": raw.get("as_of"),
            "current_price": raw.get("current_price"),
            "methods": shaped_methods,
        }

    # estimates / earnings / funda and any future slot
    if detail == "summary":
        return _trim(raw, max_list=3, max_str=160, max_depth=3)
    return _trim(raw, max_list=6, max_str=320, max_depth=4)


def shape_code_result(result: Dict[str, Any], detail: str) -> Dict[str, Any]:
    if detail == "full":
        return result
    if detail not in DETAIL_LEVELS:
        raise ValueError(f"unknown detail level: {detail}")
    out: Dict[str, Any] = {
        "code": result.get("code"),
        "kind": result.get("kind"),
        "market": result.get("market"),
        "profile": result.get("profile"),
        "slots": {},
        "slot_meta": {},
        "sufficiency": result.get("sufficiency"),
    }
    for slot, raw in (result.get("slots") or {}).items():
        out["slots"][slot] = _shape_slot(slot, raw, detail)
        meta = (result.get("slot_meta") or {}).get(slot) or {}
        if detail == "summary":
            out["slot_meta"][slot] = _pick(meta, ("status", "source", "observed_at"))
        else:
            out["slot_meta"][slot] = _pick(meta, (
                "status", "source", "observed_at", "fetched_at", "retryable", "recovery",
            ))
    return out


# ---------------------------------------------------------------------------
# CLI payload + --out
# ---------------------------------------------------------------------------


def write_bundle_file(out_path: str, payload: Dict[str, Any]) -> Path:
    path = Path(out_path)
    if path.parent and str(path.parent) not in ("", "."):
        path.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(payload, ensure_ascii=False, indent=2, default=str)
    path.write_text(text + "\n", encoding="utf-8")
    return path


def build_cli_payload(
    codes: List[str],
    profile: str = "snapshot",
    detail: str = "summary",
    days: Optional[int] = None,
    out_path: Optional[str] = None,
) -> Dict[str, Any]:
    profile = (profile or "snapshot").strip().lower()
    if profile not in PROFILES:
        raise ValueError(f"unknown bundle profile: {profile}")
    if detail not in DETAIL_LEVELS:
        raise ValueError(f"unknown detail level: {detail}")
    clean_codes = [str(c).strip() for c in codes if str(c).strip()]

    results = [build_code_bundle(code, profile=profile, days=days) for code in clean_codes]
    errors: List[Dict[str, Any]] = []
    for res in results:
        if (res.get("sufficiency") or {}).get("level") == "insufficient":
            errors.append({
                "code": "NO_DATA",
                "stock": res.get("code"),
                "profile": profile,
                "message": "该标的在当前 profile 下没有可用数据槽（NO_DATA）",
            })

    as_of = _now_iso()
    full_payload: Dict[str, Any] = {
        "ok": len(errors) == 0,
        "command": "bundle",
        "as_of": as_of,
        "profile": profile,
        "detail": "full",
        "results": results,
        "errors": errors,
    }

    if out_path:
        write_bundle_file(out_path, full_payload)

    if detail == "full":
        return full_payload

    return {
        "ok": len(errors) == 0,
        "command": "bundle",
        "as_of": as_of,
        "profile": profile,
        "detail": detail,
        "results": [shape_code_result(r, detail) for r in results],
        "errors": errors,
    }


def run_bundle(
    codes: List[str],
    profile: str = "snapshot",
    detail: str = "summary",
    days: Optional[int] = None,
    out_path: Optional[str] = None,
) -> Dict[str, Any]:
    """Backward-friendly alias for :func:`build_cli_payload`."""
    return build_cli_payload(codes, profile=profile, detail=detail, days=days, out_path=out_path)
