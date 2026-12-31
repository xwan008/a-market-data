"""Contract tests for research-only TOP1 routing; no production fixtures changed."""
import copy
import json
import unittest
from unittest.mock import patch
from scripts import research_model_top1 as mod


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

    def test_repair_below_ma20_is_not_an_automatic_veto(self):
        stock = self.structure["companies"][self.pick["top1_code"]]
        stock.update(trend_phase="REPAIRING", fresh_break=False)
        self.assertLess(stock["current_price"], stock["ma20"])
        self.assertTrue(self.run_model()["items"][0]["monitoring_eligible"])
        stock.update(trend_phase="FAILED")
        self.assertEqual(self.run_model()["items"][0]["candidate_status"], "EXCLUDED")

    def test_incomplete_skips_candidate_evaluation(self):
        self.pick.update(status="INCOMPLETE",top1_code=None)
        with patch.object(mod,"evaluate_eligibility") as evaluate:
            result=self.run_model()
        evaluate.assert_not_called()
        self.assertEqual(result["evaluated_count"],0)

    def abstain(self):
        reference, rival = self.codes[1], self.codes[0]
        self.pick.update(status="NO_SELECTION", top1_code=None,
                         abstention=dict(basis="EDGE_NEGATED", reference_code=reference, rival_code=rival),
                         strongest_counter="当日回流强于同业", reason="放量回落，收盘跌回区间内",
                         falsifier="再攻获连续承接")
        self.pick["comparison_reasons"][reference] = "资金集中在冲高日，价格未能承接"

    def test_completed_abstention_requires_full_comparison_and_specific_opposition(self):
        self.abstain()
        original = copy.deepcopy(self.pick)
        for basis in ("NO_CLEAR_EDGE", "EDGE_NEGATED", "ALL_VETOED"):
            self.pick["abstention"]["basis"] = basis
            with self.subTest(basis=basis), patch.object(mod, "evaluate_eligibility") as evaluate:
                result = self.run_model()
                evaluate.assert_not_called()
                self.assertFalse(result["items"][0]["monitoring_eligible"])
                self.assertIsNone(result["items"][0]["top1_code"])
        for mutate, error in (
            (lambda p: p.pop("abstention"), "ABSTENTION_REVIEW_REQUIRED"),
            (lambda p: p["abstention"].update(basis="BELOW_MA20"), "BASIS_INVALID"),
            (lambda p: p["abstention"].update(reference_code="700000"), "REFERENCE_OUTSIDE"),
            (lambda p: p["abstention"].update(rival_code=self.codes[1]), "RIVAL_INVALID"),
            (lambda p: p["abstention"].update(rival_code="700000"), "RIVAL_INVALID"),
            (lambda p: p.update(top1_code=self.codes[1]), "MUST_NOT_SELECT"),
            (lambda p: p.update(status="INCOMPLETE"), "UNEXPECTED_ABSTENTION"),
            (lambda p: p.update(strongest_counter=p["reason"]), "EDGE_AND_REASON_IDENTICAL"),
            (lambda p: p["completion_gate"].update(input_verified=False), "COMPLETION_GATE"),
            (lambda p: p["research_matrix"][self.codes[0]].pop("C"), "INCOMPLETE_RESEARCH_MATRIX"),
            (lambda p: p["research_matrix"][self.codes[0]]["E"].update(status="UNKNOWN"), "NOT_VERIFIED"),
            (lambda p: p["research_matrix"][self.codes[0]]["A"].update(sources=[" "]), "NOT_VERIFIED"),
            (lambda p: p["dynamic_comparison"][self.codes[-1]].pop("fund_flow"), "DYNAMIC_COMPARISON"),
            (lambda p: p["comparison_reasons"].pop(self.codes[1]), "OTHER_CANDIDATE_REASONS"),
            (lambda p: p.update(material_conflicts=["unresolved"]), "MATERIAL_CONFLICT"),
            (lambda p: p.pop("falsifier"), "FALSIFIER_MISSING"),
        ):
            pick = copy.deepcopy(original)
            mutate(pick)
            with self.subTest(error=error), self.assertRaisesRegex(ValueError, error):
                mod.validate_pick(pick, self.codes)

    def test_single_candidate_cannot_abstain_for_a_tie(self):
        self.abstain()
        code = self.codes[1]
        self.pick["candidate_codes"] = [code]
        for key in ("research_matrix", "dynamic_comparison", "comparison_reasons"):
            self.pick[key] = {code: self.pick[key][code]}
        self.pick["abstention"]["rival_code"] = None
        mod.validate_pick(self.pick, [code])
        self.pick["abstention"]["basis"] = "NO_CLEAR_EDGE"
        with self.assertRaisesRegex(ValueError, "SINGLE_CANDIDATE"):
            mod.validate_pick(self.pick, [code])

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
