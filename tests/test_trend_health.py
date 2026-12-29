"""Regression tests: formal auxiliary health must never become a trend admission or trade gate."""
import json
from pathlib import Path
import tempfile
import unittest

from scripts import trend_health as mod


def metric(day, rel, momentum, b3=.9, b5=.9, b1=.9):
    return {"trade_date": day, "market_return_median_pct": 0.0,
            "industries": {"S720401": {"r": rel, "p": 1.0, "m3": momentum,
                                        "m5": 4.0, "b3": b3, "b5": b5,
                                        "b1": b1, "n": 14}}}


def industry():
    return dict(industry_code="S720401", industry_name="游戏", market_state="趋势确认",
                benefit_level="CORE", industry_lifecycle={"episodes": [
                    dict(episode_id="S720401#2026-11-02", d123_decision="CONFIRMED")]})


def theme(basis="A_SHARE"):
    return {"trend_basis": basis, "industry_assessments": [industry()]}


class HealthTest(unittest.TestCase):
    def test_small_sample_explains_pending_without_assigning_a_rating(self):
        dates = ["2026-11-02", "2026-11-03", "2026-11-04", "2026-11-05"]
        previous = {"schema_version": mod.SCHEMA, "sector_history": [metric(d, 1, 1) for d in dates[:-1]]}
        registry = {"trade_date": dates[-1], "status": "COMPLETE", "trends": [theme()]}
        other = dict(kind="industry", id="industry:S000001", sample_quality="OK", usable_count=10,
                     relative_1d_vs_market_median_pct=1, median_1d_pct=1, median_3d_pct=2,
                     median_5d_pct=3, breadth_3d=.5, breadth_5d=.6, advance_ratio=.6)
        for quality, n, used in (("SMALL_SAMPLE", 3, 3), ("LOW_SAMPLE", 2, 2), ("INSUFFICIENT", 8, 2)):
            row = dict(other, id="industry:S720401", member_count=n, usable_count=used, sample_quality=quality)
            sector = dict(trade_date=dates[-1], market_median_return_1d_pct=0, sectors=[row, other])
            result = mod.build(registry, sector, previous)
            item = mod.handoff_observation(industry(), result)
            self.assertEqual((item["health"], item["protection_status"]), ("未评估", "待评估"))
            self.assertEqual("样本较小" in item["reason"], n == used)
            self.assertEqual("缺少有效客观数据" in item["reason"], n != used)
            self.assertNotIn("health_rank", result["latest"][0])

    def test_game_day_5_decay_even_before_loss_of_breadth(self):
        days = [metric("2026-11-02", 7.458, .81), metric("2026-11-03", 2.939, 5.185),
                metric("2026-11-04", .213, 12.77), metric("2026-11-05", .165, 5.945)]
        result = mod.health_one(industry(), days)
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
        result = mod.health_one(industry(), days)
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
        result = mod.health_one(industry(), days)
        self.assertEqual(result["protection_status"], "退出")
        self.assertEqual(result["protection_color"], "RED")
        self.assertFalse(result["market_invalidation"])
        self.assertFalse(result["protection_is_trade_instruction"])

    def test_handoff_checks_each_label_against_its_own_rank(self):
        days = [metric("2026-11-0" + str(i), 0, 2) for i in range(3, 7)]
        days[-1]["industries"]["S720401"].update(r=-.1, b1=.2)
        row = mod.health_one(industry(), days)
        row["protection_change_vs_previous_observation"] = "NOT_COMPARABLE"
        health = dict(scope="SW3", latest=[row])
        item = mod.handoff_observation(industry(), health)
        self.assertEqual((item["health"], item["protection_status"]), ("正常/未触发", "警戒"))
        for field, value in (("protection_status", "退出"), ("health", "高风险")):
            with self.assertRaisesRegex(ValueError, "HEALTH_LABEL_RANK_MISMATCH"):
                mod.handoff_observation(industry(), dict(health, latest=[dict(row, **{field: value})]))

    def test_one_warning_is_not_exit(self):
        days = [metric("2026-11-03", 0.4, 2),
                metric("2026-11-04", 0.4, 2),
                metric("2026-11-05", 0.4, 2),
                metric("2026-11-06", 0.4, 2, b3=.5, b5=.9, b1=.9)]
        result = mod.health_one(industry(), days)
        self.assertEqual(result["protection_status"], "警戒")
        self.assertEqual(result["protection_color"], "YELLOW")

    def test_missing_history_and_commodity(self):
        self.assertEqual(mod.health_one(industry(), [metric("2026-11-06", 1, 3)])["health"], "待积累")
        self.assertEqual(mod.health_one(industry(), [metric("2026-11-06", 1, 3)])["protection_status"], "待评估")
        for basis in ("COMMODITY", "A_SHARE"):
            rows = mod.confirmed_industries({"trends": [theme(basis)]})
            self.assertEqual(list(rows), [industry()])

    def test_gap_is_not_four_consecutive_market_sessions(self):
        days = [metric("2026-11-19", 2, 3), metric("2026-11-20", 2, 3),
                metric("2026-11-26", 2, 3), metric("2026-11-27", 2, 3)]
        expected = ["2026-11-24", "2026-11-25", "2026-11-26", "2026-11-27"]
        result = mod.health_one(industry(), days, expected)
        self.assertEqual(result["status"], "INSUFFICIENT_HISTORY")
        days = [metric(d, 2, 3) for d in expected]
        self.assertEqual(mod.health_one(industry(), days, expected)["status"], "ASSESSED")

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
    episode = mod.industry_id(industry())

    def record(self, i, previous, rank=None, *, episode=None, pending=False):
        day = self.days[i]
        current = dict(theme(), episode_id=episode or self.episode)
        current["industry_assessments"][0]["industry_lifecycle"]["episodes"][0]["episode_id"] = current["episode_id"]
        rows = []
        if rank is not None or pending:
            row = {"episode_id": current["episode_id"]}
            if not pending:
                row.update(health_rank=rank, protection_rank=rank)
            rows.append(row)
        else:
            current["industry_assessments"][0]["market_state"] = "观察"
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
        fresh = self.record(6, prev, 0, episode="S720401#2026-12-14")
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
