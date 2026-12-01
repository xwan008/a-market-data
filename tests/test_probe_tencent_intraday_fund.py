import datetime as dt
from pathlib import Path
import sys
import unittest
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"scripts"))
import probe_tencent_intraday_fund as m

class ProbeTest(unittest.TestCase):
    def setUp(self):
        self.sym="sh601288"
        self.now=dt.datetime(2026,12,1,10,2,15,tzinfo=m.p.TZ)
        self.raw={"stockCode":self.sym,"minList":[self.point("2026120110%02d"%i,i*100) for i in range(3)]}
    def point(self,stamp,main):
        return {"time":stamp,"MainNetInflow":main,"SuperNetInflow":main,"BigNetInflow":0,"NormalNetInflow":-main,"SmallNetInflow":0,"Price":10}
    def test_no_future_or_wrong_date(self):
        self.raw["minList"][-1]["time"]="202612011005"
        with self.assertRaisesRegex(ValueError,"FUTURE"):m.parse_trend(self.sym,self.raw,self.now)
        self.raw["minList"][-1]["time"]="202611301002"
        with self.assertRaisesRegex(ValueError,"DATE_MISMATCH"):m.parse_trend(self.sym,self.raw,self.now)
    def test_adjacent_tail_excluded_and_gap_explicit(self):
        self.raw["minList"].append(self.point("202612011003",300))
        r=m.parse_trend(self.sym,self.raw,self.now)
        self.assertEqual(len(r["rows"]),3)
        self.assertEqual(r["excluded_future"],["202612011003"])
        self.assertTrue(r["missing_minutes"])
    def test_identity_and_order(self):
        with self.assertRaisesRegex(ValueError,"SECURITY_MISMATCH"):m.parse_trend("sz000001",self.raw,self.now)
        self.raw["minList"][1]["time"]=self.raw["minList"][0]["time"]
        with self.assertRaisesRegex(ValueError,"SEQUENCE_INVALID"):m.parse_trend(self.sym,self.raw,self.now)
    def test_minute_classification(self):
        self.raw["minList"][1]["BigNetInflow"]=100
        with self.assertRaisesRegex(ValueError,"MINUTE_CLASSIFICATION_CONFLICT"):m.parse_trend(self.sym,self.raw,self.now)
    def test_summary_classification(self):
        s={"stockCode":self.sym,"desc":"主力=超大单+大单，20万元或6万股","mainNetIn":5,"superFlow":2,"bigFlow":3,"mainIn":52,"mainOut":47,"normalFlow":-2,"smallFlow":-3,"retailIn":48,"retailOut":53}
        self.assertEqual(m.parse_summary(self.sym,s)["mainNetIn"],5)
        s["bigFlow"]=9
        with self.assertRaisesRegex(ValueError,"CLASSIFICATION_CONFLICT"):m.parse_summary(self.sym,s)
    def test_offset_diagnostic_does_not_mutate_or_cross_lunch(self):
        rows=[{"time":"1129","price":10,**{k:0 for k in m.MINUTE_FIELDS}},
              {"time":"1130","price":11,**{k:0 for k in m.MINUTE_FIELDS}},
              {"time":"1300","price":12,**{k:0 for k in m.MINUTE_FIELDS}}]
        minute={"points":[{"time":"1130","price":10,"cumulative_amount_raw":100},
                          {"time":"1300","price":12,"cumulative_amount_raw":200},
                          {"time":"1301","price":12,"cumulative_amount_raw":300}]}
        result=m.offset_diagnostic(rows,minute)
        self.assertEqual(result["1"]["price_pairs"],2)
        self.assertEqual(result["1"]["comparable_intervals"],0)
        self.assertEqual(rows[0]["time"],"1129")
    def test_close_diagnostic_rejects_intraday(self):
        t=m.parse_trend(self.sym,self.raw,self.now)
        r=m.close_diagnostic(self.sym,t,{}, {},{}, {},{},False,self.now)
        self.assertEqual(r["status"],"UNVERIFIED")
        self.assertEqual(r["reason"],"NOT_COMPLETED_SESSION")
    def test_lunch_diagnostic_never_promotes_intraday(self):
        t=m.parse_trend(self.sym,self.raw,self.now)
        r=m.lunch_diagnostic(t,{},self.now,{}, {},{},False)
        self.assertEqual(r["status"],"UNVERIFIED")
        self.assertEqual(r["reason"],"NOT_STABLE_LUNCH_WINDOW")
    def test_no_production_promotion(self):
        t=m.parse_trend(self.sym,self.raw,self.now)
        r=m.compare(self.sym,t,{},self.now,{}, {},{},False)
        self.assertEqual(r["status"],"UNVERIFIED")
        self.assertFalse(r["summary_provider_timestamp_verified"])

if __name__=="__main__":
    unittest.main()
