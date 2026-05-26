"""US Congress / politician stock-trade fetcher.

Source: capitoltrades.com — server-rendered politician trade pages.
No API key required; politician IDs follow the bioguide format (e.g. P000197 = Pelosi).

Each row in the trades table contains: politician, issuer/ticker, published date,
traded date, filing delay, trade type, size range, and price (where available).
"""

from __future__ import annotations

import json
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import requests
from lxml import html

CAPITOLTRADES_URL = "https://www.capitoltrades.com/trades"
USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/120.0 Safari/537.36"
)

# Bioguide IDs for the politicians worth tracking. Add freely.
POLITICIANS: dict[str, dict[str, str]] = {
    "P000197": {"name": "Nancy Pelosi", "slug": "pelosi", "note": "Original Tier-3 target"},
}


class CongressFetchError(RuntimeError):
    pass


def _fetch_html(politician_id: str, timeout: int = 30) -> str:
    resp = requests.get(
        CAPITOLTRADES_URL,
        params={"politician": politician_id},
        headers={"User-Agent": USER_AGENT, "Accept-Language": "en-US,en;q=0.9"},
        timeout=timeout,
    )
    resp.raise_for_status()
    return resp.text


def _cell_text(cell) -> str:
    """Collect cell text, separating sub-elements with a space.

    CapitolTrades renders pieces of a value (e.g. day/month vs. year) in
    sibling spans without whitespace between them, so naive text_content()
    yields '26 Jan2026'. itertext() with a join fixes the gluing.
    """
    parts = [t.strip() for t in cell.itertext() if t and t.strip()]
    return re.sub(r"\s+", " ", " ".join(parts))


def _parse_trades(html_text: str) -> list[dict[str, Any]]:
    """Extract structured trade rows from a CapitolTrades politician page.

    Column layout (verified 2026): Politician | Traded Issuer | Published |
    Traded | Filed After | Owner | Type | Size | Price.
    """
    tree = html.fromstring(html_text)
    rows = tree.xpath("//table//tbody/tr")
    trades: list[dict[str, Any]] = []
    for row in rows:
        cells = [_cell_text(c) for c in row.xpath("./td")]
        if len(cells) < 7:
            continue
        ticker = _extract_ticker(cells[1])
        trades.append(
            {
                "politician": cells[0],
                "issuer": _strip_ticker_suffix(cells[1]),
                "ticker": ticker,
                "published": _isolate_date(cells[2]),
                "traded": _isolate_date(cells[3]),
                "filed_after": _normalize_filed_after(cells[4]),
                "owner": cells[5].lower(),
                "type": cells[6].lower(),
                "size": cells[7] if len(cells) > 7 else "",
                "price": cells[8] if len(cells) > 8 else "",
            }
        )
    return trades


# Capture ticker right before a colon-delimited exchange code (e.g. AB:US, MSFT:US).
_TICKER_WITH_EXCHANGE_RE = re.compile(r"\b([A-Z]{1,5})(?::[A-Z]{2,4})\b")


def _extract_ticker(issuer_text: str) -> str:
    """Pull the symbol out of strings like 'Alphabet Inc GOOGL:US'."""
    m = _TICKER_WITH_EXCHANGE_RE.search(issuer_text or "")
    return m.group(1) if m else ""


def _strip_ticker_suffix(issuer_text: str) -> str:
    """Return issuer text with the trailing ' TICK:EX' removed."""
    return _TICKER_WITH_EXCHANGE_RE.sub("", issuer_text or "").strip()


# Either ISO (2026-01-26) or '26 Jan 2026' (with normalized spaces).
_DATE_RE = re.compile(r"(\d{4}-\d{2}-\d{2})|(\d{1,2}\s+\w+\s+\d{4})")


def _isolate_date(text: str) -> str:
    m = _DATE_RE.search(text or "")
    return m.group(0) if m else text


def _normalize_filed_after(text: str) -> str:
    """CapitolTrades renders 'Filed After' with the unit before the number
    (e.g. 'days 7'). Re-order so the value reads naturally."""
    m = re.search(r"(days|day|hours|hour|months|month)\s*(\d+)", text or "")
    if m:
        return f"{m.group(2)} {m.group(1)}"
    return text


def fetch_politician_trades(politician_id: str) -> list[dict[str, Any]]:
    if politician_id not in POLITICIANS:
        # Permissive: still allow ad-hoc IDs, just no metadata enrichment
        pass
    html_text = _fetch_html(politician_id)
    trades = _parse_trades(html_text)
    if not trades:
        raise CongressFetchError(
            f"No trade rows parsed from CapitolTrades for {politician_id} — "
            f"the page may have changed or be JS-only now."
        )
    return trades


def save_trades(
    politician_id: str,
    trades: list[dict[str, Any]],
    out_root: Path,
    today: str | None = None,
) -> Path:
    meta = POLITICIANS.get(politician_id, {"name": politician_id, "slug": politician_id})
    today = today or datetime.now(timezone.utc).strftime("%Y-%m-%d")
    out_path = out_root / "congress" / meta["slug"] / f"{today}.json"
    out_path.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "politician_id": politician_id,
        "name": meta["name"],
        "fetched_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "count": len(trades),
        "trades": trades,
    }
    out_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return out_path
