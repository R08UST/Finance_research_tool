# -*- coding: utf-8 -*-
"""SEC EDGAR filings reader — thin wrapper over ``data_provider.sec_fetcher``.

US-only. For A-share filings deep-research, use ``notebook-research``.

Handler never raises.
"""

from __future__ import annotations

import logging
from datetime import datetime
from typing import Any, Dict, List, Optional

logger = logging.getLogger(__name__)


def _handle_get_sec_filings(
    ticker: str,
    types: Optional[List[str]] = None,
    limit: int = 10,
) -> Dict[str, Any]:
    """Return SEC EDGAR filings for a US ticker."""
    ticker = (ticker or "").strip()
    if not ticker:
        return {"error": "ticker is required"}

    # Defensive: refuse non-US codes
    tk_upper = ticker.upper()
    if tk_upper.startswith("HK") or tk_upper.endswith(".HK"):
        return {"error": "SEC EDGAR is US-only; use notebook-research for HK / A-share filings"}
    if tk_upper.isdigit() and len(tk_upper) == 6:
        return {"error": "SEC EDGAR is US-only; use notebook-research for A-share filings"}

    try:
        from data_provider.sec_fetcher import get_recent_filings
    except Exception as exc:  # noqa: BLE001
        return {"error": f"sec_fetcher import failed: {exc}"}

    try:
        result = get_recent_filings(ticker, types=types, limit=limit)
    except Exception as exc:  # noqa: BLE001
        return {"error": f"{type(exc).__name__}: {exc}"}

    if not isinstance(result, dict) or "error" in result:
        return result

    result["as_of"] = datetime.now().strftime("%Y-%m-%dT%H:%M:%S")
    return result
