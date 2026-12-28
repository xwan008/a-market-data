"""Current independent contract: replay actual decisions, not historical rules."""
import copy
from datetime import datetime, timedelta
import json
from pathlib import Path
import unittest
from unittest.mock import patch

from scripts.industry_lifecycle import industry_review_phase, industry_tracking_active, validate_industry_lifecycle
from scripts.render_trend_report import render, render_report, research_input
from scripts.trend_research_boundary import (ARCHIVE_FIELD, CONTRACT, CONTRACT_FIELD,
                                             active_baseline, assemble, canonical_registry, check_research_reasons,
                                             publication_handoff_bytes)
from scripts.validate_trend_publication_pair import build_handoff
from scripts import trend_registry as registry_engine
from scripts.trend_registry import validate as migration_gate
from scripts.trend_health import health_one, observation_file
from scripts.validate_trend_publication_pair import validate as pair_gate

ROOT = Path(__file__).resolve().parents[1]
ARCHIVE = ROOT / "validation/archive"


def independent_snapshot(registry):
    """Fixture projection only; production never imports this test helper."""
    result = copy.deepcopy(registry)
    result["trends"] = [t for t in result["trends"]
                        if all(a["industry_lifecycle"].get("episodes")
                               for a in t["industry_assessments"])]
    retained = {t["episode_id"] for t in result["trends"]}
    scan = result["scan_audit"]
    scan[CONTRACT_FIELD] = CONTRACT
    scan.pop("sw3_same_day_cutover", None)
    gate = scan["state_migration_gate"]
    gate["reviews"] = [r for r in gate["reviews"] if r["episode_id"] in retained]
    result.pop("invalidated_history", None)
    return result


def published(day="2026-12-08"):
    path = ARCHIVE / day
    return (independent_snapshot(json.loads((path / "trend_registry.json").read_text("utf-8"))),
            json.loads((path / "trend_handoff.json").read_text("utf-8")))


def pending_health(registry):
    rows = [health_one(t, []) for t in registry["trends"] if t["market_state"] == "趋势确认"]
    return observation_file(registry, {}, [], rows)


def priority_audit():
    """Controlled three-session reference for the archived Dec 8 decisions."""
    dates = ["2026-12-04", "2026-12-07", "2026-12-08"]
    series = [dict(trade_date=d, relative_1d_vs_market_median_pct=1, median_1d_pct=1,
                   median_volume_ratio_vs_prior_20d=1) for d in dates]
    rows = [dict(id="industry:" + code, kind="industry", sample_quality="OK",
                 daily_structure={"series": copy.deepcopy(series)}, usable_count=6,
                 relative_1d_vs_market_median_pct=1, median_1d_pct=1, advance_ratio=.5,
                 median_3d_pct=2, median_5d_pct=3, breadth_3d=.5, breadth_5d=.5)
            for code in ("S340501", "S370403")]
    return dict(trade_date=dates[-1], scan_scope="MAPPED_SW_LEVEL3_ONLY",
                market_median_return_1d_pct=0, sectors=rows, industry_count=len(rows))


def without_empty_audits(record):
    """Independent comparison oracle for the two optional, empty audit slots."""
    result = copy.deepcopy(record)
    def visit(value):
        if isinstance(value, dict):
            for key in list(value):
                if key in {"backfill_audit", "d123_backfill_audit"} and value[key] is None:
                    del value[key]
                else:
                    visit(value[key])
        elif isinstance(value, list):
            for item in value:
                visit(item)
    visit(result)
    return result


class MixedIndustryExitTests(unittest.TestCase):
    """Regroup archived SW3 histories to exercise simultaneous decisions."""

    @staticmethod
    def assign(theme, rows):
        theme["industry_assessments"] = rows
        theme["industry_codes"] = [r["industry_code"] for r in rows]
        theme["industry_names"] = [r["industry_name"] for r in rows]

    def setUp(self):
        self.old, _ = published("2026-12-25")
        self.new, _ = published("2026-12-28")
        self.gate = self.new["scan_audit"]["state_migration_gate"]
        self.sha = self.gate["previous_registry_blob_sha"]
        self.prior, self.theme = [
            next(t for t in reg["trends"] if "S480401" in t["industry_codes"])
            for reg in (self.old, self.new)]
        self.review = next(r for r in self.gate["reviews"] if r["episode_id"] == self.theme["episode_id"])
        self.rows = {r["industry_code"]: r for t in self.old["trends"] for r in t["industry_assessments"]}
        self.today = {r["industry_code"]: r for t in self.new["trends"] for r in t["industry_assessments"]}
        self.timeout = next(f for f in self.review["evidence"]
                            if f["industry_code"] == "S480401" and f["dimension"] == "MARKET_STRUCTURE")
        self.timeout.update(exit_reason_code="RECOVERY_TIMEOUT", industry_name="城商行Ⅲ")
        self.old["trends"] = [self.prior]
        self.new["trends"] = [self.theme]
        self.new.pop("priority_scores")
        self.gate.update(exits=[], new_confirmation_reviews=[], active_baseline_archive=active_baseline(self.old)[1])

    def check(self):
        return migration_gate(self.old, self.new, self.sha)

    def terminal_row(self):
        terminal = copy.deepcopy(self.rows["S370603"])
        day = self.new["trade_date"]
        terminal.update(evidence_trade_date=day, market_reason="首次验证到期，仍缺乏广度与相对强度共振。")
        ep = terminal["industry_lifecycle"]["episodes"][0]
        ep.update(d123_stage="D3", d123_decision="NOT_CONFIRMED", d123_decision_trade_date=day)
        ep["state_history"].append({"trade_date": day, "event": "daily_review", "from": "观察", "to": "观察"})
        return terminal

    def test_mixed_close_only_routes_confirmed_and_tracks_survivors(self):
        # Two still confirmed, one recovered, two pending, one D3, one timeout, one invalidated.
        kept = ["S480201", "S480301", "S640101", "S490201", "S420901"]
        self.assign(self.prior, [self.rows[c] for c in kept + ["S370603", "S480401", "S480501"]])
        terminal = self.terminal_row()
        self.assign(self.theme, [self.today[c] for c in kept] + [terminal])
        self.theme["in_new_position_priority"] = True
        self.review["evidence"].extend(f for r in self.gate["reviews"] if r != self.review
                                       for f in r["evidence"] if f.get("industry_code") in kept)
        self.gate["reviews"] = [self.review]
        self.assertEqual(self.check(), [])
        health = pending_health(self.new)
        handoff = build_handoff(self.new, health)
        self.assertEqual(pair_gate(self.new, handoff, health), [])
        self.assertEqual(handoff["signals"][0]["industry_codes"], kept[:3])
        view = research_input(self.new, handoff)
        self.assertEqual([x["assessment"]["industry_code"] for x in view["active_industries"]], kept)
        report = render(self.new, handoff)
        for text in ("－保险Ⅲ | 观察", "－高速公路 | 候选趋势", "－机床工具 | 趋势确认",
                     "－城商行Ⅲ | 修复到期", "－医疗研发外包 | D3未确认"):
            self.assertEqual(report.count(text), 1)
        self.assertNotIn("－农商行Ⅲ |", report)
        self.review["evidence"] = [f for f in self.review["evidence"]
                                   if not (f["industry_code"] == "S480501" and f["dimension"] == "MARKET_BREADTH")]
        self.assertIn("S480501:industry_exit_without_own_counter", str(self.check()))

    def test_watch_survives_sibling_timeout_but_cannot_keep_theme_confirmed(self):
        self.assign(self.prior, [self.rows["S480401"], self.rows["S490201"]])
        self.assign(self.theme, [self.today["S490201"]])
        for theme in (self.prior, self.theme):
            theme["confirmation_audit"]["core_industry_codes"] = ["S490201"]
        self.gate["reviews"] = [self.review]
        self.review["evidence"] = [self.timeout]
        self.assertIn("confirmed_without_confirmed_sw3", str(self.check()))
        for theme in (self.prior, self.theme):
            theme.update(market_state="观察", in_new_position_priority=False)
            theme["confirmation_audit"].update(decision_state="观察", specific_blocker="剩余行业尚待确认，当前广度不足以支持上调。")
            theme["state_history"][-1]["to"] = "观察"
        self.theme["state_history"][:len(self.prior["state_history"])] = self.prior["state_history"]
        self.review.update(previous_market_state="观察", proposed_market_state="观察")
        self.assertEqual(self.check(), [])
        handoff = build_handoff(self.new, pending_health(self.new))
        self.assertEqual(handoff["signals"], [])
        remaining, = research_input(self.new, handoff)["active_industries"]
        self.assertEqual((remaining["assessment"]["industry_code"], remaining["d123_stage"]), ("S490201", "D2"))

    def test_frozen_theme_allows_existing_d2_only_until_its_own_verdict(self):
        self.assign(self.prior, [self.rows["S480401"], self.rows["S420901"]])
        self.assign(self.theme, [self.today["S420901"]])
        for t in (self.prior, self.theme):
            t.update(d123_stage="D3", d123_decision="NOT_CONFIRMED", d123_decision_trade_date="2026-12-25",
                     market_state="观察", in_new_position_priority=False)
            t["confirmation_audit"].update(core_industry_codes=[], decision_state="观察",
                                           specific_blocker="已有行业尚在验证，主题首次判断未获确认。")
        self.review.update(previous_market_state="观察", proposed_market_state="观察", evidence=[self.timeout])
        self.gate["reviews"] = [self.review]
        self.assertEqual(self.check(), [])
        handoff = build_handoff(self.new, pending_health(self.new))
        self.assertEqual(handoff["signals"], [])
        remaining, = research_input(self.new, handoff)["active_industries"]
        self.assertEqual((remaining["assessment"]["industry_code"], remaining["d123_stage"]), ("S420901", "D2"))

        # No new pending sibling may roll the deadline forward.
        self.assign(self.theme, [self.today["S420901"], self.today["S730205"]])
        self.assertIn("pending_industry_cannot_extend_theme", str(self.check()))

    def test_market_exit_cannot_absorb_a_pending_sibling(self):
        self.assign(self.prior, [self.rows["S480501"], self.rows["S490201"]])
        facts = [f for f in self.review["evidence"] if f["industry_code"] == "S480501"]
        sibling = [f for r in self.gate["reviews"] for f in r["evidence"]
                   if f.get("industry_code") == "S490201"]
        exit_row = dict(self.review, decision="EXIT", proposed_market_state="失效",
                        exit_reason_code="MARKET_INVALIDATED", evidence=facts)
        self.gate.update(reviews=[], exits=[exit_row])
        self.new["trends"] = []
        self.assertIn("S490201:industry_exit_without_own_counter", str(self.check()))
        exit_row["evidence"] = facts + sibling
        self.assertEqual(self.check(), [])

    def test_archived_container_exit_cannot_replace_frozen_d3_with_market_exit(self):
        old, _ = published("2026-12-22")
        new, _ = published("2026-12-23")
        gate = new["scan_audit"]["state_migration_gate"]
        for code in ("S270105", "S630803"):
            with self.subTest(code=code):
                parent = next(t for t in old["trends"] if code in t["industry_codes"])
                prior = dict(old, trends=[parent])
                original = next(e for e in gate["exits"] if e["episode_id"] == parent["episode_id"])
                draft = copy.deepcopy(new)
                draft.update(trends=[], priority_scores={})
                closing = copy.deepcopy(original)
                draft["scan_audit"]["state_migration_gate"].update(
                    reviews=[], exits=[closing], new_confirmation_reviews=[],
                    active_baseline_archive=active_baseline(prior)[1])
                sha = gate["previous_registry_blob_sha"]
                self.assertEqual(migration_gate(prior, draft, sha), [])
                report = render(draft, build_handoff(draft, pending_health(draft)))
                self.assertIn(f"D3未确认（{parent['d123_decision_trade_date']}），本轮结束行业跟踪", report)
                closing.update(exit_reason_code="MARKET_INVALIDATED")
                closing.pop("d123_final_audit")
                self.assertIn("frozen_d3_exit_reason", str(migration_gate(prior, draft, sha)))

    def test_last_two_industries_expire_for_different_reasons(self):
        self.assign(self.prior, [self.rows["S480401"], self.rows["S370603"]])
        first_d3 = dict(self.timeout, industry_code="S370603", industry_name="医疗研发外包",
                        exit_reason_code="D3_NOT_CONFIRMED", finding="尚有局部承接，广度和相对强度不足，首次验证未通过。")
        self.new["trends"] = []
        closing = dict(self.review, decision="EXIT", exit_reason_code="RECOVERY_TIMEOUT",
                       proposed_market_state="失效", evidence=[self.timeout, first_d3])
        self.gate.update(reviews=[], exits=[closing])
        self.assertEqual(self.check(), [])
        # Same industry decisions under an already closed D3 verdict.
        self.prior.update(d123_stage="D3", d123_decision="NOT_CONFIRMED", market_state="观察",
                          d123_decision_trade_date="2026-12-25")
        closing.update(exit_reason_code="D3_NOT_CONFIRMED", previous_market_state="观察",
                       d123_final_audit=registry_engine.frozen_d3_verdict(self.prior))
        self.assertEqual(self.check(), [])
        handoff = build_handoff(self.new, pending_health(self.new))
        self.assertEqual(research_input(self.new, handoff)["active_themes"], [])
        report = render(self.new, handoff)
        for text in ("－城商行Ⅲ | 修复到期", "－医疗研发外包 | D3未确认（2026-12-28）",
                     "（整主题） | D3未确认（2026-12-25），本轮结束行业跟踪"):
            self.assertEqual(report.count(text), 1)
        for wrong in (dict(industry_name="其他"), dict(trade_date="2026-12-25"),
                      dict(exit_reason_code="RECOVERY_TIMEOUT"), dict(industry_code="S480401")):
            closing["evidence"] = [self.timeout, dict(first_d3, **wrong)]
            self.assertTrue(self.check())
        closing["evidence"] = [self.timeout]
        self.assertIn("S370603:industry_exit_without_own_counter", str(self.check()))
        closing["evidence"].append(first_d3)
        self.rows["S370603"]["industry_lifecycle"]["episodes"][0]["d123_stage"] = "D1"
        self.assertIn("invalid_industry_d3_exit", str(self.check()))

    def test_same_industry_cannot_resume_under_another_theme_on_exit_day(self):
        # A different theme's review cannot waive the third-close support requirement.
        self.assign(self.theme, self.theme["industry_assessments"][:2])
        self.gate["reviews"] = [self.review]
        self.assertEqual(self.check(), [])
        moved = self.today["S480401"]
        moved["market_state"] = "趋势确认"
        moved["industry_lifecycle"]["episodes"][0]["state_history"][-1]["to"] = "趋势确认"
        for registry, original in ((self.old, self.prior), (self.new, self.theme)):
            other = dict(original, episode_id="金融服务#2026-12-23", trend_name="金融服务")
            self.assign(other, original["industry_assessments"][:2] + ([moved] if registry is self.new else []))
            registry["trends"].append(other)
        self.gate["reviews"].append(dict(self.review, episode_id=other["episode_id"], evidence=[]))
        self.assertIn("S480401:cross_theme_industry_exit_conflict", str(self.check()))
        self.assign(other, self.theme["industry_assessments"])
        self.assertEqual(self.check(), [])

    def test_same_day_whole_exit_retains_first_d3_and_earlier_timeout_once(self):
        # Close with a D2 survivor, an unconfirmed D3 and a repair timeout.
        terminal = self.terminal_row()
        self.assign(self.prior, [self.rows[c] for c in ("S490201", "S370603", "S480401")])
        self.assign(self.theme, [self.today["S490201"], terminal])
        for t in (self.prior, self.theme):
            t.update(market_state="观察", in_new_position_priority=False)
            t["confirmation_audit"].update(core_industry_codes=[], decision_state="观察",
                                           specific_blocker="最后一个存续行业仍在验证，缺少独立的持续承接。")
        counters = [f for r in self.gate["reviews"] for f in r["evidence"]
                    if f.get("industry_code") == "S490201"]
        self.review.update(previous_market_state="观察", proposed_market_state="观察", evidence=[self.timeout])
        self.gate["reviews"] = [self.review]
        self.assertEqual(self.check(), [])

        draft = copy.deepcopy(self.new)
        draft["trends"] = []
        stamp = datetime.fromisoformat(self.new["generated_at"]) + timedelta(minutes=5)
        draft["generated_at"] = stamp.isoformat()
        reason = "最后一个行业经同日复核出现市场结构及广度反证，结束主题跟踪。"
        closing = dict(self.review, decision="EXIT", exit_reason_code="MARKET_INVALIDATED",
                       proposed_market_state="失效", evidence=counters, reason=reason)
        draft["scan_audit"]["same_day_revisions"] = [dict(
            previous_registry_blob_sha=self.sha, previous_generated_at=self.new["generated_at"],
            revised_at=draft["generated_at"], reason=reason, changes=[], exits=[closing])]
        revised = assemble(self.new, draft, self.sha)
        self.assertNotIn("industry_assessments", closing)
        with patch.object(registry_engine, "datetime", wraps=datetime) as clock:
            clock.now.return_value = stamp + timedelta(seconds=1)
            self.assertEqual(migration_gate(self.new, revised, self.sha), [])
            handoff = build_handoff(revised, pending_health(revised))
            self.assertEqual(handoff["signals"], [])
            self.assertEqual(research_input(revised, handoff)["active_industries"], [])
            report = render(revised, handoff)
            self.assertEqual(report.count("－城商行Ⅲ | 修复到期"), 1)
            self.assertEqual(report.count("－医疗研发外包 | D3未确认（2026-12-28）"), 1)
            self.assertIn(terminal["market_reason"], report)
            receipt = revised["scan_audit"]["same_day_revisions"][-1]["exits"][0]
            self.assertEqual(receipt["industry_assessments"], [terminal])
            for wrong in ([], [terminal, terminal], [dict(terminal, market_reason="改写原结论")]):
                receipt["industry_assessments"] = wrong
                self.assertTrue(migration_gate(self.new, revised, self.sha))

    def test_single_receipt_same_day_only_for_pure_timeout(self):
        self.assign(self.theme, self.theme["industry_assessments"][:3])
        self.gate["reviews"] = [self.review]
        original = copy.deepcopy(self.new)
        facts = original["scan_audit"]["state_migration_gate"]["reviews"][0]["evidence"]
        for f in facts:
            f.pop("exit_reason_code", None)
        revised = copy.deepcopy(original)
        t = revised["trends"][0]
        self.assign(t, t["industry_assessments"][:2])
        stamp = datetime.fromisoformat(original["generated_at"]) + timedelta(minutes=5)
        revised["generated_at"] = stamp.isoformat()
        reason = "城商行修复期满仍未确认，只保留已确认的大行与股份行。"
        event = {"trade_date": revised["trade_date"], "from": "趋势确认", "to": "趋势确认",
                 "event": "same_day_revision", "reason": reason}
        t["state_history"].append(event)
        change = dict(event, episode_id=t["episode_id"], evidence=[self.timeout])
        revised["scan_audit"]["same_day_revisions"] = [
            dict(previous_registry_blob_sha=self.sha, previous_generated_at=original["generated_at"],
                 revised_at=stamp.isoformat(), reason=reason, changes=[change])]
        with patch.object(registry_engine, "datetime", wraps=datetime) as clock:
            clock.now.return_value = stamp + timedelta(seconds=1)
            self.assertEqual(migration_gate(original, revised, self.sha), [])
            handoff = build_handoff(revised, pending_health(revised))
            self.assertEqual(render(revised, handoff).count("－城商行Ⅲ | 修复到期"), 1)
            change["evidence"] = [dict(self.timeout, exit_reason_code="D3_NOT_CONFIRMED")]
            self.assertIn("invalid_industry_d3_exit", str(migration_gate(original, revised, self.sha)))
            change["evidence"] = [self.timeout]
            t["industry_assessments"][0]["market_reason"] += "同时改判另一个行业。"
            self.assertIn("same_day_revision_evidence_insufficient", str(migration_gate(original, revised, self.sha)))


class PriorityReportTests(unittest.TestCase):
    def setUp(self):
        self.registry, _ = published()
        self.health = pending_health(self.registry)
        self.health["latest"][0].update(status="ASSESSED", health="正常/未触发",
                                        protection_status="警戒", protection_reason="核验承接")
        self.handoff = build_handoff(self.registry, self.health)
        self.assertEqual(pair_gate(self.registry, self.handoff, self.health), [])

    def test_health_is_not_protection_and_pending_is_not_normal(self):
        report = render_report(self.registry, self.handoff, self.health, True)
        priority, protection = report.split("### 当期新仓优先榜")[1].split("### 趋势健康度与应对建议")
        self.assertIn("| 排名 | 方向 | 趋势健康度 | 应对建议 | 交接行业 |", priority)
        self.assertIn("| 1 | 白酒消费修复 | 🟢 正常 | 🟡 谨慎参与 | 白酒Ⅲ |", priority)
        self.assertIn("| 2 | 线下药店盈利改善 | 待评估 | 待评估 | 线下药店 |", priority)
        self.assertNotIn("未触发", priority)
        self.assertNotIn("警戒", priority)
        self.assertIn("| 趋势健康度 | 应对建议 | 保护状态变化 | 判断依据 |", protection)
        self.assertIn("| 白酒消费修复－白酒Ⅲ | 🟢 正常 | 🟡 谨慎参与 |", protection)
        self.assertIn("| 待评估 | 待评估 | 不可比较 |", protection)
        self.assertNotIn("健康度辅助检查", report)

    def test_report_displays_each_assessed_label_in_published_order(self):
        for value, status, display in (
                ("正常/未触发", "持有", "🟢 正常 | 🟢 正常参与"),
                ("放缓", "警戒", "🟡 放缓 | 🟡 谨慎参与"),
                ("衰减", "防御", "🟠 衰减 | 🟠 暂缓参与"),
                ("高风险", "防御", "🔴 高风险 | 🟠 暂缓参与"),
                ("高风险", "退出", "🔴 高风险 | 🔴 退出预警")):
            with self.subTest(health=value, protection=status):
                self.health["latest"][0].update(health=value, protection_status=status)
                handoff = build_handoff(self.registry, self.health)
                inputs = (self.registry, handoff, self.health)
                before = copy.deepcopy(inputs)
                report = render_report(self.registry, handoff, self.health, True)
                self.assertEqual(inputs, before)
                self.assertIn(f"| 1 | 白酒消费修复 | {display} | 白酒Ⅲ |", report)
                self.assertIn(f"| 白酒消费修复－白酒Ⅲ | {display} |", report)
                self.assertIn("| 2 | 线下药店盈利改善 | 待评估 | 待评估 | 线下药店 |", report)

    def test_unverified_or_mismatched_health_falls_back_in_both_tables(self):
        other = copy.deepcopy(self.health)
        other["latest"][0]["health"] = "高风险"
        for health, verified in [(self.health, False), (None, True), (other, True)]:
            with self.subTest(verified=verified, missing=health is None):
                report = render_report(self.registry, self.handoff, health, verified)
                self.assertIn("| 1 | 白酒消费修复 | 待评估 | 待评估 | 白酒Ⅲ |", report)
                self.assertIn("| 白酒消费修复－白酒Ⅲ | 待评估 | 待评估 | 不可比较 |", report)
                self.assertNotIn("谨慎参与", report)
                self.assertNotIn("🟢 正常", report)
                self.assertIn("TREND_HEALTH_UNAVAILABLE", report)

    def test_one_row_per_direction_and_only_covered_industries(self):
        first, second = self.registry["trends"][:2]
        for field in ("industry_codes", "industry_names", "industry_assessments"):
            first[field].extend(copy.deepcopy(second[field]))
        second["in_new_position_priority"] = False
        second["priority_exclusion_reason"] = "本轮未入新仓优先榜，仍保留保护观察。"
        handoff = build_handoff(self.registry, self.health)
        report = render_report(self.registry, handoff, self.health, True)
        priority, protection = report.split("### 当期新仓优先榜")[1].split("### 趋势健康度与应对建议")
        self.assertEqual(priority.count("| 1 |"), 1)
        self.assertIn("🟢 正常 | 🟡 谨慎参与 | 白酒Ⅲ、线下药店（两项仅适用于白酒Ⅲ，其余待评估） |", priority)
        self.assertIn(second["trend_name"], protection)
        first["in_new_position_priority"] = False
        first["priority_exclusion_reason"] = second["priority_exclusion_reason"]
        empty = build_handoff(self.registry, self.health)
        report = render_report(self.registry, empty, self.health, True)
        self.assertIn("本轮无入选方向。", report)
        self.assertIn("| 白酒消费修复－白酒Ⅲ | 🟢 正常 | 🟡 谨慎参与 |", report)


class ActiveResearchBoundaryTests(unittest.TestCase):
    def test_report_shows_whole_theme_exit_once_with_original_date(self):
        registry, handoff = published()
        gate = registry["scan_audit"]["state_migration_gate"]
        gate["reviews"][0]["exit_reason_code"] = "D3_NOT_CONFIRMED"
        registry["scan_audit"]["same_day_revisions"] = [{"changes": [
            {"episode_id": "普通修订#2026-12-01", "exit_reason_code": "D3_NOT_CONFIRMED"}]}]
        gate["exits"] = [{"episode_id": "独立退出主题#2026-12-01", "exit_reason_code": "D3_NOT_CONFIRMED",
                         "d123_final_audit": {"d123_decision_trade_date": "2026-12-03"},
                         "reason": "最后一个行业的实际结构和广度均已失效"}]
        tables = render_report(registry, handoff)
        self.assertEqual(tables.count("（整主题）"), 1)
        self.assertIn("独立退出主题（整主题）", tables)
        self.assertIn("D3未确认（2026-12-03），本轮结束行业跟踪", tables)

    def test_only_assignment_phrases_are_removed_and_inapplicable_reasons_omitted(self):
        registry, handoff = published()
        t = registry["trends"][0]
        t["state_history"][-1]["reason"] = "连续第二日，产量并列第一，维持确认并列第三优先。"
        t["priority_exclusion_reason"] = "旧判断已不适用"
        view = research_input(registry, handoff)["active_themes"][0]
        self.assertEqual(view["state_history"][-1]["reason"], "连续第二日，产量并列第一，维持确认。")
        self.assertNotIn("priority_exclusion_reason", view)
        self.assertIn("并列第三优先", t["state_history"][-1]["reason"])

    def test_research_view_excludes_ranks_without_mutating_records(self):
        registry, handoff = published()
        theme = registry["trends"][0]
        theme["change_reason"] = "D1订单居行业第一，列新仓第二。"
        theme["confirmation_audit"]["decision_reason"] = "第一季度交付增长，新仓优先榜第1名。"
        theme["state_history"][-1]["reason"] = "新仓第三顺位。"
        original = copy.deepcopy(registry)
        view = research_input(registry, handoff)["active_themes"][0]
        self.assertNotIn("priority_rank", view)
        self.assertEqual(view["change_reason"], "D1订单居行业第一，列新仓优先榜。")
        self.assertEqual(view["confirmation_audit"]["decision_reason"], "第一季度交付增长，新仓优先榜。")
        self.assertEqual(view["state_history"][-1]["reason"], "新仓优先榜。")
        self.assertEqual(registry, original)

    def test_new_reasons_cannot_assign_positions_or_rewrite_history(self):
        previous, _ = published()
        theme = previous["trends"][0]
        theme["change_reason"] = "列新仓第一。"
        theme["state_history"][-1]["reason"] = "新仓排名第2位。"
        proposal = copy.deepcopy(previous)
        check_research_reasons(previous, proposal)
        proposal["trade_date"] = "2026-12-09"
        with self.assertRaisesRegex(ValueError, "manual_priority_rank_in_change_reason"):
            check_research_reasons(previous, proposal)
        current = proposal["trends"][0]
        current["change_reason"] = "D2确认，第一季度订单增长，进入新仓优先榜。"
        check_research_reasons(previous, proposal)
        current["state_history"].append({"reason": "新仓优先级排名：1。"})
        with self.assertRaisesRegex(ValueError, "manual_priority_rank_in_reason"):
            check_research_reasons(previous, proposal)
        current["state_history"].pop()
        current["confirmation_audit"]["decision_reason"] = "新仓第一。"
        with self.assertRaisesRegex(ValueError, "manual_priority_rank_in_decision_reason"):
            check_research_reasons(previous, proposal)

    def test_position_in_industry_reasons_is_checked_by_industry_on_revision(self):
        previous, _ = published()
        row = previous["trends"][0]["industry_assessments"][0]
        row["market_reason"] = "新仓第2名（重点）。"
        proposal = copy.deepcopy(previous)
        current = proposal["trends"][0]["industry_assessments"][0]
        current["benefit_reason"] = "第一季度收入增长，订单行业排名第一。"
        check_research_reasons(previous, proposal)
        for phrase in ("**新仓第一**", "新仓排名第 1 名。", "新仓第2名（重点）。", "新仓排在首位。"):
            current["benefit_reason"] = phrase
            with self.subTest(phrase=phrase), self.assertRaisesRegex(ValueError, "manual_priority_rank_in_benefit_reason"):
                check_research_reasons(previous, proposal)
        current["benefit_reason"] = "行业排名第一。"
        current["industry_code"] = "S999999"
        with self.assertRaisesRegex(ValueError, "manual_priority_rank_in_market_reason"):
            check_research_reasons(previous, proposal)

    def test_additional_theme_fields_survive_research_projection(self):
        previous, handoff = published()
        source = previous["trends"][0]
        source["research_context"] = {"sources": ["A", "B"], "verified": False}
        source["confirmation_audit"]["source_detail"] = {"date": previous["trade_date"]}
        original = copy.deepcopy(previous)
        clean = canonical_registry(previous)
        view = research_input(previous, handoff)
        self.assertTrue(view["active_themes"])
        for themes in (clean["trends"], view["active_themes"]):
            self.assertEqual(themes[0]["research_context"], source["research_context"])
            self.assertEqual(themes[0]["confirmation_audit"]["source_detail"],
                             source["confirmation_audit"]["source_detail"])
        self.assertEqual(clean, without_empty_audits(previous))
        self.assertEqual(previous, original)

    def test_current_pair_and_health_are_invariant(self):
        previous = json.loads((ROOT / "research/trend_registry.json").read_text("utf-8"))
        handoff = json.loads((ROOT / "research/trend_handoff.json").read_text("utf-8"))
        health = json.loads((ROOT / "research/trend_health.json").read_text("utf-8"))
        untouched = copy.deepcopy(previous)
        clean = canonical_registry(previous)
        self.assertEqual(clean, without_empty_audits(previous))
        self.assertEqual(canonical_registry(clean), clean)
        self.assertEqual(previous, untouched)
        self.assertEqual(pair_gate(previous, handoff), [])
        self.assertEqual(pair_gate(clean, handoff), [])
        self.assertEqual(build_handoff(clean, health), build_handoff(previous, health))
        self.assertEqual(research_input(previous, handoff), research_input(clean, handoff))
        self.assertEqual(render_report(previous, handoff, health, True),
                         render_report(clean, handoff, health, True))
        for original, projected in zip(previous["trends"], clean["trends"]):
            self.assertEqual(health_one(original, health["sector_history"]),
                             health_one(projected, health["sector_history"]))
        self.assertEqual(previous, untouched)

    def test_nonempty_audit_is_never_silently_discarded(self):
        previous, handoff = published()
        for level in ("theme", "industry"):
            invalid = copy.deepcopy(previous)
            theme = invalid["trends"][0]
            if level == "theme":
                theme["d123_backfill_audit"] = {"unverified": True}
            else:
                theme["industry_assessments"][0]["industry_lifecycle"]["episodes"][0]["backfill_audit"] = {"unverified": True}
            clean = canonical_registry(invalid)
            self.assertEqual(clean, without_empty_audits(invalid))
            self.assertTrue(pair_gate(clean, handoff))
            with self.assertRaises(ValueError):
                research_input(clean, handoff)

    def test_same_day_revision_does_not_count_empty_fields_as_changes(self):
        path = ARCHIVE / "2026-12-11"
        previous = json.loads((path / "trend_registry.json").read_text("utf-8"))
        health = pending_health(previous)
        handoff_raw = json.dumps(build_handoff(previous, health), ensure_ascii=False).encode()
        revised = copy.deepcopy(previous)
        day = previous["trade_date"]
        stamp = (datetime.fromisoformat(previous["generated_at"]) + timedelta(minutes=5)).isoformat()
        revised["generated_at"] = stamp
        theme = revised["trends"][0]
        state = theme["market_state"]
        evidence = next(r["evidence"] for r in previous["scan_audit"]["state_migration_gate"]["reviews"]
                        if r["episode_id"] == theme["episode_id"])
        reason = "测试同日补充核验：保持当日真实研究结论与优先顺序。"
        theme["change_reason"] = reason
        theme["state_history"].append({"trade_date": day, "from": state, "to": state,
                                      "event": "same_day_revision", "reason": reason})
        sha = "a" * 40
        revised["scan_audit"]["same_day_revisions"] = [{
            "previous_registry_blob_sha": sha, "previous_generated_at": previous["generated_at"],
            "revised_at": stamp, "reason": reason,
            "changes": [{"episode_id": theme["episode_id"], "from": state, "to": state,
                         "reason": reason, "evidence": evidence}]
        }]
        with patch.object(registry_engine, "datetime", wraps=datetime) as clock:
            clock.now.return_value = datetime.fromisoformat(stamp) + timedelta(minutes=1)
            self.assertEqual(migration_gate(previous, revised, sha), [])
            self.assertEqual(migration_gate(previous, canonical_registry(revised), sha), [])
            ranked = copy.deepcopy(revised)
            ranked["trends"][0]["industry_assessments"][0]["market_reason"] += "新仓第二。"
            self.assertIn("manual_priority_rank_in_market_reason", str(migration_gate(previous, ranked, sha)))
            # A revision draft may omit all program-owned ranks. No extra
            # revision event is required for a theme whose only change is rank.
            unranked = copy.deepcopy(revised)
            for t in unranked["trends"]:
                t.pop("priority_rank", None)
            self.assertEqual(migration_gate(previous, unranked, sha), [])
            unranked["trends"][1]["in_new_position_priority"] = False
            self.assertTrue(migration_gate(previous, unranked, sha))
        self.assertEqual(publication_handoff_bytes(build_handoff(canonical_registry(revised), health), handoff_raw),
                         handoff_raw)

    def test_same_day_unchanged_handoff_retains_exact_bytes(self):
        registry, _ = published()
        prior = build_handoff(registry, pending_health(registry))
        raw = json.dumps(prior, ensure_ascii=False).encode("utf-8")
        revised = copy.deepcopy(registry)
        revised["generated_at"] = "2026-12-08T21:00:00+08:00"
        self.assertEqual(publication_handoff_bytes(build_handoff(revised, pending_health(revised)), raw), raw)
        self.assertEqual(pair_gate(revised, json.loads(raw)), [])
        # Changed priorities must generate new handoff bytes, including a legitimate empty route.
        for trend in revised["trends"]:
            trend["in_new_position_priority"] = False
        changed = publication_handoff_bytes(build_handoff(revised, pending_health(revised)), raw)
        self.assertNotEqual(changed, raw)
        self.assertEqual(json.loads(changed)["signals"], [])
        revised["trade_date"] = "2026-12-09"
        self.assertNotEqual(publication_handoff_bytes(build_handoff(revised, pending_health(revised)), raw), raw)

    def test_real_snapshot_preserves_exact_active_industry_rows(self):
        previous, handoff = published()
        original = copy.deepcopy(previous)
        view = research_input(previous, handoff)
        expected = [(t["episode_id"], without_empty_audits(r)) for t in previous["trends"]
                    for r in t["industry_assessments"] if industry_tracking_active(r)]
        actual = [(x["theme_episode_id"], x["assessment"]) for x in view["active_industries"]]
        self.assertEqual(actual, expected)
        self.assertEqual(len(actual), 5)
        self.assertEqual(previous, original)
        self.assertNotIn(ARCHIVE_FIELD, view)
        self.assertEqual({x["d123_decision"] for x in view["active_industries"]},
                         {"PENDING", "CONFIRMED"})

    def test_natural_expiry_and_shared_evidence(self):
        previous, _ = published()
        theme = previous["trends"][0]
        row = copy.deepcopy(previous["trends"][2]["industry_assessments"][0])
        code = row["industry_code"]
        episode = row["industry_lifecycle"]["episodes"][0]
        episode.update(d123_stage="D3", d123_decision="NOT_CONFIRMED",
                       d123_decision_trade_date=previous["trade_date"])
        theme["industry_assessments"].append(row)
        theme["industry_codes"].append(code)
        theme["industry_names"].append(row["industry_name"])
        # Synthetic terminal row checks projection only, not market verdict.
        active_code = theme["industry_assessments"][0]["industry_code"]
        mixed = {"industry_code": active_code, "finding": "共享证据"}
        theme["supporting_evidence"] = [mixed, {"industry_code": code, "finding": "已到期"}]
        baseline, receipt = active_baseline(previous)
        self.assertNotIn(code, baseline["trends"][0]["industry_codes"])
        self.assertEqual(receipt["industries"][0]["industry_code"], code)
        from scripts.trend_research_boundary import research_view
        self.assertEqual(research_view(previous)["active_themes"][0]["supporting_evidence"], [mixed])

    def test_old_pair_and_old_industry_rejected(self):
        path = ARCHIVE / "2026-12-08"
        legacy = json.loads((path / "trend_registry.json").read_text("utf-8"))
        handoff = json.loads((path / "trend_handoff.json").read_text("utf-8"))
        self.assertIn("active_research_contract_required", pair_gate(legacy, handoff))
        row = legacy["trends"][0]["industry_assessments"][0]
        self.assertTrue(validate_industry_lifecycle(row, None, legacy["trade_date"]))
        with self.assertRaises(ValueError):
            research_input(legacy, handoff)

    def test_invalid_pair_blocks_render(self):
        registry, handoff = published()
        handoff["signals"][0]["industry_display_names"] = ["错误"]
        with self.assertRaises(ValueError):
            render(registry, handoff)

    def test_replay_confirmed_industry_timeouts(self):
        # Dec 24 carries the corrected Dec 23 observation as well as the initial close.
        for start, end, code, name, path in (
            ("2026-12-21", "2026-12-22", "S280502", "综合乘用车", ["候选趋势"] * 3),
            ("2026-12-24", "2026-12-25", "S640701", "机器人", ["观察", "候选趋势", "观察"]),
        ):
            with self.subTest(industry=name):
                previous, handoff = published(start)
                current, _ = published(end)
                item = next(x for x in research_input(previous, handoff)["active_industries"]
                            if x["assessment"]["industry_code"] == code)
                self.assertEqual(item["recovery_days"], 2)
                self.assertIn("修复 2/3", render(previous, handoff))
                eid = item["theme_episode_id"]
                gate = current["scan_audit"]["state_migration_gate"]
                sha = gate["previous_registry_blob_sha"]
                self.assertIn(code + ":industry_recovery_expired", migration_gate(previous, current, sha))

                # Isolate this theme and reuse its actual closing evidence for every sibling.
                trend = next(t for t in current["trends"] if t["episode_id"] == eid)
                names = dict(zip(trend["industry_codes"], trend["industry_names"]))
                row = next(a for a in trend["industry_assessments"] if a["industry_code"] == code)
                history = row["industry_lifecycle"]["episodes"][0]["state_history"]
                closes = {h["trade_date"]: h["to"] for h in history}
                self.assertEqual(list(closes.values())[-4:], ["趋势确认", *path])
                previous["trends"] = [t for t in previous["trends"] if t["episode_id"] == eid]
                review = next(r for r in gate["reviews"] if r["episode_id"] == eid)
                for fact in review["evidence"]:
                    if fact["dimension"] == "MARKET_STRUCTURE":
                        fact.update(exit_reason_code="RECOVERY_TIMEOUT", industry_name=names[fact["industry_code"]])
                review.update(decision="EXIT", proposed_market_state="失效", exit_reason_code="RECOVERY_TIMEOUT",
                              reason="全部行业三个交易日未恢复趋势确认，本轮修复到期。")
                gate.update(reviews=[], exits=[review], new_confirmation_reviews=[],
                            active_baseline_archive=active_baseline(previous)[1])
                current.update(trends=[], priority_scores={})
                self.assertEqual(migration_gate(previous, current, sha), [])
                handoff = build_handoff(current, pending_health(current))
                self.assertEqual(research_input(current, handoff)["active_industries"], [])
                report = render(current, handoff)
                self.assertEqual(report.count(f"－{name} | 修复到期 |"), 1)
                self.assertNotIn("D3未确认", report)

    def test_actual_close_assembly_cli_replay(self):
        """Replay actual Dec 7 -> Dec 8 decisions through the new CLI, no writes."""
        import hashlib
        import subprocess
        import sys
        import tempfile

        root = Path(__file__).resolve().parents[1]
        archive = root / "validation" / "archive"
        previous_path = archive / "2026-12-07" / "trend_registry.json"
        previous_handoff = previous_path.with_name("trend_handoff.json")
        published_path = archive / "2026-12-08" / "trend_registry.json"
        published_handoff = published_path.with_name("trend_handoff.json")
        previous = independent_snapshot(json.loads(previous_path.read_text("utf-8")))
        original = independent_snapshot(json.loads(published_path.read_text("utf-8")))
        handoff = json.loads(published_handoff.read_text("utf-8"))
        raw = json.dumps(previous, ensure_ascii=False, indent=2).encode("utf-8")
        sha = hashlib.sha1(b"blob " + str(len(raw)).encode() + bytes([0]) + raw).hexdigest()
        original["scan_audit"]["state_migration_gate"]["previous_registry_blob_sha"] = sha
        base, receipt = active_baseline(previous)
        prior = {t["episode_id"]: t for t in base["trends"]}
        retired = set(receipt["themes"])
        original["trends"][0]["additional_research"] = {"confidence": 0, "notes": []}
        draft = copy.deepcopy(original)
        draft["trends"] = [t for t in draft["trends"] if t["episode_id"] not in retired]
        gate = draft["scan_audit"]["state_migration_gate"]
        gate["reviews"] = [r for r in gate["reviews"] if r["episode_id"] not in retired]
        expected_histories = {}
        for theme in draft["trends"]:
            old = prior.get(theme["episode_id"])
            if old is None:
                continue
            expected_histories[theme["episode_id"]] = copy.deepcopy(theme["state_history"])
            n = len(old["state_history"])
            self.assertEqual(theme["state_history"][:n], old["state_history"])
            theme["state_history_append"] = theme.pop("state_history")[n:]
            removed = {r["industry_code"] for r in receipt["industries"]
                       if r["theme_episode_id"] == theme["episode_id"]}
            theme["industry_assessments"] = [a for a in theme["industry_assessments"]
                                             if a["industry_code"] not in removed]
            identities = [(c, n) for c, n in zip(theme["industry_codes"], theme["industry_names"])
                          if c not in removed]
            theme["industry_codes"] = [c for c, _ in identities]
            theme["industry_names"] = [n for _, n in identities]
            audit = theme["confirmation_audit"]
            audit["core_industry_codes"] = [c for c in audit["core_industry_codes"] if c not in removed]
            surge = old.get("surge_followup")
            if surge:
                if surge["decision"] == "PENDING":
                    theme["surge_followup"]["sessions_append"] = theme["surge_followup"].pop("sessions")[len(surge["sessions"]):]
                else:
                    theme.pop("surge_followup", None)
        for exit_review in gate["exits"]:
            old = prior[exit_review["episode_id"]]
            surge = old.get("surge_followup")
            if surge and surge["decision"] == "PENDING":
                final = exit_review["d123_final_audit"]["surge_followup"]
                final["sessions_append"] = final.pop("sessions")[len(surge["sessions"]):]
        with tempfile.TemporaryDirectory() as temp:
            previous_path = Path(temp) / "previous.json"
            previous_path.write_bytes(raw)
            draft_path = Path(temp) / "draft.json"
            output = Path(temp) / "assembled.json"
            handoff_output = Path(temp) / "handoff.json"
            health_output = Path(temp) / "health.json"
            seed = Path(temp) / "previous-health.json"
            seed.write_text(json.dumps(pending_health(previous)))
            audit = Path(temp) / "sector.json"
            audit.write_text(json.dumps(priority_audit()))
            draft_path.write_text(json.dumps(draft, ensure_ascii=False), encoding="utf-8")
            command = [sys.executable, str(root / "scripts" / "trend_research_boundary.py"),
                       "--previous", str(previous_path), "--previous-handoff", str(previous_handoff),
                       "--previous-blob-sha", sha, "--draft", str(draft_path),
                       "--previous-health", str(seed), "--sector-audit", str(audit),
                       "--health-output", str(health_output),
                       "--output", str(output), "--handoff-output", str(handoff_output)]
            result = subprocess.run(command, cwd=root, capture_output=True, text=True)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertEqual(json.loads(result.stdout), {"status": "PASS"})
            assembled = json.loads(output.read_text("utf-8"))
            generated_handoff = json.loads(handoff_output.read_text("utf-8"))
            health = json.loads(health_output.read_bytes())
            self.assertEqual(pair_gate(assembled, generated_handoff, health), [])
            routes = copy.deepcopy(generated_handoff)
            for signal in routes["signals"]:
                self.assertEqual(signal.pop("theme_health")["protection_status"], "待评估")
            self.assertEqual(routes, {**handoff, "source": {"task": handoff["source"]["task"]}})
            self.assertEqual(pair_gate(assembled, generated_handoff), [])
            self.assertEqual(render_report(assembled, generated_handoff),
                             render_report(original, handoff))
            expected = [(t["episode_id"], without_empty_audits(a)) for t in original["trends"]
                        for a in t["industry_assessments"] if industry_tracking_active(a)]
            actual = [(t["episode_id"], a) for t in assembled["trends"]
                      for a in t["industry_assessments"] if industry_tracking_active(a)]
            self.assertEqual(actual, expected)
            for theme in assembled["trends"]:
                if theme["episode_id"] in expected_histories:
                    self.assertEqual(theme["state_history"], expected_histories[theme["episode_id"]])
            self.assertEqual(assembled["scan_audit"]["state_migration_gate"]["exits"],
                             original["scan_audit"]["state_migration_gate"]["exits"])
            # The pre-cutover replay keeps the prior valid scope; the real
            # December 8 research projection applies the authorized cleanup.
            self.assertEqual(len(research_input(original, handoff)["active_industries"]), 5)
            self.assertEqual(assembled["trends"], without_empty_audits(original)["trends"])
            self.assertTrue(render(assembled, generated_handoff))
            self.assertEqual(migration_gate(previous, assembled, sha), [])
            # Current independent gate must reject silent active-theme removal,
            # rewritten evidence history and forged expiry receipts.
            missing = copy.deepcopy(assembled)
            gone = missing["trends"].pop(0)["episode_id"]
            self.assertIn(gone + ":active_silently_removed", migration_gate(previous, missing, sha))
            wrong = copy.deepcopy(assembled)
            wrong["scan_audit"]["state_migration_gate"][ARCHIVE_FIELD]["themes"] = ["invented"]
            self.assertIn("active_baseline_archive_mismatch", migration_gate(previous, wrong, sha))
            wrong = copy.deepcopy(assembled)
            wrong["trends"][0]["state_history"][0]["to"] = "观察"
            self.assertIn(wrong["trends"][0]["episode_id"] + ":history_rewritten", migration_gate(previous, wrong, sha))
            wrong = copy.deepcopy(assembled)
            wrong["scan_audit"].pop(CONTRACT_FIELD)
            self.assertIn("independent_active_contract_required", migration_gate(previous, wrong, sha))
            self.assertIn("active_research_contract_required", pair_gate(wrong, handoff))
            output.unlink()
            handoff_output.unlink()
            health_output.unlink()
            original_seed = seed.read_bytes()
            seed.unlink()
            blocked = subprocess.run(command, cwd=root, capture_output=True, text=True)
            self.assertNotEqual(blocked.returncode, 0)
            self.assertIn("PREVIOUS_HEALTH_UNAVAILABLE", blocked.stdout)
            self.assertFalse(any(path.exists() for path in (output, handoff_output, health_output)))
            seed.write_bytes(original_seed)
            command[command.index("--previous-blob-sha") + 1] = "0" * 40
            blocked = subprocess.run(command, cwd=root, capture_output=True, text=True)
            self.assertNotEqual(blocked.returncode, 0)
            self.assertFalse(output.exists())
            self.assertFalse(handoff_output.exists())
            self.assertFalse(health_output.exists())
        print("ACTIVE_ASSEMBLY_CLI_REPLAY_OK: 2026-12-07 -> 2026-12-08")


if __name__ == "__main__":
    unittest.main()
