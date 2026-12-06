"""Replay actual historical D-only TOP1 inputs; never reads outcome labels."""
import json
from pathlib import Path
import unittest
from scripts import build_full_market_price_structure as technical
from scripts import trend_buy_engine as engine
from scripts import trend_buy_unified_shadow as shadow

FIXTURE=Path(__file__).resolve().parent/"fixtures/unified_top1_d_only.json"

class UnifiedHistoricalTest(unittest.TestCase):
    def test_actual_top1_d_only(self):
        cases=json.loads(FIXTURE.read_text(encoding="utf-8"))["cases"]
        summary={"cases":0,"original_ready":0,"preflight_eligible":0,
                 "frozen_range_eligible":0,"verified_ma60_blocks":0,
                 "other_wait":0}
        self.assertEqual(len(cases),13)
        for item in cases:
            day,code=item["date"],item["code"]
            c=item["company"]
            ctx=item["technical_context"]
            bars=[dict(zip(("date","open","high","low","close","volume"),b)) for b in item["bars"]]
            self.assertEqual(len(bars),65)
            self.assertEqual(bars[-1]["date"],day)
            self.assertTrue(all(b["date"]<=day for b in bars))
            s=technical.base_metrics(code,c["company_name"],bars,{"price":c["asof_price"]},day,min_points=65)
            for key in ("ma20","ma60"):
                self.assertAlmostEqual(s[key],ctx[key],delta=.011,msg=(day,code,key))
            market_return=s["raw_return_20d"]-ctx["relative_strength_20d_vs_market_pct"]/100
            s=technical.classify(s,market_return)
            # Archived long-range pivot is point-in-time evidence; 65-bar fixture
            # cannot independently rebuild its original 180-bar history.
            s["attention_resistance"]=ctx["attention_resistance"]
            for key in ("breakout_level","first_effective_resistance"):
                a,b=ctx.get(key),s.get(key)
                if key=="first_effective_resistance":
                    a=a.get("price") if a else None
                    b=b.get("price") if b else None
                self.assertTrue((a is None and b is None) or
                    (engine.pos(a) and engine.pos(b) and abs(a-b)<.011),(day,code,key,a,b))
            old=engine.evaluate_candidate(c,s,day)
            self.assertEqual(old["status"],item["original_status"],(day,code,old["decision_reason"]))
            if old["status"]=="READY":
                for k in ("entry_zone","invalidation_price"):
                    self.assertEqual(old[k],item["original_plan"][k],(day,code,k))
                summary["original_ready"]+=1
            elif s["current_price"]<s["ma60"]:
                summary["verified_ma60_blocks"]+=1
            else:
                summary["other_wait"]+=1
            pre=shadow.preflight(c,s,day,item["review"])
            self.assertIsNone(pre["verified_zone"])
            summary["preflight_eligible"]+=int(pre["eligible_shadow"])
            raw=item["frozen_raw"]
            proposal={"code":code,"as_of_date":day,"range":raw,
                      "price_basis":"completed_daily_bar","evidence_refs":["historical_frozen_prediction"],
                      "rationale":"冻结历史预测，仅回放","uncertainty":"非独立前瞻验证","missing":[]}
            out=shadow.verify(c,s,day,item["review"],proposal,{"historical_frozen_prediction"})
            summary["frozen_range_eligible"]+=int(out["eligible_shadow"])
            self.assertTrue(out["not_buy_order"])
            self.assertEqual(engine.evaluate_candidate(c,s,day),old)
            summary["cases"]+=1
            print("UNIFIED_HISTORICAL_CASE "+json.dumps({"date":day,"code":code,
                  "original":old["status"],"review_source":item["review_source"],
                  "preflight":pre,"frozen_shadow":out},ensure_ascii=False,sort_keys=True))
        print("UNIFIED_HISTORICAL_SUMMARY "+json.dumps(summary,sort_keys=True))
        self.assertEqual(summary,{"cases":13,"original_ready":2,"preflight_eligible":2,
                                 "frozen_range_eligible":0,"verified_ma60_blocks":9,"other_wait":2})

if __name__=="__main__":
    unittest.main()
