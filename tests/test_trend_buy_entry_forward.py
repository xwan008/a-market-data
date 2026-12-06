import json
import tempfile
import unittest
from pathlib import Path
from scripts.trend_buy_entry_forward import atr14,evaluate,scenarios,write_once,exact_outcome,sha

class ForwardPriceTest(unittest.TestCase):
    def test_atr_uses_completed_14_tr(self):
        rows=[dict(date=f"2026-12-{i:02d}",open=10,high=11,low=9,close=10) for i in range(1,17)]
        self.assertEqual(atr14(rows,"2026-12-15",10),2)
        self.assertIsNone(atr14(rows,"2026-12-15",10.01))
    def test_price_proxies_are_independent(self):
        bar=dict(open=10,high=12,low=9,close=11)
        self.assertTrue(evaluate([9.5,10],"PULLBACK",bar,2)["recovery_proxy"])
        self.assertFalse(evaluate([10.5,11],"PULLBACK",bar,2)["touch"])
        self.assertTrue(evaluate([10.5,11],"BREAKOUT",bar,2)["touch"])
        self.assertTrue(evaluate([10,10],"PULLBACK",bar,2,9.5)["stop_touched"])
        self.assertIsNone(evaluate([10,10],"PULLBACK",bar,2)["iou"])
        self.assertIsNone(evaluate(None,"PULLBACK",bar,2))
    def test_wait_no_order_or_invented_band(self):
        item={"status":"WAIT","watch_reference":{"research_scenarios":[
            {"verification":"VERIFIED","not_buy_order":True,"mode":"PULLBACK","anchor_price":9},
            {"verification":"NO_SETUP","not_buy_order":True,"mode":"NO_SETUP"}]}}
        s=scenarios(item)
        self.assertEqual(len(s),1)
        self.assertEqual(s[0]["zone"],[9,9])
        self.assertIsNone(s[0]["stop"])
    def test_freeze_immutable(self):
        with tempfile.TemporaryDirectory() as t:
            p=Path(t)/"frozen"/"x.json"
            write_once(p,{"value":1})
            with self.assertRaises(FileExistsError): write_once(p,{"value":2})
            self.assertEqual(json.loads(p.read_bytes()),{"value":1})
    def test_next_day_quote_and_basis(self):
        d="2026-12-08";code="002409"
        q={"primary_source":"sina","confidence":"high","source_dates":{"sina":d},
           "open":10,"high":11,"low":9,"price":10.5,"prev_close":10,"volume":100}
        latest={"trade_date":d,"stocks":{code:q}}
        self.assertIsNone(exact_outcome("a"*40,d,{"code":code,"close":10},latest,"b"*40,None)[2])
        self.assertEqual(exact_outcome("a"*40,d,{"code":code,"close":10.1},latest,"b"*40,None)[2],"D_PRICE_BASIS_MISMATCH")
        q["source_dates"]["sina"]="2026-12-07"
        self.assertEqual(exact_outcome("a"*40,d,{"code":code,"close":10},latest,"b"*40,None)[2],"D1_QUOTE_UNVERIFIED_OR_NO_VOLUME")


    def test_freeze_and_score_integration(self):
        from datetime import date, datetime, timedelta
        from copy import deepcopy
        from unittest.mock import patch
        from scripts.trend_buy_entry_forward import freeze,score,summary,TZ,FORMAL,HANDOFF
        # Synthetic prospective date and price inputs; not a new historical sample.
        day="2026-12-07"; nxt="2026-12-08"; code="002409"
        archive=Path(__file__).resolve().parents[1]/"dashboard/tests/fixtures/buy-handoff-20261202.raw.json"
        h=json.loads(archive.read_bytes())
        h["trade_date"]=day
        h["source_run_id"]="synthetic-test-run"
        h["source_formal_blob_sha"]="f"*40
        h["items"]=[deepcopy(next(x for x in h["items"] if x["code"]==code))]
        h["items"][0]["trade_date"]=day
        h["items"][0]["rank"]=1
        close=h["items"][0]["current_price"]
        formal={"trade_date":day,"status":"COMPLETE","production_eligible":True,
                "selection_policy":"MODEL_TOP1_V1_6_R1","run_id":h["source_run_id"],
                "fresh_mainline_provenance":{"company_research_admission_sha":"a"*40},
                "top1_decisions":[{"top1_code":code,"risk_status":"WAIT","industry_code":"TEST","selection_status":"COMPLETE"},
                                  {"top1_code":None,"industry_code":"TEST2","selection_status":"NO_SELECTION"}]}
        sessions=[date.fromisoformat(day)-timedelta(days=i) for i in range(30)]
        bars=[dict(date=x.isoformat(),open=close,high=close+1,low=close-1,close=close)
              for x in sorted(sessions) if x.weekday()<5][-15:]
        # A future bar must not be included in D-night ATR.
        bars.append(dict(date=nxt,open=close,high=close+100,low=1,close=close))
        q={"primary_source":"sina","confidence":"high","source_dates":{"sina":nxt},
           "open":close,"high":close+3,"low":close-1,"price":close+1,"prev_close":close,"volume":100}
        inputs={FORMAL:(formal,"f"*40),HANDOFF:(h,"b"*40),
                "research/trend_buy_candidates/latest.json":({"trade_date":day},"a"*40),
                "data/history_shards/0024.json":({"stocks":{code:{"history_basis":"synthetic","history":bars}}},"c"*40),
                "data/latest.json":({"trade_date":day,"market_status":"closed","stocks":{}},"d"*40)}
        def read(commit,path): return deepcopy(inputs[path])
        with tempfile.TemporaryDirectory() as t, patch("scripts.trend_buy_entry_forward.read_git_blob_sha",return_value="e"*40):
            root=Path(t)
            at=datetime.fromisoformat(day+"T19:00:00+08:00")
            cal=lambda _:date.fromisoformat(nxt)
            freeze("1"*40,root,at,cal,read)
            frozen=next((root/"frozen").glob("*.json"))
            original=frozen.read_bytes()
            p=json.loads(original)
            self.assertEqual(p["rows"][0]["atr14"],2)
            self.assertEqual(p["rows"][0]["fixed75"],[close-1.5,close])
            self.assertEqual(len(p["rows"]),2)
            freeze("1"*40,root,at+timedelta(minutes=1),cal,read)
            self.assertEqual(frozen.read_bytes(),original)
            with self.assertRaisesRegex(ValueError,"OUTSIDE_PROSPECTIVE"):
                freeze("1"*40,root,datetime.fromisoformat(nxt+"T09:30:00+08:00"),cal,read)
            score("2"*40,root,read)
            self.assertFalse(list((root/"scored").glob("*.json")))
            inputs["data/latest.json"]=({"trade_date":nxt,"market_status":"closed","stocks":{code:q}},"d"*40)
            score("2"*40,root,read)
            result=next((root/"scored").glob("*.json"))
            s=json.loads(result.read_bytes())
            self.assertEqual(s["freeze_blob_sha"],sha(original))
            self.assertEqual(s["rows"][0]["status"],"SCORED_DAILY_PROXY")
            self.assertTrue(s["rows"][0]["fixed75"]["touch"])
            self.assertEqual(s["rows"][1]["status"],"NO_SELECTION_OR_INCOMPLETE")
            saved=result.read_bytes()
            score("3"*40,root,read)
            self.assertEqual(result.read_bytes(),saved)
            self.assertEqual(frozen.read_bytes(),original)
            report=summary(root)
            self.assertEqual(report["matured_priced_top1"],1)
            self.assertEqual(report["daily_metrics"]["groups"]["fixed75"]["n"],1)
            self.assertFalse(report["checkpoint_eligible"])

if __name__=="__main__": unittest.main()
