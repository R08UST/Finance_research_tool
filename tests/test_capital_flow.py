# -*- coding: utf-8 -*-
"""Regression tests for main-force capital-flow parsing.

Root cause of the "capital_flow timeout" bug: akshare's stock_individual_fund_flow
hardcodes https://push2his.eastmoney.com, which the WSL watch host drops at the TLS
layer (RemoteDisconnected); its candidates also passed the wrong signature (no
`market` arg). get_capital_flow now fetches the same host over http directly and
parses the fflow daykline itself. This test pins the column layout (col[1] =
主力净流入净额) and the 5d/10d cumulative sums. No network.

Run: .venv/bin/python -m unittest tests.test_capital_flow -v
"""

import unittest

from data_provider.fundamental_adapter import AkshareFundamentalAdapter as FundamentalAdapter


class ParseFflowKlinesTests(unittest.TestCase):
    def test_real_row_column_index(self):
        # Real 002202 row 2026-07-10 (close 22.36 / chg 9.99 in cols[11..12] anchor it).
        # col[1] main net inflow = 大单(cols[4]) + 超大单(cols[5]) = 112765328 + 839279680.
        row = (
            "2026-07-10,952045008.0,-531731872.0,-420313152.0,112765328.0,"
            "839279680.0,16.39,-9.15,-7.23,1.94,14.45,22.36,9.99,0.00,0.00"
        )
        out = FundamentalAdapter._parse_fflow_klines([row])
        self.assertEqual(out["main_net_inflow"], 952045008.0)
        self.assertEqual(out["main_net_inflow"], 112765328.0 + 839279680.0)
        self.assertEqual(out["latest_date"], "2026-07-10")
        self.assertEqual(out["small_net_inflow"], -531731872.0)
        self.assertEqual(out["medium_net_inflow"], -420313152.0)
        self.assertEqual(out["large_net_inflow"], 112765328.0)
        self.assertEqual(out["super_large_net_inflow"], 839279680.0)
        self.assertEqual(out["main_net_inflow_pct"], 16.39)

    def test_eastmoney_secid_maps_sh_etf_and_stocks_correctly(self):
        self.assertEqual(FundamentalAdapter._to_eastmoney_secid("600519"), "1.600519")
        self.assertEqual(FundamentalAdapter._to_eastmoney_secid("510300"), "1.510300")
        self.assertEqual(FundamentalAdapter._to_eastmoney_secid("515080.SH"), "1.515080")
        self.assertEqual(FundamentalAdapter._to_eastmoney_secid("588000"), "1.588000")
        self.assertEqual(FundamentalAdapter._to_eastmoney_secid("159883"), "0.159883")
        self.assertEqual(FundamentalAdapter._to_eastmoney_secid("002050"), "0.002050")
        self.assertEqual(FundamentalAdapter._to_eastmoney_secid("300750"), "0.300750")
        self.assertIsNone(FundamentalAdapter._to_eastmoney_secid("AAPL"))

    def test_5d_10d_cumulative_sums(self):
        # 12 days, col[1] = 1.0 .. 12.0
        rows = [
            f"2026-06-{i:02d},{float(i)},0,0,0,0,0,0,0,0,0,10.0,0,0,0"
            for i in range(1, 13)
        ]
        out = FundamentalAdapter._parse_fflow_klines(rows)
        self.assertEqual(out["main_net_inflow"], 12.0)
        self.assertEqual(out["inflow_5d"], sum(range(8, 13)))   # 8+9+10+11+12 = 50
        self.assertEqual(out["inflow_10d"], sum(range(3, 13)))  # 3..12 = 75

    def test_short_series_sums_what_it_has(self):
        rows = ["2026-07-09,-333.0,0,0,0,0,0", "2026-07-10,952.0,0,0,0,0,0"]
        out = FundamentalAdapter._parse_fflow_klines(rows)
        self.assertEqual(out["main_net_inflow"], 952.0)
        self.assertEqual(out["inflow_5d"], -333.0 + 952.0)

    def test_empty_and_garbage_return_none(self):
        self.assertIsNone(FundamentalAdapter._parse_fflow_klines([]))
        self.assertIsNone(FundamentalAdapter._parse_fflow_klines(["", "no-comma", "a,b,c"]))


if __name__ == "__main__":
    unittest.main(verbosity=2)
