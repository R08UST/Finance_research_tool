from unittest.mock import patch
from datetime import datetime, timedelta

from src.services.disclosure_fetcher import DisclosureFetcher, _is_main_periodic_report


def test_main_report_filter_keeps_annual_report():
    assert _is_main_periodic_report("贵州茅台:2024年年度报告")


def test_main_report_filter_drops_summary():
    assert not _is_main_periodic_report("2024年年度报告摘要")


def test_main_report_filter_drops_english_version():
    assert not _is_main_periodic_report("2024 Annual Report (English)")


def test_main_report_filter_drops_correction():
    assert not _is_main_periodic_report("2024年年度报告更正版")


def test_main_report_filter_keeps_quarter_report():
    assert _is_main_periodic_report("2025年第一季度报告")
    assert _is_main_periodic_report("2025年半年度报告")
    assert _is_main_periodic_report("2025年第三季度报告")


def test_list_filings_only_main_filters_and_truncates_by_years():
    today = datetime.now().date()
    items = [
        {"date": today.strftime("%Y-%m-%d"), "title": "2024年年度报告",
         "type": "年报", "url": "http://x/1.pdf"},
        {"date": today.strftime("%Y-%m-%d"), "title": "2024年年度报告摘要",
         "type": "年报", "url": "http://x/2.pdf"},
        {"date": (today - timedelta(days=4 * 365)).strftime("%Y-%m-%d"),
         "title": "2020年年度报告", "type": "年报", "url": "http://x/3.pdf"},
    ]
    with patch(
        "src.services.disclosure_fetcher._raw_akshare_disclosures",
        return_value={"source": "akshare:test", "items": items},
    ):
        out = DisclosureFetcher().list_filings("600519", years=3, only_main=True)
    titles = [f.title for f in out]
    assert "2024年年度报告" in titles
    assert "2024年年度报告摘要" not in titles
    assert "2020年年度报告" not in titles
