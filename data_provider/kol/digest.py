"""Lightweight finance-signal scoring for KOL posts.

Goal is to surface posts that mention specific tickers, position changes, or
catalysts — not to do real NLP. Anything more sophisticated belongs upstream
in an agent that consumes this digest.
"""

from __future__ import annotations

import re
from typing import Any, Iterable

# $TICKER cashtags: 1-5 uppercase letters, optional .X suffix for class shares
CASHTAG_RE = re.compile(r"\$([A-Z]{1,5}(?:\.[A-Z])?)\b")

# Weight sums to a tweet-level score — order matters for tiebreaks only
ACTION_WORDS: dict[str, int] = {
    # Position changes
    "bought": 3, "sold": 3, "added": 2, "trimmed": 2,
    "long": 2, "short": 2, "buy": 2, "sell": 2,
    "exiting": 3, "entering": 3, "loaded": 2,
    "calls": 1, "puts": 1, "options": 1,
    # Catalysts
    "earnings": 2, "guidance": 2, "beat": 1, "miss": 1,
    "upgrade": 1, "downgrade": 1, "pt": 1, "price target": 2,
    "breakout": 1, "breakdown": 1, "support": 1, "resistance": 1,
    # Macro
    "fed": 2, "fomc": 2, "cpi": 2, "ppi": 2, "nfp": 2, "yield": 1,
    # Tech supply chain — surfaces structural takes from semis / AI infra KOLs
    "capex": 2, "hyperscaler": 2, "hyperscalers": 2,
    "fab": 2, "foundry": 2, "wafer": 1, "node": 1,
    "hbm": 2, "dram": 1, "nand": 1, "ddr": 1,
    "bottleneck": 2, "supply chain": 2, "throughput": 2,
    "yields": 1, "utilization": 1, "lead time": 2, "lead times": 2,
    "inference": 1, "training": 1, "scaling law": 2, "scaling laws": 2,
    "tco": 1, "asp": 1, "bom": 1,
    "tariff": 2, "tariffs": 2, "export control": 2, "export controls": 2,
}

# Common US large-cap tickers without $ prefix worth catching as a hint.
# Intentionally narrow to avoid false positives on common English words.
NAKED_TICKERS = {
    "NVDA", "TSLA", "AAPL", "MSFT", "GOOGL", "GOOG", "AMZN", "META",
    "AMD", "AVGO", "TSM", "ASML", "MU", "INTC", "QCOM", "ARM",
    "PLTR", "SMCI", "NFLX", "CRM", "ORCL", "COIN", "MSTR",
    "SPY", "QQQ", "IWM", "DIA", "VIX",
}


def _tokenize_words(text: str) -> set[str]:
    """Lowercased word set for action-word matching."""
    return set(re.findall(r"[a-z]+(?:\s[a-z]+)?", (text or "").lower()))


def score_tweet(text: str | None) -> dict[str, Any]:
    """Return a small structured score for a single piece of text.

    Score = 2 * #cashtags + sum(action weights) + #naked_tickers.
    """
    text = text or ""
    cashtags = sorted(set(CASHTAG_RE.findall(text)))

    text_lower = text.lower()
    actions: list[str] = []
    action_score = 0
    for word, weight in ACTION_WORDS.items():
        # word boundary check, not just substring — avoids "shorten" matching "short"
        if re.search(rf"\b{re.escape(word)}\b", text_lower):
            actions.append(word)
            action_score += weight

    naked = sorted({tk for tk in NAKED_TICKERS if re.search(rf"\b{tk}\b", text)})

    score = 2 * len(cashtags) + action_score + len(naked)
    return {
        "cashtags": cashtags,
        "naked_tickers": naked,
        "actions": actions,
        "score": score,
    }


def build_digest(
    items: Iterable[dict[str, Any]],
    text_field: str = "text",
    min_score: int = 1,
) -> list[dict[str, Any]]:
    """Score each item and return only those above min_score, sorted desc."""
    scored: list[dict[str, Any]] = []
    for item in items:
        s = score_tweet(item.get(text_field))
        if s["score"] >= min_score:
            scored.append({**item, "_signal": s})
    scored.sort(key=lambda x: x["_signal"]["score"], reverse=True)
    return scored
