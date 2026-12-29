"""Deterministic regression for the Tencent live fund candidate adapter."""
import datetime as dt
import pathlib
import sys
import unittest
from unittest.mock import Mock, patch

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


class IsolatedWindowTests(unittest.TestCase):
    @staticmethod
    def sample(index):
        mn,flow,q=fixture()
        # A spike and its reversal exceed 105% on two of 30 intervals.
        flow["points"][index].update(net(20000))
        return mn,flow,q

    def test_only_clean_windows_survive_and_never_count_as_complete(self):
        for index,expected in ((4,{"5","15"}),(18,{"5"}),(26,set())):
            with self.subTest(index=index):
                mn,flow,q=self.sample(index)
                ev=m.evidence(mn,flow,True,q)
                self.assertEqual(ev["delta_bound_failures"],2)
                self.assertEqual(ev["status"],"ISOLATED_WINDOW_CANDIDATE" if expected else "UNVERIFIED")
                self.assertTrue(ev["anchor_matches"])
                self.assertEqual(ev["windows"],{})
                self.assertEqual(set(ev.get("auxiliary_windows",{})),expected)
                self.assertFalse(collector.usable_fund_context({"fund_flow_evidence":ev}))
                for window in ev.get("auxiliary_windows",{}).values():
                    self.assertEqual(window["end"],stamp("1330").isoformat())

    def test_excluded_intervals_cannot_prove_cumulative_semantics(self):
        mn,flow,q=fixture()
        for i,point in enumerate(flow["points"]):
            point.update(net(3000 if i in (2,5,8) else 0))
        flow["summary_anchor"].update(net(0))
        ev=m.evidence(mn,flow,True,q)
        self.assertEqual(ev["raw_bound_failures"],3)
        self.assertEqual(ev["status"],"UNVERIFIED")
        self.assertNotIn("auxiliary_windows",ev)

    def test_exactly_two_percent_stays_regular(self):
        mn,flow,q=self.sample(4)
        for i in range(70):
            t=stamp("0931")+dt.timedelta(minutes=i)
            mn["points"].insert(i,{"time":t.strftime("%H%M"),"cumulative_amount_raw":1000*(i+1)})
            flow["points"].insert(i,{"time":t.isoformat(),**net(5000+i*100)})
        # The lunch break is excluded, so 69 morning + 30 afternoon = 99.
        self.assertEqual(m.evidence(mn,flow,True,q)["status"],"ISOLATED_WINDOW_CANDIDATE")
        mn["points"].insert(70,{"time":"1041","cumulative_amount_raw":71000})
        flow["points"].insert(70,{"time":stamp("1041").isoformat(),**net(12000)})
        ev=m.evidence(mn,flow,True,q)
        self.assertEqual((ev["delta_bound_failures"],ev["comparable_intervals"]),(2,100))
        self.assertEqual(ev["status"],"TENCENT_TURNOVER_BOUNDED_CANDIDATE")
        self.assertEqual(set(ev["windows"]),{"5","15"})

    def test_isolation_preserves_anchor_units_and_coverage_gates(self):
        for case in ("units","source","quote","anchor","age","gap"):
            with self.subTest(case=case):
                mn,flow,q=self.sample(4)
                anchor=flow["summary_anchor"]
                if case=="source": anchor["source"]="eastmoney_ulist"
                if case=="quote": q["amount_raw"]=16
                if case=="anchor": anchor.update(net(13400))
                if case=="age": anchor["received_at"]=stamp("1330").isoformat()
                if case=="gap": flow["missing_minutes"]=["1308"]
                ev=m.evidence(mn,flow,case!="units",q)
                self.assertEqual(ev["status"],"UNVERIFIED")
                self.assertNotIn("auxiliary_windows",ev)

    def test_eastmoney_windows_require_own_live_anchor_and_end_at_own_minute(self):
        for index,expected in ((4,{"5","15"}),(18,{"5"}),(26,set())):
            mn,flow,q=self.sample(index)
            flow["source"]="eastmoney"
            anchor={**flow.pop("summary_anchor"),"source":"eastmoney_ulist",
                    "quality":"LIVE","quote_at":q["quote_at"]}
            ev=collector.context_quality.flow_evidence(mn,flow,anchor,True)
            self.assertEqual(ev["status"],"ISOLATED_WINDOW_CANDIDATE" if expected else "UNVERIFIED")
            self.assertEqual(ev["windows"],{})
            self.assertEqual(set(ev.get("auxiliary_windows",{})),expected)
            self.assertEqual(ev["asof"],stamp("1331").isoformat())
            for invalid in ({},dict(anchor,source="tencent"),dict(anchor,quality="STALE"),
                            dict(anchor,**net(15000))):
                rejected=collector.context_quality.flow_evidence(mn,flow,invalid,True)
                self.assertEqual(rejected["status"],"UNVERIFIED")
                self.assertNotIn("auxiliary_windows",rejected)

    def test_normal_or_timestamped_fallback_wins_without_splicing(self):
        mn,flow,q=self.sample(18)
        calls=lambda sym:{"fund_flow":lambda:flow,"minute":lambda:mn,"tencent_quote":lambda:q}
        backup={"source":"eastmoney","points":[]}
        pending={}
        with (patch.object(collector,"component_calls",calls),
              patch.object(collector,"metrics",return_value={"volume_units_crosschecked":True}),
              patch.object(collector,"locked_flow",return_value=backup) as east):
            row=collector.collect(["sz000001"],isolated_primaries=pending)["sz000001"]
        east.assert_called_once_with("sz000001")
        self.assertNotIn("auxiliary_windows",row["fund_provider_selection"]["primary_diagnostics"])
        row.update(core_gate="CORE_VALID",fund_flow_live_anchor={"source":"eastmoney_ulist"},
                   fund_flow_comparability={"historical_provider":"tencent","intraday_provider":"eastmoney",
                                            "same_provider":False,"merge_allowed":False})
        for fallback in ({"status":"LIVE_CROSSCHECKED_CANDIDATE","windows":{"15":{"turnover_cny":5000}}},
                         {"status":"ISOLATED_WINDOW_CANDIDATE","auxiliary_windows":{"15":{}}}):
            row["fund_flow_evidence"]=fallback
            collector.supplement_isolated_flow(row,pending["sz000001"])
            self.assertIs(row["fund_flow_evidence"],fallback)
            self.assertIs(collector.data(row["components"],"fund_flow"),backup)
        row.update(core_gate="DAILY_UNAVAILABLE",fund_flow_evidence={"status":"UNVERIFIED"})
        collector.supplement_isolated_flow(row,pending["sz000001"])
        self.assertIs(collector.data(row["components"],"fund_flow"),backup)
        row["core_gate"]="CORE_VALID"
        row["components"]["fund_flow"]={"status":"failed","error":"HTTP_FAILED:502"}
        collector.supplement_isolated_flow(row,pending["sz000001"])
        self.assertEqual(row["fund_provider_selection"]["fallback_error"],"HTTP_FAILED:502")
        self.assertIs(collector.data(row["components"],"fund_flow"),flow)
        self.assertIs(row["fund_flow_live_anchor"],flow["summary_anchor"])
        self.assertTrue(row["fund_flow_comparability"]["same_provider"])
        self.assertEqual(set(row["fund_flow_evidence"]["auxiliary_windows"]),{"5"})
        self.assertFalse(collector.usable_fund_context(row))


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
        ev=m.evidence(mn,flow,True,q)
        self.assertEqual(ev["status"],"UNVERIFIED")
        self.assertTrue(ev["anchor_checked"])
        self.assertFalse(ev["anchor_matches"])
        self.assertEqual(ev["reason"],"ANCHOR_NET_DIFFERENCE_EXCEEDS_TURNOVER")

    def test_anchor_turnover_behind_minute_is_not_a_net_mismatch(self):
        mn,flow,q=fixture()
        flow["summary_anchor"]["amount_cny"]=129999
        ev=m.evidence(mn,flow,True,q)
        self.assertEqual(ev["status"],"UNVERIFIED")
        self.assertFalse(ev["anchor_checked"])
        self.assertEqual(ev["reason"],"ANCHOR_TURNOVER_MISMATCH")

    def test_stale_anchor_rejected(self):
        mn,flow,q=fixture()
        flow["summary_anchor"]["received_at"]=stamp("1330").isoformat()
        self.assertEqual(m.evidence(mn,flow,True,q)["status"],"UNVERIFIED")

    def test_turnover_quote_mismatch_rejected(self):
        mn,flow,q=fixture()
        q["amount_raw"]=15
        self.assertEqual(m.evidence(mn,flow,True,q)["status"],"UNVERIFIED")

    @staticmethod
    def single_bad_interval(index=26):
        mn,flow,q=fixture()
        # One persistent net level jump: exactly one excessive interval.
        for row in flow["points"][index:]:
            row.update(net(row["main_net"]+2000))
        flow["summary_anchor"].update(net(15080))
        return mn,flow,q

    def test_single_bad_interval_isolated(self):
        mn,flow,q=self.single_bad_interval()
        out=m.evidence(mn,flow,True,q)
        self.assertEqual(out["status"],"TENCENT_TURNOVER_BOUNDED_CANDIDATE")
        self.assertEqual(out["excluded_intervals"],[["1326","1327"]])
        self.assertEqual(out["windows"],{})

    def collect_with_interval(self,east,index=26):
        mn,flow,q=self.single_bad_interval(index)
        calls={"fund_flow":lambda:flow,"minute":lambda:mn,"tencent_quote":lambda:q}
        with (patch.object(collector,"component_calls",return_value=calls),
              patch.object(collector,"metrics",return_value={"volume_units_crosschecked":True}),
              patch.object(collector,"locked_flow",east)):
            return collector.collect(["sz000088"])["sz000088"]

    def test_regular_without_windows_uses_only_independently_checked_fallback(self):
        mn,backup,q=fixture()
        backup["source"]="eastmoney"
        anchor={**backup.pop("summary_anchor"),"source":"eastmoney_ulist",
                "quality":"LIVE","quote_at":q["quote_at"]}
        east=Mock(return_value=backup)
        row=self.collect_with_interval(east)
        east.assert_called_once_with("sz000088")
        choice=row["fund_provider_selection"]
        self.assertEqual(choice["primary_status"],"no_valid_window")
        self.assertTrue(choice["primary_diagnostics"]["anchor_matches"])
        self.assertTrue(choice["fallback_requested"])
        selected=collector.data(row["components"],"fund_flow")
        self.assertIs(selected,backup)
        for live,usable in (({},False),(anchor,True)):
            ev=collector.context_quality.flow_evidence(mn,selected,live,True)
            row["fund_flow_evidence"]=ev
            self.assertEqual(collector.usable_fund_context(row),usable)
            self.assertEqual(set(ev["windows"]),{"5","15"} if usable else set())

    def test_regular_empty_window_and_failed_fallback_stay_limited(self):
        east=Mock(side_effect=ValueError("NO_FLOW"))
        row=self.collect_with_interval(east)
        east.assert_called_once_with("sz000088")
        self.assertEqual(row["fund_provider_selection"]["fallback_status"],"failed")
        self.assertEqual(row["components"]["fund_flow"]["status"],"failed")
        self.assertFalse(collector.usable_fund_context(row))

    def test_one_regular_window_is_enough_to_skip_fallback(self):
        east=Mock()
        row=self.collect_with_interval(east,index=18)
        east.assert_not_called()
        self.assertEqual(set(row["fund_flow_evidence"]["windows"]),{"5"})
        self.assertTrue(collector.usable_fund_context(row))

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
