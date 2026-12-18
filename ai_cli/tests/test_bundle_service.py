# -*- coding: utf-8 -*-
"""Tests for ``src.services.bundle_service`` (composite fetch engine)."""

import io
import json
import unittest
from contextlib import ExitStack, redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

import pytest

from tests.litellm_stub import ensure_litellm_stub

ensure_litellm_stub()

from ai_cli import cli  # noqa: E402
from src.services import bundle_service  # noqa: E402


def _quote():
    return {"code": "600519", "name": "贵州茅台", "price": 1685.0, "change_pct": 1.2}


def _history(n=70, days_holder=None, call_log=None):
    if days_holder is not None:
        days_holder.append(1)
    rows = [
        {"date": f"2026-{1 + i // 28:02d}-{1 + i % 28:02d}", "open": 1600 + i,
         "high": 1610 + i, "low": 1595 + i, "close": 1600 + i, "volume": 1000 + i}
        for i in range(n)
    ]
    return {"code": "600519", "data": rows}


def _base_handlers():
    """Return {patch_target: value/callable} used by all profile tests."""
    return {
        "src.agent.tools.data_tools._handle_get_realtime_quote": lambda code: _quote(),
        "src.agent.tools.data_tools._handle_get_daily_history": lambda code, days=60: _history(days),
        "src.agent.tools.data_tools._handle_get_chip_distribution": lambda code: {
            "code": code, "date": "2026-04-27", "profit_ratio": 0.8,
            "avg_cost": 1650.0, "cost_90_low": 1500.0, "cost_90_high": 1800.0,
            "concentration_90": 0.1,
        },
        "src.agent.tools.data_tools._handle_get_capital_flow": lambda code: {
            "stock_code": code, "status": "ok", "main_net_inflow": 1.2e8,
            "inflow_5d": 2.0e8, "inflow_10d": 3.0e8, "sector_rankings": [],
        },
        "src.agent.tools.analysis_tools._handle_analyze_trend": lambda stock_code, df=None: {
            "code": stock_code, "trend_status": "多头排列", "trend_strength": 78,
            "ma5": 1670, "ma10": 1655, "ma20": 1640, "ma60": 1610,
            "buy_signal": "买入", "signal_score": 78,
            "signal_reasons": ["MA 多头排列"], "risk_factors": [],
        },
        "src.agent.tools.disclosure_tools._handle_get_disclosures": lambda code, days=30, limit=30: {
            "code": code, "window_days": days, "total": 2, "source": "cninfo",
            "items": [
                {"date": "2026-04-27", "title": "一季报", "type": "财报", "url": "http://example/1"},
                {"date": "2026-04-20", "title": "分红公告", "type": "分红", "url": "http://example/2"},
            ],
        },
        "src.agent.tools.sentiment_tools._handle_get_sentiment": lambda code: {
            "code": code, "as_of": "2026-04-27", "signals": {"hot_rank": 12},
        },
        "src.agent.tools.quality_tools.screen_quality": lambda code: {
            "code": code, "source": "akshare", "confidence": "A", "data_years": 8,
            "passed_all_hard": True, "fail_count": 0, "exemptions": [], "flags": [],
            "metrics": {
                "ROE": {"status": "pass", "value": 0.31},
                "RevenueCAGR": {"status": "pass", "value": 0.18},
            },
        },
        "src.agent.tools.valuation_tools._handle_get_valuation": lambda code, methods=None: {
            "code": code, "market": "cn", "as_of": "2026-04-27",
            "current_price": 1685.0,
            "methods": {
                "dcf": {"status": "ok", "scenarios": {"base": {"per_share": 1800}}},
                "relative": {"status": "ok", "implied_price": 1750},
                "sotp": {"info": "single segment"},
            },
        },
        "src.agent.tools.estimate_tools._handle_get_estimates": lambda code: {
            "code": code, "market": "cn", "as_of": "2026-04-27",
            "consensus": {"next_fy_eps": 70.0}, "revisions": [], "rating_breakdown": {},
        },
        "src.agent.tools.earnings_tools._handle_get_earnings": lambda code, mode="auto": {
            "code": code, "market": "cn", "as_of": "2026-04-27", "mode": "preview",
            "next_earnings_date": "2026-05-01", "days_until": 4,
            "consensus": {"eps": 70.0}, "preview": {}, "recap": {}, "rubric": {},
        },
        "src.agent.tools.funda_tools._handle_get_sec_filings": lambda ticker, types=None, limit=10: {
            "ticker": ticker, "filings": [{"form": "10-Q", "date": "2026-04-01",
                                           "url": "http://sec/1"}],
        },
        "src.agent.tools.market_tools._handle_get_market_indices": lambda region="cn": {
            "region": region, "indices_count": 1,
            "indices": [{"code": "000001", "name": "上证指数", "current": 3100.0,
                         "change": 12.0, "change_pct": 0.39}],
        },
        "src.agent.tools.voice_tools._read_kol_digests": lambda days: [],
        "src.agent.tools.search_tools._handle_search_stock_news": lambda ticker, name=None: {
            "results": [{"title": "news", "url": "http://news/1"}],
        },
    }


class _Handlers:
    """Context manager installing mocked handlers with optional call counters."""

    def __init__(self, overrides=None, counts=None):
        self.overrides = overrides or {}
        self.counts = counts if counts is not None else {}

    def __enter__(self):
        self.stack = ExitStack()
        handlers = _base_handlers()
        handlers.update(self.overrides)
        for target, raw in handlers.items():
            wrapped = self._wrap(target, raw)
            self.stack.enter_context(patch(target, side_effect=wrapped))
        return self.counts

    def _wrap(self, target, raw):
        counts = self.counts

        def call(*args, **kwargs):
            counts[target] = counts.get(target, 0) + 1
            if callable(raw):
                return raw(*args, **kwargs)
            return raw

        return call

    def __exit__(self, exc_type, exc, tb):
        return self.stack.__exit__(exc_type, exc, tb)


def _run(argv):
    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        rc = cli.run(argv)
    return rc, out.getvalue(), err.getvalue()


@pytest.mark.unit
class BundleProfilesTestCase(unittest.TestCase):
    def test_all_six_profiles_slot_contract(self) -> None:
        expected = {
            "snapshot": {"quote", "trend"},
            "watch": {"quote", "history", "trend", "chip", "disclosure", "sentiment"},
            "screen": {"quote", "quality_screen", "valuation", "disclosure"},
            "pulse": {"quote", "history", "trend", "capital_flow", "chip",
                      "disclosure", "sentiment", "voice", "benchmark"},
            "earnings": {"quote", "earnings", "estimates", "disclosure", "funda"},
            "deep": {"quote", "history", "trend", "quality_screen", "valuation",
                     "estimates", "earnings", "disclosure", "funda", "sentiment", "voice"},
        }
        with _Handlers():
            for profile, slots in expected.items():
                res = bundle_service.build_code_bundle("600519", profile=profile)
                self.assertEqual(set(res["slots"]), slots, profile)
                self.assertEqual(set(res["slot_meta"]), slots, profile)
                self.assertEqual(res["profile"], profile)
                self.assertEqual(res["kind"], "stock")
                self.assertEqual(res["market"], "cn")
                for slot, meta in res["slot_meta"].items():
                    for key in ("status", "source", "observed_at", "fetched_at",
                                "retryable", "recovery"):
                        self.assertIn(key, meta, f"{profile}.{slot}")
                suff = res["sufficiency"]
                self.assertIn(suff["level"], ("complete", "degraded", "insufficient"))
                self.assertIn("missing_critical", suff)
                self.assertIn("missing_optional", suff)

    def test_watch_history_fetched_once_and_trend_reuses_df(self) -> None:
        counts = {}
        seen = {}
        original_trend = _base_handlers()["src.agent.tools.analysis_tools._handle_analyze_trend"]

        def trend(stock_code, df=None):
            seen["df_rows"] = None if df is None else len(df)
            seen["kwargs_df"] = df is not None
            return original_trend(stock_code, df)

        history_days = []

        def history(code, days=60):
            history_days.append(days)
            return _history(n=days)

        with _Handlers(overrides={
            "src.agent.tools.analysis_tools._handle_analyze_trend": trend,
            "src.agent.tools.data_tools._handle_get_daily_history": history,
        }, counts=counts):
            res = bundle_service.build_code_bundle("600519", profile="watch")
        self.assertEqual(counts["src.agent.tools.data_tools._handle_get_daily_history"], 1)
        self.assertEqual(counts["src.agent.tools.analysis_tools._handle_analyze_trend"], 1)
        self.assertEqual(history_days, [70])
        self.assertTrue(seen["kwargs_df"])
        self.assertEqual(seen["df_rows"], 70)
        self.assertEqual(len(res["slots"]["history"]["data"]), 70)
        self.assertEqual(res["sufficiency"]["level"], "complete")

    def test_snapshot_days_override_extends_single_history_fetch(self) -> None:
        history_days = []

        def history(code, days=60):
            history_days.append(days)
            return _history(n=days)

        with _Handlers(overrides={
            "src.agent.tools.data_tools._handle_get_daily_history": history,
        }):
            bundle_service.build_code_bundle("600519", profile="snapshot", days=120)
        self.assertEqual(history_days, [120])

    def test_pulse_voice_reuses_sentiment_and_news_cache(self) -> None:
        counts = {}
        with _Handlers(counts=counts):
            res = bundle_service.build_code_bundle("600519", profile="pulse")
        # top-level sentiment slot + voice crowd layer share one fetch
        self.assertEqual(
            counts["src.agent.tools.sentiment_tools._handle_get_sentiment"], 1
        )
        # voice news layer fetched once (only voice needs it)
        self.assertEqual(
            counts["src.agent.tools.search_tools._handle_search_stock_news"], 1
        )
        self.assertEqual(counts["src.agent.tools.data_tools._handle_get_daily_history"], 1)
        self.assertEqual(res["slot_meta"]["sentiment"]["status"], "ok")
        self.assertEqual(res["slot_meta"]["voice"]["status"], "ok")
        self.assertEqual(
            res["slots"]["voice"]["crowd_layer"]["signals"], {"hot_rank": 12}
        )
        self.assertEqual(res["slots"]["voice"]["news_layer"]["total"], 1)

    def test_fund_marks_stock_only_slots_not_applicable(self) -> None:
        counts = {}
        with _Handlers(counts=counts):
            res = bundle_service.build_code_bundle("519066", profile="watch")
        self.assertEqual(res["kind"], "fund")
        self.assertTrue(all(
            m["status"] == "not_applicable" for m in res["slot_meta"].values()
        ))
        self.assertNotIn(
            "src.agent.tools.analysis_tools._handle_analyze_trend", counts
        )

    def test_us_earnings_uses_funda_and_marks_cn_slots_not_applicable(self) -> None:
        with _Handlers():
            res = bundle_service.build_code_bundle("AAPL", profile="earnings")
        self.assertEqual(res["market"], "us")
        self.assertEqual(res["slot_meta"]["funda"]["status"], "ok")
        self.assertEqual(res["slot_meta"]["disclosure"]["status"], "not_applicable")
        with _Handlers():
            us_watch = bundle_service.build_code_bundle("AAPL", profile="watch")
        self.assertEqual(us_watch["slot_meta"]["sentiment"]["status"], "not_applicable")
        self.assertEqual(us_watch["slot_meta"]["chip"]["status"], "not_applicable")


@pytest.mark.unit
class BundleDetailAndCliTestCase(unittest.TestCase):
    def test_three_detail_levels(self) -> None:
        with _Handlers():
            summary = bundle_service.build_cli_payload(
                ["600519"], profile="watch", detail="summary")
            evidence = bundle_service.build_cli_payload(
                ["600519"], profile="watch", detail="evidence")
            full = bundle_service.build_cli_payload(
                ["600519"], profile="watch", detail="full")

        self.assertEqual(summary["detail"], "summary")
        self.assertEqual(evidence["detail"], "evidence")
        self.assertEqual(full["detail"], "full")

        s_hist = summary["results"][0]["slots"]["history"]
        self.assertIn("last_5_closes", s_hist)
        self.assertEqual(len(s_hist["last_5_closes"]), 5)
        self.assertIn("stats", s_hist)
        self.assertNotIn("data", s_hist)
        self.assertEqual(
            set(summary["results"][0]["slot_meta"]["quote"].keys()),
            {"status", "source", "observed_at"},
        )

        e_hist = evidence["results"][0]["slots"]["history"]
        self.assertIn("recent_closes", e_hist)
        self.assertLessEqual(len(e_hist["recent_closes"]), 10)
        self.assertIn("retryable", evidence["results"][0]["slot_meta"]["quote"])

        f_hist = full["results"][0]["slots"]["history"]
        self.assertIn("data", f_hist)
        self.assertEqual(len(f_hist["data"]), 70)
        self.assertIn("fetched_at", full["results"][0]["slot_meta"]["quote"])

    def test_out_always_writes_full_while_stdout_respects_detail(self) -> None:
        import tempfile

        with tempfile.TemporaryDirectory() as td:
            out_path = Path(td) / "nested" / "bundle.json"
            with _Handlers():
                rc, stdout, stderr = _run([
                    "bundle", "--profile", "watch", "--codes", "600519",
                    "--detail", "summary", "--out", str(out_path),
                ])
            self.assertEqual(rc, 0, stderr)
            self.assertEqual(stdout.count("\n"), 1)
            payload = json.loads(stdout.strip())
            self.assertEqual(payload["detail"], "summary")
            self.assertNotIn("data", payload["results"][0]["slots"]["history"])
            self.assertTrue(out_path.is_file())
            saved = json.loads(out_path.read_text(encoding="utf-8"))
            self.assertEqual(saved["detail"], "full")
            self.assertEqual(saved["command"], "bundle")
            self.assertIn("data", saved["results"][0]["slots"]["history"])
            self.assertEqual(len(saved["results"][0]["slots"]["history"]["data"]), 70)

    def test_bundle_cli_single_line_json_and_bad_args(self) -> None:
        with _Handlers():
            rc, stdout, _ = _run([
                "bundle", "--profile", "snapshot", "--codes", "600519",
            ])
        self.assertEqual(rc, 0)
        self.assertEqual(stdout.count("\n"), 1)
        payload = json.loads(stdout.strip())
        self.assertEqual(payload["command"], "bundle")
        self.assertTrue(payload["ok"])

        with self.assertRaises(SystemExit) as cm:
            _run(["bundle", "--profile", "nope", "--codes", "600519"])
        self.assertEqual(cm.exception.code, 2)

        rc, stdout, _ = _run([
            "bundle", "--profile", "snapshot", "--codes", " , ",
        ])
        self.assertEqual(rc, 2)
        payload = json.loads(stdout.strip())
        self.assertFalse(payload["ok"])
        self.assertEqual(payload["errors"][0]["code"], "BAD_ARGS")


@pytest.mark.unit
class BundleSufficiencyTestCase(unittest.TestCase):
    def test_watch_missing_quote_chip_disclosure_is_degraded(self) -> None:
        faulty = {
            "src.agent.tools.data_tools._handle_get_realtime_quote":
                lambda code: {"error": "quote upstream timeout"},
            "src.agent.tools.data_tools._handle_get_chip_distribution":
                lambda code: {"error": "chip upstream 500"},
            "src.agent.tools.disclosure_tools._handle_get_disclosures":
                lambda code, days=30, limit=30: {},
        }
        with _Handlers(overrides=faulty):
            res = bundle_service.build_code_bundle("600519", profile="watch")
        self.assertEqual(res["slots"]["quote"]["error"], "quote upstream timeout")
        self.assertEqual(res["slot_meta"]["quote"]["status"], "failed")
        self.assertTrue(res["slot_meta"]["quote"]["retryable"])
        self.assertTrue(res["slot_meta"]["quote"]["recovery"])
        self.assertEqual(res["slot_meta"]["chip"]["status"], "failed")
        self.assertEqual(res["slot_meta"]["disclosure"]["status"], "missing")
        suff = res["sufficiency"]
        self.assertEqual(suff["level"], "degraded")
        self.assertEqual(set(suff["missing_critical"]), {"quote", "chip", "disclosure"})
        self.assertEqual(suff["missing_optional"], [])

    def test_optional_missing_degrades_and_all_failed_is_insufficient(self) -> None:
        faulty = {
            "src.agent.tools.data_tools._handle_get_realtime_quote":
                lambda code: {"error": "down"},
            "src.agent.tools.analysis_tools._handle_analyze_trend":
                lambda stock_code, df=None: {"error": "trend down"},
        }
        with _Handlers(overrides=faulty):
            res = bundle_service.build_code_bundle("600519", profile="snapshot")
        self.assertEqual(res["sufficiency"]["level"], "insufficient")
        self.assertEqual(res["sufficiency"]["missing_critical"], ["quote"])

        all_bad = {
            "src.agent.tools.data_tools._handle_get_realtime_quote":
                lambda code: {"error": "quote down"},
            "src.agent.tools.data_tools._handle_get_daily_history":
                lambda code, days=60: {"error": "history down"},
        }
        with _Handlers(overrides=all_bad):
            matters = bundle_service.build_code_bundle("600519", profile="snapshot")
        self.assertEqual(matters["slot_meta"]["trend"]["status"], "failed")
        self.assertEqual(matters["sufficiency"]["level"], "insufficient")

    def test_optional_missing_only_still_degraded(self) -> None:
        faulty = {
            "src.agent.tools.sentiment_tools._handle_get_sentiment":
                lambda code: {"error": "sentiment down"},
        }
        with _Handlers(overrides=faulty):
            res = bundle_service.build_code_bundle("600519", profile="watch")
        self.assertEqual(res["slot_meta"]["sentiment"]["status"], "failed")
        suff = res["sufficiency"]
        self.assertEqual(suff["level"], "degraded")
        self.assertEqual(suff["missing_critical"], [])
        self.assertEqual(suff["missing_optional"], ["sentiment"])

    def test_placeholder_only_slot_is_missing(self) -> None:
        faulty = {
            "src.agent.tools.data_tools._handle_get_chip_distribution":
                lambda code: {"code": code},
        }
        with _Handlers(overrides=faulty):
            res = bundle_service.build_code_bundle("600519", profile="watch")
        self.assertEqual(res["slot_meta"]["chip"]["status"], "missing")
        self.assertEqual(res["sufficiency"]["missing_critical"], ["chip"])


if __name__ == "__main__":
    unittest.main()
