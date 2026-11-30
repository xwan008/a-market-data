import unittest
import datetime as dt
from unittest.mock import patch
import sys
sys.path.insert(0,"scripts")
import intraday_focus_trial as f

class FocusTests(unittest.TestCase):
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
        with patch.object(f,"component_calls",lambda s:{"good":lambda:{"symbol":s},"bad":bad}):
            rows=f.collect(["sh601328","sz000001"])
        self.assertEqual(len(rows),2)
        self.assertEqual(rows["sh601328"]["components"]["bad"]["status"],"failed")
        self.assertEqual(rows["sz000001"]["components"]["good"]["status"],"ok")
    def test_slot_window(self):
        # Synthetic calendar fixtures: these are not assertions about future holidays.
        sessions=tuple(dt.date.fromisoformat(x) for x in
                       ("2026-11-27","2026-11-30","2026-12-31","2027-01-04","2027-01-05"))
        with patch.object(f,"exchange_sessions",return_value=sessions):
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
             patch.dict(f.os.environ,{"FOCUS_MODE":"SHADOW"}), \
             patch.object(f,"exchange_sessions",side_effect=ValueError("EXCHANGE_CALENDAR_UNAVAILABLE")), \
             patch.object(f,"collect") as collect:
            with self.assertRaisesRegex(SystemExit,"FOCUS_CALENDAR_BLOCKED:EXCHANGE_CALENDAR_UNAVAILABLE"):
                f.main()
            collect.assert_not_called()
    def test_calendar_fetch_uses_published_sessions(self):
        from types import SimpleNamespace
        fake=SimpleNamespace(tool_trade_date_hist_sina=lambda:{"trade_date":["2027-01-05","2026-12-31","2027-01-04","2027-01-04"]})
        f.exchange_sessions.cache_clear()
        try:
            with patch.dict(sys.modules,{"akshare":fake}):
                self.assertEqual(f.exchange_sessions(),(dt.date(2026,12,31),dt.date(2027,1,4),dt.date(2027,1,5)))
            f.exchange_sessions.cache_clear()
            with patch.dict(sys.modules,{"akshare":SimpleNamespace(tool_trade_date_hist_sina=lambda:{"trade_date":[]})}):
                with self.assertRaisesRegex(ValueError,"EXCHANGE_CALENDAR_UNAVAILABLE"):
                    f.exchange_sessions()
        finally:
            f.exchange_sessions.cache_clear()
    def test_no_live_quote(self):
        self.assertEqual(f.stock_gate({"components":{}},"2026-11-27"),"QUOTE_UNAVAILABLE")
    def test_board_normalization_unique(self):
        row={"components":{"east_quote":{"status":"ok","data":{"provider_industry":"银行Ⅱ"}}}}
        out=f.related_board("sh601328",row,{"银行":{"name":"银行"}},{},{"sh601328":"国有大型银行Ⅲ"})
        self.assertEqual(out["status"],"ok")
        self.assertEqual(out["data"]["name"],"银行")
        fallback=f.related_board("sh601328",row,{},{"sz399986":{"status":"ok","data":{"name":"中证银行"}}},{})
        self.assertEqual(fallback["status"],"PROXY_ONLY")
        self.assertEqual(fallback["data"]["name"],"中证银行")
        ambiguous=f.related_board("sh601328",row,{"银行Ⅰ":{},"银行Ⅲ":{}},{},{})
        self.assertEqual(ambiguous["status"],"UNRESOLVED")
    def test_airtable_is_read_only(self):
        import json
        from unittest.mock import MagicMock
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
        parse=Mock(side_effect=[ValueError("FLOW_DATE_MISMATCH"),{"quality":"LIVE","points":[1]}])
        with patch.object(f.p.time,"sleep"):
            self.assertEqual(f.p.retry_session_component(fetch,parse)["points"],[1])
        self.assertEqual(fetch.call_count,2)
        fetch.reset_mock()
        parse=Mock(side_effect=ValueError("FLOW_FUTURE"))
        with patch.object(f.p.time,"sleep"), self.assertRaisesRegex(ValueError,"FLOW_FUTURE"):
            f.p.retry_session_component(fetch,parse)
        self.assertEqual(fetch.call_count,2)

    def test_independent_windows_no_early_fifteen_minute_or_gap_fill(self):
        m=self.minute(self.minute_rows())
        c={"minute":{"data":m},
           "sina_quote":{"data":{"volume_raw":"80000","amount_raw":"800000"}},
           "tencent_quote":{"data":{"volume_raw":"800"}}}
        metric=f.metrics(c)
        self.assertTrue(metric["volume_units_crosschecked"])
        self.assertEqual(metric["vwap_candidate"],10)
        self.assertEqual(metric["window_volume_lots"],{"5":500,"15":None})
        m["missing_minutes"]=["0933"]
        m["points"]=[x for x in m["points"] if x["time"]!="0933"]
        metric=f.metrics(c)
        self.assertEqual(metric["vwap_candidate"],10)
        self.assertIsNone(metric["window_volume_lots"]["5"])
        c["sina_quote"]["data"]["volume_raw"]="999999"
        metric=f.metrics(c)
        self.assertFalse(metric["volume_units_crosschecked"])
        self.assertIsNone(metric["vwap_candidate"])


class AuxiliaryEvidenceTests(unittest.TestCase):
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
        self.assertEqual(f.context_quality.flow_evidence(minute,flow,{},True)["status"],"CUMULATIVE_SUPPORTED")
        self.assertEqual(f.context_quality.flow_evidence(minute,flow,anchor,False)["status"],"UNVERIFIED")
        anchor["main_net"]=99999999
        self.assertEqual(f.context_quality.flow_evidence(minute,flow,anchor,True)["windows"],{})
        flow["missing_minutes"]=["0940"]
        self.assertEqual(f.context_quality.flow_evidence(minute,flow,anchor,True)["status"],"UNVERIFIED")

    def test_direct_board_checks_code_and_name(self):
        received=dt.datetime(2026,11,30,13,17,49,tzinfo=f.p.TZ)
        data={"diff":[{"f12":"BK0448","f14":"通信设备","f124":20261130131745},
                      {"f12":"BK0459","f14":"其他行业","f124":20261130131745}]}
        rows={"sh600105":{"components":{"east_quote":{"data":{"provider_industry":"通信设备"}}}},
              "sz002815":{"components":{"east_quote":{"data":{"provider_industry":"元件"}}}}}
        with patch.object(f,"east_request",return_value=(data,received)):
            actual=f.missing_board_quotes(rows,{})
        self.assertEqual(set(actual),{"通信设备"})
        self.assertEqual(actual["通信设备"]["board_code"],"BK0448")

    def test_board_pagination_uses_actual_progress(self):
        received=dt.datetime(2026,11,30,13,17,49,tzinfo=f.p.TZ)
        pages=[({"total":3,"diff":[{"f14":name,"f12":code,"f124":20261130131745}]},received)
               for name,code in (("通信设备","BK0448"),("元件","BK0459"),("工业金属","BK1287"))]
        with patch.object(f,"east_request",side_effect=pages) as request:
            self.assertEqual(len(f.board_quotes()),3)
        self.assertEqual(request.call_count,3)

    def test_activity_scope_and_timestamp(self):
        html="""<table><tr><td>上涨</td><td>3000</td><td>下跌</td><td>1900</td><td>平盘</td><td>100</td></tr>
        <tr><td>涨停</td><td>50</td><td>跌停</td><td>10</td><td>停牌</td><td>10</td></tr></table>
        <div class="market-activity-meta">统计日期 2026-11-30 13:17:45</div>"""
        received=dt.datetime(2026,11,30,13,17,49,tzinfo=f.p.TZ)
        x=f.context_quality.parse_activity(html,received)
        self.assertEqual(x["quality"],"LIVE")
        self.assertFalse(x["coverage_verified"])
        self.assertEqual(x["counts"]["up"],3000)
        self.assertNotEqual(x["scope"],"all_A_verified")
        self.assertEqual(f.context_quality.parse_activity(html.replace("2026-11-30","2026-11-27"),received)["quality"],"STALE_OR_INVALID")
        with self.assertRaisesRegex(ValueError,"ACTIVITY_TIME_UNVERIFIED"):
            f.context_quality.parse_activity(html.replace("2026-11-30 13:17:45","unknown"),received)


class SW3IndexTests(unittest.TestCase):
    def test_repository_catalog_covers_current_universe(self):
        import json
        idx=json.loads((f.ROOT/"data/low_risk/index.json").read_text())
        catalog=json.loads((f.ROOT/"data/research/intraday_sw3_index_catalog.json").read_text())["industries"]
        self.assertEqual(len(catalog),346)
        self.assertTrue(all(catalog.get(k,{}).get("name")==v["industry_name"] for k,v in idx["industries"].items()))
        self.assertEqual(catalog["S270202"]["index_code"],"850822")
        self.assertEqual(catalog["S730205"]["index_code"],"851025")

    def test_formal_and_holding_mapping_and_conflict(self):
        catalog={"taxonomy":"SW2021_L3","industries":{
            "S270202":{"name":"印制电路板","index_code":"850822","published_in_2021_table":True},
            "S730205":{"name":"通信线缆及配套","index_code":"851025","published_in_2021_table":True}}}
        company={"trade_date_reference":"2026-11-27","companies":{
            "600105":{"sw_level3_code":"S730205","sw_level3_name":"通信线缆及配套","mapping_status":"mapped"}}}
        baseline={"industry_codes":{"sz002815":"S270202"},"industries":{"sz002815":"印制电路板"}}
        with patch.object(f.sw3,"load_json",side_effect=[catalog,company]):
            m=f.sw3.mappings(f.ROOT,["sz002815","sh600105","sz000001"],baseline,"2026-11-27")
        self.assertEqual(m["sz002815"]["mapping_source"],"formal_handoff")
        self.assertEqual(m["sh600105"]["index_code"],"851025")
        self.assertEqual(m["sz000001"]["status"],"MAPPING_UNRESOLVED")
        baseline={"industry_codes":{"sh600105":"S270202"},"industries":{"sh600105":"印制电路板"}}
        with patch.object(f.sw3,"load_json",side_effect=[catalog,company]):
            self.assertEqual(f.sw3.mappings(f.ROOT,["sh600105"],baseline,"2026-11-27")["sh600105"]["status"],"MAPPING_CONFLICT")

    def test_official_identity_freshness_and_prev_close(self):
        received=dt.datetime(2026,11,30,13,17,49,tzinfo=f.p.TZ)
        def row(time,price=101,code="850822",date="2026-11-30"):
            return {"l1":code,"l2":"印制电路板","l8":price,"trading_date":date,"trading_time":time}
        x=f.sw3.parse_timeline([row("13:17:00"),row("13:18:00",999)],received,"850822","印制电路板")
        self.assertEqual(x["quality"],"LIVE")
        self.assertEqual(x["points"][-1]["price"],101)
        self.assertEqual(len(x["excluded_future_times"]),1)
        for bad in [row("13:17:00",code="851025"),row("13:17:00",date="2026-11-27")]:
            with self.assertRaises(ValueError):
                f.sw3.parse_timeline([bad],received,"850822","印制电路板")
        daily=[{"swindexcode":"850822","bargaindate":"2026-11-27","closeindex":100},
               {"swindexcode":"850822","bargaindate":"2026-11-30","closeindex":999}]
        with patch.object(f.sw3,"sw_get",side_effect=[([row("13:17:00")],received),(daily,received)]):
            q=f.sw3.fetch_index("850822","印制电路板","2026-11-27")
        self.assertEqual(q["baseline_status"],"VERIFIED")
        self.assertAlmostEqual(q["change_pct"],1)
        with self.assertRaisesRegex(ValueError,"SW3_PREV_CLOSE_UNAVAILABLE"):
            f.sw3.prev_close(daily,"850822","2026-11-26")

    def test_relative_alignment_and_proxy_fallback(self):
        stamp="2026-11-30T13:17:00+08:00"
        minute={"quality":"LIVE","trade_date":"2026-11-30","last_minute_at":stamp,
                "missing_minutes":[],"points":[{"time":"1317","price":10.5}]}
        row={"components":{"minute":{"data":minute},"tencent_quote":{"data":{"quality":"LIVE","prev_close":10}}}}
        index={"quality":"LIVE","baseline_status":"VERIFIED","trade_date":"2026-11-30",
               "prev_close":100,"quote_at":stamp,"points":[{"time":stamp,"price":102}]}
        mapping={"status":"MAPPED","index_code":"850822"}
        proxy={"taxonomy":"eastmoney_proxy_not_SW3","status":"ok","data":{"quality":"LIVE"}}
        result=f.sw3.preferred(row,mapping,{"850822":{"data":index}},proxy)
        self.assertEqual(result["taxonomy"],"SW2021_L3")
        self.assertAlmostEqual(result["relative_strength"]["relative_strength_pp"],3)
        self.assertEqual(result["eastmoney_or_other_proxy"],proxy)
        index["quality"]="STALE_OR_INVALID"
        self.assertEqual(f.sw3.preferred(row,mapping,{"850822":{"data":index}},proxy)["taxonomy"],proxy["taxonomy"])

if __name__=="__main__": unittest.main()
