import copy
import json
import unittest
from unittest.mock import mock_open, patch

from scripts import industry_lifecycle as lifecycle
from scripts import trend_registry as engine
from scripts import validate_trend_state_migrations as gate
from scripts import validate_trend_publication_pair as pair

SHA="a"*40
OLD="2026-10-16"
DAY="2026-10-19"

def theme(name="A",status="候选趋势",first=OLD):
    return {"trend_name":name,"episode_id":engine.episode_key(name,first),
            "first_seen_trade_date":first,"trend_state":"T1","market_state":status,
            "lifecycle_status":"有效","industry_codes":["S630601"],
            "industry_names":["风电整机"],"in_new_position_priority":False,
            "state_history":[{"trade_date":first,"from":None,"to":status}],
            "supporting_evidence":[{"finding":"有来源可核实的产业及市场证据","source":"https://example.org"}]}

def fact(d,direction="COUNTER",impact="NORMAL",date=DAY):
    return {"dimension":d,"direction":direction,"impact":impact,"trade_date":date,
            "source":"https://example.org/report","finding":"有独立可靠来源且经本轮核对的行情和产业证据"}

def fixture():
    before={"schema_version":2,"result_kind":"a_share_trend_registry",
            "trade_date":OLD,"status":"COMPLETE","trends":[theme()]}
    after=copy.deepcopy(before)
    after["trade_date"]=DAY
    after["scan_audit"]={"full_market_scan_completed":True,"state_migration_gate":{
       "mode":"full_close","previous_registry_blob_sha":SHA,
       "previous_registry_trade_date":OLD,"current_trade_date":DAY,
       "reviews":[{"episode_id":"A#"+OLD,"decision":"HOLD",
           "previous_market_state":"候选趋势","proposed_market_state":"候选趋势",
           "previous_trend_state":"T1","proposed_trend_state":"T1",
           "reason":"当前证据支持保留候选，尚无充分新反证","evidence":[]}],
       "exits":[]}}
    return before,after

def add_future_audit(after):
    """Prospective research metadata; old published days stay immutable."""
    day = after["trade_date"]
    for row in after["trends"]:
        row["confirmation_audit"] = {
            "asof_trade_date": day, "market_environment": "NORMAL",
            "market_environment_reason": "当日市场风险偏好保持正常，尚无异常宽基资金证据",
            "market_environment_source": "data/research/sector_discovery_audit.json",
            "driver_type": "COMMODITY" if row.get("trend_basis") == "COMMODITY"
                           else "INDUSTRIAL_GROWTH",
            "discovery_basis": "CONTINUING_STRUCTURE",
            "catalyst_kind": "SUSTAINED_DRIVER",
            "catalyst_fact": "产销及订单基础事实已在当日交易截止前得到验证",
            "catalyst_source": "https://example.org/official",
            "catalyst_available_at": day + "T16:00:00+08:00",
            "strongest_counter": "产业订单变化存在不确定性且需持续检查",
            "decision_reason": "综合实际价格结构与产业资料核对后保留状态",
            "decision_state": row["market_state"],
            "core_industry_codes": row["industry_codes"],
            "specific_blocker": "当前仍有未兑现的真实订单及趋势结构证据需跟踪",
            "first_sufficient_evidence_trade_date": day,
        }



def surge_session(day, supported=False):
    state = "SUPPORTED" if supported else "ASSESSED"
    dimensions = {
        label: {"status": state,
                "finding": "本交易日独立复核了真实市场行情、产业证据与关键反证信息",
                "source": "data/research/sector_discovery_audit.json"}
        for label in engine.SURGE_DIMENSIONS
    }
    dimensions["funding_strength"].update(
        measurement_basis="PRICE_VOLUME_PROXY",
        observation_window="近5个完整交易日")
    dimensions["breadth"].update(sample_size=6 if supported else None,
                                 advancing_count=5 if supported else None)
    return {"trade_date": day, "dimensions": dimensions}


def surge_audit(day, market="观察", discovery="ONE_DAY_SURGE"):
    return {
        "asof_trade_date": day, "market_environment": "MIXED",
        "market_environment_reason": "市场出现不同板块轮动，需要甄别宽基资金影响",
        "market_environment_source": "data/research/sector_discovery_audit.json",
        "driver_type": "INDUSTRIAL_GROWTH",
        "discovery_basis": discovery,
        "catalyst_kind": "EVENT",
        "catalyst_fact": "存在已经核验的政策与产业新闻但盈利传导仍待核对",
        "catalyst_source": "https://example.org/catalyst",
        "catalyst_available_at": day + "T16:00:00+08:00",
        "strongest_counter": "目前核心行业仍存在较强资金分歧与持续性未知风险",
        "decision_reason": "按收盘前可得客观数据评估核心三级行业状态",
        "decision_state": market, "core_industry_codes": ["S630601"],
        "specific_blocker": "板块资金强度与产业订单仍有具体待验证事实",
        "first_sufficient_evidence_trade_date": day
    }



class TrendRegistryTests(unittest.TestCase):
    def test_missing_profit_proof_is_not_market_counter(self):
        missing = fact("INDUSTRY_FUNDAMENTALS", date="2026-11-10")
        missing["finding"] = "板块上涨但尚未形成覆盖全链的订单、利润兑现闭环"
        self.assertFalse(engine._valid_evidence(missing, "2026-11-10"))
        adverse = fact("INDUSTRY_FUNDAMENTALS", date="2026-11-10")
        adverse["finding"] = "核心产品价格同比下降，上市公司毛利率明显恶化"
        self.assertTrue(engine._valid_evidence(adverse, "2026-11-10"))
        old = fact("INDUSTRY_FUNDAMENTALS", date="2026-11-09")
        old["finding"] = missing["finding"]
        self.assertFalse(engine._valid_evidence(old, "2026-11-10"))


    def test_positive_quote_cannot_be_fresh_market_counter(self):
        quote = ("空调有效样本4只：当日+1.414%、相对主板映射样本中位+2.780个百分点、"
                 "当日广度75.00%、3日+4.605%/广度75.00%、5日+2.990%/"
                 "广度75.00%、量比1.133。")
        self.assertTrue(engine._positive_only_market_snapshot(quote))
        counter = fact("MARKET_STRUCTURE", date="2026-11-18")
        counter["finding"] = quote
        self.assertFalse(engine._valid_evidence(counter, "2026-11-18"))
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

    def test_current_hold_and_strongest_counter_need_real_explanation(self):
        row = theme(status="观察")
        sample = {"trade_date": "2026-11-18", "trends": [row]}
        add_future_audit(sample)
        quote = ("空调有效样本4只：当日+1.414%、相对主板映射样本中位+2.780个百分点、"
                 "当日广度75.00%、3日+4.605%/广度75.00%、5日+2.990%/"
                 "广度75.00%、量比1.133。")
        audit = row["confirmation_audit"]
        audit["strongest_counter"] = quote
        audit["specific_blocker"] = "仍需更多有效收盘承接、产业盈利传导与核心行业广度的共同确认。"
        row["contrary_evidence"] = [dict(
            fact("MARKET_STRUCTURE", date="2026-11-18"), finding=quote)]
        errors = engine._research_audit_errors(row, "2026-11-18")
        for expected in ("positive_snapshot_as_strongest_counter",
                         "generic_confirmation_blocker",
                         "positive_market_snapshot_as_counter"):
            self.assertIn(row["episode_id"] + ":" + expected, errors)
        audit["strongest_counter"] = "核心行业尚未突破前高，关键支撑承接仍有可核验的分歧"
        audit["specific_blocker"] = "核心成分股价格尚未收复前高，缺乏突破后的有效收盘承接证据"
        row["contrary_evidence"] = []
        self.assertEqual(engine._research_audit_errors(row, "2026-11-18"), [])

    def test_new_one_day_surge_requires_visible_stage(self):
        row = theme("相对强势异动", "观察", "2026-10-28")
        row["confirmation_audit"] = surge_audit("2026-10-28")
        self.assertIn(row["episode_id"] + ":d123_stage_missing",
                      engine._d123_stage_errors(row, None, "2026-10-28"))

    def test_d2_can_directly_confirm_and_close(self):
        first = theme("日内相对强势", "观察", "2026-10-27")
        first.update(d123_stage="D1", d123_trigger_trade_date="2026-10-27",
                     d123_decision="PENDING")
        second = copy.deepcopy(first)
        second.update(d123_stage="D2", market_state="趋势确认",
                      d123_decision="CONFIRMED",
                      d123_decision_trade_date="2026-10-28")
        self.assertEqual(engine._d123_stage_errors(second, first, "2026-10-28"), [])
        later = copy.deepcopy(second)
        later["market_state"] = "候选趋势"
        self.assertEqual(engine._d123_stage_errors(later, second, "2026-10-29"), [])
        later["d123_stage"] = "D3"
        self.assertIn(later["episode_id"] + ":d123_closed_stage_changed",
                      engine._d123_stage_errors(later, second, "2026-10-29"))

    def test_d123_stage_display_and_daily_progression(self):
        item = theme("电机", "观察", "2026-10-27")
        item.update(d123_stage="D1", d123_trigger_trade_date="2026-10-27",
                    d123_decision="PENDING")
        item["confirmation_audit"] = surge_audit("2026-10-27", discovery="CONTINUING_STRUCTURE")
        item["initial_discovery_basis"] = "CONTINUING_STRUCTURE"
        item["d123_trigger_evidence"] = fact("MARKET_STRUCTURE", "SUPPORT", "STRUCTURAL", "2026-10-27")
        self.assertEqual(engine._d123_stage_errors(item, None, "2026-10-27"), [])
        second = copy.deepcopy(item)
        second["d123_stage"] = "D2"
        self.assertEqual(engine._d123_stage_errors(second, item, "2026-10-28"), [])
        third = copy.deepcopy(second)
        third["d123_stage"] = "D3"
        self.assertIn(third["episode_id"] + ":d123_final_decision_missing",
                      engine._d123_stage_errors(third, second, "2026-10-29"))
        third["d123_decision"] = "NOT_CONFIRMED"
        third["d123_decision_trade_date"] = "2026-10-29"
        self.assertEqual(engine._d123_stage_errors(third, second, "2026-10-29"), [])
        fourth = copy.deepcopy(third)
        self.assertEqual(engine._d123_stage_errors(fourth, third, "2026-10-30"), [])
        fourth["d123_stage"] = "POST_D3"
        self.assertIn(third["episode_id"] + ":d123_stage_invalid",
                      engine._d123_stage_errors(fourth, third, "2026-10-30"))
        second["d123_stage"] = "D1"
        self.assertIn(item["episode_id"] + ":d123_progression_invalid",
                      engine._d123_stage_errors(second, item, "2026-10-28"))

    def test_single_day_surge_requires_first_review_with_full_matrix(self):
        obj = theme("新主题", "观察", "2026-10-27")
        obj["confirmation_audit"] = surge_audit("2026-10-27")
        missing = engine._surge_review_errors(obj, None, "2026-10-27")
        self.assertIn(obj["episode_id"] + ":surge_followup_missing", missing)
        obj["surge_followup"] = {
            "trigger_trade_date": "2026-10-27",
            "sessions": [surge_session("2026-10-27")],
            "decision": "PENDING", "decision_trade_date": None}
        self.assertEqual(engine._surge_review_errors(obj, None, "2026-10-27"), [])
        obj["surge_followup"]["sessions"][0]["dimensions"].pop("breadth")
        self.assertIn(obj["episode_id"] + ":surge_evidence_matrix_incomplete",
                      engine._surge_review_errors(obj, None, "2026-10-27"))

    def test_second_session_can_confirm_only_with_complete_independent_evidence(self):
        old = theme("机器人", "观察", "2026-10-27")
        old["confirmation_audit"] = surge_audit("2026-10-27")
        old["surge_followup"] = {
            "trigger_trade_date": "2026-10-27",
            "sessions": [surge_session("2026-10-27")],
            "decision": "PENDING", "decision_trade_date": None}
        now = copy.deepcopy(old)
        now["confirmation_audit"] = surge_audit(
            "2026-10-28", market="趋势确认", discovery="CONTINUING_STRUCTURE")
        now["market_state"] = "趋势确认"
        now["surge_followup"]["sessions"].append(surge_session("2026-10-28"))
        now["surge_followup"]["decision"] = "CONFIRMED"
        now["surge_followup"]["decision_trade_date"] = "2026-10-28"
        errs = engine._surge_review_errors(now, old, "2026-10-28")
        self.assertIn(now["episode_id"] + ":breadth:surge_confirmed_without_support", errs)
        now["surge_followup"]["sessions"][-1] = surge_session("2026-10-28", True)
        self.assertEqual(engine._surge_review_errors(now, old, "2026-10-28"), [])

    def test_money_strength_needs_provenance_and_breadth_needs_sample(self):
        item = theme("传感器", "观察", "2026-10-27")
        item["confirmation_audit"] = surge_audit("2026-10-27")
        item["surge_followup"] = {
            "trigger_trade_date": "2026-10-27",
            "sessions": [surge_session("2026-10-27", supported=True)],
            "decision": "PENDING", "decision_trade_date": None}
        evidence = item["surge_followup"]["sessions"][0]["dimensions"]
        evidence["funding_strength"]["measurement_basis"] = "UNVERIFIED"
        evidence["breadth"]["advancing_count"] = 9
        problems = engine._surge_review_errors(item, None, "2026-10-27")
        self.assertIn(item["episode_id"] + ":funding_strength_basis_invalid", problems)
        self.assertIn(item["episode_id"] + ":breadth_sample_invalid", problems)

    def test_liquidity_shock_requires_independent_sector_support(self):
        first = theme("科技链", "观察", "2026-10-27")
        first["confirmation_audit"] = surge_audit("2026-10-27")
        first["surge_followup"] = {
            "trigger_trade_date": "2026-10-27",
            "sessions": [surge_session("2026-10-27")],
            "decision": "PENDING", "decision_trade_date": None}
        current = copy.deepcopy(first)
        current["market_state"] = "趋势确认"
        current["confirmation_audit"] = surge_audit(
            "2026-10-28", market="趋势确认", discovery="CONTINUING_STRUCTURE")
        current["confirmation_audit"]["market_environment"] = "EVENT_LIQUIDITY_SHOCK"
        current["surge_followup"]["sessions"].append(surge_session("2026-10-28", True))
        current["surge_followup"]["decision"] = "CONFIRMED"
        current["surge_followup"]["decision_trade_date"] = "2026-10-28"
        self.assertIn(first["episode_id"] + ":surge_event_without_independent_sector_evidence",
                      engine._surge_review_errors(current, first, "2026-10-28"))
        current["surge_followup"]["event_independent_evidence"] = {
            "status": "SUPPORTED",
            "finding": "行业在资金冲击之前已经存在独立供需和核心价格结构",
            "source": "https://example.org/research"}
        self.assertEqual(engine._surge_review_errors(current, first, "2026-10-28"), [])

    def test_third_session_requires_yes_or_no_not_forced_confirmation(self):
        prior = theme("文化传媒", "观察", "2026-10-27")
        prior["confirmation_audit"] = surge_audit("2026-10-28", discovery="CONTINUING_STRUCTURE")
        prior["surge_followup"] = {
            "trigger_trade_date": "2026-10-27",
            "sessions": [surge_session("2026-10-27"), surge_session("2026-10-28")],
            "decision": "PENDING", "decision_trade_date": None}
        now = copy.deepcopy(prior)
        now["confirmation_audit"] = surge_audit("2026-10-29", discovery="CONTINUING_STRUCTURE")
        now["surge_followup"]["sessions"].append(surge_session("2026-10-29"))
        self.assertIn(now["episode_id"] + ":surge_third_close_decision_missing",
                      engine._surge_review_errors(now, prior, "2026-10-29"))
        now["surge_followup"]["decision"] = "NOT_CONFIRMED"
        now["surge_followup"]["decision_trade_date"] = "2026-10-29"
        self.assertEqual(engine._surge_review_errors(now, prior, "2026-10-29"), [])

        # Later new evidence can upgrade without rewriting the initial 3-session decision.
        later = copy.deepcopy(now)
        later["market_state"] = "趋势确认"
        later["confirmation_audit"] = surge_audit(
            "2026-11-02", market="趋势确认", discovery="CONTINUING_STRUCTURE")
        self.assertEqual(engine._surge_review_errors(later, now, "2026-11-02"), [])
        later["surge_followup"]["decision"] = "CONFIRMED"
        self.assertIn(now["episode_id"] + ":surge_final_judgement_rewritten",
                      engine._surge_review_errors(later, now, "2026-11-02"))

    def test_review_session_cannot_be_skipped_or_backdated(self):
        old = theme("测试异动", "观察", "2026-10-27")
        old["surge_followup"] = {
            "trigger_trade_date": "2026-10-27",
            "sessions": [surge_session("2026-10-27")],
            "decision": "PENDING", "decision_trade_date": None}
        current = copy.deepcopy(old)
        current["confirmation_audit"] = surge_audit("2026-10-28")
        self.assertIn(old["episode_id"] + ":surge_review_not_updated_this_close",
                      engine._surge_review_errors(current, old, "2026-10-28"))
        current["surge_followup"]["sessions"].append(surge_session("2026-10-27"))
        self.assertIn(old["episode_id"] + ":surge_review_trade_date_mismatch",
                      engine._surge_review_errors(current, old, "2026-10-28"))

    def test_new_d1_can_confirm_only_with_independent_structure_and_trigger(self):
        day = "2026-10-28"
        row = theme("新周期独立趋势", "趋势确认", day)
        row["confirmation_audit"] = surge_audit(
            day, market="趋势确认", discovery="CONTINUING_STRUCTURE")
        row.update(initial_discovery_basis="CONTINUING_STRUCTURE",
                   d123_stage="D1", d123_trigger_trade_date=day,
                   d123_decision="CONFIRMED", d123_decision_trade_date=day,
                   d123_trigger_evidence=fact(
                       "MARKET_STRUCTURE", "SUPPORT", "STRUCTURAL", day))
        self.assertEqual(engine._d123_stage_errors(row, None, day), [])
        later = dict(row, market_state="候选趋势")
        self.assertEqual(engine._d123_stage_errors(later, row, "2026-10-29"), [])
        self.assertIn(row["episode_id"] + ":d123_confirmation_state_mismatch",
                      engine._d123_stage_errors(later, None, day))
        later["d123_decision_trade_date"] = "2026-10-29"
        self.assertIn(row["episode_id"] + ":d123_final_decision_rewritten",
                      engine._d123_stage_errors(later, row, "2026-10-29"))
        row["initial_discovery_basis"] = "ONE_DAY_SURGE"
        self.assertIn(row["episode_id"] + ":d123_day_one_surge_cannot_confirm",
                      engine._d123_stage_errors(row, None, day))
        row["initial_discovery_basis"] = "CONTINUING_STRUCTURE"
        row.pop("d123_trigger_evidence")
        self.assertIn(row["episode_id"] + ":fresh_d1_trigger_missing",
                      engine._d123_stage_errors(row, None, day))


    def test_first_theme_timeout_requires_each_industry_own_verdict(self):
        episode = dict(d123_stage="D2", d123_decision="PENDING")
        child = dict(industry_code="S630601", industry_name="风电整机", market_state="候选趋势",
                     industry_lifecycle={"episodes": [episode]})
        parent = dict(theme(), d123_stage="D2", d123_decision="PENDING", industry_assessments=[child])
        expiry = dict(fact("MARKET_STRUCTURE", "SUPPORT"), industry_code="S630601",
                      industry_name="风电整机", exit_reason_code="D3_NOT_CONFIRMED")
        self.assertTrue(engine._industry_review_errors(parent, [], DAY))
        self.assertEqual(engine._industry_review_errors(parent, [expiry], DAY), [])
        self.assertTrue(engine._industry_review_errors(parent, [expiry], DAY, same_day=True))
        episode["d123_decision"] = "CONFIRMED"
        self.assertTrue(engine._industry_review_errors(parent, [expiry], DAY))
        self.assertIn("S630601:industry_exit_without_own_counter", str(engine._industry_review_errors(parent, [], DAY)))
        facts = [dict(fact(k, impact="STRUCTURAL"), industry_code="S630601")
                 for k in ("MARKET_STRUCTURE", "RELATIVE_STRENGTH")]
        self.assertEqual(engine._industry_review_errors(parent, facts, DAY), [])

    def test_pending_theme_cannot_claim_confirmation_even_with_a_confirmed_industry(self):
        child = dict(industry_code="S630601", market_state="趋势确认", benefit_level="CORE",
                     industry_lifecycle={"episodes": [{"d123_decision": "CONFIRMED"}]})
        for stage in ("D1", "D2"):
            parent = dict(theme(status="观察"), d123_stage=stage, d123_decision="PENDING",
                          industry_assessments=[child])
            self.assertEqual(engine._container_errors(parent), [])
            self.assertTrue(lifecycle.industry_route_confirmed(child))
            parent["market_state"] = "趋势确认"
            self.assertTrue(engine._container_errors(parent))
            parent["d123_decision"] = "CONFIRMED"
            self.assertEqual(engine._container_errors(parent), [])

    def test_retained_theme_tracks_downgrade_without_a_route_and_closes_once(self):
        child = dict(industry_code="S630601", market_state="候选趋势", benefit_level="CORE",
                     industry_lifecycle={"episodes": [{"d123_decision": "CONFIRMED"}]})
        parent = dict(theme(), d123_stage="D3", d123_decision="NOT_CONFIRMED",
                      d123_trigger_trade_date="2026-10-14", d123_decision_trade_date=OLD,
                      industry_assessments=[child])
        self.assertEqual(engine._container_errors(parent), [])
        self.assertFalse(lifecycle.industry_route_confirmed(child))
        self.assertTrue(engine._container_errors(dict(parent, market_state="趋势确认")))
        self.assertTrue(engine._container_errors(dict(parent, industry_assessments=[])))
        pending = copy.deepcopy(parent)
        pending["industry_assessments"][0]["industry_lifecycle"]["episodes"][0]["d123_decision"] = "PENDING"
        self.assertTrue(engine._container_errors(pending))
        facts = [dict(fact(k, impact="STRUCTURAL"), industry_code="S630601")
                 for k in ("MARKET_STRUCTURE", "MARKET_BREADTH")]
        self.assertTrue(engine._industry_review_errors(parent, facts[:1], DAY))
        self.assertEqual(engine._industry_review_errors(parent, facts, DAY), [])
        self.assertTrue(engine._industry_review_errors(parent, facts, "2026-10-20"))
        second = dict(child, industry_code="S630602")
        self.assertTrue(engine._industry_review_errors(dict(parent, industry_assessments=[child, second]),
                                                      facts, DAY))
        review = {"proposed_market_state": "失效", "d123_final_audit": engine.frozen_d3_verdict(parent)}
        self.assertEqual(engine._d123_terminal_exit_errors(review, parent, DAY), [])
        review["d123_final_audit"]["d123_decision_trade_date"] = DAY
        self.assertTrue(engine._d123_terminal_exit_errors(review, parent, DAY))

    def _foreign_commodity_price_case(self, state="候选趋势", d3=False):
        day = "2026-10-29"
        row = theme("跨市场商品", state, "2026-10-27")
        row.update(trend_basis="COMMODITY", d123_stage="D3" if d3 else "D2",
                   d123_trigger_trade_date="2026-10-27",
                   d123_decision="NOT_CONFIRMED" if d3 else "PENDING")
        add_future_audit({"trade_date": day, "trends": [row]})
        audit = row["confirmation_audit"]
        audit["discovery_basis"] = "COMMODITY_STRUCTURE"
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
            "market_blockers": ["MULTI_SESSION_PRICE_STRUCTURE_INSUFFICIENT"] if d3 else [],
        }
        if d3:
            audit["commodity_price_review"]["completed_price_structure"]["status"] = "INSUFFICIENT"
        return row, day

    def test_foreign_open_session_does_not_block_confirmed_commodity_trend(self):
        row, day = self._foreign_commodity_price_case(state="趋势确认")
        row["d123_decision"] = "CONFIRMED"
        self.assertEqual(engine._commodity_price_review_errors(row, day), [])
        # A foreign exchange's currently open session is not a missing close.
        row["confirmation_audit"]["commodity_price_review"]["current_quote"] = None
        self.assertEqual(engine._commodity_price_review_errors(row, day), [])

    def test_commodity_confirmation_still_needs_completed_multi_session_evidence(self):
        row, day = self._foreign_commodity_price_case(state="趋势确认")
        review = row["confirmation_audit"]["commodity_price_review"]
        review["completed_price_structure"]["completed_sessions"].pop()
        self.assertIn(row["episode_id"] + ":commodity_confirmation_without_completed_structure_and_supply",
                      engine._commodity_price_review_errors(row, day))
        review["completed_price_structure"]["completed_sessions"].append({
            "trade_date": "2026-10-28", "price_basis": "SETTLEMENT",
            "source": "https://example.org/day-two",
            "available_at": "2026-10-29T06:00:00+08:00",
        })
        review["independent_supply_driver"]["status"] = "UNVERIFIED"
        self.assertIn(row["episode_id"] + ":commodity_confirmation_without_completed_structure_and_supply",
                      engine._commodity_price_review_errors(row, day))

    def test_commodity_d3_cannot_use_missing_same_day_close_or_profit_only(self):
        row, day = self._foreign_commodity_price_case(d3=True)
        review = row["confirmation_audit"]["commodity_price_review"]
        self.assertEqual(engine._commodity_price_review_errors(row, day), [])
        review["market_blockers"] = ["CURRENT_FOREIGN_SESSION_UNSETTLED"]
        self.assertIn(row["episode_id"] + ":commodity_d3_market_blockers_invalid",
                      engine._commodity_price_review_errors(row, day))
        review["market_blockers"] = ["DOWNSTREAM_PROFIT_NOT_REALIZED"]
        self.assertIn(row["episode_id"] + ":commodity_d3_market_blockers_invalid",
                      engine._commodity_price_review_errors(row, day))
        review["market_blockers"] = ["NO_VERIFIABLE_COMPLETED_PRICES"]
        self.assertIn(row["episode_id"] + ":commodity_d3_price_reference_contradiction",
                      engine._commodity_price_review_errors(row, day))
        review["market_blockers"] = ["MULTI_SESSION_PRICE_STRUCTURE_INSUFFICIENT"]
        review["completed_price_structure"]["status"] = "SUPPORTED"
        self.assertIn(row["episode_id"] + ":commodity_d3_blockers_contradict_supporting_evidence",
                      engine._commodity_price_review_errors(row, day))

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

    def _d3_timeout_case(self):
        day = "2026-10-29"
        previous = theme("复核到期行业", "候选趋势", "2026-10-27")
        previous.update(d123_stage="D2", d123_decision="PENDING",
                        d123_trigger_trade_date="2026-10-27",
                        d123_decision_trade_date=None)
        verdict_day = day
        final = {
            "d123_stage": "D3", "d123_decision": "NOT_CONFIRMED",
            "d123_decision_trade_date": verdict_day,
            "d123_trigger_trade_date": "2026-10-27",
            "market_state": "候选趋势",
            "confirmation_audit": surge_audit(
                day, market="候选趋势", discovery="CONTINUING_STRUCTURE"),
            "dimensions": surge_session(day)["dimensions"],
        }
        review = {
            "exit_reason_code": "D3_NOT_CONFIRMED",
            "proposed_market_state": "失效",
            "d123_final_audit": final,
        }
        return previous, review, day

    def test_d3_timeout_is_audited_exit_without_fake_market_breakdown(self):
        previous, review, day = self._d3_timeout_case()
        self.assertEqual(engine._d123_terminal_exit_errors(review, previous, day), [])
        review["d123_final_audit"]["dimensions"].pop("breadth")
        self.assertIn(previous["episode_id"] + ":d3_timeout_eight_dimensions_missing",
                      engine._d123_terminal_exit_errors(review, previous, day))
        review["d123_final_audit"]["dimensions"] = surge_session(day)["dimensions"]
        review["d123_final_audit"]["d123_decision"] = "PENDING"
        self.assertIn(previous["episode_id"] + ":d3_timeout_verdict_invalid",
                      engine._d123_terminal_exit_errors(review, previous, day))

class ConfirmedIndustryReviewTests(unittest.TestCase):
    def setUp(self):
        self.code = "S630601"
        self.row = dict(industry_code=self.code, market_state="趋势确认",
                        industry_lifecycle={"episodes": [{"d123_decision": "CONFIRMED"}]})
        self.prior = dict(theme(), industry_assessments=[self.row], d123_decision="CONFIRMED")
        self.counter = [dict(fact(k, impact="STRUCTURAL"), industry_code=self.code)
                        for k in ("MARKET_STRUCTURE", "MARKET_BREADTH")]
        self.support = dict(fact("MARKET_STRUCTURE", "SUPPORT", "STRUCTURAL"),
                            industry_code=self.code, finding="核心成分回踩原突破位后重新站稳，低点抬升")

    def review(self, rows, facts):
        return engine._industry_review_errors(self.prior, facts, DAY, now={"industry_assessments": rows})

    def test_retention_gaps_do_not_block_the_close(self):
        self.assertEqual(self.review([self.row], []), [])
        self.assertEqual(self.review([self.row], self.counter), [])
        lower = dict(self.row, market_state="候选趋势")
        self.assertTrue(self.review([lower], [self.support]))  # A downgrade needs its own counter.
        self.assertEqual(self.review([lower], self.counter), [])
        self.prior["industry_assessments"] = [lower]
        self.assertEqual(self.review([lower], []), [])
        self.assertIn("industry_recovery_without_own_support", str(self.review([self.row], [self.support])))
        proof = [dict(self.support, dimension=k)
                 for k in ("MARKET_STRUCTURE", "MARKET_BREADTH", "RELATIVE_STRENGTH")]
        self.assertEqual(self.review([self.row], proof), [])
        for change in (dict(industry_code="S630602"), dict(trade_date=OLD), dict(direction="COUNTER")):
            self.assertTrue(self.review([self.row], proof[:2] + [dict(proof[2], **change)]))

    def test_downgrade_requires_material_counter_on_own_market_structure(self):
        for state in ("候选趋势", "观察"):
            lower = dict(self.row, market_state=state)
            for change in (dict(dimension="RELATIVE_STRENGTH"), dict(dimension="MARKET_BREADTH"),
                           dict(impact="NORMAL"), dict(trade_date=OLD), dict(industry_code="S630602")):
                facts = [self.support, dict(self.counter[0], **change)]
                self.assertIn("core_downgrade_without_own_counter", str(self.review([lower], facts)))
            self.assertEqual(self.review([lower], [self.counter[0]]), [])

    def test_timeout_is_scoped_to_a_removed_industry_and_its_third_close(self):
        row = self.row
        row.update(industry_name="风电整机", market_state="候选趋势")
        history = row["industry_lifecycle"]["episodes"][0]["state_history"] = [
            dict(trade_date="2026-10-14", to="趋势确认"), dict(trade_date="2026-10-15", to="观察")]
        self.prior["industry_assessments"].append(dict(row, industry_code="S630602"))
        sibling = self.prior["industry_assessments"][1]
        timeout = dict(self.support, exit_reason_code="RECOVERY_TIMEOUT", industry_name="风电整机")
        self.assertTrue(self.review([sibling], [timeout]))
        history.append(dict(trade_date=OLD, to="候选趋势"))
        self.assertEqual(self.review([sibling], [timeout]), [])
        self.assertTrue(self.review([row, sibling], [timeout]))
        self.assertTrue(self.review([sibling], [timeout, timeout]))
        for change in (dict(industry_code="S630602"), dict(industry_name="别的行业"),
                       dict(trade_date=OLD), dict(dimension="MARKET_BREADTH")):
            self.assertTrue(self.review([sibling], [dict(timeout, **change)]))
        self.assertTrue(engine._industry_review_errors(self.prior, [timeout], DAY))
        counters = [dict(e, industry_code="S630602") for e in self.counter]
        self.assertEqual(engine._industry_review_errors(self.prior, [timeout, *counters], DAY), [])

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
        check_note("缺少修复依据")
        revisions = scan["same_day_revisions"] = [{"changes": [dict(review, evidence=[self.support])]}]
        check_note(None)
        revisions.append({"changes": [dict(review, evidence=self.counter)]})
        check_note("缺少修复依据")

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
        self.assertTrue(engine._industry_review_errors(self.prior, self.counter, DAY))
        both = self.counter + [dict(e, industry_code="S630602") for e in self.counter]
        self.assertTrue(self.review([], both))
        self.assertEqual(engine._industry_review_errors(self.prior, both, DAY), [])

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


class SameDayExitTests(unittest.TestCase):
    def setUp(self):
        from datetime import datetime

        clock = patch.object(engine, "datetime", wraps=datetime)
        clock.start().now.return_value = datetime.fromisoformat(DAY + "T21:00:00+08:00")
        self.addCleanup(clock.stop)
        row = dict(industry_code="S630601", market_state="观察",
                   industry_lifecycle={"episodes": [{"d123_decision": "CONFIRMED"}]})
        self.parent = dict(theme(first="2026-10-14"), trend_basis="COMMODITY",
                           d123_stage="D3", d123_decision="NOT_CONFIRMED",
                           d123_trigger_trade_date="2026-10-14", d123_decision_trade_date=OLD,
                           industry_assessments=[row])
        _, self.old = fixture()
        self.old["trends"] = [theme("左"), self.parent, theme("右")]
        self.old["generated_at"] = DAY + "T19:00:00+08:00"
        self.old["scan_audit"].update(active_research_contract=engine.ACTIVE_RESEARCH_CONTRACT,
                                      sw3_lifecycle_contract=engine.SW3_CONTRACT)
        self.new = copy.deepcopy(self.old)
        self.new["trends"].pop(1)
        self.new["generated_at"] = DAY + "T20:00:00+08:00"
        self.exit = dict(episode_id=self.parent["episode_id"], decision="EXIT",
                         previous_market_state="候选趋势", previous_trend_state="T1",
                         proposed_market_state="失效", exit_reason_code="D3_NOT_CONFIRMED",
                         d123_final_audit=engine.frozen_d3_verdict(self.parent),
                         reason="最后一个行业核心破位且参与收缩，结束本轮跟踪。",
                         evidence=[dict(fact(k, impact="STRUCTURAL"), industry_code="S630601")
                                   for k in ("MARKET_STRUCTURE", "MARKET_BREADTH")])
        self.revision = dict(previous_registry_blob_sha=SHA, previous_generated_at=self.old["generated_at"],
                             revised_at=self.new["generated_at"], reason=self.exit["reason"],
                             changes=[], exits=[self.exit])
        self.new["scan_audit"]["same_day_revisions"] = [self.revision]

    def test_exit_only_preserves_close_and_displays_original_verdict(self):
        from scripts.render_trend_report import _render_tables
        from scripts.trend_research_boundary import research_view

        self.assertEqual(engine.validate(self.old, self.new, SHA), [])
        before = copy.deepcopy(self.new)
        report = _render_tables(self.new, {"signals": []}, False)
        self.assertEqual(report.count("A（整主题）"), 1)
        self.assertIn(f"D3未确认（{OLD}），本轮结束行业跟踪", report)
        self.assertEqual([t["trend_name"] for t in research_view(self.new)["active_themes"]], ["左", "右"])
        self.assertEqual(self.new, before)

    def test_only_audited_removals_preserve_order_and_original_decision(self):
        for edit in (lambda rows, rev: rows.reverse(),
                     lambda rows, rev: rows.append(theme("新增")),
                     lambda rows, rev: rows.pop(),
                     lambda rows, rev: rev["exits"].clear(),
                     lambda rows, rev: rev["exits"].append(self.exit),
                     lambda rows, rev: rev["exits"][0]["d123_final_audit"].update(d123_decision_trade_date=DAY),
                     lambda rows, rev: rev["exits"][0]["evidence"].pop(),
                     lambda rows, rev: rev["exits"][0]["evidence"][1].update(trade_date=OLD),
                     lambda rows, rev: rev["exits"][0]["evidence"][0].update(industry_code="S630602")):
            proposed = copy.deepcopy(self.new)
            edit(proposed["trends"], proposed["scan_audit"]["same_day_revisions"][-1])
            self.assertTrue(engine.validate(self.old, proposed, SHA))
        self.new["scan_audit"]["state_migration_gate"]["exits"].append(self.exit)
        self.assertIn("same_day_original_close_audit_rewritten", engine.validate(self.old, self.new, SHA))

    def test_recovery_timeout_cannot_rewrite_d3_or_invalidate_commodity(self):
        row = self.parent["industry_assessments"][0]
        row["industry_name"] = "风电整机"
        history = row["industry_lifecycle"]["episodes"][0]["state_history"] = [
            dict(trade_date="2026-10-14", to="趋势确认"), dict(trade_date=OLD, to="观察"),
            dict(trade_date=DAY, to="候选趋势"), dict(trade_date=DAY, to="观察")]
        self.exit["evidence"] = [dict(self.exit["evidence"][0], direction="SUPPORT",
                                      exit_reason_code="RECOVERY_TIMEOUT", industry_name="风电整机")]
        self.assertIn("invalid_recovery_exit", str(engine.validate(self.old, self.new, SHA)))
        history.insert(1, dict(trade_date="2026-10-15", to="候选趋势"))
        self.assertEqual(engine.validate(self.old, self.new, SHA), [])
        self.exit["exit_reason_code"] = "RECOVERY_TIMEOUT"
        self.exit.pop("d123_final_audit")
        self.parent["trend_basis"] = "A_SHARE"
        self.assertTrue(engine.validate(self.old, self.new, SHA))
        self.parent.update(d123_decision="CONFIRMED", trend_basis="COMMODITY")
        self.assertTrue(engine.validate(self.old, self.new, SHA))
        self.parent["trend_basis"] = "A_SHARE"
        self.assertEqual(engine.validate(self.old, self.new, SHA), [])
        self.exit["evidence"].clear()
        self.assertTrue(engine.validate(self.old, self.new, SHA))

    def test_pending_market_exit_needs_own_counters_without_advancing_stage(self):
        self.exit.pop("d123_final_audit")
        self.exit["exit_reason_code"] = "MARKET_INVALIDATED"
        self.parent.update(trend_basis="A_SHARE", d123_decision="PENDING", d123_decision_trade_date=None)
        child = self.parent["industry_assessments"][0]["industry_lifecycle"]["episodes"][0]
        for stage in ("D1", "D2"):
            self.parent["d123_stage"] = stage
            child.update(d123_stage=stage, d123_decision="PENDING")
            self.assertEqual(engine.validate(self.old, self.new, SHA), [])
            self.exit["evidence"][1]["industry_code"] = "S630602"
            self.assertIn("industry_exit_without_own_counter", str(engine.validate(self.old, self.new, SHA)))
            self.exit["evidence"][1]["industry_code"] = "S630601"
        self.parent["trend_basis"] = "COMMODITY"
        self.assertIn("exit_without_independent_market_counter", str(engine.validate(self.old, self.new, SHA)))

    def test_exit_target_is_always_inactive(self):
        self.parent.update(trend_basis="A_SHARE", d123_decision="CONFIRMED")
        self.exit.pop("d123_final_audit")
        self.exit["exit_reason_code"] = "MARKET_INVALIDATED"
        self.assertEqual(engine.validate(self.old, self.new, SHA), [])
        for target in ("新异动", "高潮/衰退", "观察", None):
            self.exit["proposed_market_state"] = target
            self.assertIn("exit_target", str(engine.validate(self.old, self.new, SHA)))

    def test_no_extra_d3_or_commodity_invalidation_from_equities(self):
        self.parent.update(d123_stage="D2", d123_decision="PENDING")
        self.assertIn("d3_timeout_prior_stage_invalid", str(engine.validate(self.old, self.new, SHA)))
        self.parent.update(d123_decision="CONFIRMED")
        self.exit.pop("d123_final_audit")
        self.exit["exit_reason_code"] = "MARKET_INVALIDATED"
        self.assertIn("exit_without_independent_market_counter", str(engine.validate(self.old, self.new, SHA)))
        self.parent["trend_basis"] = "A_SHARE"
        self.assertEqual(engine.validate(self.old, self.new, SHA), [])


class ConfirmationEvidenceTests(unittest.TestCase):
    def setUp(self):
        self.code = "S370403"
        self.today = dict(trade_date=DAY, previous_observed_session_date=OLD,
                          return_sample_size=6, advancing_count=5, advance_ratio=.8333,
                          median_1d_pct=3.663, market_median_1d_pct=-.579,
                          relative_1d_vs_market_median_pct=4.242, prior_range_sample_size=6,
                          close_above_prior_day_high_count=4, close_below_prior_day_low_count=1)
        self.prev = dict(self.today, trade_date=OLD, advancing_count=4, advance_ratio=.6667)
        self.sector = dict(id="industry:" + self.code, daily_structure=dict(series=[self.prev, self.today]))
        self.data = dict(trade_date=DAY, industry_count=1, sectors=[self.sector])
        self.facts = [dict(fact(dim, "SUPPORT", "STRUCTURAL"), industry_code=self.code)
                      for dim in ("MARKET_STRUCTURE", "MARKET_BREADTH", "RELATIVE_STRENGTH")]
        self.quote("当日中位+3.663%、相对市场+4.242个百分点、上涨5/6，3日广度66.67%。")
        self.ep = dict(d123_decision="CONFIRMED", d123_decision_trade_date=DAY,
                       confirmation_evidence=self.facts)
        self.row = dict(industry_code=self.code, industry_lifecycle=dict(episodes=[self.ep]))
        self.audit = dict(core_industry_codes=[self.code], strongest_counter="当日仍有1/6跌破前日低点。",
                          decision_reason="多日结构和广度共同支持当日确认。")
        self.theme = dict(episode_id="A", d123_stage="D2", d123_decision_trade_date=DAY,
                          market_state="趋势确认", industry_assessments=[self.row],
                          confirmation_audit=self.audit)
        self.review = dict(evidence=self.facts[:])

    def quote(self, text):
        for e in self.facts:
            e["finding"] = text

    def check(self, previous=None):
        # Mirror the public gate: industry identity is checked before quote review.
        errors = lifecycle.confirmation_evidence_errors(self.ep, self.code, DAY)
        return errors or engine._confirmation_errors(
            dict(trade_date=DAY, trends=[self.theme]), previous or {}, {"A": self.review}, self.data)

    def test_evidence_sources_use_one_production_policy(self):
        for source, valid in (("https://example.org/report", True), ("data/research/a.json", True),
                              ("research/close.json", True), ("validation/replay.json", False),
                              ("data/../validation/replay.json", False), ("", False)):
            with self.subTest(source=source):
                self.facts[0]["source"] = source
                self.assertEqual(lifecycle._valid_evidence(self.facts[0], DAY), valid)
                self.assertEqual(engine._valid_evidence(self.facts[0], DAY), valid)
                self.assertEqual(not self.check(), valid)

    def test_industry_and_review_keep_their_distinct_requirements(self):
        earlier = dict(self.facts[0], trade_date=OLD)
        self.assertTrue(engine._valid_evidence(earlier, DAY))
        self.assertFalse(lifecycle._valid_evidence(earlier, DAY))
        short = dict(self.facts[0], finding="资料来自当日实地调研")
        self.assertTrue(engine._valid_evidence(short, DAY))
        self.assertFalse(lifecycle._valid_evidence(short, DAY))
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
        before, after = fixture()
        for registry in (before, after):
            registry["trends"] = []
            registry.setdefault("scan_audit", {}).update(
                active_research_contract=engine.ACTIVE_RESEARCH_CONTRACT,
                sw3_lifecycle_contract=engine.SW3_CONTRACT)
        gate = after["scan_audit"]["state_migration_gate"]
        gate.update(reviews=[], active_baseline_archive={"themes": [], "industries": []})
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

    def test_counter_copy_unresolved_gap_and_missing_d2_core_evidence(self):
        self.audit["specific_blocker"] = "核心行业仍缺同日相对强度支持。"
        self.audit["strongest_counter"] = self.audit["decision_reason"] + "！"
        self.review["evidence"][-1] = dict(self.facts[-1], industry_code="S280601")
        self.assertCountEqual(self.check(), ["A:independent_counter_required",
                                             "A:unresolved_confirmation_blocker",
                                             "A:S370403:core_confirmation_evidence_incomplete"])

    def test_positive_but_narrowing_only_needs_counter(self):
        self.prev.update(advancing_count=6, advance_ratio=1, median_1d_pct=4,
                         relative_1d_vs_market_median_pct=4.579)
        self.assertEqual(self.check(), ["S370403:confirmation_counter_required:MARKET_BREADTH"])
        self.facts.append(dict(self.facts[1], direction="COUNTER",
                               finding="当日上涨5/6，广度和相对强度均回落，但仍普涨且跑赢。"))
        self.assertEqual(self.check(), [])

    def test_conflict_under_pending_parent_requires_independent_review(self):
        self.theme["market_state"] = "候选趋势"
        self.today.update(median_1d_pct=-.899, market_median_1d_pct=-.514,
                          relative_1d_vs_market_median_pct=-.385)
        self.quote("当日中位-0.899%、相对市场-0.385个百分点、上涨5/6。")
        self.facts.append(dict(self.facts[2], direction="COUNTER",
                               finding="相对市场-0.385个百分点，当日行业跑输市场。"))
        self.facts.append(dict(self.facts[2], window_trading_days=3))
        self.assertIn("S370403:continuity_review_required:RELATIVE_STRENGTH", self.check())
        self.facts[-1]["finding"] = "三日累计仍跑赢市场，今日回落未抹去前两日的相对优势。"
        self.assertEqual(self.check(), [])
        self.facts[-1]["trade_date"] = OLD
        self.assertTrue(self.check())

    def test_weak_day_alone_does_not_veto_or_reopen_old_confirmation(self):
        self.today.update(median_1d_pct=-.509, market_median_1d_pct=-.514,
                          relative_1d_vs_market_median_pct=.005)
        self.quote("当日中位-0.509%、相对市场+0.005个百分点、上涨5/6。")
        self.assertEqual(self.check(), [])
        self.prev.update(advancing_count=6, advance_ratio=1)
        self.assertIn("S370403:continuity_review_required:MARKET_STRUCTURE", self.check())
        self.ep["d123_decision_trade_date"] = self.theme["d123_decision_trade_date"] = OLD
        for evidence in self.facts:
            evidence["trade_date"] = OLD
        self.data = {}
        self.assertEqual(self.check({"A": {"market_state": "趋势确认"}}), [])


class BusinessModelEvidenceProtocolTests(unittest.TestCase):
    """The single canonical trend protocol must keep leading-evidence research non-gating."""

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
