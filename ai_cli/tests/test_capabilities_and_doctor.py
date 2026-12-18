# -*- coding: utf-8 -*-
"""Offline tests for ``capabilities`` / ``describe`` / ``doctor``."""

import io
import json
import unittest
from contextlib import redirect_stderr, redirect_stdout
from unittest.mock import patch

import pytest

from tests.litellm_stub import ensure_litellm_stub

ensure_litellm_stub()

from ai_cli import capabilities  # noqa: E402
from ai_cli import cli  # noqa: E402


def _run(argv):
    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        rc = cli.run(argv)
    return rc, out.getvalue(), err.getvalue()


@pytest.mark.unit
class CapabilitiesTestCase(unittest.TestCase):
    def test_capabilities_offline_lists_commands_and_profiles(self) -> None:
        rc, stdout, _ = _run(["capabilities"])
        self.assertEqual(rc, 0)
        self.assertEqual(stdout.count("\n"), 1)
        payload = json.loads(stdout.strip())
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["command"], "capabilities")
        self.assertEqual(payload["version"], "0.4.0")
        names = {c["name"] for c in payload["commands"]}
        for expected in (
            "stock-data", "valuation-data", "verify-data",
            "capabilities", "describe", "doctor", "bundle",
        ):
            self.assertIn(expected, names)
        self.assertEqual(len(payload["commands"]), 26)
        profiles = payload["bundles"]["profiles"]
        self.assertEqual(
            [p["name"] for p in profiles],
            ["snapshot", "watch", "screen", "pulse", "earnings", "deep"],
        )
        # Every command carries the capability metadata contract.
        for cmd in payload["commands"]:
            for key in (
                "category", "markets", "asset_kinds", "cost", "side_effects",
                "network_required", "common_errors", "recovery",
            ):
                self.assertIn(key, cmd, f"{cmd.get('name')} missing {key}")

    def test_capabilities_intel_flagged_high(self) -> None:
        rc, stdout, _ = _run(["capabilities", "--category", "data"])
        self.assertEqual(rc, 0)
        payload = json.loads(stdout.strip())
        self.assertEqual(payload["category"], "data")
        self.assertTrue(payload["commands"])
        self.assertTrue(all(c["category"] == "data" for c in payload["commands"]))
        stock = next(c for c in payload["commands"] if c["name"] == "stock-data")
        self.assertEqual(stock["cost_flags"]["--intel"], "high")
        self.assertIn("db_write", stock["side_effects"])


@pytest.mark.unit
class DescribeTestCase(unittest.TestCase):
    def test_describe_stock_data_schema(self) -> None:
        rc, stdout, _ = _run(["describe", "stock-data"])
        self.assertEqual(rc, 0)
        self.assertEqual(stdout.count("\n"), 1)
        payload = json.loads(stdout.strip())
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["command"], "describe")
        self.assertEqual(payload["subcommand"], "stock-data")
        self.assertEqual(payload["markets"], ["cn", "hk", "us"])
        self.assertIn("db_write", payload["side_effects"])
        self.assertIn("cn", payload.get("markets", []))
        arg_names = {a["name"] for a in payload["parameters"]}
        for name in ("codes", "days", "no_news", "intel"):
            self.assertIn(name, arg_names)
        codes_arg = next(a for a in payload["parameters"] if a["name"] == "codes")
        self.assertEqual(codes_arg["type"], "str")
        self.assertTrue(codes_arg.get("required"))
        self.assertTrue(payload["examples"])
        self.assertTrue(
            any("scripts/fin stock-data" in ex for ex in payload["examples"])
        )
        self.assertIn("common_errors", payload)
        self.assertTrue(payload["recovery"])

    def test_describe_unknown_exits_2_with_stderr(self) -> None:
        rc, stdout, stderr = _run(["describe", "not-a-real-subcommand"])
        self.assertEqual(rc, 2)
        self.assertEqual(stdout.count("\n"), 1)
        self.assertIn("unknown subcommand", stderr)
        payload = json.loads(stdout.strip())
        self.assertFalse(payload["ok"])
        self.assertEqual(payload["errors"][0]["code"], "UNKNOWN_SUBCOMMAND")
        self.assertIn("stock-data", payload["available"])


@pytest.mark.unit
class DoctorTestCase(unittest.TestCase):
    def test_doctor_offline_checks(self) -> None:
        rc, stdout, _ = _run(["doctor", "--offline"])
        self.assertEqual(rc, 0)
        self.assertEqual(stdout.count("\n"), 1)
        payload = json.loads(stdout.strip())
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["command"], "doctor")
        self.assertTrue(payload["offline"])
        checks = payload["checks"]
        self.assertEqual(checks["python"]["status"], "ok")
        self.assertIn("version", checks["python"])
        deps = checks["dependencies"]
        for mod in ("pandas", "numpy", "yaml", "sqlalchemy", "akshare", "yfinance", "efinance"):
            self.assertIn(mod, deps)
            self.assertIn("available", deps[mod])
            self.assertIn("status", deps[mod])
        self.assertTrue(checks["skills"]["exists"])
        self.assertIn("fin-stock", checks["skills"]["fin_skills"])
        self.assertIn("fin-guide", checks["skills"]["fin_skills"])
        self.assertIn("keys", checks["env"])

    def test_doctor_env_reports_keys_but_never_values(self) -> None:
        secret_value = "super-secret-value-12345"
        env_text = (
            "# comment\n"
            "STOCK_LIST=600519,000858\n"
            f"OPENAI_API_KEY={secret_value}\n"
            "export HF_TOKEN=\"another-secret-98765\"\n"
        )
        out, err = io.StringIO(), io.StringIO()
        with patch.object(capabilities, "ENV_PATH") as fake_path:
            fake_path.is_file.return_value = True
            fake_path.read_text.return_value = env_text
            fake_path.__str__.return_value = "/tmp/.env"
            with redirect_stdout(out), redirect_stderr(err):
                payload = capabilities.run_doctor(offline=True)
        self.assertTrue(payload["ok"], payload)
        env = payload["checks"]["env"]
        self.assertEqual(
            env["keys"], ["STOCK_LIST", "OPENAI_API_KEY", "HF_TOKEN"]
        )
        self.assertEqual(env["count"], 3)
        dumped = json.dumps(payload, ensure_ascii=False)
        self.assertIn("OPENAI_API_KEY", dumped)
        self.assertNotIn(secret_value, dumped)
        self.assertNotIn("another-secret-98765", dumped)
        self.assertNotIn("600519,000858", dumped)


if __name__ == "__main__":
    unittest.main()
