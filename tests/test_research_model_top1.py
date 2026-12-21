"""Contract tests for research-only TOP1 routing; no production fixtures changed."""
import copy
import json
import unittest
from unittest.mock import patch
from scripts import research_model_top1 as mod
from scripts import trend_buy_prescreen_core as pre
from scripts import trend_buy_token_views as views


class ComparisonFactsTest(unittest.TestCase):
    def setUp(self):
        self.day = "2026-12-21"
        closes = [100] * 65
        closes[-21], closes[-20], closes[-5], closes[-1] = 84, 120, 110, 105
        history = pre.metrics([{"close": c, "volume": 1} for c in closes])
        self.groups = [{"industry_code": "S1", "companies": [
            {"code": "000001", "prescreen": {"history": history}}]}]
        self.audit = {"trade_date": self.day, "sectors": [
            {"kind": "industry", "id": "industry:S2", "median_5d_pct": 8},
            {"kind": "industry", "id": "industry:S1", "median_5d_pct": 3}]}
        self.flow = {"industry_code": "S1", "status": "VERIFIED", "provider": "tencent"}
        self.admission = {"trade_date": self.day, "fund_flow": {"groups": [self.flow]}}

    def project(self, nets):
        daily = [{"main_net_cny": n, "amount_cny": a}
                 for n, a in zip(nets, [500, 100, 300, 100, 200, 100], strict=True)]
        self.flow["stocks"] = {"000001": {"daily": daily, "windows": views.funds.metrics(daily)}}
        before = copy.deepcopy((self.groups, self.admission, self.audit))
        facts = views.comparison_facts(self.groups, self.admission, self.audit)
        self.assertEqual(before, (self.groups, self.admission, self.audit))
        return facts["S1"]["stocks"]["000001"]

    def test_complete_intervals_sw3_and_turnover_weighted_flow(self):
        stock = self.project([400, 10, 30, -20, -10, 10])
        self.assertEqual(stock["return_5d_pct"], 5)
        self.assertEqual(stock["return_20d_pct"], 25)
        self.assertEqual(stock["excess_5d_pp"], 2)
        self.assertEqual(stock["prior_2d_net_pct"], 10)
        self.assertEqual(stock["recent_3d_net_pct"], -5)
        self.assertEqual(stock["net_5d_pct"], 2.5)
        self.assertEqual(stock["positive_days_5d"], 3)
        self.assertEqual(stock["peak_inflow_share_pct"], 60)

    def test_missing_benchmark_and_no_positive_days(self):
        self.audit["sectors"].pop()
        stock = self.project([100, -1, -2, 0, 0, -1])
        self.assertIsNone(stock["excess_5d_pp"])
        self.assertIsNone(stock["peak_inflow_share_pct"])
        self.assertEqual(stock["positive_days_5d"], 0)

    def test_incomplete_funds_and_stale_sector(self):
        self.flow.update(status="INCOMPLETE", provider=None, stocks={})
        result = views.comparison_facts(self.groups, self.admission, self.audit)["S1"]
        self.assertEqual(result["fund_status"], "INCOMPLETE")
        self.assertNotIn("net_5d_pct", result["stocks"]["000001"])
        self.audit["trade_date"] = "2026-12-18"
        with self.assertRaisesRegex(ValueError, "SECTOR_AUDIT_DATE_MISMATCH"):
            views.comparison_facts(self.groups, self.admission, self.audit)


class ModelTop1Test(unittest.TestCase):
    def setUp(self):
        self.codes = ["601288", "601328", "601939", "601658", "601398"]
        self.day = "2026-11-24"
        self.admission = {"trade_date": self.day, "prescreen_version": "CANONICAL",
                          "selected_company_count": 5,
                          "industries": [{"industry_code": "S480201", "selected_codes": self.codes}]}
        self.raw = json.dumps(self.admission).encode()
        self.research = {"trade_date": self.day, "schema_version": "trend_buy_research_v2",
                         "prescreen_version": "CANONICAL", "mode": "MODEL_TOP1_RESEARCH",
                         "coverage_complete": True, "publication_audit": dict.fromkeys(mod.AUDIT, True),
                         "selected_company_count": 5,
                         "companies": [{"code": c, "industry_code": "S480201", "market_state": "趋势确认",
                                        "source_review": "synthetic test evidence", "transmission": "SUPPORTED",
                                        "theme_link_verified": True, "asof_price": 9.0}
                                       for c in self.codes]}
        self.structure = {"reference_trade_date": self.day,
                          "contract_id": "a-share-low-risk-price-structure",
                          "companies": {c: {"data_status": "verified", "data_date": self.day,
                                          "history_points": 65, "low_risk_eligible": True,
                                          "current_price": 9.0, "ma20": 9.1, "ma60": 9.2}
                                        for c in self.codes}}
        self.pick = {"industry_code": "S480201", "candidate_codes": list(self.codes),
                     "status": "COMPLETE", "top1_code": "601328", "reason": "synthetic decision",
                     "completion_gate": dict.fromkeys(mod.GATES, True),
                     "research_matrix": {c: {k: {"status": "VERIFIED_FACT", "sources": ["synthetic"]}
                                             for k in "ABCDE"} for c in self.codes},
                     "dynamic_comparison": {c: dict.fromkeys(mod.DIMENSIONS, "synthetic")
                                            for c in self.codes},
                     "comparison_reasons": {c: "synthetic" for c in self.codes if c != "601328"},
                     "strongest_counter": "synthetic", "falsifier": "synthetic"}
        self.selections = {"trade_date": self.day, "source_blob": mod.git_blob_sha(self.raw),
                           "prompt_version": mod.VERSION, "items": [self.pick]}

    def run_model(self):
        return mod.run(self.raw, self.research, self.structure, self.selections)

    def test_only_locked_top1_is_evaluated(self):
        with patch.object(mod,"evaluate_eligibility",wraps=mod.evaluate_eligibility) as evaluate:
            result=self.run_model()
        evaluate.assert_called_once()
        self.assertEqual(evaluate.call_args.args[0]["code"],"601328")
        item=result["items"][0]
        self.assertEqual(item["candidate_codes"],self.codes)
        self.assertEqual(item["top1_code"],"601328")
        self.assertTrue(item["monitoring_eligible"])
        self.assertEqual(item["candidate"]["current_price"],self.research["companies"][1]["asof_price"])
        self.assertFalse(result["production_eligible"])

    def test_abstention_skips_candidate_evaluation(self):
        self.pick.update(status="INCOMPLETE",top1_code=None)
        with patch.object(mod,"evaluate_eligibility") as evaluate:
            result=self.run_model()
        evaluate.assert_not_called()
        self.assertEqual(result["evaluated_count"],0)

    def test_locked_recovery_preserves_original_decision(self):
        old=self.run_model()["items"][0]
        self.structure["companies"]["601328"]["current_price"]=10
        with patch.object(mod,"evaluate_eligibility") as evaluate:
            result=mod.run(self.raw,self.research,self.structure,self.selections,
                           protected_decisions={self.pick["industry_code"]:old})
        evaluate.assert_not_called()
        self.assertEqual(result["items"][0],old)
        self.assertIsNot(result["items"][0],old)

    def test_ineligible_top1_is_not_replaced(self):
        company=self.research["companies"][1]
        for transmission,status in (("NOT_SUPPORTED","EXCLUDED"),("UNCERTAIN","UNVERIFIED")):
            with self.subTest(status=status):
                company["transmission"]=transmission
                item=self.run_model()["items"][0]
                self.assertEqual(item["top1_code"],"601328")
                self.assertEqual(item["candidate_status"],status)
                self.assertFalse(item["monitoring_eligible"])

    def test_fail_closed_before_candidate_evaluation(self):
        mutations = [
            lambda: self.pick.update(candidate_codes=list(reversed(self.codes))),
            lambda: self.pick.update(top1_code="600000"),
            lambda: self.pick["completion_gate"].update(core_flow_verified=False),
            lambda: self.pick["research_matrix"]["601288"]["A"].update(status="UNKNOWN"),
            lambda: self.pick["dynamic_comparison"].pop("601288"),
            lambda: self.pick.update(entry_zone=[9, 10]),
            lambda: self.selections.update(source_blob="bad"),
            lambda: self.selections.update(trade_date="2026-11-25"),
            lambda: self.research["companies"].pop(),
            lambda: self.research["companies"][0].update(market_state="候选趋势"),
        ]
        state = copy.deepcopy((self.pick, self.selections, self.research))
        for mutate in mutations:
            self.pick, self.selections, self.research = copy.deepcopy(state)
            self.selections["items"] = [self.pick]
            with self.subTest(mutation=mutate), patch.object(mod,"evaluate_eligibility") as evaluate:
                mutate()
                with self.assertRaises(ValueError):
                    self.run_model()
                evaluate.assert_not_called()


if __name__ == "__main__":
    unittest.main()
