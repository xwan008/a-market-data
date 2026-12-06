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

if __name__=="__main__": unittest.main()
