import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"scripts"))
import fund_first_tencent_quote_shadow as probe


class TencentQuoteTests(unittest.TestCase):
    dates=["2026-11-27","2026-11-30"]

    def response(self):
        return {"code":0,"data":{"sh600522":{"day":[
            [self.dates[0],"10","10","10.5","9.5","1000","",1,"100"],
            [self.dates[1],"10","11","11","10","1000","",1,"105"]]}}}

    def test_units_and_assignment(self):
        raw="kline_day="+json.dumps(self.response())+";"
        data=probe.parse_tencent(raw,"600522",self.dates)
        self.assertEqual(data[self.dates[0]]["amount"],1000000)
        self.assertEqual(data[self.dates[1]]["close"],11)

    def test_wider_window_only_requested_sessions_used(self):
        obj=self.response()
        rows=obj["data"]["sh600522"]["day"]
        rows.insert(0,["2026-11-26","10","10","10.5","9.5","1000","",1,"100"])
        rows.append(["2026-12-01","10","10","10.5","9.5","1000","",1,"100"])
        self.assertEqual(list(probe.parse_tencent(json.dumps(obj),"600522",self.dates)),self.dates)

    def test_duplicate_sessions_rejected(self):
        obj=self.response()
        obj["data"]["sh600522"]["day"].append(obj["data"]["sh600522"]["day"][-1])
        with self.assertRaisesRegex(ValueError,"DUPLICATE"):
            probe.parse_tencent(json.dumps(obj),"600522",self.dates)

    def test_adjusted_data_rejected(self):
        obj=self.response()
        obj["data"]["sh600522"]["qfqday"]=obj["data"]["sh600522"].pop("day")
        with self.assertRaisesRegex(ValueError,"UNADJUSTED"):
            probe.parse_tencent(json.dumps(obj),"600522",self.dates)

    def test_incomplete_dates_rejected(self):
        obj=self.response()
        obj["data"]["sh600522"]["day"].pop()
        with self.assertRaisesRegex(ValueError,"SESSION"):
            probe.parse_tencent(json.dumps(obj),"600522",self.dates)

    def test_wrong_units_rejected(self):
        obj=self.response()
        obj["data"]["sh600522"]["day"][0][8]="1"
        with self.assertRaisesRegex(ValueError,"AMOUNT_UNIT"):
            probe.parse_tencent(json.dumps(obj),"600522",self.dates)

    def test_crosscheck(self):
        data=probe.parse_tencent(json.dumps(self.response()),"600522",self.dates)
        self.assertEqual(probe.compare_rows(data,data)["status"],"VERIFIED")
        self.assertEqual(probe.compare_rows(data,{self.dates[0]:{"amount":1}})["status"],"MISMATCH")


if __name__=="__main__":
    unittest.main()
