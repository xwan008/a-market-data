import copy
import unittest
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

def exit_theme(after,facts=None):
    after["trends"]=[]
    audit=after["scan_audit"]["state_migration_gate"]
    audit["reviews"]=[]
    audit["exits"]=[{"episode_id":"A#"+OLD,"decision":"EXIT",
        "previous_market_state":"候选趋势","proposed_market_state":"高潮/衰退",
        "previous_trend_state":"T1","reason":"行情结构走弱和广度收缩经独立证据核实，进入衰退并退出有效跟踪",
        "evidence":facts if facts is not None else [
            fact("MARKET_STRUCTURE",impact="STRUCTURAL"),fact("MARKET_BREADTH")]}]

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

    def test_etf_market_event_cannot_confirm_without_independent_sector_support(self):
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
        row["initial_discovery_basis"] = "ONE_DAY_SURGE"
        self.assertIn(row["episode_id"] + ":d123_day_one_surge_cannot_confirm",
                      engine._d123_stage_errors(row, None, day))
        row["initial_discovery_basis"] = "CONTINUING_STRUCTURE"
        row.pop("d123_trigger_evidence")
        self.assertIn(row["episode_id"] + ":fresh_d1_trigger_missing",
                      engine._d123_stage_errors(row, None, day))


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

    def _d3_timeout_case(self, legacy=False):
        day = "2026-10-29"
        previous = theme("复核到期行业", "候选趋势", "2026-10-27")
        previous.update(d123_stage="D2", d123_decision="PENDING",
                        d123_trigger_trade_date="2026-10-27",
                        d123_decision_trade_date=None)
        verdict_day = day
        if legacy:
            previous.update(d123_stage="D3", d123_decision="NOT_CONFIRMED",
                            d123_decision_trade_date="2026-10-28")
            verdict_day = "2026-10-28"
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

class BusinessModelEvidenceProtocolTests(unittest.TestCase):
    """The single canonical trend protocol must keep leading-evidence research non-gating."""

    def test_leading_evidence_discovery_and_audit_without_new_gates(self):
        from pathlib import Path

        protocol = (
            Path(__file__).resolve().parents[1]
            / "skill" / "TREND_REGISTRY_PROTOCOL.md"
        ).read_text(encoding="utf-8")
        for requirement in (
            "用户规模/活跃度",
            "广告或订阅变现",
            "按其真实商业模式主动检索",
            "领先证据遗漏审计（沿用现有字段）",
            "已搜索但未找到可靠证据",
            "资料未覆盖/研究尚未完成",
            "不新增数据字段、评分、迁移Gate",
            "不改变D1—D3与handoff资格",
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
            "产业证据检索优先级（研究顺序，不是新Gate）",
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
