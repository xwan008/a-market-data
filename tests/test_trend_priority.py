"""Regression tests for the single post-selection priority calculation."""
import copy
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from subprocess import check_output

from scripts.render_trend_report import export_research_bundle, render_report
from scripts.trend_priority import rank_selected
from scripts.validate_theme_handoff_routes import check_theme_routes
from scripts.validate_trend_publication_pair import build_handoff, validate
from test_trend_industry_report import pending_health, priority_audit, published


class PriorityTests(unittest.TestCase):
    def setUp(self):
        self.registry, _ = published()
        self.sector = priority_audit()
        self.health = pending_health(self.registry)
        self.first, self.second = self.registry["trends"][:2]

    def rank(self):
        rank_selected(self.registry, self.health, self.sector)
        handoff = build_handoff(self.registry, self.health)
        self.assertEqual(validate(self.registry, handoff, self.health), [])
        return handoff

    def test_ties_keep_selection_order_and_overwrite_stale_fields(self):
        self.first["priority_rank"] = 2
        self.second["priority_rank"] = 1
        self.registry["priority_scores"] = {"stale": {}}
        self.assertEqual(self.rank()["signals"][0]["trend_name"], self.first["trend_name"])
        scores = self.registry["priority_scores"]
        self.assertEqual(set(scores), {self.first["episode_id"], self.second["episode_id"]})
        self.assertEqual(scores[self.first["episode_id"]]["total"], 55)
        self.assertEqual(self.first["priority_rank"], 1)

    def test_health_moves_only_selected_themes_and_routes_still_match(self):
        original = build_handoff(self.registry, self.health)
        ids = [t["episode_id"] for t in self.registry["trends"]]
        for label, deduction in (("正常/未触发", 0), ("放缓", 5), ("衰减", 10), ("高风险", 15)):
            with self.subTest(health=label):
                self.health["latest"][0].update(status="ASSESSED", health=label, health_rank=deduction // 5,
                                                protection_status="防御", protection_rank=2, protection_reason="同轮核对")
                frozen = copy.deepcopy(self.health)
                h = self.rank()
                self.assertEqual(self.health, frozen)
                self.assertEqual([t["episode_id"] for t in self.registry["trends"]], ids)
                self.assertEqual(self.first["priority_rank"], 2 if deduction else 1)
                self.assertEqual(self.registry["priority_scores"][self.first["episode_id"]]["total"],
                                 55 - deduction)
                for prior in original["signals"]:
                    current = next(s for s in h["signals"] if s["trend_name"] == prior["trend_name"])
                    self.assertEqual(set(prior), set(current))
                    for key in set(prior) - {"rank", "industry_health"}:
                        self.assertEqual(prior[key], current[key])
                self.assertEqual(h, self.rank())
        report = render_report(self.registry, h, self.health, True)
        self.assertIn("| 55.00 | 15 | 40.00 |", report)
        self.assertNotIn("综合分", render_report(self.registry, h))
        index = dict(trade_date=h["trade_date"], validation={"status": "passed"}, industries={
            c: dict(industry_name=n, company_count=5, manifest_file="manifest.json", part_count=1)
            for s in h["signals"] for c, n in zip(s["industry_codes"], s["industry_names"])})
        self.assertEqual(check_theme_routes(h, index, self.registry)["unique_industry_count"], 2)

    def test_median_penalty_uses_each_routed_industry_once(self):
        a, b = self.registry["trends"][:2]
        for k in ("industry_assessments", "industry_codes", "industry_names"):
            a[k].extend(b[k])
        self.registry["trends"].remove(b)
        self.health["latest"][0].update(status="ASSESSED", health="高风险", health_rank=3,
                                        protection_status="防御", protection_rank=2, protection_reason="趋势衰减")
        h = self.rank()
        score = self.registry["priority_scores"][a["episode_id"]]
        self.assertEqual(score["health_penalty"], 7.5)
        self.assertEqual(len(h["signals"][0]["industry_health"]), 2)

    def test_buy_gate_rejects_inconsistent_rank_and_resequenced_signals(self):
        h = self.rank()
        for signals in (h["signals"], list(reversed(h["signals"]))):
            bad = copy.deepcopy(h)
            bad["signals"] = [dict(s, rank=n) for n, s in enumerate(signals, 1)]
            if signals == h["signals"]:
                bad["signals"][0]["rank"] = True
            with self.assertRaisesRegex(ValueError, "publication_pair_invalid"):
                check_theme_routes(bad, {}, self.registry)
        self.second["priority_rank"] = 1
        with self.assertRaisesRegex(ValueError, "priority_rank_mismatch"):
            check_theme_routes(h, {}, self.registry)

    def test_one_sort_and_one_verified_report_check(self):
        with patch("scripts.trend_priority.sorted", wraps=sorted, create=True) as sort:
            h = self.rank()
            with patch("scripts.render_trend_report.validate", wraps=validate) as verify:
                render_report(self.registry, h, self.health, True)
                verify.assert_called_once_with(self.registry, h, self.health)
            self.assertEqual(sort.call_count, 1)

    def test_publication_and_buy_reject_the_same_route_and_score_errors(self):
        h = self.rank()
        for key, value, error in (("mapping_status", None, "theme_route_not_resolved"),
                                  ("mapping_status", "unresolved", "theme_route_not_resolved"),
                                  ("health_penalty", False, "priority_score_mismatch")):
            with self.subTest(key=key, value=value):
                registry, handoff = copy.deepcopy((self.registry, h))
                if key == "health_penalty":
                    registry["priority_scores"][self.first["episode_id"]][key] = value
                elif value is None:
                    handoff["signals"][0].pop(key)
                else:
                    handoff["signals"][0][key] = value
                self.assertIn(error, str(validate(registry, handoff, self.health)))
                with self.assertRaisesRegex(ValueError, error):
                    check_theme_routes(handoff, {}, registry)
                with self.assertRaisesRegex(ValueError, error):
                    render_report(registry, handoff, self.health, True)

    def test_matching_but_forged_ranks_cannot_reverse_ties_or_scores(self):
        for breadth in (.5, .8):
            with self.subTest(breadth=breadth):
                self.sector["sectors"][0]["breadth_3d"] = breadth
                h = self.rank()
                self.first["priority_rank"], self.second["priority_rank"] = 2, 1
                h["signals"] = [dict(s, rank=i) for i, s in enumerate(reversed(h["signals"]), 1)]
                self.assertIn("priority_invalid:priority_rank_mismatch", validate(self.registry, h))
                with self.assertRaisesRegex(ValueError, "priority_rank_mismatch"):
                    build_handoff(self.registry, self.health)

    def test_components_use_market_reference_and_confirmed_industries_only(self):
        row = self.sector["sectors"][1]
        row.update(median_3d_pct=4, median_5d_pct=6, breadth_3d=.6, breadth_5d=.8)
        self.second["confirmation_audit"]["catalyst_kind"] = "EVENT"
        for bar in row["daily_structure"]["series"]:
            bar.update(relative_1d_vs_market_median_pct=3, median_volume_ratio_vs_prior_20d=3)
        self.assertEqual(self.rank()["signals"][0]["trend_name"], self.second["trend_name"])
        score = self.registry["priority_scores"][self.second["episode_id"]]
        self.assertEqual(score["factors"], dict(structure=75, relative=75, breadth=70,
                                                 price_volume=75, industry=75))
        self.assertEqual(score["base"], 74)

    def test_empty_single_and_over_limit(self):
        for t in [self.first, self.second]:
            t["in_new_position_priority"] = False
            t["priority_exclusion_reason"] = "观察当日行业变化，保留原跟踪范围，未入选。"
        empty = self.rank()
        self.assertEqual(empty["signals"], [])
        self.assertEqual(check_theme_routes(empty, {}, self.registry)["status"],
                         "NO_ELIGIBLE_CONFIRMED_TREND")
        self.assertEqual(self.registry["priority_scores"], {})
        self.second["in_new_position_priority"] = True
        self.assertEqual(self.rank()["signals"][0]["rank"], 1)
        self.registry["trends"].extend([self.second] * 3)
        with self.assertRaisesRegex(ValueError, "over_limit"):
            rank_selected(self.registry, self.health, self.sector)

    def test_incomplete_or_inconsistent_data_cannot_produce_a_rank(self):
        for case in ("nonfinite", "absent", "future", "duplicate", "empty_reference"):
            data = copy.deepcopy(self.sector)
            row = data["sectors"][0]
            if case == "nonfinite":
                row["breadth_3d"] = float("nan")
            elif case == "absent":
                row["id"] = "industry:S999999"
            elif case == "future":
                row["daily_structure"]["series"][-1]["trade_date"] = "2099-01-01"
            elif case == "duplicate":
                row["id"] = data["sectors"][1]["id"]
            else:
                for item in data["sectors"]:
                    item["sample_quality"] = "SMALL_SAMPLE"
            with self.subTest(case=case), self.assertRaises(ValueError):
                rank_selected(self.registry, self.health, data)

    def test_forged_order_scores_and_membership_are_rejected(self):
        h = self.rank()
        for key, value in (("base", 90), ("total", 90), ("health_penalty", 5)):
            r = copy.deepcopy(self.registry)
            r["priority_scores"][self.first["episode_id"]][key] = value
            self.assertTrue(validate(r, h))
        self.first["priority_rank"] = 2
        self.assertTrue(validate(self.registry, h))
        self.first["priority_rank"] = 1
        self.registry["priority_scores"].pop(self.first["episode_id"])
        self.assertTrue(validate(self.registry, h))

    def test_packaged_runtime_reads_the_same_pair(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            registry, handoff = root / "registry", root / "handoff"
            handoff.write_text(json.dumps(self.rank()))
            registry.write_text(json.dumps(self.registry))
            export_research_bundle(registry, handoff, root / "view")
            out = check_output([sys.executable, "scripts/render_trend_report.py", "--registry",
                                "trend_registry.json", "--handoff", "trend_handoff.json",
                                "--research-input"], cwd=root / "view/runtime")
            self.assertEqual(json.loads(out)["trade_date"], self.registry["trade_date"])
