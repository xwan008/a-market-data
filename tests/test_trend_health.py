"""Regression tests: formal auxiliary health must never become a trend admission or trade gate."""
import importlib.util
import json
from pathlib import Path
import tempfile
import unittest

S = Path(__file__).resolve().parents[1] / "scripts" / "trend_health.py"
spec = importlib.util.spec_from_file_location("trend_health", S)
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)


def metric(day, rel, momentum, b3=.9, b5=.9, b1=.9):
    return {"trade_date": day, "market_return_median_pct": 0.0,
            "industries": {"S720401": {"r": rel, "p": 1.0, "m3": momentum,
                                        "m5": 4.0, "b3": b3, "b5": b5,
                                        "b1": b1, "n": 14}}}


def theme(basis="A_SHARE"):
    return {"episode_id": "游戏#2026-11-02", "trend_name": "游戏", "market_state": "趋势确认",
            "trend_basis": basis, "industry_codes": ["S720401"],
            "confirmation_audit": {"core_industry_codes": ["S720401"]},
            "industry_assessments": [{"industry_code": "S720401", "market_state": "趋势确认"}]}


class HealthTest(unittest.TestCase):
    def test_game_day_5_decay_even_before_loss_of_breadth(self):
        days = [metric("2026-11-02", 7.458, .81), metric("2026-11-03", 2.939, 5.185),
                metric("2026-11-04", .213, 12.77), metric("2026-11-05", .165, 5.945)]
        result = mod.health_one(theme(), days)
        self.assertEqual(result["health"], "衰减")
        self.assertEqual(result["signal_count"], 2)
        self.assertEqual(result["protection_status"], "防御")
        self.assertEqual(result["protection_color"], "ORANGE")
        self.assertFalse(result["market_invalidation"])

    def test_game_day_6_high_risk_not_invalidated(self):
        days = [metric("2026-11-03", 2.939, 5.185),
                metric("2026-11-04", .213, 12.77),
                metric("2026-11-05", .165, 5.945),
                metric("2026-11-06", -.719, .495, b3=.5, b5=1.0, b1=0)]
        result = mod.health_one(theme(), days)
        self.assertEqual(result["health"], "高风险")
        self.assertEqual(result["protection_status"], "防御")
        self.assertFalse(result["protection_is_trade_instruction"])
        self.assertFalse(result["market_invalidation"])

    def test_exit_requires_multiday_structural_evidence(self):
        days = [metric("2026-11-03", 2, 4),
                metric("2026-11-04", 1, 3),
                metric("2026-11-05", -0.6, 1),
                metric("2026-11-06", -1, -2, b3=.2, b5=.2, b1=.05)]
        days[-1]["industries"]["S720401"]["m5"] = -3
        result = mod.health_one(theme(), days)
        self.assertEqual(result["protection_status"], "退出")
        self.assertEqual(result["protection_color"], "RED")
        self.assertFalse(result["market_invalidation"])
        self.assertFalse(result["protection_is_trade_instruction"])

    def test_one_warning_is_not_exit(self):
        days = [metric("2026-11-03", 0.4, 2),
                metric("2026-11-04", 0.4, 2),
                metric("2026-11-05", 0.4, 2),
                metric("2026-11-06", 0.4, 2, b3=.5, b5=.9, b1=.9)]
        result = mod.health_one(theme(), days)
        self.assertEqual(result["protection_status"], "警戒")
        self.assertEqual(result["protection_color"], "YELLOW")

    def test_missing_history_and_commodity(self):
        self.assertEqual(mod.health_one(theme(), [metric("2026-11-06", 1, 3)])["health"], "待积累")
        self.assertEqual(mod.health_one(theme(), [metric("2026-11-06", 1, 3)])["protection_status"], "待评估")
        self.assertEqual(mod.health_one(theme("COMMODITY"), [])["status"], "COMMODITY_FIRST_ANCHOR")

    def test_gap_is_not_four_consecutive_market_sessions(self):
        days = [metric("2026-11-19", 2, 3), metric("2026-11-20", 2, 3),
                metric("2026-11-26", 2, 3), metric("2026-11-27", 2, 3)]
        expected = ["2026-11-24", "2026-11-25", "2026-11-26", "2026-11-27"]
        result = mod.health_one(theme(), days, expected)
        self.assertEqual(result["status"], "INSUFFICIENT_HISTORY")
        days = [metric(d, 2, 3) for d in expected]
        self.assertEqual(mod.health_one(theme(), days, expected)["status"], "ASSESSED")

    def test_recovery_only_reads_missing_sessions_with_matching_scope(self):
        from unittest.mock import patch
        audit = {"scan_scope": "MAPPED_SW_LEVEL3_ONLY", "market_median_return_1d_pct": 0,
                 "sectors": [{"kind": "industry", "sample_quality": "OK", "id": "industry:S720401",
                              "usable_count": 14, "relative_1d_vs_market_median_pct": 1,
                              "median_1d_pct": 1, "median_3d_pct": 2, "median_5d_pct": 3,
                              "breadth_3d": .5, "breadth_5d": 1, "advance_ratio": .5}]}
        def frozen(day, **kw):
            return json.dumps(dict(audit, trade_date=day, **kw)).encode()
        replies = ["current\nwrong\nstale\nvalid\nolder", frozen("2026-12-15"),
                   frozen("2026-12-14", scan_scope="unknown"), frozen("2026-12-14"),
                   frozen("2026-12-11")]
        with patch.object(mod.subprocess, "check_output", side_effect=replies) as git:
            rows = mod.recover_history("2026-12-15", {"2026-12-14", "2026-12-11", "2026-12-15"})
        self.assertEqual([(r["trade_date"], r["source_commit"]) for r in rows], [("2026-12-11", "valid")])
        self.assertEqual(git.call_count, len(replies))

    def test_producer_session_sequence(self):
        dates = ["2026-11-20", "2026-11-23", "2026-11-24", "2026-11-25", "2026-11-26"]
        sector = {"trade_date": dates[-1], "sectors": [{"daily_structure": {
            "series": [{"trade_date": d} for d in dates]}}]}
        self.assertEqual(mod.expected_sessions(sector), dates)

    def test_dates_idempotence_and_formal_unchanged(self):
        registry = {"trade_date": "2026-11-06", "status": "COMPLETE", "trends": [theme()]}
        sector = {"trade_date": "2026-11-06", "market_median_return_1d_pct": -1,
                  "sectors": [{"kind": "industry", "sample_quality": "OK", "id": "industry:S720401",
                               "usable_count": 14, "relative_1d_vs_market_median_pct": -.719,
                               "median_1d_pct": -2.157, "median_3d_pct": .495, "median_5d_pct": 13.015,
                               "breadth_3d": .5, "breadth_5d": 1, "advance_ratio": 0}]}
        import copy
        original = copy.deepcopy(registry)
        first = mod.build(registry, sector)
        second = mod.build(registry, sector, first)
        self.assertEqual(second["schema_version"], mod.SCHEMA)
        self.assertEqual(second["status"], "FORMAL_AUXILIARY_NON_BINDING")
        self.assertEqual(second["parameters"]["parameter_status"], "NOT_OUT_OF_SAMPLE_VALIDATED")
        self.assertEqual(second["latest"][0]["role"], "NON_BINDING_RESEARCH")
        self.assertFalse(second["latest"][0]["new_position_eligibility_changed"])
        self.assertFalse(second["latest"][0]["protection_is_trade_instruction"])
        self.assertEqual(registry, original)
        self.assertEqual(len(second["sector_history"]), 1)
        self.assertEqual(len(second["daily_observations"]), 1)
        self.assertEqual(second["latest"][0]["health"], "待积累")
        self.assertEqual(second["latest"][0]["protection_status"], "待评估")
        sector["trade_date"] = "2026-11-05"
        with self.assertRaisesRegex(ValueError, "ASOF_DATE_MISMATCH"):
            mod.build(registry, sector, first)


class RetentionTest(unittest.TestCase):
    days = ["2026-12-" + d for d in ("04", "07", "08", "09", "10", "11", "14", "15", "16")]
    episode = theme()["episode_id"]

    def record(self, i, previous, rank=None, *, episode=None, pending=False):
        day = self.days[i]
        current = dict(theme(), episode_id=episode or self.episode)
        rows = []
        if rank is not None or pending:
            row = {"episode_id": current["episode_id"]}
            if not pending:
                row.update(health_rank=rank, protection_rank=rank)
            rows.append(row)
        else:
            current["market_state"] = "观察"
        return mod.observation_file({"trade_date": day, "trends": [current]}, previous,
                                    [metric(d, 1, 2) for d in self.days[:i+1]], rows)

    def test_break_and_same_day_replacement(self):
        prev = self.record(0, {}, 0)
        for i in range(1, 7):
            prev = self.record(i, prev)
        self.assertEqual([d["trade_date"] for d in prev["sector_history"]], self.days[3:7])
        self.assertEqual([d["trade_date"] for d in prev["daily_observations"]], self.days[2:7])
        self.assertEqual(prev["comparison_by_episode"], {
            self.episode: {"trade_date": self.days[0], "health_rank": 0, "protection_rank": 0}})
        resumed = self.record(7, prev, 2)
        self.assertEqual(resumed, self.record(7, resumed, 2))
        revised = self.record(7, resumed, 1)
        self.assertEqual(revised["latest"][0]["change_vs_previous_observation"], "WORSENED")
        self.assertEqual(revised["latest"][0]["protection_change_vs_previous_observation"], "WORSENED")
        following = self.record(8, revised, 0)
        self.assertEqual(following["comparison_by_episode"], {})
        self.assertEqual(following["latest"][0]["protection_change_vs_previous_observation"], "IMPROVED")

    def test_pending_and_new_episode_do_not_reuse_old_ranks(self):
        prev = self.record(0, {}, 2)
        for i in range(1, 6):
            prev = self.record(i, prev)
        fresh = self.record(6, prev, 0, episode="游戏#2026-12-14")
        self.assertEqual(fresh["comparison_by_episode"], {})
        self.assertEqual(fresh["latest"][0]["change_vs_previous_observation"], "NOT_COMPARABLE")
        pending = self.record(6, prev, pending=True)
        resumed = self.record(7, pending, 0)
        self.assertEqual(resumed["comparison_by_episode"], {})
        self.assertEqual(resumed["latest"][0]["protection_change_vs_previous_observation"], "NOT_COMPARABLE")

    def test_full_input_is_compacted_even_without_new_market_data(self):
        previous = self.record(0, {}, 1)
        previous["daily_observations"].extend({"trade_date": d, "trends": []} for d in self.days[1:7])
        previous.update(trade_date=self.days[6], latest=[],
                        sector_history=[metric(d, 1, 2) for d in self.days[:7]])
        previous.pop("comparison_by_episode")
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "health.json"
            path.write_text(json.dumps(previous))
            registry = {"trade_date": self.days[7], "trends": [theme()]}
            result = mod.prepare(registry, Path(tmp) / "missing", path, previous_day=self.days[6])
            self.assertEqual(len(result["sector_history"]), 4)
            self.assertEqual(len(result["daily_observations"]), 5)
            self.assertEqual(result["comparison_by_episode"][self.episode]["health_rank"], 1)
            self.assertEqual(result["latest"][0]["status"], "TREND_HEALTH_UNAVAILABLE")
            anchor = result["comparison_by_episode"][self.episode]
            for invalid in (dict(anchor, trade_date=self.days[7]), dict(anchor, health_rank=8),
                            dict(anchor, protection_rank=False), {}):
                result["comparison_by_episode"][self.episode] = invalid
                path.write_text(json.dumps(result))
                with self.assertRaisesRegex(ValueError, "INVALID_HEALTH_COMPARISON"):
                    mod.read_history(path, self.days[8], self.days[7])


class ProtectionReportTest(unittest.TestCase):
    def setUp(self):
        from scripts.render_trend_report import render_protection
        self.render = render_protection
        t = theme()
        t["industry_assessments"][0]["industry_name"] = "游戏Ⅲ"
        candidate = dict(theme(), episode_id="候选", trend_name="候选", market_state="候选趋势")
        self.registry = {"trade_date": "2026-11-06", "trends": [t, candidate]}
        self.health = {"trade_date": "2026-11-06", "status": "FORMAL_AUXILIARY_NON_BINDING",
                       "latest": [{"episode_id": t["episode_id"], "formal_market_state": "趋势确认",
                                   "confirmed_core_industry_codes": ["S720401"], "status": "ASSESSED",
                                   "health": "放缓", "protection_status": "警戒", "protection_reason": "检查承接",
                                   "signals": ["RELATIVE_STRENGTH_DECAY"],
                                   "protection_change_vs_previous_observation": "WORSENED"}]}

    def test_full_report_always_appends_protection_without_changing_formal_tables(self):
        from unittest.mock import patch
        from scripts.render_trend_report import render_report
        formal = "### 完整趋势池\n\n原有正式表格\n\n### 当期新仓优先榜"
        with patch("scripts.render_trend_report.validate", return_value=[]), \
                patch("scripts.render_trend_report._render_tables", return_value=formal) as render_formal:
            for health, verified in [(self.health, True), (None, False)]:
                with self.subTest(verified=verified):
                    result = render_report(self.registry, {}, health, verified)
                    self.assertEqual(result, formal + "\n\n" + self.render(self.registry, health, verified))
                    self.assertIn("🟡 放缓 | 🟡 谨慎参与" if verified else "TREND_HEALTH_UNAVAILABLE", result)
            self.assertEqual(render_formal.call_count, 2)

    def test_verified_report(self):
        result = self.render(self.registry, self.health, True)
        for expected in ("趋势健康度与应对建议｜2026-11-06", "游戏－游戏Ⅲ", "🟡 放缓 | 🟡 谨慎参与 | 恶化", "相对强度衰减"):
            self.assertIn(expected, result)
        self.assertNotIn("候选", result)
        self.assertNotIn("TREND_HEALTH_UNAVAILABLE", result)

    def test_unverified_stale_and_missing_core_are_not_used(self):
        for health, verified in [(self.health, False), (None, False),
                                 (dict(self.health, trade_date="2026-11-05"), True),
                                 (dict(self.health, latest=[]), True)]:
            with self.subTest(health=health, verified=verified):
                result = self.render(self.registry, health, verified)
                self.assertIn("待评估", result)
                self.assertIn("TREND_HEALTH_UNAVAILABLE", result)
                self.assertNotIn("谨慎参与", result)
                self.assertNotIn("🟡 放缓", result)
        self.health["latest"][0]["confirmed_core_industry_codes"] = ["OTHER"]
        self.assertIn("TREND_HEALTH_UNAVAILABLE", self.render(self.registry, self.health, True))

    def test_unassessed_is_not_hold(self):
        row = self.health["latest"][0]
        row.update(status="INSUFFICIENT_HISTORY", health="待积累", protection_status="待评估", reason="历史不足")
        row.pop("protection_reason")
        row.pop("signals")
        result = self.render(self.registry, self.health, True)
        self.assertIn("| 待评估 | 待评估 | 不可比较 | 历史不足 |", result)
        self.assertNotIn("正常参与", result)

    def test_incomplete_observation_never_shows_a_partial_recommendation(self):
        for field in ("health", "protection_status"):
            with self.subTest(field=field):
                observation = self.health["latest"][0].copy()
                del observation[field]
                result = self.render(self.registry, dict(self.health, latest=[observation]), True)
                self.assertIn("| 待评估 | 待评估 | 不可比较 |", result)
                self.assertIn("TREND_HEALTH_UNAVAILABLE", result)
                self.assertNotIn("谨慎参与", result)
                self.assertNotIn("🟡 放缓", result)

    def test_commodity_and_empty_confirmed_set(self):
        self.registry["trends"][0]["trend_basis"] = "COMMODITY"
        self.assertIn("商品第一锚未评估", self.render(self.registry, self.health, True))
        self.registry["trends"][0]["market_state"] = "观察"
        self.assertIn("无已确认主题", self.render(self.registry))


if __name__ == "__main__":
    unittest.main()
