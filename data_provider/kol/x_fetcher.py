"""X.com (Twitter) fetcher using OpenCLI.

Output JSON shape (each tweet, per opencli twitter tweets schema):
    id, author, created_at, is_retweet, text,
    likes, retweets, replies, views,
    url, has_media, media_urls
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from data_provider.kol._opencli import run_json


def fetch_user_tweets(username: str, limit: int = 20) -> list[dict[str, Any]]:
    handle = username.lstrip("@")
    data = run_json(["twitter", "tweets", handle, "--limit", str(limit)])
    if isinstance(data, dict) and "items" in data:
        data = data["items"]
    if not isinstance(data, list):
        raise ValueError(f"Unexpected tweets payload shape for {handle}: {type(data)}")
    return data


def fetch_profile(username: str) -> dict[str, Any]:
    handle = username.lstrip("@")
    data = run_json(["twitter", "profile", handle])
    if isinstance(data, list) and data:
        data = data[0]
    if not isinstance(data, dict):
        raise ValueError(f"Unexpected profile payload shape for {handle}: {type(data)}")
    return data


def save_tweets(
    username: str,
    tweets: list[dict[str, Any]],
    out_root: Path,
    today: str | None = None,
) -> Path:
    handle = username.lstrip("@")
    today = today or datetime.now(timezone.utc).strftime("%Y-%m-%d")
    out_path = out_root / "x" / handle / f"{today}.json"
    out_path.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "handle": handle,
        "fetched_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "count": len(tweets),
        "tweets": tweets,
    }
    out_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return out_path
