"""Deterministic regression for the Tencent live fund candidate adapter."""
import datetime as dt
import pathlib
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0,str(pathlib.Path(__file__).resolve().parents[1]/"scripts"))
import intraday_tencent_fund as m
import intraday_focus_collector as collector
import intraday_market_sources as p


def stamp(hm,seconds=0):
    return dt.datetime(2026,12,1,int(hm[:2]),int(hm[2:]),seconds,tzinfo=p.TZ)

def net(main):
    return {"main_net":main,"super_net":main,"large_net":0,"mid_net":-main,"small_net":0}

def fixture():
    start=stamp("1301")
    points=[]; minute=[]
    for i in range(31):
        t=start+dt.timedelta(minutes=i)
        points.append({"time":t.isoformat(),"provider_time":(t-dt.timedelta(minutes=1)).strftime("%H%M"),
                       "price":10,**net(10000+100*i)})
        minute.append({"time":t.strftime("%H%M"),"price":10,"cumulative_amount_raw":100000+1000*i})
    rx=stamp("1331",18)
    flow={"source":"tencent","quality":"LIVE","received_at":rx.isoformat(),
          "last_minute_at":points[-1]["time"],"missing_minutes":[],"points":points,
          "summary_anchor":{"source":"tencent","provider_timestamp_verified":False,
              "received_at":stamp("1331",17).isoformat(),"amount_cny":130300,**net(13080)}}
    mn={"quality":"LIVE","missing_minutes":[],"points":minute}
    q={"quality":"LIVE","quote_at":rx.isoformat(),"amount_raw":13.03}
    return mn,flow,q

class TencentEvidenceTests(unittest.TestCase):
    def test_bounded_anchor_candidate_and_tail_exclusion(self):
        mn,flow,q=fixture()
        out=m.evidence(mn,flow,True,q)
        self.assertEqual(out["status"],"TENCENT_TURNOVER_BOUNDED_CANDIDATE")
        self.assertTrue(out["anchor_matches"])
        self.assertFalse(out["provider_timestamp_verified"])
        self.assertEqual(out["asof"],stamp("1330").isoformat())
        self.assertEqual(set(out["windows"]),{"5","15"})
        self.assertEqual(out["windows"]["5"]["net_cny_candidate"]["main_net"],500)

    def test_opening_slot_with_six_intervals_uses_only_available_windows(self):
        mn,flow,q=fixture()
        for i,row in enumerate(flow["points"][:7]):
            t=stamp("0931")+dt.timedelta(minutes=i)
            row["time"]=t.isoformat()
            row["provider_time"]=(t-dt.timedelta(minutes=1)).strftime("%H%M")
            mn["points"][i]["time"]=t.strftime("%H%M")
        flow["points"]=flow["points"][:7]
        mn["points"]=mn["points"][:7]
        flow["last_minute_at"]=stamp("0937").isoformat()
        flow["received_at"]=stamp("0937",18).isoformat()
        flow["summary_anchor"].update(net(10680),amount_cny=106300,received_at=stamp("0937",17).isoformat())
        q.update(quote_at=stamp("0937",18).isoformat(),amount_raw=10.63)
        out=m.evidence(mn,flow,True,q)
        self.assertEqual(out["comparable_intervals"],6)
        self.assertEqual(out["status"],"TENCENT_TURNOVER_BOUNDED_CANDIDATE")
        self.assertEqual(set(out["windows"]),{"5"})
        flow["summary_anchor"].update(net(12000))
        self.assertEqual(m.evidence(mn,flow,True,q)["status"],"UNVERIFIED")

    def test_excess_anchor_difference_rejected(self):
        mn,flow,q=fixture()
        flow["summary_anchor"].update(net(13400))
        self.assertEqual(m.evidence(mn,flow,True,q)["status"],"UNVERIFIED")

    def test_stale_anchor_rejected(self):
        mn,flow,q=fixture()
        flow["summary_anchor"]["received_at"]=stamp("1330").isoformat()
        self.assertEqual(m.evidence(mn,flow,True,q)["status"],"UNVERIFIED")

    def test_turnover_quote_mismatch_rejected(self):
        mn,flow,q=fixture()
        q["amount_raw"]=15
        self.assertEqual(m.evidence(mn,flow,True,q)["status"],"UNVERIFIED")

    def test_single_bad_interval_isolated(self):
        mn,flow,q=fixture()
        # One persistent net level jump: exactly one excessive interval.
        for row in flow["points"][26:]:
            row.update(net(row["main_net"]+2000))
        flow["summary_anchor"].update(net(15080))
        out=m.evidence(mn,flow,True,q)
        self.assertEqual(out["status"],"TENCENT_TURNOVER_BOUNDED_CANDIDATE")
        self.assertEqual(out["excluded_intervals"],[["1326","1327"]])
        self.assertEqual(out["windows"],{})

    def test_old_bad_interval_does_not_poison_recent_windows(self):
        mn,flow,q=fixture()
        for row in flow["points"][5:]:
            row.update(net(row["main_net"]+2000))
        flow["summary_anchor"].update(net(15080))
        out=m.evidence(mn,flow,True,q)
        self.assertEqual(out["status"],"TENCENT_TURNOVER_BOUNDED_CANDIDATE")
        self.assertEqual(out["excluded_intervals"],[["1305","1306"]])
        self.assertEqual(set(out["windows"]),{"5","15"})

    def test_mismatched_latest_endpoint_rejected(self):
        mn,flow,q=fixture()
        mn["points"].pop()
        self.assertEqual(m.evidence(mn,flow,True,q)["status"],"UNVERIFIED")

    def test_missing_minutes_rejected(self):
        mn,flow,q=fixture()
        flow["missing_minutes"]=["1310"]
        self.assertEqual(m.evidence(mn,flow,True,q)["status"],"UNVERIFIED")

    def test_normalization_lunch_duplicate_and_unfinished_tail(self):
        rows=[{"time":t,"price":10,**net(v)} for t,v in
              [("1129",100),("1130",100),("1300",200),("1301",300)]]
        tr={"received_at":stamp("1301",18).isoformat(),"asof":stamp("1301").isoformat(),
            "rows":rows,"excluded_future":[]}
        out=m.normalize_start_labeled(tr)
        self.assertEqual([x["time"] for x in out["rows"]],["1130","1301"])
        self.assertEqual([x["provider_time"] for x in out["rows"]],["1129","1300"])
        self.assertEqual(out["duplicate_boundary_provider_labels"],["1130"])
        self.assertEqual(out["excluded_unfinished_provider_labels"],["1301"])

    def test_nonduplicate_lunch_boundary_rejected(self):
        tr={"received_at":stamp("1301",18).isoformat(),"asof":stamp("1130").isoformat(),
            "rows":[{"time":"1129","price":10,**net(100)},{"time":"1130","price":10,**net(200)}]}
        with self.assertRaisesRegex(ValueError,"START_LABEL_BOUNDARY_UNVERIFIED"):
            m.normalize_start_labeled(tr)

    def test_primary_success_does_not_request_fallback(self):
        mn,flow,q=fixture()
        calls=lambda sym:{"fund_flow":lambda:flow,"minute":lambda:mn,
                         "sina_quote":lambda:q,"tencent_quote":lambda:q}
        with patch.object(collector,"component_calls",calls),patch.object(collector,"metrics",return_value={"volume_units_crosschecked":True}),patch.object(collector,"locked_flow") as east:
            out=collector.collect(["sz000001"])["sz000001"]
        east.assert_not_called()
        self.assertEqual(out["components"]["sina_quote"]["status"],"skipped")
        self.assertEqual(collector.data(out["components"],"fund_flow")["source"],"tencent")
        self.assertEqual(out["fund_flow_evidence"]["status"],"TENCENT_TURNOVER_BOUNDED_CANDIDATE")

    def test_rejected_primary_uses_independent_fallback(self):
        mn,flow,q=fixture()
        flow["summary_anchor"].update(net(13400))
        calls=lambda sym:{"fund_flow":lambda:flow,"minute":lambda:mn,
                         "sina_quote":lambda:q,"tencent_quote":lambda:q}
        backup={"source":"eastmoney","points":[{"time":"backup_only"}]}
        with patch.object(collector,"component_calls",calls),patch.object(collector,"metrics",return_value={"volume_units_crosschecked":True}),patch.object(collector,"locked_flow",return_value=backup) as east:
            out=collector.collect(["sz000001"])["sz000001"]
        east.assert_called_once_with("sz000001")
        self.assertEqual(collector.data(out["components"],"fund_flow"),backup)
        self.assertNotIn("fund_flow_evidence",out)

    def test_failed_both_remains_isolated(self):
        def fail(): raise ValueError("TENCENT_UNAVAILABLE")
        calls=lambda sym:{"fund_flow":fail}
        with patch.object(collector,"component_calls",calls),patch.object(collector,"metrics",return_value={"volume_units_crosschecked":False}),patch.object(collector,"locked_flow",side_effect=ValueError("EAST_UNAVAILABLE")):
            out=collector.collect(["sz000001"])["sz000001"]
        self.assertEqual(out["components"]["fund_flow"]["status"],"failed")
        self.assertEqual(out["fund_provider_selection"]["primary_status"],"rejected")

    def test_tencent_does_not_trigger_east_anchor(self):
        with patch.object(collector,"live_flow_anchors") as east:
            out=collector.resolve_flow_anchors({"sz000001":{"components":{"fund_flow":{"status":"ok","data":{"source":"tencent"}}}}})
        east.assert_not_called()
        self.assertEqual(out,{})

if __name__=="__main__":
    unittest.main()
