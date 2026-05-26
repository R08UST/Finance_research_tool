"""YouTube channel + transcript fetcher using OpenCLI.

`opencli youtube channel <id|@handle>` returns channel info with recent videos.
`opencli youtube transcript <video_url>` returns the full transcript.
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from data_provider.kol._opencli import OpenCLIError, run_json


_VIDEO_SEPARATOR_VALUE = "--- Recent Videos ---"

import re

_DURATION_RE = re.compile(r"^\d{1,2}:\d{2}(?::\d{2})?$")
_URL_RE = re.compile(r"https?://\S+")
_VIEWS_TOKENS = ("次观看", "views", "观看")
_TIME_TOKENS = ("前", "ago")


def _classify_part(part: str) -> str:
    """Bucket a pipe-separated value-part into one of the known field types.

    OpenCLI's channel listing emits 3 pipe parts whose meaning shifts with
    locale: zh channels often produce `duration | author | url`, while en
    channels produce `duration | views | publish_time` and drop the URL.
    """
    if _DURATION_RE.match(part):
        return "duration"
    if _URL_RE.search(part):
        return "url"
    if any(tok in part for tok in _VIEWS_TOKENS):
        return "views"
    if any(tok in part for tok in _TIME_TOKENS):
        return "published_at"
    return "author"


def _parse_channel_rows(rows: list[dict[str, Any]]) -> dict[str, Any]:
    """OpenCLI returns a flat field/value list; reshape into info + videos.

    Each video row looks like:
        {"field": "<title>", "value": "<part1> | <part2> | <part3>"}
    where the parts are heuristically classified by content.
    """
    info: dict[str, str] = {}
    videos: list[dict[str, str]] = []
    in_videos = False
    for row in rows:
        field = str(row.get("field", ""))
        value = row.get("value", "")
        if not in_videos:
            if value == _VIDEO_SEPARATOR_VALUE:
                in_videos = True
                continue
            info[field] = value
            continue

        parts = [p.strip() for p in str(value).split("|")]
        video: dict[str, str] = {
            "title": field,
            "duration": "",
            "author": "",
            "url": "",
            "views": "",
            "published_at": "",
        }
        for part in parts:
            if not part:
                continue
            kind = _classify_part(part)
            # Only take the first occurrence of each kind so partial overlaps
            # (e.g. an unparsed token classified as 'author') don't clobber
            # the first real hit.
            if not video.get(kind):
                video[kind] = part
        videos.append(video)
    return {"info": info, "videos": videos}


def fetch_channel(channel_id: str, limit: int = 10) -> dict[str, Any]:
    """Fetch channel metadata + recent videos.

    `channel_id` accepts either UCxxxx or @handle form.
    Returns: {"info": {...metadata...}, "videos": [{"title", "duration", "author", "url"}, ...]}
    """
    data = run_json(
        ["youtube", "channel", channel_id, "--limit", str(min(limit, 30))]
    )
    if isinstance(data, list):
        return _parse_channel_rows(data)
    if isinstance(data, dict):
        return data
    raise ValueError(f"Unexpected channel payload shape for {channel_id}: {type(data)}")


def _fetch_transcript_via_opencli(video_url: str) -> dict[str, Any]:
    data = run_json(["youtube", "transcript", video_url])
    if isinstance(data, list):
        data = {"segments": data}
    if not isinstance(data, dict):
        raise ValueError(f"Unexpected transcript payload shape for {video_url}: {type(data)}")
    return data


def _video_id_for_api(video_url: str) -> str:
    if "v=" in video_url:
        return video_url.split("v=", 1)[1].split("&", 1)[0]
    return video_url.rstrip("/").split("/")[-1].split("?", 1)[0]


def _fetch_transcript_via_pyapi(video_url: str) -> dict[str, Any]:
    """Fallback path using youtube-transcript-api (pure-Python, no browser).

    Tries English first, then any available language. Raises ImportError if
    the optional dependency isn't installed.
    """
    from youtube_transcript_api import YouTubeTranscriptApi

    api = YouTubeTranscriptApi()
    video_id = _video_id_for_api(video_url)
    transcript_list = api.list(video_id)
    chosen = None
    try:
        chosen = transcript_list.find_transcript(["en", "en-US", "en-GB"])
    except Exception:
        try:
            chosen = transcript_list.find_generated_transcript(["en", "en-US"])
        except Exception:
            transcripts = list(transcript_list)
            if transcripts:
                chosen = transcripts[0]
    if chosen is None:
        raise OpenCLIError(f"No transcripts available for {video_url}")
    fetched = chosen.fetch()
    segments = [
        {"text": s.text, "start": s.start, "duration": s.duration}
        for s in fetched
    ]
    return {
        "language": chosen.language,
        "language_code": chosen.language_code,
        "is_generated": chosen.is_generated,
        "segments": segments,
        "_source": "youtube-transcript-api",
    }


def fetch_transcript(video_url: str) -> dict[str, Any]:
    """Fetch a transcript, preferring opencli but falling back to the Python
    library when opencli's caption endpoint returns an empty response (a
    known upstream bug as of opencli v1.7.x).
    """
    try:
        result = _fetch_transcript_via_opencli(video_url)
        result.setdefault("_source", "opencli")
        return result
    except OpenCLIError as opencli_exc:
        try:
            return _fetch_transcript_via_pyapi(video_url)
        except ImportError:
            raise opencli_exc
        except Exception as fallback_exc:
            raise OpenCLIError(
                f"Both transcript paths failed for {video_url}: "
                f"opencli={opencli_exc}; pyapi={fallback_exc}"
            ) from fallback_exc


def save_channel(
    channel_id: str,
    channel_data: dict[str, Any],
    out_root: Path,
    today: str | None = None,
) -> Path:
    safe_id = channel_id.lstrip("@").replace("/", "_")
    today = today or datetime.now(timezone.utc).strftime("%Y-%m-%d")
    out_path = out_root / "youtube" / safe_id / f"{today}.json"
    out_path.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "channel_id": channel_id,
        "fetched_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "data": channel_data,
    }
    out_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return out_path


def _video_id_from_url(video_url: str) -> str:
    # Handles watch?v=ID, watch?v=ID&t=..., and youtu.be/ID variants
    if "v=" in video_url:
        return video_url.split("v=", 1)[1].split("&", 1)[0]
    return video_url.rstrip("/").split("/")[-1].split("?", 1)[0]


def transcript_path(video_url: str, out_root: Path) -> Path:
    return out_root / "youtube_transcripts" / f"{_video_id_from_url(video_url)}.json"


def save_transcript(
    video_url: str,
    transcript: dict[str, Any],
    out_root: Path,
) -> Path:
    out_path = transcript_path(video_url, out_root)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "video_url": video_url,
        "fetched_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "transcript": transcript,
    }
    out_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return out_path


def fetch_and_save_transcript_if_missing(
    video_url: str,
    out_root: Path,
) -> tuple[Path, bool]:
    """Fetch transcript only if not already on disk. Returns (path, was_fetched)."""
    out_path = transcript_path(video_url, out_root)
    if out_path.exists():
        return out_path, False
    transcript = fetch_transcript(video_url)
    return save_transcript(video_url, transcript, out_root), True
