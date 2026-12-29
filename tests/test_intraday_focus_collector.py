import unittest
import datetime as dt
from copy import deepcopy
from urllib.error import HTTPError
from unittest.mock import MagicMock, patch
import sys
sys.path.insert(0,"scripts")
import intraday_focus_collector as f

class FocusTests(unittest.TestCase):
    def test_report_status_precedence_and_snapshot_exceptions(self):
        # Final report status belongs to the consumer protocol, not the collector.
        protocol=f.ROOT/"skill/INTRADAY_FOCUS_PROTOCOL.md"
        section=protocol.read_text(encoding="utf-8").split("### 6.3 ",1)[1].split("\n## ",1)[0]
        rows=[line.strip().strip("|").split("|") for line in section.splitlines() if line.strip().startswith("|")]
        rules=rows[2:]  # Skip the header and separator.
        self.assertEqual([r[0].strip(" `") for r in rules],["FAIL","PARTIAL","PASS"])
        self.assertIn("NO_TARGETS",rules[0][1])
        self.assertIn("CORE_AND_CONTEXT_AVAILABLE",rules[1][1])
        self.assertIn("NO_TARGETS",rules[2][1])

    def test_isolate_bad_holding(self):
        def row(code,q,status="持仓中"):
            return {"fields":{"股票代码":code,"持仓股数":q,"数据状态":"用户已确认","持仓状态":status}}
        good,bad=f.confirmed_positions([row("601328",100),row("002643",None),row("600000",0,"已清仓")])
        self.assertEqual(good,["sh601328"])
        self.assertEqual(bad,1)
    def test_duplicate_isolated(self):
        def row(code):
            return {"fields":{"股票代码":code,"持仓股数":100,"数据状态":"用户已确认","持仓状态":"持仓中"}}
        self.assertEqual(f.confirmed_positions([row("601328"),row("601328"),row("000001")]),(["sz000001"],1))
    def test_source_failure(self):
        def broken(): raise OSError("private data")
        self.assertEqual(f.wrapped(broken),{"status":"failed","error":"OSError"})
    def test_missing_metrics(self):
        self.assertIsNone(f.metrics({})["same_time_volume_ratio"])
    def test_collection_isolates(self):
        def bad(): raise ValueError("SOURCE_FAILED")
        with (patch.object(f,"component_calls",lambda s:{"good":lambda:{"symbol":s},"bad":bad}),
              patch.object(f,"locked_flow",side_effect=ValueError("SOURCE_FAILED"))):
            rows=f.collect(["sh601328","sz000001"])
        self.assertEqual(len(rows),2)
        self.assertEqual(rows["sh601328"]["components"]["bad"]["status"],"failed")
        self.assertEqual(rows["sz000001"]["components"]["good"]["status"],"ok")
    def test_slot_window(self):
        # Synthetic calendar fixtures: these are not assertions about future holidays.
        sessions=tuple(dt.date.fromisoformat(x) for x in
                       ("2026-11-27","2026-11-30","2026-12-31","2027-01-04","2027-01-05"))
        with patch.object(f,"exchange_sessions",return_value=sessions), patch.object(f.p,"szse_sessions",side_effect=OSError):
            self.assertEqual(f.planned_slot(dt.datetime(2026,11,30,9,37,30,tzinfo=f.p.TZ)).strftime("%H:%M"),"09:37")
            self.assertIsNone(f.planned_slot(dt.datetime(2026,11,30,9,40,tzinfo=f.p.TZ)))
            self.assertIsNone(f.planned_slot(dt.datetime(2026,12,5,9,37,tzinfo=f.p.TZ)))
            self.assertEqual(f.planned_slot(dt.datetime(2027,1,4,9,37,tzinfo=f.p.TZ)).strftime("%H:%M"),"09:37")
            self.assertEqual(f.previous_session(dt.date(2026,11,30)),"2026-11-27")
            # Weekday holiday between sessions; baseline must be the real prior session.
            self.assertIsNone(f.planned_slot(dt.datetime(2027,1,1,9,37,tzinfo=f.p.TZ)))
            self.assertEqual(f.previous_session(dt.date(2027,1,4)),"2026-12-31")
            with self.assertRaisesRegex(ValueError,"EXCHANGE_CALENDAR_DATE_UNVERIFIED"):
                f.planned_slot(dt.datetime(2027,1,6,9,37,tzinfo=f.p.TZ))
            with self.assertRaisesRegex(ValueError,"REFERENCE_SESSION_NOT_IN_CALENDAR"):
                f.previous_session(dt.date(2027,1,1))
    def test_calendar_failure_blocks_collection(self):
        with patch.object(f.p,"now",return_value=dt.datetime(2027,1,4,9,37,tzinfo=f.p.TZ)), \
             patch.object(f,"exchange_sessions",side_effect=ValueError("EXCHANGE_CALENDAR_UNAVAILABLE")), \
             patch.object(f.p,"szse_sessions",side_effect=OSError), patch.object(f,"collect") as collect:
            with self.assertRaisesRegex(SystemExit,"FOCUS_CALENDAR_BLOCKED:EXCHANGE_CALENDAR_UNAVAILABLE"):
                f.main()
            collect.assert_not_called()
    def test_out_of_slot_cannot_enter_collection(self):
        with patch.object(f.p,"now",return_value=dt.datetime(2026,11,30,15,5,tzinfo=f.p.TZ)), \
             patch.object(f,"planned_slot",return_value=None), \
             patch.object(f,"holdings") as holdings, patch.object(f,"collect") as collect:
            f.main()
            holdings.assert_not_called()
            collect.assert_not_called()

    def test_calendar_fetch_uses_published_sessions(self):
        with patch.object(f.p,"sina_sessions",return_value=["2027-01-05","2026-12-31","2027-01-04","2027-01-04"]):
            self.assertEqual(f.exchange_sessions(),(dt.date(2026,12,31),dt.date(2027,1,4),dt.date(2027,1,5)))
        with patch.object(f.p,"sina_sessions",return_value=[]):
            with self.assertRaisesRegex(ValueError,"EXCHANGE_CALENDAR_UNAVAILABLE"):
                f.exchange_sessions()

    def test_baseline_verified_empty_never_reads_old_buy_files(self):
        import json
        import tempfile
        from pathlib import Path
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            (root/"research").mkdir()
            (root/"research/trend_registry.json").write_text(json.dumps({"trade_date":"2026-11-27"}))
            (root/"research/trend_handoff.json").write_text(json.dumps({"trade_date":"2026-11-27","signals":[]}))
            with patch.object(f,"ROOT",root), patch.object(f,"validate_pair",return_value=[]):
                result=f.baseline("2026-11-27")
                self.assertEqual(result["scope_status"],"NO_ELIGIBLE_TREND")
                self.assertEqual(result["symbols"],[])
                self.assertIsNone(result["run_id"])
                self.assertEqual(len(result["sector_handoff_blob_sha"]),40)
                with self.assertRaisesRegex(ValueError,"BASELINE_SECTOR_DATE"):
                    f.baseline("2026-11-26")
            with patch.object(f,"ROOT",root), patch.object(f,"validate_pair",return_value=["bad"]):
                with self.assertRaisesRegex(ValueError,"BASELINE_SECTOR_PAIR"):
                    f.baseline("2026-11-27")

    def test_baseline_pins_buy_blob_and_distinguishes_no_top1(self):
        import json
        import tempfile
        from pathlib import Path
        from trend_buy_handoff import TOP1_POLICY
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            (root/"research").mkdir()
            day="2026-11-27"
            def write(name,value):
                path=root/"research"/name
                path.write_text(json.dumps(value))
                return f.history.blob_sha(path.read_bytes())
            write("trend_registry.json",{"trade_date":day})
            sector_sha=write("trend_handoff.json",{"trade_date":day,"signals":[{}]})
            formal={"schema_version":"trend_buy_result_v3","result_kind":"a_share_trend_buy_result",
                    "status":"COMPLETE","mode":"FORMAL","production_eligible":True,
                    "selection_policy":TOP1_POLICY,"trade_date":day,"run_id":"run",
                    "top1_decisions":[],"top1_by_industry":[],"eligible":[],
                    "fresh_mainline_provenance":{"industry_handoff_sha":sector_sha}}
            handoff={"schema_version":"trend_buy_handoff_v3","status":"COMPLETE",
                     "selection_policy":TOP1_POLICY,"trade_date":day,"shadow":False,
                     "source_run_id":"run"}
            def publish(rows):
                sha=write("trend_buy_formal_result.json",formal)
                buy_sha=write("trend_buy_handoff.json",{**handoff,"source_formal_blob_sha":sha,
                                                      "items":rows})
                result=f.baseline(day)
                self.assertEqual(result["run_id"],"run")
                self.assertEqual(result["buy_handoff_blob_sha"],buy_sha)
                self.assertEqual(result["formal_result_blob_sha"],sha)
                return result
            with patch.object(f,"ROOT",root), patch.object(f,"validate_pair",return_value=[]):
                self.assertEqual(publish([])["scope_status"],"NO_TOP1")
                for code,industry,name in [("600809","S340501","白酒Ⅲ"),("603233","S370403",None)]:
                    row={"code":code,"industry_code":industry,"industry_name":name}
                    formal["top1_decisions"].append({"industry_code":industry,"top1_code":code,
                        "monitoring_eligible":True,"selection_status":"COMPLETE",
                        "candidate_status":"ELIGIBLE","candidate":row})
                    formal["top1_by_industry"].append({"industry_code":industry,"items":[row]})
                    formal["eligible"].append(row)
                rows=[{**x,"rank":i,"trade_date":day} for i,x in enumerate(formal["eligible"],1)]
                result=publish(rows)
                self.assertEqual(result["scope_status"],"TOP1_AVAILABLE")
                self.assertEqual(result["symbols"],["sh600809","sh603233"])

    def test_no_live_quote(self):
        self.assertEqual(f.stock_gate({"components":{}},"2026-11-27"),"QUOTE_UNAVAILABLE")
    def test_airtable_is_read_only(self):
        import json
        response=MagicMock()
        response.__enter__.return_value=response
        response.read.return_value=json.dumps({"records":[]})
        with patch.dict(f.os.environ,{"AIRTABLE_TOKEN":"test","AIRTABLE_BASE_ID":"appTest","FOCUS_HOLDINGS_TABLE_ID":"tblTest"}), patch.object(f.urllib.request,"urlopen",return_value=response) as request:
            self.assertEqual(f.holdings()["symbols"],[])
            self.assertEqual(request.call_args.args[0].get_method(),"GET")

class IntradayBoundaryTests(unittest.TestCase):
    symbol="sh601328"
    received=dt.datetime(2026,11,30,9,37,49,tzinfo=f.p.TZ)

    def minute(self, rows, day="20261130", received=None):
        import json
        return f.p.parse_minute(json.dumps({"data":{self.symbol:{"data":{"date":day,"data":rows}}}}),
                                received or self.received,self.symbol)

    def flow(self, rows, received=None):
        import json
        return f.p.parse_eastmoney_flow(json.dumps({"rc":0,"data":{"code":"601328","klines":rows}}),
                                        received or self.received,self.symbol)

    def minute_rows(self):
        return [f"09{30+i} 10 {100*(i+1)} {100000*(i+1)}" for i in range(8)]

    def flow_rows(self):
        return [f"2026-11-30 09:{31+i}:00,1000,-100,0,600,400" for i in range(7)]

    def test_adjacent_minute_tail_excluded_and_core_preserved(self):
        m=self.minute(self.minute_rows()+["0938 99 999999 999999999"])
        self.assertEqual(m["excluded_future_times"],["0938"])
        self.assertEqual(m["points"][-1]["time"],"0937")
        self.assertEqual(m["points"][-1]["price"],10)
        self.assertEqual(m["quality"],"LIVE")
        self.assertFalse(m["missing_minutes"])
        components={"minute":{"data":m},
                    "tencent_quote":{"data":{"quality":"LIVE","prev_close":10,"price":10}},
                    "daily":{"data":{"bars":[{"date":"2026-11-27"}]*30}}}
        self.assertEqual(f.stock_gate({"components":components},"2026-11-27"),"CORE_VALID")

    def test_far_future_and_wrong_date_rejected(self):
        with self.assertRaisesRegex(ValueError,"MINUTE_FUTURE:point="):
            self.minute(self.minute_rows()+["0942 10 900 900000"])
        with self.assertRaisesRegex(ValueError,"MINUTE_DATE_MISMATCH"):
            self.minute(self.minute_rows(),day="20261127")
        with self.assertRaisesRegex(ValueError,"MINUTE_FUTURE"):
            self.minute(self.minute_rows()[:3]+["0938 10 900 900000"]+self.minute_rows()[3:])

    def test_boundary_does_not_accept_two_second_future(self):
        received=self.received.replace(second=59)
        m=self.minute(self.minute_rows()+["0938 10 900 900000"],received=received)
        self.assertEqual(m["points"][-1]["time"],"0937")
        self.assertEqual(m["excluded_future_times"],["0938"])

    def test_invalid_point_retained_as_explicit_gap(self):
        rows=self.minute_rows()
        rows[3]="0933 nan 400 400000"
        m=self.minute(rows)
        self.assertEqual(m["excluded_invalid_times"],["0933"])
        self.assertIn("0933",m["missing_minutes"])
        self.assertEqual(len(m["points"]),7)
        components={"minute":{"data":m},
                    "tencent_quote":{"data":{"quality":"LIVE","prev_close":10,"price":10}}}
        self.assertEqual(f.stock_gate({"components":components},"2026-11-27"),"MINUTE_UNAVAILABLE")

    def test_flow_tail_and_date_are_distinct(self):
        rows=self.flow_rows()
        data=self.flow(rows+["2026-11-30 09:38:00,9000,0,0,6000,3000"])
        self.assertEqual(len(data["points"]),7)
        self.assertEqual(len(data["excluded_future_times"]),1)
        self.assertEqual(data["points"][-1]["main_net"],1000)
        with self.assertRaisesRegex(ValueError,"FLOW_DATE_MISMATCH"):
            self.flow(["2026-11-27 09:31:00,1000,0,0,600,400"])
        with self.assertRaisesRegex(ValueError,"FLOW_FUTURE"):
            self.flow(rows+["2026-11-30 09:40:00,1000,0,0,600,400"])

    def test_flow_local_reconciliation_error_isolated(self):
        rows=self.flow_rows()
        rows[2]="2026-11-30 09:33:00,5000,0,0,600,400"
        data=self.flow(rows)
        self.assertEqual(len(data["points"]),6)
        self.assertIn("2026-11-30T09:33:00+08:00",data["excluded_invalid_times"])

    def test_time_error_bounded_retry(self):
        from unittest.mock import Mock
        fetch=Mock(return_value=("payload",self.received))
        parse=Mock(side_effect=[ValueError("MINUTE_DATE_MISMATCH"),{"quality":"LIVE","points":[1]}])
        with patch.object(f.p.time,"sleep"):
            self.assertEqual(f.p.retry_session_component(fetch,parse)["points"],[1])
        self.assertEqual(fetch.call_count,2)
        fetch.reset_mock()
        parse=Mock(side_effect=ValueError("MINUTE_FUTURE"))
        with patch.object(f.p.time,"sleep"), self.assertRaisesRegex(ValueError,"MINUTE_FUTURE"):
            f.p.retry_session_component(fetch,parse)
        self.assertEqual(fetch.call_count,2)

    def test_independent_windows_no_early_fifteen_minute_or_gap_fill(self):
        m=self.minute(self.minute_rows())
        c={"minute":{"data":m},
           "tencent_quote":{"data":{"source":"tencent","quality":"LIVE","quote_at":self.received.isoformat(),
                                     "volume_raw":"800","amount_raw":"80","low":10,"high":10}}}
        metric=f.metrics(c)
        self.assertTrue(metric["volume_units_crosschecked"])
        self.assertEqual(metric["vwap_candidate"],10)
        self.assertEqual(metric["window_volume_lots"],{"5":500,"15":None})
        m["missing_minutes"]=["0933"]
        m["points"]=[x for x in m["points"] if x["time"]!="0933"]
        metric=f.metrics(c)
        self.assertEqual(metric["vwap_candidate"],10)
        self.assertIsNone(metric["window_volume_lots"]["5"])
        c["tencent_quote"]["data"]["volume_raw"]="999999"
        metric=f.metrics(c)
        self.assertFalse(metric["volume_units_crosschecked"])
        self.assertIsNone(metric["vwap_candidate"])


class PrimaryQuoteAndAlignmentTests(unittest.TestCase):
    def test_real_opening_cumulative_endpoints(self):
        for v,a,mv,ma,lo,hi in [
            (25496,68245,24038,642821201.44,262.01,272.45),
            (174728,42586,167545,408366781,24.0,24.5),
            (243778,44068,233712,422248706.58,17.5,18.5)]:
            quote={"source":"tencent","quality":"LIVE","quote_at":"2026-12-02T09:37:34+08:00",
                   "volume_raw":str(v),"amount_raw":str(a),"low":lo,"high":hi}
            minute={"quality":"LIVE","last_minute_at":"2026-12-02T09:37:00+08:00",
                    "points":[{"cumulative_volume_raw":mv,"cumulative_amount_raw":ma}]}
            cs={"tencent_quote":{"data":quote},"minute":{"data":minute}}
            self.assertEqual(f.turnover_alignment(cs)["status"],"VERIFIED")
            quote["quote_at"]="2026-12-02T09:36:59+08:00"
            self.assertEqual(f.turnover_alignment(cs)["reason"],"ENDPOINT_TIME_MISMATCH")

    def test_suspension_and_zero_without_marker(self):
        from unittest.mock import Mock
        primary=Mock(return_value={"quality":"SUSPENDED"})
        backup=Mock()
        fund=Mock()
        with patch.object(f,"component_calls",return_value={"tencent_quote":primary,"sina_quote":backup,"fund_flow":fund}):
            row=f.collect(["sz000698"])["sz000698"]
        backup.assert_not_called()
        fund.assert_not_called()
        self.assertEqual(f.stock_gate(row,"2026-12-01"),"SUSPENDED")
        self.assertEqual(row["fund_flow_evidence"]["status"],"NOT_APPLICABLE")
        self.assertEqual(f.stock_gate({"components":{"tencent_quote":{"data":{"quality":"NO_TRADE_UNVERIFIED"}}}},"2026-12-01"),"NO_TRADE_UNVERIFIED")

    def test_sina_status_explicit_not_inferred_from_zero(self):
        fields=["0"]*33
        fields[0]="sample"
        fields[2]="4.37"
        fields[30]="2026-12-02"
        fields[31]="09:37:30"
        fields[32]="02"
        raw='var hq_str_sz000698="'+",".join(fields)+'";'
        self.assertTrue(f.p.parse_sina(raw,"sz000698")["suspension_marker"])
        fields[32]="00"
        raw='var hq_str_sz000698="'+",".join(fields)+'";'
        with self.assertRaisesRegex(ValueError,"QUOTE_PRICE"):
            f.p.parse_sina(raw,"sz000698")

class AuxiliaryEvidenceTests(unittest.TestCase):
    def opening_case(self):
        slot=dt.datetime(2026,12,18,9,37,tzinfo=f.p.TZ)
        start=slot.replace(minute=30)
        ts=[start+dt.timedelta(minutes=i) for i in range(9)]
        minute={"quality":"LIVE","trade_date":str(slot.date()),"points":[
            {"time":t.strftime("%H%M"),"cumulative_amount_raw":100+1000*i} for i,t in enumerate(ts)]}
        flow={"quality":"LIVE","source":"eastmoney","last_minute_at":ts[-1].isoformat(),"points":[
            {"time":t.isoformat(),"main_net":100*i,"super_net":100*i,"large_net":0,
             "mid_net":-100*i,"small_net":0} for i,t in enumerate(ts[1:],1)]}
        anchor={**flow["points"][-1],"source":"eastmoney_ulist","quality":"LIVE",
                "quote_at":ts[-1].isoformat(),"amount_cny":8200}
        return slot,minute,flow,anchor

    def test_flow_diagnosis_distinguishes_missing_and_unchecked_from_mismatch(self):
        slot,mn,flow,anchor=self.opening_case()
        for source,live,planned,reason,checked in (
            ({},{},None,"FLOW_UNAVAILABLE",False),
            (flow,anchor,None,"CUMULATIVE_SEMANTICS_UNVERIFIED",False),
            (flow,{},slot,"ANCHOR_UNAVAILABLE",False),
            (flow,dict(anchor,quality="STALE"),slot,"ANCHOR_PRECONDITIONS_UNMET",False),
            (flow,dict(anchor,main_net=2000),slot,"ANCHOR_NET_DIFFERENCE_EXCEEDS_TURNOVER",True),
        ):
            with self.subTest(reason=reason):
                ev=f.context_quality.flow_evidence(mn,source,live,True,slot=planned)
                self.assertEqual((ev["reason"],ev["anchor_checked"]),(reason,checked))
                self.assertFalse(ev["anchor_matches"])
                self.assertEqual((ev["status"],ev["windows"]),("UNVERIFIED",{}))

    def test_opening_failed_anchor_preserves_actual_check_without_promotion(self):
        slot,mn,flow,anchor=self.opening_case()
        anchor["main_net"]=2000
        initial=f.context_quality.flow_evidence(mn,flow,anchor,True)
        row={"components":{"minute":{"data":mn},"fund_flow":{"data":flow}},
             "fund_flow_live_anchor":anchor,"fund_flow_evidence":initial,"fund_provider_selection":{},
             "metrics":{"volume_units_crosschecked":True},"core_gate":"CORE_VALID"}
        self.assertFalse(initial["anchor_checked"])
        f.supplement_opening_flow(row,slot,None)
        ev=row["fund_flow_evidence"]
        self.assertTrue(ev["anchor_checked"])
        self.assertFalse(ev["anchor_matches"])
        self.assertEqual(ev["reason"],"ANCHOR_NET_DIFFERENCE_EXCEEDS_TURNOVER")
        self.assertFalse(f.usable_fund_context(row))

    def test_opening_only_rejects_ambiguous_and_invalid_data(self):
        for case in ("ambiguous","equality","missing","stale","wrong_day","mixed","delta","units","invalid","nonfinite"):
            with self.subTest(case=case):
                slot,mn,flow,anchor=self.opening_case()
                if case in ("ambiguous","equality"):
                    # Main total less last value equals the auction + additional turnover + tolerance at 300.
                    for i,point in enumerate(flow["points"][:-1]):
                        amount=300 if case=="equality" and i==0 else 0
                        point.update(main_net=amount,super_net=amount,mid_net=-amount)
                if case=="missing": flow["points"].pop(1)
                if case=="stale": anchor["quote_at"]=(slot+dt.timedelta(seconds=121)).isoformat()
                if case=="wrong_day": slot+=dt.timedelta(days=1)
                if case=="mixed": anchor["source"]="tencent"
                if case=="delta": flow["points"][2].update(main_net=1500,super_net=1500,mid_net=-1500)
                if case=="invalid": flow["excluded_invalid_times"]=["0932"]
                if case=="nonfinite": flow["points"][2]["mid_net"]=float("nan")
                out=f.context_quality.flow_evidence(mn,flow,anchor,case!="units",slot=slot)
                self.assertEqual(out["status"],"UNVERIFIED")
                self.assertFalse(out["windows"])

    def test_opening_fallback_is_cumulative_only_and_requires_valid_core(self):
        slot,mn,flow,anchor=self.opening_case()
        original=f.context_quality.flow_evidence(mn,flow,anchor,True)
        row={"components":{"minute":{"data":mn},"fund_flow":{"data":flow}},
             "fund_flow_live_anchor":anchor,"fund_flow_evidence":original,"fund_provider_selection":{},
             "metrics":{"volume_units_crosschecked":True},"core_gate":"DAILY_UNAVAILABLE"}
        f.supplement_opening_flow(row,slot,None)
        self.assertIs(row["fund_flow_evidence"],original)
        row["core_gate"]="CORE_VALID"
        for hm in ("10:37","13:17","14:27"):
            later=dt.datetime.combine(slot.date(),dt.time.fromisoformat(hm),f.p.TZ)
            f.supplement_opening_flow(row,later,None)
            self.assertEqual(f.context_quality.flow_evidence(mn,flow,anchor,True,slot=later),original)
            self.assertIs(row["fund_flow_evidence"],original)
        f.supplement_opening_flow(row,slot,None)
        ev=row["fund_flow_evidence"]
        self.assertEqual(ev["status"],"CUMULATIVE_ONLY_CANDIDATE")
        self.assertEqual(ev["main_net_cny_candidate"],800)
        self.assertEqual(ev["asof"],flow["last_minute_at"])
        self.assertEqual(ev["per_minute_limit_cny"],300)
        self.assertTrue(ev["provider_timestamp_verified"])
        self.assertNotIn("research_5m_candidate",ev)
        self.assertFalse(ev["windows"])
        self.assertFalse(f.usable_fund_context(row))

    def test_context_requires_crosschecked_window(self):
        for status in ("UNVERIFIED","CUMULATIVE_SUPPORTED"):
            self.assertFalse(f.usable_fund_context({"fund_flow_evidence":{"status":status,"windows":{"5":{}}}}))
        for status in ("LIVE_CROSSCHECKED_CANDIDATE","TENCENT_TURNOVER_BOUNDED_CANDIDATE"):
            self.assertFalse(f.usable_fund_context({"fund_flow_evidence":{"status":status,"windows":{}}}))
            self.assertTrue(f.usable_fund_context({"fund_flow_evidence":{"status":status,"windows":{"5":{"turnover_cny":1000}}}}))

    def test_flow_semantics_crosscheck_and_windows(self):
        start=dt.datetime(2026,11,30,9,31,tzinfo=f.p.TZ)
        times=[start+dt.timedelta(minutes=i) for i in range(31)]
        minute={"quality":"LIVE","missing_minutes":[],"points":[
            {"time":t.strftime("%H%M"),"cumulative_amount_raw":1000000*(i+1)} for i,t in enumerate(times)]}
        flow={"quality":"LIVE","missing_minutes":[],"points":[
            {"time":t.isoformat(),"main_net":200000*(i+1),"large_net":100000*(i+1),
             "super_net":100000*(i+1),"mid_net":-100000*(i+1),"small_net":-100000*(i+1)}
            for i,t in enumerate(times)]}
        anchor={**flow["points"][-1],"quote_at":times[-1].isoformat(),"amount_cny":31000000,"quality":"LIVE"}
        x=f.context_quality.flow_evidence(minute,flow,anchor,True)
        self.assertEqual(x["status"],"LIVE_CROSSCHECKED_CANDIDATE")
        self.assertEqual(x["windows"]["5"]["net_cny_candidate"]["main_net"],1000000)
        self.assertAlmostEqual(x["windows"]["15"]["main_net_pct_candidate"],20)
        early_minute={**minute,"points":minute["points"][:7]}
        weak_flow={**flow,"points":flow["points"][:7]}
        weak_anchor={**weak_flow["points"][-1],"quote_at":times[6].isoformat(),
                     "amount_cny":7000000,"quality":"LIVE"}
        weak=f.context_quality.flow_evidence(early_minute,weak_flow,weak_anchor,True)
        self.assertEqual(weak["comparable_intervals"],6)
        self.assertEqual(weak["status"],"UNVERIFIED")
        early_flow={**flow,"points":[
            {**row,"main_net":400000*(i+1),"large_net":200000*(i+1),
             "super_net":200000*(i+1),"mid_net":-200000*(i+1),"small_net":-200000*(i+1)}
            for i,row in enumerate(flow["points"][:7])]}
        early_anchor={**early_flow["points"][-1],"quote_at":times[6].isoformat(),
                      "amount_cny":7000000,"quality":"LIVE"}
        early=f.context_quality.flow_evidence(early_minute,early_flow,early_anchor,True)
        self.assertEqual(early["comparable_intervals"],6)
        self.assertEqual(early["status"],"LIVE_CROSSCHECKED_CANDIDATE")
        self.assertEqual(set(early["windows"]),{"5"})
        self.assertEqual(f.context_quality.flow_evidence(minute,flow,{},True)["status"],"CUMULATIVE_SUPPORTED")
        self.assertEqual(f.context_quality.flow_evidence(minute,flow,anchor,False)["status"],"UNVERIFIED")
        anchor["main_net"]=99999999
        self.assertEqual(f.context_quality.flow_evidence(minute,flow,anchor,True)["windows"],{})
        flow["missing_minutes"]=["0940"]
        self.assertEqual(f.context_quality.flow_evidence(minute,flow,anchor,True)["status"],"UNVERIFIED")

    def test_tencent_parent_quote_checks_identity_level_time_and_nonzero(self):
        stamp=dt.datetime(2026,12,1,11,25,44,tzinfo=f.p.TZ)
        wanted={("801083","元件",2),("801080","电子",1)}
        def raw(code,name,level,when="20261201112536",amount="100",high="102",pct="1"):
            x=["0"]*60
            for k,v in {1:name,2:"01"+code,3:"101",4:"100",30:when,32:pct,33:high,34:"99",36:"100",37:amount,59:"BK-HY-"+str(level)}.items():
                x[k]=v
            return 'v_pt01'+code+'="'+ '~'.join(x)+'";'
        valid=raw("801083","元件",2)
        self.assertEqual(f.parse_tencent_board_quotes(valid,stamp,wanted,"2026-12-01")["801083"]["change_pct_candidate"],1)
        for bad in (raw("801083","错误",2),raw("801083","元件",1),
                    raw("801083","元件",2,amount="0"),raw("801083","元件",2,high="0"),
                    raw("801083","元件",2,pct="9"),raw("801083","元件",2,when="20261201112300"),
                    raw("801083","元件",2,when="20261130112536"),valid+valid):
            self.assertEqual(f.parse_tencent_board_quotes(bad,stamp,wanted,"2026-12-01"),{})
        self.assertEqual(f.parse_tencent_board_quotes(valid,stamp,wanted,"2026-11-30"),{})

    def test_sw_catalogue_and_current_targets(self):
        self.assertEqual(len(f.SW1_INDEX),31)
        self.assertEqual(len(f.SW2_INDEX),134)
        self.assertEqual(len({x[0] for x in f.SW2_INDEX.values()}),134)
        self.assertTrue(all(x[2] in f.SW1_INDEX for x in f.SW2_INDEX.values()))
        rows={s:{} for s in ("sh603233","sh600706","sz000888","sz002627","sh600315","sh601899")}
        formal={"sh603233":"线下药店","sh600706":"人工景区","sz000888":"自然景区",
                "sz002627":"旅游综合","sh600315":"品牌化妆品"}
        targets=f.target_board_indexes(rows,formal)
        self.assertEqual(len(targets),6)
        self.assertEqual({x[0][0] for x in targets.values()},{"801154","801993","801982","801055"})
        self.assertNotIn("sh603233",f.target_board_indexes(rows,{"sh603233":"错误行业"}))
        self.assertEqual(f.target_board_indexes({"sh000000":{}},{}),{})

    def test_sw2_primary_and_targeted_sw1_downgrade(self):
        rows={s:{} for s in ("sh603233","sh600706","sz000888","sz002627","sh600315","sh601899")}
        def quotes(wanted,today):
            return {code:{"board_code":code,"name":name,"sw_level":level,"quality":"LIVE"}
                    for code,name,level in wanted if code not in ("801993","801982","801980")}
        with patch.object(f,"tencent_board_quotes",side_effect=quotes) as req:
            result=f.resolve_board_context(rows,{},"2026-12-14")
        self.assertEqual(req.call_count,2)
        self.assertEqual({x[0] for x in req.call_args_list[0].args[0]},{"801154","801993","801982","801055"})
        self.assertEqual({x[0] for x in req.call_args_list[1].args[0]},{"801210","801980"})
        self.assertEqual(result["coverage"],{"targets":6,"mapped":6,"sw2_requested":4,"sw2_resolved":2,"sw1_requested":2,"sw1_resolved":3})
        self.assertEqual(result["related"]["sh603233"]["status"],"ok")
        self.assertEqual(result["related"]["sh600706"]["status"],"PROXY_ONLY")
        self.assertEqual(result["related"]["sh600315"]["status"],"UNRESOLVED")
        self.assertEqual(result["status"],"partial")

    def test_sw2_all_valid_and_failure_isolated(self):
        rows={"sh601899":{}}
        with patch.object(f,"tencent_board_quotes",return_value={"801055":{"board_code":"801055","name":"工业金属","sw_level":2,"quality":"LIVE"}}) as req:
            result=f.resolve_board_context(rows,{},"2026-12-14")
        req.assert_called_once()
        self.assertEqual(result["status"],"ok")
        with patch.object(f,"tencent_board_quotes",side_effect=OSError):
            result=f.resolve_board_context(rows,{},"2026-12-14")
        self.assertEqual(result["status"],"failed")
        self.assertEqual(result["related"]["sh601899"]["status"],"UNRESOLVED")
        self.assertIsNotNone(result["error"])
        with patch.object(f,"tencent_board_quotes") as req:
            result=f.resolve_board_context({},{},"2026-12-14")
        req.assert_not_called()
        self.assertEqual(result["status"],"not_needed")

    @staticmethod
    def sina_batch(counts):
        at=dt.datetime(2026,12,29,9,47,29,tzinfo=f.p.TZ)
        parts=[]
        for symbol,value in counts.items():
            fields=["0"]*33
            fields[0]={**f.BREADTH_MARKETS,**f.INDEXES}[symbol]
            fields[8:10]=["100","10000"]
            fields[2:4]=["100","101"]
            fields[30:32]=["2026-12-29","09:47:27"]
            parts.append('var hq_str_'+symbol+'="'+','.join(fields)+'";')
            parts.append('var hq_str_'+symbol+'_zdp="'+value+'";')
        return "\n".join(parts),at

    def test_sina_breadth_uses_index_time_only_and_does_not_need_beijing(self):
        batch=self.sina_batch({"sh000001":"700,250,50","sz399001":"700,250,50"})
        with patch.object(f.p,"get",return_value=batch) as req, patch.object(f,"east_request") as east:
            result=f.market_breadth(f.wrapped(f.sina_market_batch))
        east.assert_not_called()
        self.assertEqual(req.call_count,1)
        self.assertEqual(result["sh_sz"],{"up":1400,"down":500,"flat":100,"up_ratio":.7})
        self.assertTrue(all(r["quality"]=="INDEX_TIME_ONLY" and r["quote_at"] is None for r in result["rows"]))

    def test_sina_six_fields_keep_original_triplet_and_separate_beijing(self):
        # Public _zdp rows captured in one batch on 2026-12-29 at 09:47:29.
        batch=self.sina_batch({"sh000001":"762,1405,82,805,1464,91",
                               "sz399001":"1112,1684,145,1112,1685,145",
                               "bj899050":"85,255,20,85,255,20"})
        with patch.object(f.p,"get",return_value=batch) as req, patch.object(f,"east_request") as east:
            result=f.market_breadth(f.wrapped(f.sina_market_batch))
        req.assert_called_once()
        east.assert_not_called()
        self.assertEqual(result["source"],"sina")
        self.assertEqual(result["sh_sz"],{"up":1874,"down":3089,"flat":227,"up_ratio":1874/5190})
        self.assertEqual(result["rows"][-1]["code"],"899050")
        self.assertTrue(all(r["quality"]=="INDEX_TIME_ONLY" and r["quote_at"] is None for r in result["rows"]))

    def test_sina_breadth_rejects_ambiguous_or_invalid_batch(self):
        for invalid in ("","1,2,3,4","1,2,3,4,5","1,2,3,4,5,6,7","1,2,3,4,x,6",
                        "1,-2,3,4,5,6","0,0,0,4,5,6"):
            batch=self.sina_batch({"sh000001":"700,250,50","sz399001":invalid})
            with self.subTest(invalid=invalid), patch.object(f.p,"get",return_value=batch):
                with self.assertRaisesRegex(ValueError,"BREADTH_COUNTS_INVALID|BREADTH_EMPTY"):
                    f.sina_breadth(*f.sina_market_batch())

    def test_breadth_whole_source_fallback_and_independent_failure(self):
        raw,at=self.sina_batch({"sh000001":"762,1405,82,805,1464,91","sz399001":"1,2,3,4,5,6"})
        for bad in (raw+'\nvar hq_str_sz399001_zdp="1,2,3";',raw.replace("09:47:27","09:45:27",1)):
            rows=[dict(f12=sym[2:],f14=name,f104=40,f105=55,f106=5,f124=int(at.timestamp()))
                  for sym,name in f.BREADTH_MARKETS.items()]
            with patch.object(f.p,"get",return_value=(bad,at)), \
                 patch.object(f,"east_request",return_value=({"diff":rows},at)):
                result=f.market_breadth(f.wrapped(f.sina_market_batch))
                self.assertEqual(result["source"],"eastmoney")
                self.assertEqual(result["sh_sz"]["up"],80)
                rows[1]["f124"]-=180
                self.assertEqual(f.wrapped(lambda:f.market_breadth(f.wrapped(f.sina_market_batch)))["status"],"failed")

    def test_opening_supplement_diagnostic_does_not_replace_primary_or_final_result(self):
        slot,mn,flow,anchor=self.opening_case()
        original={"status":"UNVERIFIED","windows":{}}
        initial={"reason":"CUMULATIVE_SEMANTICS_UNVERIFIED"}
        row={"components":{"minute":{"data":mn}},"fund_flow_evidence":original,
             "fund_provider_selection":{"primary_diagnostics":initial},
             "metrics":{"volume_units_crosschecked":True},"core_gate":"CORE_VALID"}
        with patch.object(f.tencent_fund,"evidence",return_value={
                "status":"UNVERIFIED","reason":"ANCHOR_TIME_MISMATCH","anchor_matches":False}):
            f.supplement_opening_flow(row,slot,{"data":flow})
        selection=row["fund_provider_selection"]
        self.assertEqual(selection["tencent_opening_check"]["reason"],"ANCHOR_TIME_MISMATCH")
        self.assertIs(selection["primary_diagnostics"],initial)
        self.assertIs(row["fund_flow_evidence"],original)

    def test_sw2_breadth_deduplicates_and_isolates_missing_or_corrupt_rows(self):
        at=dt.datetime(2026,12,21,13,17,5,tzinfo=f.p.TZ)
        def board(code,name):
            return {"status":"ok","data":dict(board_code=code,name=name,quality="LIVE",
                    sw_level=2,price=100,volume=350,quote_at=at.isoformat())}
        board_map={"coverage":{"sw2_requested":3},"related":{
            "a":board("801737","电池"),"b":board("801737","电池"),"c":board("801731","电机Ⅱ"),
            "d":{"status":"PROXY_ONLY","data":{"sw_level":1}}}}
        battery=dict(code="pt01801737",name="电池",stock_type="BK-HY-2",zxj="100",volume="350",zgb="95/97")
        motor=dict(battery,code="pt01801731",name="电机",zgb="24/26")
        def parse(rows):
            return f.board_breadth({"status":"ok","data":(rows,at),"elapsed_ms":30},board_map)
        valid=parse([battery,motor,dict(motor,code="pt01801055",name="工业金属")])
        self.assertEqual(set(valid["boards"]),{"801737","801731"})
        self.assertEqual(valid["boards"]["801731"]["up_ratio"],24/26)
        for bad in ([],[motor,motor],[dict(motor,stock_type="BK-HY-1")],[dict(motor,name="元件")],
                    [dict(motor,zgb="0/0")],[dict(motor,zgb="27/26")],[dict(motor,zgb="24")],
                    [dict(motor,volume="nan")]):
            result=parse([battery,*bad])
            self.assertEqual(result["status"],"partial")
            self.assertEqual(set(result["boards"]),{"801737"})
            self.assertIn("801731",result["errors"])
        with patch.object(f.p,"get",side_effect=RuntimeError("HTTP_FAILED:HTTPError:502")):
            result=f.board_breadth(f.fetch_board_rank(),board_map)
        self.assertIn("502",result["error"])
        self.assertEqual(result["boards"],{})
        self.assertEqual(result["requested"],3)


class FundRecoveryTests(unittest.TestCase):
    def test_flow_counts_actual_http_attempts_across_both_layers(self):
        for code,expected in ((502,2),(None,2),(401,1),(403,1),(429,1)):
            error=TimeoutError() if code is None else HTTPError("mock",code,"error",{},None)
            with (self.subTest(code=code),
                  patch.object(f.p.urllib.request,"urlopen",side_effect=error) as request,
                  patch.object(f.p.time,"sleep") as sleep):
                with self.assertRaisesRegex(ValueError,"FLOW_ENDPOINTS_UNAVAILABLE"):
                    f.p.eastmoney_flow("sh600105")
                self.assertEqual(request.call_count,expected)
                self.assertEqual(sleep.call_count,expected-1)

    def test_flow_data_and_network_failures_share_one_retry(self):
        from unittest.mock import MagicMock
        response=MagicMock()
        response.__enter__.return_value.read.return_value=b'{"rc":0,"data":{"code":"600105","klines":[]}}'
        for errors in ([response,TimeoutError()],[TimeoutError(),response]):
            with (patch.object(f.p.urllib.request,"urlopen",side_effect=errors) as request,
                  patch.object(f.p.time,"sleep")):
                with self.assertRaisesRegex(ValueError,"FLOW_ENDPOINTS_UNAVAILABLE") as failure:
                    f.p.eastmoney_flow("sh600105")
                self.assertIn("FLOW_EMPTY",str(failure.exception))
                self.assertIn("TimeoutError",str(failure.exception))
                self.assertEqual(request.call_count,2)

    def test_only_admitted_eastmoney_endpoint_retries(self):
        received=dt.datetime(2026,11,30,14,46,15,tzinfo=f.p.TZ)
        good={"quality":"LIVE","missing_minutes":[],"points":[1]}
        with patch.object(f.p,"fetch_eastmoney_flow",return_value=("payload",received)) as fetch, \
             patch.object(f.p,"parse_eastmoney_flow",side_effect=[ValueError("FLOW_EMPTY"),good.copy()]), \
             patch.object(f.p.time,"sleep"):
            self.assertEqual(f.p.eastmoney_flow("sh600105")["endpoint"],"push2")
            self.assertEqual([x.args for x in fetch.call_args_list],[("sh600105",),("sh600105",)])
        with patch.object(f.p,"fetch_eastmoney_flow",side_effect=[RuntimeError("HTTP_FAILED:URLError"),("payload",received)]) as fetch, \
             patch.object(f.p,"parse_eastmoney_flow",return_value=good.copy()), patch.object(f.p.time,"sleep"):
            self.assertEqual(f.p.eastmoney_flow("sh600105")["endpoint"],"push2")
            self.assertEqual([x.args for x in fetch.call_args_list],[("sh600105",),("sh600105",)])
        with patch.object(f.p,"fetch_eastmoney_flow",side_effect=RuntimeError("HTTP_FAILED:HTTPError:429")) as fetch, \
             self.assertRaisesRegex(ValueError,"FLOW_ENDPOINTS_UNAVAILABLE"):
            f.p.eastmoney_flow("sh600105")
        self.assertEqual(fetch.call_count,1)

    def test_single_anchor_real_field_mapping_and_identity(self):
        received=dt.datetime(2026,11,30,14,46,13,tzinfo=f.p.TZ)
        # Real public 14:46 sample from probe run 46368673286.
        raw={"f57":"600105","f86":1796021172,"f48":2955831291.0,"f137":147728960.0,
             "f140":72582528.0,"f143":75146432.0,"f146":-3253296.0,"f149":-144429520.0}
        with patch.object(f,"east_request",return_value=(raw,received)):
            x=f.single_flow_anchor("sh600105")
            self.assertEqual(x["main_net"],147728960)
            self.assertEqual(x["quote_at"],"2026-11-30T14:46:12+08:00")
            self.assertEqual(x["source"],"eastmoney_stock_get")
            with self.assertRaisesRegex(ValueError,"FLOW_ANCHOR_IDENTITY"):
                f.single_flow_anchor("sh601899")

    def test_missing_batch_fallback_only_for_aligned_stocks(self):
        now=dt.datetime(2026,11,30,14,46,20,tzinfo=f.p.TZ)
        stamp="2026-11-30T14:46:00+08:00"
        def row(end):
            return {"components":{k:{"data":{"source":"eastmoney" if k=="fund_flow" else "tencent","quality":"LIVE","last_minute_at":end}} for k in ("minute","fund_flow")}}
        rows={"sh600105":row(stamp),"sz000698":row("2026-11-30T14:43:00+08:00")}
        anchor={"quality":"LIVE","quote_at":"2026-11-30T14:46:12+08:00"}
        with patch.object(f,"live_flow_anchors",side_effect=RuntimeError("HTTP_FAILED:URLError")), \
             patch.object(f,"single_flow_anchor",return_value=anchor) as fallback, patch.object(f.p,"now",return_value=now):
            self.assertEqual(f.resolve_flow_anchors(rows),{"sh600105":anchor})
            fallback.assert_called_once_with("sh600105")


class CompletedDailySuspensionTests(unittest.TestCase):
    def setUp(self):
        self.sessions=tuple(dt.date(2026,10,1)+dt.timedelta(days=i) for i in range(65)
                            if (dt.date(2026,10,1)+dt.timedelta(days=i)).weekday()<5)
        end=self.sessions.index(dt.date(2026,12,1))
        self.bars=[{"date":d.isoformat(),"close":4.37,"volume_raw":100} for d in self.sessions[end-29:end+1]]
        self.row={"components":{"daily":{"data":{"bars":self.bars}},
                  "tencent_quote":{"data":{"quality":"LIVE","symbol":"sz000698",
                       "quote_at":"2026-12-03T09:38:06+08:00","prev_close":4.37,"price":4.63}},
                  "minute":{"data":{"quality":"LIVE","points":[1],"missing_minutes":[]}}}}
        self.event={"code":"000698","scope":"FULL_SESSION","start_date":"2026-12-02",
                    "end_date":"2026-12-02","resume_date":"2026-12-03",
                    "source":"official_announcement","published_date":"2026-12-02",
                    "source_url":"https://static.cninfo.com.cn/finalpage/2026-12-02/1225701091.PDF"}

    def gate(self,events):
        return f.stock_gate(self.row,"2026-12-02","sz000698",self.sessions,events)

    def test_verified_resume_and_unverified_gap(self):
        self.assertEqual(self.gate([]),"DAILY_UNAVAILABLE")
        self.assertEqual(self.row["daily_gap_validation"]["status"],"UNVERIFIED_SUSPENSION")
        self.assertEqual(self.gate([self.event]),"CORE_VALID")
        self.assertEqual(self.row["daily_gap_validation"]["missing_market_sessions"],["2026-12-02"])
        self.assertEqual(self.row["daily_gap_validation"]["latest_completed_stock_date"],"2026-12-01")
        self.assertEqual(self.gate([]),"DAILY_UNAVAILABLE")
        self.assertEqual(self.gate([self.event,{**self.event,"resume_date":"2026-12-04"}]),"DAILY_UNAVAILABLE")
        self.assertEqual(self.row["daily_gap_validation"]["status"],"CONFLICTING_SUSPENSION_EVIDENCE")

    def test_wrong_scope_symbol_dates_and_close(self):
        for changes in ({"code":"000699"},{"scope":"INTRADAY"},{"end_date":"2026-12-01"},
                        {"resume_date":"2026-12-04"},{"source":"unknown"},{"published_date":"2026-12-03"}):
            self.assertEqual(self.gate([{**self.event,**changes}]),"DAILY_UNAVAILABLE")
        self.row["components"]["tencent_quote"]["data"]["prev_close"]=4.38
        self.assertEqual(self.gate([self.event]),"DAILY_UNAVAILABLE")

    def test_core_boundaries_unchanged(self):
        self.row["components"]["minute"]["data"]["missing_minutes"]=["0934"]
        self.assertEqual(self.gate([self.event]),"MINUTE_UNAVAILABLE")
        self.row["components"]["minute"]["data"]["missing_minutes"]=[]
        self.bars.pop(0)
        self.assertEqual(self.gate([self.event]),"DAILY_UNAVAILABLE")
        self.row["components"]["tencent_quote"]["data"]["quality"]="SUSPENDED"
        self.assertEqual(self.gate([self.event]),"SUSPENDED")

    def test_consecutive_suspension_and_provider_types(self):
        self.bars.pop()
        self.bars.insert(0,{"date":self.sessions[self.sessions.index(dt.date.fromisoformat(self.bars[0]["date"]))-1].isoformat(),
                            "close":4.37,"volume_raw":100})
        e={**self.event,"start_date":"2026-12-01","published_date":"2026-12-01",
           "source":"eastmoney_akshare_stock_tfp_em","duration_label":"连续停牌",
           "queried_at":"2026-12-03T09:38:10+08:00"}
        self.assertEqual(self.gate([e]),"CORE_VALID")
        self.assertEqual(self.row["daily_gap_validation"]["missing_market_sessions"],["2026-12-01","2026-12-02"])
        self.assertEqual(self.gate([{**e,"duration_label":"盘中停牌"}]),"DAILY_UNAVAILABLE")
        self.assertEqual(self.gate([{**e,"duration_label":"停牌一天"}]),"DAILY_UNAVAILABLE")

    def test_provider_timeout_fails_closed(self):
        import subprocess
        with patch.object(f.suspension.subprocess,"run",side_effect=subprocess.TimeoutExpired("probe",8)):
            self.assertEqual(f.suspension.provider_events(["sz000698"],"2026-12-02"),[])

    def test_replay_real_20261203_completed_daily_gap(self):
        # Frozen public facts from the 09:37 production snapshot, not later prices.
        # Calendar fixture covers the actual observed consecutive exchange sessions.
        import json
        from pathlib import Path
        bars=json.loads("[{\"date\":\"2026-10-21\",\"close\":3.51,\"volume_raw\":23632},{\"date\":\"2026-10-22\",\"close\":3.45,\"volume_raw\":30542},{\"date\":\"2026-10-23\",\"close\":3.45,\"volume_raw\":37680},{\"date\":\"2026-10-26\",\"close\":3.58,\"volume_raw\":55667},{\"date\":\"2026-10-27\",\"close\":3.47,\"volume_raw\":54021},{\"date\":\"2026-10-28\",\"close\":3.43,\"volume_raw\":33705},{\"date\":\"2026-10-29\",\"close\":3.41,\"volume_raw\":29123},{\"date\":\"2026-10-30\",\"close\":3.42,\"volume_raw\":46372},{\"date\":\"2026-11-02\",\"close\":3.41,\"volume_raw\":48752},{\"date\":\"2026-11-03\",\"close\":3.46,\"volume_raw\":44461},{\"date\":\"2026-11-04\",\"close\":3.52,\"volume_raw\":34926},{\"date\":\"2026-11-05\",\"close\":3.55,\"volume_raw\":26132},{\"date\":\"2026-11-06\",\"close\":3.62,\"volume_raw\":44932},{\"date\":\"2026-11-09\",\"close\":3.67,\"volume_raw\":54564},{\"date\":\"2026-11-10\",\"close\":3.7,\"volume_raw\":36448},{\"date\":\"2026-11-11\",\"close\":3.76,\"volume_raw\":54049},{\"date\":\"2026-11-12\",\"close\":3.72,\"volume_raw\":55245},{\"date\":\"2026-11-13\",\"close\":3.69,\"volume_raw\":32691},{\"date\":\"2026-11-16\",\"close\":3.71,\"volume_raw\":64021},{\"date\":\"2026-11-17\",\"close\":3.65,\"volume_raw\":68982},{\"date\":\"2026-11-18\",\"close\":3.57,\"volume_raw\":60377},{\"date\":\"2026-11-19\",\"close\":3.57,\"volume_raw\":45978},{\"date\":\"2026-11-20\",\"close\":3.57,\"volume_raw\":53154},{\"date\":\"2026-11-23\",\"close\":3.67,\"volume_raw\":105014},{\"date\":\"2026-11-24\",\"close\":3.82,\"volume_raw\":163507},{\"date\":\"2026-11-25\",\"close\":3.95,\"volume_raw\":240383},{\"date\":\"2026-11-26\",\"close\":4.21,\"volume_raw\":288472},{\"date\":\"2026-11-27\",\"close\":4.32,\"volume_raw\":347318},{\"date\":\"2026-11-30\",\"close\":4.53,\"volume_raw\":252119},{\"date\":\"2026-12-01\",\"close\":4.37,\"volume_raw\":310935}]")
        self.row["components"]["daily"]["data"]["bars"]=bars
        self.row["components"]["tencent_quote"]["data"]=json.loads("{\"quality\":\"LIVE\",\"symbol\":\"sz000698\",\"quote_at\":\"2026-12-03T09:38:06+08:00\",\"prev_close\":4.37,\"price\":4.63}")
        self.sessions=tuple(dt.date.fromisoformat(d) for d in
                            [b["date"] for b in bars]+["2026-12-02","2026-12-03"])
        evidence=f.suspension.official_events(Path(f.ROOT)/"research/intraday_suspension_evidence.json")
        self.assertEqual(self.gate([]),"DAILY_UNAVAILABLE")
        self.assertEqual(self.gate(evidence),"CORE_VALID")
        self.assertEqual(self.row["daily_gap_validation"]["evidence"]["announcement_id"],"2026-048")
        self.assertEqual(len(self.row["components"]["daily"]["data"]["bars"]),30)


class MinuteFallbackTests(unittest.TestCase):
    sym="sz000001"
    at=dt.datetime(2026,12,16,9,37,30,tzinfo=f.p.TZ)
    failure={"status":"failed","error":"HTTP_FAILED:HTTPError:501,HTTPError:501"}

    def setUp(self):
        self.day={"date":"20261216","data":[f"093{i} 10 {100*(i+1)} {100000*(i+1)}" for i in range(8)]}
        self.east={"code":"000001","market":0,"trends":[
            f"2026-12-16 09:3{i},10,10,10,10,100,100000.00,10" for i in range(8)]}
        self.q={"source":"tencent","quality":"LIVE","quote_at":self.at.isoformat(),
                "volume_raw":"850","amount_raw":"85","low":9.9,"high":10.1}
        self.cs={"tencent_quote":{"data":self.q},"minute":self.failure,
                 "day_sessions":{"status":"ok","data":([self.day],self.at)},
                 "daily":{"data":{"bars":[{"date":"2026-12-15","volume_raw":1000}]*30}}}

    def gate(self,row):
        return f.stock_gate(row,"2026-12-15")

    def test_primary_wins_and_raw_sessions_never_published(self):
        primary={"data":f.p.minute_block(self.day,self.at,"tencent")}
        with patch.object(f.p,"day_minute") as day,patch.object(f,"east_minute") as east:
            row=f.aligned_components(self.sym,{**self.cs,"minute":primary})
        day.assert_not_called()
        east.assert_not_called()
        self.assertIs(row["components"]["minute"],primary)
        self.assertNotIn("day_sessions",row["components"])
        self.assertNotIn("minute_provider_selection",row)

    def test_day_uses_same_response_and_excludes_today_from_history(self):
        block=self.cs["day_sessions"]["data"][0]
        block.extend({**self.day,"date":d} for d in ("20261211","20261214","20261215"))
        with patch.object(f.p,"get") as network:
            row=f.aligned_components(self.sym,self.cs)
        network.assert_not_called()
        self.assertEqual(self.gate(row),"CORE_VALID")
        self.assertEqual(row["minute_provider_selection"]["selected"],"day/query")
        self.assertEqual(row["minute_provider_selection"]["rejected"]["minute/query"],self.failure["error"])
        self.assertEqual(len(f.data(row["components"],"same_time_history")["sessions"]),3)
        self.assertEqual(row["metrics"]["window_volume_lots"],{"5":500,"15":None})
        self.assertEqual(row["metrics"]["vwap_candidate"],10)

    def test_day_and_history_fail_independently(self):
        with patch.object(f,"east_minute") as east:
            row=f.aligned_components(self.sym,self.cs)
        east.assert_not_called()
        self.assertEqual(self.gate(row),"CORE_VALID")
        self.assertEqual(row["components"]["same_time_history"]["status"],"failed")

    def test_east_uses_whole_series_and_excludes_unfinished_tail(self):
        self.day["data"].pop(4)
        self.east["trends"].append("2026-12-16 09:38,10,10,10,10,50,50000,10")
        with patch.object(f,"east_request",return_value=(self.east,self.at)) as req:
            row=f.aligned_components(self.sym,self.cs)
        self.assertEqual(req.call_args.args[1]["secid"],"0.000001")
        self.assertEqual(self.gate(row),"CORE_VALID")
        minute=f.data(row["components"],"minute")
        self.assertEqual(minute["source"],"eastmoney")
        self.assertEqual(minute["excluded_future_times"],["0938"])
        self.assertEqual(len(minute["points"]),8)
        self.assertEqual(minute["points"][-1]["cumulative_amount_raw"],800000)
        self.assertEqual(row["metrics"]["window_volume_lots"]["5"],500)

    def test_no_splicing_on_gaps_wrong_identity_invalid_units_or_date(self):
        self.day["data"].pop(3)
        lines=self.east["trends"]
        for override in ({"market":1},{"code":"000002"},{"trends":lines[1:]},
                         {"trends":lines[:5]+lines[6:]},{"trends":lines[::-1]},
                         {"trends":[s.replace("100000.00","1000") for s in lines]},
                         {"trends":[s.replace("100000.00","NaN") for s in lines]},
                         {"trends":[lines[0].replace("12-16","12-15")]+lines[1:]},
                         {"trends":lines[:-1]}):
            with self.subTest(case=override),patch.object(f,"east_request",return_value=({**self.east,**override},self.at)):
                row=f.aligned_components(self.sym,dict(self.cs))
                self.assertEqual(self.gate(row),"MINUTE_UNAVAILABLE")
                self.assertIsNone(row["minute_provider_selection"]["selected"])
                self.assertIsNone(row["metrics"]["vwap_candidate"])

    def test_no_old_or_duplicate_day_no_fake_action_on_outage(self):
        for block in ([{**self.day,"date":"20261215"}],[self.day,self.day]):
            cs={**self.cs,"day_sessions":{"data":(block,self.at)}}
            with patch.object(f,"east_minute",side_effect=RuntimeError("HTTP_FAILED:HTTPError:502")):
                row=f.aligned_components(self.sym,cs)
            self.assertEqual(self.gate(row),"MINUTE_UNAVAILABLE")
            self.assertEqual(len(row["minute_provider_selection"]["rejected"]),3)

    def test_bad_intermediate_amount_or_quote_alignment_cannot_pass(self):
        self.day["data"][2]="0932 10 300 395000"
        self.east["trends"][2]=self.east["trends"][2].replace("100000.00","1000000")
        with patch.object(f,"east_request",return_value=(self.east,self.at)):
            row=f.aligned_components(self.sym,self.cs)
        self.assertEqual(self.gate(row),"MINUTE_UNAVAILABLE")
        self.assertIn("MINUTE_PRICE_BOUND_FAILED",row["minute_provider_selection"]["rejected"]["day/query"])

    def test_one_quote_refresh_across_sources_and_no_backup_without_live_quote(self):
        self.q["quote_at"]=self.at.replace(minute=36).isoformat()
        with patch.object(f.p,"quote",return_value=self.q) as refresh,patch.object(f,"east_request",return_value=(self.east,self.at)):
            row=f.aligned_components(self.sym,dict(self.cs))
        refresh.assert_called_once_with("tencent",self.sym)
        self.assertEqual(self.gate(row),"MINUTE_UNAVAILABLE")
        self.q["quality"]="SUSPENDED"
        with patch.object(f,"east_minute") as east:
            self.assertEqual(self.gate(f.aligned_components(self.sym,self.cs)),"SUSPENDED")
        east.assert_not_called()

    def test_collect_uses_one_day_request_and_retains_independent_fund_failure(self):
        with (patch.object(f.p,"quote",return_value=self.q),
              patch.object(f.p,"daily",return_value=self.cs["daily"]["data"]),
              patch.object(f.p,"minute",side_effect=RuntimeError(self.failure["error"])),
              patch.object(f.p,"fetch_day_sessions",return_value=([self.day],self.at)) as days,
              patch.object(f.tencent_fund,"fetch",side_effect=ValueError("UNAVAILABLE")),
              patch.object(f,"locked_flow",side_effect=ValueError("UNAVAILABLE")),
              patch.object(f,"east_minute") as east):
            row=f.collect([self.sym])[self.sym]
        days.assert_called_once_with(self.sym)
        east.assert_not_called()
        self.assertEqual(self.gate(row),"CORE_VALID")
        self.assertEqual(row["components"]["fund_flow"]["status"],"failed")
        self.assertEqual(row["components"]["minute"]["data"]["endpoint"],"day/query")
        f.json.dumps(row,allow_nan=False)

    def test_partial_primary_remains_ineligible_when_backups_fail(self):
        self.day["data"].pop(2)
        partial=f.p.minute_block(self.day,self.at,"tencent")
        self.cs["minute"]={"status":"ok","data":partial}
        with patch.object(f,"east_minute",side_effect=ValueError("UNAVAILABLE")):
            row=f.aligned_components(self.sym,self.cs)
        self.assertEqual(self.gate(row),"MINUTE_UNAVAILABLE")
        self.assertIs(f.data(row["components"],"minute"),partial)
        self.assertEqual(partial["missing_minutes"],["0932"])


class MarketSourceTests(unittest.TestCase):
    at=dt.datetime(2026,12,29,9,47,29,tzinfo=f.p.TZ)

    def setUp(self):
        self.addCleanup(f.session_calendar.cache_clear)
        f.session_calendar.cache_clear()

    def market(self):
        batch=f.wrapped(f.sina_market_batch)
        return f.market_indexes(batch), f.wrapped(lambda:f.market_breadth(batch))

    def tencent(self,symbol):
        fields=["0"]*40
        fields[1:5]=[f.INDEXES[symbol],symbol[2:],"101","100"]
        fields[30]="20261229094727"
        fields[36:38]=["100","10000"]
        return 'v_'+symbol+'="'+'~'.join(fields)+'";'

    def test_one_sina_batch_includes_indices_and_counts(self):
        raw,at=AuxiliaryEvidenceTests.sina_batch({sym:"3,2,1" for sym in f.INDEXES})
        with patch.object(f.p,"get",return_value=(raw,at)) as get, patch.object(f,"east_request") as east:
            indexes,breadth=self.market()
        get.assert_called_once()
        names=get.call_args.args[0].split("=")[1].split(",")
        self.assertCountEqual(names,[*f.INDEXES,"bj899050",*(s+"_zdp" for s in f.BREADTH_MARKETS)])
        self.assertEqual([x["data"]["source"] for x in indexes.values()],["sina"]*3)
        self.assertEqual(breadth["data"]["source"],"sina")
        east.assert_not_called()

    def test_only_failed_indices_use_tencent_and_never_date_sina_counts(self):
        raw,at=AuxiliaryEvidenceTests.sina_batch({"sh000001":"3,2,1","sz399001":"3,2,1"})
        bad=raw.replace("09:47:27","09:40:27",1)
        backup=self.tencent("sh000001")+self.tencent("sz399006").replace("创业板指","错名")
        with patch.object(f.p,"get",side_effect=[(bad,at),(backup,at)]) as get, \
             patch.object(f,"east_request",side_effect=TimeoutError()):
            indexes,breadth=self.market()
        self.assertEqual(get.call_args.args[0],"https://qt.gtimg.cn/q=sh000001,sz399006")
        self.assertEqual(indexes["sh000001"]["data"]["source"],"tencent")
        self.assertEqual(indexes["sz399001"]["data"]["source"],"sina")
        self.assertEqual(indexes["sz399006"]["status"],"failed")
        self.assertEqual(breadth["status"],"failed")

    def test_bad_counts_do_not_repeat_indices_and_batch_failure_is_isolated(self):
        raw,at=AuxiliaryEvidenceTests.sina_batch({sym:"bad" for sym in f.INDEXES})
        with patch.object(f.p,"get",return_value=(raw,at)) as get,patch.object(f,"east_breadth",return_value={"source":"eastmoney"}):
            indexes,breadth=self.market()
            get.assert_called_once()
            self.assertTrue(all(r["status"]=="ok" for r in indexes.values()))
            self.assertEqual(breadth["data"]["source"],"eastmoney")
        raw="".join(self.tencent(k) for k in f.INDEXES)
        for bad in (raw+raw,raw.replace("094727","094327")):
            with patch.object(f.p,"get",side_effect=[TimeoutError(),(bad,at)]) as get, \
                 patch.object(f,"east_breadth",return_value={"source":"eastmoney"}):
                indexes,breadth=self.market()
                self.assertEqual(get.call_count,2)
                self.assertTrue(all(r["status"]=="failed" for r in indexes.values()))
                self.assertEqual(breadth["data"]["source"],"eastmoney")

    def month(self,url,**kwargs):
        import calendar
        year,month=map(int,url.split("=")[-1].split("-"))
        days=[dt.date(year,month,n+1) for n in range(calendar.monthrange(year,month)[1])]
        rows=[dict(jyrq=str(d),jybz=str(int(d.weekday()<5 and str(d)!="2027-01-01"))) for d in days]
        return f.json.dumps({"data":rows}),self.at

    def test_szse_cross_year_calendar_reused_and_holiday_not_counted(self):
        day=dt.datetime(2027,1,4,9,37,2,tzinfo=f.p.TZ)
        with patch.object(f.p,"sina_sessions",side_effect=TimeoutError()) as primary, \
             patch.object(f.p,"get",side_effect=self.month) as get:
            self.assertIsNotNone(f.planned_slot(day))
            self.assertEqual(f.previous_session(day.date()),"2026-12-31")
            self.assertEqual(f.session_calendar(day.date())[1],"szse")
            primary.assert_called_once()
            self.assertEqual(get.call_count,3)
            self.assertIsNone(f.planned_slot(day.replace(day=1)))

    def test_szse_missing_duplicate_and_weekend_rejected(self):
        for mode in ("missing","duplicate","weekend","bad_flag"):
            raw=f.json.loads(self.month("month=2027-01")[0])
            rows=raw["data"]
            if mode=="missing": rows.pop()
            if mode=="duplicate": rows[4]=rows[3]
            if mode=="weekend": rows[1]["jybz"]="1"
            if mode=="bad_flag": rows[3]["jybz"]=""
            with self.subTest(mode=mode),patch.object(f.p,"get",return_value=(f.json.dumps(raw),self.at)):
                with self.assertRaises(ValueError):
                    f.p._szse_month(dt.date(2027,1,1))

    def board_case(self,volume=90):
        names={"801055":"工业金属","801992":"航运港口"}
        board={"coverage":{"sw2_requested":2},"related":{
            k:{"status":"ok","data":dict(board_code=k,sw_level=2,name=v,volume=100,price=22,
                quality="LIVE",quote_at=self.at.isoformat())} for k,v in names.items()}}
        def sample(n,second=0):
            rows=[dict(code="pt01"+k,stock_type="BK-HY-2",name=v,zgb="2/4",volume=100 if k=="801055" else n,zxj=22)
                  for k,v in names.items()]
            return {"status":"ok","elapsed_ms":13,"data":(rows,self.at+dt.timedelta(seconds=second))}
        return board,sample(volume),sample

    def test_rank_auxiliary_requires_both_inclusive_limits_and_preserves_exact_flag(self):
        board,_,sample=self.board_case()
        board["related"]["801992"]["data"]["volume"]=100000
        for price,volume,expected in (
                (22,100000,"EXACT"),(22.022,100100,"ASYNC_AUXILIARY"),
                (21.978,99900,"ASYNC_AUXILIARY"),(22.01,99999,"ASYNC_AUXILIARY"),
                (22.023,100000,"EXCLUDED"),(22,99899,"EXCLUDED"),(22,100101,"EXCLUDED")):
            with self.subTest(price=price,volume=volume):
                response=sample(volume)
                response["data"][0][1]["zxj"]=price
                result=f.board_breadth(response,board)
                f.grade_board_breadth(result,board["related"],self.at)
                row=result["boards"]["801992"]
                self.assertEqual(row["evidence_status"],expected)
                self.assertEqual(row["index_match"],expected=="EXACT")
                self.assertEqual(row["volume_delta"],volume-100000)
                self.assertIsNone(result["quote_at"])

    def test_rank_grades_use_finish_time_and_independent_per_board_timestamps(self):
        board,_,sample=self.board_case()
        for index_age,rank_age,expected in ((60,60,"ASYNC_AUXILIARY"),(61,1,"EXCLUDED"),
                (1,61,"EXCLUDED"),(1,-1,"EXCLUDED"),(-1,1,"EXCLUDED")):
            with self.subTest(index_age=index_age,rank_age=rank_age):
                end=self.at+dt.timedelta(seconds=index_age)
                response=sample(100,index_age-rank_age)
                response["data"][0][1]["zxj"]=22.01
                result=f.board_breadth(response,board)
                f.grade_board_breadth(result,board["related"],end)
                self.assertEqual(result["boards"]["801992"]["evidence_status"],expected)
                exact="EXACT" if expected=="ASYNC_AUXILIARY" else "EXCLUDED"
                self.assertEqual(result["boards"]["801055"]["evidence_status"],exact)

    def test_rank_recovers_only_lagging_rows_and_preserves_unknown_timestamp(self):
        board,first,sample=self.board_case()
        second=sample(100,1)
        for r in second["data"][0]: r["zgb"]="3/4"
        with patch.object(f.p,"now",return_value=self.at),patch.object(f,"fetch_board_rank",return_value=second) as get:
            result=f.aligned_board_breadth(first,board)
            get.assert_called_once_with(recheck=True)
        self.assertEqual(result["recheck"]["recovered"],["801992"])
        self.assertIsNone(result["quote_at"])
        self.assertEqual(result["boards"]["801055"]["up"],2)
        self.assertEqual(result["boards"]["801992"]["up"],3)
        self.assertEqual(result["boards"]["801992"]["rank_received_at"],second["data"][1].isoformat())
        f.grade_board_breadth(result,board["related"],self.at+dt.timedelta(seconds=1))
        self.assertEqual(result["boards"]["801992"]["evidence_status"],"EXACT")

    def test_failed_recheck_keeps_only_eligible_first_read_as_auxiliary(self):
        board,_,sample=self.board_case()
        board["related"]["801992"]["data"]["volume"]=100000
        failure={"elapsed_ms":2000,"status":"failed","error":"timeout"}
        with patch.object(f.p,"now",return_value=self.at),patch.object(f,"fetch_board_rank",return_value=failure) as get:
            result=f.aligned_board_breadth(sample(99980),board)
        get.assert_called_once_with(recheck=True)
        f.grade_board_breadth(result,board["related"],self.at+dt.timedelta(seconds=2))
        self.assertEqual(result["recheck"]["recovered"],[])
        self.assertFalse(result["boards"]["801992"]["index_match"])
        self.assertEqual(result["boards"]["801992"]["evidence_status"],"ASYNC_AUXILIARY")
        self.assertEqual(result["boards"]["801055"]["evidence_status"],"EXACT")

    def test_no_relaxed_match_or_extra_retry_for_newer_unmatched_or_expired_quotes(self):
        board,first,sample=self.board_case()
        price=sample(100,1)
        price["data"][0][1]["zxj"]=22.01
        for second in (sample(99,1),sample(100,61),price,{"elapsed_ms":2,"status":"failed","error":"timeout"}):
            with patch.object(f.p,"now",return_value=self.at),patch.object(f,"fetch_board_rank",return_value=second) as get:
                result=f.aligned_board_breadth(first,board)
                get.assert_called_once()
                self.assertFalse(result["boards"]["801992"]["index_match"])
                self.assertTrue(result["boards"]["801055"]["index_match"])
        with patch.object(f.p,"now",return_value=self.at),patch.object(f,"fetch_board_rank") as get:
            for volume in (100,101):
                f.aligned_board_breadth(sample(volume),board)
            with patch.object(f.p,"now",return_value=self.at+dt.timedelta(seconds=61)):
                f.aligned_board_breadth(first,board)
            get.assert_not_called()


class DailyAndSameTimeTests(unittest.TestCase):
    def setUp(self):
        self.sym="sh601899"
        self.at=dt.datetime(2026,12,29,10,37,30,tzinfo=f.p.TZ)
        self.slot=self.at.replace(second=0)
        self.enterContext(patch.object(f.p,"now",return_value=self.at))
        self.days=[self.at.date()-dt.timedelta(days=n) for n in range(60,0,-1)
                   if (self.at.date()-dt.timedelta(days=n)).weekday()<5]
        self.expected=str(self.days[-1])
        self.raw=[[str(d),10,10,10.1,9.9,100000] for d in self.days]
        quote={"source":"tencent","quality":"LIVE","symbol":self.sym,"prev_close":10,
               "quote_at":self.at.isoformat(),"volume_raw":"850","amount_raw":"85","low":9.9,"high":10.1}
        minute={"quality":"LIVE","last_minute_at":self.slot.isoformat(),"points":[
            {"time":"1037","price":10,"cumulative_volume_raw":800,"cumulative_amount_raw":800000}]}
        self.cs={"tencent_quote":{"data":quote},"minute":{"data":minute},"daily":{"status":"failed","error":"bad"},
                 "same_time_history":{"status":"failed","error":"HISTORY_INSUFFICIENT"}}
        self.row={"components":self.cs,"core_gate":"DAILY_UNAVAILABLE"}
        self.ak=self.enterContext(patch.object(f.p,"_akshare",return_value=self.raw))

    def restore(self):
        f.restore_daily(self.sym,self.row,self.expected,self.days)

    def gate_with_trailing_gap(self,events):
        bars=[{"date":str(d),"close":10,"volume_raw":1000} for d in self.days[-31:-1]]
        self.cs["daily"]={"status":"ok","data":{"bars":bars}}
        self.row["core_gate"]=f.stock_gate(self.row,self.expected,self.sym,self.days+[self.at.date()],events)
        self.assertEqual(self.row["core_gate"],"DAILY_UNAVAILABLE")

    def test_conflicting_suspension_blocks_daily_fallback(self):
        event={"code":self.sym[2:],"scope":"FULL_SESSION","source":"official_announcement",
               "start_date":self.expected,"end_date":self.expected,"resume_date":"2026-12-30",
               "published_date":self.expected,"source_url":"https://www.sse.com.cn/example.pdf"}
        self.gate_with_trailing_gap([event])
        self.assertEqual(self.row["daily_gap_validation"]["status"],"CONFLICTING_SUSPENSION_EVIDENCE")
        self.assertEqual(self.row["daily_gap_validation"]["conflicting_evidence"],[event])
        before=deepcopy(self.row)
        self.restore()
        self.ak.assert_not_called()
        self.assertEqual(self.row,before)

    def test_unverified_gap_can_still_use_complete_daily_fallback(self):
        self.gate_with_trailing_gap([])
        self.assertEqual(self.row["daily_gap_validation"]["status"],"UNVERIFIED_SUSPENSION")
        self.restore()
        self.ak.assert_called_once()
        self.assertEqual(self.row["core_gate"],"CORE_VALID")
        self.assertEqual(f.data(self.cs,"daily")["source"],"sina")

    def test_sina_qfq_converts_shares_to_lots_and_leaves_valid_primary_alone(self):
        self.restore()
        self.assertEqual(self.row["core_gate"],"CORE_VALID")
        daily=f.data(self.cs,"daily")
        self.assertEqual((daily["adjustment"],daily["source"],len(daily["bars"])),("qfq","sina",30))
        self.assertEqual(daily["bars"][-1]["volume_raw"],1000)
        self.restore()
        self.ak.assert_called_once()
        self.assertIn("adjust='qfq'",self.ak.call_args.args[0])

    def test_invalid_daily_backup_never_upgrades_core(self):
        for rows in (self.raw[:-1],self.raw[-29:],self.raw+[self.raw[-1]],
                     self.raw[:-1]+[[self.expected,10,10.05,10.1,9.9,100000]],
                     self.raw[:-1]+[[self.expected,10,10,9,11,100000]]):
            self.ak.return_value=rows
            self.restore()
            self.assertEqual(self.row["core_gate"],"DAILY_UNAVAILABLE")
            self.assertEqual(self.cs["daily"]["error"],"bad")
        self.ak.side_effect=TimeoutError("private")
        self.restore()
        self.assertEqual(self.row["daily_fallback"]["error"],"TimeoutError")

    def prior(self):
        self.restore()
        earlier=self.slot-dt.timedelta(minutes=59)
        labels=f.p.completed_minute_labels(self.slot.replace(hour=15,minute=1))
        points=[{"time":t,"volume_raw":(i+1)*1000/240,"price":10} for i,t in enumerate(labels)]
        history={"source":"tencent","received_at":earlier.isoformat(),
                 "sessions":[{"date":str(d),"points":points} for d in self.days[-4:]]}
        old={"core_gate":"CORE_VALID","components":{"tencent_quote":self.cs["tencent_quote"],
             "same_time_history":{"status":"ok","data":history}}}
        return {"trade_date":str(self.at.date()),"expected_baseline_date":self.expected,"run_id":"prior",
                "finished_at":earlier.isoformat(),"stocks":{self.sym:old}}

    def test_prior_completed_samples_are_rechecked_at_current_minute(self):
        prior=self.prior()
        f.restore_same_time(self.sym,self.row,prior,self.slot,self.expected)
        self.assertEqual(self.row["metrics"]["same_time_sample_count"],4)
        self.assertAlmostEqual(self.row["metrics"]["same_time_volume_ratio"],800/(67*1000/240))
        self.assertEqual(f.data(self.cs,"same_time_history")["cached_from_run"],"prior")
        self.assertEqual(f.data(self.cs,"minute")["points"][0]["time"],"1037")

    def test_no_stale_mixed_or_unchecked_samples(self):
        prior=self.prior()
        for change in ({"trade_date":"2026-12-28"},{"expected_baseline_date":"2026-12-25"},
                       {"finished_at":self.slot.isoformat()},{"stocks":{}}):
            f.restore_same_time(self.sym,self.row,{**prior,**change},self.slot,self.expected)
            self.assertEqual(self.cs["same_time_history"]["status"],"failed")
        samples=prior["stocks"][self.sym]["components"]["same_time_history"]["data"]["sessions"]
        samples[-1]["date"]="2026-12-29"
        f.restore_same_time(self.sym,self.row,prior,self.slot,self.expected)
        self.assertEqual(self.cs["same_time_history"]["status"],"failed")
        samples[-1]["date"]=self.expected
        for bar in self.cs["daily"]["data"]["bars"][-2:]:
            bar["volume_raw"]=2000
        f.restore_same_time(self.sym,self.row,prior,self.slot,self.expected)
        self.assertEqual(self.cs["same_time_history"]["status"],"failed")


if __name__=="__main__": unittest.main()
