"""Current independent contract: replay actual decisions, not historical rules."""
import copy
import json
from pathlib import Path
import tempfile
import unittest

from scripts.industry_lifecycle import industry_review_phase, industry_tracking_active, validate_industry_lifecycle
from scripts.render_trend_report import RUNTIME_SCRIPTS, export_research_bundle, render, render_report, research_input
from scripts.trend_research_boundary import (ARCHIVE_FIELD, CONTRACT, CONTRACT_FIELD, ENVIRONMENT,
                                             active_baseline, canonical_registry, assemble,
                                             member_review, publication_handoff_bytes, research_brief)
from scripts.validate_trend_publication_pair import build_handoff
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


def industry_snapshot(registry):
    from scripts.trend_research_boundary import THEME_MARKET_FIELDS, DECISION_FIELDS
    result = independent_snapshot(registry)
    result.update(schema_version=3)
    result.pop("priority_scores", None)
    result["trends"] = [t for t in result["trends"] if t["industry_assessments"]]
    for t in result["trends"]:
        t.pop("priority_rank", None)
        for field in THEME_MARKET_FIELDS:
            t.pop(field, None)
        audit = t["confirmation_audit"]
        for field in DECISION_FIELDS:
            audit.pop(field, None)
        audit.get("commodity_price_review", {}).pop("market_blockers", None)
    scan = result["scan_audit"]
    scan.pop("same_day_revisions", None)
    # These historical fixtures predate the roster. Exercise a valid empty discovery.
    scan.update(independent_discovery_by_direction={}, independent_discovery_count=0)
    gate = scan["state_migration_gate"]
    gate.pop("new_confirmation_reviews", None)
    for key in ("reviews", "exits"):
        gate[key] = [{k: r[k] for k in ("episode_id", "reason", "evidence")} for r in gate[key]]
    return result


def published(day="2026-12-08"):
    registry = industry_snapshot(json.loads((ARCHIVE / day / "trend_registry.json").read_text()))
    return registry, build_handoff(registry, pending_health(registry))


def pending_health(registry):
    from scripts.trend_health import confirmed_industries
    rows = [health_one(row, []) for row in confirmed_industries(registry)]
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


class IncrementalResearchTests(unittest.TestCase):
    def setUp(self):
        self.previous = json.loads((ARCHIVE / "2026-12-29/trend_registry.json").read_text())
        self.current = json.loads((ARCHIVE / "2026-12-30/trend_registry.json").read_text())
        self.draft = copy.deepcopy(self.current)
        scan = self.draft["scan_audit"]
        self.sha = scan["state_migration_gate"]["previous_registry_blob_sha"]
        scan["market_context"] = {k: self.current["trends"][0]["confirmation_audit"][k] for k in ENVIRONMENT}
        active = {t["episode_id"] for t in active_baseline(self.previous)[0]["trends"]}
        for t in self.draft["trends"]:
            for k in ENVIRONMENT:
                del t["confirmation_audit"][k]
            if t["episode_id"] in active:
                del t["supporting_evidence"], t["contrary_evidence"]
            for row in t["industry_assessments"]:
                ep, = row["industry_lifecycle"]["episodes"]
                if ep["trigger_trade_date"] == self.draft["trade_date"]:
                    continue
                for k in ("trigger_evidence", "trigger_trade_date", "state_history", "initial_discovery_basis"):
                    del ep[k]
                ep["state_history_append"] = {}
                if ep["d123_decision_trade_date"] and ep["d123_decision_trade_date"] < self.draft["trade_date"]:
                    for k in ("d123_stage", "d123_decision", "d123_decision_trade_date", "confirmation_evidence"):
                        del ep[k]

    def test_real_delta_restores_full_ledger_including_early_exit(self):
        original = copy.deepcopy(self.draft)
        previous = copy.deepcopy(self.previous)
        expected = assemble(self.previous, self.current, self.sha)
        actual = assemble(self.previous, self.draft, self.sha)
        self.assertEqual(actual, expected)
        self.assertEqual(actual["trends"], self.current["trends"])
        self.assertEqual(self.draft, original)
        self.assertEqual(self.previous, previous)

    def test_brief_keeps_active_scope_and_detail_is_available_without_archives(self):
        handoff = json.loads((ARCHIVE / "2026-12-30/trend_handoff.json").read_text())
        full = research_input(self.current, handoff)
        brief = research_input(self.current, handoff, compact=True)
        self.assertEqual(brief["market_context"], self.draft["scan_audit"]["market_context"])
        self.assertLess(len(json.dumps(brief, ensure_ascii=False)), .65 * len(json.dumps(full, ensure_ascii=False)))
        self.assertEqual(len(brief["active_industries"]), 27)
        for old, new in zip(full["active_industries"], brief["active_industries"], strict=True):
            self.assertEqual(new["assessment"], {k: v for k, v in old["assessment"].items()
                                                  if k != "industry_lifecycle"})
            for k in ("d123_stage", "d123_decision", "d123_decision_trade_date", "review_note", "core_reference"):
                self.assertEqual(new.get(k), old.get(k))
        self.assertNotIn("S461004", json.dumps(brief))
        detail = research_input(self.current, handoff, industry="S640101")
        machine, = detail["active_industries"]
        self.assertEqual(machine, next(r for r in full["active_industries"]
                                       if r["assessment"]["industry_code"] == "S640101"))
        self.assertEqual(next(r["repair_dates"] for r in brief["active_industries"]
                              if r["assessment"]["industry_code"] == "S640101"), ["2026-12-30"])
        with self.assertRaises(ValueError):
            research_input(self.current, handoff, industry="S461004")

    def test_brief_retains_daily_reasons_and_original_confirmation_through_repairs(self):
        handoff = json.loads((ARCHIVE / "2026-12-30/trend_handoff.json").read_text())
        full = research_input(self.current, handoff)
        brief = research_input(self.current, handoff, compact=True)
        themes = {t["episode_id"]: t for t in brief["active_themes"]}
        for old, item in zip(full["active_industries"], brief["active_industries"], strict=True):
            ep, = old["assessment"]["industry_lifecycle"]["episodes"]
            daily = {e["trade_date"]: e for e in ep["state_history"]}
            reasons = item.get("reason_by_date", {})
            self.assertNotIn(brief["trade_date"], reasons)
            self.assertEqual({**reasons, brief["trade_date"]: item["assessment"]["market_reason"]},
                             {day: e["reason"] for day, e in daily.items()})
            if ep["d123_decision"] != "CONFIRMED":
                self.assertNotIn("confirmation_evidence", item)
                continue
            self.assertEqual(item["confirmation_evidence"], ep["confirmation_evidence"])
            theme = themes[item["theme_episode_id"]]
            for fact in item["confirmation_evidence"]:
                self.assertEqual(fact["trade_date"], ep["d123_decision_trade_date"])
                self.assertNotIn(fact, theme["supporting_evidence"] + theme["contrary_evidence"])

    def test_brief_pairs_revised_state_with_reason_and_preserves_distinct_facts(self):
        handoff = json.loads((ARCHIVE / "2026-12-30/trend_handoff.json").read_text())
        view = research_input(self.current, handoff, industry="S230402")
        row = view["active_industries"][0]["assessment"]
        ep, = row["industry_lifecycle"]["episodes"]
        history = ep["state_history"]
        history.insert(1, dict(history[1], to="候选趋势", reason="同日修订前的判断"))
        row["market_reason"] = "另有当日验证条件"
        ep["confirmation_quote"] = {"trade_date": view["trade_date"], "industry_code": "S230402"}
        fact = ep["confirmation_evidence"][0]
        distinct = dict(fact, source="data/history_shards/0009.json")
        counter = dict(fact, direction="COUNTER", finding="同日反证")
        view["active_themes"][0]["supporting_evidence"].append(distinct)
        view["active_themes"][0]["contrary_evidence"].append(counter)
        original = copy.deepcopy(view)
        brief = research_brief(view)
        item, = brief["active_industries"]
        self.assertEqual(item["state_by_date"]["2026-12-29"], "观察")
        self.assertEqual(item["reason_by_date"]["2026-12-29"], history[2]["reason"])
        self.assertEqual(item["reason_by_date"][view["trade_date"]], history[-1]["reason"])
        self.assertEqual(item["confirmation_quote"], ep["confirmation_quote"])
        self.assertIn(distinct, brief["active_themes"][0]["supporting_evidence"])
        self.assertIn(counter, brief["active_themes"][0]["contrary_evidence"])
        self.assertEqual(view, original)

    def test_explicit_conflicts_do_not_get_repaired_by_assembly(self):
        theme = self.draft["trends"][0]
        theme["confirmation_audit"]["market_environment"] = "NORMAL"
        with self.assertRaisesRegex(ValueError, "conflicting_market_context"):
            assemble(self.previous, self.draft, self.sha)
        del theme["confirmation_audit"]["market_environment"]
        row = theme["industry_assessments"][0]
        ep, = row["industry_lifecycle"]["episodes"]
        ep["state_history"] = []
        with self.assertRaisesRegex(ValueError, "invalid_history_append"):
            assemble(self.previous, self.draft, self.sha)
        del ep["state_history"]
        ep["confirmation_evidence"] = []
        new = assemble(self.previous, self.draft, self.sha)["trends"][0]["industry_assessments"][0]
        prior = next(r for t in self.previous["trends"] for r in t["industry_assessments"]
                     if r["industry_code"] == row["industry_code"])
        errors = validate_industry_lifecycle(new, prior, self.draft["trade_date"])
        self.assertIn(row["industry_code"] + ":industry_confirmation_evidence_rewritten", errors)
        ep["episode_id"] = "S640101#2026-12-30"
        with self.assertRaisesRegex(ValueError, "identity_rewritten"):
            assemble(self.previous, self.draft, self.sha)


class PriorityReportTests(unittest.TestCase):
    def setUp(self):
        self.registry, _ = published()
        self.health = pending_health(self.registry)
        self.health["latest"][0].update(status="ASSESSED", health="正常/未触发", health_rank=0,
                                        protection_status="警戒", protection_rank=1, protection_reason="核验承接")
        self.handoff = build_handoff(self.registry, self.health)
        self.assertEqual(pair_gate(self.registry, self.handoff, self.health), [])

    def test_health_is_not_protection_and_pending_is_not_normal(self):
        report = render_report(self.registry, self.handoff, self.health, True)
        self.assertEqual(report.count("🟢 正常 | 🟡 谨慎参与"), 2)
        self.assertIn("待评估 | 待评估", report)
        self.assertIn("核验承接", report)

    def test_unverified_or_mismatched_health_falls_back_in_both_tables(self):
        for verified in (False, True):
            health = copy.deepcopy(self.health)
            if verified:
                health["latest"][0]["episode_id"] = "unrelated"
            report = render_report(self.registry, self.handoff, health, verified)
            self.assertIn("TREND_HEALTH_UNAVAILABLE", report)
            self.assertNotIn("🟢 正常", report)
            self.assertNotIn("🟡 谨慎参与", report)

    def test_each_routed_industry_shows_its_own_advice_at_the_same_rank(self):
        a, b = self.registry["trends"][:2]
        for k in ("industry_assessments", "industry_codes", "industry_names"):
            a[k].extend(b[k])
        self.registry["trends"].remove(b)
        h = build_handoff(self.registry, self.health)
        report = render_report(self.registry, h, self.health, True)
        self.assertEqual(report.count("| 1 | " + a["trend_name"]), 2)
        self.assertIn("🟢 正常 | 🟡 谨慎参与 | " + a["industry_names"][0], report)
        self.assertIn("待评估 | 待评估 | " + a["industry_names"][1], report)


class ActiveResearchBoundaryTests(unittest.TestCase):
    def test_member_review_binds_prices_to_codes_and_keeps_the_full_cohort(self):
        dates = ["2026-12-24", "2026-12-25", "2026-12-28"]
        header = dict(trade_date=dates[-1], dates=dates, day_columns=[
            "close", "prior_high", "prior_low", "return_pct", "excess_vs_market_pct", "volume_ratio_20d"])
        missing = [None] * 6
        row = dict(industry_id="industry:S640101", members=[
            ["002559", "亚威股份", [missing, missing, [8.16, 8.05, 7.73, 4.35, 3, 2]]],
            ["002248", "华东数控", [missing, [10.41, 10.29, 9.9, 3.069, 5.618, 1.272],
                                   [10.14, 10.73, 10.01, -2.59, -4, None]]]])
        codes = ["002248", "002559", "002248", "000410"]
        data = member_review(header, row, dates[-1], "S640101", codes, exclude=["002559"],
                             levels={"002248": (dates[0], "high")})
        first, _, last = data["series"]
        self.assertEqual(data["missing_codes"], ["000410"])
        self.assertEqual(first["sample"]["return_sample_size"], 0)
        self.assertIsNone(first["sample"]["median_excess_pct"])
        self.assertIn("华东数控(002248)收10.14，低于昨高10.73", last["facts"]["002248"]["quote"])
        self.assertIn("低于2026-12-24高10.29", last["facts"]["002248"]["quote"])
        self.assertIn("亚威股份(002559)收8.16，高于昨高8.05", last["facts"]["002559"]["quote"])
        self.assertEqual((last["sample"]["advancing_count"], last["sample"]["return_sample_size"]), (1, 2))
        self.assertEqual((last["remaining"]["advancing_count"], last["remaining"]["return_sample_size"]), (0, 1))
        self.assertEqual(last["sample"]["close_above_prior_day_high_count"], 1)
        self.assertEqual(last["remaining"]["close_above_prior_day_high_count"], 0)
        self.assertIsNone(last["remaining"]["median_volume_ratio"])
        self.assertEqual(last["remaining"]["median_excess_pct"], -4)
        row["members"][0][2][-1][0] = 8.05
        flat = member_review(header, row, dates[-1], "S640101", codes,
                             levels={"002559": ("2026-12-23", "low")})
        quote = flat["series"][-1]["facts"]["002559"]["quote"]
        self.assertIn("持平昨高", quote)
        self.assertEqual(flat["series"][-1]["sample"]["close_above_prior_day_high_count"], 0)
        self.assertIn("低待核", quote)
        for day, code in ((dates[0], "S640101"), (dates[-1], "S421102")):
            with self.assertRaises(ValueError):
                member_review(header, row, day, code, codes)

    def test_last_confirmed_sample_survives_repair_without_changing_handoff(self):
        registry, handoff = published("2026-12-30")
        machine = next(r for t in registry["trends"] for r in t["industry_assessments"]
                       if r["industry_code"] == "S640101")
        history = machine["industry_lifecycle"]["episodes"][-1]["state_history"]

        def reference():
            view = research_input(registry, handoff)
            return next(item for item in view["active_industries"]
                        if item["assessment"]["industry_code"] == "S640101").get("core_reference")

        self.assertIsNone(reference())
        history[0]["core_codes"] = ["000837"]
        history[-3]["core_codes"] = ["000837", "601882"]
        history[-1]["core_codes"] = ["002520"]  # today's downgrade cannot replace the original group
        self.assertEqual(reference(), {"trade_date": "2026-12-28", "codes": ["000837", "601882"]})
        history[-2]["core_codes"] = []
        self.assertIsNone(reference())
        self.assertEqual(build_handoff(registry, pending_health(registry)), handoff)

    def test_main_workflow_covers_runtime_and_stale_bundle_is_rejected(self):
        workflow = (ROOT / ".github/workflows/trend-health.yml").read_text()
        push = workflow.split("  push:", 1)[1].split("  workflow_dispatch:", 1)[0]
        for script in RUNTIME_SCRIPTS:
            self.assertIn("scripts/" + script, push)
        registry = ARCHIVE / "2026-12-29/trend_registry.json"
        handoff = registry.with_name("trend_handoff.json")
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "bundle"
            export_research_bundle(registry, handoff, path)
            export_research_bundle(registry, handoff, path, verify=True)
            for name in ("runtime/scripts/industry_lifecycle.py", "active_industry_input.json",
                         "runtime/trend_handoff.json", "source.json"):
                original = (path / name).read_bytes()
                (path / name).write_bytes(original + b" ")
                with self.assertRaisesRegex(ValueError, "RESEARCH_BUNDLE_MISMATCH"):
                    export_research_bundle(registry, handoff, path, verify=True)
                self.assertEqual((path / name).read_bytes(), original + b" ")
                (path / name).write_bytes(original)

    def test_repair_expiry_reuses_the_daily_archive(self):
        for day, name in (("2026-12-22", "综合乘用车"), ("2026-12-25", "机器人")):
            with self.subTest(day=day):
                registry, handoff = published(day)
                original = copy.deepcopy(registry)
                active, receipt = active_baseline(registry)
                theme = next(t for t in registry["trends"] if name in t["industry_names"])
                self.assertIn(theme["episode_id"], receipt["themes"])
                self.assertNotIn(theme["episode_id"], [t["episode_id"] for t in active["trends"]])
                self.assertEqual(render(registry, handoff).count(f"－{name} | 修复到期 |"), 1)
                self.assertEqual(registry, original)

    def test_next_close_archives_the_first_expiry_without_repeating_it(self):
        # This older ledger retained the same episodes beyond their third close.
        registry, handoff = published("2026-12-28")
        _, receipt = active_baseline(registry)
        dates = {r["industry_code"]: r["decision_trade_date"] for r in receipt["industries"]}
        self.assertEqual(dates["S280502"], "2026-12-22")
        self.assertEqual(dates["S640701"], "2026-12-25")
        report = render(registry, handoff)
        for name in ("综合乘用车", "机器人"):
            self.assertNotIn(f"－{name} |", report)

    def test_mixed_industries_and_recovery_at_close(self):
        registry, handoff = published("2026-12-28")
        report = render(registry, handoff)
        view = research_input(registry, handoff)
        bank = next(t for t in view["active_themes"] if "国有大型银行Ⅲ" in t["industry_names"])
        self.assertEqual(bank["industry_names"], ["国有大型银行Ⅲ", "股份制银行Ⅲ"])
        names = {r["assessment"]["industry_name"] for r in view["active_industries"]}
        for key in ("supporting_evidence", "contrary_evidence"):
            self.assertFalse({"S480401", "S480501"} & {f.get("industry_code") for f in bank[key]})
        for name in ("城商行Ⅲ", "农商行Ⅲ"):
            self.assertNotIn(name, names)
            self.assertEqual(report.count(f"－{name} | 修复到期 |"), 1)
        self.assertIn("机床工具", names)
        self.assertIn("－机床工具 | 趋势确认 |", report)
        self.assertIn("－保险Ⅲ | 观察 | D2验证中", report)
        self.assertNotIn("整主题", report)

    def test_third_day_can_be_corrected_but_earlier_expiry_cannot_reopen(self):
        registry, _ = published("2026-12-28")
        day = registry["trade_date"]
        for name, allowed in (("城商行Ⅲ", True), ("机器人", False)):
            old = next(r for t in registry["trends"] for r in t["industry_assessments"]
                       if r["industry_name"] == name)
            revised = copy.deepcopy(old)
            revised["market_state"] = "趋势确认"
            revised["industry_lifecycle"]["episodes"][0]["state_history"].append({
                "trade_date": day, "event": "same_day_revision",
                "from": old["market_state"], "to": "趋势确认"})
            errors = validate_industry_lifecycle(revised, old, day, same_day=True)
            if allowed:
                self.assertEqual(errors, [])
                self.assertTrue(industry_tracking_active(revised))
            else:
                self.assertIn("industry_already_expired", str(errors))

    def test_last_repair_archives_either_basis(self):
        registry, _ = published("2026-12-25")
        theme = next(t for t in registry["trends"] if "机器人" in t["industry_names"])
        registry["trends"] = [theme]
        for basis in ("A_SHARE", "COMMODITY"):
            theme["trend_basis"] = basis
            baseline, receipt = active_baseline(registry)
            self.assertFalse(baseline["trends"])
            self.assertEqual(receipt["themes"], [theme["episode_id"]])

    def test_summary_counts_unique_live_industries_and_separates_repairs(self):
        from scripts.render_trend_report import _pool_summary
        registry, handoff = published("2026-12-30")
        report = render(registry, handoff)
        self.assertIn("当前市场状态 | 首次验证 |", report)
        self.assertIn("在跟 27 个行业，趋势确认 5 个，候选趋势 5 个，观察 17 个", report)
        self.assertIn("首次验证 D1 共 12 个", report)
        pending = next(line for line in report.splitlines() if line.startswith("首次验证 D2"))
        self.assertIn("下个有效收盘到期", pending)
        self.assertIn("共 9 个", pending)
        self.assertIn("城商行Ⅲ", pending)
        self.assertNotIn("核力发电", pending)  # Historical D2 confirmation.
        self.assertIn("确认后修复 1/3 共 1 个，机床工具", report)
        rows = [a for t in registry["trends"] for a in t["industry_assessments"]
                if industry_tracking_active(a)]
        self.assertEqual(_pool_summary(rows+rows), _pool_summary(rows))
        self.assertIn("在跟 0 个行业", _pool_summary([]))

    def test_repair_progress_and_same_day_revision(self):
        for day, count in (("2026-12-23", 1), ("2026-12-24", 2)):
            registry, handoff = published(day)
            line = next(line for line in render(registry, handoff).splitlines() if "－机器人 |" in line)
            self.assertIn(f"修复 {count}/3", line)

    def test_research_view_excludes_theme_market_fields_even_at_cutover(self):
        from scripts.trend_research_boundary import THEME_MARKET_FIELDS, DECISION_FIELDS, research_view
        registry = json.loads((ARCHIVE / "2026-12-25/trend_registry.json").read_text())
        for t in research_view(registry)["active_themes"]:
            self.assertFalse(THEME_MARKET_FIELDS.intersection(t))
            self.assertFalse(DECISION_FIELDS.intersection(t["confirmation_audit"]))

    def test_research_view_excludes_ranks_without_mutating_records(self):
        registry, handoff = published()
        theme = registry["trends"][0]
        theme["change_reason"] = "D1订单居行业第一，列新仓第二。"
        theme["confirmation_audit"]["decision_reason"] = "第一季度交付增长，新仓优先榜第1名。"
        original = copy.deepcopy(registry)
        view = research_input(registry, handoff)["active_themes"][0]
        self.assertNotIn("priority_rank", view)
        self.assertEqual(view["change_reason"], "D1订单居行业第一，列新仓优先榜。")
        self.assertEqual(view["confirmation_audit"]["decision_reason"], "第一季度交付增长，新仓优先榜。")
        self.assertEqual(registry, original)

    def test_december_10_restaurant_comparison_does_not_assign_a_rank(self):
        before, draft = [industry_snapshot(json.loads((ARCHIVE / day / "trend_registry.json").read_text()))
                         for day in ("2026-12-09", "2026-12-10")]
        for book in (before, draft):
            book["trends"] = [t for t in book["trends"] if "S460902" in t["industry_codes"]]
        restaurant, = draft["trends"]
        self.assertIn("新仓第三的比较中落后于白酒", restaurant["change_reason"])
        self.assertFalse(restaurant["in_new_position_priority"])
        gate = draft["scan_audit"]["state_migration_gate"]
        gate.update(exits=[], reviews=[r for r in gate["reviews"] if r["episode_id"] == restaurant["episode_id"]])
        sha = gate["previous_registry_blob_sha"]
        # S460902 in the 2026-12-10 sector audit at db805ec9.
        series = [dict(trade_date=day, previous_observed_session_date=prev, return_sample_size=4,
                       advancing_count=up, advance_ratio=up / 4, median_1d_pct=median,
                       market_median_1d_pct=market, relative_1d_vs_market_median_pct=relative,
                       prior_range_sample_size=4, close_above_prior_day_high_count=high, close_below_prior_day_low_count=0)
                  for day, prev, up, median, market, relative, high in (
                      ("2026-12-09", "2026-12-08", 2, -.502, -1.323, .821, 1),
                      ("2026-12-10", "2026-12-09", 3, 4.911, 1.198, 3.712, 2))]
        sector = dict(id="industry:S460902", daily_structure=dict(series=series))
        audit = dict(trade_date=draft["trade_date"], industry_count=1, sectors=[sector])
        self.assertEqual(migration_gate(before, assemble(before, draft, sha), sha, sector_audit=audit), [])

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
        self.assertEqual(pair_gate(clean, handoff, health), [])
        if previous["schema_version"] == 3:
            self.assertEqual(build_handoff(clean, health), build_handoff(previous, health))
        else:
            with self.assertRaisesRegex(ValueError, "SW3_HANDOFF_REQUIRED"):
                build_handoff(clean, health)
        self.assertEqual(research_input(previous, handoff), research_input(clean, handoff))
        self.assertEqual(render_report(previous, handoff, health, True),
                         render_report(clean, handoff, health, True))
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

    def test_actual_close_assembly_cli_replay(self):
        """Replay actual Dec 7 -> Dec 8 decisions through the new CLI, no writes."""
        import hashlib
        import subprocess
        import sys
        import tempfile

        root = Path(__file__).resolve().parents[1]
        archive = root / "validation" / "archive"
        previous_path = archive / "2026-12-07" / "trend_registry.json"
        published_path = archive / "2026-12-08" / "trend_registry.json"
        published_handoff = published_path.with_name("trend_handoff.json")
        previous = industry_snapshot(json.loads(previous_path.read_text("utf-8")))
        original = industry_snapshot(json.loads(published_path.read_text("utf-8")))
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
        gate["exits"] = [r for r in gate["exits"] if r["episode_id"] in prior]
        with tempfile.TemporaryDirectory() as temp:
            previous_path = Path(temp) / "previous.json"
            previous_path.write_bytes(raw)
            previous_handoff = Path(temp) / "prior-handoff.json"
            previous_handoff.write_text(json.dumps(build_handoff(previous, pending_health(previous))))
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
            self.assertEqual(generated_handoff["schema_version"], 2)
            self.assertEqual(len(generated_handoff["signals"]), len(handoff["signals"]))
            for signal, frozen in zip(generated_handoff["signals"], handoff["signals"]):
                self.assertEqual(signal["industry_codes"], frozen["industry_codes"])
                self.assertTrue(all(i["protection_status"] == "待评估"
                                    for i in signal["industry_health"].values()))
            self.assertEqual(pair_gate(assembled, generated_handoff), [])
            self.assertEqual([{k: v for k, v in t.items() if k != "priority_rank"}
                              for t in assembled["trends"]], without_empty_audits(draft)["trends"])
            self.assertTrue(render(assembled, generated_handoff))
            self.assertEqual(migration_gate(previous, assembled, sha, sector_audit=priority_audit()), [])
            missing = copy.deepcopy(assembled)
            missing["trends"].pop(0)
            self.assertTrue(migration_gate(previous, missing, sha))
            wrong = copy.deepcopy(assembled)
            wrong["scan_audit"]["state_migration_gate"][ARCHIVE_FIELD]["themes"] = ["invented"]
            self.assertIn("active_baseline_archive_mismatch", migration_gate(previous, wrong, sha))
            wrong = copy.deepcopy(assembled)
            wrong["scan_audit"].pop(CONTRACT_FIELD)
            self.assertIn("independent_active_contract_required", migration_gate(previous, wrong, sha))
            self.assertIn("active_research_contract_required", pair_gate(wrong, generated_handoff))
            output.unlink()
            handoff_output.unlink()
            health_output.unlink()
            original_seed = seed.read_bytes()
            for scope in (None, "THEME"):
                invalid = json.loads(original_seed)
                if scope is None:
                    del invalid["scope"]
                else:
                    invalid["scope"] = scope
                seed.write_text(json.dumps(invalid))
                blocked = subprocess.run(command, cwd=root, capture_output=True, text=True)
                self.assertNotEqual(blocked.returncode, 0)
                self.assertIn("INVALID_PREVIOUS_HEALTH_SCOPE", blocked.stdout)
                self.assertFalse(any(path.exists() for path in (output, handoff_output, health_output)))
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
