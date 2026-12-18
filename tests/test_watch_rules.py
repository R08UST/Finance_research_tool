# -*- coding: utf-8 -*-
"""Tests for ``src.services.watch_rules`` + sample YAML rules + tools."""

from __future__ import annotations

import copy
import io
import json
import tempfile
import unittest
from contextlib import redirect_stdout
from datetime import date, timedelta
from pathlib import Path

import pytest

from src.services import watch_rules as WR
from tools import research_index as RI
from tools import run_watch_rule as RWR

ROOT = Path(__file__).resolve().parents[1]
RULE_601689 = ROOT / "watchlist" / "rules" / "601689_拓普集团.yaml"
RULE_002050 = ROOT / "watchlist" / "rules" / "002050_三花智控.yaml"


def _rows_from_closes(closes, start: date = date(2026, 6, 1), lows=None):
    rows = []
    for i, c in enumerate(closes):
        d = start + timedelta(days=i)
        low = lows[i] if lows is not None else (c - 0.2)
        rows.append({
            "date": d.isoformat(), "open": c - 0.1, "high": c + 0.2,
            "low": low, "close": float(c), "volume": 1000 + i,
        })
    return rows


def _bundle(
    code: str,
    *,
    price: float = 66.0,
    open_: float | None = None,
    low: float | None = None,
    ma5: float = 65.0,
    ma20: float = 64.0,
    ma60: float = 63.0,
    vr5: float = 1.1,
    rsi6: float = 55.0,
    chip: dict | None = None,
    disclosure: dict | None = None,
    history: dict | None = None,
    slot_meta: dict | None = None,
    as_of: str = "2026-12-18T15:00:00+08:00",
    **_extra,
) -> dict:
    if chip is None:
        chip = {
            "code": code, "date": "2026-12-18", "profit_ratio": 0.7,
            "avg_cost": price * 0.8, "cost_90_low": price * 0.75,
            "cost_70_low": price * 0.7, "concentration_90": 0.1,
        }
    if disclosure is None:
        disclosure = {"code": code, "window_days": 30, "total": 0, "items": []}
    if history is None:
        closes = [price] * 70
        history = {"code": code, "data": _rows_from_closes(closes)}
    if open_ is None:
        open_ = price - 0.2
    if low is None:
        low = price - 0.3
    slots = {
        "quote": {
            "code": code, "name": "测试", "price": price, "open": open_,
            "low": low, "pre_close": price - 0.1, "change_pct": 0.5,
            "volume_ratio": 1.0,
        },
        "history": history,
        "trend": {
            "code": code, "ma5": ma5, "ma10": ma5 - 0.5, "ma20": ma20,
            "ma60": ma60, "volume_ratio_5d": vr5, "rsi_6": rsi6,
            "trend_status": "震荡", "signal_score": 50,
        },
        "chip": chip,
        "disclosure": disclosure,
        "sentiment": {"code": code, "signals": {}},
    }
    meta = {
        name: {
            "status": "ok", "source": "test", "observed_at": "2026-12-18",
            "fetched_at": as_of, "retryable": False, "recovery": None,
        }
        for name in slots
    }
    for k, v in (slot_meta or {}).items():
        meta[k] = {**meta.get(k, {}), **v}
    return {
        "ok": True,
        "command": "bundle",
        "as_of": as_of,
        "results": [{
            "code": code,
            "slots": slots,
            "slot_meta": meta,
            "sufficiency": {"level": "complete", "missing_critical": [],
                            "missing_optional": []},
        }],
    }


def _eval_601689(bundle: dict, rule: dict | None = None, **kwargs):
    rd = rule or WR.load_rule(RULE_601689)
    return WR.evaluate_watch_rules(rd, bundle, **kwargs)


@pytest.mark.unit
class SampleRuleFilesTestCase(unittest.TestCase):
    def test_601689_rule_schema_and_levels(self) -> None:
        rule = WR.load_rule(RULE_601689)
        self.assertEqual(rule["code"], "601689")
        self.assertEqual(rule["name"], "拓普集团")
        self.assertLessEqual(len(rule["thesis_baseline"]["core_thesis"]), 200)
        self.assertIn("54.5", rule["thesis_baseline"]["core_thesis"])
        self.assertTrue(any(
            "54.5" in line for line in rule["thesis_baseline"]["red_lines"]
        ))
        ids = [h["id"] for h in rule["hypotheses"]]
        self.assertEqual(ids, ["H1", "H2", "H3", "H4", "H5"])
        for h in rule["hypotheses"]:
            for key in ("statement", "evidence_needed", "check_cadence",
                        "next_review_date", "falsification_condition", "status"):
                self.assertTrue(h.get(key), f"{h['id']} missing {key}")
        tids = [t["id"] for t in rule["triggers"]["price_triggers"]]
        self.assertEqual(tids, ["T1", "T2", "T3"])
        self.assertEqual(rule["triggers"]["invalidation"]["id"], "INV")
        self.assertEqual(
            rule["triggers"]["fundamental_triggers"]["announcement_window_days"], 30,
        )
        self.assertIn("disclosure", rule["triggers"]["quality_checks"]["critical_slots"])
        statement_blob = " ".join(h["statement"] for h in rule["hypotheses"])
        for kw in ("执行器", "泰国", "现金流", "H 股", "估值"):
            self.assertIn(kw, statement_blob)
        inv_params = rule["triggers"]["invalidation"]["params"]
        self.assertEqual(inv_params["threshold"], 54.5)

    def test_002050_rule_schema(self) -> None:
        rule = WR.load_rule(RULE_002050)
        self.assertEqual(rule["code"], "002050")
        self.assertEqual(rule["name"], "三花智控")
        ids = [h["id"] for h in rule["hypotheses"]]
        self.assertEqual(ids, ["H1", "H2", "H3"])
        self.assertEqual(
            [t["id"] for t in rule["triggers"]["price_triggers"]],
            ["T1", "T2", "T3"],
        )
        self.assertEqual(rule["triggers"]["invalidation"]["id"], "INV")

    def test_validate_rejects_core_thesis_over_200(self) -> None:
        rule = WR.load_rule(RULE_601689)
        bad = copy.deepcopy(rule)
        bad["thesis_baseline"]["core_thesis"] = "长" * 201
        with self.assertRaises(ValueError):
            WR.validate_rule_doc(bad)


@pytest.mark.unit
class EvaluateWatchRulesTestCase(unittest.TestCase):
    def test_quiet_day_needs_no_agent_review(self) -> None:
        ev = _eval_601689(_bundle("601689", price=66.0))
        self.assertEqual(ev["trigger_states"]["T1"], "NOT_TRIGGERED")
        self.assertEqual(ev["trigger_states"]["T2"], "NOT_TRIGGERED")
        self.assertEqual(ev["trigger_states"]["T3"], "NOT_TRIGGERED")
        self.assertEqual(ev["trigger_states"]["INV"], "NOT_TRIGGERED")
        self.assertEqual(ev["fundamental_triggers"]["state"], "NOT_TRIGGERED")
        self.assertEqual(ev["quality_checks"]["status"], "OK")
        self.assertFalse(ev["degraded"])
        self.assertFalse(ev["needs_agent_review"])
        self.assertEqual(ev["review_reasons"], [])

    def test_t1_trigger_marks_review_needed(self) -> None:
        # T1: band 60-64, close > MA5, no new low in 5d.
        closes = [62.0] * 70
        lows = [61.0] * 70
        bundle = _bundle(
            "601689", price=62.0, open_=61.6, low=61.4, ma5=61.5,
            ma20=60.0, ma60=55.0, history={
                "code": "601689", "data": _rows_from_closes(closes, lows=lows),
            },
            chip={"cost_90_low": 50.0, "cost_70_low": 48.0, "avg_cost": 52.0},
        )
        ev = _eval_601689(bundle)
        self.assertEqual(ev["trigger_states"]["T1"], "TRIGGERED")
        self.assertTrue(ev["needs_agent_review"])
        self.assertTrue(any("T1" in r for r in ev["review_reasons"]))
        self.assertIn("T1", ev["action"])

    def test_pending_band_is_not_triggered_and_no_review(self) -> None:
        bundle = _bundle(
            "601689", price=58.0, ma5=60.0, ma20=60.0, ma60=56.0, vr5=0.85,
            chip={"cost_90_low": 50.0, "cost_70_low": 48.0, "avg_cost": 52.0},
        )
        ev = _eval_601689(bundle)
        self.assertEqual(ev["trigger_states"]["T2"], "PENDING")
        self.assertEqual(ev["trigger_states"]["T1"], "NOT_TRIGGERED")
        self.assertFalse(ev["needs_agent_review"])

    def test_invalidation_trigger(self) -> None:
        bundle = _bundle("601689", price=54.0, ma5=55.0, ma20=56.0, ma60=58.0)
        ev = _eval_601689(bundle)
        self.assertEqual(ev["trigger_states"]["INV"], "TRIGGERED")
        self.assertTrue(ev["needs_agent_review"])
        self.assertTrue(any("invalidation" in r for r in ev["review_reasons"]))
        self.assertIn("失效", ev["action"])

    def test_chip_failure_unknown_never_hardcoded_43_8(self) -> None:
        rule = WR.load_rule(RULE_002050)
        bundle = _bundle(
            "002050", price=12.0, ma5=12.2, ma20=50.0, ma60=10.0, vr5=1.5,
            chip={"error": "eastmoney down"},
            slot_meta={"chip": {"status": "failed"}},
        )
        ev = WR.evaluate_watch_rules(rule, bundle, as_of_date="2026-12-18")
        self.assertEqual(ev["trigger_states"]["T1"], "UNKNOWN")
        self.assertEqual(ev["trigger_states"]["INV"], "UNKNOWN")
        self.assertEqual(ev["quality_checks"]["slots"]["chip"]["status"], "UNKNOWN")
        self.assertTrue(ev["degraded"])
        self.assertTrue(ev["needs_agent_review"])
        self.assertTrue(any("chip" in r and "UNKNOWN" in r for r in ev["review_reasons"]))
        blob = json.dumps(ev, ensure_ascii=False)
        self.assertNotIn("43.8", blob)
        self.assertIsNone(ev["levels"]["floor"])

    def test_chip_cache_fallback_is_marked_ok_cache(self) -> None:
        rule = WR.load_rule(RULE_002050)
        bundle = _bundle(
            "002050", price=11.0, chip={"error": "down"},
            slot_meta={"chip": {"status": "failed"}},
        )
        cache = {"cost_90_low": 10.0, "cost_70_low": 9.5, "avg_cost": 9.0,
                 "date": "2026-12-08"}
        ev = WR.evaluate_watch_rules(rule, bundle, chip_cache=cache)
        self.assertEqual(ev["chip"]["source"], "cache")
        self.assertEqual(ev["chip"]["stale_date"], "2026-12-08")
        self.assertIsNotNone(ev["levels"]["floor"])
        self.assertEqual(ev["quality_checks"]["slots"]["chip"]["status"], "OK_CACHE")
        self.assertNotIn("chip", ev["quality_checks"]["degraded_slots"])

    def test_disclosure_failure_is_unknown_not_no_reduction(self) -> None:
        for disc in (
            {"error": "timeout"},
            {"ok": False, "result": None,
             "errors": [{"code": "DISCLOSURE_FAILED", "message": "x"}]},
            {"ok": True, "result": {"error": "akshare down"}},
        ):
            bundle = _bundle(
                "601689", price=66.0, disclosure=disc,
                slot_meta={"disclosure": {"status": "failed"}},
            )
            ev = _eval_601689(bundle)
            self.assertEqual(ev["fundamental_triggers"]["state"], "UNKNOWN")
            self.assertEqual(
                ev["quality_checks"]["slots"]["disclosure"]["status"], "UNKNOWN",
            )
            self.assertTrue(ev["needs_agent_review"])
            # Exclude the rule's own baseline prose (which says "不得假定无减持");
            # the evaluated fundamental/action output must never claim "无减持".
            blob = json.dumps(
                {k: v for k, v in ev.items() if k != "thesis_baseline"},
                ensure_ascii=False,
            )
            self.assertNotIn("无减持", blob)
            self.assertIn("公告拉取失败", ev["fundamental_triggers"]["reason"])

    def test_clarification_title_pending_verify_never_confirms_orders(self) -> None:
        disc = {
            "code": "601689", "window_days": 30, "total": 1,
            "items": [{
                "date": "2026-12-17",
                "title": "关于机器人业务市场传闻的澄清公告",
                "type": "澄清公告", "url": "http://example/x.pdf",
            }],
        }
        ev = _eval_601689(_bundle("601689", price=66.0, disclosure=disc))
        fund = ev["fundamental_triggers"]
        self.assertEqual(fund["state"], "PENDING_VERIFY")
        self.assertFalse(fund["auto_confirms_fundamentals"])
        self.assertTrue(fund["negation_hits"])
        self.assertTrue(any("澄清" in (h.get("title") or "") for h in fund["hits"]))
        self.assertTrue(ev["needs_agent_review"])
        self.assertTrue(any("PENDING_VERIFY" in r for r in ev["review_reasons"]))
        action = ev["action"]
        self.assertIn("待核查", action)
        self.assertNotIn("确认订单", action)
        self.assertNotIn("基本面催化出现", action)

    def test_overdue_hypothesis_marked_and_reviewed(self) -> None:
        rule = copy.deepcopy(WR.load_rule(RULE_601689))
        rule["hypotheses"][0]["next_review_date"] = "2026-01-01"
        ev = _eval_601689(
            _bundle("601689", price=66.0), rule=rule, as_of_date="2026-12-18",
        )
        h1 = next(h for h in ev["hypotheses"] if h["id"] == "H1")
        self.assertTrue(h1["overdue"])
        self.assertEqual(h1["state"], "overdue")
        self.assertGreater(h1["days_overdue"], 0)
        self.assertIn("H1", ev["overdue_hypotheses"])
        self.assertTrue(ev["needs_agent_review"])
        self.assertTrue(any("H1" in r and "逾期" in r for r in ev["review_reasons"]))

    def test_challenged_hypothesis_marks_review(self) -> None:
        rule = copy.deepcopy(WR.load_rule(RULE_601689))
        rule["hypotheses"][1]["status"] = "challenged"
        ev = _eval_601689(
            _bundle("601689", price=66.0), rule=rule, as_of_date="2026-12-18",
        )
        h2 = next(h for h in ev["hypotheses"] if h["id"] == "H2")
        self.assertTrue(h2["challenged"])
        self.assertEqual(h2["state"], "challenged")
        self.assertIn("H2", ev["challenged_hypotheses"])
        self.assertTrue(ev["needs_agent_review"])

    def test_ma60_two_day_confirmation_requires_two_days(self) -> None:
        rule = WR.load_rule(RULE_002050)
        one_day = _bundle(
            "002050", price=11.0, ma5=10.5, ma20=50.0, ma60=10.0, vr5=1.5,
            history={"code": "002050", "data": _rows_from_closes([10.0] * 60 + [11.0])},
            chip={"cost_90_low": 9.0, "avg_cost": 8.5, "cost_70_low": 8.0},
        )
        ev1 = WR.evaluate_watch_rules(rule, one_day, as_of_date="2026-12-18")
        self.assertEqual(ev1["trigger_states"]["T2"], "PENDING")
        t2 = next(r for r in ev1["price_triggers"] if r["id"] == "T2")
        self.assertIn("仅最近1日", t2["reason"] or "")

        two_day = _bundle(
            "002050", price=12.0, ma5=11.0, ma20=50.0, ma60=10.0, vr5=1.5,
            history={"code": "002050", "data": _rows_from_closes([10.0] * 59 + [11.0, 12.0])},
            chip={"cost_90_low": 9.0, "avg_cost": 8.5, "cost_70_low": 8.0},
        )
        ev2 = WR.evaluate_watch_rules(rule, two_day, as_of_date="2026-12-18")
        self.assertEqual(ev2["trigger_states"]["T2"], "TRIGGERED")

    def test_pure_wording_change_does_not_change_evaluation(self) -> None:
        base_rule = WR.load_rule(RULE_601689)
        reworded = copy.deepcopy(base_rule)
        reworded["thesis_baseline"]["core_thesis"] = (
            "汽车零部件主业提供稳定现金流，机器人执行器的放量是长期期权；"
            "主题估值消化期，等执行器实质订单或技术右侧确认再考虑，收盘跌破 54.5 离场。"
        )
        reworded["triggers"]["price_triggers"][0]["label"] = "T1（措辞调整）"
        reworded["hypotheses"][0]["statement"] = (
            "机器人执行器获得定点并量产，季度收入从千万级跃升至亿级"
        )
        bundle = _bundle("601689", price=66.0)
        ev_a = _eval_601689(bundle, rule=base_rule)
        ev_b = _eval_601689(bundle, rule=reworded)
        self.assertEqual(ev_a["trigger_states"], ev_b["trigger_states"])
        self.assertEqual(
            ev_a["fundamental_triggers"]["state"],
            ev_b["fundamental_triggers"]["state"],
        )
        self.assertEqual(ev_b["fundamental_triggers"]["state"], "NOT_TRIGGERED")
        self.assertEqual(ev_a["needs_agent_review"], ev_b["needs_agent_review"])
        self.assertFalse(ev_a["needs_agent_review"])


@pytest.mark.unit
class RunWatchRuleCliTestCase(unittest.TestCase):
    def _write_bundle(self, td: str, bundle: dict) -> str:
        p = Path(td) / "bundle.json"
        p.write_text(json.dumps(bundle, ensure_ascii=False), encoding="utf-8")
        return str(p)

    def test_exit_codes_quiet_vs_review(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            quiet = self._write_bundle(td, _bundle("601689", price=66.0))
            out = io.StringIO()
            with redirect_stdout(out):
                rc = RWR.main(["--rule", str(RULE_601689), "--bundle", quiet, "--json"])
            self.assertEqual(rc, 0)
            payload = json.loads(out.getvalue().strip())
            self.assertFalse(payload["needs_agent_review"])
            self.assertEqual(payload["code"], "601689")

        with tempfile.TemporaryDirectory() as td:
            inv = self._write_bundle(td, _bundle("601689", price=54.0))
            out = io.StringIO()
            with redirect_stdout(out):
                rc = RWR.main(["--rule", str(RULE_601689), "--bundle", inv])
            self.assertEqual(rc, 10)
            brief = out.getvalue()
            self.assertIn("规则盯盘简报", brief)
            self.assertIn("TRIGGERED", brief)
            self.assertIn("54.5", brief)

    def test_bad_rule_or_bundle_exits_2(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            bad_rule = Path(td) / "bad.yaml"
            bad_rule.write_text("code: x\n", encoding="utf-8")
            rc = RWR.main(["--rule", str(bad_rule), "--bundle", "whatever.json"])
            self.assertEqual(rc, 2)
            rc2 = RWR.main([
                "--rule", str(RULE_601689), "--bundle",
                str(Path(td) / "missing_bundle.json"),
            ])
            self.assertEqual(rc2, 2)


@pytest.mark.unit
class ResearchIndexTestCase(unittest.TestCase):
    def test_build_index_rules_reports_and_overdue(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            rules = tmp / "rules"
            reports = tmp / "reports"
            research = tmp / "research_reports"
            rules.mkdir()
            reports.mkdir()
            research.mkdir()
            (rules / RULE_601689.name).write_text(
                RULE_601689.read_text(encoding="utf-8"), encoding="utf-8",
            )
            (reports / "601689_2026-12-17.md").write_text("a", encoding="utf-8")
            (reports / "601689_2026-12-18.md").write_text("b", encoding="utf-8")
            (research / "002050_2026-11-01.md").write_text("c", encoding="utf-8")

            idx = RI.build_index(
                rules_dir=rules, report_dirs=[reports, research],
                as_of=date(2026, 12, 18),
            )
            self.assertTrue(idx["ok"])
            entry = idx["by_code"]["601689"]
            self.assertEqual(entry["thesis_version"], 1)
            self.assertEqual(entry["hypothesis_total"], 5)
            self.assertEqual(entry["active_hypotheses"], 5)
            self.assertEqual(entry["overdue_hypotheses"], 0)
            self.assertEqual(entry["latest_report_date"], "2026-12-18")
            self.assertEqual(entry["report_count"], 2)
            other = idx["by_code"]["002050"]
            self.assertIsNone(other["rule_file"])
            self.assertEqual(other["latest_report_date"], "2026-11-01")

            idx_late = RI.build_index(
                rules_dir=rules, report_dirs=[reports, research],
                as_of=date(2027, 4, 1),
            )
            self.assertEqual(idx_late["by_code"]["601689"]["overdue_hypotheses"], 5)

    def test_live_research_index_cli_default_json(self) -> None:
        out = io.StringIO()
        with redirect_stdout(out):
            rc = RI.main([])
        self.assertEqual(rc, 0)
        payload = json.loads(out.getvalue().strip())
        self.assertTrue(payload["ok"])
        self.assertIn("601689", payload["by_code"])
        self.assertIn("002050", payload["by_code"])


if __name__ == "__main__":
    unittest.main()
