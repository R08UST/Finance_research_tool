"""KOL tracker for X.com and YouTube via OpenCLI.

Read-only ingestion of finance KOL feeds. Data flows:
    opencli (Chrome session) -> JSON -> digest filter -> data/kol/...
"""

from data_provider.kol.config import X_KOLS, YOUTUBE_CHANNELS
from data_provider.kol.congress_fetcher import (
    POLITICIANS,
    fetch_politician_trades,
    save_trades,
)
from data_provider.kol.digest import build_digest, score_tweet
from data_provider.kol.x_fetcher import fetch_profile, fetch_user_tweets
from data_provider.kol.youtube_fetcher import (
    fetch_and_save_transcript_if_missing,
    fetch_channel,
    fetch_transcript,
)

__all__ = [
    "X_KOLS",
    "YOUTUBE_CHANNELS",
    "POLITICIANS",
    "fetch_user_tweets",
    "fetch_profile",
    "fetch_channel",
    "fetch_transcript",
    "fetch_and_save_transcript_if_missing",
    "fetch_politician_trades",
    "save_trades",
    "score_tweet",
    "build_digest",
]
