"""Entry-first canonical admission, frozen review and frozen company research separation.

Prior company reviews cannot be silently reused after the admission changes.
"""
from copy import deepcopy
import importlib.util
import json
from pathlib import Path
import sys
import tempfile
import unittest

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/"scripts"))
import prepare_trend_buy_candidates as intake
from freeze_trend_buy_fund_flow import same_frozen_admission
import build_trend_buy_manual_research as builder

class CanonicalAdmissionTests(unittest.TestCase):
    def require_current_paired_working_set(self):
        # Data pipeline may update quotes before the next confirmed sector
        # handoff. That is an expected closed gate, not a screening failure.
        handoff=json.loads((ROOT/"research/trend_handoff.json").read_text())
        idx=json.loads((ROOT/"data/low_risk/index.json").read_text())
        if handoff.get("trade_date")!=idx.get("trade_date"):
            self.skipTest("confirmed_sector_and_market_working_set_dates_not_paired")
        if not handoff.get("signals"):
            self.skipTest("no_current_confirmed_sw3_to_run_positive_admission_cases")
        return handoff["trade_date"]

    def test_financial_hard_filter_boundaries(self):
        base={"name":"普通公司","price":10,"ma20":10,"ma60":10,
              "pe_ttm":20,"net_profit_yoy":0}
        cases=[
            (-30,0,None),(-30.01,0,"REVENUE_SEVERE"),
            (0,-70,None),(0,-70.01,"CORE_PROFIT_SEVERE"),
            (-15,-40,None),(-16,-30,None),
            (-15.01,-30.01,"JOINT_DETERIORATION"),
            (0,None,None),(-31,None,"REVENUE_SEVERE"),(-20,None,None),
            (30,-100,"CORE_PROFIT_SEVERE"),(0,float("nan"),None),
            (0,False,None)]
        for revenue,core,expected in cases:
            with self.subTest(revenue=revenue,core=core):
                self.assertEqual(builder.hard_reason({**base,"revenue_yoy":revenue,
                    "deduct_net_profit_yoy":core}),expected)
        self.assertEqual(builder.hard_reason({**base,"revenue_yoy":-21,
            "net_profit_yoy":-51}),"REVENUE_AND_PROFIT_COLLAPSE")
        self.assertEqual(builder.hard_reason({**base,"name":"ST测试",
            "revenue_yoy":10}),"ST_OR_DELISTING")

    def test_verified_core_overlay_precedes_filter(self):
        base={"name":"普通公司","price":10,"ma20":10,"ma60":10,
              "pe_ttm":20,"net_profit_yoy":0,"revenue_yoy":0,
              "report_date":"2026-09-30"}
        record={"source_report":intake.F10_SOURCE,"report_date":"2026-09-30",
                "notice_date":"2026-10-30","update_date":"2026-10-30",
                "deduct_net_profit_yoy":-90}
        overlay,_=intake.validated_core_patch(base,record,"2026-11-30")
        self.assertEqual(builder.hard_reason({**base,**overlay}),"CORE_PROFIT_SEVERE")
        overlay,_=intake.validated_core_patch(base,
            {**record,"update_date":"2026-12-01"},"2026-11-30")
        self.assertIsNone(builder.hard_reason({**base,**overlay}))
        overlay,_=intake.validated_core_patch({**base,"deduct_net_profit_yoy":10},
            record,"2026-11-30")
        self.assertNotIn("deduct_net_profit_yoy",overlay)

    def test_empty_handoff_correctly_closes_stock_admission(self):
        handoff=json.loads((ROOT/"research/trend_handoff.json").read_text())
        idx=json.loads((ROOT/"data/low_risk/index.json").read_text())
        if handoff.get("signals"):
            self.skipTest("nonempty_handoff_covered_by_positive_admission_tests")
        reason=("ADMISSION_NO_UPSTREAM_CONFIRMED_SW3"
                if handoff.get("trade_date")==idx.get("trade_date")
                else "ADMISSION_ASOF_INPUT_MISMATCH")
        with self.assertRaisesRegex(ValueError,reason):
            intake.prepare_with_scan(ROOT)

    def test_python_admission_is_current_replayable_and_five_max(self):
        self.require_current_paired_working_set()
        a,_=intake.prepare_with_scan(ROOT)
        mapping=intake.validate_admission(ROOT,a)
        self.assertEqual(a["trade_date"],self.require_current_paired_working_set())
        self.assertGreaterEqual(len(mapping),1)
        self.assertEqual(a["selected_company_count"],sum(map(len,mapping.values())))
        self.assertEqual(a["selection_policy"],"ENTRY_FIRST_NO_QUOTAS")
        self.assertEqual(a["checks"]["financial_hard_filter_policy"],
                         builder.FINANCIAL_HARD_FILTER_POLICY)
        self.assertTrue(all(len(codes)<=5 for codes in mapping.values()))
        self.assertTrue(all(g["selection_policy"]=="ENTRY_FIRST_NO_QUOTAS"
                            for g in a["industries"]))
        self.assertTrue(all(g["entry_selected_count"]+g["watch_fallback_count"]
                            ==len(g["selected_codes"]) for g in a["industries"]))
        self.assertFalse(a["checks"]["model_invocations"])
        self.assertNotIn("ready_wait_unmodified",a["checks"])

    @staticmethod
    def synthetic_competitors(entry_flags, *, strong_first=True):
        entries=[]
        for i,qualified in enumerate(entry_flags):
            trend=100-i*8 if strong_first else 15+i*8
            entries.append({
                "code":f"{600100+i:06d}",
                "history":{
                    "returns_pct":{"10":trend*.4,"20":trend*.65,"60":trend},
                    "positive_days_10":max(1,10-i),
                },
                "fundamental_score":0.5,
                "entry_channel_eligible":qualified,
                "price_structure_score":0.8 if qualified else 0.0,
            })
        return entries

    def test_six_entry_qualified_compete_without_leadership_reservation(self):
        import trend_buy_prescreen_core as core
        # Strongest two historic leaders lack current entry evidence.
        entries=self.synthetic_competitors([False,False,True,True,True,True,True,True])
        selected,audit=core.rank_entry_first(entries)
        self.assertEqual(len(selected),5)
        self.assertEqual({x["code"] for x in selected},
                         {"600102","600103","600104","600105","600106"})
        self.assertTrue(all(x["selected_channel"]=="ENTRY_PRIORITY"
                            for x in selected))
        self.assertEqual(audit["entry_selected_count"],5)
        self.assertEqual(audit["watch_fallback_count"],0)
        self.assertEqual(audit["selection_policy"],"ENTRY_FIRST_NO_QUOTAS")

    def test_entry_shortage_adds_explicit_watch_fallback_not_fake_buy(self):
        import trend_buy_prescreen_core as core
        entries=self.synthetic_competitors([False,True,False,False,True,False])
        selected,audit=core.rank_entry_first(entries)
        self.assertEqual([x["code"] for x in selected[:2]],["600101","600104"])
        self.assertEqual([x["code"] for x in selected[2:]],
                         ["600100","600102","600103"])
        self.assertEqual([x["selected_channel"] for x in selected],
                         ["ENTRY_PRIORITY"]*2+["WATCH_FALLBACK"]*3)
        self.assertEqual(audit["entry_selected_count"]+audit["watch_fallback_count"],len(selected))

    def test_top5_uses_only_structure_and_financial_score(self):
        import trend_buy_prescreen_core as core
        entries=self.synthetic_competitors([True]*6)
        entries[0]["price_structure_score"]=0.9
        entries[0]["fundamental_score"]=0.7
        entries[5]["price_structure_score"]=0.1
        entries[5]["fundamental_score"]=0.1
        selected,_=core.rank_entry_first(deepcopy(entries))
        self.assertEqual(selected[0]["code"],"600100")
        self.assertNotIn("600105",[x["code"] for x in selected])
        self.assertAlmostEqual(selected[0]["entry_channel_score"],.57*.9+.43*.7)
        self.assertEqual(len(selected),5)
        for e in selected:
            self.assertAlmostEqual(e["entry_channel_score"],
                                   .57*e["price_structure_score"]+.43*e["fundamental_score"],places=6)
            self.assertEqual(set(e)-set(entries[0]),{"peer_percentiles","leader_channel_score",
                                                       "entry_channel_score","selected_channel"})

    def test_transition_quality_is_only_a_phase_score_override(self):
        day = "2026-12-02"
        base = {"data_status": "verified", "data_date": day,
                "history_points": 65, "low_risk_eligible": True,
                "current_price": 10.4, "ma20": 10.0, "ma60": 11.0,
                "prescreen_price_quality": 1.0,
                "higher_low": True, "phase_evidence": {"fresh_break": True}}
        for phase, q in (("TRANSITION", .42), ("REPAIRING", .80),
                         ("INITIATING", .92), ("REACCELERATING", 1.0),
                         ("PULLBACK", .72)):
            plain, why = builder.compact_opportunity({**base, "trend_phase": phase}, day)
            self.assertIsNone(why)
            self.assertAlmostEqual(plain["price_structure_score"], .65*q+.35)
            for kind in ("PRICE_BREAKOUT_ADVANCE", "REPAIR_ACCEPTANCE"):
                newer, why = builder.compact_opportunity({**base, "trend_phase": phase,
                    "prescreen_transition_quality": {"kind": kind, "data_date": day}}, day)
                self.assertIsNone(why)
                self.assertEqual(newer["trend_phase"], phase)
                self.assertEqual(set(newer),set(plain))
                self.assertAlmostEqual(newer["price_structure_score"],
                                       .65*(.76 if phase=="TRANSITION" else q)+.35)
                self.assertTrue(newer["reference_is_not_buy_signal"])
        for phase in ("COOLING", "FAILED"):
            self.assertIsNone(builder.compact_opportunity({**base, "trend_phase": phase,
                "prescreen_transition_quality": {"kind": "PRICE_BREAKOUT_ADVANCE",
                                                  "data_date": day}}, day)[0])
        stale, _ = builder.compact_opportunity({**base, "trend_phase": "TRANSITION",
            "prescreen_transition_quality": {"kind": "PRICE_BREAKOUT_ADVANCE",
                                             "data_date": "2026-12-01"}}, day)
        self.assertAlmostEqual(stale["price_structure_score"], .65*.42+.35)

    def test_prescreen_quality_does_not_enter_shared_technical_structure(self):
        from unittest.mock import Mock
        from price_inputs import SelectedStockStructures
        service = SelectedStockStructures.__new__(SelectedStockStructures)
        service.trade_date = "2026-12-02"
        service.market_ret20 = 0
        from datetime import date, timedelta
        end=date.fromisoformat(service.trade_date)
        rows=[{"date":(end-timedelta(days=i)).isoformat(), "high":11, "low":9, "close":10}
              for i in reversed(range(65))]
        rows.append({"date":"2026-12-03","high":100,"low":80,"close":90})
        service._rows_for = Mock(return_value=rows)
        service._base_metrics = Mock(return_value={
            "data_status":"verified","trend_phase":"TRANSITION","current_price":10})
        service._classify = Mock(side_effect=lambda base, _: dict(base))
        service._attention_resistance = Mock(return_value={"status":"UNVERIFIED"})
        evidence = {"kind":"PRICE_BREAKOUT_ADVANCE","data_date":service.trade_date}
        service._transition_quality_evidence = Mock(return_value=evidence)
        plain = service.get("600100",{})
        service._transition_quality_evidence.assert_not_called()
        enriched = service.get("600100",{},for_prescreen=True)
        service._transition_quality_evidence.assert_called_once()
        self.assertEqual(enriched["prescreen_transition_quality"],evidence)
        self.assertAlmostEqual(enriched["prescreen_price_quality"], (.2445+.5+.5)/3)
        self.assertEqual(builder.shared_structure(enriched),plain)
        self.assertNotIn("prescreen_price_quality",plain)

    def test_transition_quality_real_phase_and_price_boundaries(self):
        from datetime import date, timedelta
        from build_full_market_price_structure import (
            transition_quality_evidence, trend_phase_metrics, volume_metrics, sma)
        def bars(values, volumes=None):
            return [{"date": str(date(2026, 8, 1)+timedelta(days=i)),
                     "close": v, "high": v+.05, "low": v-.05, "open": v,
                     "volume": volumes[i] if volumes else 100}
                    for i,v in enumerate(values)]
        def phase(rows):
            closes = [r["close"] for r in rows]
            a,b,c = volume_metrics(rows)
            return trend_phase_metrics(rows,sma(closes,20),sma(closes,60),
                                       closes[-1],a,b,c)
        # Flat background; a raw price breakout without a volume confirmation.
        rows = bars([10.0]*64+[10.2])
        self.assertEqual(phase(rows)["trend_phase"],"TRANSITION")
        self.assertEqual(transition_quality_evidence(rows,"TRANSITION")["kind"],
                         "PRICE_BREAKOUT_ADVANCE")
        self.assertIsNone(transition_quality_evidence(rows,"REPAIRING"))
        self.assertIsNone(transition_quality_evidence(rows[:61],"TRANSITION"))
        # Exactly 1% improvement is insufficient even with a fresh break.
        rows = bars([10.0]*64+[10.1])
        self.assertIsNone(transition_quality_evidence(rows,"TRANSITION"))
        # Exactly the 0.2% breakout threshold does not count.
        rows = bars([10.0]*64+[10.2])
        rows[-2]["high"] = rows[-1]["close"]/1.002
        rows[-1]["close"] = rows[-2]["high"]*1.002
        self.assertIsNone(transition_quality_evidence(rows,"TRANSITION"))
        # Historical repairing: high long-term average; recent low closes;
        # repair day breaks the five-bar high with volume, then volume cools.
        rows = bars([12.0]*40+[9.5]*21+[9.6,9.7,10.4,10.3], [100]*63+[160,10])
        old = phase(rows[:-1])
        self.assertEqual(old["trend_phase"],"REPAIRING")
        self.assertTrue(old["phase_evidence"]["fresh_break"])
        self.assertEqual(phase(rows)["trend_phase"],"TRANSITION")
        evidence = transition_quality_evidence(rows,"TRANSITION")
        self.assertEqual(evidence["kind"],"REPAIR_ACCEPTANCE")
        self.assertEqual(evidence["repair_date"],rows[-2]["date"])
        self.assertAlmostEqual(evidence["breakout_anchor"],9.75)
        at_anchor = deepcopy(rows)
        at_anchor[-3]["high"] = 10.2
        at_anchor[-1].update(close=10.2, high=10.25, low=10.15)
        self.assertEqual(transition_quality_evidence(at_anchor,"TRANSITION")["kind"],"REPAIR_ACCEPTANCE")
        at_anchor[-1].update(close=10.19, high=10.24, low=10.14)
        self.assertIsNone(transition_quality_evidence(at_anchor,"TRANSITION"))
        # Two-bar lookback succeeds, three-bar lookback does not.
        two = rows + bars([10.3],[10])
        two[-1]["date"] = str(date.fromisoformat(rows[-1]["date"])+timedelta(days=1))
        self.assertEqual(transition_quality_evidence(two,"TRANSITION")["repair_date"],rows[-2]["date"])
        three = two + bars([10.3],[10])
        three[-1]["date"] = str(date.fromisoformat(two[-1]["date"])+timedelta(days=1))
        self.assertIsNone(transition_quality_evidence(three,"TRANSITION"))

    def test_frozen_admission_recovery_retains_exact_metadata(self):
        current={"trade_date":"2026-12-11","industries":[{"industry_code":"S340501",
            "selected_codes":["600519"]}],"source":{"source_hash":"bound"},
            "checks":{"financial_hard_filter_policy":builder.FINANCIAL_HARD_FILTER_POLICY,
                      "model_invocations":0}}
        prior={**deepcopy(current),"fund_flow":{"groups":[]}}
        original=deepcopy(prior)
        self.assertTrue(same_frozen_admission(current,prior))
        self.assertEqual(prior,original)
        self.assertTrue(same_frozen_admission(current,current))
        for key in ("trade_date","source","industries"):
            bad=deepcopy(prior)
            bad[key]=None
            self.assertFalse(same_frozen_admission(current,bad))
        for key,value in (("ready_wait_unmodified",True),("model_invocations",1),
                          ("model_invocations",False),
                          ("unexpected_check",True)):
            bad=deepcopy(prior)
            bad["checks"][key]=value
            self.assertFalse(same_frozen_admission(current,bad))
        self.assertNotIn("ready_wait_unmodified",current["checks"])

    def test_admission_mutation_fails_closed(self):
        self.require_current_paired_working_set()
        a,_=intake.prepare_with_scan(ROOT)
        tampered=deepcopy(a)
        tampered["checks"].pop("financial_hard_filter_policy")
        with self.assertRaisesRegex(ValueError,"ADMISSION"):
            intake.validate_admission(ROOT,tampered)
        tampered=deepcopy(a)
        tampered["selection_policy"]="LEADERS_3_ENTRY_2"
        with self.assertRaisesRegex(ValueError,"ADMISSION"):
            intake.validate_admission(ROOT,tampered)
        tampered=deepcopy(a)
        tampered["industries"][0]["reason"]="PYTHON_3_LEADERS_2_ENTRY_FINANCE_CORE_FIRST"
        with self.assertRaisesRegex(ValueError,"ADMISSION"):
            intake.validate_admission(ROOT,tampered)
        tampered=deepcopy(a)
        tampered["trade_date"]="2026-11-06"
        with self.assertRaisesRegex(ValueError,"ADMISSION"):
            intake.validate_admission(ROOT,tampered)
        tampered=deepcopy(a)
        tampered["industries"][0]["selected_codes"]+=["000001"]
        with self.assertRaisesRegex(ValueError,"ADMISSION"):
            intake.validate_admission(ROOT,tampered)
        tampered=deepcopy(a)
        tampered["source"]["finance_evidence_sha256"]="not_same_file"
        with self.assertRaisesRegex(ValueError,"ADMISSION"):
            intake.validate_admission(ROOT,tampered)

    def test_replay_scores_each_industry_once_and_checks_frozen_order(self):
        from unittest.mock import patch
        day=self.require_current_paired_working_set()
        objective=[]
        admission,_=intake.prepare_with_scan(ROOT,objective_groups=objective)
        groups=admission["industries"]
        self.assertEqual([[c["code"] for c in g["companies"]] for g in objective],
                         [g["selected_codes"] for g in groups])
        with tempfile.TemporaryDirectory() as folder:
            path=Path(folder)/"admission.json"
            reviews=Path(folder)/"reviews.json"
            path.write_text(json.dumps(admission))
            reviews.write_text(json.dumps({"as_of_date":day,"reviews":[]}))
            with patch.object(builder,"scores",wraps=builder.scores) as scores:
                result=builder.build(reviews,admission_path=path)
            self.assertEqual(scores.call_count,len(groups))
            self.assertTrue(all("research_quality_evidence" not in c for c in result["companies"]))
            codes=next((g["selected_codes"] for g in groups if len(g["selected_codes"])>1),None)
            if codes:
                codes.reverse()
                path.write_text(json.dumps(admission))
                with self.assertRaisesRegex(ValueError,"PRESCREEN_ADMISSION_REPLAY_NOT_IDENTICAL"):
                    builder.build(reviews,admission_path=path)

    def test_unrelated_review_cannot_complete_selected_companies(self):
        day=self.require_current_paired_working_set()
        a,_=intake.prepare_with_scan(ROOT)
        if not a["selected_company_count"]:
            self.skipTest("no_current_selected_company")
        with tempfile.TemporaryDirectory() as d:
            candidate=Path(d)/"trend_buy_research_admission.json"
            candidate.write_text(json.dumps(a,ensure_ascii=False))
            reviews=Path(d)/"reviews.json"
            reviews.write_text(json.dumps({"as_of_date":day,"reviews":[{"code":"999999"}]}))
            research=builder.build(reviews,admission_path=candidate)
            self.assertEqual(research["mode"],"RESEARCH_PENDING")
            self.assertEqual(research["screen_audit"]["source_review_pending_count"],a["selected_company_count"])
            self.assertFalse(research["publication_audit"]["fresh_company_research"])
            self.assertEqual(research["selected_company_count"],a["selected_company_count"])

    def test_formal_research_requires_frozen_admission(self):
        with self.assertRaisesRegex(ValueError,"ADMISSION_REQUIRED"):
            builder.build(ROOT/"research/trend_buy_company_reviews/latest.json")

if __name__=="__main__":
    unittest.main()
