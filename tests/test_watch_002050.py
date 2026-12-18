# -*- coding: utf-8 -*-
"""Unit tests for tools/watch_002050.py pure evaluation logic."""

from __future__ import annotations

import json
import unittest

import pytest

from tools import watch_002050 as W


def _history(closes, start_day=1):
    return {
        "code": "002050",
        "data": [
            {"date": f"2026-01-{i + 1:02d}", "close": c}
            for i, c in enumerate(closes)
        ],
    }


def _stock(closes=None, chip=None, trend_extra=None, quote_extra=None):
    if closes is None:
        closes = [10.0] * 61
    quote = {
        "code": "002050",
        "name": "三花智控",
        "price": 12.0,
        "open": 11.9,
        "low": 11.8,
        "pre_close": 11.9,
        "change_pct": 0.8,
        "pe_ratio": 35.0,
    }
    if quote_extra:
        quote.update(quote_extra)
    trend = {
        "ma20": 50.0,
        "ma60": 10.0,
        "volume_ratio_5d": 1.5,
        "rsi_6": 50.0,
        "trend_status": "震荡",
        "signal_score": 50,
    }
    if trend_extra:
        trend.update(trend_extra)
    if chip is None:
        chip = {
            "cost_90_low": 10.0,
            "cost_70_low": 9.5,
            "avg_cost": 9.0,
            "profit_ratio": 0.5,
        }
    return {
        "ok": True,
        "command": "stock-data",
        "as_of": "2026-12-18T15:00:00+08:00",
        "results": [{
            "code": "002050",
            "quote": quote,
            "trend": trend,
            "chip": chip,
            "history": _history(closes),
        }],
    }


_SENT = {"ok": True, "as_of": "2026-12-18T15:00:00+08:00", "result": {"signals": {}}}
_DISC_OK_EMPTY = {"ok": True, "result": {"items": [], "total": 0}}


@pytest.mark.unit
class Watch002050TestCase(unittest.TestCase):
    def test_chip_missing_gives_unknown_not_hardcoded_floor(self) -> None:
        stock = _stock(chip={})
        ev = W.evaluate_watch(stock, _SENT, _DISC_OK_EMPTY, chip_cache=None)
        self.assertIsNone(ev["levels"]["floor"])
        self.assertEqual(ev["triggers"]["T1"]["state"], "UNKNOWN")
        self.assertEqual(ev["triggers"]["INV"]["state"], "UNKNOWN")
        self.assertIn("UNKNOWN", ev["triggers"]["T1"]["status"])
        self.assertIn("UNKNOWN", ev["triggers"]["INV"]["status"])
        self.assertTrue(ev["degraded"])

        report = W.render_report(ev)
        blob = json.dumps(ev, ensure_ascii=False) + report
        self.assertNotIn("43.8", blob)
        self.assertIn("数据降级", ev["action"])
        self.assertIn("UNKNOWN", report)

    def test_chip_cache_fallback_is_used_and_marked(self) -> None:
        stock = _stock(chip={"error": "eastmoney down"})
        cache = {"cost_90_low": 10.0, "cost_70_low": 9.5, "avg_cost": 9.0, "date": "2026-12-08"}
        ev = W.evaluate_watch(stock, _SENT, _DISC_OK_EMPTY, chip_cache=cache)
        self.assertEqual(ev["levels"]["floor"], 10.0)
        self.assertEqual(ev["chip"]["source"], "cache")
        self.assertEqual(ev["chip"]["stale_date"], "2026-12-08")
        self.assertNotEqual(ev["triggers"]["T1"]["state"], "UNKNOWN")

    def test_disclosure_failure_is_unknown_not_no_reduction(self) -> None:
        failed_payloads = [
            {"ok": False, "result": None, "errors": [{"code": "DISCLOSURE_FAILED", "message": "x"}]},
            {"_error": "timeout"},
            {"ok": True, "result": {"error": "akshare down"}},
        ]
        for disc in failed_payloads:
            ev = W.evaluate_watch(_stock(), _SENT, disc, chip_cache=None)
            self.assertEqual(ev["disclosure"]["status"], "failed")
            self.assertEqual(ev["triggers"]["T4"]["state"], "UNKNOWN")
            self.assertIn("UNKNOWN / 拉取失败", ev["disclosure"]["reduction_line"])
            report = W.render_report(ev)
            self.assertIn("UNKNOWN / 拉取失败", report)
            self.assertNotIn("近30日无新增减持类公告", report)
            self.assertIn("数据降级", ev["action"])

    def test_single_day_above_ma60_does_not_pass_t2(self) -> None:
        # prev close = 10 == its MA60 10 (not above); last close 11 > MA60.
        closes = [10.0] * 60 + [11.0]
        ev = W.evaluate_watch(_stock(closes=closes), _SENT, _DISC_OK_EMPTY)
        self.assertNotEqual(ev["triggers"]["T2"]["state"], "PASS")
        self.assertEqual(ev["triggers"]["T2"]["state"], "PENDING")
        self.assertIn("仅最近1日", ev["triggers"]["T2"]["reason"] or "")

    def test_two_consecutive_closes_above_ma60_pass_t2(self) -> None:
        closes = [10.0] * 59 + [11.0, 12.0]
        ev = W.evaluate_watch(_stock(closes=closes), _SENT, _DISC_OK_EMPTY)
        self.assertEqual(ev["triggers"]["T2"]["state"], "PASS")
        self.assertEqual(ev["t2_detail"]["vol_ok"], True)
        self.assertTrue(all(bar["above"] for bar in ev["t2_detail"]["closes"]))

    def test_t2_unknown_when_history_too_short(self) -> None:
        ev = W.evaluate_watch(_stock(closes=[10.0] * 30), _SENT, _DISC_OK_EMPTY)
        self.assertEqual(ev["triggers"]["T2"]["state"], "UNKNOWN")
        self.assertTrue(ev["degraded"])

    def test_clarification_announcement_is_pending_verify_not_pass(self) -> None:
        disc = {
            "ok": True,
            "result": {
                "items": [{
                    "date": "2026-12-17",
                    "title": "关于市场传闻的澄清公告：公司未签署机器人订单",
                    "type": "澄清公告",
                    "url": "http://example/x.pdf",
                }],
                "total": 1,
            },
        }
        ev = W.evaluate_watch(_stock(), _SENT, disc)
        self.assertEqual(ev["triggers"]["T4"]["state"], "PENDING_VERIFY")
        self.assertIn("PENDING_VERIFY", ev["triggers"]["T4"]["status"])
        self.assertIn("核查公告正文", ev["triggers"]["T4"]["reason"] or "")
        self.assertTrue(ev["disclosure"]["negated_hits"])
        # Must not auto-buy / call it a confirmed fundamental catalyst.
        self.assertNotIn("可直接介入", ev["action"])
        self.assertNotIn("T4 基本面催化出现", ev["action"])
        self.assertIn("核查", ev["action"])
        report = W.render_report(ev)
        self.assertIn("PENDING_VERIFY", report)
        self.assertIn("核查公告正文", report)

    def test_full_output_is_json_serializable(self) -> None:
        ev = W.evaluate_watch(_stock(), _SENT, _DISC_OK_EMPTY)
        encoded = json.dumps(ev, ensure_ascii=False, default=str)
        self.assertIn("T1", encoded)


if __name__ == "__main__":
    unittest.main()
