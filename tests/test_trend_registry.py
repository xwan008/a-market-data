import copy
import json
import unittest
from datetime import datetime
from unittest.mock import mock_open, patch
from test_trend_industry_report import published, ARCHIVE
from scripts.trend_research_boundary import assemble, active_baseline, bind_confirmation_quotes
from scripts import industry_lifecycle as lifecycle
from scripts import trend_registry as engine

SHA="a"*40
OLD="2026-10-16"
DAY="2026-10-19"

def fact(d,direction="COUNTER",impact="NORMAL",date=DAY):
    return {"dimension":d,"direction":direction,"impact":impact,"trade_date":date,
            "source":"https://example.org/report","finding":"有独立可靠来源且经本轮核对的行情和产业证据"}

def bank_pair():
    before = json.loads((ARCHIVE / "2026-12-25/trend_registry.json").read_text())
    after, _ = published("2026-12-28")
    for book in (before, after):
        book["trends"] = [t for t in book["trends"] if "城商行Ⅲ" in t["industry_names"]]
    gate = after["scan_audit"]["state_migration_gate"]
    gate.update(previous_registry_blob_sha=SHA, exits=[],
                reviews=[r for r in gate["reviews"] if r["episode_id"] == before["trends"][0]["episode_id"]])
    return before, assemble(before, after, SHA)


class TrendRegistryTests(unittest.TestCase):
    def test_optional_program_snapshot_never_selects_or_changes_an_industry(self):
        from test_theme_evidence import build_sectors, report, sample_data
        before, draft = bank_pair()
        latest, index, structure, catalog, _ = sample_data()
        latest["trade_date"] = structure["reference_trade_date"] = draft["trade_date"]
        _, audit, _ = build_sectors(latest, index, structure)
        draft["scan_audit"].update(independent_discovery_by_direction={}, independent_discovery_count=0)
        snap = report(latest, index, structure, catalog, audit)
        original = copy.deepcopy(draft)
        self.assertEqual(engine.validate(before, draft, SHA, sector_audit=audit), [])
        self.assertEqual(engine.validate(before, draft, SHA, snapshot=snap, sector_audit=audit), [])
        self.assertEqual(draft, original)
        for bad in (dict(snap, schema_version=2), dict(snap, crosscheck_shortlist=[])):
            self.assertEqual(engine.validate(before, draft, SHA, snapshot=bad, sector_audit=audit),
                             ["snapshot_invalid"])

    def test_frozen_directions_count_once_and_do_not_change_selection(self):
        before, draft = bank_pair()
        scan = draft["scan_audit"]
        scan["independent_discovery_by_direction"] = {
            "银行": ["S480201", "S480301"], "高股息": ["S480201"]}
        scan.pop("independent_discovery_count")
        proposed = assemble(before, draft, SHA)
        self.assertEqual(proposed["scan_audit"]["independent_discovery_count"], 2)
        self.assertEqual(proposed["trends"], draft["trends"])
        audit = dict(trade_date=proposed["trade_date"], industry_count=2,
                     sectors=[{"id": "industry:S480201"}, {"id": "industry:S480301"}])
        self.assertEqual(engine.validate(before, proposed, SHA, sector_audit=audit), [])
        for key, value in (("independent_discovery_count", 3),
                           ("independent_discovery_frozen_at", None),
                           ("independent_discovery_frozen_at", OLD + "T18:30:00+08:00"),
                           ("independent_discovery_by_direction", None),
                           ("independent_discovery_by_direction", {"银行": ["S999999"], "高股息": []}),
                           ("independent_discovery_by_direction", {"银行": ["S480201"] * 2, "高股息": []})):
            invalid = copy.deepcopy(proposed)
            invalid["scan_audit"][key] = value
            self.assertIn("independent_discovery_invalid", engine.validate(before, invalid, SHA, sector_audit=audit))

    def test_compact_only_identical_disposition_text_on_new_close(self):
        before, draft = bank_pair()
        raw = json.loads((ARCHIVE / "2026-12-29/trend_registry.json").read_text())
        rows = raw["scan_audit"]["candidate_disposition_audit"]
        extra = dict(rows[0], industry_assessment="独立的产业传导判断", missing_evidence="尚缺具体产能数据")
        draft["scan_audit"]["candidate_disposition_audit"] = rows + [extra]
        original = copy.deepcopy(draft)
        compact = assemble(before, draft, SHA)["scan_audit"]["candidate_disposition_audit"]
        self.assertEqual(draft, original)
        self.assertEqual(len(compact), len(rows) + 1)
        for old, new in zip(rows + [extra], compact):
            self.assertEqual(old["supporting_evidence"], new["supporting_evidence"])
            kept = [e["finding"] for e in new["supporting_evidence"]] + list(new.values())
            for key in old.keys() - new.keys():
                self.assertIn(old[key], kept)
        self.assertNotIn("market_assessment", compact[0])
        self.assertNotIn("industry_assessment", compact[0])
        self.assertNotIn("missing_evidence", compact[0])
        self.assertEqual(compact[-1]["industry_assessment"], extra["industry_assessment"])
        self.assertEqual(compact[-1]["missing_evidence"], extra["missing_evidence"])

    def test_local_strength_and_leader_divergence_do_not_promote_archived_industries(self):
        def rows(day):
            book = json.loads((ARCHIVE / day / "trend_registry.json").read_text())
            return {a["industry_code"]: a for t in book["trends"] for a in t["industry_assessments"]}

        day = "2026-12-29"
        prior, current = rows("2026-12-28"), rows(day)
        # Same-day main-board samples. Only the review notes are supplemented.
        for code, note, counts, stage in (
            ("S710402", "行业上涨6/8，天融信、启明星辰、三六零，核心上涨3/3。",
             [(False, 6, 8), (True, 3, 3)], "D1"),
            ("S730205", "行业上涨7/8，长飞未过昨高，通鼎和永鼎仍走强，核心2/3上涨。",
             [(False, 7, 8), (True, 2, 3)], "D2"),
        ):
            with self.subTest(code=code):
                row = dict(current[code], market_reason=note)
                self.assertCountEqual(lifecycle._advancing_counts(row["market_reason"]), counts)
                self.assertEqual(lifecycle.validate_industry_lifecycle(row, prior.get(code), day), [])
                self.assertEqual(lifecycle.industry_review_phase(row)[:2], (stage, "PENDING"))
                self.assertFalse(lifecycle.industry_route_confirmed(row))

    def test_shipping_continuity_keeps_d1_and_requires_separate_confirmation(self):
        # The model supplies the basis. Earlier price action must not backdate D1.
        book = json.loads((ARCHIVE / "2026-12-30/trend_registry.json").read_text())
        day = book["trade_date"]
        row = next(a for t in book["trends"] for a in t["industry_assessments"]
                   if a["industry_code"] == "S421101")
        ep, = row["industry_lifecycle"]["episodes"]
        ep["initial_discovery_basis"] = "CONTINUING_STRUCTURE"
        first, = ep["state_history"]
        reason = "28日招商轮船、中远海能走强，29日行业中位持平但两股继续上涨，30日放量突破。"
        row["market_reason"] = first["reason"] = reason
        ep["trigger_evidence"]["finding"] = reason
        self.assertEqual(lifecycle.validate_industry_lifecycle(row, None, day), [])
        self.assertEqual(lifecycle.industry_review_phase(row), ("D1", "PENDING", None))
        self.assertFalse(lifecycle.industry_route_confirmed(row))

        row["market_state"] = first["to"] = "趋势确认"
        ep.update(d123_decision="CONFIRMED", d123_decision_trade_date=day)
        evidence = dict(ep["trigger_evidence"], source="data/research/sector_discovery_audit.json", impact="NORMAL")
        ep["confirmation_evidence"] = [
            ep["trigger_evidence"],
            dict(evidence, dimension="MARKET_BREADTH", finding="上涨15/18"),
            dict(evidence, dimension="RELATIVE_STRENGTH", finding="当日中位+1.754%、相对市场+2.895个百分点"),
        ]
        self.assertEqual(lifecycle.validate_industry_lifecycle(row, None, day), [])
        ep["initial_discovery_basis"] = "ONE_DAY_SURGE"
        self.assertIn(f"S421101:{ep['episode_id']}:industry_surge_must_observe",
                      lifecycle.validate_industry_lifecycle(row, None, day))

    def test_missing_profit_wording_prompts_review_without_overruling_facts(self):
        missing = fact("INDUSTRY_FUNDAMENTALS", date="2026-11-10")
        missing["finding"] = "板块上涨但尚未形成覆盖全链的订单、利润兑现闭环"
        self.assertTrue(engine._valid_evidence(missing, "2026-11-10"))
        self.assertTrue(engine._pseudo_counter_gap(missing))
        adverse = fact("INDUSTRY_FUNDAMENTALS", date="2026-11-10")
        adverse["finding"] = "核心产品价格同比下降，上市公司毛利率明显恶化"
        self.assertTrue(engine._valid_evidence(adverse, "2026-11-10"))
        old = fact("INDUSTRY_FUNDAMENTALS", date="2026-11-09")
        old["finding"] = missing["finding"]
        self.assertTrue(engine._valid_evidence(old, "2026-11-10"))
        before, proposed = bank_pair()
        theme = proposed["trends"][0]
        theme["contrary_evidence"] = [dict(missing, trade_date=proposed["trade_date"])]
        self.assertEqual(engine.validate(before, proposed, SHA), [])
        self.assertIn(theme["episode_id"] + ":missing_proof_mislabeled_counter",
                      engine.review_warnings(proposed))


    def test_positive_quote_warns_without_keyword_gate(self):
        quote = ("空调有效样本4只：当日+1.414%、相对主板映射样本中位+2.780个百分点、"
                 "当日广度75.00%、3日+4.605%/广度75.00%、5日+2.990%/"
                 "广度75.00%、量比1.133。")
        self.assertTrue(engine._positive_only_market_snapshot(quote))
        counter = fact("MARKET_STRUCTURE", date="2026-11-18")
        counter["finding"] = quote
        self.assertTrue(engine._valid_evidence(counter, "2026-11-18"))
        before, proposed = bank_pair()
        theme = proposed["trends"][0]
        theme["confirmation_audit"]["strongest_counter"] = quote
        review = proposed["scan_audit"]["state_migration_gate"]["reviews"][0]
        review["evidence"].append(dict(counter, trade_date=proposed["trade_date"]))
        self.assertEqual(engine.validate(before, proposed, SHA), [])
        notes = engine.review_warnings(proposed)
        self.assertIn(theme["episode_id"] + ":positive_market_snapshot_as_counter", notes)
        self.assertIn(theme["episode_id"] + ":positive_snapshot_as_strongest_counter", notes)
        counter["direction"] = "SUPPORT"
        self.assertTrue(engine._valid_evidence(counter, "2026-11-18"))
        counter["direction"] = "COUNTER"
        counter["trade_date"] = "2026-11-16"
        self.assertTrue(engine._valid_evidence(counter, "2026-11-18"))
        self.assertFalse(engine._positive_only_market_snapshot(
            "空调当日+1.605%、相对市场中位+3.299个百分点、上涨广度75.00%、"
            "3日+0.985%、5日-0.050%、量比0.923。"))
        self.assertFalse(engine._positive_only_market_snapshot(
            quote + "但核心龙头跌破关键支撑位，结构已失效。"))

    def test_cutover_preserves_independent_histories_and_archives_only_expiries(self):
        before, after = bank_pair()
        self.assertEqual(engine.validate(before, after, SHA), [])
        baseline, receipt = active_baseline(after)
        self.assertEqual(baseline["trends"][0]["industry_codes"], ["S480201", "S480301"])
        self.assertEqual([r["industry_code"] for r in receipt["industries"]], ["S480401", "S480501"])
        for field in ("market_state", "d123_stage", "state_history", "surge_followup"):
            invalid = copy.deepcopy(after)
            invalid["trends"][0][field] = before["trends"][0].get(field)
            self.assertIn("theme_market_fields_forbidden", str(engine.validate(before, invalid, SHA)))
        after["trends"][0]["industry_assessments"][0]["industry_lifecycle"]["episodes"][0]["state_history"][0]["from"] = "观察"
        self.assertTrue(engine.validate(before, after, SHA))

    def test_first_d3_and_repair_limit_are_independent_in_one_group(self):
        before, after = bank_pair()
        prior = json.loads((ARCHIVE / "2026-12-25/trend_registry.json").read_text())
        close = json.loads((ARCHIVE / "2026-12-28/trend_registry.json").read_text())
        # Combine an actual D2 pending row with the bank rows to exercise simultaneous deadlines.
        theme = next(t for t in prior["trends"] if "磁性材料" in t["industry_names"])
        terminal = next(r for r in close["scan_audit"]["state_migration_gate"]["exits"]
                        if r["episode_id"] == theme["episode_id"])
        for book in (before, after):
            for k in ("industry_assessments", "industry_codes", "industry_names"):
                book["trends"][0][k].extend(copy.deepcopy(theme[k]))
        day = after["trade_date"]
        row = after["trends"][0]["industry_assessments"][-1]
        ep = row["industry_lifecycle"]["episodes"][0]
        ep["state_history"].append({"trade_date": day, "event": "daily_review",
                                    "from": row["market_state"], "to": "观察", "reason": terminal["reason"]})
        ep.update(d123_stage="D3", d123_decision="NOT_CONFIRMED", d123_decision_trade_date=day)
        row.update(market_state="观察", market_reason=terminal["reason"], evidence_trade_date=day)
        facts = after["scan_audit"]["state_migration_gate"]["reviews"][0]["evidence"]
        self.assertIn(row["industry_code"] + ":industry_expiry_evidence_missing",
                      engine.validate(before, after, SHA))
        facts.extend(terminal["evidence"])
        self.assertEqual(engine.validate(before, after, SHA), [])
        live, receipt = active_baseline(after)
        self.assertEqual(live["trends"][0]["industry_codes"], ["S480201", "S480301"])
        self.assertEqual(len(receipt["industries"]), 3)
        stale = copy.deepcopy(after)
        for item in stale["scan_audit"]["state_migration_gate"]["reviews"][0]["evidence"]:
            if item.get("industry_code") == "S480401":
                item["trade_date"] = before["trade_date"]
        self.assertEqual(engine.validate(before, stale, SHA), ["S480401:industry_expiry_evidence_missing"])
        ep.update(d123_decision="PENDING", d123_decision_trade_date=None)
        self.assertTrue(engine.validate(before, after, SHA))

    def test_gold_downgrade_uses_industry_evidence_without_reopening_first_confirmation(self):
        before, after = [published("2026-12-" + day)[0] for day in ("22", "23")]
        for book in (before, after):
            book["trends"] = [t for t in book["trends"] if t["trend_basis"] == "COMMODITY"]
        group, = after["trends"]
        gate = after["scan_audit"]["state_migration_gate"]
        gate.update(previous_registry_blob_sha=SHA, exits=[],
                    reviews=[r for r in gate["reviews"] if r["episode_id"] == group["episode_id"]])
        proposed = assemble(before, after, SHA)
        self.assertEqual(engine.validate(before, proposed, SHA), [])
        gold, = group["industry_assessments"]
        self.assertEqual(gold["market_state"], "观察")
        self.assertEqual(lifecycle.industry_repair_dates(gold), ["2026-12-23"])
        self.assertFalse(lifecycle.industry_route_confirmed(gold))
        proposed["scan_audit"]["state_migration_gate"]["reviews"][0]["evidence"] = []
        self.assertIn("S240401:core_downgrade_without_own_counter", engine.validate(before, proposed, SHA))

    def test_commodity_has_the_same_market_path_and_no_price_override(self):
        before, after = bank_pair()
        group = after["trends"][0]
        group["trend_basis"] = "COMMODITY"
        sample, _ = self._foreign_commodity_price_case()
        group["confirmation_audit"].update(driver_type="COMMODITY", **sample["confirmation_audit"])
        self.assertEqual(engine.validate(before, after, SHA), [])
        self.assertEqual(len(active_baseline(after)[1]["industries"]), 2)
        group["industry_assessments"][0]["benefit_level"] = "RELATED"
        self.assertIn("S480201:confirmed_without_direct_benefit", engine.validate(before, after, SHA))

    def test_cross_theme_market_is_shared_but_benefit_is_per_link(self):
        from scripts.trend_priority import eligible_industries
        from scripts.trend_health import confirmed_industries
        before, after = bank_pair()
        group = after["trends"][0]
        indirect = copy.deepcopy(group)
        now = after["trade_date"]
        indirect.update(trend_name="第二条产业逻辑", episode_id="第二条产业逻辑#" + now,
                        first_seen_trade_date=now, in_new_position_priority=False)
        for row in indirect["industry_assessments"]:
            row["benefit_level"] = "RELATED"
        after["trends"].insert(0, indirect)
        self.assertEqual(engine.validate(before, after, SHA), [])
        self.assertEqual(confirmed_industries(after), eligible_industries(group))
        self.assertEqual(eligible_industries(indirect), [])
        indirect["industry_assessments"][0]["market_state"] = "观察"
        self.assertIn("cross_theme_industry_lifecycle_mismatch", engine.validate(before, after, SHA))

    def test_no_empty_container_or_silent_withdrawal(self):
        before, after = bank_pair()
        group = after["trends"][0]
        gate = after["scan_audit"]["state_migration_gate"]
        review, = gate["reviews"]
        group.update(industry_codes=[], industry_names=[], industry_assessments=[])
        self.assertIn("sw3_route_or_identity_mismatch", str(engine.validate(before, after, SHA)))
        after["trends"] = []
        self.assertTrue(engine.validate(before, after, SHA))
        gate.update(reviews=[], exits=[review])
        review["evidence"] = []
        for code in before["trends"][0]["industry_codes"]:
            self.assertIn(code + ":industry_exit_without_own_counter", engine.validate(before, after, SHA))
            review["evidence"].extend(dict(fact(k, impact="STRUCTURAL", date=after["trade_date"]),
                                           industry_code=code) for k in ("MARKET_STRUCTURE", "MARKET_BREADTH"))
        self.assertEqual(engine.validate(before, after, SHA), [])

    def test_reconfirmation_needs_own_same_day_support_without_rewriting_first_verdict(self):
        before, after = bank_pair()
        row = after["trends"][0]["industry_assessments"][2]
        ep, = row["industry_lifecycle"]["episodes"]
        row["market_state"] = ep["state_history"][-1]["to"] = "趋势确认"
        review, = after["scan_audit"]["state_migration_gate"]["reviews"]
        code = row["industry_code"]
        # The sibling has full support. The restored bank has a breadth counter.
        error = code + ":industry_reconfirmation_support_missing"
        self.assertIn(error, engine.validate(before, after, SHA))
        support = dict(fact("MARKET_BREADTH", "SUPPORT", date=before["trade_date"]), industry_code=code)
        review["evidence"].append(support)
        self.assertIn(error, engine.validate(before, after, SHA))
        support["trade_date"] = after["trade_date"]
        self.assertEqual(engine.validate(before, after, SHA), [])
        self.assertEqual(lifecycle.industry_repair_dates(row), [])
        self.assertEqual(lifecycle.industry_review_phase(row),
                         lifecycle.industry_review_phase(before["trends"][0]["industry_assessments"][2]))

    def test_same_day_repair_revision_is_scoped_and_does_not_consume_another_day(self):
        _, before = bank_pair()
        after = copy.deepcopy(before)
        group = after["trends"][0]
        day = after["trade_date"]
        after["generated_at"] = day + "T20:00:00+08:00"
        row = group["industry_assessments"][2]
        row["market_state"] = "趋势确认"
        ep = row["industry_lifecycle"]["episodes"][0]
        ep["state_history"].append({"trade_date": day, "event": "same_day_revision",
                                    "from": "候选趋势", "to": "趋势确认"})
        reason = "复核收盘后更正误判"
        facts = [dict(fact(k, "SUPPORT", "STRUCTURAL", day), industry_code=row["industry_code"])
                 for k in ("MARKET_STRUCTURE", "MARKET_BREADTH", "RELATIVE_STRENGTH")]
        change = dict(episode_id=group["episode_id"], reason=reason, evidence=facts)
        after["scan_audit"]["same_day_revisions"] = [dict(previous_registry_blob_sha=SHA,
            previous_generated_at=before["generated_at"], revised_at=after["generated_at"],
            reason=reason, changes=[change], exits=[])]
        with patch.object(engine, "datetime", wraps=datetime) as clock:
            clock.now.return_value = datetime.fromisoformat(day + "T21:00:00+08:00")
            self.assertEqual(engine.validate(before, after, SHA), [])
            self.assertEqual(active_baseline(after)[0]["trends"][0]["industry_codes"],
                             ["S480201", "S480301", "S480401"])
            for e in facts:
                e["direction"] = "COUNTER"
            self.assertIn("S480401:industry_reconfirmation_support_missing", engine.validate(before, after, SHA))
            for e in facts:
                e["direction"] = "SUPPORT"
                e["industry_code"] = "S480501"
            self.assertIn("S480401:same_day_industry_evidence_missing", engine.validate(before, after, SHA))
            for e in facts:
                e["industry_code"] = row["industry_code"]
            row["market_state"] = ep["state_history"][-1]["to"] = "观察"
            self.assertEqual(engine.validate(before, after, SHA), [])
            self.assertEqual(len(lifecycle.industry_repair_dates(row)), 3)
            missing = copy.deepcopy(after)
            for k in ("industry_assessments", "industry_codes", "industry_names"):
                missing["trends"][0][k].pop()
            self.assertIn("S480501:same_day_terminal_record_removed", engine.validate(before, missing, SHA))
            after["scan_audit"]["state_migration_gate"]["reviews"] = []
            self.assertIn("same_day_original_close_audit_rewritten", engine.validate(before, after, SHA))

    def _foreign_commodity_price_case(self):
        day = "2026-10-29"
        audit = {}
        row = dict(episode_id="跨市场商品#2026-10-27", trend_basis="COMMODITY", confirmation_audit=audit)
        audit["commodity_price_review"] = {
            "reference_status": "AVAILABLE",
            "completed_reference": {
                "instrument": "ICE Brent crude futures",
                "trade_date": "2026-10-28", "price_basis": "SETTLEMENT",
                "source": "https://example.org/overseas-settlement",
                "available_at": "2026-10-29T06:00:00+08:00",
            },
            "current_session_status": "OPEN",
            "current_quote": {
                "observed_at": "2026-10-29T17:00:00+08:00",
                "price_basis": "INTRADAY",
                "source": "https://example.org/open-market",
                "finding": "海外交易所目前尚未结算，本时段盘中行情仅作及时性辅助。",
            },
            "completed_price_structure": {
                "status": "SUPPORTED",
                "finding": "最新两个已经完成的海外交易时段价格结构尚有可靠连续性证据。",
                "source": "https://example.org/overseas-settlement",
                "completed_sessions": [
                    {"trade_date": "2026-10-27", "price_basis": "SETTLEMENT",
                     "source": "https://example.org/day-one",
                     "available_at": "2026-10-28T06:00:00+08:00"},
                    {"trade_date": "2026-10-28", "price_basis": "SETTLEMENT",
                     "source": "https://example.org/day-two",
                     "available_at": "2026-10-29T06:00:00+08:00"},
                ],
            },
            "independent_supply_driver": {
                "status": "SUPPORTED",
                "finding": "海外供给扰动具有独立发布的可核验事实与持续性风险佐证。",
                "source": "https://example.org/independent-supply",
            },
            "transmission_gap": "油服订单、资本开支及利润尚未兑现，单列产业景气风险而非商品趋势硬门槛。",
        }
        return row, day

    def test_commodity_quote_is_research_only(self):
        row, day = self._foreign_commodity_price_case()
        self.assertEqual(engine._commodity_price_review_errors(row, day), [])
        review = row["confirmation_audit"]["commodity_price_review"]
        review["current_quote"] = None
        review["completed_price_structure"].update(status="INSUFFICIENT", completed_sessions=[])
        self.assertEqual(engine._commodity_price_review_errors(row, day), [])
        review["market_blockers"] = []
        self.assertTrue(engine._commodity_price_review_errors(row, day))

    def test_commodity_price_cutoff_and_stale_source_are_audited(self):
        row, day = self._foreign_commodity_price_case()
        review = row["confirmation_audit"]["commodity_price_review"]
        review["completed_reference"]["available_at"] = "2026-10-29T19:30:00+08:00"
        self.assertIn(row["episode_id"] + ":commodity_completed_reference_invalid",
                      engine._commodity_price_review_errors(row, day))
        review["completed_reference"]["available_at"] = "2026-10-29T06:00:00+08:00"
        review["current_quote"]["observed_at"] = "2026-10-29T19:30:00+08:00"
        self.assertIn(row["episode_id"] + ":commodity_intraday_quote_invalid",
                      engine._commodity_price_review_errors(row, day))
        review["current_quote"]["observed_at"] = "2026-10-29T17:00:00+08:00"
        self.assertEqual(engine._commodity_price_review_errors(row, day), [])
        review["completed_reference"]["trade_date"] = "2026-10-27"
        self.assertIn(row["episode_id"] + ":commodity_latest_completed_reference_mismatch",
                      engine._commodity_price_review_errors(row, day))


class ConfirmedIndustryReviewTests(unittest.TestCase):
    def setUp(self):
        self.code = "S630601"
        self.row = dict(industry_code=self.code, market_state="趋势确认",
                        industry_lifecycle={"episodes": [{"d123_decision": "CONFIRMED"}]})
        self.prior = dict(episode_id="A#" + OLD, trend_name="A", industry_assessments=[self.row])
        self.counter = [dict(fact(k, impact="STRUCTURAL"), industry_code=self.code)
                        for k in ("MARKET_STRUCTURE", "MARKET_BREADTH")]
        self.support = dict(fact("MARKET_STRUCTURE", "SUPPORT", "STRUCTURAL"),
                            industry_code=self.code, finding="核心成分回踩原突破位后重新站稳，低点抬升")

    def review(self, rows, facts):
        current = {r["industry_code"]: r for r in rows}
        return [issue for r in self.prior["industry_assessments"]
                for issue in engine._check_industry_change(r, current.get(r["industry_code"]), facts, DAY)]

    def test_retention_gaps_do_not_block_the_close(self):
        self.assertEqual(self.review([self.row], []), [])
        self.assertEqual(self.review([self.row], self.counter), [])
        lower = dict(self.row, market_state="候选趋势")
        self.assertTrue(self.review([lower], [self.support]))  # A downgrade needs its own counter.
        self.assertEqual(self.review([lower], self.counter), [])
        self.prior["industry_assessments"] = [lower]
        self.assertEqual(self.review([lower], []), [])
        self.assertIn(self.code + ":industry_reconfirmation_support_missing", self.review([self.row], [self.support]))

    def test_review_notes_are_scoped_and_read_only(self):
        from scripts.render_trend_report import _render_tables
        from scripts.trend_research_boundary import research_view

        def check_note(reason):
            item, = research_view(registry)["active_industries"]
            self.assertEqual(item["assessment"], row)
            report = _render_tables(registry, {"signals": []}, False)
            self.assertIn("| 原始研究说明 |", report)
            self.assertNotIn("待复核", report)
            if reason:
                self.assertEqual(item["review_note"], reason)
            else:
                self.assertNotIn("review_note", item)

        row = dict(self.row, industry_name="风电整机", market_reason="原始研究说明")
        row["industry_lifecycle"]["episodes"][0].update(
            d123_stage="D1", d123_decision_trade_date=OLD,
            state_history=[{"from": "趋势确认", "to": "趋势确认"}])
        prior = dict(self.prior, industry_assessments=[row])
        review = {"episode_id": prior["episode_id"], "evidence": self.counter + [
            dict(self.support, trade_date=OLD), dict(self.support, industry_code="S630602")]}
        scan = {"state_migration_gate": {"reviews": [review]}}
        registry = {"trade_date": DAY, "trends": [prior], "scan_audit": scan}
        before = copy.deepcopy(registry)
        check_note("缺少当日结构支持")
        self.assertEqual(registry, before)
        row["market_state"] = "观察"
        check_note("未单列当日结构支持，复核剩余支撑")
        revisions = scan["same_day_revisions"] = [{"changes": [dict(review, evidence=[self.support])]}]
        check_note(None)
        revisions.append({"changes": [dict(review, evidence=self.counter)]})
        check_note("未单列当日结构支持，复核剩余支撑")

        row["market_state"] = "趋势确认"
        episode = row["industry_lifecycle"]["episodes"][0]
        episode["state_history"][-1]["from"] = "观察"
        revisions.append({"changes": [dict(review, evidence=[self.support])]})
        check_note("重新确认依据不全")
        revisions.append({"changes": [dict(review, evidence=[dict(self.support, dimension=k)
                          for k in ("MARKET_BREADTH", "RELATIVE_STRENGTH")])]})
        check_note(None)
        episode["d123_decision_trade_date"] = DAY
        revisions.clear()
        check_note(None)

    def test_direct_exit_keeps_sibling_and_allows_only_a_fresh_d1(self):
        sibling = dict(self.row, industry_code="S630602")
        self.prior["industry_assessments"].append(sibling)
        remaining = [dict(self.support, industry_code="S630602")]
        self.assertTrue(self.review([sibling], remaining + self.counter[:1]))
        self.assertEqual(self.review([sibling], remaining + self.counter), [])
        self.assertTrue(self.review([], self.counter))
        both = self.counter + [dict(e, industry_code="S630602") for e in self.counter]
        self.assertEqual(self.review([], both), [])

        later = "2026-10-20"
        fresh = dict(episode_id=f"{self.code}#{later}", trigger_trade_date=later,
                     initial_discovery_basis="CONTINUING_STRUCTURE",
                     trigger_evidence=dict(self.support, trade_date=later),
                     d123_stage="D1", d123_decision="PENDING", d123_decision_trade_date=None,
                     state_history=[{"trade_date": later, "from": None, "to": "观察"}])
        row = dict(self.row, market_state="观察", industry_lifecycle={"episodes": [fresh]})
        self.assertEqual(lifecycle.validate_industry_lifecycle(row, None, later), [])
        self.assertFalse(lifecycle.industry_route_confirmed(row))
        fresh["trigger_evidence"] = self.support
        self.assertTrue(lifecycle.validate_industry_lifecycle(row, None, later))


class ConfirmationEvidenceTests(unittest.TestCase):
    def setUp(self):
        self.code = "S370403"
        self.today = dict(trade_date=DAY, previous_observed_session_date=OLD,
                          return_sample_size=6, advancing_count=5, advance_ratio=.8333,
                          median_1d_pct=3.663, market_median_1d_pct=-.579,
                          relative_1d_vs_market_median_pct=4.242, prior_range_sample_size=6,
                          close_above_prior_day_high_count=4, close_below_prior_day_low_count=1)
        self.prev = dict(self.today, trade_date=OLD, advancing_count=4, advance_ratio=.6667)
        self.sector = dict(id="industry:" + self.code,
                           daily_structure=dict(member_line=184, series=[self.prev, self.today]))
        self.data = dict(trade_date=DAY, industry_count=1, sectors=[self.sector])
        self.facts = [dict(fact(dim, "SUPPORT", "STRUCTURAL"), industry_code=self.code)
                      for dim in ("MARKET_STRUCTURE", "MARKET_BREADTH", "RELATIVE_STRENGTH")]
        self.quote("当日中位+3.663%、相对市场+4.242个百分点、上涨5/6，3日广度66.67%。")
        self.ep = dict(d123_decision="CONFIRMED", d123_decision_trade_date=DAY,
                       confirmation_evidence=self.facts)
        self.row = dict(industry_code=self.code, industry_lifecycle=dict(episodes=[self.ep]))
        self.audit = dict(strongest_counter="当日仍有1/6跌破前日低点。",
                          decision_reason="多日结构和广度共同支持当日确认。")
        self.theme = dict(episode_id="A", industry_assessments=[self.row],
                          confirmation_audit=self.audit)
        self.review = dict(evidence=self.facts[:])

    def quote(self, text):
        for e in self.facts:
            e["finding"] = text

    def bind(self):
        bind_confirmation_quotes(dict(trade_date=DAY, trends=[self.theme], scan_audit={}), self.data)

    def test_equivalent_quoted_numbers_are_still_checked(self):
        text = "当日中位涨幅为+3.663%，相对市场为+4.242个百分点，上涨家数为5/6。"
        self.quote(text)
        self.assertEqual(self.check(), [])
        self.bind()
        for value, wrong in (("3.663", "0"), ("4.242", "0"), ("5/6", "4/6")):
            self.quote(text.replace(value, wrong))
            self.assertIn("confirmation_quote_mismatch", str(self.check()))

    def test_program_quote_supplies_numbers_but_never_support_or_source(self):
        self.quote("多只核心股守住关键位置，同业参与面扩大，连续两个收盘跑赢市场。")
        self.bind()
        self.assertEqual(self.check(), [])
        sample = self.ep["confirmation_quote"]
        self.assertEqual(sample["advancing_count"], 5)
        for field, bad in (("trade_date", OLD), ("industry_code", "S999999"), ("advancing_count", 4),
                           ("median_1d_pct", 0), ("source", "data/other.json")):
            self.ep["confirmation_quote"] = {**sample, field: bad}
            self.bind()
            self.assertIn(self.code + ":confirmation_quote_mismatch:industry_sample", self.check())
        self.ep["confirmation_quote"] = sample
        self.facts[0]["source"] = ""
        self.assertTrue(self.check())
        self.facts.pop(0)
        self.assertTrue(self.check())

    def test_structured_sample_does_not_resolve_a_conflict_by_itself(self):
        self.prev.update(advancing_count=6, advance_ratio=1, median_1d_pct=4,
                         relative_1d_vs_market_median_pct=4.579)
        self.bind()
        self.assertEqual(self.check(), [self.code + ":confirmation_counter_required:MARKET_BREADTH"])
        self.facts.append(dict(self.facts[1], direction="COUNTER", finding="行业参与面和相对优势同步收窄。",
                               source=self.ep["confirmation_quote"]["source"]))
        self.assertEqual(self.check(), [])
        for subset in ("核心上涨2/3。", "核心股：上涨2/3。", "剔除领涨股后，仍4/5上涨。",
                       "2026-10-16 行业上涨6/6。"):
            self.facts[-1]["finding"] = subset
            self.assertEqual(self.check(), [self.code + ":confirmation_counter_required:MARKET_BREADTH"])
        self.facts[-1]["finding"] = "上涨家数为3/6。"
        self.assertIn("confirmation_quote_mismatch", str(self.check()))

    def check(self, previous=None):
        # Mirror the public gate: industry identity is checked before quote review.
        errors = (lifecycle.confirmation_evidence_errors(self.ep, self.code, DAY)
                  if self.ep["d123_decision"] == "CONFIRMED" else [])
        return errors or engine._confirmation_errors(
            dict(trade_date=DAY, trends=[self.theme]), previous or {}, {"A": self.review}, self.data)

    def test_evidence_sources_use_one_production_policy(self):
        members = "data/research/sector_member_daily.jsonl"
        for source, valid in (("https://example.org/report", True), ("data/research/a.json", True),
                              (members, True), (members + "#L184", True),
                              (members + "#L1", False), (members + "#L0", False),
                              (members + "#L184/../other", False), ("data/research/a.json#L2", False),
                              ("research/close.json", True), ("validation/replay.json", False),
                              ("data/../validation/replay.json", False), ("", False)):
            with self.subTest(source=source):
                self.facts[0]["source"] = source
                self.assertEqual(lifecycle._valid_evidence(self.facts[0], DAY), valid)
                self.assertEqual(engine._valid_evidence(self.facts[0], DAY), valid)
                self.assertEqual(not self.check(), valid)

    def test_member_line_must_match_the_current_industry_only(self):
        source = "data/research/sector_member_daily.jsonl"
        other = dict(id="industry:S280601", daily_structure=dict(member_line=185))
        self.data.update(industry_count=2, sectors=[self.sector, other])
        self.facts[0]["source"] = source + "#L184"
        self.assertEqual(self.check(), [])
        for line in (185, 9999):
            self.facts[0]["source"] = f"{source}#L{line}"
            self.assertEqual(self.check(), [self.code + ":member_line_mismatch"])
        self.sector["daily_structure"].pop("member_line")
        self.assertEqual(self.check(), [self.code + ":member_line_mismatch"])
        self.facts[0]["source"] = source
        self.assertEqual(self.check(), [])

    def test_member_line_checked_outside_new_confirmations_and_not_rebased(self):
        self.sector["daily_structure"]["member_line"] = 2
        self.ep.update(d123_decision="PENDING", d123_decision_trade_date=None, confirmation_evidence=[])
        ref = dict(self.facts[0], source="data/research/sector_member_daily.jsonl#L3")
        self.ep["trigger_evidence"] = ref
        self.assertEqual(self.check(), [self.code + ":member_line_mismatch"])
        ref["trade_date"] = OLD
        self.assertEqual(self.check(), [])
        reviewed = dict(ref, trade_date=DAY)
        self.review["evidence"].append(reviewed)
        self.assertEqual(self.check(), [self.code + ":member_line_mismatch"])
        reviewed["source"] = "data/research/sector_member_daily.jsonl#L2"
        self.assertEqual(self.check(), [])

    def test_industry_and_review_keep_their_distinct_requirements(self):
        earlier = dict(self.facts[0], trade_date=OLD)
        self.assertTrue(engine._valid_evidence(earlier, DAY))
        self.assertFalse(lifecycle._valid_evidence(earlier, DAY))
        short = dict(self.facts[0], finding="收复前高")
        self.assertTrue(engine._valid_evidence(short, DAY))
        self.assertTrue(lifecycle._valid_evidence(short, DAY))
        for empty in ("", "  ", None):
            self.assertFalse(lifecycle.valid_evidence_fields(dict(short, finding=empty)))
        counter = dict(self.facts[0], direction="COUNTER", finding="当日上涨5/6，仍有个股低于前一日低点。")
        self.assertTrue(engine._valid_evidence(counter, DAY))
        self.assertFalse(lifecycle._valid_evidence(counter, DAY))
        for change in (dict(trade_date=OLD), dict(industry_code="S280601"),
                       dict(source="validation/after.json"), dict(window_trading_days=0)):
            with self.subTest(change=change):
                self.facts.append(dict(counter, **change))
                self.assertIn(self.code + ":confirmation_evidence_invalid", self.check())
                self.facts.pop()

    def test_explicit_audit_is_checked_even_without_new_confirmations(self):
        before, after = bank_pair()
        before["trade_date"], after["trade_date"] = OLD, DAY
        after["scan_audit"]["independent_discovery_frozen_at"] = DAY + "T18:30:00+08:00"
        before["trends"] = after["trends"] = []
        gate = after["scan_audit"]["state_migration_gate"]
        gate.update(reviews=[], previous_registry_trade_date=OLD, current_trade_date=DAY)
        with patch.object(engine, "_optional_sector_audit_valid",
                          wraps=engine._optional_sector_audit_valid) as audit:
            self.assertEqual(engine.validate(before, after, SHA, sector_audit=self.data), [])
            audit.assert_called_once_with(self.data, DAY)
        self.data["industry_count"] = 2
        for old in (before, after):
            self.assertIn("sector_audit_invalid", engine.validate(old, after, SHA, sector_audit=self.data))

    def test_pharmacy_counter_must_match_both_current_counts(self):
        self.audit["strongest_counter"] = "当日仅4/6上涨且2/6跌破前日低点，市场内部结构仍明显分化。"
        self.assertEqual(self.check(), [self.code + ":confirmation_quote_mismatch:" + key
                                       for key in ("advancing_count", "close_below_prior_day_low_count")])
        self.audit["strongest_counter"] = "前一日4/6上涨，当日5/6上涨，仍有1/6跌破前日低点。"
        self.assertEqual(self.check(), [])

    def test_core_breadth_is_separate_from_required_industry_quotes(self):
        for core in ("核心上涨3/3", "核心 3/3 上涨"):
            with self.subTest(core=core):
                self.quote(f"当日中位+3.663%、相对市场+4.242个百分点，{core}。")
                self.assertEqual(self.check(), [self.code + ":confirmation_daily_quotes_required"])
                self.facts[1]["finding"] += "行业上涨5/6。"
                self.assertEqual(self.check(), [])
                self.facts[1]["finding"] += "另称4/6上涨。"
                self.assertIn(self.code + ":confirmation_quote_mismatch:advancing_count", self.check())

    def test_excluding_a_leader_cannot_supply_or_override_industry_breadth(self):
        self.today.update(return_sample_size=18, advancing_count=15, prior_range_sample_size=18)
        self.audit["strongest_counter"] = "当日仍有1/18跌破前日低点。"
        metrics = "当日中位+3.663%、相对市场+4.242个百分点"
        for subset in ("剔除海通发展仍14/17上涨", "若剔除海通发展，仍14/17上涨",
                       "今日剔除海通发展后，仍14/17上涨"):
            with self.subTest(subset=subset):
                self.quote(f"{metrics}、上涨15/18。{subset}。")
                self.assertEqual(self.check(), [])
                self.quote(f"{metrics}，{subset}。")
                self.assertEqual(self.check(), [self.code + ":confirmation_daily_quotes_required"])
        self.quote(f"{metrics}、上涨15/18。")
        self.row["market_reason"] = "剔除领涨股后，剩余上涨13/17。"
        self.assertEqual(self.check(), [self.code + ":confirmation_quote_mismatch:core_advancing_count"])
        self.row["market_reason"] = "若剔除海通发展，仍14/17上涨，全行业上涨14/18。"
        self.assertEqual(self.check(), [self.code + ":confirmation_quote_mismatch:advancing_count"])

    def test_core_group_label_applies_to_the_whole_statement(self):
        core = "核心股：上涨2/3，当日中位+1%，相对市场+2个百分点。"
        self.row["market_reason"] = core
        self.assertEqual(self.check(), [])
        self.row["market_reason"] = core.replace("2/3", "0/3")
        self.assertEqual(self.check(), [self.code + ":confirmation_quote_mismatch:core_advancing_count"])
        self.row["market_reason"] = core
        self.quote(core)
        self.assertEqual(self.check(), [self.code + ":confirmation_daily_quotes_required"])

    def test_core_subset_must_fit_both_advancing_and_remaining_stocks(self):
        self.row["market_reason"] = "昨日核心上涨1/3，今日核心上涨2/3。"
        self.assertEqual(self.check(), [])
        for quote in ("核心上涨0/0", "核心4/3上涨", "核心上涨6/6", "核心上涨1/3"):
            with self.subTest(quote=quote):
                self.row["market_reason"] = quote
                self.assertIn(self.code + ":confirmation_quote_mismatch:core_advancing_count", self.check())

    def test_current_date_keeps_core_checks_and_excludes_comparisons(self):
        self.row["market_reason"] = "9月19日核心上涨0/3，16日核心0/3上涨，近19日核心上涨0/3，10月19日核心上涨2/3。"
        self.assertEqual(self.check(), [])
        for quote in ("19日核心上涨0/3", "10月19日核心0/3上涨", "2026年10月19日核心上涨0/3"):
            with self.subTest(quote=quote):
                self.row["market_reason"] = quote
                self.assertEqual(self.check(), [self.code + ":confirmation_quote_mismatch:core_advancing_count"])

    def test_archived_fiber_quotes_use_the_current_session_only(self):
        book = json.loads((ARCHIVE / "2026-12-29/trend_registry.json").read_text())
        reviews = book["scan_audit"]["state_migration_gate"]["reviews"]
        quote = next(e["finding"] for r in reviews for e in r["evidence"]
                     if e.get("industry_code") == "S730205" and e["dimension"] == "MARKET_BREADTH")
        today = dict(self.today, trade_date=book["trade_date"], return_sample_size=8, advancing_count=7,
                     median_1d_pct=1.347, relative_1d_vs_market_median_pct=1.024)
        self.assertEqual(lifecycle._quote_errors(quote, today), set())
        self.assertEqual(lifecycle._quote_errors(quote.replace("+1.347%", "+9.347%"), today), {"median"})

    def test_prior_breakout_reference_keeps_current_counts_in_scope(self):
        book = json.loads((ARCHIVE / "2026-12-24/trend_registry.json").read_text())
        reason = next(a["market_reason"] for t in book["trends"] for a in t["industry_assessments"]
                      if a["industry_code"] == "S280601")
        self.assertIn("守住23日突破区", reason)
        self.assertIn("2/7上涨", lifecycle._daily_quotes(reason, book["trade_date"])[0])
        for level in ("16日突破区", "2026-10-16 突破区"):
            with self.subTest(level=level):
                prefix = f"2026-10-19 两只核心股守住{level}，"
                self.row["market_reason"] = prefix + "核心上涨2/3，行业上涨5/6。"
                self.assertEqual(self.check(), [])
                self.row["market_reason"] = prefix + "核心上涨0/3，行业上涨4/6。"
                self.assertEqual(self.check(), [self.code + ":confirmation_quote_mismatch:" + key
                                               for key in ("advancing_count", "core_advancing_count")])

    def test_history_with_industry_name_or_volume_cannot_supply_today_breadth(self):
        today = "2026-10-19 当日中位+3.663%、相对市场+4.242个百分点"
        for previous in ("2026-10-16 通信线缆及配套上涨5/6", "10月16日量比0.858，行业上涨5/6",
                         "16日通信线缆及配套上涨5/6"):
            with self.subTest(previous=previous):
                self.quote(previous + "。" + today)
                self.assertEqual(self.check(), [self.code + ":confirmation_daily_quotes_required"])
                self.quote(previous.replace("5/6", "4/6") + "；" + today + "、上涨5/6。")
                self.assertEqual(self.check(), [])
        for metric in ("3日中位+2%", "3日中位数+2%"):
            self.quote(today + f"，{metric}，5日广度50%，行业上涨5/6。")
            self.assertEqual(self.check(), [])

    def test_dated_groups_cannot_hide_current_conflicts_or_supply_required_evidence(self):
        old = "2026-10-16 通信线缆及配套当日中位+1%，当日广度16.67%，相对市场-2个百分点、上涨1/6，核心0/3上涨，4/6跌破前日低点"
        current = "10月19日当日中位+3.663%、相对市场+4.242个百分点、上涨5/6"
        for text in (old + "。" + current, current + "；" + old, old + "，" + current, old + "\n" + current):
            with self.subTest(text=text):
                self.quote(text)
                self.assertEqual(self.check(), [])
                self.row["market_reason"] = text.replace("上涨5/6", "上涨4/6")
                self.assertEqual(self.check(), [self.code + ":confirmation_quote_mismatch:advancing_count"])
                self.row.pop("market_reason")
        self.quote(old)
        self.assertEqual(self.check(), [self.code + ":confirmation_daily_quotes_required"])
        self.quote(current)
        self.prev.update(advancing_count=6, advance_ratio=1, median_1d_pct=4,
                         relative_1d_vs_market_median_pct=4.579)
        self.facts.append(dict(self.facts[1], direction="COUNTER", finding=old))
        self.assertEqual(self.check(), [self.code + ":confirmation_counter_required:MARKET_BREADTH"])

    def test_marked_core_quotes_do_not_conflict_with_or_replace_industry_quotes(self):
        self.row["market_reason"] = ("核心当日中位+0.919%，核心相对市场+1.498个百分点，核心当日广度66.67%，"
                                     "核心2/3突破前一日高点，核心跌破前日低点0/3。")
        self.assertEqual(self.check(), [])
        self.row["market_reason"] += "行业3/6突破前一日高点。"
        self.assertEqual(self.check(), [self.code + ":confirmation_quote_mismatch:close_above_prior_day_high_count"])
        self.row["market_reason"] = ""
        for quote in ("核心当日中位+3.663%、相对市场+4.242个百分点、上涨5/6",
                      "当日中位+3.663%、核心相对市场+4.242个百分点、上涨5/6",
                      "当日中位+3.663%、相对市场+4.242个百分点、核心当日广度83.33%"):
            with self.subTest(quote=quote):
                self.quote(quote)
                self.assertEqual(self.check(), [self.code + ":confirmation_daily_quotes_required"])

    def test_core_only_counter_cannot_explain_industry_narrowing(self):
        self.prev.update(advancing_count=6, advance_ratio=1, relative_1d_vs_market_median_pct=4.579,
                         median_1d_pct=4)
        self.facts.append(dict(self.facts[1], direction="COUNTER", finding="核心上涨2/3，参与面收窄。"))
        self.assertEqual(self.check(), [self.code + ":confirmation_counter_required:MARKET_BREADTH"])
        self.facts[-1]["finding"] += "行业5/6上涨。"
        self.assertEqual(self.check(), [])

    def test_invalid_inputs_and_changed_numbers_fail_closed(self):
        for key, bad in (("previous_observed_session_date", DAY), ("advancing_count", True),
                         ("median_1d_pct", float("nan")), ("return_sample_size", 0),
                         ("relative_1d_vs_market_median_pct", 0), ("advance_ratio", None)):
            with self.subTest(key=key):
                old, self.today[key] = self.today[key], bad
                self.assertTrue(self.check())
                self.today[key] = old
        for text in ("当日中位+4.663%", "相对市场+5.242个百分点", "当日广度80.00%", "上涨6/6"):
            self.row["market_reason"] = text
            self.assertIn("confirmation_quote_mismatch", str(self.check()))
        self.data["sectors"] = []
        with patch("builtins.open", mock_open(read_data=json.dumps(self.data))):
            self.data = None
            self.assertIn("confirmation_sector_audit_invalid", self.check())

    def test_first_confirmation_requires_a_distinct_counter(self):
        before = copy.deepcopy(self.theme)
        self.audit["strongest_counter"] = self.audit["decision_reason"] + "！"
        self.assertEqual(self.check(), ["A:independent_counter_required"])
        self.assertEqual(self.check({"A": before}), ["A:independent_counter_required"])

    def test_confirmation_uses_own_evidence_even_when_review_mentions_another_industry(self):
        self.review["evidence"][-1] = dict(self.facts[-1], industry_code="S280601")
        self.assertEqual(self.check(), [])
        self.facts.pop()
        self.assertTrue(self.check())

    def test_positive_but_narrowing_only_needs_counter(self):
        self.prev.update(advancing_count=6, advance_ratio=1, median_1d_pct=4,
                         relative_1d_vs_market_median_pct=4.579)
        self.assertEqual(self.check(), ["S370403:confirmation_counter_required:MARKET_BREADTH"])
        self.facts.append(dict(self.facts[1], direction="COUNTER",
                               finding="当日上涨5/6，广度和相对强度均回落，但仍普涨且跑赢。"))
        self.assertEqual(self.check(), [])

    def test_conflict_requires_independent_review(self):
        self.today.update(median_1d_pct=-.899, market_median_1d_pct=-.514,
                          relative_1d_vs_market_median_pct=-.385)
        self.quote("当日中位-0.899%、相对市场-0.385个百分点、上涨5/6。")
        self.facts.append(dict(self.facts[2], direction="COUNTER",
                               finding="相对市场-0.385个百分点，当日行业跑输市场。"))
        self.facts.append(dict(self.facts[2], window_trading_days=3))
        self.assertIn("S370403:continuity_review_required:RELATIVE_STRENGTH", self.check())
        self.facts[-1]["finding"] = "三日累计仍跑赢市场，今日回落未抹去前两日的相对优势。"
        self.assertEqual(self.check(), [])
        self.facts[-2]["finding"] = "核心相对市场-0.385个百分点，核心跑输市场。"
        self.assertEqual(self.check(), [self.code + ":confirmation_counter_required:RELATIVE_STRENGTH"])
        self.facts[-2]["finding"] = "相对市场-0.385个百分点，当日行业跑输市场。"
        self.facts[-1]["trade_date"] = OLD
        self.assertTrue(self.check())

    def test_weak_day_alone_does_not_veto_or_reopen_old_confirmation(self):
        self.today.update(median_1d_pct=-.509, market_median_1d_pct=-.514,
                          relative_1d_vs_market_median_pct=.005)
        self.quote("当日中位-0.509%、相对市场+0.005个百分点、上涨5/6。")
        self.assertEqual(self.check(), [])
        self.prev.update(advancing_count=6, advance_ratio=1)
        self.assertIn("S370403:continuity_review_required:MARKET_STRUCTURE", self.check())
        self.ep["d123_decision_trade_date"] = OLD
        for evidence in self.facts:
            evidence["trade_date"] = OLD
        self.data = {}
        self.assertEqual(self.check({"A": {"market_state": "趋势确认"}}), [])


class BusinessModelEvidenceProtocolTests(unittest.TestCase):
    """The single canonical trend protocol must keep leading-evidence research non-gating."""

    def test_protocol_routes_to_the_deployed_read_and_publish_commands(self):
        root = ARCHIVE.parents[1] / "skill"
        entry = (root / "TREND_REGISTRY_PROTOCOL.md").read_text()
        self.assertIn("--research-brief", entry)
        self.assertIn("--industry", entry)
        self.assertNotIn("--previous-blob-sha", entry)
        for name, markers in (("TREND_REGISTRY_CLOSE.md", ("--previous-blob-sha", "--close-input-root",
                                                         "market_context", "state_history_append")),
                              ("TREND_REGISTRY_RECOVERY.md", ("same_day_revisions", "stage-publication"))):
            self.assertIn(f"]({name})", entry)
            appendix = (root / name).read_text()
            for marker in markers:
                self.assertIn(marker, appendix)
        self.assertNotIn("stage-publication", (root / "TREND_REGISTRY_CLOSE.md").read_text())

    def test_divergence_review_preserves_industry_confirmation_and_deadlines(self):
        from pathlib import Path

        protocol = (Path(__file__).resolve().parents[1] / "skill/TREND_REGISTRY_PROTOCOL.md").read_text()
        review = protocol.split("### 0.1 ")[1].split("### 0.2 ")[0]
        for rule in ("产业核心", "本轮领涨股", "保留走弱的受益股", "局部强势", "龙头分化",
                     "不把指定个股突破设为必要条件", "暂不看本轮最强股", "跟随股冲高回落",
                     "首次发现须回查", "不改变确认标准和第2节期限", "未入池按第1.3节记录"):
            with self.subTest(rule=rule):
                self.assertIn(rule, review)

    def test_first_discovery_checks_prior_structure_before_calling_a_surge(self):
        from pathlib import Path

        protocol = (Path(__file__).resolve().parents[1] / "skill/TREND_REGISTRY_PROTOCOL.md").read_text()
        review = protocol.split("### 0.1 ")[1].split("### 0.2 ")[0]
        d1 = protocol.split("### 2.2 ")[1].split("- **D2")[0]
        self.assertRegex(review, r"截至上一交易日[^。]*回撤承接[^。]*再判断当日")
        self.assertRegex(d1, r"承接此前核心异动[^。]*CONTINUING_STRUCTURE")
        self.assertRegex(d1, r"此前无可延续的核心结构[^。]*只凭当日爆发[^。]*ONE_DAY_SURGE[^。]*market_reason")
        self.assertIn("历史证据不足先补查", d1)

    def test_leading_evidence_discovery_and_audit_scope(self):
        from pathlib import Path

        protocol = (
            Path(__file__).resolve().parents[1]
            / "skill" / "TREND_REGISTRY_PROTOCOL.md"
        ).read_text(encoding="utf-8")
        for requirement in (
            "用户规模/活跃度",
            "广告或订阅变现",
            "按其真实商业模式主动检索",
            "领先证据遗漏审计",
            "已搜索但未找到可靠证据",
            "资料未覆盖/研究尚未完成",
            "落选审计仅用于发现证据缺口及记录理由",
            "正式状态、D1—D3及handoff资格按第2节和第3.3节判断",
        ):
            with self.subTest(requirement=requirement):
                self.assertIn(requirement, protocol)


    def test_business_evidence_search_priority_and_source_integrity(self):
        from pathlib import Path

        protocol = (
            Path(__file__).resolve().parents[1]
            / "skill" / "TREND_REGISTRY_PROTOCOL.md"
        ).read_text(encoding="utf-8")
        for requirement in (
            "产业证据检索优先级（研究顺序）",
            "适用的直接经营事实",
            "不得在“没有订单/利润”处停止研究",
            "适用的领先指标",
            "证据真实性与相关性（正反同等约束）",
            "匿名“小作文”",
            "同源转载不构成独立交叉验证",
            "已搜索未找到可靠证据",
            "研究未完成",
            "不得为凑证据编造SUPPORT或COUNTER",
            "不是各行业通用的证据强弱排序",
            "市场状态、买点资格的自动升级规则",
        ):
            with self.subTest(requirement=requirement):
                self.assertIn(requirement, protocol)


if __name__=="__main__":
    unittest.main()
