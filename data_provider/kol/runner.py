"""Daily KOL pull + digest runner.

Usage (from repo root):
    python -m data_provider.kol.runner --target x
    python -m data_provider.kol.runner --target youtube
    python -m data_provider.kol.runner --target all --limit 30

Writes raw JSON under data/kol/{x,youtube}/<handle>/<YYYY-MM-DD>.json
and a finance-signal digest at data/kol/digest/<YYYY-MM-DD>.json
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

from data_provider.kol._opencli import OpenCLIError, doctor_ok
from data_provider.kol.config import X_KOLS, YOUTUBE_CHANNELS
from data_provider.kol.congress_fetcher import (
    POLITICIANS,
    CongressFetchError,
    fetch_politician_trades,
    save_trades,
)
from data_provider.kol.digest import build_digest
from data_provider.kol.x_fetcher import fetch_user_tweets, save_tweets
from data_provider.kol.youtube_fetcher import (
    fetch_and_save_transcript_if_missing,
    fetch_channel,
    save_channel,
)

REPO_ROOT = Path(__file__).resolve().parents[2]
DATA_ROOT = REPO_ROOT / "data" / "kol"


def _today() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d")


# Per-category trust knob: how high the score needs to be for a tweet to
# land in the digest. Lower threshold = more permissive (higher trust).
# - macro: structural analysts; their baseline output is worth surfacing
# - live_trading: position changes are usually self-tagged with cashtags
# - others: need a real keyword hit to clear the noise floor
_X_MIN_SCORE_BY_CATEGORY: dict[str, int] = {
    "macro": 0,
    "live_trading": 1,
    "analyst": 2,
    "individual": 2,
    "contrarian": 2,
    "permabull": 2,
}


def run_x(limit: int) -> list[dict]:
    today = _today()
    digest_rows: list[dict] = []
    for kol in X_KOLS:
        handle = kol["handle"]
        try:
            tweets = fetch_user_tweets(handle, limit=limit)
        except OpenCLIError as exc:
            print(f"[x] {handle} FAILED: {exc}", file=sys.stderr)
            continue
        path = save_tweets(handle, tweets, DATA_ROOT, today=today)
        min_score = _X_MIN_SCORE_BY_CATEGORY.get(kol["category"], 2)
        scored = build_digest(tweets, text_field="text", min_score=min_score)
        for s in scored:
            digest_rows.append(
                {
                    "source": "x",
                    "handle": handle,
                    "name": kol["name"],
                    "category": kol["category"],
                    "url": s.get("url"),
                    "created_at": s.get("created_at"),
                    "text": s.get("text"),
                    "signal": s["_signal"],
                }
            )
        print(f"[x] {handle}: {len(tweets)} tweets, {len(scored)} signal hits -> {path}")
    return digest_rows


def run_youtube(limit: int, transcripts: bool = False, transcripts_per_channel: int = 2) -> list[dict]:
    today = _today()
    digest_rows: list[dict] = []
    for ch in YOUTUBE_CHANNELS:
        cid = ch["handle"]
        try:
            data = fetch_channel(cid, limit=limit)
        except OpenCLIError as exc:
            print(f"[yt] {cid} FAILED: {exc}", file=sys.stderr)
            continue
        path = save_channel(cid, data, DATA_ROOT, today=today)
        videos = data.get("videos") or data.get("items") or []
        # min_score=0 — surface every recent video; channel publishing rate is
        # already a strong filter, and Chinese titles rarely match the English
        # signal keyword list anyway.
        scored = build_digest(videos, text_field="title", min_score=0)

        new_transcripts = 0
        if transcripts:
            # Only top-N most recent videos with a parseable URL — transcripts
            # are slow (each is a separate browser-driven fetch).
            for video in videos[:transcripts_per_channel]:
                url = video.get("url")
                if not url or "watch?v=" not in url:
                    continue
                try:
                    _, fetched = fetch_and_save_transcript_if_missing(url, DATA_ROOT)
                    if fetched:
                        new_transcripts += 1
                except OpenCLIError as exc:
                    # Both opencli and youtube-transcript-api errors include
                    # multi-line stack traces; the first line is enough.
                    summary = str(exc).splitlines()[0]
                    print(f"[yt] transcript skipped for {url}: {summary}", file=sys.stderr)

        for s in scored:
            digest_rows.append(
                {
                    "source": "youtube",
                    "channel": cid,
                    "name": ch["name"],
                    "category": ch["category"],
                    "url": s.get("url") or s.get("link"),
                    "duration": s.get("duration"),
                    "title": s.get("title"),
                    "signal": s["_signal"],
                }
            )
        suffix = f", {new_transcripts} new transcripts" if transcripts else ""
        print(f"[yt] {cid}: {len(videos)} videos, {len(scored)} surfaced{suffix} -> {path}")
    return digest_rows


def run_congress() -> list[dict]:
    today = _today()
    digest_rows: list[dict] = []
    for politician_id, meta in POLITICIANS.items():
        try:
            trades = fetch_politician_trades(politician_id)
        except (CongressFetchError, Exception) as exc:
            print(f"[congress] {meta['name']} FAILED: {exc}", file=sys.stderr)
            continue
        path = save_trades(politician_id, trades, DATA_ROOT, today=today)
        # Recent activity is the signal here — surface the latest 10 published
        # rows into the digest. CapitolTrades returns newest first.
        for t in trades[:10]:
            digest_rows.append(
                {
                    "source": "congress",
                    "politician_id": politician_id,
                    "name": meta["name"],
                    "category": "live_trading",
                    "ticker": t.get("ticker"),
                    "type": t.get("type"),
                    "size": t.get("size"),
                    "published": t.get("published"),
                    "traded": t.get("traded"),
                    "filed_after": t.get("filed_after"),
                    "issuer": t.get("issuer"),
                    "signal": {
                        "cashtags": [t.get("ticker")] if t.get("ticker") else [],
                        "naked_tickers": [],
                        "actions": [t.get("type", "")],
                        # Fixed mid-range score so congress trades land between
                        # the strongest tweet hits and the noisy ones.
                        "score": 5,
                    },
                }
            )
        print(f"[congress] {meta['name']}: {len(trades)} trades -> {path}")
    return digest_rows


def write_digest(rows: list[dict]) -> Path:
    today = _today()
    out = DATA_ROOT / "digest" / f"{today}.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    rows.sort(key=lambda r: r["signal"]["score"], reverse=True)
    out.write_text(
        json.dumps(
            {"date": today, "count": len(rows), "items": rows},
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )
    return out


def main() -> int:
    parser = argparse.ArgumentParser(description="Pull KOL feeds via OpenCLI + scrapers")
    parser.add_argument(
        "--target", choices=["x", "youtube", "congress", "all"], default="all",
        help="Which source to pull",
    )
    parser.add_argument("--limit", type=int, default=20, help="Items per KOL")
    parser.add_argument(
        "--with-transcripts", action="store_true",
        help="Also fetch YouTube transcripts (slow; only top-N per channel)",
    )
    parser.add_argument(
        "--transcripts-per-channel", type=int, default=2,
        help="Max transcripts to fetch per YT channel when --with-transcripts is on",
    )
    parser.add_argument(
        "--skip-doctor", action="store_true",
        help="Skip the opencli doctor health check",
    )
    args = parser.parse_args()

    needs_opencli = args.target in ("x", "youtube", "all")
    if needs_opencli and not args.skip_doctor and not doctor_ok():
        print(
            "[!] opencli doctor failed. Make sure the daemon is running and the\n"
            "    Browser Bridge Chrome extension is connected, with X/YT logged in.",
            file=sys.stderr,
        )
        return 2

    rows: list[dict] = []
    if args.target in ("x", "all"):
        rows.extend(run_x(args.limit))
    if args.target in ("youtube", "all"):
        rows.extend(
            run_youtube(
                args.limit,
                transcripts=args.with_transcripts,
                transcripts_per_channel=args.transcripts_per_channel,
            )
        )
    if args.target in ("congress", "all"):
        rows.extend(run_congress())

    digest_path = write_digest(rows)
    print(f"[digest] {len(rows)} items -> {digest_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
