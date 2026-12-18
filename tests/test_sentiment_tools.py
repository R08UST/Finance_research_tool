# -*- coding: utf-8 -*-
"""Regression tests for src/agent/tools/sentiment_tools.py.

Covers the akshare endpoint/parameter drift that broke the sentiment slots:

- xueqiu function renamed to stock_hot_follow_xq with a 关注 column;
- 东财人气榜 (em_hot_rank): akshare's stock_hot_rank_em dies on a flaky second
  push2.eastmoney.com call; we now read the rank straight from the
  getAllCurrentList POST and resolve names locally;
- 百度投票 (baidu_vote): finance.pae.baidu.com blocks the stdlib requests TLS
  fingerprint with a 403/empty body (JSONDecodeError); we now fetch via
  curl_cffi impersonation and parse the raw voteRes schema, with akshare as a
  fallback.

Uses stdlib unittest and fakes the network seams so it never touches the wire.

Run: .venv/bin/python -m unittest tests.test_sentiment_tools -v
"""

import sys
import types
import unittest

import pandas as pd

from src.agent.tools import sentiment_tools as st


class _FakeAkshare:
    """Context manager that installs a fake `akshare` module in sys.modules."""

    def __init__(self, **attrs):
        self._attrs = attrs
        self._saved = None
        self._had = False

    def __enter__(self):
        self._had = "akshare" in sys.modules
        self._saved = sys.modules.get("akshare")
        fake = types.ModuleType("akshare")
        for name, value in self._attrs.items():
            setattr(fake, name, value)
        sys.modules["akshare"] = fake
        return fake

    def __exit__(self, *exc):
        if self._had:
            sys.modules["akshare"] = self._saved
        else:
            sys.modules.pop("akshare", None)
        return False


class _Patch:
    """Temporarily replace an attribute on the sentiment_tools module."""

    def __init__(self, name, value):
        self._name = name
        self._value = value
        self._sentinel = object()
        self._saved = self._sentinel

    def __enter__(self):
        self._saved = getattr(st, self._name, self._sentinel)
        setattr(st, self._name, self._value)
        return self

    def __exit__(self, *exc):
        if self._saved is self._sentinel:
            delattr(st, self._name)
        else:
            setattr(st, self._name, self._saved)
        return False


class XueqiuTests(unittest.TestCase):
    def test_uses_renamed_endpoint_and_guanzhu_column(self):
        df = pd.DataFrame(
            {
                "股票代码": ["SH600519", "SZ002050", "SH601318"],
                "股票简称": ["贵州茅台", "三花智控", "中国平安"],
                "关注": [3640753.0, 12345.0, 3085955.0],
                "最新价": [1309.60, 46.83, 53.85],
            }
        )

        def fake_fn(symbol="最热门"):
            return df

        # Only the CURRENT name exists; legacy names must not be required.
        with _FakeAkshare(stock_hot_follow_xq=fake_fn):
            out = st._try_xueqiu_followers("002050")
        self.assertEqual(out.get("followers"), 12345, out)
        self.assertIn("snapshot_at", out)

    def test_missing_endpoint_reports_error(self):
        with _FakeAkshare():  # no xueqiu attribute at all
            out = st._try_xueqiu_followers("002050")
        self.assertIn("error", out)
        self.assertIn("xueqiu", out["error"])


class EmHotRankTests(unittest.TestCase):
    """The rank comes from getAllCurrentList; push2 enrichment is bypassed."""

    _LIST = [
        {"sc": "SZ000539", "rk": 1},
        {"sc": "SH600519", "rk": 72},
        {"sc": "SZ002050", "rk": 60},
    ]

    def test_reads_rank_from_current_list_and_maps_known_name(self):
        with _Patch("_fetch_em_hot_rank_list", lambda: list(self._LIST)):
            out = st._try_em_hot_rank("600519")
        self.assertEqual(out.get("rank"), 72, out)
        self.assertEqual(out.get("title"), "贵州茅台", out)

    def test_unknown_name_degrades_to_none_not_a_network_call(self):
        with _Patch("_fetch_em_hot_rank_list", lambda: list(self._LIST)):
            out = st._try_em_hot_rank("002050")
        self.assertEqual(out.get("rank"), 60, out)
        self.assertIsNone(out.get("title"), out)

    def test_not_in_top_list_is_info_not_error(self):
        with _Patch("_fetch_em_hot_rank_list", lambda: list(self._LIST)):
            out = st._try_em_hot_rank("301999")
        self.assertIn("info", out)
        self.assertNotIn("error", out)

    def test_fetch_failure_surfaces_as_error(self):
        def boom():
            raise ConnectionError("Remote end closed connection without response")

        with _Patch("_fetch_em_hot_rank_list", boom):
            out = st._try_em_hot_rank("600519")
        self.assertIn("error", out)
        self.assertIn("ConnectionError", out["error"])


class BaiduVoteTests(unittest.TestCase):
    # Real gushitong voteRes schema (curl_cffi path).
    _VOTE_RES = [
        {"type": "day", "voteUp": "0", "voteDown": "0", "voteUpRate": "50%", "voteDownRate": "50%"},
        {"type": "week", "voteUp": "123", "voteDown": "232", "voteUpRate": "35%", "voteDownRate": "65%"},
        {"type": "month", "voteUp": "0", "voteDown": "0", "voteUpRate": "50%", "voteDownRate": "50%"},
        {"type": "year", "voteUp": "0", "voteDown": "0", "voteUpRate": "50%", "voteDownRate": "50%"},
    ]

    def test_direct_fetch_parses_raw_voteres(self):
        with _Patch("_fetch_baidu_vote_raw", lambda symbol, finance_type="stock": list(self._VOTE_RES)):
            out = st._try_baidu_vote("600519")
        self.assertEqual(out["bullish_pct"], 35.0, out)
        self.assertEqual(out["bearish_pct"], 65.0, out)
        self.assertEqual(out["bullish"], 123)
        self.assertEqual(set(out["by_period"]), {"day", "week", "month", "year"})

    def test_parse_raw_handles_percent_strings_and_week_headline(self):
        out = st._parse_baidu_vote_raw(self._VOTE_RES)
        # Headline is the weekly split, not the (empty) daily one.
        self.assertEqual(out["bullish"], 123)
        self.assertEqual(out["bearish_pct"], 65.0)

    def test_falls_back_to_akshare_when_direct_fetch_blocked(self):
        seen = {}

        def boom(symbol, finance_type="stock"):
            raise ValueError("JSONDecodeError: Expecting value: line 1 column 1 (char 0)")

        def fake_vote(symbol="000001", indicator="指数"):
            seen["symbol"] = symbol
            seen["indicator"] = indicator
            return pd.DataFrame(
                {
                    "周期": ["day", "week", "month", "year"],
                    "看涨": [100, 200, 300, 400],
                    "看跌": [50, 50, 100, 100],
                    "看涨比例": [66.7, 80.0, 75.0, 80.0],
                    "看跌比例": [33.3, 20.0, 25.0, 20.0],
                }
            )

        with _Patch("_fetch_baidu_vote_raw", boom), _FakeAkshare(stock_zh_vote_baidu=fake_vote):
            out = st._try_baidu_vote("002050")

        # Fallback must send the valid "股票" indicator (legacy "今日" KeyError'd).
        self.assertEqual(seen["indicator"], "股票", seen)
        self.assertEqual(seen["symbol"], "002050")
        self.assertEqual(out["bullish_pct"], 80.0)
        self.assertEqual(set(out["by_period"]), {"day", "week", "month", "year"})

    def test_akshare_parser_handles_percent_strings(self):
        df = pd.DataFrame(
            {
                "周期": ["week"],
                "看涨": ["200"],
                "看跌": ["50"],
                "看涨比例": ["80.0%"],
                "看跌比例": ["20.0%"],
            }
        )
        out = st._parse_baidu_vote(df)
        self.assertEqual(out["bullish_pct"], 80.0)
        self.assertEqual(out["bearish"], 50)


class MarginFinancingTests(unittest.TestCase):
    def test_try_margin_financing_normalizes_symbol_and_returns_payload(self):
        seen = {}

        def fake_fetch(symbol):
            seen["symbol"] = symbol
            return {
                "as_of": "2026-12-17",
                "code": symbol,
                "margin_balance": 14725558742.0,
                "margin_net_buy": 75525999.0,
                "source": "eastmoney:RPTA_WEB_RZRQ_GGMX",
            }

        with _Patch("_fetch_margin_financing_payload", fake_fetch):
            out = st._try_margin_financing("600519.SH")
        self.assertEqual(seen["symbol"], "600519")
        self.assertEqual(out["margin_balance"], 14725558742.0)

    def test_handle_get_sentiment_includes_margin_financing_signal(self):
        with (
            _Patch("_try_em_hot_rank", lambda s: {"rank": 5}),
            _Patch("_try_xueqiu_followers", lambda s: {"followers": 1000}),
            _Patch("_try_baidu_vote", lambda s: {"bullish_pct": 60.0}),
            _Patch("_try_margin_financing", lambda s: {"as_of": "2026-12-17", "margin_net_buy": 123.0}),
        ):
            out = st._handle_get_sentiment("SH600519")
        self.assertIn("margin_financing", out["signals"])
        self.assertEqual(out["signals"]["margin_financing"]["margin_net_buy"], 123.0)


if __name__ == "__main__":
    unittest.main(verbosity=2)
