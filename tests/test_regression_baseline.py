# -*- coding: utf-8 -*-
"""Offline regression baseline — 12 deterministic cases guarding Phase 1–2.

Every test is fully offline (mocked data handlers or pure functions) and
deterministic.  Run with::

    .venv/bin/python -m pytest tests/test_regression_baseline.py -q
"""

from __future__ import annotations

import copy
import json
import unittest
from contextlib import ExitStack
from datetime import date
from pathlib import Path
from unittest.mock import patch

import pandas as pd
import pytest

from ai_cli.tests.test_bundle_service import _Handlers
from src.agent.tools import rigor_tools as R
from src.services import bundle_service, watch_rules as WR
from src.services import history_loader as HL
from tools import watch_002050 as W

ROOT = Path(__file__).resolve().parents[1]
RULE_601689 = ROOT / "watchlist" / "rules" / "601689_拓普集团.yaml"
RULE_002050 = ROOT / "watchlist" / "rules" / "002050_三花智控.yaml"


# ---------------------------------------------------------------------------
# Shared offline fixtures for watch_rules / watch_002050
# ---------------------------------------------------------------------------

_SENT = {"ok": True, "as_of": "2026-12-18T15:00:00+08:00", "result": {"signals": {}}}
_DISC_OK_EMPTY = {"ok": True, "result": {"items": [], "total": 0}}


def _legacy_stock(closes=None, chip=None, trend_extra=None):
    if closes is None:
        closes = [10.0] * 61
    quote = {
        "code": "002050", "name": "三花智控", "price": 12.0, "open": 11.9,
        "low": 11.8, "pre_close": 11.9, "change_pct": 0.8, "pe_ratio": 35.0,
    }
    trend = {
        "ma20": 50.0, "ma60": 10.0, "volume_ratio_5d": 1.5, "rsi_6": 50.0,
        "trend_status": "震荡", "signal_score": 50,
    }
    if trend_extra:
        trend.update(trend_extra)
    if chip is None:
        chip = {"cost_90_low": 10.0, "cost_70_low": 9.5, "avg_cost": 9.0,
                "profit_ratio": 0.5}
    return {
        "ok": True, "command": "stock-data",
        "as_of": "2026-12-18T15:00:00+08:00",
        "results": [{
            "code": "002050", "quote": quote, "trend": trend, "chip": chip,
            "history": {
                "code": "002050",
                "data": [
                    {"date": f"2026-01-{i + 1:02d}", "close": c}
                    for i, c in enumerate(closes)
                ],
            },
        }],
    }


def _watch_bundle(code="601689", *, price=66.0, chip=None, disclosure=None,
                  closes=None, ma5=65.0, ma20=64.0, ma60=63.0, vr5=1.1):
    if chip is None:
        chip = {"code": code, "date": "2026-12-18", "profit_ratio": 0.7,
                "avg_cost": price * 0.8, "cost_90_low": price * 0.75,
                "cost_70_low": price * 0.7}
    if disclosure is None:
        disclosure = {"code": code, "window_days": 30, "total": 0, "items": []}
    if closes is None:
        closes = [price] * 70
    rows = [{
        "date": f"2026-{1 + (i // 28):02d}-{1 + (i % 28):02d}",
        "open": c - 0.1, "high": c + 0.2, "low": c - 0.2, "close": c,
        "volume": 1000 + i,
    } for i, c in enumerate(closes)]
    slots = {
        "quote": {"code": code, "name": "测试", "price": price, "open": price - 0.2,
                  "low": price - 0.3, "pre_close": price - 0.1, "volume_ratio": 1.0},
        "history": {"code": code, "data": rows},
        "trend": {"code": code, "ma5": ma5, "ma20": ma20, "ma60": ma60,
                  "volume_ratio_5d": vr5, "rsi_6": 55.0},
        "chip": chip,
        "disclosure": disclosure,
        "sentiment": {"code": code, "signals": {}},
    }
    meta = {
        n: {"status": "ok", "source": "test", "observed_at": "2026-12-18",
            "fetched_at": "2026-12-18T15:00:00+08:00", "retryable": False,
            "recovery": None}
        for n in slots
    }
    if isinstance(chip, dict) and chip.get("error"):
        meta["chip"]["status"] = "failed"
    if isinstance(disclosure, dict) and (disclosure.get("error") or disclosure.get("ok") is False):
        meta["disclosure"]["status"] = "failed"
    return {
        "ok": True, "command": "bundle",
        "as_of": "2026-12-18T15:00:00+08:00",
        "results": [{
            "code": code, "slots": slots, "slot_meta": meta,
            "sufficiency": {"level": "degraded" if any(
                m["status"] != "ok" for m in meta.values()
            ) else "complete", "missing_critical": [], "missing_optional": []},
        }],
    }


@pytest.mark.unit
class RegressionBaselineTestCase(unittest.TestCase):
    # 1 ---------------------------------------------------------------------
    def test_01_fund_519066_bundle_technical_slots_not_applicable(self) -> None:
        with _Handlers():
            res = bundle_service.build_code_bundle("519066", profile="watch")
        self.assertEqual(res["kind"], "fund")
        self.assertTrue(res["slot_meta"])
        for slot, meta in res["slot_meta"].items():
            self.assertEqual(meta["status"], "not_applicable", slot)
        for slot in ("history", "trend", "chip", "disclosure", "sentiment"):
            self.assertIn(slot, res["slot_meta"])

    # 2 ---------------------------------------------------------------------
    def test_02_us_aapl_earnings_and_deep_use_funda_not_cn_disclosure(self) -> None:
        with _Handlers():
            earnings = bundle_service.build_code_bundle("AAPL", profile="earnings")
        self.assertEqual(earnings["market"], "us")
        self.assertEqual(earnings["slot_meta"]["funda"]["status"], "ok")
        self.assertEqual(earnings["slot_meta"]["disclosure"]["status"], "not_applicable")

        with _Handlers():
            deep = bundle_service.build_code_bundle("AAPL", profile="deep")
        self.assertEqual(deep["slot_meta"]["funda"]["status"], "ok")
        self.assertEqual(deep["slot_meta"]["disclosure"]["status"], "not_applicable")

    # 3 ---------------------------------------------------------------------
    def test_03_snapshot_only_quote_and_trend_no_quality_valuation_deep(self) -> None:
        with _Handlers():
            res = bundle_service.build_code_bundle("600519", profile="snapshot")
        self.assertEqual(set(res["slots"]), {"quote", "trend"})
        for forbidden in ("quality_screen", "valuation", "estimates",
                          "earnings", "disclosure", "funda", "history"):
            self.assertNotIn(forbidden, res["slots"])
        self.assertEqual(res["profile"], "snapshot")

    # 4 ---------------------------------------------------------------------
    def test_04_capabilities_and_describe_mark_intel_high_off_by_default(self) -> None:
        from ai_cli import capabilities
        caps = capabilities.get_capabilities()
        stock = next(c for c in caps["commands"] if c["name"] == "stock-data")
        self.assertEqual(stock["cost_flags"]["--intel"], "high")

        desc = capabilities.describe_command("stock-data")
        self.assertEqual(desc["cost_flags"]["--intel"], "high")
        intel_param = next(p for p in desc["parameters"] if p["name"] == "intel")
        self.assertIs(intel_param["default"], False)
        self.assertIn("--intel", intel_param["flags"])

    # 5 ---------------------------------------------------------------------
    def test_05_chip_failure_unknown_never_hardcoded_43_8(self) -> None:
        rule = WR.load_rule(RULE_002050)
        wr_ev = WR.evaluate_watch_rules(
            rule, _watch_bundle("002050", price=12.0, chip={"error": "down"}),
            as_of_date="2026-12-18",
        )
        self.assertEqual(wr_ev["trigger_states"]["T1"], "UNKNOWN")
        self.assertEqual(wr_ev["trigger_states"]["INV"], "UNKNOWN")
        self.assertIsNone(wr_ev["levels"]["floor"])
        self.assertTrue(wr_ev["degraded"])
        self.assertTrue(wr_ev["needs_agent_review"])

        w_ev = W.evaluate_watch(_legacy_stock(chip={"error": "down"}), _SENT, _DISC_OK_EMPTY)
        self.assertEqual(w_ev["triggers"]["T1"]["state"], "UNKNOWN")
        self.assertEqual(w_ev["triggers"]["INV"]["state"], "UNKNOWN")
        blob = (
            json.dumps(wr_ev, ensure_ascii=False, default=str)
            + json.dumps(w_ev, ensure_ascii=False, default=str)
            + W.render_report(w_ev)
        )
        self.assertNotIn("43.8", blob)

    # 6 ---------------------------------------------------------------------
    def test_06_disclosure_failure_unknown_no_no_reduction(self) -> None:
        failed = [
            {"ok": False, "result": None,
             "errors": [{"code": "DISCLOSURE_FAILED", "message": "upstream 500"}]},
            {"_error": "timeout"},
            {"ok": True, "result": {"error": "akshare down"}},
        ]
        for disc in failed:
            ev = W.evaluate_watch(_legacy_stock(), _SENT, disc)
            self.assertEqual(ev["triggers"]["T4"]["state"], "UNKNOWN")
            self.assertEqual(ev["disclosure"]["status"], "failed")
            report = W.render_report(ev)
            self.assertIn("UNKNOWN", report)
            self.assertNotIn("无减持", report)
            self.assertNotIn("无新增减持", report)

            wr_ev = WR.evaluate_watch_rules(
                WR.load_rule(RULE_601689),
                _watch_bundle("601689", price=66.0, disclosure=disc),
                as_of_date="2026-12-18",
            )
            self.assertEqual(wr_ev["fundamental_triggers"]["state"], "UNKNOWN")
            self.assertTrue(wr_ev["needs_agent_review"])
            blob = json.dumps(
                {k: v for k, v in wr_ev.items() if k != "thesis_baseline"},
                ensure_ascii=False, default=str,
            )
            self.assertNotIn("无减持", blob)
            self.assertIn("公告拉取失败", wr_ev["fundamental_triggers"]["reason"])

    # 7 ---------------------------------------------------------------------
    def test_07_negative_cross_validate_positive_spread_and_ok_false(self) -> None:
        res = R.cross_validate("fcf", {"交易所": -100, "Yahoo": -103})
        self.assertFalse(res["ok"])
        self.assertAlmostEqual(res["spread_pct"], 3.0 / 103.0 * 100, places=6)
        self.assertGreater(res["spread_pct"], 0.0)
        self.assertEqual(res["tier"], "warn")
        for src in res["sources"].values():
            if src.get("deviation_pct") is not None:
                self.assertGreater(src["deviation_pct"], 0.0)
        self.assertFalse(res["ok"])

    # 8 ---------------------------------------------------------------------
    def test_08_single_day_reclaim_ma60_does_not_pass_two_day_rule(self) -> None:
        closes = [10.0] * 60 + [11.0]
        w_ev = W.evaluate_watch(_legacy_stock(closes=closes), _SENT, _DISC_OK_EMPTY)
        self.assertNotEqual(w_ev["triggers"]["T2"]["state"], "PASS")
        self.assertEqual(w_ev["triggers"]["T2"]["state"], "PENDING")

        wr_ev = WR.evaluate_watch_rules(
            WR.load_rule(RULE_002050),
            _watch_bundle(
                "002050", price=11.0, closes=closes, ma5=10.5, ma20=50.0,
                ma60=10.0, vr5=1.5,
                chip={"cost_90_low": 9.0, "cost_70_low": 8.0, "avg_cost": 8.5},
            ),
            as_of_date="2026-12-18",
        )
        self.assertEqual(wr_ev["trigger_states"]["T2"], "PENDING")
        self.assertNotEqual(wr_ev["trigger_states"]["T2"], "TRIGGERED")

    # 9 ---------------------------------------------------------------------
    def test_09_clarification_announcement_pending_verify_never_confirms(self) -> None:
        disc = {
            "ok": True, "result": {
                "items": [{
                    "date": "2026-12-17",
                    "title": "关于机器人业务市场传闻的澄清公告",
                    "type": "澄清公告", "url": "http://example/x.pdf",
                }],
                "total": 1,
            },
        }
        w_ev = W.evaluate_watch(_legacy_stock(), _SENT, disc)
        self.assertEqual(w_ev["triggers"]["T4"]["state"], "PENDING_VERIFY")
        self.assertTrue(w_ev["disclosure"]["negated_hits"])
        self.assertNotIn("可直接介入", w_ev["action"])

        wr_ev = WR.evaluate_watch_rules(
            WR.load_rule(RULE_601689),
            _watch_bundle("601689", price=66.0, disclosure=disc),
            as_of_date="2026-12-18",
        )
        fund = wr_ev["fundamental_triggers"]
        self.assertEqual(fund["state"], "PENDING_VERIFY")
        self.assertFalse(fund["auto_confirms_fundamentals"])
        self.assertTrue(fund["negation_hits"])
        self.assertTrue(wr_ev["needs_agent_review"])
        self.assertNotIn("确认订单", wr_ev["action"])

    # 10 --------------------------------------------------------------------
    def test_10_pulse_bundle_includes_benchmark_slot(self) -> None:
        with _Handlers():
            res = bundle_service.build_code_bundle("600519", profile="pulse")
        self.assertIn("benchmark", res["slots"])
        self.assertIn("benchmark", res["slot_meta"])
        self.assertEqual(res["slot_meta"]["benchmark"]["status"], "ok")
        self.assertTrue(res["slots"]["benchmark"].get("indices"))

    # 11 --------------------------------------------------------------------
    def test_11_history_loader_target_date_network_fallback_zero_leakage(self) -> None:
        dates = pd.date_range("2026-05-01", "2026-07-01", freq="D")
        df = pd.DataFrame({
            "date": dates.strftime("%Y-%m-%d"),
            "open": 10.0, "high": 11.0, "low": 9.0, "close": 10.5,
            "volume": 1000,
        })

        class _FakeManager:
            def get_daily_data(self, code, days=60):
                return df.copy(), "fake_net"

        with patch("src.storage.get_db", side_effect=RuntimeError("db unavailable")), \
                patch.object(HL, "_get_fetcher_manager", return_value=_FakeManager()):
            out, source = HL.load_history_df(
                "600519", days=60, target_date=date(2026, 6, 1),
            )
        self.assertIsNotNone(out)
        self.assertEqual(source, "fake_net")
        self.assertFalse(out.empty)
        max_date = pd.to_datetime(out["date"]).max().date()
        self.assertLessEqual(max_date, date(2026, 6, 1))
        leaked = out[pd.to_datetime(out["date"]).dt.date > date(2026, 6, 1)]
        self.assertEqual(len(leaked), 0)
        expected = int((dates.date <= date(2026, 6, 1)).sum())
        self.assertEqual(len(out), expected)

        # Frame without an identifiable date column fails closed (empty).
        no_date = pd.DataFrame({"open": [1.0], "close": [1.0]})
        class _NoDateManager:
            def get_daily_data(self, code, days=60):
                return no_date.copy(), "fake_net"

        with patch("src.storage.get_db", side_effect=RuntimeError("db unavailable")), \
                patch.object(HL, "_get_fetcher_manager", return_value=_NoDateManager()):
            out2, source2 = HL.load_history_df(
                "600519", days=60, target_date=date(2026, 6, 1),
            )
        self.assertIsNone(out2)
        self.assertEqual(source2, "none")

    # 12 --------------------------------------------------------------------
    def test_12_audit_extract_load_bearing_seed_and_thesis_drift(self) -> None:
        md = (
            "# 报告\n\n"
            "| 指标 | 数值 |\n|---|---|\n"
            "| 营业收入 | 518 万元 |\n"
            "| 目标价 | 33.5 元/股 |\n"
            "| 其他费用 | 4.5 万元 |\n"
            "| 一般项 | 8.8% |\n"
            "| 其他 | 12.3 元 |\n"
        )
        ex1 = R.audit_report_extract(md)
        ex2 = R.audit_report_extract(md)
        self.assertTrue(ex1["load_bearing"])
        self.assertEqual(ex1["seed"], ex2["seed"])
        self.assertEqual(
            [(i["id"], i["selected"]) for i in ex1["general_sample"]],
            [(i["id"], i["selected"]) for i in ex2["general_sample"]],
        )
        lb_raw = " ".join(i["raw"] for i in ex1["load_bearing"])
        self.assertIn("万元", lb_raw)
        self.assertIn("元/股", lb_raw)
        for label in ("营业收入", "目标价"):
            matched = [i for i in ex1["load_bearing"] if label in i["label"]]
            self.assertTrue(matched, label)
            self.assertTrue(all(i["selected"] for i in matched))
        # Load-bearing numbers are never dropped even at tiny ratio.
        ex_tiny = R.audit_report_extract(md, ratio=0.01)
        self.assertEqual(
            {i["id"] for i in ex1["load_bearing"]},
            {i["id"] for i in ex_tiny["load_bearing"]},
        )

        rule = copy.deepcopy(WR.load_rule(RULE_601689))
        rule["hypotheses"][0]["next_review_date"] = "2026-01-01"
        ev = WR.evaluate_watch_rules(
            rule, _watch_bundle("601689", price=66.0), as_of_date="2026-12-18",
        )
        h1 = next(h for h in ev["hypotheses"] if h["id"] == "H1")
        self.assertTrue(h1["overdue"])
        self.assertEqual(h1["state"], "overdue")
        self.assertTrue(ev["needs_agent_review"])

        quiet_rule = WR.load_rule(RULE_601689)
        reworded = copy.deepcopy(quiet_rule)
        reworded["hypotheses"][0]["statement"] = (
            "机器人执行器进入量产并放量，季度收入从千万级跃升至亿级"
        )
        reworded["triggers"]["price_triggers"][0]["label"] = "T1 试仓档"
        bundle = _watch_bundle("601689", price=66.0)
        ev_a = WR.evaluate_watch_rules(quiet_rule, bundle, as_of_date="2026-12-18")
        ev_b = WR.evaluate_watch_rules(reworded, bundle, as_of_date="2026-12-18")
        self.assertEqual(ev_a["fundamental_triggers"]["state"], "NOT_TRIGGERED")
        self.assertEqual(ev_b["fundamental_triggers"]["state"], "NOT_TRIGGERED")
        self.assertEqual(ev_a["trigger_states"], ev_b["trigger_states"])
        self.assertFalse(ev_a["needs_agent_review"])
        self.assertFalse(ev_b["needs_agent_review"])

    def test_13_quality_yf_exact_row_match_and_period_alignment(self):
        """#13 Reconciled Cost Of Revenue before Operating Revenue + NaN must not distort margins."""
        from src.agent.tools.quality_tools import _extract_yf_financials

        inc = pd.DataFrame(
            {
                "2025-12-31": [200.0, 800.0, 400.0, 1000.0],
                "2024-12-31": [150.0, 600.0, 300.0, float("nan")],
                "2023-12-31": [100.0, 350.0, 150.0, 500.0],
            },
            index=[
                "Reconciled Cost Of Revenue",
                "Gross Profit",
                "Net Income",
                "Operating Revenue",
            ],
        )
        cf = pd.DataFrame(
            {
                "2025-12-31": [500.0, -50.0],
                "2024-12-31": [350.0, float("nan")],
                "2023-12-31": [200.0, -20.0],
            },
            index=["Operating Cash Flow", "Capital Expenditure"],
        )
        bs = pd.DataFrame(
            {
                "2025-12-31": [1000.0, 300.0],
                "2023-12-31": [800.0, 330.0],
            },
            index=["Stockholders Equity", "Ordinary Shares Number"],
        )
        fin = _extract_yf_financials(inc, cf, bs, info={"sector": "Technology"})
        # 2025: 800/1000=80%, 2023: 350/500=70% (2024 skipped due to NaN revenue, NOT shifted)
        self.assertEqual([round(x, 2) for x in fin["gross_margin_series"]], [80.0, 70.0])
        self.assertEqual([round(x, 2) for x in fin["net_margin_series"]], [40.0, 30.0])
        self.assertEqual(fin["fcf_series"], [450.0, 180.0])

    def test_14_bundle_empty_valuation_methods_marks_missing_and_degraded(self):
        """#14 Empty DCF scenarios + info-only relative/sotp must degrade sufficiency."""
        empty_val = {
            "code": "APP",
            "market": "us",
            "as_of": "2026-12-18",
            "current_price": 450.08,
            "methods": {
                "dcf": {"inputs": {}, "scenarios": {}},
                "relative": {"info": "insufficient peer/consensus inputs"},
                "sotp": {"info": "SOTP not applicable"},
            },
        }
        self.assertEqual(bundle_service._detect_status("valuation", empty_val), "missing")
        with ExitStack() as stack:
            stack.enter_context(
                patch(
                    "src.agent.tools.data_tools._handle_get_realtime_quote",
                    return_value={"code": "APP", "name": "AppLovin", "price": 450.08},
                )
            )
            stack.enter_context(
                patch(
                    "src.agent.tools.quality_tools.screen_quality",
                    return_value={"code": "APP", "confidence": "B", "metrics": {}},
                )
            )
            stack.enter_context(
                patch(
                    "src.agent.tools.valuation_tools._handle_get_valuation",
                    return_value=empty_val,
                )
            )
            res = bundle_service.shape_code_result(
                bundle_service.build_code_bundle("APP", "screen"), "evidence"
            )
        self.assertEqual(res["slot_meta"]["valuation"]["status"], "missing")
        self.assertEqual(res["sufficiency"]["level"], "degraded")
        self.assertIn("valuation", res["sufficiency"]["missing_critical"])

        # Real 3-scenario DCF must survive evidence & summary shaping intact (not trimmed to {}).
        real_val = {
            "code": "APP",
            "market": "us",
            "as_of": "2026-12-18",
            "current_price": 450.08,
            "methods": {
                "dcf": {
                    "inputs": {"fcf_ttm": 3.72e9, "shares_outstanding": 3.01e8},
                    "scenarios": {
                        "bear": {"per_share": 150.85, "growth_5y_used": 0.03, "wacc_used": 0.11},
                        "base": {"per_share": 244.78, "growth_5y_used": 0.08, "wacc_used": 0.09},
                        "bull": {"per_share": 441.10, "growth_5y_used": 0.13, "wacc_used": 0.07},
                    },
                    "rubric": "verbose rubric omitted in evidence",
                },
                "relative": {"info": "insufficient peer inputs"},
            },
        }
        shaped_ev = bundle_service._shape_slot("valuation", real_val, "evidence")
        self.assertEqual(shaped_ev["methods"]["dcf"]["scenarios"]["base"]["per_share"], 244.78)
        self.assertEqual(shaped_ev["methods"]["dcf"]["inputs"]["fcf_ttm"], 3.72e9)
        shaped_sum = bundle_service._shape_slot("valuation", real_val, "summary")
        self.assertEqual(shaped_sum["methods"]["dcf"]["scenarios"]["bull"]["per_share"], 441.10)


if __name__ == "__main__":
    unittest.main()
