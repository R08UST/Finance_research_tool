# -*- coding: utf-8 -*-
"""Strategy analysis — pull the rubric from ``strategies/<id>.yaml`` and
package the data slots a strategy needs.

This is **not** a backtest. It returns:

- ``strategy``: metadata + ``instructions`` text from the YAML (a rubric the
  calling agent applies)
- ``data``: live data slots the YAML's ``required_tools`` typically need
  (``trend`` / ``volume`` / ``history`` / ``quote``)

The agent then writes the verdict by applying the rubric to the data —
matching the data-layer architecture the rest of the project uses.
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any, Dict, List, Optional

logger = logging.getLogger(__name__)

# Repo root: src/agent/tools/strategy_tools.py -> 3 parents up
_REPO_ROOT = Path(__file__).resolve().parents[3]
_STRATEGIES_DIR = _REPO_ROOT / "strategies"


def _load_yaml(path: Path) -> Dict[str, Any]:
    import yaml  # type: ignore

    with path.open("r", encoding="utf-8") as f:
        return yaml.safe_load(f) or {}


def list_strategy_files() -> List[Path]:
    if not _STRATEGIES_DIR.is_dir():
        return []
    return sorted(_STRATEGIES_DIR.glob("*.yaml"))


def find_strategy_file(strategy_id: str) -> Optional[Path]:
    """Match by file stem OR ``name`` field OR an alias."""
    sid = (strategy_id or "").strip()
    if not sid:
        return None

    direct = _STRATEGIES_DIR / f"{sid}.yaml"
    if direct.is_file():
        return direct

    for path in list_strategy_files():
        try:
            data = _load_yaml(path)
        except Exception:  # noqa: BLE001
            continue
        if data.get("name") == sid:
            return path
        aliases = data.get("aliases") or []
        if isinstance(aliases, list) and sid in aliases:
            return path
    return None


def _strategy_summary(data: Dict[str, Any], path: Path) -> Dict[str, Any]:
    return {
        "id": data.get("name") or path.stem,
        "display_name": data.get("display_name"),
        "description": data.get("description"),
        "category": data.get("category"),
        "required_tools": data.get("required_tools") or [],
        "aliases": data.get("aliases") or [],
        "market_regimes": data.get("market_regimes") or [],
    }


def _handle_list_strategies() -> Dict[str, Any]:
    items: List[Dict[str, Any]] = []
    for path in list_strategy_files():
        try:
            data = _load_yaml(path)
        except Exception as exc:  # noqa: BLE001
            items.append({"id": path.stem, "error": str(exc)})
            continue
        items.append(_strategy_summary(data, path))
    return {"strategies": items, "total": len(items)}


def _handle_run_strategy_analysis(
    code: str,
    strategy_id: str,
    days: int = 60,
) -> Dict[str, Any]:
    """Build a strategy-flavored data bundle for ``code`` keyed to ``strategy_id``.

    Returns
    -------
    {
      "strategy": { ...metadata, "instructions": "...rubric text..." },
      "data": {
        "quote": ..., "trend": ..., "volume": ..., "history": ...
      },
      "code": "<code>"
    }
    """
    code = (code or "").strip()
    if not code:
        return {"error": "code is required"}

    path = find_strategy_file(strategy_id)
    if path is None:
        return {
            "error": f"strategy {strategy_id!r} not found in strategies/. "
                     f"Use --list-strategies to see available ids."
        }

    try:
        data = _load_yaml(path)
    except Exception as exc:  # noqa: BLE001
        return {"error": f"failed to read {path.name}: {exc}"}

    summary = _strategy_summary(data, path)
    summary["instructions"] = data.get("instructions") or ""

    # Pull the data slots the agent will need to apply the rubric.
    bundle: Dict[str, Any] = {"code": code, "strategy": summary, "data": {}}

    def _safe(fn, *args, **kwargs):
        try:
            return fn(*args, **kwargs)
        except Exception as exc:  # noqa: BLE001
            logger.warning("strategy slot %s failed", getattr(fn, "__name__", fn), exc_info=True)
            return {"error": f"{type(exc).__name__}: {exc}"}

    from src.agent.tools.data_tools import (
        _handle_get_realtime_quote,
        _handle_get_daily_history,
    )
    from src.agent.tools.analysis_tools import (
        _handle_analyze_trend,
        _handle_get_volume_analysis,
        _handle_analyze_pattern,
    )

    bundle["data"]["quote"] = _safe(_handle_get_realtime_quote, code)
    bundle["data"]["history"] = _safe(_handle_get_daily_history, code, days=days)
    bundle["data"]["trend"] = _safe(_handle_analyze_trend, code)
    bundle["data"]["volume"] = _safe(_handle_get_volume_analysis, code, days=min(days, 30))

    # Pattern is useful for most strategies; cheap so include unconditionally.
    bundle["data"]["pattern"] = _safe(_handle_analyze_pattern, code, days=days)

    return bundle
