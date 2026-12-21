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

def opening():
    times=[stamp("0930")+dt.timedelta(minutes=i) for i in range(9)]
    minute={"trade_date":"2026-12-01","quality":"LIVE","missing_minutes":[],"points":[
        {"time":t.strftime("%H%M"),"cumulative_amount_raw":100+1000*i} for i,t in enumerate(times)]}
    flow={"source":"tencent","quality":"LIVE","received_at":stamp("0938",14).isoformat(),
          "last_minute_at":times[-1].isoformat(),"missing_minutes":[],
          "points":[{"time":t.isoformat(),**net(100*i)} for i,t in enumerate(times[1:],1)],
          "summary_anchor":{"source":"tencent","provider_timestamp_verified":False,
              "received_at":stamp("0938",15).isoformat(),"amount_cny":8200,**net(850)}}
    q={"quality":"LIVE","quote_at":stamp("0938",13).isoformat(),"amount_raw":.82}
    return minute,flow,q

class OpeningEvidenceTests(unittest.TestCase):
    def test_tencent_only_supplements_planned_opening_and_excludes_tail(self):
        mn,flow,q=opening()
        for slot in (None,stamp("0938"),stamp("1037"),stamp("1317"),stamp("1427")):
            rejected=m.evidence(mn,flow,True,q,slot=slot)
            self.assertEqual(rejected["status"],"UNVERIFIED")
            self.assertNotIn("research_5m_candidate",rejected)
        ev=m.evidence(mn,flow,True,q,slot=stamp("0937"))
        self.assertEqual(ev["status"],"CUMULATIVE_ONLY_CANDIDATE")
        self.assertEqual(ev["main_net_cny_candidate"],700)
        self.assertEqual(ev["asof"],stamp("0937").isoformat())
        self.assertFalse(ev["provider_timestamp_verified"])
        self.assertEqual(ev["windows"],{})
        self.assertFalse(collector.usable_fund_context({"fund_flow_evidence":ev}))

    def test_opening_research_window_ignores_provisional_revision(self):
        mn,flow,q=opening()
        for tail in (800,910):
            flow["points"][-1].update(net(tail))
            ev=m.evidence(mn,flow,True,q,slot=stamp("0937"))
            self.assertEqual(ev["research_5m_candidate"],{
                "start":stamp("0932").isoformat(),"end":stamp("0937").isoformat(),
                "net_cny_candidate":net(500),"turnover_cny":5000,"main_net_pct_candidate":10})
            self.assertEqual(ev["windows"],{})

    def test_opening_research_window_at_first_possible_endpoint(self):
        mn,flow,q=opening()
        mn["points"].pop()
        flow["points"].pop()
        flow.update(last_minute_at=stamp("0937").isoformat(),received_at=stamp("0937",14).isoformat())
        flow["summary_anchor"].update(net(750),amount_cny=7200,received_at=stamp("0937",15).isoformat())
        q.update(quote_at=stamp("0937",13).isoformat(),amount_raw=.72)
        ev=m.evidence(mn,flow,True,q,slot=stamp("0937"))
        window=ev["research_5m_candidate"]
        self.assertEqual((window["start"],window["end"]),(stamp("0931").isoformat(),stamp("0936").isoformat()))
        self.assertEqual(ev["windows"],{})

    def test_supplement_preserves_primary_checks(self):
        for case in ("stale","conflict","units","classification","quote","gap","delta","wrong_source"):
            with self.subTest(case=case):
                mn,flow,q=opening()
                anchor=flow["summary_anchor"]
                if case=="stale": anchor["received_at"]=stamp("0937").isoformat()
                if case=="conflict": anchor.update(net(905))
                if case=="classification": flow["points"][1]["small_net"]=10
                if case=="quote": q["amount_raw"]=3
                if case=="gap": flow["points"].pop(2)
                if case=="delta": flow["points"][2].update(net(1500))
                if case=="wrong_source": anchor["source"]="eastmoney_ulist"
                ev=m.evidence(mn,flow,case!="units",q,slot=stamp("0937"))
                self.assertEqual(ev["status"],"UNVERIFIED")
                self.assertNotIn("research_5m_candidate",ev)

    def test_primary_supplement_never_preempts_full_fallback(self):
        mn,flow,q=opening()
        calls=lambda sym:{"fund_flow":lambda:flow,"minute":lambda:mn,"tencent_quote":lambda:q}
        pending={}
        with (patch.object(collector,"component_calls",calls),
              patch.object(collector,"metrics",return_value={"volume_units_crosschecked":True}),
              patch.object(collector,"locked_flow",side_effect=ValueError("NO_FLOW")) as east):
            row=collector.collect(["sz000001"],opening_primaries=pending)["sz000001"]
        east.assert_called_once_with("sz000001")
        row.update(core_gate="CORE_VALID",fund_flow_evidence={"status":"UNVERIFIED"},
                   fund_flow_live_anchor={},fund_flow_comparability={"historical_provider":"tencent",
                   "intraday_provider":None,"same_provider":False,"merge_allowed":False})
        primary=pending["sz000001"]
        collector.supplement_opening_flow(row,stamp("0937"),primary)
        self.assertIs(row["components"]["fund_flow"],primary)
        self.assertIs(row["fund_flow_live_anchor"],flow["summary_anchor"])
        self.assertTrue(row["fund_flow_comparability"]["same_provider"])
        self.assertEqual(row["fund_flow_evidence"]["status"],"CUMULATIVE_ONLY_CANDIDATE")
        self.assertIn("research_5m_candidate",row["fund_flow_evidence"])
        self.assertFalse(collector.usable_fund_context(row))
        full={"status":"LIVE_CROSSCHECKED_CANDIDATE","windows":{"5":{"turnover_cny":5000}}}
        row["fund_flow_evidence"]=full
        row["components"]["fund_flow"]={"status":"ok","data":{"source":"eastmoney"}}
        collector.supplement_opening_flow(row,stamp("0937"),primary)
        self.assertIs(row["fund_flow_evidence"],full)
        self.assertEqual(collector.data(row["components"],"fund_flow")["source"],"eastmoney")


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
        self.assertNotIn("research_5m_candidate",out)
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
