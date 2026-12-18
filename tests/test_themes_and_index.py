# -*- coding: utf-8 -*-
"""Tests for watchlist/themes YAML + watch_rules theme helpers + research_index."""

from __future__ import annotations

import copy
import io
import json
import shutil
import tempfile
import unittest
from contextlib import redirect_stdout
from datetime import date
from pathlib import Path

import pytest

from src.services import watch_rules as WR
from tools import research_index as RI

ROOT = Path(__file__).resolve().parents[1]
THEMES_DIR = ROOT / "watchlist" / "themes"
RULE_601689 = ROOT / "watchlist" / "rules" / "601689_拓普集团.yaml"
RULE_002050 = ROOT / "watchlist" / "rules" / "002050_三花智控.yaml"


@pytest.mark.unit
class ThemeFilesTestCase(unittest.TestCase):
    def test_load_themes_live_files(self) -> None:
        themes = WR.load_themes(THEMES_DIR)
        self.assertEqual(len(themes), 2)
        by_id = {t["theme_id"]: t for t in themes}
        self.assertEqual(set(by_id), {"robot_actuator", "ai_hardware_capex"})
        for t in themes:
            self.assertTrue(t["name"])
            self.assertTrue(t["description"])
            self.assertTrue(t["linked_codes"])
            self.assertTrue(t["shared_hypotheses"])
            self.assertTrue(t["theme_file"].endswith(".yaml"))
            for h in t["shared_hypotheses"]:
                for key in (
                    "id", "statement", "observable_evidence",
                    "linked_hypotheses", "check_cadence",
                    "next_review_date", "falsification_condition", "status",
                ):
                    self.assertTrue(h.get(key), f"{t['theme_id']}:{h.get('id')} {key}")
                self.assertTrue(h["linked_hypotheses"])
                for link in h["linked_hypotheses"]:
                    self.assertIn(":", link)
                    self.assertIn(link.split(":", 1)[0], t["linked_codes"])

        robot = by_id["robot_actuator"]
        self.assertEqual(set(robot["linked_codes"]), {"002050", "601689"})
        hyp_ids = [h["id"] for h in robot["shared_hypotheses"]]
        self.assertEqual(hyp_ids, ["TH-R1", "TH-R2"])
        all_links = [
            link for h in robot["shared_hypotheses"] for link in h["linked_hypotheses"]
        ]
        self.assertIn("002050:H1", all_links)
        self.assertIn("601689:H1", all_links)
        # linked hypothesis IDs must exist in the actual rule YAML files
        r_002050 = WR.load_rule(RULE_002050)
        r_601689 = WR.load_rule(RULE_601689)
        ids_002050 = {h["id"] for h in r_002050["hypotheses"]}
        ids_601689 = {h["id"] for h in r_601689["hypotheses"]}
        for link in all_links:
            code, hyp = link.split(":", 1)
            if ":" in link and hyp.startswith("H"):
                if code == "002050":
                    self.assertIn(hyp, ids_002050)
                elif code == "601689":
                    self.assertIn(hyp, ids_601689)
        self.assertIn("执行器", " ".join(h["statement"] for h in robot["shared_hypotheses"]))
        self.assertTrue(robot["concentration_note"])

        ai = by_id["ai_hardware_capex"]
        self.assertTrue({"2330", "2317", "2382"}.issubset(set(ai["linked_codes"])))
        self.assertTrue({"NVDA", "300308"}.issubset(set(ai["linked_codes"])))
        ind_codes = {ind["code"] for ind in ai["leading_indicators"]}
        self.assertEqual(ind_codes, {"2330", "2317", "2382"})
        for ind in ai["leading_indicators"]:
            self.assertEqual(ind["metric"], "monthly_revenue_yoy")
            self.assertEqual(ind["source"], "twstock-data")
            self.assertIn("10 日", ind["release_window"])
        playbook = " ".join(ai["cross_validation_playbook"])
        self.assertIn("twstock-data", playbook)
        self.assertIn("10 日", playbook)
        self.assertTrue(ai["shared_hypotheses"])

    def test_validate_theme_doc_rejects_malformed(self) -> None:
        doc = yaml_load_first(THEMES_DIR / "robot_actuator.yaml")
        bad = copy.deepcopy(doc)
        bad["shared_hypotheses"][0]["linked_hypotheses"] = ["999999:H1"]
        with self.assertRaises(ValueError):
            WR.validate_theme_doc(bad)

        bad2 = copy.deepcopy(doc)
        bad2["shared_hypotheses"][1]["id"] = bad2["shared_hypotheses"][0]["id"]
        with self.assertRaises(ValueError):
            WR.validate_theme_doc(bad2)

        bad3 = copy.deepcopy(doc)
        bad3["shared_hypotheses"][0]["observable_evidence"] = []
        with self.assertRaises(ValueError):
            WR.validate_theme_doc(bad3)

        bad4 = copy.deepcopy(doc)
        bad4.pop("linked_codes")
        with self.assertRaises(ValueError):
            WR.validate_theme_doc(bad4)

        bad5 = copy.deepcopy(doc)
        bad5["shared_hypotheses"][0]["linked_hypotheses"] = ["no_colon"]
        with self.assertRaises(ValueError):
            WR.validate_theme_doc(bad5)

    def test_summarize_themes_implicit_concentration(self) -> None:
        themes = WR.load_themes(THEMES_DIR)
        summary = WR.summarize_themes(themes)
        self.assertEqual(summary["count"], 2)
        self.assertIn("002050", summary["by_code"])
        self.assertIn("601689", summary["by_code"])
        self.assertIn("robot_actuator", summary["by_code"]["002050"])
        self.assertIn("robot_actuator", summary["by_code"]["601689"])
        self.assertIn("ai_hardware_capex", summary["by_code"]["2330"])
        self.assertIn("ai_hardware_capex", summary["by_code"]["NVDA"])

        shared = {e["theme_id"]: e for e in summary["shared_exposure"]}
        self.assertIn("robot_actuator", shared)
        self.assertIn("ai_hardware_capex", shared)
        robot_exp = shared["robot_actuator"]
        self.assertEqual(set(robot_exp["codes"]), {"002050", "601689"})
        self.assertEqual(set(robot_exp["hypothesis_ids"]), {"TH-R1", "TH-R2"})
        self.assertIn("002050:H1", robot_exp["linked_hypotheses"])
        self.assertIn("601689:H1", robot_exp["linked_hypotheses"])
        self.assertTrue(robot_exp["note"])
        conc = summary["implicit_concentration"]
        self.assertEqual(conc["shared_theme_count"], 2)
        self.assertEqual(
            set(conc["codes_by_theme"]["robot_actuator"]), {"002050", "601689"},
        )
        self.assertIn("2330", conc["by_code"])

        shared_hyps = summary["shared_hypotheses"]
        th_r1 = next(h for h in shared_hyps if h["id"] == "TH-R1")
        self.assertEqual(set(th_r1["linked_codes"]), {"002050", "601689"})
        self.assertEqual(th_r1["theme_id"], "robot_actuator")

    def test_find_theme_files_empty_dir(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            self.assertEqual(WR.find_theme_files(Path(td) / "missing"), [])
            self.assertEqual(WR.load_themes(Path(td)), [])


def yaml_load_first(path: Path):
    import yaml
    return yaml.safe_load(path.read_text(encoding="utf-8"))


@pytest.mark.unit
class ResearchIndexThemesTestCase(unittest.TestCase):
    def _make_tmp(self, tmp: Path):
        rules = tmp / "rules"
        reports = tmp / "reports"
        research = tmp / "research_reports"
        themes = tmp / "themes"
        for d in (rules, reports, research, themes):
            d.mkdir()
        shutil.copy(RULE_601689, rules / RULE_601689.name)
        shutil.copy(RULE_002050, rules / RULE_002050.name)
        for f in THEMES_DIR.glob("*.yaml"):
            shutil.copy(f, themes / f.name)
        (reports / "601689_2026-12-18.md").write_text("report", encoding="utf-8")
        return rules, reports, research, themes

    def test_build_index_emits_themes_block_and_concentration(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            rules, reports, research, themes = self._make_tmp(tmp)
            idx = RI.build_index(
                rules_dir=rules,
                report_dirs=[reports, research],
                as_of=date(2026, 12, 18),
                themes_dir=themes,
            )
            self.assertTrue(idx["ok"])
            self.assertEqual(idx["theme_count"], 2)
            tblock = idx["themes"]
            self.assertEqual(tblock["count"], 2)
            self.assertEqual(tblock["errors"], [])
            self.assertIn("002050", idx["by_code"])
            self.assertIn("601689", idx["by_code"])
            self.assertEqual(idx["by_code"]["002050"]["themes"], ["robot_actuator"])
            self.assertEqual(idx["by_code"]["601689"]["themes"], ["robot_actuator"])
            self.assertIn("ai_hardware_capex", tblock["by_code"]["2330"])
            self.assertIn("robot_actuator", tblock["by_code"]["601689"])
            exp = {e["theme_id"]: e for e in tblock["shared_exposure"]}
            self.assertIn("robot_actuator", exp)
            self.assertEqual(set(exp["robot_actuator"]["codes"]), {"002050", "601689"})
            conc = tblock["implicit_concentration"]
            self.assertEqual(conc["shared_theme_count"], 2)
            self.assertIn("robot_actuator", conc["codes_by_theme"])

            brief = RI.render_brief(idx)
            self.assertIn("Themes", brief)
            self.assertIn("robot_actuator", brief)
            self.assertIn("002050, 601689", brief)

    def test_theme_errors_are_reported_without_crashing(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            rules, reports, research, themes = self._make_tmp(tmp)
            (themes / "bad_theme.yaml").write_text("theme_id: [broken\n", encoding="utf-8")
            idx = RI.build_index(
                rules_dir=rules,
                report_dirs=[reports, research],
                as_of=date(2026, 12, 18),
                themes_dir=themes,
            )
            self.assertTrue(idx["ok"])
            self.assertEqual(idx["themes"]["count"], 2)
            self.assertEqual(idx["themes"]["file_count"], 3)
            self.assertEqual(len(idx["themes"]["errors"]), 1)
            self.assertTrue(idx["themes"]["errors"][0]["file"].endswith("bad_theme.yaml"))
            self.assertTrue(idx["themes"]["errors"][0]["error"])

    def test_live_research_index_brief_and_json_include_themes(self) -> None:
        out_brief = io.StringIO()
        with redirect_stdout(out_brief):
            rc = RI.main(["--brief"])
        self.assertEqual(rc, 0)
        text = out_brief.getvalue()
        self.assertIn("Themes", text)
        self.assertIn("robot_actuator", text)

        out_json = io.StringIO()
        with redirect_stdout(out_json):
            rc2 = RI.main([])
        self.assertEqual(rc2, 0)
        payload = json.loads(out_json.getvalue().strip())
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["theme_count"], 2)
        self.assertEqual(payload["themes"]["count"], 2)
        self.assertIn("robot_actuator", payload["themes"]["implicit_concentration"]["codes_by_theme"])
        self.assertIn("601689", payload["by_code"])
        self.assertIn("themes", payload["by_code"]["601689"])


if __name__ == "__main__":
    unittest.main()
