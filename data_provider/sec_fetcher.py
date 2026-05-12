# -*- coding: utf-8 -*-
"""SEC EDGAR thin client (read-only).

Public endpoints:
- ticker → CIK lookup: https://www.sec.gov/files/company_tickers.json
- submissions: https://data.sec.gov/submissions/CIK{10-digit}.json

EDGAR requires a custom ``User-Agent`` (per their policy). Provide via
``SEC_USER_AGENT`` env var, e.g.::

    SEC_USER_AGENT="Your Name your.email@example.com"

If absent, falls back to a generic header and **warns**; SEC may rate-limit.

Functions never raise — return ``{"error": ...}`` on failure.
"""

from __future__ import annotations

import logging
import os
from typing import Any, Dict, List, Optional

logger = logging.getLogger(__name__)

EDGAR_TICKER_MAP_URL = "https://www.sec.gov/files/company_tickers.json"
EDGAR_SUBMISSIONS_URL = "https://data.sec.gov/submissions/CIK{cik}.json"
EDGAR_FILING_ARCHIVE = "https://www.sec.gov/Archives/edgar/data/{cik_int}/{accession_nodash}/{primary_doc}"


def _user_agent() -> str:
    ua = os.environ.get("SEC_USER_AGENT", "").strip()
    if ua:
        return ua
    logger.warning("SEC_USER_AGENT not set; SEC EDGAR may rate-limit. Set it to 'Your Name your.email@example.com'")
    return "Finance_research_tool/dev (no-contact-provided)"


def _http_get_json(url: str, timeout: int = 15) -> Dict[str, Any]:
    try:
        import requests  # type: ignore
    except Exception as exc:  # noqa: BLE001
        return {"error": f"requests not installed: {exc}"}

    headers = {"User-Agent": _user_agent(), "Accept": "application/json"}
    try:
        resp = requests.get(url, headers=headers, timeout=timeout)
    except Exception as exc:  # noqa: BLE001
        return {"error": f"http GET {url} failed: {exc}"}

    if resp.status_code != 200:
        return {"error": f"http {resp.status_code} from {url}"}
    try:
        return resp.json()
    except Exception as exc:  # noqa: BLE001
        return {"error": f"json decode failed: {exc}"}


# Process-level cache for the ticker map — it's ~5 MB and rarely changes.
_TICKER_MAP_CACHE: Optional[Dict[str, str]] = None


def _load_ticker_map() -> Dict[str, str]:
    """Return ticker (upper) → 10-digit zero-padded CIK string."""
    global _TICKER_MAP_CACHE
    if _TICKER_MAP_CACHE is not None:
        return _TICKER_MAP_CACHE

    raw = _http_get_json(EDGAR_TICKER_MAP_URL)
    if isinstance(raw, dict) and "error" in raw:
        return {}

    out: Dict[str, str] = {}
    for _, row in (raw or {}).items():
        try:
            ticker = str(row.get("ticker", "")).upper()
            cik = int(row.get("cik_str", 0))
            if ticker and cik:
                out[ticker] = f"{cik:010d}"
        except Exception:
            continue

    _TICKER_MAP_CACHE = out
    return out


def lookup_cik(ticker: str) -> Optional[str]:
    """Return 10-digit zero-padded CIK string, or None if not found."""
    tk = (ticker or "").strip().upper()
    if not tk:
        return None
    mapping = _load_ticker_map()
    return mapping.get(tk)


def get_recent_filings(ticker: str, types: Optional[List[str]] = None, limit: int = 10) -> Dict[str, Any]:
    """Return recent SEC filings for a US ticker.

    Returns shape::

        {
          "ticker": "NVDA",
          "cik": "0001045810",
          "company_name": "NVIDIA CORP",
          "filings": [
            {"type": "10-Q", "filed_date": "2026-02-21", "period_of_report": "2025-10-26",
             "accession_no": "0001045810-25-000123",
             "primary_doc": "nvda-...htm",
             "url": "https://www.sec.gov/..."},
            ...
          ],
          "summary": {"by_type": {"10-K": 1, "10-Q": 4, "8-K": 12}}
        }

    Or ``{"error": "..."}`` on failure.
    """
    cik = lookup_cik(ticker)
    if cik is None:
        return {"error": f"ticker {ticker} not found in SEC EDGAR ticker map"}

    submissions = _http_get_json(EDGAR_SUBMISSIONS_URL.format(cik=cik))
    if isinstance(submissions, dict) and "error" in submissions:
        return submissions

    recent = (submissions or {}).get("filings", {}).get("recent", {})
    if not recent:
        return {"error": "no recent filings block in submissions"}

    forms = recent.get("form") or []
    accessions = recent.get("accessionNumber") or []
    filing_dates = recent.get("filingDate") or []
    report_dates = recent.get("reportDate") or []
    primary_docs = recent.get("primaryDocument") or []

    n = min(len(forms), len(accessions), len(filing_dates))
    cik_int = int(cik)

    filtered: List[Dict[str, Any]] = []
    by_type: Dict[str, int] = {}
    types_upper = [t.upper() for t in types] if types else None

    for i in range(n):
        form = str(forms[i]).upper()
        if types_upper and form not in types_upper:
            continue
        accession = str(accessions[i])
        accession_nodash = accession.replace("-", "")
        primary = str(primary_docs[i]) if i < len(primary_docs) else ""
        url = EDGAR_FILING_ARCHIVE.format(
            cik_int=cik_int,
            accession_nodash=accession_nodash,
            primary_doc=primary,
        ) if primary else f"https://www.sec.gov/cgi-bin/browse-edgar?action=getcompany&CIK={cik}&type={form}"

        filtered.append({
            "type": form,
            "filed_date": str(filing_dates[i]) if i < len(filing_dates) else None,
            "period_of_report": str(report_dates[i]) if i < len(report_dates) else None,
            "accession_no": accession,
            "primary_doc": primary or None,
            "url": url,
        })
        by_type[form] = by_type.get(form, 0) + 1
        if len(filtered) >= limit:
            break

    return {
        "ticker": ticker.upper(),
        "cik": cik,
        "company_name": submissions.get("name"),
        "sic": submissions.get("sic"),
        "sic_description": submissions.get("sicDescription"),
        "filings": filtered,
        "summary": {"by_type": by_type, "returned": len(filtered)},
    }
