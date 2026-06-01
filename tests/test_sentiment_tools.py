# -*- coding: utf-8 -*-
"""Regression tests for src/agent/tools/sentiment_tools.py.

Covers the akshare endpoint/parameter drift that broke the xueqiu and baidu
sentiment slots (xueqiu function renamed to stock_hot_follow_xq with a 关注
column; baidu indicator "今日" -> "股票" plus the day/week/month/year schema).
Uses stdlib unittest and fakes akshare so it never touches the network.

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


class BaiduVoteTests(unittest.TestCase):
    def test_passes_gupiao_indicator_not_jinri(self):
        seen = {}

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

        with _FakeAkshare(stock_zh_vote_baidu=fake_vote):
            out = st._try_baidu_vote("002050")

        # Legacy "今日" raised KeyError on the live API; the fix must send "股票".
        self.assertEqual(seen["indicator"], "股票", seen)
        self.assertEqual(seen["symbol"], "002050")
        self.assertEqual(out["bullish_pct"], 80.0)
        self.assertEqual(out["bearish_pct"], 20.0)
        self.assertEqual(set(out["by_period"]), {"day", "week", "month", "year"})

    def test_parser_handles_percent_strings(self):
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


if __name__ == "__main__":
    unittest.main(verbosity=2)
