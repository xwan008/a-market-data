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

SYMBOLS=("sh601288","sh600460","sz000001","sz002815")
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
