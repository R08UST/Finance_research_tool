# -*- coding: utf-8 -*-
"""Offline tests for ``data_provider.twstock_fetcher`` + ``twstock-data`` CLI."""

from __future__ import annotations

import io
import json
import unittest
from contextlib import redirect_stderr, redirect_stdout
from unittest.mock import patch

import pytest

from tests.litellm_stub import ensure_litellm_stub

ensure_litellm_stub()

from ai_cli import cli  # noqa: E402
from data_provider import twstock_fetcher as TW  # noqa: E402


def _run(argv):
    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        rc = cli.run(argv)
    return rc, out.getvalue(), err.getvalue()


def _month_rows():
    rows = []
    for y in (2023, 2024, 2025):
        for m in range(1, 13):
            if y == 2025 and m > 2:
                continue
            rev = 1000 + (y - 2023) * 100 + m
            rows.append({
                "revenue_year": str(y),
                "revenue_month": str(m),
                "revenue": rev * 1e8,
            })
    return rows


def _financials_rows():
    rows = []
    for qdate in ("2024-03-31", "2024-06-30", "2024-09-30", "2024-12-31"):
        rows += [
            {"date": qdate, "type": "Revenue", "value": 100.0},
            {"date": qdate, "type": "GrossProfit", "value": 50.0},
            {"date": qdate, "type": "OperatingIncome", "value": 30.0},
            {"date": qdate, "type": "EquityAttributableToOwnersOfParent", "value": 20.0},
            {"date": qdate, "type": "EPS", "value": 2.0},
        ]
    for qdate, rev in (("2025-03-31", 120.0), ("2025-06-30", 130.0)):
        rows += [
            {"date": qdate, "type": "Revenue", "value": rev},
            {"date": qdate, "type": "GrossProfit", "value": rev * 0.5},
            {"date": qdate, "type": "OperatingIncome", "value": rev * 0.3},
            {"date": qdate, "type": "EquityAttributableToOwnersOfParent", "value": rev * 0.2},
            {"date": qdate, "type": "EPS", "value": 2.5},
        ]
    return rows


@pytest.mark.unit
class TwMonthlyRevenueTestCase(unittest.TestCase):
    def test_revenue_mom_yoy_cumulative_and_twd(self) -> None:
        def fake_get(dataset, data_id=None, start_date=None, end_date=None):
            self.assertEqual(dataset, "TaiwanStockMonthRevenue")
            self.assertEqual(data_id, "2330")
            return _month_rows()

        with patch.object(TW, "_stock_info", return_value={
            "name": "台積電", "type": "twse", "board": "上市", "industries": ["半導體"],
        }), patch.object(TW, "_get", side_effect=fake_get):
            res = TW.get_tw_monthly_revenue("2330", months=13)
        self.assertTrue(res["ok"])
        self.assertEqual(res["currency"], "TWD")
        self.assertEqual(res["name"], "台積電")
        self.assertTrue(res["observed_at"])
        self.assertIn("FinMind", res["source"])
        self.assertEqual(res["months_requested"], 13)
        self.assertEqual(len(res["months"]), 13)
        self.assertEqual(res["months"][0]["period"], "2024-02")
        latest = res["latest"]
        self.assertEqual(latest["period"], "2025-02")
        # rev(2025-02)=1202, prev=1201, yoy base rev(2024-02)=1102
        self.assertAlmostEqual(latest["revenue"], 1202e8, places=0)
        self.assertAlmostEqual(latest["mom_pct"], (1202 / 1201 - 1) * 100, places=2)
        self.assertAlmostEqual(latest["yoy_pct"], (1202 / 1102 - 1) * 100, places=2)
        cum = res["cumulative"]
        self.assertEqual(cum["year"], 2025)
        self.assertEqual(cum["through_month"], 2)
        self.assertEqual(cum["months_count"], 2)
        self.assertAlmostEqual(cum["revenue"], (1201 + 1202) * 1e8, places=0)
        self.assertAlmostEqual(
            cum["yoy_pct"], ((2403 / 2203) - 1) * 100, places=2,
        )
        self.assertAlmostEqual(latest["cumulative_yoy_pct"], cum["yoy_pct"], places=2)
        self.assertEqual(cum["currency"], "TWD")
        self.assertIn("10 日", res["disclosure_rule"])

    def test_revenue_handles_bad_code_and_months(self) -> None:
        self.assertIn("error", TW.get_tw_monthly_revenue("2330AB"))
        self.assertIn("error", TW.get_tw_monthly_revenue("2330", months=0))

    def test_all_network_errors_degrade_gracefully(self) -> None:
        def boom(*args, **kwargs):
            raise RuntimeError("network unreachable")

        with patch.object(TW, "_get", side_effect=boom):
            for fn, args in (
                (TW.get_tw_monthly_revenue, ("2330",)),
                (TW.get_tw_quote, ("2330",)),
                (TW.get_tw_financials, ("2330",)),
                (TW.search_tw_stock, ("台積",)),
            ):
                res = fn(*args)
                self.assertIsInstance(res, dict)
                self.assertIn("error", res)
                self.assertIn("network unreachable", res["error"])

    def test_get_raises_on_http_error_then_public_catches(self) -> None:
        with patch.object(TW, "_http_json", return_value={"status": 500, "msg": "boom"}):
            with self.assertRaises(RuntimeError):
                TW._get("TaiwanStockPrice", data_id="2330")
        with patch.object(TW, "_http_json", side_effect=ValueError("bad json")):
            res = TW.get_tw_quote("2330")
        self.assertIn("error", res)
        self.assertEqual(res["currency"], "TWD")


@pytest.mark.unit
class TwQuoteAndFinancialsTestCase(unittest.TestCase):
    def test_quote_market_cap_and_currency(self) -> None:
        def fake_get(dataset, data_id=None, start_date=None, end_date=None):
            if dataset == "TaiwanStockPrice":
                return [
                    {"date": "2025-02-06", "open": 99, "max": 101, "min": 98,
                     "close": 100, "Trading_Volume": 1000, "Trading_money": 100000},
                    {"date": "2025-02-07", "open": 101, "max": 112, "min": 100,
                     "close": 110, "Trading_Volume": 2000, "Trading_money": 220000},
                ]
            if dataset == "TaiwanStockPER":
                return [{"date": "2025-02-07", "PER": 20.5, "PBR": 5.1, "dividend_yield": 2.2}]
            if dataset == "TaiwanStockShareholding":
                return [{"date": "2025-02-07", "NumberOfSharesIssued": 1e8}]
            raise AssertionError(dataset)

        with patch.object(TW, "_stock_info", return_value={
            "name": "台積電", "type": "twse", "board": "上市", "industries": ["半導體"],
        }), patch.object(TW, "_get", side_effect=fake_get):
            res = TW.get_tw_quote("2330.TW")
        self.assertTrue(res["ok"])
        self.assertEqual(res["code"], "2330")
        self.assertEqual(res["currency"], "TWD")
        self.assertEqual(res["date"], "2025-02-07")
        self.assertAlmostEqual(res["close"], 110.0)
        self.assertAlmostEqual(res["change"], 10.0)
        self.assertAlmostEqual(res["change_pct"], 10.0)
        self.assertAlmostEqual(res["per"], 20.5)
        self.assertAlmostEqual(res["market_cap"], 110.0 * 1e8)
        self.assertTrue(res["market_cap_check"]["complete"])
        self.assertEqual(res["market_cap_check"]["currency"], "TWD")
        self.assertTrue(res["observed_at"])
        self.assertIn("FinMind", res["source"])

    def test_financials_five_year_summary(self) -> None:
        def fake_get(dataset, data_id=None, start_date=None, end_date=None):
            if dataset == "TaiwanStockFinancialStatements":
                return _financials_rows()
            if dataset == "TaiwanStockBalanceSheet":
                return [{
                    "date": "2024-12-31",
                    "type": "EquityAttributableToOwnersOfParent",
                    "value": 500.0,
                }]
            raise AssertionError(dataset)

        with patch.object(TW, "_stock_info", return_value={
            "name": "台積電", "type": "twse", "board": "上市", "industries": ["半導體"],
        }), patch.object(TW, "_get", side_effect=fake_get):
            res = TW.get_tw_financials("2330")
        self.assertTrue(res["ok"])
        self.assertEqual(res["currency"], "TWD")
        self.assertTrue(res["observed_at"])
        by_year = {y["year"]: y for y in res["years"]}
        y24 = by_year["2024"]
        self.assertEqual(y24["quarters_count"], 4)
        self.assertTrue(y24["annualized"])
        self.assertAlmostEqual(y24["revenue"], 400.0)
        self.assertAlmostEqual(y24["gross_margin_pct"], 50.0)
        self.assertAlmostEqual(y24["operating_margin_pct"], 30.0)
        self.assertAlmostEqual(y24["net_income"], 80.0)
        self.assertAlmostEqual(y24["net_margin_pct"], 20.0)
        self.assertAlmostEqual(y24["eps"], 8.0)
        self.assertAlmostEqual(y24["roe_pct"], 16.0)
        y25 = by_year["2025"]
        self.assertEqual(y25["quarters_count"], 2)
        self.assertFalse(y25["annualized"])
        self.assertIsNone(y25["roe_pct"])
        self.assertAlmostEqual(y25["revenue"], 250.0)


@pytest.mark.unit
class TwSearchTestCase(unittest.TestCase):
    def test_search_by_name_and_code(self) -> None:
        info = [
            {"stock_id": "2330", "stock_name": "台積電", "type": "twse",
             "industry_category": "半導體業"},
            {"stock_id": "2330", "stock_name": "台積電", "type": "twse",
             "industry_category": "電子工業"},
            {"stock_id": "2317", "stock_name": "鴻海", "type": "twse",
             "industry_category": "其他電子業"},
        ]
        with patch.object(TW, "_get", return_value=info):
            res_name = TW.search_tw_stock("台積")
            res_code = TW.search_tw_stock("2317")
        self.assertTrue(res_name["ok"])
        self.assertEqual(res_name["count"], 1)
        self.assertEqual(res_name["results"][0]["code"], "2330")
        self.assertEqual(
            res_name["results"][0]["industries"], ["半導體業", "電子工業"],
        )
        self.assertEqual(res_name["results"][0]["board"], "上市")
        self.assertTrue(res_name["observed_at"])
        self.assertEqual(res_code["results"][0]["name"], "鴻海")


@pytest.mark.unit
class TwStockCliTestCase(unittest.TestCase):
    def _revenue_stub(self, code, months=13, **kwargs):
        return {
            "ok": True, "code": code, "name": "台積電", "currency": "TWD",
            "months_requested": months, "months": [{"period": "2025-02", "revenue": 1}],
            "latest": {"period": "2025-02", "yoy_pct": 12.3},
            "cumulative": {"yoy_pct": 10.1}, "disclosure_rule": "10 日",
            "source": "FinMind:TaiwanStockMonthRevenue",
            "observed_at": "2026-12-18T10:00:00+08:00",
        }

    def test_cli_revenue_output_has_twd_source_and_observed_at(self) -> None:
        with patch.object(TW, "get_tw_monthly_revenue", side_effect=self._revenue_stub):
            rc, stdout, stderr = _run([
                "twstock-data", "--code", "2330", "--action", "revenue",
                "--months", "13",
            ])
        self.assertEqual(rc, 0, stderr)
        self.assertEqual(stdout.count("\n"), 1)
        payload = json.loads(stdout.strip())
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["command"], "twstock-data")
        self.assertEqual(payload["action"], "revenue")
        self.assertEqual(payload["currency"], "TWD")
        self.assertEqual(payload["source"], "FinMind:TaiwanStockMonthRevenue")
        self.assertEqual(payload["observed_at"], "2026-12-18T10:00:00+08:00")
        self.assertEqual(payload["result"]["currency"], "TWD")
        self.assertEqual(payload["result"]["months_requested"], 13)

    def test_cli_quote_financials_all_and_search(self) -> None:
        quote = {
            "ok": True, "code": "2330", "currency": "TWD", "close": 1000,
            "source": "FinMind:TaiwanStockPrice",
            "observed_at": "2026-12-18T10:00:00+08:00",
        }
        fin = {
            "ok": True, "code": "2330", "currency": "TWD", "years": [],
            "source": "FinMind:TaiwanStockFinancialStatements",
            "observed_at": "2026-12-18T10:00:00+08:00",
        }
        with patch.object(TW, "get_tw_quote", return_value=quote), \
                patch.object(TW, "get_tw_monthly_revenue", side_effect=self._revenue_stub), \
                patch.object(TW, "get_tw_financials", return_value=fin):
            rc, stdout, _ = _run(["twstock-data", "--code", "2330", "--action", "all"])
            self.assertEqual(rc, 0)
            p_all = json.loads(stdout.strip())
            self.assertEqual(p_all["currency"], "TWD")
            self.assertEqual(p_all["action"], "all")
            self.assertTrue(p_all["observed_at"])
            self.assertEqual(p_all["result"]["quote"]["currency"], "TWD")

        search_res = {
            "ok": True, "query": "台積", "count": 1,
            "results": [{"code": "2330", "name": "台積電"}],
            "source": "FinMind:TaiwanStockInfo",
            "observed_at": "2026-12-18T10:00:00+08:00",
        }
        with patch.object(TW, "search_tw_stock", return_value=search_res):
            rc, stdout, _ = _run(["twstock-data", "--search", "台積"])
        self.assertEqual(rc, 0)
        payload = json.loads(stdout.strip())
        self.assertEqual(payload["action"], "search")
        self.assertEqual(payload["result"]["results"][0]["code"], "2330")

    def test_cli_bad_args_and_failure(self) -> None:
        rc, stdout, stderr = _run(["twstock-data", "--code", "233"])
        self.assertEqual(rc, 2)
        self.assertIn("4-digit", stderr)
        p = json.loads(stdout.strip())
        self.assertFalse(p["ok"])
        self.assertEqual(p["errors"][0]["code"], "BAD_ARGS")

        rc2, stdout2, _ = _run(["twstock-data"])
        self.assertEqual(rc2, 2)
        self.assertEqual(
            json.loads(stdout2.strip())["errors"][0]["code"], "BAD_ARGS",
        )

        err = {"error": "network unreachable", "code": "2330", "currency": "TWD"}
        with patch.object(TW, "get_tw_monthly_revenue", return_value=err):
            rc3, stdout3, _ = _run(["twstock-data", "--code", "2330"])
        self.assertEqual(rc3, 1)
        p3 = json.loads(stdout3.strip())
        self.assertFalse(p3["ok"])
        self.assertEqual(p3["currency"], "TWD")
        self.assertEqual(p3["errors"][0]["code"], "TWSTOCK_FAILED")


if __name__ == "__main__":
    unittest.main()
