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
    def test_label_diagnostic_covers_start_labeled_morning_but_not_missing_point(self):
        now=dt.datetime(2026,12,1,11,40,tzinfo=m.p.TZ)
        raw={"stockCode":self.sym,"minList":[self.point("20261201"+("%02d%02d"%divmod(i,60)),i) for i in range(570,690)]}
        summary={v:0 for v in m.SUMMARY_FIELDS.values()}
        summary.update(mainIn=0,mainOut=0,retailIn=0,retailOut=0)
        trend=m.parse_trend(self.sym,raw,now)
        r=m.label_convention_diagnostic(trend,summary,{}, {},{},False,now)
        self.assertTrue(r["hypotheses"]["start_labeled"]["all_completed_covered"])
        self.assertFalse(r["hypotheses"]["end_labeled"]["all_completed_covered"])
        self.assertEqual(r["raw_last"],"1129")
        self.assertFalse(r["production_eligible"])
        self.assertEqual(trend["rows"][-1]["time"],"1129")
        del raw["minList"][42]
        r=m.label_convention_diagnostic(m.parse_trend(self.sym,raw,now),summary,{}, {},{},False,now)
        self.assertFalse(r["hypotheses"]["start_labeled"]["all_completed_covered"])

    def test_label_diagnostic_never_shifts_session_end_or_future(self):
        now=dt.datetime(2026,12,1,11,30,20,tzinfo=m.p.TZ)
        raw={"stockCode":self.sym,"minList":[self.point("202612011129",1),self.point("202612011130",2)]}
        summary={v:0 for v in m.SUMMARY_FIELDS.values()}
        r=m.label_convention_diagnostic(m.parse_trend(self.sym,raw,now),summary,{}, {},{},False,now)
        self.assertEqual(r["hypotheses"]["start_labeled"]["unmapped_raw"],["1130"])
        self.assertEqual(r["hypotheses"]["start_labeled"]["last"],"1130")
        self.assertFalse(r["hypotheses"]["start_labeled"]["all_completed_covered"])

    def test_normalization_preserves_raw_and_does_not_bridge_lunch(self):
        now=dt.datetime(2026,12,1,13,2,30,tzinfo=m.p.TZ)
        labels=list(range(570,690))+[780,781,782]
        raw={"stockCode":self.sym,"minList":[self.point("20261201"+("%02d%02d"%divmod(i,60)),i) for i in labels]}
        original=m.parse_trend(self.sym,raw,now)
        normalized=m.normalize_start_labeled(original)
        self.assertEqual(normalized["rows"][0]["provider_time"],"0930")
        self.assertEqual(normalized["rows"][0]["time"],"0931")
        self.assertEqual(normalized["rows"][119]["time"],"1130")
        self.assertEqual(normalized["rows"][120]["time"],"1301")
        self.assertEqual(normalized["rows"][-1]["time"],"1302")
        self.assertEqual(normalized["excluded_unfinished_provider_labels"],["1302"])
        self.assertEqual(normalized["missing_minutes"],[])
        self.assertEqual(original["rows"][-1]["time"],"1302")
        self.assertFalse(normalized["production_eligible"])

    def test_normalization_missing_point_remains_missing(self):
        now=dt.datetime(2026,12,1,11,50,tzinfo=m.p.TZ)
        labels=[i for i in range(570,690) if i!=600]
        raw={"stockCode":self.sym,"minList":[self.point("20261201"+("%02d%02d"%divmod(i,60)),i) for i in labels]}
        self.assertEqual(m.normalize_start_labeled(m.parse_trend(self.sym,raw,now))["missing_minutes"],["1001"])

    def test_normalization_close_boundary_and_unverified_special_end(self):
        now=dt.datetime(2026,12,1,15,10,tzinfo=m.p.TZ)
        labels=list(range(570,690))+list(range(780,900))
        raw={"stockCode":self.sym,"minList":[self.point("20261201"+("%02d%02d"%divmod(i,60)),i) for i in labels]}
        n=m.normalize_start_labeled(m.parse_trend(self.sym,raw,now))
        self.assertEqual(len(n["rows"]),240)
        self.assertEqual(n["rows"][-1]["time"],"1500")
        self.assertEqual(n["missing_minutes"],[])
        self.assertEqual(n["quality"],"CLOSE_TEST")
        raw["minList"].append(self.point("202612011500",900))
        with self.assertRaisesRegex(ValueError,"START_LABEL_BOUNDARY_UNVERIFIED"):
            m.normalize_start_labeled(m.parse_trend(self.sym,raw,now))

    def test_normalization_lunch_reconciliation_fixture(self):
        now=dt.datetime(2026,12,1,11,50,tzinfo=m.p.TZ)
        raw={"stockCode":self.sym,"minList":[self.point("20261201"+("%02d%02d"%divmod(i,60)),100) for i in range(570,690)]}
        n=m.normalize_start_labeled(m.parse_trend(self.sym,raw,now))
        summary={"mainNetIn":100,"superFlow":100,"bigFlow":0,"normalFlow":-100,"smallFlow":0,
                 "mainIn":600,"mainOut":500,"retailIn":400,"retailOut":500}
        q={"price":10,"amount_raw":1000,"quality":"LUNCH_LAST_QUOTE"}
        self.assertEqual(m.lunch_diagnostic(n,summary,now,q,q,q,True)["status"],"LUNCH_RECONCILED_DIAGNOSTIC")
        summary["mainNetIn"]=1010
        self.assertEqual(m.lunch_diagnostic(n,summary,now,q,q,q,True)["status"],"UNVERIFIED")

    def test_boundary_repeat_and_revision_distinguished(self):
        now=dt.datetime(2026,12,1,13,10,10,tzinfo=m.p.TZ)
        raw={"stockCode":self.sym,"minList":[self.point("202612011129",100),self.point("202612011130",100),self.point("202612011300",200)]}
        result=m.session_boundary_diagnostic(m.parse_trend(self.sym,raw,now),{})
        self.assertEqual(result["lunch_boundary"]["status"],"EXACT_REPEAT")
        self.assertEqual(result["sessions"]["AM"]["count"],2)
        self.assertFalse(result["production_eligible"])
        raw["minList"][1]=self.point("202612011130",150)
        result=m.session_boundary_diagnostic(m.parse_trend(self.sym,raw,now),{})
        self.assertEqual(result["lunch_boundary"]["status"],"DISTINCT_VALUES")
        self.assertEqual(result["lunch_boundary"]["five_class_delta_cny"]["main_net"],50)

    def test_boundary_duplicate_removed_only_if_all_fields_equal(self):
        now=dt.datetime(2026,12,1,13,2,30,tzinfo=m.p.TZ)
        labels=list(range(570,690))+[690,780,781,782]
        raw={"stockCode":self.sym,"minList":[self.point("20261201"+("%02d%02d"%divmod(i,60)),689 if i==690 else i) for i in labels]}
        trend=m.parse_trend(self.sym,raw,now)
        n=m.normalize_start_labeled(trend)
        self.assertEqual(n["duplicate_boundary_provider_labels"],["1130"])
        self.assertEqual(n["missing_minutes"],[])
        self.assertEqual(len(n["rows"]),122)
        self.assertEqual(n["rows"][119]["time"],"1130")
        self.assertEqual(n["rows"][119]["provider_time"],"1129")
        self.assertEqual(n["rows"][120]["time"],"1301")
        self.assertEqual(trend["rows"][120]["time"],"1130")
        raw["minList"][120]["Price"]=10.01
        with self.assertRaisesRegex(ValueError,"START_LABEL_BOUNDARY_UNVERIFIED"):
            m.normalize_start_labeled(m.parse_trend(self.sym,raw,now))

    def test_close_duplicate_candidate_preserves_exactly_240_minutes(self):
        now=dt.datetime(2026,12,1,15,10,tzinfo=m.p.TZ)
        labels=list(range(570,690))+[690]+list(range(780,900))+[900]
        raw={"stockCode":self.sym,"minList":[self.point("20261201"+("%02d%02d"%divmod(i,60)),i-1 if i in (690,900) else i) for i in labels]}
        n=m.normalize_start_labeled(m.parse_trend(self.sym,raw,now))
        self.assertEqual(n["duplicate_boundary_provider_labels"],["1130","1500"])
        self.assertEqual(len(n["rows"]),240)
        self.assertEqual(n["rows"][-1]["provider_time"],"1459")
        self.assertEqual(n["rows"][-1]["time"],"1500")
        self.assertEqual(n["missing_minutes"],[])
        self.assertFalse(n["production_eligible"])

    def test_no_production_promotion(self):
        t=m.parse_trend(self.sym,self.raw,self.now)
        r=m.compare(self.sym,t,{},self.now,{}, {},{},False)
        self.assertEqual(r["status"],"UNVERIFIED")
        self.assertFalse(r["summary_provider_timestamp_verified"])

if __name__=="__main__":
    unittest.main()
