# -*- coding: utf-8 -*-
"""Tests for ``rigor_tools.terminal_value_analysis`` + CLI terminal-value mode."""

from __future__ import annotations

import io
import json
import math
import unittest
from contextlib import redirect_stderr, redirect_stdout

import pytest

from tests.litellm_stub import ensure_litellm_stub

ensure_litellm_stub()

from ai_cli import cli  # noqa: E402
from src.agent.tools import rigor_tools as R  # noqa: E402


def _run(argv):
    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        rc = cli.run(argv)
    return rc, out.getvalue(), err.getvalue()


@pytest.mark.unit
class TerminalValueModelTestCase(unittest.TestCase):
    def test_base_exit_pe_and_components(self) -> None:
        res = R.terminal_value_analysis(0.20, 0.04, 0.10)
        self.assertTrue(res["ok"])
        self.assertIsNone(res["model_invalid_reason"])
        # PE_exit = (1 - 0.04/0.20) / (0.10 - 0.04) = 0.8 / 0.06 = 13.3333
        self.assertAlmostEqual(res["exit_pe"], 13.333333, places=5)
        self.assertAlmostEqual(res["reinvestment_rate"], 0.2, places=6)
        self.assertAlmostEqual(res["implied_payout"], 0.8, places=6)
        self.assertIn("PE_exit", res["formula"])
        self.assertTrue(res["roic_judgment_warning"])
        self.assertIn("ROIC", res["roic_judgment_warning"])
        self.assertIsNone(res["implied_returns"])
        self.assertIsNone(res["flip"]["base_meets_target_irr"])
        # flip matrix always has 3 dimensions x 2 directions
        dims = [d["dimension"] for d in res["flip"]["dimensions"]]
        self.assertEqual(dims, ["roic", "g", "r"])
        for d in res["flip"]["dimensions"]:
            self.assertEqual(len(d["scenarios"]), 2)
            for sc in d["scenarios"]:
                self.assertTrue(sc["valid"])
                self.assertIsNotNone(sc["exit_pe"])
                self.assertIsNotNone(sc["exit_pe_change_pct"])

    def test_invalid_boundaries_never_raise_or_negative_pe(self) -> None:
        cases = [
            (0.20, 0.10, 0.10),   # r == g
            (0.20, 0.12, 0.10),   # r < g
            (0.0, 0.04, 0.10),    # ROIC <= 0
            (-0.10, 0.04, 0.10),  # ROIC <= 0
            (0.04, 0.04, 0.10),   # g == ROIC
            (0.05, 0.08, 0.10),   # g > ROIC
            (0.20, 0.04, 0.0),    # r <= 0
            (0.20, 0.04, -0.02),  # r < 0
        ]
        for roic, g, r in cases:
            with self.subTest(roic=roic, g=g, r=r):
                res = R.terminal_value_analysis(roic, g, r)
                self.assertFalse(res["ok"])
                self.assertTrue(res["model_invalid_reason"])
                self.assertIsNone(res["exit_pe"])
                self.assertIsNone(res["reinvestment_rate"])
                self.assertIsNone(res["implied_payout"])
                self.assertTrue(res["roic_judgment_warning"])

    def test_percent_looking_rates_rejected_loudly(self) -> None:
        for kwargs in (
            {"roic": 20, "g": 0.04, "r": 0.10},
            {"roic": 0.20, "g": 4, "r": 10},
            {"roic": 0.20, "g": 0.04, "r": 10},
        ):
            res = R.terminal_value_analysis(**kwargs)
            self.assertFalse(res["ok"])
            self.assertIn("decimal", res["model_invalid_reason"].lower())
            self.assertIsNone(res["exit_pe"])
        # target_irr > 1 also rejected
        res = R.terminal_value_analysis(0.20, 0.04, 0.10, target_irr=10)
        self.assertFalse(res["ok"])
        self.assertIn("target_irr", res["model_invalid_reason"])

    def test_implied_returns_separate_price_cagr_and_payout(self) -> None:
        res = R.terminal_value_analysis(
            0.20, 0.04, 0.10, years=10,
            current_mcap=1000, terminal_profit=120, payout_ratio=0.02,
        )
        self.assertTrue(res["ok"])
        imp = res["implied_returns"]
        self.assertIsNotNone(imp)
        expected_multiple = 120 * (0.8 / 0.06) / 1000
        expected_cagr = expected_multiple ** 0.1 - 1.0
        self.assertAlmostEqual(imp["price_cagr"], expected_cagr, places=6)
        self.assertAlmostEqual(imp["total_irr"], expected_cagr + 0.02, places=6)
        self.assertAlmostEqual(
            imp["price_cagr_pct"], expected_cagr * 100.0, places=3,
        )
        self.assertTrue(imp["payout_included"])
        self.assertIn("股息再投资", imp["payout_note"])
        self.assertFalse(imp["meets_target_irr"])  # 6.8% < r=10%
        # Without payout_ratio total_irr only contains price compounding.
        res2 = R.terminal_value_analysis(
            0.20, 0.04, 0.10, years=10, current_mcap=1000, terminal_profit=120,
        )
        imp2 = res2["implied_returns"]
        self.assertFalse(imp2["payout_included"])
        self.assertAlmostEqual(imp2["total_irr"], expected_cagr, places=6)
        self.assertIsNone(imp2["dividend_payout_ratio_assumption"])
        self.assertIn("不含分红", imp2["payout_note"])

    def test_three_dimensional_flip_target_irr_detection(self) -> None:
        # Base IRR is ~4.81% at target 5%? Use target 6%: g up and r down
        # push exit PE enough to flip above 6%; ROIC ±0.03 does not.
        res = R.terminal_value_analysis(
            0.20, 0.04, 0.10, years=10,
            current_mcap=1000, terminal_profit=120,
            delta_roic=0.03, delta_g=0.01, delta_r=0.01,
            target_irr=0.06,
        )
        self.assertTrue(res["ok"])
        flip = res["flip"]
        self.assertEqual(flip["target_irr"], 0.06)
        self.assertEqual(flip["target_irr_source"], "explicit")
        self.assertFalse(flip["base_meets_target_irr"])
        by_dim = {d["dimension"]: d for d in flip["dimensions"]}
        # g +0.01 -> payout 0.75 / 0.05 = 15.0, IRR ~= 6.05% > 6%
        g_up = next(s for s in by_dim["g"]["scenarios"] if s["direction"] == "up")
        self.assertTrue(g_up["flips_conclusion"])
        self.assertAlmostEqual(g_up["exit_pe"], 15.0, places=4)
        self.assertGreater(g_up["implied_irr"], 0.06)
        self.assertLess(g_up["irr_change_pp"], 3.0)
        # r -0.01 -> 0.8 / 0.05 = 16.0, IRR ~= 6.76% > 6%
        r_down = next(s for s in by_dim["r"]["scenarios"] if s["direction"] == "down")
        self.assertTrue(r_down["flips_conclusion"])
        self.assertAlmostEqual(r_down["exit_pe"], 16.0, places=4)
        self.assertFalse(by_dim["roic"]["flips_conclusion"])
        self.assertEqual(sorted(flip["flipping_dimensions"]), ["g", "r"])
        self.assertIn("g", flip["conclusion"])
        # target_irr defaults to r when not supplied
        res_default = R.terminal_value_analysis(0.20, 0.04, 0.10)
        self.assertEqual(res_default["flip"]["target_irr"], 0.10)
        self.assertEqual(res_default["flip"]["target_irr_source"], "default_r")

    def test_flip_perturbation_can_hit_invalid_boundary(self) -> None:
        # r=0.05, delta_r=0.01 -> r_down=0.04 invalid against g=0.04
        res = R.terminal_value_analysis(
            0.20, 0.04, 0.05, delta_r=0.01,
        )
        self.assertTrue(res["ok"])
        rdim = next(d for d in res["flip"]["dimensions"] if d["dimension"] == "r")
        down = next(s for s in rdim["scenarios"] if s["direction"] == "down")
        self.assertFalse(down["valid"])
        self.assertIsNone(down["exit_pe"])
        self.assertTrue(down["model_invalid_reason"])
        # narrow r-g spread triggers explicit warning
        self.assertTrue(any("5pct" in w for w in res["warnings"]))


@pytest.mark.unit
class TerminalValueCliTestCase(unittest.TestCase):
    def test_cli_roundtrip_default_years_10(self) -> None:
        rc, stdout, stderr = _run([
            "verify-data", "--mode", "terminal-value",
            "--roic", "0.20", "--g", "0.04", "--r", "0.10",
            "--mcap", "1000", "--terminal-profit", "120",
        ])
        self.assertEqual(rc, 0, stderr)
        self.assertEqual(stdout.count("\n"), 1)
        payload = json.loads(stdout.strip())
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["command"], "verify-data")
        self.assertEqual(payload["mode"], "terminal-value")
        res = payload["result"]
        self.assertTrue(res["ok"])
        self.assertAlmostEqual(res["exit_pe"], 13.333333, places=5)
        self.assertEqual(res["implied_returns"]["years"], 10)
        self.assertIn("roic_judgment_warning", res)
        self.assertEqual(res["flip"]["target_irr_source"], "default_r")

    def test_cli_payout_and_target_irr_options(self) -> None:
        rc, stdout, _ = _run([
            "verify-data", "--mode", "terminal-value",
            "--roic", "0.20", "--g", "0.04", "--r", "0.10", "--years", "5",
            "--mcap", "1000", "--terminal-profit", "120",
            "--payout-ratio", "0.02", "--delta-roic", "0.02",
            "--delta-g", "0.005", "--delta-r", "0.005",
            "--target-irr", "0.08",
        ])
        self.assertEqual(rc, 0)
        res = json.loads(stdout.strip())["result"]
        self.assertAlmostEqual(res["exit_pe"], 13.333333, places=5)
        self.assertEqual(res["implied_returns"]["years"], 5)
        self.assertTrue(res["implied_returns"]["payout_included"])
        self.assertAlmostEqual(
            res["implied_returns"]["total_irr"],
            res["implied_returns"]["price_cagr"] + 0.02,
            places=6,
        )
        self.assertEqual(res["flip"]["target_irr"], 0.08)
        self.assertEqual(res["flip"]["target_irr_source"], "explicit")
        by_dim = {d["dimension"]: d for d in res["flip"]["dimensions"]}
        self.assertEqual(by_dim["roic"]["delta"], 0.02)
        self.assertEqual(by_dim["g"]["delta"], 0.005)
        self.assertEqual(by_dim["r"]["delta"], 0.005)

    def test_cli_invalid_model_boundary_and_percent_error(self) -> None:
        rc, stdout, _ = _run([
            "verify-data", "--mode", "terminal-value",
            "--roic", "0.20", "--g", "0.12", "--r", "0.10",
        ])
        self.assertEqual(rc, 0)
        payload = json.loads(stdout.strip())
        self.assertTrue(payload["ok"])  # command ran
        self.assertFalse(payload["result"]["ok"])
        self.assertTrue(payload["result"]["model_invalid_reason"])
        self.assertIsNone(payload["result"]["exit_pe"])

        rc2, stdout2, _ = _run([
            "verify-data", "--mode", "terminal-value",
            "--roic", "20", "--g", "4", "--r", "10",
        ])
        self.assertEqual(rc2, 0)
        res2 = json.loads(stdout2.strip())["result"]
        self.assertFalse(res2["ok"])
        self.assertIn("decimal", res2["model_invalid_reason"].lower())

    def test_cli_missing_required_args_exit_2(self) -> None:
        rc, stdout, stderr = _run([
            "verify-data", "--mode", "terminal-value", "--roic", "0.20",
        ])
        self.assertEqual(rc, 2)
        self.assertIn("--g", stderr)
        payload = json.loads(stdout.strip())
        self.assertFalse(payload["ok"])
        self.assertEqual(payload["errors"][0]["code"], "BAD_ARGS")


if __name__ == "__main__":
    unittest.main()
