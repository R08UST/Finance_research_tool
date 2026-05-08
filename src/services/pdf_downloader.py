"""PDF downloader for cninfo disclosure files.

Always pulls bytes from the remote (no local-path short-circuit) so that a
same-URL/different-content update produces a new content_hash and a new file
path. The on-disk filename is keyed by ``content_hash[:8]`` so old PDFs are
preserved for audit and same-content downloads are idempotent.
"""

from __future__ import annotations

import hashlib
import logging
import random
import re
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

import httpx

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class Filing:
    date: Optional[str]
    title: Optional[str]
    type: Optional[str]
    url: str
    code: Optional[str] = None


@dataclass(frozen=True)
class DownloadedPdf:
    path: Path
    content_hash: str
    bytes_size: int


class PdfDownloadError(Exception):
    pass


def _slug(s: Optional[str], maxlen: int = 40) -> str:
    s = (s or "").strip()
    s = re.sub(r"[\\/:*?\"<>|]+", "_", s)        # banned on Windows + posix
    s = re.sub(r"\s+", "_", s)
    return s[:maxlen] or "untitled"


class PdfDownloader:
    def __init__(self, *, timeout: float = 30.0, retries: int = 2) -> None:
        self.timeout = timeout
        self.retries = retries

    def download(self, filing: Filing, dest_dir: Path) -> DownloadedPdf:
        dest_dir.mkdir(parents=True, exist_ok=True)
        last_exc: Optional[Exception] = None
        for attempt in range(self.retries + 1):
            try:
                resp = httpx.get(filing.url, timeout=self.timeout, follow_redirects=True)
                resp.raise_for_status()
                content = resp.content
                content_hash = hashlib.sha256(content).hexdigest()
                fname = f"{filing.date or 'undated'}_{_slug(filing.title)}_{content_hash[:8]}.pdf"
                path = dest_dir / fname
                path.write_bytes(content)
                # Politeness sleep AFTER a successful download
                time.sleep(0.5 + random.random())
                return DownloadedPdf(path=path, content_hash=content_hash, bytes_size=len(content))
            except (httpx.HTTPError, OSError) as exc:
                last_exc = exc
                logger.info("pdf download attempt %d failed: %s", attempt + 1, exc)
                time.sleep(0.5 + random.random())
        raise PdfDownloadError(f"download failed after {self.retries + 1} tries: {last_exc}") from last_exc
