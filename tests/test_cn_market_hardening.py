# -*- coding: utf-8 -*-
"""Offline unit tests for ETF fallback hardening, A-share margin financing, and ETF dividends.

Run: .venv/bin/python -m unittest tests.test_cn_market_hardening -v
"""

from datetime import datetime
import sys
import types
import unittest
from unittest.mock import patch

import pandas as pd

from data_provider.akshare_fetcher import AkshareFetcher
from data_provider.fundamental_adapter import AkshareFundamentalAdapter
from data_provider.realtime_types import RealtimeSource, UnifiedRealtimeQuote


class _FakeAkshare:
    def __init__(self, **attrs):
        self._attrs = attrs
        self._saved = None
        self._had = False

    def __enter__(self):
        self._had = "akshare" in sys.modules
        self._saved = sys.modules.get("akshare")
        fake = types.ModuleType("akshare")
        for k, v in self._attrs.items():
            setattr(fake, k, v)
        sys.modules["akshare"] = fake
        return fake

    def __exit__(self, *exc):
        if self._had:
            sys.modules["akshare"] = self._saved
        else:
            sys.modules.pop("akshare", None)
        return False


class _AlwaysAvailableBreaker:
    def is_available(self, _key: str) -> bool:
        return True

    def record_success(self, _key: str) -> None:
        pass

    def record_failure(self, _key: str, _err: str = "") -> None:
        pass


class EtfFallbackTests(unittest.TestCase):
    def _make_fetcher(self) -> AkshareFetcher:
        fetcher = AkshareFetcher.__new__(AkshareFetcher)
        fetcher._enforce_rate_limit = lambda: None
        fetcher._set_random_user_agent = lambda: None
        return fetcher

    def test_etf_history_falls_back_to_sina_when_em_fails(self):
        fetcher = self._make_fetcher()
        sina_df = pd.DataFrame({
            "date": ["2026-12-01", "2026-12-16", "2026-12-17"],
            "open": [4.00, 4.045, 4.078],
            "high": [4.02, 4.090, 4.090],
            "low": [3.99, 4.038, 4.062],
            "close": [4.01, 4.071, 4.069],
            "volume": [100000, 964429752, 1642602258],
            "amount": [401000, 3927037986, 6690979082],
        })

        def em_boom(**_kwargs):
            raise ConnectionError("RemoteDisconnected")

        def sina_ok(symbol):
            self.assertEqual(symbol, "sh510300")
            return sina_df

        with _FakeAkshare(fund_etf_hist_em=em_boom, fund_etf_hist_sina=sina_ok):
            df = fetcher._fetch_etf_data("510300", "2026-12-10", "2026-12-18")
            norm = fetcher._normalize_data(df, "510300")
            cleaned = fetcher._clean_data(norm)

        self.assertEqual(len(df), 2)
        self.assertNotIn("date", df.columns)
        self.assertEqual(list(df["日期"]), ["2026-12-16", "2026-12-17"])
        self.assertIn("收盘", df.columns)
        self.assertIn("成交量", df.columns)
        self.assertIn("涨跌幅", df.columns)
        self.assertEqual(list(cleaned.columns).count("date"), 1)
        self.assertEqual(len(cleaned), 2)

    def test_etf_history_falls_back_to_tencent_and_converts_lots_to_units(self):
        fetcher = self._make_fetcher()
        tx_df = pd.DataFrame({
            "date": ["2026-12-16", "2026-12-17"],
            "open": [4.045, 4.078],
            "close": [4.071, 4.069],
            "high": [4.090, 4.090],
            "low": [4.038, 4.062],
            "amount": [9644298.0, 16426023.0],  # lots (手)
        })

        def boom(*_args, **_kwargs):
            raise ConnectionError("blocked")

        def tx_ok(symbol, start_date, end_date, adjust):
            self.assertEqual(symbol, "sh510300")
            self.assertEqual(adjust, "qfq")
            return tx_df

        with _FakeAkshare(
            fund_etf_hist_em=boom,
            fund_etf_hist_sina=boom,
            stock_zh_a_hist_tx=tx_ok,
        ):
            df = fetcher._fetch_etf_data("510300", "2026-12-10", "2026-12-18")
            norm = fetcher._normalize_data(df, "510300")
            cleaned = fetcher._clean_data(norm)

        self.assertEqual(len(df), 2)
        self.assertNotIn("amount", df.columns)
        self.assertEqual(df["成交量"].iloc[0], 964429800.0)
        self.assertAlmostEqual(df["成交额"].iloc[0], 964429800.0 * 4.071, places=1)
        self.assertEqual(list(cleaned.columns).count("amount"), 1)
        self.assertEqual(len(cleaned), 2)

    def test_etf_realtime_respects_sina_tencent_and_falls_back_from_em(self):
        fetcher = self._make_fetcher()
        tx_quote = UnifiedRealtimeQuote(
            code="510300", name="沪深300ETF", source=RealtimeSource.TENCENT, price=4.06
        )
        sina_quote = UnifiedRealtimeQuote(
            code="510300", name="沪深300ETF", source=RealtimeSource.SINA, price=4.06
        )

        with (
            patch("data_provider.akshare_fetcher.get_realtime_circuit_breaker", return_value=_AlwaysAvailableBreaker()),
            patch.object(fetcher, "_get_etf_realtime_quote", return_value=None) as m_em,
            patch.object(fetcher, "_get_stock_realtime_quote_tencent", return_value=tx_quote) as m_tx,
            patch.object(fetcher, "_get_stock_realtime_quote_sina", return_value=sina_quote) as m_sina,
        ):
            # Explicit source="sina" must bypass EM completely.
            q_sina = fetcher.get_realtime_quote("510300", source="sina")
            self.assertEqual(q_sina.source, RealtimeSource.SINA)
            m_em.assert_not_called()
            m_sina.assert_called_once_with("510300")

            # Explicit source="tencent" must bypass EM completely.
            q_tx = fetcher.get_realtime_quote("510300", source="tencent")
            self.assertEqual(q_tx.source, RealtimeSource.TENCENT)
            m_em.assert_not_called()
            m_tx.assert_called_once_with("510300")

            # Default source="em": EM fails -> falls back to Tencent.
            q_fallback = fetcher.get_realtime_quote("510300", source="em")
            self.assertEqual(q_fallback.source, RealtimeSource.TENCENT)
            m_em.assert_called_once_with("510300")


class MarginFinancingParserTests(unittest.TestCase):
    def test_parse_real_rzrq_rows_sorts_and_normalizes(self):
        rows = [
            {
                "DATE": "2026-12-16 00:00:00",
                "SCODE": "600519",
                "SECNAME": "贵州茅台",
                "RZYE": 14650000000,
                "RZJME": -20000000,
                "RQYE": 350000000,
                "RZRQYE": 15000000000,
            },
            {
                "DATE": "2026-12-17 00:00:00",
                "SCODE": "600519",
                "SECNAME": "贵州茅台",
                "RZYE": 14725558742,
                "RZYEZB": 0.77907923,
                "FIN_BALANCE_GR": 0.51553467,
                "RZMRE": 341264200,
                "RZCHE": 265738201,
                "RZJME": 75525999,
                "RZJME3D": 60016025,
                "RZJME5D": 102460082,
                "RZJME10D": 28748818,
                "RQYE": 351143856,
                "RQYL": 232238,
                "RQJMG": -2100,
                "RZRQYE": 15076702598,
            },
        ]
        out = AkshareFundamentalAdapter._parse_margin_financing_rows(rows)
        self.assertIsNotNone(out)
        self.assertEqual(out["as_of"], "2026-12-17")
        self.assertEqual(out["margin_balance"], 14725558742.0)
        self.assertEqual(out["margin_net_buy"], 75525999.0)
        self.assertEqual(out["margin_net_buy_5d"], 102460082.0)
        self.assertAlmostEqual(out["margin_balance_ratio_pct"], 0.77907923, places=6)
        self.assertEqual(out["currency"], "CNY")
        self.assertEqual(len(out["history"]), 2)
        self.assertEqual(out["history"][0]["date"], "2026-12-17")

    def test_get_margin_financing_handles_empty_and_network_failure(self):
        adapter = AkshareFundamentalAdapter()
        with patch.object(adapter, "_query_eastmoney_datacenter", return_value=[]):
            out = adapter.get_margin_financing("301999")
        self.assertIn("info", out)
        self.assertNotIn("error", out)

        with patch.object(adapter, "_query_eastmoney_datacenter", return_value=None):
            err = adapter.get_margin_financing("600519")
        self.assertIn("error", err)


class EtfDividendParserTests(unittest.TestCase):
    def test_parse_etf_dividend_per_unit_and_ttm_excludes_upcoming(self):
        rows = [
            {
                "SECURITY_CODE": "515080",
                "DIVIDEND": "0.0200",
                "UNIT_DIVIDEND": "0.0200元",
                "EXCHANGE_EXDIVIDENDDATE": "2026-12-21 00:00:00",
                "RECORD_DATE_YY": "2026-12-18 00:00:00",
                "EXCHANGE_PAYDATE": "2026-12-24 00:00:00",
                "NOTICE_DATE": "2026-12-16 00:00:00",
            },
            {
                "SECURITY_CODE": "515080",
                "DIVIDEND": "0.0150",
                "UNIT_DIVIDEND": "0.0150元",
                "EXCHANGE_EXDIVIDENDDATE": "2026-09-16 00:00:00",
                "RECORD_DATE_YY": "2026-09-15 00:00:00",
                "EXCHANGE_PAYDATE": "2026-09-21 00:00:00",
                "NOTICE_DATE": "2026-09-11 00:00:00",
            },
            {
                "SECURITY_CODE": "515080",
                "DIVIDEND": None,
                "UNIT_DIVIDEND": "0.0180元",
                "EXCHANGE_EXDIVIDENDDATE": "2026-03-16 00:00:00",
                "RECORD_DATE_YY": "2026-03-13 00:00:00",
                "EXCHANGE_PAYDATE": "2026-03-20 00:00:00",
                "NOTICE_DATE": "2026-03-11 00:00:00",
            },
            {
                "SECURITY_CODE": "515080",
                "DIVIDEND": "0.0120",
                "EXCHANGE_EXDIVIDENDDATE": "2025-09-10 00:00:00",
            },
        ]
        out = AkshareFundamentalAdapter._build_etf_dividend_payload(
            rows, "515080", today=datetime(2026, 12, 18)
        )
        self.assertEqual(out["code"], "515080")
        self.assertEqual(out["upcoming_count"], 1)
        self.assertTrue(out["events"][0]["upcoming"])
        # Must NOT divide by 10 (ETF dividend is already per unit).
        self.assertEqual(out["events"][0]["cash_dividend_per_unit"], 0.02)
        self.assertEqual(out["ttm_event_count"], 2)
        self.assertAlmostEqual(out["ttm_cash_dividend_per_unit"], 0.033, places=6)
        self.assertEqual(out["source"], "eastmoney:RPT_F10_FUND_DIVIDEND")


if __name__ == "__main__":
    unittest.main(verbosity=2)
