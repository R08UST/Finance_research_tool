# -*- coding: utf-8 -*-
"""AI-friendly CLI for Claude Code skills (data-layer architecture).

This CLI is a thin shell over the project's *pure-data* tool handlers in
``src/agent/tools/*``. It deliberately does NOT invoke any LLM — analysis is
the responsibility of the calling agent (e.g. Claude Code). That removes the
``LLM_API_KEY`` dependency from the agent path and makes the project a clean
data backend.

Subcommands
-----------
stock-data  --codes A[,B,...] [--days 60] [--no-news]
market-data [--region cn|us] [--top-n 10] [--commodities [groups]]

Contracts
---------
- JSON payload is written to stdout (single line).
- Logs / human-readable messages go to stderr.
- ``LOG_LEVEL`` defaults to ``WARNING``.
- Tool handlers never raise — failures surface as ``{"error": ...}`` inside
  the bundle, so partial-failure is the normal case.
- Exit codes: 0 success, 1 every code failed, 2 argparse, 3 import/dep missing.
"""

import os

os.environ.setdefault("LOG_LEVEL", "WARNING")

import argparse
import json
import logging
import sys
from datetime import datetime, timezone, timedelta
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

_ROOT = Path(__file__).resolve().parent.parent
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

logger = logging.getLogger("ai_cli")

_CST = timezone(timedelta(hours=8))


def _now_iso() -> str:
    return datetime.now(_CST).isoformat(timespec="seconds")


# Module-level holder for the *real* stdout (the one our caller is reading).
# ``run()`` snapshots ``sys.stdout`` here, then redirects ``sys.stdout`` to
# stderr for the duration of the business call so any stray ``print()`` from
# third-party libraries (e.g. baostock prints "login success!" / "logout
# success!") cannot pollute the JSON contract. ``_emit`` writes through this
# saved handle instead of the live ``sys.stdout``.
_emit_target: Optional[Any] = None


def _emit(payload: Dict[str, Any]) -> None:
    target = _emit_target if _emit_target is not None else sys.stdout
    json.dump(payload, target, ensure_ascii=False, default=str)
    target.write("\n")
    target.flush()


def _log_stderr(msg: str) -> None:
    sys.stderr.write(msg.rstrip() + "\n")
    sys.stderr.flush()


def _load_json_arg(raw: str, arg_name: str) -> Any:
    """Parse a JSON-valued CLI argument.

    Accepts three forms, all 100% backward compatible with literal JSON:

    - ``-``               → read JSON from stdin
    - ``@path/to.json``   → read UTF-8 JSON from that file
    - anything else       → parse as literal JSON

    Raises ``ValueError`` with a human-readable message when a file is missing
    or the JSON is malformed. Callers translate that into stderr + exit 2.
    """
    if raw is None:
        raise ValueError(f"{arg_name}: 缺少 JSON 参数")

    raw = str(raw)
    if raw == "-":
        stream = getattr(sys, "stdin", None)
        buf = getattr(stream, "buffer", None)
        try:
            if buf is not None:
                text = buf.read().decode("utf-8-sig")
            else:
                text = stream.read() if stream is not None else ""
        except (OSError, UnicodeDecodeError) as exc:
            raise ValueError(f"{arg_name}: 读取 stdin 失败: {exc}") from exc
        origin = "stdin"
    elif raw.startswith("@"):
        file_part = raw[1:]
        if not file_part:
            raise ValueError(f"{arg_name}: '@' 后缺少 JSON 文件路径")
        path = Path(file_part)
        if not path.is_file():
            raise ValueError(f"{arg_name}: JSON 文件不存在: {path}")
        try:
            text = path.read_text(encoding="utf-8-sig")
        except (OSError, UnicodeDecodeError) as exc:
            raise ValueError(f"{arg_name}: 无法读取 JSON 文件 {path}: {exc}") from exc
        origin = str(path)
    else:
        text = raw
        origin = "字面量"

    try:
        return json.loads(text)
    except json.JSONDecodeError as exc:
        raise ValueError(f"{arg_name}: JSON 语法错误 ({origin}): {exc}") from exc


def _safe_call(fn: Callable[..., Dict[str, Any]], *args: Any, **kwargs: Any) -> Dict[str, Any]:
    """Call a tool handler that returns a dict. Convert any exception into a
    ``{"error": ...}`` dict so a single tool failure never poisons the bundle.
    """
    try:
        return fn(*args, **kwargs)
    except Exception as exc:  # noqa: BLE001
        logger.warning("tool %s raised", getattr(fn, "__name__", repr(fn)), exc_info=True)
        return {"error": f"{type(exc).__name__}: {exc}"}


def _bundle_has_any_data(bundle: Dict[str, Any]) -> bool:
    """A bundle is useful if at least one tool slot is not an error dict."""
    for key, value in bundle.items():
        if key in ("code", "kind"):
            continue
        if isinstance(value, dict) and "error" not in value:
            return True
    return False


# A股 ETF 前缀（与 data_provider/base.py:ETF_PREFIXES 保持一致）
_ETF_PREFIXES = ("51", "52", "56", "58", "15", "16", "18")
# 常见开放式基金代码段（保守列表；非命中则回退为 stock 路径）
_OPEN_FUND_PREFIXES = (
    "519", "110", "070", "040", "080", "090", "217", "270", "320",
    "470", "481", "540", "590",
)


def _classify_code(code: str) -> str:
    """Return one of ``"fund" | "etf" | "stock"``.

    Non-6-digit codes (US tickers, HK ``HK00700`` etc.) fall through to
    ``"stock"`` — the existing pipeline already routes them correctly.
    """
    c = (code or "").strip()
    if not (c.isdigit() and len(c) == 6):
        return "stock"
    # Check the 3-char fund prefixes BEFORE the 2-char ETF prefixes so that
    # ``519066`` (open fund) is not mis-classified as ETF (since it also
    # starts with "51").
    if c.startswith(_OPEN_FUND_PREFIXES):
        return "fund"
    if c.startswith(_ETF_PREFIXES):
        return "etf"
    return "stock"


# --------------------------------------------------------------------------
# stock-data
# --------------------------------------------------------------------------


def _build_stock_bundle(code: str, args: argparse.Namespace, kind: str = "stock") -> Dict[str, Any]:
    """Stock / ETF / LOF bundle (OHLCV-based).

    ``kind`` is the classifier output (``stock`` / ``etf``). When ``etf``,
    we additionally attach ``nav`` / ``premium`` / ``tracking_error`` /
    ``share_flow`` slots.
    """
    from src.agent.tools.data_tools import (
        _handle_get_realtime_quote,
        _handle_get_daily_history,
        _handle_get_chip_distribution,
        _handle_get_stock_info,
        _handle_get_capital_flow,
    )
    from src.agent.tools.analysis_tools import (
        _handle_analyze_trend,
        _handle_get_volume_analysis,
        _handle_analyze_pattern,
    )
    from src.agent.tools.search_tools import _handle_search_stock_news
    from src.agent.tools.risk_tools import (
        _handle_get_correlation,
        _handle_get_liquidity,
    )

    bundle: Dict[str, Any] = {"code": code}
    bundle["quote"] = _safe_call(_handle_get_realtime_quote, code)
    bundle["history"] = _safe_call(_handle_get_daily_history, code, days=args.days)
    bundle["trend"] = _safe_call(_handle_analyze_trend, code)
    bundle["volume"] = _safe_call(_handle_get_volume_analysis, code, days=min(args.days, 30))
    bundle["pattern"] = _safe_call(_handle_analyze_pattern, code, days=args.days)
    bundle["info"] = _safe_call(_handle_get_stock_info, code)
    bundle["chip"] = _safe_call(_handle_get_chip_distribution, code)
    bundle["capital_flow"] = _safe_call(_handle_get_capital_flow, code)

    # New slots (zero new data sources): liquidity always; correlation only
    # when --no-correlation isn't set (default off — opt-in to keep the
    # bundle cheap; benchmarks are an extra fetch each).
    bundle["liquidity"] = _safe_call(
        _handle_get_liquidity, code, days=max(args.days, 60),
    )
    if getattr(args, "correlation", False):
        bundle["correlation"] = _safe_call(
            _handle_get_correlation,
            code,
            days=max(args.days, 120),
        )

    # ETF-specific slots
    if kind == "etf":
        from src.agent.tools.etf_tools import (
            _handle_get_etf_nav,
            _handle_get_etf_premium,
            _handle_get_etf_tracking_error,
            _handle_get_etf_share_flow,
            _handle_get_etf_dividend,
        )
        bundle["nav"] = _safe_call(_handle_get_etf_nav, code, days=args.days)
        bundle["premium"] = _safe_call(_handle_get_etf_premium, code)
        bundle["tracking_error"] = _safe_call(
            _handle_get_etf_tracking_error, code, days=max(args.days, 120),
        )
        bundle["share_flow"] = _safe_call(_handle_get_etf_share_flow, code, days=30)
        bundle["dividend"] = _safe_call(_handle_get_etf_dividend, code)

    info = bundle["info"] if isinstance(bundle["info"], dict) else {}
    stock_name = info.get("name") or code

    if not args.no_news:
        bundle["news"] = _safe_call(_handle_search_stock_news, code, stock_name)

    if getattr(args, "intel", False):
        # Multi-dimensional deep-research search (机构分析 / 风险 / 公告 / 业绩 / ...).
        # Slow: ~30s with multiple SearXNG queries; opt-in via --intel.
        from src.agent.tools.search_tools import _handle_search_comprehensive_intel
        bundle["intel"] = _safe_call(_handle_search_comprehensive_intel, code, stock_name)

    return bundle


def _build_fund_bundle(code: str, args: argparse.Namespace) -> Dict[str, Any]:
    """Open-end fund bundle (NAV-based, no OHLCV)."""
    from src.agent.tools.fund_tools import (
        _handle_get_fund_nav,
        _handle_get_fund_info,
        _handle_get_fund_holdings,
    )

    bundle: Dict[str, Any] = {"code": code}
    bundle["info"] = _safe_call(_handle_get_fund_info, code)
    bundle["nav"] = _safe_call(_handle_get_fund_nav, code, days=args.days)
    bundle["holdings"] = _safe_call(_handle_get_fund_holdings, code, top_n=10)
    return bundle


def cmd_stock_data(args: argparse.Namespace) -> int:
    try:
        # Touch each tool module so an early ImportError surfaces as exit 3.
        # We import lazily inside _build_*_bundle, but the import here lets us
        # fail fast before parsing per-code logic.
        import src.agent.tools.data_tools  # noqa: F401
        import src.agent.tools.analysis_tools  # noqa: F401
        import src.agent.tools.search_tools  # noqa: F401
        import src.agent.tools.fund_tools  # noqa: F401
    except ImportError as exc:
        _emit({
            "ok": False,
            "command": "stock-data",
            "as_of": _now_iso(),
            "results": [],
            "errors": [{
                "code": "DEPENDENCY_MISSING",
                "message": f"{type(exc).__name__}: {exc}",
            }],
        })
        return 3

    codes = [c.strip() for c in (args.codes or "").split(",") if c.strip()]
    if not codes:
        _log_stderr("error: --codes is empty after parsing")
        return 2

    results: List[Dict[str, Any]] = []
    errors: List[Dict[str, Any]] = []

    for code in codes:
        kind = _classify_code(code)
        if kind == "fund":
            bundle = _build_fund_bundle(code, args)
        else:
            bundle = _build_stock_bundle(code, args, kind=kind)
        bundle["kind"] = kind  # stock | etf | fund

        if _bundle_has_any_data(bundle):
            results.append(bundle)
        else:
            errors.append({
                "code": "NO_DATA",
                "stock": code,
                "kind": kind,
                "message": "所有数据源对该代码都失败了；可能是无效代码或全部数据源不可用",
            })

    _emit({
        "ok": len(errors) == 0,
        "command": "stock-data",
        "as_of": _now_iso(),
        "results": results,
        "errors": errors,
    })
    return 0 if results else 1


# --------------------------------------------------------------------------
# market-data
# --------------------------------------------------------------------------


# --------------------------------------------------------------------------
# portfolio-data
# --------------------------------------------------------------------------


def cmd_portfolio_data(args: argparse.Namespace) -> int:
    try:
        from src.agent.tools.data_tools import _handle_get_portfolio_snapshot
    except ImportError as exc:
        _emit({
            "ok": False,
            "command": "portfolio-data",
            "as_of": _now_iso(),
            "errors": [{
                "code": "DEPENDENCY_MISSING",
                "message": f"{type(exc).__name__}: {exc}",
            }],
        })
        return 3

    payload_kwargs: Dict[str, Any] = {
        "account_id": args.account_id,
        "cost_method": args.cost_method,
        "include_positions": bool(args.include_positions),
        "include_risk": not args.no_risk,
        "as_of": args.as_of,
    }

    result = _safe_call(_handle_get_portfolio_snapshot, **payload_kwargs)

    # The handler returns ``{"status": "ok"|"failed"|"not_supported", ...}`` —
    # translate to our ok/errors convention.
    status = result.get("status") if isinstance(result, dict) else None
    errors: List[Dict[str, Any]] = []
    if status != "ok":
        errors.append({
            "code": (status or "UNKNOWN").upper(),
            "message": str(result.get("error", "portfolio snapshot unavailable"))
            if isinstance(result, dict) else "portfolio snapshot unavailable",
        })

    _emit({
        "ok": status == "ok",
        "command": "portfolio-data",
        "as_of": _now_iso(),
        "snapshot": result.get("snapshot") if isinstance(result, dict) else None,
        "risk": result.get("risk") if isinstance(result, dict) else None,
        "errors": errors,
    })
    return 0 if status == "ok" else 1


# --------------------------------------------------------------------------
# backtest-data
# --------------------------------------------------------------------------


def _list_strategies() -> List[Dict[str, Any]]:
    """Read strategies/*.yaml and return their public metadata."""
    strategies_dir = _ROOT / "strategies"
    if not strategies_dir.is_dir():
        return []

    out: List[Dict[str, Any]] = []
    try:
        import yaml  # type: ignore
    except ImportError:
        return [{
            "error": "PyYAML not installed; cannot read strategies/*.yaml",
        }]

    for path in sorted(strategies_dir.glob("*.yaml")):
        try:
            with path.open("r", encoding="utf-8") as f:
                data = yaml.safe_load(f) or {}
        except Exception as exc:  # noqa: BLE001
            out.append({"id": path.stem, "error": str(exc)})
            continue
        out.append({
            "id": data.get("name") or path.stem,
            "display_name": data.get("display_name"),
            "description": data.get("description"),
            "category": data.get("category"),
            "required_tools": data.get("required_tools"),
        })
    return out


def cmd_backtest_data(args: argparse.Namespace) -> int:
    if args.list_strategies:
        _emit({
            "ok": True,
            "command": "backtest-data",
            "as_of": _now_iso(),
            "mode": "list-strategies",
            "strategies": _list_strategies(),
            "errors": [],
        })
        return 0

    try:
        from src.agent.tools.backtest_tools import (
            _handle_get_overall_backtest_summary,
            _handle_get_skill_backtest_summary,
            _handle_get_stock_backtest_summary,
        )
    except ImportError as exc:
        _emit({
            "ok": False,
            "command": "backtest-data",
            "as_of": _now_iso(),
            "errors": [{
                "code": "DEPENDENCY_MISSING",
                "message": f"{type(exc).__name__}: {exc}",
            }],
        })
        return 3

    eval_window = args.eval_window_days

    if args.strategy:
        result = _safe_call(_handle_get_skill_backtest_summary, args.strategy, eval_window_days=eval_window)
        mode = "strategy"
        extras = {"strategy_id": args.strategy}
    elif args.stock:
        result = _safe_call(_handle_get_stock_backtest_summary, args.stock,
                            eval_window_days=eval_window, limit=args.limit)
        mode = "stock"
        extras = {"stock_code": args.stock}
    else:
        result = _safe_call(_handle_get_overall_backtest_summary, eval_window_days=eval_window)
        mode = "overall"
        extras = {}

    # Backtest handlers may return ``{"info": ...}`` (no data run yet) or
    # ``{"error": ...}`` (real failure). Both are valid responses; surface
    # them in the payload but only flag exit-1 on hard error.
    has_error = isinstance(result, dict) and "error" in result and not isinstance(result.get("info"), str)

    payload: Dict[str, Any] = {
        "ok": not has_error,
        "command": "backtest-data",
        "as_of": _now_iso(),
        "mode": mode,
        "eval_window_days": eval_window,
        **extras,
        "result": result,
        "errors": [{"code": "BACKTEST_FAILED", "message": result["error"]}] if has_error else [],
    }
    _emit(payload)
    return 1 if has_error else 0


# --------------------------------------------------------------------------
# market-data
# --------------------------------------------------------------------------


def cmd_market_data(args: argparse.Namespace) -> int:
    try:
        from src.agent.tools.market_tools import (
            _handle_get_market_indices,
            _handle_get_sector_rankings,
            _handle_get_commodities,
        )
    except ImportError as exc:
        _emit({
            "ok": False,
            "command": "market-data",
            "as_of": _now_iso(),
            "indices": None,
            "sectors": None,
            "errors": [{
                "code": "DEPENDENCY_MISSING",
                "message": f"{type(exc).__name__}: {exc}",
            }],
        })
        return 3

    indices = _safe_call(_handle_get_market_indices, region=args.region)
    sectors = _safe_call(_handle_get_sector_rankings, top_n=args.top_n)

    indices_ok = isinstance(indices, dict) and "error" not in indices
    sectors_ok = isinstance(sectors, dict) and "error" not in sectors

    errors: List[Dict[str, Any]] = []
    if not indices_ok:
        errors.append({"code": "INDICES_FAILED", "message": indices.get("error", "unknown")})
    if not sectors_ok:
        errors.append({"code": "SECTORS_FAILED", "message": sectors.get("error", "unknown")})

    payload: Dict[str, Any] = {
        "ok": indices_ok and sectors_ok,
        "command": "market-data",
        "as_of": _now_iso(),
        "region": args.region,
        "indices": indices,
        "sectors": sectors,
        "errors": errors,
    }

    commodity_groups = getattr(args, "commodities", None)
    if commodity_groups:
        commodities = _safe_call(_handle_get_commodities, groups=commodity_groups)
        commodities_ok = isinstance(commodities, dict) and "error" not in commodities
        if not commodities_ok:
            errors.append({
                "code": "COMMODITIES_FAILED",
                "message": commodities.get("error", "unknown"),
            })
        payload["commodities"] = commodities
        payload["ok"] = payload["ok"] and commodities_ok

    _emit(payload)

    # Only fail hard if every slot we attempted is dead.
    any_ok = indices_ok or sectors_ok
    if commodity_groups:
        any_ok = any_ok or commodities_ok
    return 0 if any_ok else 1


# --------------------------------------------------------------------------
# strategy-analyze
# --------------------------------------------------------------------------


def cmd_strategy_analyze(args: argparse.Namespace) -> int:
    try:
        from src.agent.tools.strategy_tools import (
            _handle_list_strategies,
            _handle_run_strategy_analysis,
        )
    except ImportError as exc:
        _emit({
            "ok": False,
            "command": "strategy-analyze",
            "as_of": _now_iso(),
            "errors": [{
                "code": "DEPENDENCY_MISSING",
                "message": f"{type(exc).__name__}: {exc}",
            }],
        })
        return 3

    if args.list_strategies:
        result = _safe_call(_handle_list_strategies)
        _emit({
            "ok": True,
            "command": "strategy-analyze",
            "as_of": _now_iso(),
            "mode": "list-strategies",
            **result,
            "errors": [],
        })
        return 0

    if not args.code or not args.strategy:
        _log_stderr("error: --code and --strategy are both required (or pass --list-strategies)")
        return 2

    bundle = _safe_call(
        _handle_run_strategy_analysis,
        args.code,
        args.strategy,
        days=args.days,
    )

    has_error = isinstance(bundle, dict) and "error" in bundle and "strategy" not in bundle
    _emit({
        "ok": not has_error,
        "command": "strategy-analyze",
        "as_of": _now_iso(),
        "mode": "analyze",
        "result": bundle,
        "errors": [{"code": "STRATEGY_FAILED", "message": bundle["error"]}] if has_error else [],
    })
    return 1 if has_error else 0


# --------------------------------------------------------------------------
# disclosure-data
# --------------------------------------------------------------------------


def cmd_disclosure_data(args: argparse.Namespace) -> int:
    try:
        from src.agent.tools.disclosure_tools import _handle_get_disclosures
    except ImportError as exc:
        _emit({
            "ok": False,
            "command": "disclosure-data",
            "as_of": _now_iso(),
            "errors": [{
                "code": "DEPENDENCY_MISSING",
                "message": f"{type(exc).__name__}: {exc}",
            }],
        })
        return 3

    result = _safe_call(_handle_get_disclosures, args.code, days=args.days, limit=args.limit)
    has_error = isinstance(result, dict) and "error" in result

    _emit({
        "ok": not has_error,
        "command": "disclosure-data",
        "as_of": _now_iso(),
        "code": args.code,
        "window_days": args.days,
        "result": result if not has_error else None,
        "errors": [{"code": "DISCLOSURE_FAILED", "message": result["error"]}] if has_error else [],
    })
    return 1 if has_error else 0


# --------------------------------------------------------------------------
# sentiment-data
# --------------------------------------------------------------------------


def cmd_sentiment_data(args: argparse.Namespace) -> int:
    try:
        from src.agent.tools.sentiment_tools import _handle_get_sentiment
    except ImportError as exc:
        _emit({
            "ok": False,
            "command": "sentiment-data",
            "as_of": _now_iso(),
            "errors": [{
                "code": "DEPENDENCY_MISSING",
                "message": f"{type(exc).__name__}: {exc}",
            }],
        })
        return 3

    result = _safe_call(_handle_get_sentiment, args.code)
    has_error = isinstance(result, dict) and "error" in result and "signals" not in result

    _emit({
        "ok": not has_error,
        "command": "sentiment-data",
        "as_of": _now_iso(),
        "code": args.code,
        "result": result if not has_error else None,
        "errors": [{"code": "SENTIMENT_FAILED", "message": result.get("error", "")}] if has_error else [],
    })
    return 1 if has_error else 0


# --------------------------------------------------------------------------
# estimate-data
# --------------------------------------------------------------------------


def cmd_estimate_data(args: argparse.Namespace) -> int:
    try:
        from src.agent.tools.estimate_tools import _handle_get_estimates
    except ImportError as exc:
        _emit({
            "ok": False,
            "command": "estimate-data",
            "as_of": _now_iso(),
            "errors": [{
                "code": "DEPENDENCY_MISSING",
                "message": f"{type(exc).__name__}: {exc}",
            }],
        })
        return 3

    result = _safe_call(_handle_get_estimates, args.code)
    # The handler always returns at least code/market/as_of; treat hard error
    # only when *every* sub-slot is an error dict.
    has_any = False
    if isinstance(result, dict):
        for key in ("consensus", "revisions", "rating_breakdown"):
            v = result.get(key)
            if isinstance(v, dict) and "error" not in v:
                has_any = True
                break

    _emit({
        "ok": has_any,
        "command": "estimate-data",
        "as_of": _now_iso(),
        "code": args.code,
        "result": result if has_any else None,
        "errors": [] if has_any else [{
            "code": "ESTIMATE_FAILED",
            "message": "all estimate slots returned error",
        }],
    })
    return 0 if has_any else 1


# --------------------------------------------------------------------------
# earnings-data
# --------------------------------------------------------------------------


def cmd_earnings_data(args: argparse.Namespace) -> int:
    try:
        from src.agent.tools.earnings_tools import _handle_get_earnings
    except ImportError as exc:
        _emit({
            "ok": False,
            "command": "earnings-data",
            "as_of": _now_iso(),
            "errors": [{
                "code": "DEPENDENCY_MISSING",
                "message": f"{type(exc).__name__}: {exc}",
            }],
        })
        return 3

    result = _safe_call(_handle_get_earnings, args.code, mode=args.mode)
    has_error = isinstance(result, dict) and "error" in result and "mode" not in result

    _emit({
        "ok": not has_error,
        "command": "earnings-data",
        "as_of": _now_iso(),
        "code": args.code,
        "result": result if not has_error else None,
        "errors": [{"code": "EARNINGS_FAILED", "message": result.get("error", "")}] if has_error else [],
    })
    return 1 if has_error else 0


# --------------------------------------------------------------------------
# options-data
# --------------------------------------------------------------------------


def cmd_options_data(args: argparse.Namespace) -> int:
    try:
        from src.agent.tools.options_tools import _handle_get_options
    except ImportError as exc:
        _emit({
            "ok": False,
            "command": "options-data",
            "as_of": _now_iso(),
            "errors": [{
                "code": "DEPENDENCY_MISSING",
                "message": f"{type(exc).__name__}: {exc}",
            }],
        })
        return 3

    strikes_list: Optional[List[float]] = None
    if args.strikes:
        try:
            strikes_list = [float(x) for x in args.strikes.split(",") if x.strip()]
        except ValueError:
            _log_stderr("error: --strikes must be comma-separated floats")
            return 2

    result = _safe_call(
        _handle_get_options,
        args.ticker,
        args.strategy,
        expiry=args.expiry,
        strike=args.strike,
        strike_long=args.strike_long,
        strike_short=args.strike_short,
        strike_put=args.strike_put,
        strike_call=args.strike_call,
        strikes=strikes_list,
    )
    has_error = isinstance(result, dict) and "error" in result and "payoff_curve" not in result

    _emit({
        "ok": not has_error,
        "command": "options-data",
        "as_of": _now_iso(),
        "ticker": args.ticker,
        "strategy": args.strategy,
        "result": result if not has_error else None,
        "errors": [{"code": "OPTIONS_FAILED", "message": result.get("error", "")}] if has_error else [],
    })
    return 1 if has_error else 0


# --------------------------------------------------------------------------
# saas-valuation-data
# --------------------------------------------------------------------------


def cmd_saas_valuation_data(args: argparse.Namespace) -> int:
    try:
        from src.agent.tools.saas_tools import _handle_get_saas_valuation
    except ImportError as exc:
        _emit({
            "ok": False,
            "command": "saas-valuation-data",
            "as_of": _now_iso(),
            "errors": [{
                "code": "DEPENDENCY_MISSING",
                "message": f"{type(exc).__name__}: {exc}",
            }],
        })
        return 3

    peers = [p.strip() for p in (args.peers or "").split(",") if p.strip()]
    result = _safe_call(
        _handle_get_saas_valuation,
        args.ticker,
        peers=peers or None,
    )
    has_error = isinstance(result, dict) and "error" in result and "metrics" not in result

    _emit({
        "ok": not has_error,
        "command": "saas-valuation-data",
        "as_of": _now_iso(),
        "ticker": args.ticker,
        "result": result if not has_error else None,
        "errors": [{"code": "SAAS_VALUATION_FAILED", "message": result.get("error", "")}] if has_error else [],
    })
    return 1 if has_error else 0


# --------------------------------------------------------------------------
# voice-data
# --------------------------------------------------------------------------


def cmd_voice_data(args: argparse.Namespace) -> int:
    try:
        from src.agent.tools.voice_tools import _handle_get_voice
    except ImportError as exc:
        _emit({
            "ok": False,
            "command": "voice-data",
            "as_of": _now_iso(),
            "errors": [{
                "code": "DEPENDENCY_MISSING",
                "message": f"{type(exc).__name__}: {exc}",
            }],
        })
        return 3

    aliases = [a.strip() for a in (args.aliases or "").split(",") if a.strip()]
    result = _safe_call(
        _handle_get_voice,
        args.ticker,
        days=args.days,
        aliases=aliases or None,
    )
    has_error = isinstance(result, dict) and "error" in result and "kol_layer" not in result

    _emit({
        "ok": not has_error,
        "command": "voice-data",
        "as_of": _now_iso(),
        "ticker": args.ticker,
        "result": result if not has_error else None,
        "errors": [{"code": "VOICE_FAILED", "message": result.get("error", "")}] if has_error else [],
    })
    return 1 if has_error else 0


# --------------------------------------------------------------------------
# funda-data (SEC EDGAR)
# --------------------------------------------------------------------------


def cmd_funda_data(args: argparse.Namespace) -> int:
    try:
        from src.agent.tools.funda_tools import _handle_get_sec_filings
    except ImportError as exc:
        _emit({
            "ok": False,
            "command": "funda-data",
            "as_of": _now_iso(),
            "errors": [{
                "code": "DEPENDENCY_MISSING",
                "message": f"{type(exc).__name__}: {exc}",
            }],
        })
        return 3

    types = [t.strip() for t in (args.types or "").split(",") if t.strip()]
    result = _safe_call(
        _handle_get_sec_filings,
        args.ticker,
        types=types or None,
        limit=args.limit,
    )
    has_error = isinstance(result, dict) and "error" in result and "filings" not in result

    _emit({
        "ok": not has_error,
        "command": "funda-data",
        "as_of": _now_iso(),
        "ticker": args.ticker,
        "result": result if not has_error else None,
        "errors": [{"code": "FUNDA_FAILED", "message": result.get("error", "")}] if has_error else [],
    })
    return 1 if has_error else 0


# --------------------------------------------------------------------------
# valuation-data
# --------------------------------------------------------------------------


def cmd_valuation_data(args: argparse.Namespace) -> int:
    try:
        from src.agent.tools.valuation_tools import _handle_get_valuation
    except ImportError as exc:
        _emit({
            "ok": False,
            "command": "valuation-data",
            "as_of": _now_iso(),
            "errors": [{
                "code": "DEPENDENCY_MISSING",
                "message": f"{type(exc).__name__}: {exc}",
            }],
        })
        return 3

    methods = [m.strip() for m in (args.methods or "dcf,relative,sotp").split(",") if m.strip()]
    result = _safe_call(_handle_get_valuation, args.code, methods=methods)
    has_error = isinstance(result, dict) and "error" in result and "methods" not in result

    _emit({
        "ok": not has_error,
        "command": "valuation-data",
        "as_of": _now_iso(),
        "code": args.code,
        "result": result if not has_error else None,
        "errors": [{"code": "VALUATION_FAILED", "message": result.get("error", "")}] if has_error else [],
    })
    return 1 if has_error else 0


# --------------------------------------------------------------------------
# twstock-data — Taiwan monthly revenue / quote / 5y financials (TWD)
# --------------------------------------------------------------------------


def cmd_twstock_data(args: argparse.Namespace) -> int:
    try:
        from data_provider import twstock_fetcher as TW
    except ImportError as exc:
        _emit({
            "ok": False, "command": "twstock-data", "as_of": _now_iso(),
            "errors": [{"code": "DEPENDENCY_MISSING", "message": f"{type(exc).__name__}: {exc}"}],
        })
        return 3

    search_q = getattr(args, "search", None)
    if search_q:
        result = _safe_call(TW.search_tw_stock, search_q)
        has_error = isinstance(result, dict) and "error" in result
        _emit({
            "ok": not has_error,
            "command": "twstock-data",
            "as_of": _now_iso(),
            "action": "search",
            "query": search_q,
            "result": result if not has_error else None,
            "errors": [{"code": "TWSTOCK_FAILED", "message": result.get("error", "")}] if has_error else [],
        })
        return 1 if has_error else 0

    code = str(getattr(args, "code", None) or "").strip()
    if not code:
        msg = "--code <4-digit> or --search <query> is required for twstock-data"
        _log_stderr(f"error: {msg}")
        _emit({
            "ok": False, "command": "twstock-data", "as_of": _now_iso(),
            "result": None, "errors": [{"code": "BAD_ARGS", "message": msg}],
        })
        return 2
    if not (len(code) == 4 and code.isdigit()):
        msg = "--code must be a 4-digit Taiwan stock code (e.g. 2330 / 2317 / 2382)"
        _log_stderr(f"error: {msg}")
        _emit({
            "ok": False, "command": "twstock-data", "as_of": _now_iso(),
            "code": code, "result": None,
            "errors": [{"code": "BAD_ARGS", "message": msg}],
        })
        return 2
    months = getattr(args, "months", None)
    if months is None:
        months = 13
    if not isinstance(months, int) or months <= 0:
        msg = "--months must be a positive integer"
        _log_stderr(f"error: {msg}")
        _emit({
            "ok": False, "command": "twstock-data", "as_of": _now_iso(),
            "code": code, "result": None,
            "errors": [{"code": "BAD_ARGS", "message": msg}],
        })
        return 2

    action = getattr(args, "action", None) or "revenue"
    if action == "all":
        parts = {
            "quote": _safe_call(TW.get_tw_quote, code),
            "revenue": _safe_call(TW.get_tw_monthly_revenue, code, months=months),
            "financials": _safe_call(TW.get_tw_financials, code),
        }
        errors = []
        ok_parts = 0
        for name, value in parts.items():
            if isinstance(value, dict) and "error" in value:
                errors.append({
                    "code": f"TWSTOCK_{name.upper()}_FAILED",
                    "message": str(value.get("error", "")),
                })
            else:
                ok_parts += 1
        observed_at = _now_iso()
        result = {
            "code": code, "action": "all", "currency": "TWD",
            "source": "FinMind", "observed_at": observed_at, **parts,
        }
        _emit({
            "ok": ok_parts > 0,
            "command": "twstock-data",
            "as_of": observed_at,
            "code": code,
            "action": "all",
            "currency": "TWD",
            "source": "FinMind",
            "observed_at": observed_at,
            "result": result,
            "errors": errors,
        })
        return 0 if ok_parts > 0 else 1

    if action == "quote":
        result = _safe_call(TW.get_tw_quote, code)
    elif action == "financials":
        result = _safe_call(TW.get_tw_financials, code)
    else:
        result = _safe_call(TW.get_tw_monthly_revenue, code, months=months)

    has_error = isinstance(result, dict) and "error" in result
    observed_at = (result.get("observed_at") if isinstance(result, dict) else None) or _now_iso()
    source = (result.get("source") if isinstance(result, dict) else None) or "FinMind"
    _emit({
        "ok": not has_error,
        "command": "twstock-data",
        "as_of": _now_iso(),
        "code": code,
        "action": action,
        "currency": "TWD",
        "source": source,
        "observed_at": observed_at,
        "result": result if not has_error else None,
        "errors": [{"code": "TWSTOCK_FAILED", "message": result.get("error", "")}] if has_error else [],
    })
    return 1 if has_error else 0


# --------------------------------------------------------------------------
# verify-data — exact Decimal verification + Benford fabrication check
# --------------------------------------------------------------------------


def cmd_verify_data(args: argparse.Namespace) -> int:
    try:
        from src.agent.tools import rigor_tools as R
    except ImportError as exc:
        _emit({
            "ok": False, "command": "verify-data", "as_of": _now_iso(),
            "errors": [{"code": "DEPENDENCY_MISSING", "message": f"{type(exc).__name__}: {exc}"}],
        })
        return 3

    mode = args.mode
    parsed_values: Any = None
    if mode in ("cross-validate", "benford"):
        try:
            parsed_values = _load_json_arg(args.values, "--values")
        except ValueError as exc:
            _log_stderr(f"error: {exc}")
            return 2

    if mode == "terminal-value":
        missing = [f"--{n}" for n in ("roic", "g", "r") if getattr(args, n, None) is None]
        if missing:
            msg = (
                "--mode terminal-value requires " + ", ".join(missing)
                + " (decimals: 0.20 = 20%)"
            )
            _log_stderr(f"error: {msg}")
            _emit({
                "ok": False, "command": "verify-data", "as_of": _now_iso(),
                "mode": mode, "result": None,
                "errors": [{"code": "BAD_ARGS", "message": msg}],
            })
            return 2
        result = _safe_call(
            R.terminal_value_analysis,
            args.roic, args.g, args.r,
            years=args.years if args.years is not None else 10,
            current_mcap=args.mcap,
            terminal_profit=args.terminal_profit,
            payout_ratio=args.payout_ratio,
            delta_roic=args.delta_roic,
            delta_g=args.delta_g,
            delta_r=args.delta_r,
            target_irr=args.target_irr,
        )
        has_error = isinstance(result, dict) and "error" in result
        _emit({
            "ok": not has_error,
            "command": "verify-data",
            "as_of": _now_iso(),
            "mode": mode,
            "result": result if not has_error else None,
            "errors": [{"code": "VERIFY_FAILED", "message": result.get("error", "")}] if has_error else [],
        })
        return 1 if has_error else 0

    if mode == "audit-report":
        action = getattr(args, "audit_action", None) or "extract"
        if action == "extract":
            report_path = getattr(args, "report", None)
            if not report_path:
                msg = "--report is required for --mode audit-report --audit-action extract"
                _log_stderr(f"error: {msg}")
                _emit({
                    "ok": False, "command": "verify-data", "as_of": _now_iso(),
                    "mode": mode, "result": None,
                    "errors": [{"code": "BAD_ARGS", "message": msg}],
                })
                return 2
            try:
                md_text = Path(report_path).read_text(encoding="utf-8")
            except (OSError, UnicodeDecodeError) as exc:
                msg = f"failed to read report {report_path}: {exc}"
                _log_stderr(f"error: {msg}")
                _emit({
                    "ok": False, "command": "verify-data", "as_of": _now_iso(),
                    "mode": mode, "result": None,
                    "errors": [{"code": "REPORT_READ_FAILED", "message": msg}],
                })
                return 2
            result = _safe_call(R.audit_report_extract, md_text, args.ratio, args.seed)
        elif action == "verdict":
            raw_results = getattr(args, "results", None)
            if raw_results is None:
                msg = "--results is required for --mode audit-report --audit-action verdict"
                _log_stderr(f"error: {msg}")
                _emit({
                    "ok": False, "command": "verify-data", "as_of": _now_iso(),
                    "mode": mode, "result": None,
                    "errors": [{"code": "BAD_ARGS", "message": msg}],
                })
                return 2
            try:
                parsed_results = _load_json_arg(raw_results, "--results")
            except ValueError as exc:
                _log_stderr(f"error: {exc}")
                return 2
            if isinstance(parsed_results, dict):
                items = parsed_results.get("items", parsed_results.get("results"))
            else:
                items = parsed_results
            if not isinstance(items, list):
                msg = "--results must be a JSON array of audit items (or extract output with 'items')"
                _log_stderr(f"error: {msg}")
                return 2
            report_name = ""
            if getattr(args, "report", None):
                report_name = Path(args.report).name
            result = _safe_call(
                R.audit_report_verdict, items, args.tolerance, report_name,
            )
        else:
            result = {"error": f"unknown audit-action: {action}"}

        has_error = isinstance(result, dict) and "error" in result
        _emit({
            "ok": not has_error,
            "command": "verify-data",
            "as_of": _now_iso(),
            "mode": mode,
            "result": result if not has_error else None,
            "errors": [{"code": "VERIFY_FAILED", "message": result.get("error", "")}] if has_error else [],
        })
        return 1 if has_error else 0

    if mode == "market-cap":
        result = _safe_call(R.verify_market_cap, args.price, args.shares, args.reported, args.currency)
    elif mode == "valuation":
        result = _safe_call(R.verify_valuation, args.price, args.eps, args.bvps,
                            args.fcf_per_share, args.dividend, args.revenue_per_share)
    elif mode == "cross-validate":
        result = _safe_call(R.cross_validate, args.field, parsed_values,
                            args.unit, args.tolerance)
    elif mode == "benford":
        result = _safe_call(R.benford_check, parsed_values)
    elif mode == "three-scenario":
        years = args.years if args.years is not None else 3
        result = _safe_call(R.three_scenario, args.price, args.eps, args.growth,
                            args.pe, years, args.currency)
    else:  # argparse 'required=True' makes this unreachable, but keep the contract
        result = {"error": f"unknown mode: {mode}"}

    has_error = isinstance(result, dict) and "error" in result
    _emit({
        "ok": not has_error,
        "command": "verify-data",
        "as_of": _now_iso(),
        "mode": mode,
        "result": result if not has_error else None,
        "errors": [{"code": "VERIFY_FAILED", "message": result.get("error", "")}] if has_error else [],
    })
    return 1 if has_error else 0


# --------------------------------------------------------------------------
# quality-screen — 7 hard de-risk metrics (宁可漏网不可误杀)
# --------------------------------------------------------------------------


def cmd_quality_screen(args: argparse.Namespace) -> int:
    try:
        from src.agent.tools.quality_tools import screen_quality
    except ImportError as exc:
        _emit({
            "ok": False, "command": "quality-screen-data", "as_of": _now_iso(),
            "errors": [{"code": "DEPENDENCY_MISSING", "message": f"{type(exc).__name__}: {exc}"}],
        })
        return 3

    codes = [c.strip() for c in (args.codes or "").split(",") if c.strip()]
    results = [_safe_call(screen_quality, c) for c in codes]
    any_ok = any(isinstance(r, dict) and "error" not in r for r in results)
    _emit({
        "ok": any_ok,
        "command": "quality-screen-data",
        "as_of": _now_iso(),
        "results": results,
        "errors": [] if any_ok else [{"code": "ALL_FAILED", "message": "no code screened"}],
    })
    return 0 if any_ok else 1


# --------------------------------------------------------------------------
# notebook-research
# --------------------------------------------------------------------------


def _cmd_notebook_init(args: argparse.Namespace) -> int:
    try:
        from src.agent.tools.notebook_tools import _handle_notebook_init
    except ImportError as exc:
        _emit({
            "ok": False,
            "command": "notebook-init",
            "as_of": _now_iso(),
            "errors": [{
                "code": "DEPENDENCY_MISSING",
                "message": f"{type(exc).__name__}: {exc}",
            }],
        })
        return 3
    result = _safe_call(_handle_notebook_init)
    _emit({
        "ok": bool(result.get("ok")),
        "command": "notebook-init",
        "as_of": _now_iso(),
        "result": result,
    })
    return 0 if result.get("ok") else 1


def _cmd_notebook_sync(args: argparse.Namespace) -> int:
    try:
        from src.agent.tools.notebook_tools import handle_notebook_sync_cli
    except ImportError as exc:
        _emit({
            "ok": False,
            "command": "notebook-sync",
            "as_of": _now_iso(),
            "errors": [{
                "code": "DEPENDENCY_MISSING",
                "message": f"{type(exc).__name__}: {exc}",
            }],
        })
        return 3

    codes = [c.strip() for c in (args.codes or "").split(",") if c.strip()]
    if len(codes) > 1 and not args.notebook_name:
        _emit({
            "ok": False,
            "command": "notebook-sync",
            "as_of": _now_iso(),
            "error": "notebook_name_required",
            "message": "--notebook-name required when syncing >1 code",
        })
        return 2

    result = _safe_call(
        handle_notebook_sync_cli,
        codes=codes,
        notebook_name=args.notebook_name,
        years=args.years,
        all_=args.all,
    )
    _emit({
        "ok": bool(result.get("ok")),
        "command": "notebook-sync",
        "as_of": _now_iso(),
        **{k: v for k, v in result.items() if k != "ok"},
    })
    return 0 if result.get("ok") else 1


def _cmd_notebook_list(args: argparse.Namespace) -> int:
    try:
        from src.agent.tools.notebook_tools import handle_notebook_list_cli
    except ImportError as exc:
        _emit({
            "ok": False,
            "command": "notebook-list",
            "as_of": _now_iso(),
            "errors": [{
                "code": "DEPENDENCY_MISSING",
                "message": f"{type(exc).__name__}: {exc}",
            }],
        })
        return 3
    result = _safe_call(handle_notebook_list_cli)
    _emit({
        "ok": bool(result.get("ok")),
        "command": "notebook-list",
        "as_of": _now_iso(),
        **{k: v for k, v in result.items() if k != "ok"},
    })
    return 0 if result.get("ok") else 1


def _cmd_notebook_ask(args: argparse.Namespace) -> int:
    # XOR validation runs BEFORE handler import so it surfaces even when
    # the notebook handler module fails to import (exit 2 beats exit 3 here
    # because the user's invocation is structurally wrong regardless).
    if (args.code and args.notebook_name) or (not args.code and not args.notebook_name):
        _emit({
            "ok": False,
            "command": "notebook-ask",
            "as_of": _now_iso(),
            "error": (
                "code_and_name_mutually_exclusive"
                if args.code and args.notebook_name
                else "code_or_name_required"
            ),
        })
        return 2
    try:
        from src.agent.tools.notebook_tools import handle_notebook_ask_cli
    except ImportError as exc:
        _emit({
            "ok": False,
            "command": "notebook-ask",
            "as_of": _now_iso(),
            "errors": [{
                "code": "DEPENDENCY_MISSING",
                "message": f"{type(exc).__name__}: {exc}",
            }],
        })
        return 3
    result = _safe_call(
        handle_notebook_ask_cli,
        code=args.code,
        notebook_name=args.notebook_name,
        question=args.q,
    )
    _emit({
        "ok": bool(result.get("ok")),
        "command": "notebook-ask",
        "as_of": _now_iso(),
        **{k: v for k, v in result.items() if k != "ok"},
    })
    return 0 if result.get("ok") else 1


def _cmd_notebook_delete(args: argparse.Namespace) -> int:
    if (args.code and args.notebook_name) or (not args.code and not args.notebook_name):
        _emit({
            "ok": False,
            "command": "notebook-delete",
            "as_of": _now_iso(),
            "error": (
                "code_and_name_mutually_exclusive"
                if args.code and args.notebook_name
                else "code_or_name_required"
            ),
        })
        return 2
    try:
        from src.agent.tools.notebook_tools import handle_notebook_delete_cli
    except ImportError as exc:
        _emit({
            "ok": False,
            "command": "notebook-delete",
            "as_of": _now_iso(),
            "errors": [{
                "code": "DEPENDENCY_MISSING",
                "message": f"{type(exc).__name__}: {exc}",
            }],
        })
        return 3
    result = _safe_call(
        handle_notebook_delete_cli,
        code=args.code,
        notebook_name=args.notebook_name,
    )
    _emit({
        "ok": bool(result.get("ok")),
        "command": "notebook-delete",
        "as_of": _now_iso(),
        **{k: v for k, v in result.items() if k != "ok"},
    })
    return 0 if result.get("ok") else 1


# --------------------------------------------------------------------------
# capabilities / describe / doctor / bundle  (Phase 1b meta & composite)
# --------------------------------------------------------------------------


def cmd_capabilities(args: argparse.Namespace) -> int:
    try:
        from ai_cli.capabilities import get_capabilities
    except ImportError as exc:
        _emit({
            "ok": False,
            "command": "capabilities",
            "as_of": _now_iso(),
            "errors": [{
                "code": "DEPENDENCY_MISSING",
                "message": f"{type(exc).__name__}: {exc}",
            }],
        })
        return 3
    try:
        payload = get_capabilities(category=getattr(args, "category", None))
    except Exception as exc:  # noqa: BLE001
        _emit({
            "ok": False,
            "command": "capabilities",
            "as_of": _now_iso(),
            "errors": [{"code": "CAPABILITIES_FAILED", "message": f"{type(exc).__name__}: {exc}"}],
        })
        return 1
    _emit(payload)
    return 0


def cmd_describe(args: argparse.Namespace) -> int:
    try:
        from ai_cli.capabilities import describe_command, available_commands
    except ImportError as exc:
        _emit({
            "ok": False,
            "command": "describe",
            "as_of": _now_iso(),
            "errors": [{
                "code": "DEPENDENCY_MISSING",
                "message": f"{type(exc).__name__}: {exc}",
            }],
        })
        return 3
    name = getattr(args, "subcommand", "") or ""
    payload = describe_command(name)
    if payload is None:
        available = available_commands()
        _log_stderr(f"error: unknown subcommand: {name}")
        _emit({
            "ok": False,
            "command": "describe",
            "subcommand": name,
            "error": f"unknown subcommand: {name}",
            "available": available,
            "errors": [{
                "code": "UNKNOWN_SUBCOMMAND",
                "message": f"unknown subcommand: {name}",
                "recovery": "运行 scripts/fin capabilities 查看全部子命令",
            }],
        })
        return 2
    _emit(payload)
    return 0


def cmd_doctor(args: argparse.Namespace) -> int:
    try:
        from ai_cli.capabilities import run_doctor
    except ImportError as exc:
        _emit({
            "ok": False,
            "command": "doctor",
            "as_of": _now_iso(),
            "errors": [{
                "code": "DEPENDENCY_MISSING",
                "message": f"{type(exc).__name__}: {exc}",
            }],
        })
        return 3
    try:
        payload = run_doctor(offline=bool(getattr(args, "offline", False)))
    except Exception as exc:  # noqa: BLE001
        _emit({
            "ok": False,
            "command": "doctor",
            "as_of": _now_iso(),
            "errors": [{"code": "DOCTOR_FAILED", "message": f"{type(exc).__name__}: {exc}"}],
        })
        return 1
    _emit(payload)
    return 0 if payload.get("ok") else 1


def cmd_bundle(args: argparse.Namespace) -> int:
    try:
        from src.services import bundle_service
    except ImportError as exc:
        _emit({
            "ok": False,
            "command": "bundle",
            "as_of": _now_iso(),
            "profile": getattr(args, "profile", None),
            "detail": getattr(args, "detail", None),
            "results": [],
            "errors": [{
                "code": "DEPENDENCY_MISSING",
                "message": f"{type(exc).__name__}: {exc}",
            }],
        })
        return 3

    codes = [c.strip() for c in (args.codes or "").split(",") if c.strip()]
    if not codes:
        _log_stderr("error: --codes is empty after parsing")
        _emit({
            "ok": False,
            "command": "bundle",
            "as_of": _now_iso(),
            "profile": args.profile,
            "detail": args.detail,
            "results": [],
            "errors": [{
                "code": "BAD_ARGS",
                "message": "--codes is empty after parsing",
                "recovery": "传入逗号分隔的代码，例如 --codes 600519,AAPL",
            }],
        })
        return 2

    try:
        payload = bundle_service.build_cli_payload(
            codes,
            profile=args.profile,
            detail=args.detail,
            days=getattr(args, "days", None),
            out_path=getattr(args, "out", None),
        )
    except ValueError as exc:
        _log_stderr(f"error: {exc}")
        _emit({
            "ok": False,
            "command": "bundle",
            "as_of": _now_iso(),
            "errors": [{"code": "BAD_ARGS", "message": str(exc)}],
        })
        return 2
    except OSError as exc:
        _emit({
            "ok": False,
            "command": "bundle",
            "as_of": _now_iso(),
            "profile": args.profile,
            "detail": args.detail,
            "results": [],
            "errors": [{
                "code": "OUT_WRITE_FAILED",
                "message": f"{type(exc).__name__}: {exc}",
            }],
        })
        return 1
    except Exception as exc:  # noqa: BLE001
        _emit({
            "ok": False,
            "command": "bundle",
            "as_of": _now_iso(),
            "profile": args.profile,
            "detail": args.detail,
            "results": [],
            "errors": [{
                "code": "BUNDLE_FAILED",
                "message": f"{type(exc).__name__}: {exc}",
            }],
        })
        return 1

    _emit(payload)
    return 0 if payload.get("ok") else 1


# --------------------------------------------------------------------------
# parser & runner
# --------------------------------------------------------------------------


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="ai_cli",
        description=(
            "Data-layer CLI for Claude Code skills. Returns raw quotes / "
            "K-line / indicators / news so the calling agent can analyze."
        ),
    )
    sub = parser.add_subparsers(dest="command")

    p_stock = sub.add_parser(
        "stock-data",
        help="拉取个股原始数据（行情 / K线 / 指标 / 新闻），不做 LLM 分析",
    )
    p_stock.add_argument(
        "--codes",
        required=True,
        help="股票代码，逗号分隔（A 股 / 港股 / 美股）",
    )
    p_stock.add_argument(
        "--days",
        type=int,
        default=60,
        help="K 线 / 形态分析回看天数（默认 60）",
    )
    p_stock.add_argument(
        "--no-news",
        action="store_true",
        help="跳过新闻搜索（SearXNG 不可用时建议加）",
    )
    p_stock.add_argument(
        "--intel",
        action="store_true",
        help="附带多维度深度调研（机构分析/风险/公告/业绩等），慢约 30s",
    )
    p_stock.add_argument(
        "--correlation",
        action="store_true",
        help="附带 correlation slot（vs 沪深300/中证500/上证；US 走 SPY/QQQ）。多 2-3 次基准抓取",
    )
    p_stock.set_defaults(func=cmd_stock_data)

    p_mkt = sub.add_parser(
        "market-data",
        help="拉取大盘原始数据（指数 / 板块涨跌榜），不做 LLM 复盘",
    )
    p_mkt.add_argument(
        "--region",
        choices=["cn", "us"],
        default="cn",
        help="市场区域（默认 cn）",
    )
    p_mkt.add_argument(
        "--top-n",
        type=int,
        default=10,
        help="板块榜单条数（默认 10）",
    )
    p_mkt.add_argument(
        "--commodities",
        nargs="?",
        const="metals,energy",
        default=None,
        help=(
            "附带商品期货行情(SHFE 主连+COMEX/NYMEX EOD)。"
            "传值为逗号分隔分组: metals,energy,all。"
            "不传则不抓; 加 --commodities 默认 metals,energy。"
        ),
    )
    p_mkt.set_defaults(func=cmd_market_data)

    p_pf = sub.add_parser(
        "portfolio-data",
        help="拉取持仓 + 风险快照（来自项目 PortfolioService）",
    )
    p_pf.add_argument(
        "--account-id",
        type=int,
        default=None,
        help="账户 id；省略时聚合所有活跃账户",
    )
    p_pf.add_argument(
        "--cost-method",
        choices=["fifo", "avg"],
        default="fifo",
        help="成本核算方法（默认 fifo）",
    )
    p_pf.add_argument(
        "--include-positions",
        action="store_true",
        help="包含完整持仓明细（默认仅返回汇总，省 token）",
    )
    p_pf.add_argument(
        "--no-risk",
        action="store_true",
        help="跳过风险报告（更快）",
    )
    p_pf.add_argument(
        "--as-of",
        default=None,
        help="快照日期 YYYY-MM-DD（默认今日）",
    )
    p_pf.set_defaults(func=cmd_portfolio_data)

    p_bt = sub.add_parser(
        "backtest-data",
        help="拉取回测摘要（整体 / 策略级 / 个股级），可列出可用策略",
    )
    bt_mode = p_bt.add_mutually_exclusive_group()
    bt_mode.add_argument(
        "--strategy",
        default=None,
        help="按策略 id 查（如 bull_trend / chan_theory；用 --list-strategies 看全部）",
    )
    bt_mode.add_argument(
        "--stock",
        default=None,
        help="按股票代码查（如 600519）",
    )
    bt_mode.add_argument(
        "--list-strategies",
        action="store_true",
        help="列出 strategies/*.yaml 里所有策略 id 与描述",
    )
    p_bt.add_argument(
        "--eval-window-days",
        type=int,
        default=30,
        help="评估窗口天数（默认 30）",
    )
    p_bt.add_argument(
        "--limit",
        type=int,
        default=10,
        help="个股模式下返回最近评估记录数（默认 10）",
    )
    p_bt.set_defaults(func=cmd_backtest_data)

    p_strat = sub.add_parser(
        "strategy-analyze",
        help="按 strategies/*.yaml 中的某个策略评估单只标的（rubric + 数据切片）",
    )
    p_strat.add_argument("--code", default=None, help="股票代码（与 --list-strategies 互斥）")
    p_strat.add_argument(
        "--strategy",
        default=None,
        help="策略 id (e.g. bull_trend / chan_theory)；接受 alias 或中文 display_name",
    )
    p_strat.add_argument(
        "--days",
        type=int,
        default=60,
        help="K 线回看天数（默认 60）",
    )
    p_strat.add_argument(
        "--list-strategies",
        action="store_true",
        help="列出 strategies/*.yaml 全部策略元数据",
    )
    p_strat.set_defaults(func=cmd_strategy_analyze)

    p_disc = sub.add_parser(
        "disclosure-data",
        help="拉 A 股个股近期公告（标题 / 类型 / 日期 / 链接）",
    )
    p_disc.add_argument("--code", required=True, help="A 股代码 (e.g. 600519)")
    p_disc.add_argument("--days", type=int, default=90, help="时间窗口（默认 90 天）")
    p_disc.add_argument("--limit", type=int, default=30, help="最多返回条数（默认 30）")
    p_disc.set_defaults(func=cmd_disclosure_data)

    p_sent = sub.add_parser(
        "sentiment-data",
        help="拉 A 股散户情绪代理指标（东财热度 / 雪球粉丝 / 百度投票）",
    )
    p_sent.add_argument("--code", required=True, help="A 股代码")
    p_sent.set_defaults(func=cmd_sentiment_data)

    p_est = sub.add_parser(
        "estimate-data",
        help="拉一致预期 + 分析师评级修正趋势（A 股走 akshare，美股 / 港股走 yfinance）",
    )
    p_est.add_argument("--code", required=True, help="股票代码（A 股 / 港股 / 美股）")
    p_est.set_defaults(func=cmd_estimate_data)

    p_earn = sub.add_parser(
        "earnings-data",
        help="财报前瞻 / 复盘（距财报日 <14d 走 preview，刚出 <14d 走 recap）",
    )
    p_earn.add_argument("--code", required=True, help="股票代码")
    p_earn.add_argument(
        "--mode",
        choices=["auto", "preview", "recap"],
        default="auto",
        help="模式选择（默认 auto：按距下次/上次财报日自动切）",
    )
    p_earn.set_defaults(func=cmd_earnings_data)

    p_val = sub.add_parser(
        "valuation-data",
        help="DCF + 相对估值 + SOTP 三角输出（rubric + 数据切片，结论由 Claude 写）",
    )
    p_val.add_argument("--code", required=True, help="股票代码")
    p_val.add_argument(
        "--methods",
        default="dcf,relative,sotp",
        help="估值方法（逗号分隔）；默认全开。可选: dcf, relative, sotp",
    )
    p_val.set_defaults(func=cmd_valuation_data)

    p_voice = sub.add_parser(
        "voice-data",
        help="KOL × News × Crowd 三层声音聚合 + 交叉判断（按 ticker / 主题）",
    )
    p_voice.add_argument("--ticker", required=True, help="股票代码 / cashtag (e.g. NVDA, 600519)")
    p_voice.add_argument("--days", type=int, default=14, help="回看天数（默认 14）")
    p_voice.add_argument(
        "--aliases",
        default=None,
        help="逗号分隔的中英文别名 (e.g. '英伟达,Nvidia') — 用于在 KOL 文本中匹配",
    )
    p_voice.set_defaults(func=cmd_voice_data)

    p_funda = sub.add_parser(
        "funda-data",
        help="美股 SEC EDGAR filings 列表（10-K / 10-Q / 8-K / proxy 等），返回 url 不下载",
    )
    p_funda.add_argument("--ticker", required=True, help="美股代码 (e.g. NVDA, AAPL)")
    p_funda.add_argument(
        "--types",
        default="10-K,10-Q,8-K",
        help="filing 类型逗号分隔；默认 '10-K,10-Q,8-K'",
    )
    p_funda.add_argument("--limit", type=int, default=10, help="最多返回 filing 数（默认 10）")
    p_funda.set_defaults(func=cmd_funda_data)

    p_opt = sub.add_parser(
        "options-data",
        help="期权 payoff 计算（covered_call / vertical / straddle / iron_condor 等，美股 yfinance 链）",
    )
    p_opt.add_argument("--ticker", required=True, help="美股标的代码")
    p_opt.add_argument(
        "--strategy",
        required=True,
        help="策略名（covered_call / cash_secured_put / vertical_call / vertical_put / straddle / strangle / collar / iron_condor）",
    )
    p_opt.add_argument("--expiry", default=None, help="到期日 YYYY-MM-DD；省略则用最近一个")
    p_opt.add_argument("--strike", type=float, default=None, help="单腿策略的行权价（covered_call / cash_secured_put / straddle）")
    p_opt.add_argument("--strike-long", dest="strike_long", type=float, default=None, help="vertical 策略的多腿行权价")
    p_opt.add_argument("--strike-short", dest="strike_short", type=float, default=None, help="vertical 策略的空腿行权价")
    p_opt.add_argument("--strike-put", dest="strike_put", type=float, default=None, help="strangle / collar 的 put 腿")
    p_opt.add_argument("--strike-call", dest="strike_call", type=float, default=None, help="strangle / collar 的 call 腿")
    p_opt.add_argument("--strikes", default=None, help="多腿策略，逗号分隔 (e.g. iron_condor: K_sp,K_lp,K_lc,K_sc)")
    p_opt.set_defaults(func=cmd_options_data)

    p_saas = sub.add_parser(
        "saas-valuation-data",
        help="SaaS 估值压缩（EV/ARR + Rule of 40 + peer compression history），仅美股",
    )
    p_saas.add_argument("--ticker", required=True, help="美股 SaaS 代码")
    p_saas.add_argument(
        "--peers",
        default=None,
        help="可选 peer ticker 列表（逗号分隔）；省略时用内置 SaaS 同业池",
    )
    p_saas.set_defaults(func=cmd_saas_valuation_data)

    p_tw = sub.add_parser(
        "twstock-data",
        help="台股正式数据源（FinMind）：月营收（近13个月 MoM/YoY/累计同比）+ 行情/市值 + 近5年财务；币种 TWD",
    )
    p_tw.add_argument("--code", default=None,
                      help="台股 4 位代码（如 2330 台积电 / 2317 鸿海 / 2382 广达 / 3017 奇鋐 / 2383 台光电）")
    p_tw.add_argument("--search", default=None,
                      help="按代码或名称搜索台股（如 台積 / 2330）；传此参数时忽略 --action")
    p_tw.add_argument(
        "--action", choices=["revenue", "quote", "financials", "all"],
        default="revenue",
        help="取数动作：revenue 月营收（默认）/ quote 行情 / financials 近5年财务 / all 全部",
    )
    p_tw.add_argument("--months", type=int, default=13,
                      help="月营收回溯月数（默认 13，覆盖近 13 个月与同比）")
    p_tw.set_defaults(func=cmd_twstock_data)

    p_ver = sub.add_parser(
        "verify-data",
        help="精确十进制验算（市值 / 估值 / 多源交叉 / Benford 造假检测 / 三情景 / 报告审计 / 终值三维翻转），零依赖",
    )
    p_ver.add_argument(
        "--mode", required=True,
        choices=[
            "market-cap", "valuation", "cross-validate", "benford",
            "three-scenario", "audit-report", "terminal-value",
        ],
        help="验证类型",
    )
    p_ver.add_argument(
        "--audit-action", dest="audit_action",
        choices=["extract", "verdict"], default=None,
        help="audit-report 动作：extract 抽取报告数字 / verdict 汇总验算结论",
    )
    p_ver.add_argument("--report", default=None, help="Markdown 报告路径（audit-report extract 必填）")
    p_ver.add_argument("--ratio", type=float, default=0.15,
                       help="一般数字抽样比例（audit-report extract，默认 0.15）")
    p_ver.add_argument("--seed", type=int, default=None,
                       help="随机种子（audit-report extract；默认由报告内容 sha256 派生）")
    p_ver.add_argument("--results", default=None,
                       help="audit-report verdict：JSON 列表或 extract 输出；支持字面量 / @file.json / -")
    p_ver.add_argument("--price", type=float, help="股价（market-cap / valuation / three-scenario）")
    p_ver.add_argument("--shares", type=float, help="总股本（market-cap）")
    p_ver.add_argument("--reported", type=float, help="报告市值（market-cap）")
    p_ver.add_argument("--currency", default="", help="币种")
    p_ver.add_argument("--eps", type=float, default=None, help="EPS（valuation / three-scenario）")
    p_ver.add_argument("--bvps", type=float, default=None, help="每股净资产")
    p_ver.add_argument("--fcf-per-share", dest="fcf_per_share", type=float, default=None)
    p_ver.add_argument("--dividend", type=float, default=None, help="每股股息")
    p_ver.add_argument("--revenue-per-share", dest="revenue_per_share", type=float, default=None)
    p_ver.add_argument("--field", default="", help="字段名（cross-validate）")
    p_ver.add_argument("--values", default=None,
                       help="cross-validate: JSON {来源:数值}；benford: JSON 数值数组。"
                            "支持字面量、@file.json 或 - (stdin)")
    p_ver.add_argument("--unit", default="", help="单位（cross-validate）")
    p_ver.add_argument("--tolerance", type=float, default=2.0, help="容差百分比（cross-validate）")
    p_ver.add_argument("--growth", nargs=3, type=float, default=None,
                       help="三情景年增速 乐观 中性 悲观，如 0.15 0.08 0.0")
    p_ver.add_argument("--pe", nargs=3, type=float, default=None,
                       help="三情景目标PE，如 25 20 15")
    p_ver.add_argument("--years", type=int, default=None,
                       help="预测期年数（three-scenario 默认 3；terminal-value 默认 10）")
    p_ver.add_argument("--roic", type=float, default=None,
                       help="terminal-value：稳态 ROIC，小数（0.20 = 20%%；>1 视为误传百分数报错）")
    p_ver.add_argument("--g", type=float, default=None,
                       help="terminal-value：永续增速 g，小数（0.04 = 4%%；必须 < r 且 < ROIC）")
    p_ver.add_argument("--r", type=float, default=None,
                       help="terminal-value：折现率 r，小数（0.10 = 10%%）")
    p_ver.add_argument("--mcap", type=float, default=None,
                       help="terminal-value：当前总市值（用于隐含 IRR / 三维翻转）")
    p_ver.add_argument("--terminal-profit", dest="terminal_profit", type=float,
                       default=None, help="terminal-value：终值年利润")
    p_ver.add_argument("--payout-ratio", dest="payout_ratio", type=float,
                       default=None, help="terminal-value：可选股息率-稀释率（小数，简化加总）")
    p_ver.add_argument("--delta-roic", dest="delta_roic", type=float, default=0.03,
                       help="terminal-value：ROIC 敏感性扰动幅度（默认 0.03）")
    p_ver.add_argument("--delta-g", dest="delta_g", type=float, default=0.01,
                       help="terminal-value：g 敏感性扰动幅度（默认 0.01）")
    p_ver.add_argument("--delta-r", dest="delta_r", type=float, default=0.01,
                       help="terminal-value：r 敏感性扰动幅度（默认 0.01）")
    p_ver.add_argument("--target-irr", dest="target_irr", type=float, default=None,
                       help="terminal-value：结论门槛 IRR（小数；默认 r）")
    p_ver.set_defaults(func=cmd_verify_data)

    p_qs = sub.add_parser(
        "quality-screen-data",
        help="7 条去劣硬指标筛选（ROE / FCF / 利息覆盖 / 毛利 / 现金流质量 / 净利率 / 股本膨胀），含 A/B/C 置信分级",
    )
    p_qs.add_argument("--codes", required=True, help="代码逗号分隔（A 股 6 位走 akshare，其余走 yfinance）")
    p_qs.set_defaults(func=cmd_quality_screen)

    # notebook-research subcommands
    p_init = sub.add_parser(
        "notebook-init",
        help="首次浏览器登录 NotebookLM（自动安装 chromium，约 200 MB）",
    )
    p_init.set_defaults(func=_cmd_notebook_init)

    p_nbsync = sub.add_parser(
        "notebook-sync",
        help="把 A 股财报 PDF 同步到 NotebookLM（每股一本 / 主题本）",
    )
    p_nbsync.add_argument(
        "--codes",
        required=True,
        help="A 股代码，逗号分隔；多个 code 时必须给 --notebook-name",
    )
    p_nbsync.add_argument(
        "--years",
        type=int,
        default=3,
        help="回溯年数（默认 3）",
    )
    p_nbsync.add_argument(
        "--all",
        action="store_true",
        help="不仅推主财报，也推所有公告（噪声大，谨慎）",
    )
    p_nbsync.add_argument(
        "--notebook-name",
        dest="notebook_name",
        default=None,
        help="主题 notebook 名（多 code 必填）",
    )
    p_nbsync.set_defaults(func=_cmd_notebook_sync)

    p_nblist = sub.add_parser(
        "notebook-list",
        help="列出本地维护的所有 notebook",
    )
    p_nblist.set_defaults(func=_cmd_notebook_list)

    p_nbask = sub.add_parser(
        "notebook-ask",
        help="向 notebook 提问（带引用）；--code 与 --notebook-name 二选一",
    )
    p_nbask.add_argument("--code", default=None)
    p_nbask.add_argument("--notebook-name", dest="notebook_name", default=None)
    p_nbask.add_argument("--q", required=True, help="问题")
    p_nbask.set_defaults(func=_cmd_notebook_ask)

    p_nbdel = sub.add_parser(
        "notebook-delete",
        help="删除 notebook（云端 + 本地）；--code 与 --notebook-name 二选一",
    )
    p_nbdel.add_argument("--code", default=None)
    p_nbdel.add_argument("--notebook-name", dest="notebook_name", default=None)
    p_nbdel.set_defaults(func=_cmd_notebook_delete)

    # Phase 1b: capability discovery + composite bundle
    p_cap = sub.add_parser(
        "capabilities",
        help="离线列出全部子命令能力（市场 / 资产类型 / 成本 / 副作用 / bundle profiles）",
    )
    p_cap.add_argument(
        "--category",
        choices=["data", "analysis", "valuation", "rigor", "portfolio", "notebook", "meta"],
        default=None,
        help="按能力类别过滤（可选）",
    )
    p_cap.set_defaults(func=cmd_capabilities)

    p_desc = sub.add_parser(
        "describe",
        help="离线查看某个子命令的参数 schema / 默认值 / 市场 / 副作用 / scripts/fin 示例",
    )
    p_desc.add_argument("subcommand", help="子命令名（如 stock-data / bundle）")
    p_desc.set_defaults(func=cmd_describe)

    p_doc = sub.add_parser(
        "doctor",
        help="检查 .venv / 核心与可选依赖 / stock_analysis.db / .env 键名 / skills 目录",
    )
    p_doc.add_argument(
        "--offline",
        action="store_true",
        help="仅做本地环境检查，不访问网络（推荐）",
    )
    p_doc.set_defaults(func=cmd_doctor)

    p_bundle = sub.add_parser(
        "bundle",
        help="按场景 profile 复合取数（单次调用共享缓存 + 槽位元数据 + 数据充分性）",
    )
    p_bundle.add_argument(
        "--profile",
        required=True,
        choices=["snapshot", "watch", "screen", "pulse", "earnings", "deep"],
        help="取数场景：snapshot | watch | screen | pulse | earnings | deep",
    )
    p_bundle.add_argument(
        "--codes",
        required=True,
        help="代码，逗号分隔（A 股 / 港股 / 美股，支持混合）",
    )
    p_bundle.add_argument(
        "--detail",
        choices=["summary", "evidence", "full"],
        default="summary",
        help="stdout 输出粒度（默认 summary）；--out 始终写 full bundle",
    )
    p_bundle.add_argument(
        "--days",
        type=int,
        default=None,
        help="覆盖历史窗口天数（与 profile 需求取较大值）",
    )
    p_bundle.add_argument(
        "--out",
        default=None,
        help="把完整 full bundle JSON 写到该文件（stdout 仍按 --detail 输出）",
    )
    p_bundle.set_defaults(func=cmd_bundle)

    return parser


def _configure_logging() -> None:
    logging.basicConfig(
        level=os.environ.get("LOG_LEVEL", "WARNING").upper(),
        stream=sys.stderr,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
        force=True,
    )


def run(argv: Optional[List[str]] = None) -> int:
    global _emit_target

    _configure_logging()
    parser = _build_parser()
    args = parser.parse_args(argv)
    if not getattr(args, "command", None):
        parser.print_help(sys.stderr)
        return 2

    # Capture the caller's stdout (or whatever pytest / redirect_stdout swapped
    # in) before running business code, then route stray prints to stderr.
    real_stdout = sys.stdout
    _emit_target = real_stdout
    sys.stdout = sys.stderr
    try:
        return args.func(args)
    finally:
        sys.stdout = real_stdout
        _emit_target = None


def main() -> None:
    try:
        sys.exit(run())
    except KeyboardInterrupt:
        sys.exit(130)


if __name__ == "__main__":
    main()
