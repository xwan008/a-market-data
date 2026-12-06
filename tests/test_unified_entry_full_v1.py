"""Full historical unified V1 frozen forecast verification; not a blind test."""
import json
from pathlib import Path
import unittest
from scripts import build_full_market_price_structure as technical
from scripts import trend_buy_unified_shadow as shadow

ROOT=Path(__file__).resolve().parents[1]
DIR=ROOT/"research/entry_direct_model_study_20261206"

class UnifiedFullV1Test(unittest.TestCase):
    def test_full_frozen_predictions(self):
        cases=json.loads((ROOT/"tests/fixtures/unified_top1_d_only.json").read_text())["cases"]
        packets=json.loads((DIR/"unified_v1_d_only_full_packets.json").read_text())["rows"]
        preds=json.loads((DIR/"unified_v1_predictions_frozen.json").read_text())["predictions"]
        self.assertEqual(len(cases),13)
        self.assertEqual(len(cases),len(preds))
        self.assertEqual(len(cases),len(packets))
        verified=[]
        # All verification is completed before opening outcome labels.
        for item,p,packet in zip(cases,preds,packets):
            c=item["company"]
            day,code=item["date"],item["code"]
            self.assertEqual((code,day),(p["code"],p["as_of_date"]))
            self.assertEqual((code,day),(packet["code"],packet["as_of_date"]))
            bars=[dict(zip(("date","open","high","low","close","volume"),b)) for b in item["bars"]]
            self.assertTrue(all(b["date"]<=day for b in bars))
            self.assertEqual(bars[-1]["date"],day)
            s=technical.base_metrics(code,c["company_name"],bars,{"price":c["asof_price"]},day,min_points=65)
            ctx=item["technical_context"]
            s=technical.classify(s,s["raw_return_20d"]-ctx["relative_strength_20d_vs_market_pct"]/100)
            s["attention_resistance"]=ctx["attention_resistance"]
            pre=shadow.preflight(c,s,day,item["review"])
            self.assertEqual(pre,packet["preflight"],(day,code))
            out=shadow.verify(c,s,day,item["review"],p,set(packet))
            self.assertTrue(out["not_buy_order"])
            verified.append((day,code,out))
            print("UNIFIED_V1_VERIFIED "+json.dumps({"date":day,"code":code,"result":out},ensure_ascii=False,sort_keys=True))
        scores=json.loads((DIR/"unified_v1_price_score.json").read_text())["rows"]
        summary={"n":len(verified),"verified":0,"touch":0,"day":0,"recovery":0,"closeBelow":0,"known_reward":0}
        for day,code,out in verified:
            if not out["eligible_shadow"]:
                self.assertIsNone(out["verified_zone"])
                continue
            summary["verified"]+=1
            summary["known_reward"]+=int(out["reward_R"] is not None)
            x=next(x for x in scores if x["date"]==day and x["code"]==code)
            lo,hi=out["verified_zone"]
            o,h,l,c=x["ohlc"]
            touch=lo<=o and hi>=l
            summary["touch"]+=int(touch)
            summary["day"]+=int(lo<=h and hi>=l)
            summary["recovery"]+=int(touch and c>=hi and c>o)
            summary["closeBelow"]+=int(touch and c<lo)
        print("UNIFIED_V1_FULL_SUMMARY "+json.dumps(summary,sort_keys=True))
        self.assertEqual(summary,{"n":13,"verified":2,"touch":2,"day":2,"recovery":1,"closeBelow":1,"known_reward":0})

if __name__=="__main__":
    unittest.main()
