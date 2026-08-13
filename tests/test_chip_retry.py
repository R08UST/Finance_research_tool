# -*- coding: utf-8 -*-
"""Regression tests for chip-distribution transient-failure retry.

Root cause: eastmoney's stock_cyq_em intermittently resets the connection
(requests.exceptions.ConnectionError / RemoteDisconnected, ~1 in 8 calls).
AkshareFetcher.get_chip_distribution had no retry, so one blip turned the whole
chip slot into "No chip distribution data available".

Crucially, requests.exceptions.ConnectionError is NOT a subclass of the builtin
ConnectionError, so it must be listed explicitly for tenacity to retry it.

Uses stdlib unittest + a fake akshare module; no network.

Run: .venv/bin/python -m unittest tests.test_chip_retry -v
"""

import sys
import types
import unittest

import pandas as pd
import requests

from data_provider.akshare_fetcher import AkshareFetcher, _TRANSIENT_NET_EXC


class _FakeAkshare:
    def __init__(self, fn):
        self._fn = fn
        self._saved = None
        self._had = False

    def __enter__(self):
        self._had = "akshare" in sys.modules
        self._saved = sys.modules.get("akshare")
        mod = types.ModuleType("akshare")
        mod.stock_cyq_em = self._fn
        sys.modules["akshare"] = mod
        return self

    def __exit__(self, *exc):
        if self._had:
            sys.modules["akshare"] = self._saved
        else:
            sys.modules.pop("akshare", None)
        return False


def _df():
    return pd.DataFrame(
        {
            "日期": ["2026-06-02"],
            "获利比例": [0.104],
            "平均成本": [50.98],
            "90成本-低": [43.99],
            "90成本-高": [54.94],
            "90集中度": [0.11],
            "70成本-低": [45.39],
            "70成本-高": [53.55],
            "70集中度": [0.08],
        }
    )


class ChipRetryTests(unittest.TestCase):
    def setUp(self):
        # sleep_min/max=0 keeps any rate-limit sleeps out of the test.
        self.f = AkshareFetcher(sleep_min=0.0, sleep_max=0.0)

    def test_requests_connectionerror_is_in_transient_tuple(self):
        # The whole bug: this is NOT a builtin ConnectionError subclass.
        self.assertFalse(issubclass(requests.exceptions.ConnectionError, ConnectionError))
        self.assertIn(requests.exceptions.ConnectionError, _TRANSIENT_NET_EXC)

    def test_retries_transient_reset_then_succeeds(self):
        calls = {"n": 0}

        def flaky(symbol="000001", adjust=""):
            calls["n"] += 1
            if calls["n"] < 3:
                raise requests.exceptions.ConnectionError(
                    "('Connection aborted.', RemoteDisconnected(...))"
                )
            return _df()

        with _FakeAkshare(flaky):
            df = self.f._fetch_chip_raw("002050")

        self.assertEqual(calls["n"], 3)
        self.assertEqual(len(df), 1)

    def test_full_chip_path_recovers_from_one_blip(self):
        calls = {"n": 0}

        def flaky(symbol="000001", adjust=""):
            calls["n"] += 1
            if calls["n"] == 1:
                raise requests.exceptions.ConnectionError("reset")
            return _df()

        with _FakeAkshare(flaky):
            chip = self.f.get_chip_distribution("002050")

        self.assertIsNotNone(chip)
        self.assertEqual(chip.avg_cost, 50.98)
        self.assertEqual(chip.cost_90_low, 43.99)

    def test_gives_up_after_three_persistent_failures(self):
        def always_fail(symbol="000001", adjust=""):
            raise requests.exceptions.ConnectionError("persistent reset")

        with _FakeAkshare(always_fail):
            with self.assertRaises(requests.exceptions.ConnectionError):
                self.f._fetch_chip_raw("002050")
            # The public method must degrade to None, not raise.
            self.assertIsNone(self.f.get_chip_distribution("002050"))


if __name__ == "__main__":
    unittest.main(verbosity=2)
