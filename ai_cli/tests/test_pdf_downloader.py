from pathlib import Path
from unittest.mock import patch, MagicMock
import httpx
import pytest

from src.services.pdf_downloader import PdfDownloader, PdfDownloadError, Filing


def _filing(url="http://x.com/a.pdf", title="2024年度报告", date="2025-04-28"):
    return Filing(date=date, title=title, type="年度报告", url=url, code="600519")


def _mock_get(content):
    resp = MagicMock(status_code=200, content=content)
    resp.raise_for_status = MagicMock(return_value=None)
    return resp


def test_download_writes_file_named_by_content_hash(tmp_path):
    f = _filing()
    with patch("httpx.get", return_value=_mock_get(b"PDFBYTES1")), \
         patch("src.services.pdf_downloader.time.sleep", return_value=None):
        d = PdfDownloader().download(f, tmp_path)
    assert d.path.exists()
    assert len(d.content_hash) == 64
    assert d.path.name.endswith(d.content_hash[:8] + ".pdf")
    assert d.bytes_size == 9


def test_download_same_url_different_bytes_produces_different_path_and_hash(tmp_path):
    f = _filing()
    with patch("httpx.get", return_value=_mock_get(b"VERSION1")), \
         patch("src.services.pdf_downloader.time.sleep", return_value=None):
        d1 = PdfDownloader().download(f, tmp_path)
    with patch("httpx.get", return_value=_mock_get(b"VERSION2")), \
         patch("src.services.pdf_downloader.time.sleep", return_value=None):
        d2 = PdfDownloader().download(f, tmp_path)
    assert d1.content_hash != d2.content_hash
    assert d1.path != d2.path
    # Both files exist (no overwrite) — old PDF stays for audit
    assert d1.path.exists()
    assert d2.path.exists()


def test_download_same_bytes_idempotent_path(tmp_path):
    f = _filing()
    with patch("httpx.get", return_value=_mock_get(b"SAME")), \
         patch("src.services.pdf_downloader.time.sleep", return_value=None):
        d1 = PdfDownloader().download(f, tmp_path)
        d2 = PdfDownloader().download(f, tmp_path)
    assert d1.path == d2.path
    assert d1.content_hash == d2.content_hash


def test_download_retries_twice_then_raises(tmp_path):
    f = _filing()
    bad = MagicMock()
    bad.raise_for_status.side_effect = httpx.HTTPError("500 server error")
    with patch("httpx.get", return_value=bad) as mock_get, \
         patch("src.services.pdf_downloader.time.sleep", return_value=None) as mock_sleep:
        with pytest.raises(PdfDownloadError):
            PdfDownloader().download(f, tmp_path)
    # Default retries=2 means 3 total attempts. Confirm we did not short-circuit.
    assert mock_get.call_count == 3
    # One sleep per attempt (politeness rate limit on each iteration).
    assert mock_sleep.call_count == 3
