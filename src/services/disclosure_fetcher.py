"""Fetch + filter disclosure list for a given A-share code.

Wraps the existing ``src.agent.tools.disclosure_tools`` akshare path and adds
a main-report filter so that only the *primary* periodic report PDFs (annual,
half-year, quarterly) are pushed into a NotebookLM notebook. Excerpt /
English / correction versions are dropped.

cninfo direct fallback hook is reserved for future work; current
implementation returns the akshare result only.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional

from src.services.pdf_downloader import Filing

logger = logging.getLogger(__name__)


_PERIODIC_HINT = re.compile(
    r"(年度报告|半年度报告|第[一二三]?季度报告|半年报|一季报|三季报|年报)"
)
_DROP_HINT = re.compile(
    r"(摘要|英文版|英文|更正|取消|提示性公告|已取消)",
    flags=re.IGNORECASE,
)
_ENGLISH_HINT = re.compile(r"english|annual report", flags=re.IGNORECASE)


def _is_main_periodic_report(title: str) -> bool:
    if not title:
        return False
    if _DROP_HINT.search(title):
        return False
    if _ENGLISH_HINT.search(title) and not _PERIODIC_HINT.search(title):
        return False
    return bool(_PERIODIC_HINT.search(title))


def _raw_akshare_disclosures(symbol: str) -> Optional[Dict[str, Any]]:
    """Indirection seam — patched by tests."""
    from src.agent.tools.disclosure_tools import _try_akshare_notice
    return _try_akshare_notice(symbol)


def _filter_by_years(items: List[Dict[str, Any]], years: int) -> List[Dict[str, Any]]:
    if years <= 0:
        return items
    cutoff = datetime.now().date() - timedelta(days=years * 365)
    out = []
    for it in items:
        d = it.get("date")
        if not d:
            out.append(it)
            continue
        try:
            if datetime.strptime(d[:10], "%Y-%m-%d").date() >= cutoff:
                out.append(it)
        except ValueError:
            out.append(it)
    return out


@dataclass(frozen=True)
class FetchResult:
    items: List[Filing]
    source: str


class DisclosureFetcher:
    def list_filings(
        self, code: str, *, years: int = 3, only_main: bool = True,
    ) -> List[Filing]:
        symbol = code.strip()
        if symbol.upper().startswith(("SH", "SZ")):
            symbol = symbol[2:]

        raw = _raw_akshare_disclosures(symbol)
        if raw is None:
            return []
        items = raw["items"]
        items = _filter_by_years(items, years)
        if only_main:
            items = [it for it in items if _is_main_periodic_report(it.get("title") or "")]
        return [
            Filing(
                date=it.get("date"),
                title=it.get("title"),
                type=it.get("type"),
                url=it.get("url"),
                code=code,
            )
            for it in items
            if it.get("url")
        ]
