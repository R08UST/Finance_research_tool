# -*- coding: utf-8 -*-
"""Tests for JSON CLI arg loading (@file / stdin / literal) and rigor cross_validate."""

from __future__ import annotations

import io
import json
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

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
class LoadJsonArgTestCase(unittest.TestCase):
    def test_literal_json(self) -> None:
        data = cli._load_json_arg('{"营收": 100.5, "净利": -3}', "--values")
        self.assertEqual(data, {"营收": 100.5, "净利": -3})

    def test_at_file_utf8_chinese(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "values.json"
            p.write_text(json.dumps({"年报": 7518, "Yahoo": 7500}, ensure_ascii=False), encoding="utf-8")
            data = cli._load_json_arg(f"@{p}", "--values")
        self.assertEqual(data, {"年报": 7518, "Yahoo": 7500})

    def test_stdin_dash(self) -> None:
        stdin = io.StringIO('{"交易所": -100, "Yahoo": -103}')
        with patch.object(cli.sys, "stdin", stdin):
            data = cli._load_json_arg("-", "--values")
        self.assertEqual(data, {"交易所": -100, "Yahoo": -103})

    def test_missing_file_raises_clear_error(self) -> None:
        with self.assertRaises(ValueError) as cm:
            cli._load_json_arg("@/definitely/not/here.json", "--values")
        self.assertIn("--values", str(cm.exception))
        self.assertIn("不存在", str(cm.exception))

    def test_bad_json_raises_clear_error(self) -> None:
        with self.assertRaises(ValueError) as cm:
            cli._load_json_arg("{bad json", "--values")
        self.assertIn("--values", str(cm.exception))
        self.assertIn("语法错误", str(cm.exception))

    def test_cli_bad_file_exits_2_with_stderr(self) -> None:
        rc, out, err = _run([
            "verify-data", "--mode", "cross-validate", "--field", "revenue",
            "--values", "@/definitely/not/here.json",
        ])
        self.assertEqual(rc, 2)
        self.assertEqual(out, "")
        self.assertIn("error:", err)
        self.assertIn("不存在", err)

    def test_cli_literal_values_still_backward_compatible(self) -> None:
        with patch.object(R, "cross_validate", wraps=R.cross_validate):
            rc, out, _ = _run([
                "verify-data", "--mode", "cross-validate", "--field", "revenue",
                "--values", '{"年报": 100, "Yahoo": 103}',
            ])
        self.assertEqual(rc, 0)
        payload = json.loads(out.strip())
        self.assertEqual(payload["command"], "verify-data")
        self.assertFalse(payload["result"]["ok"])
        self.assertEqual(payload["result"]["tier"], "warn")

    def test_cli_stdin_values(self) -> None:
        stdin = io.StringIO('{"交易所": -100, "Yahoo": -102}')
        with patch.object(cli.sys, "stdin", stdin):
            rc, out, _ = _run([
                "verify-data", "--mode", "cross-validate", "--field", "fcf",
                "--values", "-",
            ])
        self.assertEqual(rc, 0)
        payload = json.loads(out.strip())
        self.assertTrue(payload["result"]["ok"])


@pytest.mark.unit
class CrossValidateRigorTestCase(unittest.TestCase):
    def test_backward_compatible_fields(self) -> None:
        res = R.cross_validate("revenue", {"年报": 100, "Yahoo": 100}, unit="亿元")
        for key in ("metric", "field", "unit", "ok", "consensus", "sources", "flags"):
            self.assertIn(key, res)
        self.assertEqual(res["field"], "revenue")
        self.assertEqual(res["unit"], "亿元")
        self.assertTrue(res["ok"])
        self.assertEqual(res["spread_pct"], 0.0)
        self.assertEqual(res["tier"], "pass")

    def test_negative_median_deviation_is_non_negative(self) -> None:
        # Original bug: dividing by negative median produced negative deviation
        # and passed tolerance. With abs(median), deviation is positive.
        res = R.cross_validate("fcf", {"a": -100, "b": -103}, tolerance_pct=1.0)
        for src in res["sources"].values():
            self.assertIsNotNone(src["deviation_pct"])
            self.assertGreaterEqual(src["deviation_pct"], 0.0)
            self.assertFalse(src["ok"])
        self.assertFalse(res["ok"])

    def test_two_source_100_103_flagged_and_tier_warn(self) -> None:
        res = R.cross_validate("revenue", {"年报": 100, "Yahoo": 103})
        self.assertEqual(res["consensus"], 101.5)
        self.assertFalse(res["ok"])
        self.assertIsNotNone(res["spread_pct"])
        self.assertAlmostEqual(res["spread_pct"], 3.0 / 103.0 * 100, places=6)
        self.assertGreater(res["spread_pct"], 2.0)
        self.assertEqual(res["tier"], "warn")

    def test_all_zero_spread_is_zero_and_passes(self) -> None:
        res = R.cross_validate("x", {"a": 0, "b": 0})
        self.assertEqual(res["spread_pct"], 0.0)
        self.assertTrue(res["ok"])
        self.assertEqual(res["tier"], "pass")

    def test_mixed_zero_nonzero_spread_none_and_fails(self) -> None:
        res = R.cross_validate("x", {"a": 0, "b": 100})
        self.assertIsNone(res["spread_pct"])
        self.assertFalse(res["ok"])
        self.assertEqual(res["tier"], "fail")

    def test_tier_thresholds(self) -> None:
        self.assertEqual(R.cross_validate("x", {"a": 100, "b": 100.5})["tier"], "pass")
        self.assertEqual(R.cross_validate("x", {"a": 100, "b": 103})["tier"], "warn")
        self.assertEqual(R.cross_validate("x", {"a": 100, "b": 110})["tier"], "fail")
        self.assertFalse(R.cross_validate("x", {"a": 100, "b": 110})["ok"])

    def test_empty_sources_fails_with_new_fields(self) -> None:
        res = R.cross_validate("x", {})
        self.assertFalse(res["ok"])
        self.assertIsNone(res["spread_pct"])
        self.assertEqual(res["tier"], "fail")


if __name__ == "__main__":
    unittest.main()
