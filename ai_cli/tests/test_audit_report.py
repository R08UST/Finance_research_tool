# -*- coding: utf-8 -*-
"""Tests for ``rigor_tools.audit_report_extract`` / ``audit_report_verdict``
and the ``verify-data --mode audit-report`` CLI wiring."""

from __future__ import annotations

import io
import json
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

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


_SAMPLE_MD = """# 示例投研报告 2026-12-18

## 关键数字

| 指标 | 数值 | 备注 |
|---|---|---|
| 总股本 | 10.5 亿股 | 2026Q3 |
| 总市值 | 1,200 亿元 | 现价 62.0 元 |
| 营业收入 | 518 万元 | 同比 +12.3% |
| 目标价 | 33.5 元/股 | 12 个月 |
| 毛利率 | 27.3% | 稳定 |
| 备注 | 45 天 | 账期 |
| 员工人数 | 128 人 | — |
| 其他基数 | 12.3 元 | 一般数字 |
| 费用 | 4.5 万元 | 一般数字 |
| 占比 | 8.8% | 一般数字 |
| 估值 | 21.5x | 一般数字 |

```text
代码块里的 9999 亿元 不应被抽取
```
"""


@pytest.mark.unit
class AuditReportExtractTestCase(unittest.TestCase):
    def test_extract_covers_units_and_load_bearing_100pct(self) -> None:
        res = R.audit_report_extract(_SAMPLE_MD)
        self.assertEqual(res["metric"], "audit_report_extract")
        self.assertEqual(res["ratio"], 0.15)
        self.assertIsInstance(res["seed"], int)

        raw_set = {it["raw"] for it in res["load_bearing"]}
        joined = " ".join(raw_set)
        self.assertIn("万元", joined)
        self.assertIn("元/股", joined)
        self.assertIn("亿股", joined)
        self.assertIn("亿元", joined)

        # Every load-bearing number is selected for audit.
        self.assertTrue(res["load_bearing"])
        for it in res["load_bearing"]:
            self.assertEqual(it["tier"], "load_bearing")
            self.assertTrue(it["selected"])
        self.assertEqual(res["load_bearing_count"], len(res["load_bearing"]))

        # Labels identify headline metrics.
        labels = " ".join(it["label"] for it in res["load_bearing"])
        for kw in ("总股本", "总市值", "营业收入", "目标价"):
            self.assertIn(kw, labels)

        # Fenced code and date/non-financial noise are skipped.
        self.assertNotIn("9999", json.dumps(res, ensure_ascii=False))
        self.assertFalse(any(
            it["raw"].strip() in ("45", "2026-12-18", "128") for it in res["items"]
        ))

        # General sample bounds: min 3, <=30.
        self.assertGreaterEqual(res["general_selected_count"], 3)
        self.assertLessEqual(res["general_selected_count"], 30)
        self.assertLessEqual(res["general_selected_count"], res["general_count"])
        for it in res["general_sample"]:
            self.assertEqual(it["tier"], "general")
            self.assertTrue(it["selected"])

    def test_same_report_repeat_seed_identical_and_respects_explicit_seed(self) -> None:
        a = R.audit_report_extract(_SAMPLE_MD)
        b = R.audit_report_extract(_SAMPLE_MD)
        self.assertEqual(a["seed"], b["seed"])
        self.assertEqual(
            [it["id"] for it in a["general_sample"]],
            [it["id"] for it in b["general_sample"]],
        )
        self.assertEqual(
            [it["id"] for it in a["load_bearing"]],
            [it["id"] for it in b["load_bearing"]],
        )
        c = R.audit_report_extract(_SAMPLE_MD, seed=12345)
        self.assertEqual(c["seed"], 12345)
        self.assertEqual(c["seed_source"], "explicit")
        self.assertEqual(
            len(c["general_sample"]), len(a["general_sample"]),
        )

    def test_load_bearing_ascii_keywords_and_usd_units(self) -> None:
        md = "EPS $6.25 | PE 28.5x | FCF $8.1B | revenue 12.4 亿美元\n"
        res = R.audit_report_extract(md, seed=1)
        self.assertTrue(res["load_bearing"])
        texts = " ".join(it["raw"] for it in res["load_bearing"])
        self.assertIn("$6.25", texts)
        self.assertIn("$8.1B", texts)


@pytest.mark.unit
class AuditReportVerdictTestCase(unittest.TestCase):
    def test_pass_when_all_within_tolerance(self) -> None:
        res = R.audit_report_verdict([
            {"id": "N1", "tier": "load_bearing", "label": "市值", "value": 1200,
             "deviation_pct": 0.5},
            {"id": "N2", "tier": "general", "label": "费用", "value": 4.5,
             "calculated": 4.55, "tolerance_pct": 2.0},
        ])
        self.assertEqual(res["verdict"], "PASS")
        self.assertTrue(res["ok"])
        self.assertEqual(res["summary"]["load_bearing_passed"], 1)
        self.assertEqual(res["summary"]["general_passed"], 1)

    def test_load_bearing_over_5pct_or_failure_is_fail(self) -> None:
        res = R.audit_report_verdict([
            {"id": "N1", "tier": "load_bearing", "label": "营收",
             "value": 100, "calculated": 106.0},
        ])
        self.assertEqual(res["verdict"], "FAIL")
        self.assertFalse(res["ok"])
        self.assertAlmostEqual(res["items"][0]["deviation_pct"], 6.0)
        self.assertTrue(res["load_bearing_flags"])

        failed = R.audit_report_verdict([
            {"id": "N2", "tier": "load_bearing", "label": "目标价",
             "value": 33.5, "verified": False, "error": "no source"},
        ])
        self.assertEqual(failed["verdict"], "FAIL")
        self.assertIn("no source", failed["items"][0]["reason"])

    def test_load_bearing_1_to_5pct_is_review(self) -> None:
        res = R.audit_report_verdict([
            {"id": "N1", "tier": "load_bearing", "label": "目标价",
             "value": 33.5, "calculated": 32.5},
        ])
        self.assertEqual(res["verdict"], "REVIEW")
        self.assertFalse(res["ok"])
        self.assertIn("1%", res["items"][0]["reason"])

    def test_negative_and_zero_baselines_are_safe(self) -> None:
        neg = R.audit_report_verdict([
            {"id": "N1", "tier": "load_bearing", "label": "净利润",
             "value": -100, "calculated": -103},
        ])
        self.assertEqual(neg["verdict"], "REVIEW")
        self.assertAlmostEqual(neg["items"][0]["deviation_pct"], 3.0, places=6)

        zero_ok = R.audit_report_verdict([
            {"id": "N2", "tier": "load_bearing", "label": "现金流",
             "value": 0, "calculated": 0},
        ])
        self.assertEqual(zero_ok["verdict"], "PASS")

        zero_bad = R.audit_report_verdict([
            {"id": "N3", "tier": "load_bearing", "label": "现金流",
             "value": 0, "calculated": 5},
        ])
        self.assertEqual(zero_bad["verdict"], "FAIL")

    def test_general_sample_pass_rate_thresholds(self) -> None:
        def gen(n_pass: int, n_fail: int):
            items = []
            for i in range(n_pass):
                items.append({"id": f"P{i}", "tier": "general", "label": "x",
                              "value": 100, "deviation_pct": 0.5})
            for i in range(n_fail):
                items.append({"id": f"F{i}", "tier": "general", "label": "x",
                              "value": 100, "deviation_pct": 7.0})
            return items

        self.assertEqual(R.audit_report_verdict(gen(10, 0))["verdict"], "PASS")
        self.assertEqual(R.audit_report_verdict(gen(8, 2))["verdict"], "REVIEW")
        self.assertEqual(R.audit_report_verdict(gen(6, 4))["verdict"], "FAIL")

    def test_extract_output_filters_unselected_and_requires_verification(self) -> None:
        extracted = {
            "items": [
                {"id": "LB", "tier": "load_bearing", "label": "市值", "selected": True,
                 "value": 1200, "deviation_pct": 0.2},
                {"id": "G1", "tier": "general", "label": "费用", "selected": True,
                 "value": 4.5, "deviation_pct": 0.3},
                {"id": "G2", "tier": "general", "label": "其他", "selected": False,
                 "value": 12.3},
            ],
        }
        res = R.audit_report_verdict(extracted, report_name="demo.md")
        self.assertEqual(res["verdict"], "PASS")
        self.assertEqual(res["summary"]["total"], 2)
        self.assertEqual(res["report_name"], "demo.md")
        ids = [it["id"] for it in res["items"]]
        self.assertNotIn("G2", ids)

        unverified = R.audit_report_verdict(
            [{"id": "U1", "tier": "load_bearing", "label": "市值", "value": 1200}]
        )
        self.assertEqual(unverified["verdict"], "FAIL")


@pytest.mark.unit
class AuditReportCliTestCase(unittest.TestCase):
    def test_cli_extract_then_verdict_roundtrip(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            report = Path(td) / "report.md"
            report.write_text(_SAMPLE_MD, encoding="utf-8")

            rc, stdout, stderr = _run([
                "verify-data", "--mode", "audit-report",
                "--audit-action", "extract", "--report", str(report),
            ])
            self.assertEqual(rc, 0, stderr)
            self.assertEqual(stdout.count("\n"), 1)
            payload = json.loads(stdout.strip())
            self.assertTrue(payload["ok"])
            self.assertEqual(payload["mode"], "audit-report")
            result = payload["result"]
            self.assertEqual(result["metric"], "audit_report_extract")
            self.assertTrue(result["load_bearing"])

            # Annotate every selected item as verified with 0% deviation.
            audited = dict(result)
            audited["items"] = [
                {**it, "deviation_pct": 0.0} for it in result["items"]
            ]
            results_file = Path(td) / "audited.json"
            results_file.write_text(
                json.dumps(audited, ensure_ascii=False), encoding="utf-8",
            )
            rc2, stdout2, stderr2 = _run([
                "verify-data", "--mode", "audit-report",
                "--audit-action", "verdict",
                "--results", f"@{results_file}", "--report", str(report),
            ])
            self.assertEqual(rc2, 0, stderr2)
            payload2 = json.loads(stdout2.strip())
            self.assertTrue(payload2["result"]["ok"])
            self.assertEqual(payload2["result"]["verdict"], "PASS")
            self.assertEqual(payload2["result"]["report_name"], "report.md")

    def test_cli_bad_args_and_missing_report(self) -> None:
        rc, stdout, stderr = _run([
            "verify-data", "--mode", "audit-report", "--audit-action", "extract",
        ])
        self.assertEqual(rc, 2)
        self.assertIn("--report is required", stderr)
        payload = json.loads(stdout.strip())
        self.assertFalse(payload["ok"])
        self.assertEqual(payload["errors"][0]["code"], "BAD_ARGS")

        rc2, stdout2, _ = _run([
            "verify-data", "--mode", "audit-report", "--audit-action", "extract",
            "--report", "/definitely/not/here_report.md",
        ])
        self.assertEqual(rc2, 2)
        payload2 = json.loads(stdout2.strip())
        self.assertFalse(payload2["ok"])
        self.assertEqual(payload2["errors"][0]["code"], "REPORT_READ_FAILED")

        rc3, _, stderr3 = _run([
            "verify-data", "--mode", "audit-report", "--audit-action", "verdict",
        ])
        self.assertEqual(rc3, 2)
        self.assertIn("--results is required", stderr3)

    def test_capabilities_examples_include_audit_report(self) -> None:
        rc, stdout, _ = _run(["describe", "verify-data"])
        self.assertEqual(rc, 0)
        payload = json.loads(stdout.strip())
        self.assertTrue(any(
            "audit-report" in ex for ex in payload["examples"]
        ))
        names = {p["name"] for p in payload["parameters"]}
        for name in ("audit_action", "report", "ratio", "seed", "results"):
            self.assertIn(name, names)


if __name__ == "__main__":
    unittest.main()
