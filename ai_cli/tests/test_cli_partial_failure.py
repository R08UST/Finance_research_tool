# -*- coding: utf-8 -*-
"""Partial-failure & dependency-missing tests for ``ai_cli.cli stock-data``."""

import io
import json
import sys
import unittest
from contextlib import redirect_stderr, redirect_stdout
from unittest.mock import patch

import pytest

from tests.litellm_stub import ensure_litellm_stub

ensure_litellm_stub()

from ai_cli import cli  # noqa: E402


def _err(msg: str) -> dict:
    return {"error": msg}


def _patch_some(quote=None, history=None, trend=None, volume=None,
                pattern=None, info=None, chip=None, flow=None, news=None):
    from contextlib import ExitStack
    stack = ExitStack()
    stack.enter_context(patch("src.agent.tools.data_tools._handle_get_realtime_quote",
                              return_value=quote or _err("quote down")))
    stack.enter_context(patch("src.agent.tools.data_tools._handle_get_daily_history",
                              return_value=history or _err("history down")))
    stack.enter_context(patch("src.agent.tools.data_tools._handle_get_chip_distribution",
                              return_value=chip or _err("chip down")))
    stack.enter_context(patch("src.agent.tools.data_tools._handle_get_stock_info",
                              return_value=info or _err("info down")))
    stack.enter_context(patch("src.agent.tools.data_tools._handle_get_capital_flow",
                              return_value=flow or _err("flow down")))
    stack.enter_context(patch("src.agent.tools.analysis_tools._handle_analyze_trend",
                              return_value=trend or _err("trend down")))
    stack.enter_context(patch("src.agent.tools.analysis_tools._handle_get_volume_analysis",
                              return_value=volume or _err("volume down")))
    stack.enter_context(patch("src.agent.tools.analysis_tools._handle_analyze_pattern",
                              return_value=pattern or _err("pattern down")))
    stack.enter_context(patch("src.agent.tools.risk_tools._handle_get_liquidity",
                              return_value=_err("liquidity down")))
    stack.enter_context(patch("src.agent.tools.search_tools._handle_search_stock_news",
                              return_value=news or _err("news down")))
    return stack


def _run(argv):
    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        rc = cli.run(argv)
    return rc, out.getvalue(), err.getvalue()


@pytest.mark.unit
class PartialBundleTestCase(unittest.TestCase):
    def test_some_tools_fail_bundle_still_emitted(self) -> None:
        good_quote = {"code": "600519", "name": "贵州茅台", "price": 1685.0}
        with _patch_some(quote=good_quote):  # only quote succeeds
            rc, stdout, _ = _run(["stock-data", "--codes", "600519", "--no-news"])

        self.assertEqual(rc, 0)
        payload = json.loads(stdout.strip())
        self.assertTrue(payload["ok"])  # at-least-one slot has real data
        bundle = payload["results"][0]
        self.assertNotIn("error", bundle["quote"])
        # everything else has errors
        for slot in ("history", "trend", "volume", "pattern", "info", "chip", "capital_flow"):
            self.assertIn("error", bundle[slot])

    def test_all_tools_fail_for_a_code_moves_to_errors(self) -> None:
        with _patch_some():  # everything errors
            rc, stdout, _ = _run(["stock-data", "--codes", "BADCODE", "--no-news"])

        self.assertEqual(rc, 1)  # nothing salvageable → exit 1
        payload = json.loads(stdout.strip())
        self.assertFalse(payload["ok"])
        self.assertEqual(payload["results"], [])
        self.assertEqual(payload["errors"][0]["code"], "NO_DATA")
        self.assertEqual(payload["errors"][0]["stock"], "BADCODE")

    def test_mixed_one_good_one_bad_exit_zero(self) -> None:
        from contextlib import ExitStack

        def quote_for(code):
            return {"code": code, "name": code, "price": 100.0} if code == "GOOD" else _err("dead")

        with ExitStack() as stack:
            stack.enter_context(patch("src.agent.tools.data_tools._handle_get_realtime_quote",
                                      side_effect=quote_for))
            stack.enter_context(patch("src.agent.tools.data_tools._handle_get_daily_history",
                                      return_value=_err("x")))
            stack.enter_context(patch("src.agent.tools.data_tools._handle_get_chip_distribution",
                                      return_value=_err("x")))
            stack.enter_context(patch("src.agent.tools.data_tools._handle_get_stock_info",
                                      return_value=_err("x")))
            stack.enter_context(patch("src.agent.tools.data_tools._handle_get_capital_flow",
                                      return_value=_err("x")))
            stack.enter_context(patch("src.agent.tools.analysis_tools._handle_analyze_trend",
                                      return_value=_err("x")))
            stack.enter_context(patch("src.agent.tools.analysis_tools._handle_get_volume_analysis",
                                      return_value=_err("x")))
            stack.enter_context(patch("src.agent.tools.analysis_tools._handle_analyze_pattern",
                                      return_value=_err("x")))
            stack.enter_context(patch("src.agent.tools.risk_tools._handle_get_liquidity",
                                      return_value=_err("x")))

            rc, stdout, _ = _run(["stock-data", "--codes", "GOOD,BAD", "--no-news"])

        self.assertEqual(rc, 0)
        payload = json.loads(stdout.strip())
        self.assertFalse(payload["ok"])  # has errors
        codes_ok = [b["code"] for b in payload["results"]]
        codes_err = [e["stock"] for e in payload["errors"]]
        self.assertEqual(codes_ok, ["GOOD"])
        self.assertEqual(codes_err, ["BAD"])


@pytest.mark.unit
class DependencyMissingTestCase(unittest.TestCase):
    """If project deps aren't installed, CLI must still emit valid JSON + exit 3."""

    def test_stock_data_import_error_returns_three(self) -> None:
        # Simulate ImportError by removing one of the target modules.
        sys.modules.pop("src.agent.tools.data_tools", None)
        with patch.dict(sys.modules, {"src.agent.tools.data_tools": None}):
            rc, stdout, _ = _run(["stock-data", "--codes", "600519", "--no-news"])

        self.assertEqual(rc, 3)
        payload = json.loads(stdout.strip())
        self.assertFalse(payload["ok"])
        self.assertEqual(payload["errors"][0]["code"], "DEPENDENCY_MISSING")

    def test_market_data_import_error_returns_three(self) -> None:
        sys.modules.pop("src.agent.tools.market_tools", None)
        with patch.dict(sys.modules, {"src.agent.tools.market_tools": None}):
            rc, stdout, _ = _run(["market-data"])

        self.assertEqual(rc, 3)
        payload = json.loads(stdout.strip())
        self.assertFalse(payload["ok"])
        self.assertEqual(payload["errors"][0]["code"], "DEPENDENCY_MISSING")


if __name__ == "__main__":
    unittest.main()
