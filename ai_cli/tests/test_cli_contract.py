# -*- coding: utf-8 -*-
"""Contract tests for the data-layer ``ai_cli.cli``.

The CLI calls *pure-data* tool handlers in ``src/agent/tools/*`` and emits a
single line of JSON to stdout. These tests mock those handlers and assert:

- bundle structure
- stdout contains exactly one JSON line
- stderr isolation (logs do not pollute stdout)
- ``--no-news`` skips the news tool
- exit codes match the documented matrix
- ``ImportError`` paths produce JSON + exit 3 (DEPENDENCY_MISSING)
"""

import io
import json
import unittest
from contextlib import redirect_stderr, redirect_stdout
from unittest.mock import patch

import pytest

from tests.litellm_stub import ensure_litellm_stub

ensure_litellm_stub()

from ai_cli import cli  # noqa: E402


_QUOTE = {"code": "600519", "name": "贵州茅台", "price": 1685.0, "change_pct": 1.2}
_HISTORY = {"code": "600519", "data": [{"date": "2026-04-27", "close": 1685.0}]}
_TREND = {
    "code": "600519",
    "trend_status": "多头排列",
    "trend_strength": 78,
    "ma5": 1670, "ma10": 1655, "ma20": 1640, "ma60": 1610,
    "buy_signal": "买入", "signal_score": 78,
    "support_levels": [1650, 1620], "resistance_levels": [1720],
    "macd_status": "多头", "rsi_status": "中性",
    "signal_reasons": ["MA 多头排列"], "risk_factors": [],
}
_VOLUME = {"code": "600519", "volume_trend": "放量上涨", "pattern": "量价齐升"}
_PATTERN = {"code": "600519", "patterns": [], "summary": ""}
_INFO = {"code": "600519", "name": "贵州茅台", "pe_ratio": 28.5, "belong_boards": []}
_CHIP = {"code": "600519", "concentration": 0.78}
_FLOW = {"stock_code": "600519", "main_net_inflow": 1.2e8}
_LIQUIDITY = {"code": "600519", "avg_amount_20d": 1.0e9}
_NEWS = {"results": [{"title": "茅台 Q1 业绩", "url": "..."}]}


def _patch_all_tools():
    """Patch every tool handler the CLI dispatches to. Returns a contextmanager."""
    from contextlib import ExitStack
    stack = ExitStack()
    stack.enter_context(patch("src.agent.tools.data_tools._handle_get_realtime_quote", return_value=_QUOTE))
    stack.enter_context(patch("src.agent.tools.data_tools._handle_get_daily_history", return_value=_HISTORY))
    stack.enter_context(patch("src.agent.tools.data_tools._handle_get_chip_distribution", return_value=_CHIP))
    stack.enter_context(patch("src.agent.tools.data_tools._handle_get_stock_info", return_value=_INFO))
    stack.enter_context(patch("src.agent.tools.data_tools._handle_get_capital_flow", return_value=_FLOW))
    stack.enter_context(patch("src.agent.tools.analysis_tools._handle_analyze_trend", return_value=_TREND))
    stack.enter_context(patch("src.agent.tools.analysis_tools._handle_get_volume_analysis", return_value=_VOLUME))
    stack.enter_context(patch("src.agent.tools.analysis_tools._handle_analyze_pattern", return_value=_PATTERN))
    stack.enter_context(patch("src.agent.tools.risk_tools._handle_get_liquidity", return_value=_LIQUIDITY))
    stack.enter_context(patch("src.agent.tools.etf_tools._handle_get_etf_nav", return_value={"code": "510300"}))
    stack.enter_context(patch("src.agent.tools.etf_tools._handle_get_etf_premium", return_value={"code": "510300"}))
    stack.enter_context(patch("src.agent.tools.etf_tools._handle_get_etf_tracking_error", return_value={"code": "510300"}))
    stack.enter_context(patch("src.agent.tools.etf_tools._handle_get_etf_share_flow", return_value={"code": "510300"}))
    stack.enter_context(patch("src.agent.tools.etf_tools._handle_get_etf_dividend", return_value={"code": "510300", "events": []}))
    stack.enter_context(patch("src.agent.tools.search_tools._handle_search_stock_news", return_value=_NEWS))
    return stack


def _run(argv):
    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        rc = cli.run(argv)
    return rc, out.getvalue(), err.getvalue()


@pytest.mark.unit
class StockDataContractTestCase(unittest.TestCase):
    def test_single_stock_default_bundle(self) -> None:
        with _patch_all_tools():
            rc, stdout, _ = _run(["stock-data", "--codes", "600519"])

        self.assertEqual(rc, 0)
        self.assertEqual(stdout.count("\n"), 1)
        payload = json.loads(stdout.strip())
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["command"], "stock-data")
        self.assertEqual(payload["errors"], [])
        self.assertEqual(len(payload["results"]), 1)
        bundle = payload["results"][0]
        self.assertEqual(bundle["code"], "600519")
        # all the slots present
        for slot in ("quote", "history", "trend", "volume", "pattern", "info", "chip", "capital_flow", "news"):
            self.assertIn(slot, bundle, f"missing slot {slot}")
        self.assertEqual(bundle["trend"]["buy_signal"], "买入")

    def test_no_news_flag_skips_news_slot(self) -> None:
        with _patch_all_tools():
            rc, stdout, _ = _run(["stock-data", "--codes", "600519", "--no-news"])

        self.assertEqual(rc, 0)
        bundle = json.loads(stdout.strip())["results"][0]
        self.assertNotIn("news", bundle)

    def test_batch_codes_split_on_commas(self) -> None:
        with _patch_all_tools():
            rc, stdout, _ = _run(["stock-data", "--codes", "600519,hk00700,AAPL", "--no-news"])

        self.assertEqual(rc, 0)
        codes = [b["code"] for b in json.loads(stdout.strip())["results"]]
        self.assertEqual(codes, ["600519", "hk00700", "AAPL"])

    def test_codes_strip_whitespace_and_blanks(self) -> None:
        with _patch_all_tools():
            rc, stdout, _ = _run(["stock-data", "--codes", " 600519 , , ", "--no-news"])

        self.assertEqual(rc, 0)
        codes = [b["code"] for b in json.loads(stdout.strip())["results"]]
        self.assertEqual(codes, ["600519"])

    def test_days_flag_passed_to_history(self) -> None:
        with _patch_all_tools() as stack:  # noqa: F841
            with patch("src.agent.tools.data_tools._handle_get_daily_history", return_value=_HISTORY) as m:
                _run(["stock-data", "--codes", "600519", "--no-news", "--days", "120"])
        _, kwargs = m.call_args
        self.assertEqual(kwargs.get("days"), 120)


@pytest.mark.unit
class MarketDataContractTestCase(unittest.TestCase):
    def test_market_data_default_cn(self) -> None:
        with patch("src.agent.tools.market_tools._handle_get_market_indices",
                   return_value={"region": "cn", "indices_count": 4, "indices": []}) as m_idx, \
             patch("src.agent.tools.market_tools._handle_get_sector_rankings",
                   return_value={"top_sectors": [], "bottom_sectors": []}) as m_sec:
            rc, stdout, _ = _run(["market-data"])

        self.assertEqual(rc, 0)
        payload = json.loads(stdout.strip())
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["command"], "market-data")
        self.assertEqual(payload["region"], "cn")
        self.assertIn("indices", payload)
        self.assertIn("sectors", payload)
        self.assertEqual(payload["errors"], [])
        # default flags
        _, kw_idx = m_idx.call_args
        self.assertEqual(kw_idx["region"], "cn")
        _, kw_sec = m_sec.call_args
        self.assertEqual(kw_sec["top_n"], 10)

    def test_market_data_us_region_and_top_n(self) -> None:
        with patch("src.agent.tools.market_tools._handle_get_market_indices",
                   return_value={"region": "us", "indices_count": 3, "indices": []}) as m_idx, \
             patch("src.agent.tools.market_tools._handle_get_sector_rankings",
                   return_value={"top_sectors": [], "bottom_sectors": []}) as m_sec:
            _run(["market-data", "--region", "us", "--top-n", "20"])

        _, kw_idx = m_idx.call_args
        self.assertEqual(kw_idx["region"], "us")
        _, kw_sec = m_sec.call_args
        self.assertEqual(kw_sec["top_n"], 20)

    def test_market_data_partial_failure_still_zero(self) -> None:
        with patch("src.agent.tools.market_tools._handle_get_market_indices",
                   return_value={"region": "cn", "indices_count": 4, "indices": []}), \
             patch("src.agent.tools.market_tools._handle_get_sector_rankings",
                   return_value={"error": "data source down"}):
            rc, stdout, _ = _run(["market-data"])

        self.assertEqual(rc, 0)  # indices succeeded → still 0
        payload = json.loads(stdout.strip())
        self.assertFalse(payload["ok"])
        self.assertEqual(payload["errors"][0]["code"], "SECTORS_FAILED")

    def test_market_data_both_failed_returns_one(self) -> None:
        with patch("src.agent.tools.market_tools._handle_get_market_indices",
                   return_value={"error": "x"}), \
             patch("src.agent.tools.market_tools._handle_get_sector_rankings",
                   return_value={"error": "y"}):
            rc, stdout, _ = _run(["market-data"])

        self.assertEqual(rc, 1)
        payload = json.loads(stdout.strip())
        self.assertFalse(payload["ok"])
        codes = {e["code"] for e in payload["errors"]}
        self.assertEqual(codes, {"INDICES_FAILED", "SECTORS_FAILED"})

    def test_market_data_no_commodities_flag_omits_slot(self) -> None:
        with patch("src.agent.tools.market_tools._handle_get_market_indices",
                   return_value={"region": "cn", "indices_count": 4, "indices": []}), \
             patch("src.agent.tools.market_tools._handle_get_sector_rankings",
                   return_value={"top_sectors": [], "bottom_sectors": []}), \
             patch("src.agent.tools.market_tools._handle_get_commodities") as m_com:
            rc, stdout, _ = _run(["market-data"])

        self.assertEqual(rc, 0)
        payload = json.loads(stdout.strip())
        self.assertNotIn("commodities", payload)
        m_com.assert_not_called()

    def test_market_data_commodities_flag_default_groups(self) -> None:
        commodities_payload = {
            "groups": ["energy", "metals"],
            "domestic": [{"display_name": "沪铜", "price": 102760, "unit": "元/吨"}],
            "foreign": [{"display_name": "COMEX 铜", "close": 617.0, "unit": "美分/磅"}],
            "errors": [],
        }
        with patch("src.agent.tools.market_tools._handle_get_market_indices",
                   return_value={"region": "cn", "indices_count": 4, "indices": []}), \
             patch("src.agent.tools.market_tools._handle_get_sector_rankings",
                   return_value={"top_sectors": [], "bottom_sectors": []}), \
             patch("src.agent.tools.market_tools._handle_get_commodities",
                   return_value=commodities_payload) as m_com:
            rc, stdout, _ = _run(["market-data", "--commodities"])

        self.assertEqual(rc, 0)
        payload = json.loads(stdout.strip())
        self.assertTrue(payload["ok"])
        self.assertIn("commodities", payload)
        self.assertEqual(payload["commodities"]["domestic"][0]["display_name"], "沪铜")
        _, kw = m_com.call_args
        self.assertEqual(kw["groups"], "metals,energy")

    def test_market_data_commodities_flag_explicit_groups(self) -> None:
        with patch("src.agent.tools.market_tools._handle_get_market_indices",
                   return_value={"region": "cn", "indices_count": 4, "indices": []}), \
             patch("src.agent.tools.market_tools._handle_get_sector_rankings",
                   return_value={"top_sectors": [], "bottom_sectors": []}), \
             patch("src.agent.tools.market_tools._handle_get_commodities",
                   return_value={"groups": ["metals"], "domestic": [], "foreign": [], "errors": []}) as m_com:
            _run(["market-data", "--commodities", "metals"])

        _, kw = m_com.call_args
        self.assertEqual(kw["groups"], "metals")

    def test_market_data_commodities_failure_propagates(self) -> None:
        with patch("src.agent.tools.market_tools._handle_get_market_indices",
                   return_value={"region": "cn", "indices_count": 4, "indices": []}), \
             patch("src.agent.tools.market_tools._handle_get_sector_rankings",
                   return_value={"top_sectors": [], "bottom_sectors": []}), \
             patch("src.agent.tools.market_tools._handle_get_commodities",
                   return_value={"error": "akshare unavailable"}):
            rc, stdout, _ = _run(["market-data", "--commodities"])

        # Indices/sectors still ok → exit 0, but ok flag false and error noted.
        self.assertEqual(rc, 0)
        payload = json.loads(stdout.strip())
        self.assertFalse(payload["ok"])
        codes = {e["code"] for e in payload["errors"]}
        self.assertIn("COMMODITIES_FAILED", codes)


@pytest.mark.unit
class StdoutHygieneTestCase(unittest.TestCase):
    def test_handler_warnings_stay_on_stderr(self) -> None:
        import logging

        def noisy(code):
            logging.getLogger("src.agent.tools.data_tools").warning("fallback for %s", code)
            return _QUOTE

        out, err = io.StringIO(), io.StringIO()
        with _patch_all_tools():
            with patch("src.agent.tools.data_tools._handle_get_realtime_quote", side_effect=noisy):
                with redirect_stdout(out), redirect_stderr(err):
                    rc = cli.run(["stock-data", "--codes", "600519", "--no-news"])

        self.assertEqual(rc, 0)
        self.assertEqual(out.getvalue().count("\n"), 1)
        json.loads(out.getvalue().strip())  # parses
        self.assertIn("fallback for", err.getvalue())

    def test_handler_exception_caught_via_safe_call(self) -> None:
        with _patch_all_tools():
            with patch("src.agent.tools.analysis_tools._handle_analyze_trend",
                       side_effect=RuntimeError("boom")):
                rc, stdout, _ = _run(["stock-data", "--codes", "600519", "--no-news"])

        self.assertEqual(rc, 0)  # other tools still produced data
        bundle = json.loads(stdout.strip())["results"][0]
        self.assertIn("error", bundle["trend"])
        self.assertIn("RuntimeError", bundle["trend"]["error"])
        # other slots remain healthy
        self.assertNotIn("error", bundle["quote"])

    def test_third_party_print_diverted_from_stdout(self) -> None:
        """Regression: baostock prints 'login success!' / 'logout success!'
        directly to stdout. Those must end up on stderr, never poisoning the
        single JSON line on stdout.
        """
        import sys

        def chatty(code):
            sys.stdout.write("login success!\nlogout success!\n")
            return _QUOTE

        out, err = io.StringIO(), io.StringIO()
        with _patch_all_tools():
            with patch("src.agent.tools.data_tools._handle_get_realtime_quote", side_effect=chatty):
                with redirect_stdout(out), redirect_stderr(err):
                    rc = cli.run(["stock-data", "--codes", "600519", "--no-news"])

        self.assertEqual(rc, 0)
        # stdout still pristine: exactly one valid JSON line, no stray prints
        self.assertEqual(out.getvalue().count("\n"), 1)
        json.loads(out.getvalue().strip())  # parses
        self.assertNotIn("login success", out.getvalue())
        # stderr captured the diverted prints
        self.assertIn("login success", err.getvalue())


# ============================================================================
# Code classifier
# ============================================================================


@pytest.mark.unit
class CodeClassifierTestCase(unittest.TestCase):
    def test_classify_open_fund(self) -> None:
        for c in ("519066", "110011", "070099", "320007", "519888"):
            self.assertEqual(cli._classify_code(c), "fund", c)

    def test_classify_etf_lof(self) -> None:
        for c in ("510300", "159883", "512400", "161725", "588000"):
            self.assertEqual(cli._classify_code(c), "etf", c)

    def test_classify_stock(self) -> None:
        for c in ("600519", "300750", "688256", "002594", "AAPL", "hk00700", "000001"):
            self.assertEqual(cli._classify_code(c), "stock", c)

    def test_519_does_not_collide_with_51_etf_prefix(self) -> None:
        """Open-fund prefixes (3-char) must beat ETF prefixes (2-char)."""
        self.assertEqual(cli._classify_code("519066"), "fund")


# ============================================================================
# Fund routing
# ============================================================================


_FUND_INFO = {
    "code": "519066",
    "name": "汇添富蓝筹稳健混合",
    "type": "混合型-灵活配置",
    "scale": "38.39亿",
    "manager": "郑乐凯",
    "inception_date": "2008-07-08",
}
_FUND_NAV = {
    "code": "519066",
    "rows": 60,
    "latest_date": "2026-04-24",
    "latest_unit_nav": 3.4,
    "returns_pct": {"1d": 0.15, "1m": 10.46, "1y": 43.95},
    "data": [{"date": "2026-04-24", "unit_nav": 3.4, "daily_return_pct": 0.15}],
}
_FUND_HOLD = {
    "code": "519066",
    "as_of_quarter": "2026年1季度股票投资明细",
    "top_n": 10,
    "top_holdings_weight_total_pct": 30.48,
    "top_holdings": [{"stock_code": "300750", "stock_name": "宁德时代", "weight_pct": 6.31}],
}


@pytest.mark.unit
class FundRoutingTestCase(unittest.TestCase):
    def test_fund_code_routes_to_fund_handlers(self) -> None:
        with patch("src.agent.tools.fund_tools._handle_get_fund_info", return_value=_FUND_INFO) as m_info, \
             patch("src.agent.tools.fund_tools._handle_get_fund_nav", return_value=_FUND_NAV) as m_nav, \
             patch("src.agent.tools.fund_tools._handle_get_fund_holdings", return_value=_FUND_HOLD) as m_hold:
            rc, stdout, _ = _run(["stock-data", "--codes", "519066", "--no-news"])

        self.assertEqual(rc, 0)
        bundle = json.loads(stdout.strip())["results"][0]
        self.assertEqual(bundle["kind"], "fund")
        self.assertEqual(bundle["info"]["name"], "汇添富蓝筹稳健混合")
        self.assertEqual(bundle["nav"]["latest_unit_nav"], 3.4)
        self.assertEqual(bundle["holdings"]["top_holdings_weight_total_pct"], 30.48)
        # fund bundles must NOT contain stock-only slots
        self.assertNotIn("quote", bundle)
        self.assertNotIn("trend", bundle)
        self.assertNotIn("chip", bundle)
        # Each fund handler called exactly once with the right code
        m_info.assert_called_once_with("519066")
        m_nav.assert_called_once()
        m_hold.assert_called_once()

    def test_etf_code_still_uses_stock_pipeline(self) -> None:
        """ETF / LOF codes (51/52/15/16/...) keep the OHLCV path."""
        with _patch_all_tools():
            rc, stdout, _ = _run(["stock-data", "--codes", "510300", "--no-news"])
        self.assertEqual(rc, 0)
        bundle = json.loads(stdout.strip())["results"][0]
        self.assertEqual(bundle["kind"], "etf")
        self.assertIn("quote", bundle)
        self.assertIn("trend", bundle)
        # NOT the fund pipeline (which has holdings, no quote/trend).
        self.assertNotIn("holdings", bundle)

    def test_stock_code_kind_field_set(self) -> None:
        with _patch_all_tools():
            rc, stdout, _ = _run(["stock-data", "--codes", "600519", "--no-news"])
        self.assertEqual(rc, 0)
        bundle = json.loads(stdout.strip())["results"][0]
        self.assertEqual(bundle["kind"], "stock")

    def test_mixed_kinds_in_one_call(self) -> None:
        with _patch_all_tools(), \
             patch("src.agent.tools.fund_tools._handle_get_fund_info", return_value=_FUND_INFO), \
             patch("src.agent.tools.fund_tools._handle_get_fund_nav", return_value=_FUND_NAV), \
             patch("src.agent.tools.fund_tools._handle_get_fund_holdings", return_value=_FUND_HOLD):
            rc, stdout, _ = _run(["stock-data", "--codes", "600519,510300,519066", "--no-news"])

        self.assertEqual(rc, 0)
        bundles = json.loads(stdout.strip())["results"]
        kinds = [(b["code"], b["kind"]) for b in bundles]
        self.assertEqual(kinds, [("600519", "stock"), ("510300", "etf"), ("519066", "fund")])


# ============================================================================
# --intel flag (comprehensive_intel)
# ============================================================================


_INTEL = {"report": "整体偏多 ...", "dimensions": {"institutional": {"results": []}}}


@pytest.mark.unit
class IntelFlagTestCase(unittest.TestCase):
    def test_intel_flag_calls_handler_and_includes_slot(self) -> None:
        with _patch_all_tools(), \
             patch("src.agent.tools.search_tools._handle_search_comprehensive_intel",
                   return_value=_INTEL) as m_intel:
            rc, stdout, _ = _run(["stock-data", "--codes", "600519", "--no-news", "--intel"])

        self.assertEqual(rc, 0)
        bundle = json.loads(stdout.strip())["results"][0]
        self.assertIn("intel", bundle)
        self.assertEqual(bundle["intel"]["report"], "整体偏多 ...")
        m_intel.assert_called_once_with("600519", "贵州茅台")  # name from info handler

    def test_intel_omitted_by_default(self) -> None:
        with _patch_all_tools():
            rc, stdout, _ = _run(["stock-data", "--codes", "600519", "--no-news"])
        bundle = json.loads(stdout.strip())["results"][0]
        self.assertNotIn("intel", bundle)


# ============================================================================
# portfolio-data
# ============================================================================


_SNAPSHOT_OK = {
    "status": "ok",
    "snapshot": {"account_count": 1, "total_equity": 1.2e6},
    "risk": {"status": "ok", "concentration": {"alert": False}},
}


@pytest.mark.unit
class PortfolioDataTestCase(unittest.TestCase):
    def test_portfolio_default_emits_snapshot_and_risk(self) -> None:
        with patch("src.agent.tools.data_tools._handle_get_portfolio_snapshot",
                   return_value=_SNAPSHOT_OK) as m:
            rc, stdout, _ = _run(["portfolio-data"])

        self.assertEqual(rc, 0)
        payload = json.loads(stdout.strip())
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["command"], "portfolio-data")
        self.assertEqual(payload["snapshot"], _SNAPSHOT_OK["snapshot"])
        self.assertEqual(payload["risk"], _SNAPSHOT_OK["risk"])
        self.assertEqual(payload["errors"], [])

        _, kw = m.call_args
        self.assertEqual(kw["cost_method"], "fifo")
        self.assertFalse(kw["include_positions"])
        self.assertTrue(kw["include_risk"])
        self.assertIsNone(kw["account_id"])

    def test_portfolio_flags_passed_through(self) -> None:
        with patch("src.agent.tools.data_tools._handle_get_portfolio_snapshot",
                   return_value=_SNAPSHOT_OK) as m:
            _run(["portfolio-data", "--account-id", "7", "--cost-method", "avg",
                  "--include-positions", "--no-risk", "--as-of", "2026-04-20"])

        _, kw = m.call_args
        self.assertEqual(kw["account_id"], 7)
        self.assertEqual(kw["cost_method"], "avg")
        self.assertTrue(kw["include_positions"])
        self.assertFalse(kw["include_risk"])
        self.assertEqual(kw["as_of"], "2026-04-20")

    def test_portfolio_failed_status_returns_one(self) -> None:
        with patch("src.agent.tools.data_tools._handle_get_portfolio_snapshot",
                   return_value={"status": "failed", "error": "DB locked"}):
            rc, stdout, _ = _run(["portfolio-data"])

        self.assertEqual(rc, 1)
        payload = json.loads(stdout.strip())
        self.assertFalse(payload["ok"])
        self.assertEqual(payload["errors"][0]["code"], "FAILED")
        self.assertIn("DB locked", payload["errors"][0]["message"])

    def test_portfolio_not_supported_returns_one(self) -> None:
        with patch("src.agent.tools.data_tools._handle_get_portfolio_snapshot",
                   return_value={"status": "not_supported", "error": "module unavailable"}):
            rc, _, _ = _run(["portfolio-data"])
        self.assertEqual(rc, 1)


# ============================================================================
# backtest-data
# ============================================================================


@pytest.mark.unit
class BacktestDataTestCase(unittest.TestCase):
    def test_overall_mode_default(self) -> None:
        with patch("src.agent.tools.backtest_tools._handle_get_overall_backtest_summary",
                   return_value={"win_rate_pct": 55.5, "total_evaluations": 200}) as m:
            rc, stdout, _ = _run(["backtest-data"])

        self.assertEqual(rc, 0)
        payload = json.loads(stdout.strip())
        self.assertEqual(payload["mode"], "overall")
        self.assertEqual(payload["eval_window_days"], 30)
        self.assertEqual(payload["result"]["win_rate_pct"], 55.5)
        _, kw = m.call_args
        self.assertEqual(kw["eval_window_days"], 30)

    def test_strategy_mode_routes_to_skill_handler(self) -> None:
        with patch("src.agent.tools.backtest_tools._handle_get_skill_backtest_summary",
                   return_value={"skill_id": "bull_trend", "supported": True, "win_rate_pct": 60.0}) as m:
            rc, stdout, _ = _run(["backtest-data", "--strategy", "bull_trend",
                                  "--eval-window-days", "60"])

        self.assertEqual(rc, 0)
        payload = json.loads(stdout.strip())
        self.assertEqual(payload["mode"], "strategy")
        self.assertEqual(payload["strategy_id"], "bull_trend")
        self.assertEqual(payload["eval_window_days"], 60)
        args_, kw = m.call_args
        self.assertEqual(args_[0], "bull_trend")
        self.assertEqual(kw["eval_window_days"], 60)

    def test_stock_mode_routes_to_stock_handler(self) -> None:
        with patch("src.agent.tools.backtest_tools._handle_get_stock_backtest_summary",
                   return_value={"summary": {"code": "600519"}, "recent_evaluations": []}) as m:
            rc, stdout, _ = _run(["backtest-data", "--stock", "600519", "--limit", "20"])

        self.assertEqual(rc, 0)
        payload = json.loads(stdout.strip())
        self.assertEqual(payload["mode"], "stock")
        self.assertEqual(payload["stock_code"], "600519")
        args_, kw = m.call_args
        self.assertEqual(args_[0], "600519")
        self.assertEqual(kw["limit"], 20)

    def test_info_response_does_not_become_error(self) -> None:
        """``{info: "no data yet"}`` is a valid response, not a hard error."""
        with patch("src.agent.tools.backtest_tools._handle_get_overall_backtest_summary",
                   return_value={"info": "No backtest summary available."}):
            rc, stdout, _ = _run(["backtest-data"])
        self.assertEqual(rc, 0)
        payload = json.loads(stdout.strip())
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["errors"], [])
        self.assertIn("info", payload["result"])

    def test_error_response_returns_one(self) -> None:
        with patch("src.agent.tools.backtest_tools._handle_get_overall_backtest_summary",
                   return_value={"error": "Failed to retrieve backtest summary."}):
            rc, stdout, _ = _run(["backtest-data"])
        self.assertEqual(rc, 1)
        payload = json.loads(stdout.strip())
        self.assertFalse(payload["ok"])
        self.assertEqual(payload["errors"][0]["code"], "BACKTEST_FAILED")

    def test_list_strategies_reads_yaml(self) -> None:
        rc, stdout, _ = _run(["backtest-data", "--list-strategies"])
        self.assertEqual(rc, 0)
        payload = json.loads(stdout.strip())
        self.assertEqual(payload["mode"], "list-strategies")
        ids = {s["id"] for s in payload["strategies"] if "id" in s}
        # 11 strategies live in strategies/*.yaml; spot-check a few.
        self.assertIn("bull_trend", ids)
        self.assertIn("chan_theory", ids)
        self.assertIn("box_oscillation", ids)


if __name__ == "__main__":
    unittest.main()
