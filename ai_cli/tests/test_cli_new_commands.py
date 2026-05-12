# -*- coding: utf-8 -*-
"""Contract tests for the 7 v0.3 CLI subcommands.

Same pattern as ``test_cli_contract.py``: mock the underlying handlers,
assert stdout has exactly one JSON line, stderr isolation, expected payload
shape, exit codes.
"""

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


def _run(argv):
    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        rc = cli.run(argv)
    return rc, out.getvalue(), err.getvalue()


# ============================================================================
# estimate-data
# ============================================================================


@pytest.mark.unit
class EstimateDataContractTestCase(unittest.TestCase):
    def test_estimate_data_a_share_happy_path(self) -> None:
        fake_result = {
            "code": "600519",
            "market": "cn",
            "as_of": "2026-05-12T...",
            "consensus": {"eps_current_fy": 75.2, "analyst_count": 32, "source": "akshare:..."},
            "revisions": {"upgrades_30d": 5, "downgrades_30d": 1, "trend": "up"},
            "rating_breakdown": {"strong_buy": 0, "buy": 22, "hold": 5, "sell": 0, "strong_sell": 0},
        }
        with patch("src.agent.tools.estimate_tools._handle_get_estimates", return_value=fake_result):
            rc, stdout, stderr = _run(["estimate-data", "--code", "600519"])

        self.assertEqual(rc, 0)
        self.assertEqual(stdout.count("\n"), 1)
        payload = json.loads(stdout.strip())
        self.assertEqual(payload["command"], "estimate-data")
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["result"]["market"], "cn")

    def test_estimate_data_all_slots_failed_returns_exit_1(self) -> None:
        fake_result = {
            "code": "600519",
            "market": "cn",
            "consensus": {"error": "akshare not installed"},
            "revisions": {"error": "no endpoint"},
            "rating_breakdown": {"error": "no rating data"},
        }
        with patch("src.agent.tools.estimate_tools._handle_get_estimates", return_value=fake_result):
            rc, stdout, _ = _run(["estimate-data", "--code", "BAD"])

        self.assertEqual(rc, 1)
        payload = json.loads(stdout.strip())
        self.assertFalse(payload["ok"])
        self.assertIsNone(payload["result"])
        self.assertEqual(payload["errors"][0]["code"], "ESTIMATE_FAILED")

    def test_estimate_data_missing_code_arg_exits_2(self) -> None:
        # argparse raises SystemExit(2) for missing required args
        with self.assertRaises(SystemExit) as cm:
            _run(["estimate-data"])
        self.assertEqual(cm.exception.code, 2)


# ============================================================================
# earnings-data
# ============================================================================


@pytest.mark.unit
class EarningsDataContractTestCase(unittest.TestCase):
    def test_earnings_data_preview_mode(self) -> None:
        fake = {
            "code": "600519", "market": "cn",
            "mode": "preview", "next_earnings_date": "2026-04-29",
            "last_earnings_date": "2026-01-30",
            "days_until": 5, "days_since": 102,
            "preview": {"company_guidance_summary": "Q1 yoy +12%"},
            "recap": None,
            "rubric": "preview 重点...",
        }
        with patch("src.agent.tools.earnings_tools._handle_get_earnings", return_value=fake):
            rc, stdout, _ = _run(["earnings-data", "--code", "600519"])

        self.assertEqual(rc, 0)
        payload = json.loads(stdout.strip())
        self.assertEqual(payload["command"], "earnings-data")
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["result"]["mode"], "preview")

    def test_earnings_data_force_recap_mode(self) -> None:
        captured = {}

        def fake_handler(code, mode="auto"):
            captured["mode"] = mode
            return {"code": code, "market": "cn", "mode": mode}

        with patch("src.agent.tools.earnings_tools._handle_get_earnings", side_effect=fake_handler):
            _run(["earnings-data", "--code", "600519", "--mode", "recap"])

        self.assertEqual(captured["mode"], "recap")

    def test_earnings_data_handler_error(self) -> None:
        with patch("src.agent.tools.earnings_tools._handle_get_earnings",
                   return_value={"error": "code is required"}):
            rc, stdout, _ = _run(["earnings-data", "--code", "BAD"])

        self.assertEqual(rc, 1)
        payload = json.loads(stdout.strip())
        self.assertFalse(payload["ok"])
        self.assertEqual(payload["errors"][0]["code"], "EARNINGS_FAILED")


# ============================================================================
# valuation-data
# ============================================================================


@pytest.mark.unit
class ValuationDataContractTestCase(unittest.TestCase):
    def test_valuation_data_default_three_methods(self) -> None:
        captured = {}

        def fake_handler(code, methods=None):
            captured["methods"] = methods
            return {
                "code": code, "market": "cn",
                "current_price": 1685.0,
                "methods": {
                    "dcf": {"scenarios": {"base": {"per_share": 1820}}},
                    "relative": {"current_pe": 28.5, "peer_median_pe": 24.0},
                    "sotp": {"info": "SOTP not applicable"},
                },
            }

        with patch("src.agent.tools.valuation_tools._handle_get_valuation", side_effect=fake_handler):
            rc, stdout, _ = _run(["valuation-data", "--code", "600519"])

        self.assertEqual(rc, 0)
        payload = json.loads(stdout.strip())
        self.assertTrue(payload["ok"])
        self.assertEqual(captured["methods"], ["dcf", "relative", "sotp"])

    def test_valuation_data_filter_to_dcf_only(self) -> None:
        captured = {}

        def fake_handler(code, methods=None):
            captured["methods"] = methods
            return {"code": code, "methods": {"dcf": {"scenarios": {}}}}

        with patch("src.agent.tools.valuation_tools._handle_get_valuation", side_effect=fake_handler):
            _run(["valuation-data", "--code", "AAPL", "--methods", "dcf"])
        self.assertEqual(captured["methods"], ["dcf"])


# ============================================================================
# voice-data
# ============================================================================


@pytest.mark.unit
class VoiceDataContractTestCase(unittest.TestCase):
    def test_voice_data_happy_path(self) -> None:
        fake = {
            "ticker": "NVDA", "market": "us", "days": 14,
            "kol_layer": {"total_mentions": 8, "by_category": {}, "supply_chain_keyword_hits": []},
            "news_layer": {"items": [], "total": 0},
            "crowd_layer": {"info": "..."},
            "cross_signals": [],
        }
        with patch("src.agent.tools.voice_tools._handle_get_voice", return_value=fake):
            rc, stdout, _ = _run(["voice-data", "--ticker", "NVDA"])

        self.assertEqual(rc, 0)
        payload = json.loads(stdout.strip())
        self.assertEqual(payload["command"], "voice-data")
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["result"]["ticker"], "NVDA")

    def test_voice_data_passes_days_and_aliases(self) -> None:
        captured = {}

        def fake_handler(ticker, days=14, aliases=None):
            captured.update({"ticker": ticker, "days": days, "aliases": aliases})
            return {"ticker": ticker, "kol_layer": {}}

        with patch("src.agent.tools.voice_tools._handle_get_voice", side_effect=fake_handler):
            _run(["voice-data", "--ticker", "600519", "--days", "30", "--aliases", "茅台,贵州茅台"])

        self.assertEqual(captured["days"], 30)
        self.assertEqual(captured["aliases"], ["茅台", "贵州茅台"])


# ============================================================================
# funda-data
# ============================================================================


@pytest.mark.unit
class FundaDataContractTestCase(unittest.TestCase):
    def test_funda_data_happy_path(self) -> None:
        fake = {
            "ticker": "NVDA",
            "cik": "0001045810",
            "company_name": "NVIDIA CORP",
            "filings": [{"type": "10-Q", "filed_date": "2026-02-21", "url": "..."}],
            "summary": {"by_type": {"10-Q": 1}, "returned": 1},
        }
        with patch("src.agent.tools.funda_tools._handle_get_sec_filings", return_value=fake):
            rc, stdout, _ = _run(["funda-data", "--ticker", "NVDA"])

        self.assertEqual(rc, 0)
        payload = json.loads(stdout.strip())
        self.assertEqual(payload["command"], "funda-data")
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["result"]["cik"], "0001045810")

    def test_funda_data_passes_types_and_limit(self) -> None:
        captured = {}

        def fake_handler(ticker, types=None, limit=10):
            captured.update({"ticker": ticker, "types": types, "limit": limit})
            return {"ticker": ticker, "filings": []}

        with patch("src.agent.tools.funda_tools._handle_get_sec_filings", side_effect=fake_handler):
            _run(["funda-data", "--ticker", "AAPL", "--types", "10-K,8-K", "--limit", "5"])

        self.assertEqual(captured["types"], ["10-K", "8-K"])
        self.assertEqual(captured["limit"], 5)

    def test_funda_data_rejects_a_share(self) -> None:
        with patch("src.agent.tools.funda_tools._handle_get_sec_filings",
                   return_value={"error": "SEC EDGAR is US-only..."}):
            rc, stdout, _ = _run(["funda-data", "--ticker", "600519"])

        self.assertEqual(rc, 1)
        payload = json.loads(stdout.strip())
        self.assertFalse(payload["ok"])
        self.assertEqual(payload["errors"][0]["code"], "FUNDA_FAILED")


# ============================================================================
# options-data
# ============================================================================


@pytest.mark.unit
class OptionsDataContractTestCase(unittest.TestCase):
    def test_options_data_covered_call(self) -> None:
        fake = {
            "strategy": "covered_call",
            "ticker": "AAPL",
            "expiry": "2026-06-21",
            "underlying_price": 195.5,
            "params": {"strike": 200, "premium": 4.6},
            "payoff_curve": [{"underlying": 175.0, "pnl": -15.9}],
            "break_even": [190.9],
            "max_profit": 9.1,
            "legs": {},
            "warnings": [],
            "rubric": "...",
        }
        with patch("src.agent.tools.options_tools._handle_get_options", return_value=fake):
            rc, stdout, _ = _run([
                "options-data", "--ticker", "AAPL", "--strategy", "covered_call",
                "--strike", "200", "--expiry", "2026-06-21",
            ])

        self.assertEqual(rc, 0)
        payload = json.loads(stdout.strip())
        self.assertEqual(payload["command"], "options-data")
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["result"]["strategy"], "covered_call")

    def test_options_data_iron_condor_strikes_parsed(self) -> None:
        captured = {}

        def fake_handler(ticker, strategy, **kwargs):
            captured.update(kwargs)
            captured["ticker"] = ticker
            captured["strategy"] = strategy
            return {
                "strategy": strategy,
                "ticker": ticker,
                "payoff_curve": [],
                "params": {},
            }

        with patch("src.agent.tools.options_tools._handle_get_options", side_effect=fake_handler):
            _run([
                "options-data", "--ticker", "QQQ", "--strategy", "iron_condor",
                "--strikes", "480,490,540,550",
            ])

        self.assertEqual(captured["strikes"], [480.0, 490.0, 540.0, 550.0])

    def test_options_data_invalid_strikes_returns_exit_2(self) -> None:
        rc, _, _ = _run([
            "options-data", "--ticker", "QQQ", "--strategy", "iron_condor",
            "--strikes", "not_a_number",
        ])
        self.assertEqual(rc, 2)


# ============================================================================
# saas-valuation-data
# ============================================================================


@pytest.mark.unit
class SaasValuationDataContractTestCase(unittest.TestCase):
    def test_saas_valuation_happy_path(self) -> None:
        fake = {
            "ticker": "CRM",
            "metrics": {"ev_arr": 7.2, "rule_of_40": 36.9},
            "peer_compression": {"peer_count": 18, "peer_median_ev_arr_current": 9.8},
            "peer_universe_used": ["NOW", "WDAY"],
            "rubric": "...",
            "notes": [],
        }
        with patch("src.agent.tools.saas_tools._handle_get_saas_valuation", return_value=fake):
            rc, stdout, _ = _run(["saas-valuation-data", "--ticker", "CRM"])

        self.assertEqual(rc, 0)
        payload = json.loads(stdout.strip())
        self.assertEqual(payload["command"], "saas-valuation-data")
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["result"]["metrics"]["ev_arr"], 7.2)

    def test_saas_valuation_passes_custom_peers(self) -> None:
        captured = {}

        def fake_handler(ticker, peers=None):
            captured.update({"ticker": ticker, "peers": peers})
            return {"ticker": ticker, "metrics": {}, "peer_compression": {}}

        with patch("src.agent.tools.saas_tools._handle_get_saas_valuation", side_effect=fake_handler):
            _run(["saas-valuation-data", "--ticker", "SNOW", "--peers", "DDOG,NET,MDB"])

        self.assertEqual(captured["peers"], ["DDOG", "NET", "MDB"])

    def test_saas_valuation_rejects_a_share(self) -> None:
        with patch("src.agent.tools.saas_tools._handle_get_saas_valuation",
                   return_value={"error": "saas-valuation-data is US-only..."}):
            rc, stdout, _ = _run(["saas-valuation-data", "--ticker", "600519"])

        self.assertEqual(rc, 1)
        payload = json.loads(stdout.strip())
        self.assertFalse(payload["ok"])
        self.assertEqual(payload["errors"][0]["code"], "SAAS_VALUATION_FAILED")


if __name__ == "__main__":
    unittest.main()
