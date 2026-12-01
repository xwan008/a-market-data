"""Read-only, non-production comparison of Tencent and Eastmoney intraday funds.

Reuse TOP5 URL and definition, never promote a candidate to production.
No holdings, secrets, publication, cross-provider fund joins or trading actions.
"""
import concurrent.futures as cf
import datetime as dt
import json
import time
import re
import freeze_trend_buy_fund_flow as frozen
import on_demand_market_probe as p
import intraday_focus_trial as focus

SYMBOLS=("sz000001","sh600460")  # targeted follow-up: anomalous bank and control
MINUTE_FIELDS={"main_net":"MainNetInflow","super_net":"SuperNetInflow","large_net":"BigNetInflow","mid_net":"NormalNetInflow","small_net":"SmallNetInflow"}
SUMMARY_FIELDS={"main_net":"mainNetIn","super_net":"superFlow","large_net":"bigFlow","mid_net":"normalFlow","small_net":"smallFlow"}

def require(ok, reason):
    if not ok:
        raise ValueError(reason)

def qq_read(sym, typ):
    url=frozen.qq_url(sym[2:],typ)
    raw, received=p.get(url,referer="https://gu.qq.com/")
    obj=json.loads(raw)
    require(obj.get("code")==0,"TENCENT_RESPONSE_ERROR")
    data=(obj.get("data") or {}).get(typ)
    require(isinstance(data,dict),"TENCENT_EMPTY")
    return data,received

def parse_trend(sym, trend, received):
    require(trend.get("stockCode")==sym,"TENCENT_SECURITY_MISMATCH")
    raw=trend.get("minList")
    require(isinstance(raw,list) and 0<len(raw)<=242,"TENCENT_MINUTE_SCHEMA")
    rows=[]; excluded=[]; last=None
    for i,item in enumerate(raw):
        require(isinstance(item,dict),"TENCENT_MINUTE_SCHEMA")
        label=item.get("time","")
        require(isinstance(label,str) and re.fullmatch(r"\d{12}",label),"TENCENT_TIME_SCHEMA")
        stamp=dt.datetime.strptime(label,"%Y%m%d%H%M").replace(tzinfo=p.TZ)
        require(stamp.date()==received.date(),"TENCENT_DATE_MISMATCH")
        require(last is None or stamp>last,"TENCENT_SEQUENCE_INVALID")
        last=stamp
        require(dt.time(9,30)<=stamp.time()<=dt.time(11,30) or dt.time(13)<=stamp.time()<=dt.time(15),"TENCENT_SESSION_INVALID")
        if stamp>received:
            require(p.minute_boundary_tail(stamp,received,i,len(raw)),"TENCENT_FUTURE")
            excluded.append(label); continue
        nets={k:frozen.numeric(item[v]) for k,v in MINUTE_FIELDS.items()}
        main=nets["main_net"]
        require(abs(main-nets["super_net"]-nets["large_net"])<=2 and abs(main+nets["mid_net"]+nets["small_net"])<=2,"TENCENT_MINUTE_CLASSIFICATION_CONFLICT")
        price=frozen.numeric(item["Price"])
        require(price>0,"TENCENT_PRICE_INVALID")
        rows.append({"time":stamp.strftime("%H%M"),**nets,"price":price})
    require(bool(rows),"TENCENT_MINUTE_EMPTY")
    end=dt.datetime.combine(received.date(),dt.datetime.strptime(rows[-1]["time"],"%H%M").time(),p.TZ)
    missing=sorted(set(p.completed_minute_labels(received))-{r["time"] for r in rows})
    return {"rows":rows,"quality":p.classify(end,received),"asof":end.isoformat(),
            "received_at":received.isoformat(),"missing_minutes":missing,"excluded_future":excluded,
            "provider_minute_fields":sorted(set.intersection(*(set(x) for x in raw)))}

def normalize_start_labeled(trend):
    """Tencent-only candidate adapter: start label -> completed minute end.

    Preserve the provider label; never invent a point, move a boundary quote
    across sessions, or call an unfinished minute complete. No production use
    until afternoon and closing semantics have been independently reconciled.
    """
    received=dt.datetime.fromisoformat(trend["received_at"])
    rows=[]
    excluded=[]
    duplicates=[]
    for i,point in enumerate(trend["rows"]):
        label=point["time"]
        if label in ("1130","1500"):
            previous=trend["rows"][i-1] if i else {}
            expected="1129" if label=="1130" else "1459"
            require(previous.get("time")==expected and all(point[k]==previous.get(k) for k in (*MINUTE_FIELDS,"price")),
                    "START_LABEL_BOUNDARY_UNVERIFIED")
            duplicates.append(label)
            continue
        require("0930"<=label<"1130" or "1300"<=label<"1500","START_LABEL_BOUNDARY_UNVERIFIED")
        start=dt.datetime.combine(received.date(),dt.datetime.strptime(label,"%H%M").time(),p.TZ)
        end=start+dt.timedelta(minutes=1)
        if end>received:
            require(i==len(trend["rows"])-1 and start<=received and (end-received).total_seconds()<=60,
                    "NORMALIZED_FUTURE")
            excluded.append(label)
            continue
        require(not rows or rows[-1]["time"]<end.strftime("%H%M"),"NORMALIZED_SEQUENCE_INVALID")
        rows.append({**point,"provider_time":label,"time":end.strftime("%H%M")})
    require(bool(rows),"NORMALIZED_EMPTY")
    stamp=dt.datetime.combine(received.date(),dt.datetime.strptime(rows[-1]["time"],"%H%M").time(),p.TZ)
    missing=sorted(set(p.completed_minute_labels(received))-{x["time"] for x in rows})
    return {**trend,"rows":rows,"asof":stamp.isoformat(),"quality":p.classify(stamp,received),
            "missing_minutes":missing,"excluded_unfinished_provider_labels":excluded,
            "duplicate_boundary_provider_labels":duplicates,
            "provider_asof":trend["asof"],"time_convention":"tencent_start_label_plus_one_minute_candidate",
            "production_eligible":False}

def parse_summary(sym,today):
    require(today.get("stockCode")==sym,"TENCENT_SECURITY_MISMATCH")
    desc=today.get("desc","")
    require("主力=超大单+大单" in desc and "20万元" in desc and "6万股" in desc,"TENCENT_DEFINITION_CHANGED")
    keys=("mainNetIn","superFlow","bigFlow","normalFlow","smallFlow","mainIn","mainOut","retailIn","retailOut")
    v={k:frozen.numeric(today[k]) for k in keys}
    main=v["mainNetIn"]
    require(abs(main-v["superFlow"]-v["bigFlow"])<=2 and abs(main-v["mainIn"]+v["mainOut"])<=2 and abs(main+v["normalFlow"]+v["smallFlow"])<=2,"TENCENT_CLASSIFICATION_CONFLICT")
    require(all(v[k]>=0 for k in ("mainIn","mainOut","retailIn","retailOut")),"TENCENT_TRADE_TOTAL_INVALID")
    return v

def offset_diagnostic(rows, minute):
    """Hypotheses only; never shift timestamps in production or select a winning offset."""
    mp={r["time"]:r for r in minute.get("points",[])}
    def clock(label): return dt.datetime.strptime(label,"%H%M")
    def session(label):
        if "0930"<=label<="1130": return 1
        if "1300"<=label<="1500": return 2
        return 0
    out={}
    for shift in (-1,0,1):
        stat={"price_pairs":0,"price_matches":0,"comparable_intervals":0,"delta_bound_failures":0}
        for i,b in enumerate(rows):
            label=(clock(b["time"])+dt.timedelta(minutes=shift)).strftime("%H%M")
            if label not in mp or not session(label) or session(label)!=session(b["time"]): continue
            stat["price_pairs"]+=1
            stat["price_matches"]+=abs(b["price"]-mp[label]["price"])<.005
            if i==0: continue
            a=rows[i-1]
            prev=(clock(a["time"])+dt.timedelta(minutes=shift)).strftime("%H%M")
            if prev not in mp or session(prev)!=session(label) or session(a["time"])!=session(b["time"]) or (clock(b["time"])-clock(a["time"])).total_seconds()!=60: continue
            turnover=mp[label]["cumulative_amount_raw"]-mp[prev]["cumulative_amount_raw"]
            if turnover<=0: continue
            stat["comparable_intervals"]+=1
            stat["delta_bound_failures"]+=any(abs(b[k]-a[k])>turnover*1.05 for k in MINUTE_FIELDS)
        out[str(shift)]=stat
    return out

def session_boundary_diagnostic(trend, minute):
    """Read-only audit; a repeated boundary value is not a new trading minute."""
    fp={r["time"]:r for r in trend["rows"]}
    mp={r["time"]:r for r in minute.get("points",[])}
    keys=tuple(MINUTE_FIELDS)
    labels=("1127","1128","1129","1130","1300","1301","1302","1303","1458","1459","1500")
    def boundary(a,b):
        if a not in fp or b not in fp:
            return {"status":"NOT_PRESENT"}
        diff={k:fp[b][k]-fp[a][k] for k in keys}
        price_diff=round(fp[b]["price"]-fp[a]["price"],6)
        return {"status":"EXACT_REPEAT" if all(v==0 for v in diff.values()) and abs(price_diff)<.005 else "DISTINCT_VALUES",
                "five_class_delta_cny":diff,"price_delta":price_diff}
    out={"production_eligible":False,"raw_boundary_rows":{k:fp[k] for k in labels if k in fp},
         "quote_boundary_rows":{k:mp[k] for k in labels if k in mp},
         "lunch_boundary":boundary("1129","1130"),"close_boundary":boundary("1459","1500"),
         "sessions":{}}
    for name,begin,end in (("AM","0930","1130"),("PM","1300","1500")):
        rows=[r for r in trend["rows"] if begin<=r["time"]<=end]
        quotes=[r for r in minute.get("points",[]) if begin<=r["time"]<=end]
        if rows:
            out["sessions"][name]={"count":len(rows),"first":rows[0]["time"],"last":rows[-1]["time"],
                 "offsets":offset_diagnostic(rows,{"points":quotes})}
    if "1130" in mp and "1129" in fp:
        out["1129_matches_morning_close_price"]=abs(fp["1129"]["price"]-mp["1130"]["price"])<.005
    if "1130" in mp and "1130" in fp:
        out["1130_matches_morning_close_price"]=abs(fp["1130"]["price"]-mp["1130"]["price"])<.005
    if "1130" in mp and "1300" in mp:
        out["quote_lunch_turnover_change_cny"]=mp["1300"]["cumulative_amount_raw"]-mp["1130"]["cumulative_amount_raw"]
    return out

def close_diagnostic(sym, trend, summary, history, minute, sina, tencent, units, summary_received):
    """Separate completed-session test; never backfill or promote a live observation."""
    out={"status":"UNVERIFIED","reason":None}
    try:
        stamp=dt.datetime.fromisoformat(trend["asof"])
        day=stamp.date().isoformat()
        require(summary_received.date()==stamp.date() and summary_received.time()>=dt.time(15,0),"NOT_COMPLETED_SESSION")
        require(trend["quality"]=="CLOSE_TEST" and stamp.time()==dt.time(15) and not trend["missing_minutes"] and not trend["excluded_future"],"CLOSE_MINUTES_INCOMPLETE")
        required=set(p.completed_minute_labels(stamp+dt.timedelta(minutes=1)))
        require(len(required)==240 and required.issubset({x["time"] for x in trend["rows"]}),"CLOSE_MINUTES_INCOMPLETE")
        require(units and all(q.get("quality")=="CLOSE_TEST" for q in (sina,tencent)),"CLOSE_QUOTE_UNVERIFIED")
        require(all(dt.datetime.fromisoformat(q["quote_at"]).date()==stamp.date() and dt.datetime.fromisoformat(q["quote_at"]).time()>=dt.time(15) for q in (sina,tencent)),"CLOSE_QUOTE_DATE_MISMATCH")
        end=trend["rows"][-1]
        require(all(abs(end["price"]-q["price"])<.005 for q in (sina,tencent)),"CLOSE_PRICE_CONFLICT")
        require(all(abs(summary[v]-end[k])<=2 for k,v in SUMMARY_FIELDS.items()),"CLOSE_FIVE_CLASS_CONFLICT")
        amount=frozen.numeric(sina["amount_raw"])
        require(amount>0 and max(abs((summary["mainIn"]+summary["retailIn"])/amount-1),abs((summary["mainOut"]+summary["retailOut"])/amount-1))<=.01,"CLOSE_TURNOVER_CONFLICT")
        h=[r for r in history.get("oneDayKlineList",[]) if r.get("date")==day]
        require(len(h)==1 and abs(frozen.numeric(h[0]["price"])-end["price"])<.005 and abs(frozen.numeric(h[0]["mainNetIn"])-end["main_net"])<=2,"CLOSE_HISTORY_CONFLICT")
        out["status"]="CLOSE_RECONCILED_DIAGNOSTIC"
    except (ValueError,KeyError,TypeError,OverflowError) as exc:
        out["reason"]=str(exc)[:100]
    return out

def lunch_diagnostic(trend, summary, summary_received, minute, sina, tencent, units):
    """Stable midday pause comparison. Not a LIVE or completed-session acceptance."""
    result={"status":"UNVERIFIED","reason":None}
    try:
        stamp=dt.datetime.fromisoformat(trend["asof"])
        require(dt.time(11,35)<=summary_received.time()<dt.time(12,55),"NOT_STABLE_LUNCH_WINDOW")
        require(stamp.date()==summary_received.date() and trend["quality"]=="LUNCH_LAST_QUOTE" and stamp.time() in (dt.time(11,29),dt.time(11,30)),"LUNCH_TREND_NOT_CURRENT")
        require(not trend["missing_minutes"] and not trend["excluded_future"],"LUNCH_TREND_INCOMPLETE")
        require(units and all(q.get("quality")=="LUNCH_LAST_QUOTE" for q in (minute,sina,tencent)),"LUNCH_QUOTE_UNVERIFIED")
        end=trend["rows"][-1]
        result["price_matches"]=all(abs(end["price"]-q["price"])<.005 for q in (sina,tencent))
        result["class_differences_cny"]={k:summary[v]-end[k] for k,v in SUMMARY_FIELDS.items()}
        amount=frozen.numeric(sina["amount_raw"])
        result["summary_turnover_matches"]=amount>0 and max(abs((summary["mainIn"]+summary["retailIn"])/amount-1),abs((summary["mainOut"]+summary["retailOut"])/amount-1))<=.01
        result["summary_matches_endpoint"]=all(abs(v)<=2 for v in result["class_differences_cny"].values())
        if result["price_matches"] and result["summary_turnover_matches"] and result["summary_matches_endpoint"]:
            result["status"]="LUNCH_RECONCILED_DIAGNOSTIC"
        else:
            result["reason"]="LUNCH_SUMMARY_OR_PRICE_MISMATCH"
    except (ValueError,KeyError,TypeError,OverflowError) as exc:
        result["reason"]=str(exc)[:100]
    return result

def label_convention_diagnostic(trend, summary, minute, sina, tencent, units, summary_received):
    """Compare fixed hypotheses against full session boundaries and independent values.

    No changes to raw points, admitted data, evidence grade or production timestamps.
    In particular 15:00 could be a special closing point, not a regular start label.
    """
    received=dt.datetime.fromisoformat(trend["received_at"])
    rows=trend["rows"]
    points=minute.get("points",[])
    expected=set(p.completed_minute_labels(received))
    raw_labels=[r["time"] for r in rows]
    minute_labels={r["time"] for r in points}
    def clock(label):
        return int(label[:2])*60+int(label[2:])
    def fmt(hm):
        return "%02d%02d"%divmod(hm,60)
    out={"production_eligible":False,"raw_first":raw_labels[0],"raw_last":raw_labels[-1],
         "raw_count":len(raw_labels),"quote_minute_first":points[0]["time"] if points else None,
         "quote_minute_last":points[-1]["time"] if points else None,
         "quote_minute_count":len(points),"expected_completed_count":len(expected),
         "quote_missing":minute.get("missing_minutes"),"raw_missing":trend["missing_minutes"],
         "raw_endpoint_class_differences_cny":{k:summary[v]-rows[-1][k] for k,v in SUMMARY_FIELDS.items()},
         "independent_units_verified":units,"hypotheses":{}}
    out["raw_endpoint_summary_match"]=all(abs(v)<=2 for v in out["raw_endpoint_class_differences_cny"].values())
    out["raw_endpoint_quote_price_matches"]={key:bool(q and isinstance(q.get("price"),(int,float)) and abs(rows[-1]["price"]-q["price"])<.005) for key,q in (("sina",sina),("tencent",tencent))}
    try:
        amount=frozen.numeric(sina["amount_raw"])
        out["summary_turnover_matches"]=amount>0 and max(abs((summary["mainIn"]+summary["retailIn"])/amount-1),abs((summary["mainOut"]+summary["retailOut"])/amount-1))<=.01
    except (KeyError,ValueError,TypeError,OverflowError):
        out["summary_turnover_matches"]=False
    for name,shift in (("end_labeled",0),("start_labeled",1)):
        mapped=[]
        unmapped=[]
        future=[]
        for label in raw_labels:
            n=clock(label)
            if shift==1 and not (570<=n<690 or 780<=n<900):
                unmapped.append(label)
                continue
            m=fmt(n+shift)
            stamp=dt.datetime.combine(received.date(),dt.time((n+shift)//60,(n+shift)%60),p.TZ)
            if stamp>received:
                future.append(label)
                continue
            mapped.append(m)
        h={"first":mapped[0] if mapped else None,"last":mapped[-1] if mapped else None,
           "mapped_count":len(mapped),"missing_completed":sorted(expected-set(mapped)),
           "unmapped_raw":unmapped,"future_raw":future,"common_quote_labels":len(set(mapped)&minute_labels)}
        h["all_completed_covered"]=not h["missing_completed"] and not unmapped and not future and len(mapped)==len(set(mapped))
        out["hypotheses"][name]=h
    if units and points:
        out["offset_comparison"]=offset_diagnostic(rows,minute)
    out["lunch_window"]=dt.time(11,35)<=summary_received.time()<dt.time(12,55)
    return out

def compare(sym, trend, summary, summary_received, minute, sina, tencent, units):
    rows=trend["rows"]; end=rows[-1]
    mp={r["time"]:r for r in minute.get("points",[])}
    fp={r["time"]:r for r in rows}
    labels=sorted(set(mp)&set(fp))
    result={"status":"UNVERIFIED","trend_quality":trend["quality"],"asof":trend["asof"],
            "trend_received_at":trend["received_at"],"summary_received_at":summary_received.isoformat(),
            "summary_provider_timestamp_verified":False,"age_seconds":(dt.datetime.fromisoformat(trend["received_at"])-dt.datetime.fromisoformat(trend["asof"])).total_seconds(),"points":len(rows),"missing_minutes":len(trend["missing_minutes"]),
            "excluded_future":trend["excluded_future"],"provider_minute_fields":trend["provider_minute_fields"],
            "volume_units_crosschecked":units,"comparable_intervals":0,"raw_bound_failures":0,"delta_bound_failures":0,
            "price_matches":False,"summary_matches_endpoint":False,"summary_turnover_matches":False,"five_class_minute_valid":True,"reason":None}
    if not units or minute.get("missing_minutes") or trend["missing_minutes"] or not labels:
        result["reason"]="MISSING_OR_UNVERIFIED_ALIGNED_TURNOVER"
        return result
    result["offset_diagnostic_only"]=offset_diagnostic(rows,minute)
    quote_stamps=[dt.datetime.fromisoformat(q["quote_at"]) for q in (sina,tencent)]
    stamp=dt.datetime.fromisoformat(trend["asof"])
    live_aligned=trend["quality"]=="LIVE" and all(q.get("quality")=="LIVE" for q in (minute,sina,tencent)) and all(abs((q-stamp).total_seconds())<=60 for q in quote_stamps) and abs((summary_received-stamp).total_seconds())<=60
    result["live_aligned"]=live_aligned
    result["price_matches"]=end["time"] in mp and abs(end["price"]-mp[end["time"]]["price"])<.005
    result["summary_matches_endpoint"]=all(abs(summary[v]-end[k])<=2 for k,v in SUMMARY_FIELDS.items())
    amount=frozen.numeric(sina["amount_raw"])
    buy=summary["mainIn"]+summary["retailIn"]; sell=summary["mainOut"]+summary["retailOut"]
    result["summary_turnover_matches"]=amount>0 and max(abs(buy/amount-1),abs(sell/amount-1))<=.01
    for a,b in zip(labels,labels[1:]):
        if (dt.datetime.strptime(b,"%H%M")-dt.datetime.strptime(a,"%H%M")).total_seconds()!=60:
            continue
        turnover=mp[b]["cumulative_amount_raw"]-mp[a]["cumulative_amount_raw"]
        if turnover<=0: continue
        result["comparable_intervals"]+=1
        result["raw_bound_failures"]+=abs(fp[b]["main_net"])>turnover*1.05
        result["delta_bound_failures"]+=any(abs(fp[b][k]-fp[a][k])>turnover*1.05 for k in MINUTE_FIELDS)
    n=result["comparable_intervals"]
    result["cumulative_supported_diagnostic"]=n>=20 and result["raw_bound_failures"]>=max(3,n*.1) and result["delta_bound_failures"]<=max(1,n*.02)
    if not live_aligned:
        result["reason"]="LIVE_TIME_ALIGNMENT_FAILED"
    elif not result["cumulative_supported_diagnostic"]:
        result["reason"]="CUMULATIVE_SEMANTICS_UNVERIFIED"
    elif not all(result[k] for k in ("price_matches","summary_matches_endpoint","summary_turnover_matches")):
        result["reason"]="SUMMARY_OR_PRICE_MISMATCH"
    else:
        # An exact five-category match is only diagnostic until independent
        # summary timing and completed-session reconciliation are verified.
        result["status"]="FIVE_CLASS_DIAGNOSTIC_CANDIDATE"
    return result

def targeted_alignment_audit(raw_trend, trend, normalized, summary, summary_received, minute, units):
    """Diagnostic only: retain public endpoint values and localize violations."""
    mp={r["time"]:r for r in minute.get("points",[])}
    keys=tuple(MINUTE_FIELDS)
    totals={k:summary[v] for k,v in SUMMARY_FIELDS.items()}
    raw_tail=trend["rows"][-5:]
    norm_tail=normalized["rows"][-5:]
    def minute_delta(a,b):
        if a not in mp or b not in mp:
            return None
        return mp[b]["cumulative_amount_raw"]-mp[a]["cumulative_amount_raw"]
    def neighbor(label,offset):
        return (dt.datetime.strptime(label,"%H%M")+dt.timedelta(minutes=offset)).strftime("%H%M")
    def same_session(a,b):
        return ("0930"<=a<=b<="1130") or ("1300"<=a<=b<="1500")
    violations=[]
    if units:
        for a,b in zip(normalized["rows"],normalized["rows"][1:]):
            x,y=a["time"],b["time"]
            if neighbor(x,1)!=y or not same_session(x,y):
                continue
            turnover=minute_delta(x,y)
            if turnover is None:
                continue
            delta={k:b[k]-a[k] for k in keys}
            if turnover>0 and all(abs(v)<=turnover*1.05 for v in delta.values()):
                continue
            if turnover==0 and all(v==0 for v in delta.values()):
                continue
            neighbors={}
            for shift in (-1,0,1):
                u,v=neighbor(x,shift),neighbor(y,shift)
                if same_session(min(x,u),max(y,v)):
                    neighbors[str(shift)]={"from":u,"to":v,"turnover_cny":minute_delta(u,v),
                        "quote_prices":[mp.get(u,{}).get("price"),mp.get(v,{}).get("price")]}
            violations.append({"from":x,"to":y,"provider_from":a.get("provider_time"),"provider_to":b.get("provider_time"),
                               "fund_prices":[a["price"],b["price"]],"fund_delta_cny":delta,
                               "turnover_cny":turnover,"max_abs_delta_cny":max(map(abs,delta.values())),
                               "adjacent_quote_windows":neighbors})
    return {"production_eligible":False,"units_verified":units,"summary_received_at":summary_received.isoformat(),
            "summary_five_cny":totals,"summary_gross_cny":{k:summary[k] for k in ("mainIn","mainOut","retailIn","retailOut")},
            "raw_tail":raw_tail,"normalized_tail":norm_tail,
            "raw_tail_matches_summary":[r["time"] for r in raw_tail if all(abs(r[k]-totals[k])<=2 for k in keys)],
            "normalized_tail_matches_summary":[r["time"] for r in norm_tail if all(abs(r[k]-totals[k])<=2 for k in keys)],
            "raw_provider_gross_tail":[{k:r.get(k) for k in ("time","MainInflow","MainOutflow","RetailNetInflow")} for r in raw_trend["minList"][-5:]],
            "quote_tail":[{k:r.get(k) for k in ("time","price","cumulative_amount_raw")} for r in minute.get("points",[])[-6:]],
            "violations":violations}

def probe(sym):
    started=time.monotonic()
    started_at=p.now().isoformat()
    calls={"trend":lambda:qq_read(sym,"todayFundTrend"),"summary":lambda:qq_read(sym,"todayFundFlow"),
           "eastmoney":lambda:focus.locked_flow(sym),"minute":lambda:p.minute(sym),
           "sina_quote":lambda:p.quote("sina",sym),"tencent_quote":lambda:p.quote("tencent",sym)}
    with cf.ThreadPoolExecutor(max_workers=6) as pool:
        jobs={k:pool.submit(focus.wrapped,fn) for k,fn in calls.items()}
        cs={k:j.result() for k,j in jobs.items()}
    east=focus.data(cs,"eastmoney")
    out={"symbol":sym,"started_at":started_at,"components":{k:v["status"] for k,v in cs.items()},
         "errors":{k:v.get("error") for k,v in cs.items() if v["status"]!="ok"},
         "eastmoney":{"quality":east.get("quality"),"points":len(east.get("points",[])),"missing_minutes":len(east.get("missing_minutes",[]))},
         "tencent":{"status":"UNVERIFIED"}}
    try:
        require(cs["trend"]["status"]==cs["summary"]["status"]=="ok","TENCENT_ENDPOINT_UNAVAILABLE")
        trend,received=cs["trend"]["data"]; today,summary_received=cs["summary"]["data"]
        t=parse_trend(sym,trend,received); summary=parse_summary(sym,today)
        out["tencent"]=compare(sym,t,summary,summary_received,focus.data(cs,"minute"),focus.data(cs,"sina_quote"),focus.data(cs,"tencent_quote"),focus.metrics(cs)["volume_units_crosschecked"])
        out["tencent"]["label_convention_diagnostic"]=label_convention_diagnostic(t,summary,focus.data(cs,"minute"),focus.data(cs,"sina_quote"),focus.data(cs,"tencent_quote"),focus.metrics(cs)["volume_units_crosschecked"],summary_received)
        if dt.time(11,35)<=summary_received.time()<dt.time(12,55):
            out["tencent"]["lunch_diagnostic"]=lunch_diagnostic(t,summary,summary_received,focus.data(cs,"minute"),focus.data(cs,"sina_quote"),focus.data(cs,"tencent_quote"),focus.metrics(cs)["volume_units_crosschecked"])
        if summary_received.time()>=dt.time(15,0):
            try:
                history,_=qq_read(sym,"historyFundFlow")
                out["tencent"]["close_diagnostic"]=close_diagnostic(sym,t,summary,history,focus.data(cs,"minute"),focus.data(cs,"sina_quote"),focus.data(cs,"tencent_quote"),focus.metrics(cs)["volume_units_crosschecked"],summary_received)
            except Exception as exc:
                out["tencent"]["close_diagnostic"]={"status":"UNVERIFIED","reason":type(exc).__name__}
        out["tencent"]["boundary_diagnostic"]=session_boundary_diagnostic(t,focus.data(cs,"minute"))
        # The raw diagnostic remains visible; compatible results are a separate, non-admitted candidate.
        try:
            norm=normalize_start_labeled(t)
            m=focus.data(cs,"minute"); sq=focus.data(cs,"sina_quote"); tq=focus.data(cs,"tencent_quote")
            units=focus.metrics(cs)["volume_units_crosschecked"]
            normalized={"production_eligible":False,"provider_asof":norm["provider_asof"],
                        "effective_asof":norm["asof"],"quality":norm["quality"],
                        "time_convention":norm["time_convention"],"points":len(norm["rows"]),
                        "missing_minutes":norm["missing_minutes"],
                        "excluded_unfinished_provider_labels":norm["excluded_unfinished_provider_labels"],
                        "duplicate_boundary_provider_labels":norm["duplicate_boundary_provider_labels"],
                        "live_diagnostic":compare(sym,norm,summary,summary_received,m,sq,tq,units)}
            if dt.time(11,35)<=summary_received.time()<dt.time(12,55):
                normalized["lunch_diagnostic"]=lunch_diagnostic(norm,summary,summary_received,m,sq,tq,units)
            if summary_received.time()>=dt.time(15,0):
                try:
                    hist,_=qq_read(sym,"historyFundFlow")
                    normalized["close_diagnostic"]=close_diagnostic(sym,norm,summary,hist,m,sq,tq,units,summary_received)
                except Exception as exc:
                    normalized["close_diagnostic"]={"status":"UNVERIFIED","reason":type(exc).__name__}
            out["tencent"]["normalized_candidate"]=normalized
            out["tencent"]["targeted_alignment_audit"]=targeted_alignment_audit(trend,t,norm,summary,summary_received,m,units)
        except (ValueError,KeyError,TypeError,OverflowError) as exc:
            out["tencent"]["normalized_candidate"]={"production_eligible":False,"status":"UNVERIFIED","reason":str(exc)[:100]}
        out["tencent"]["summary_fields"]=sorted(today)
        out["tencent"]["summary_time_like_fields"]={k:v for k,v in today.items() if re.search(r"time|date|stamp",k,re.I) and isinstance(v,(str,int,float)) and not isinstance(v,bool) and len(str(v))<=40}
    except (ValueError,KeyError,TypeError,OverflowError) as exc:
        out["tencent"]["reason"]=type(exc).__name__+":"+str(exc)[:100]
    out["finished_at"]=p.now().isoformat()
    out["elapsed_seconds"]=round(time.monotonic()-started,3)
    return out

def main():
    print(json.dumps({"kind":"READ_ONLY_FUND_PROVIDER_PROBE","started_at":p.now().isoformat(),"production_eligible":False}),flush=True)
    with cf.ThreadPoolExecutor(max_workers=2) as pool:
        for row in pool.map(probe,SYMBOLS):
            print(json.dumps(row,ensure_ascii=False,allow_nan=False),flush=True)
    print(json.dumps({"finished_at":p.now().isoformat(),"production_eligible":False}),flush=True)

if __name__=="__main__":
    main()
