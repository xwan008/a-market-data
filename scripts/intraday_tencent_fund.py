"""Tencent intraday fund adapter; bounded live evidence, not verified provider timestamps."""
import concurrent.futures as cf
import datetime as dt
import json
import re
import freeze_trend_buy_fund_flow as frozen
import intraday_market_sources as p
import intraday_context_quality as context_quality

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
    across sessions, or call an unfinished minute complete. The normalized labels remain a provider-specific candidate.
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


def fetch(sym):
    # Independently acquired endpoints; no cross-provider stitching.
    with cf.ThreadPoolExecutor(max_workers=2) as pool:
        ft=pool.submit(qq_read,sym,"todayFundTrend")
        fs=pool.submit(qq_read,sym,"todayFundFlow")
        raw, received=ft.result()
        summary, summary_received=fs.result()
    trend=parse_trend(sym,raw,received)
    norm=normalize_start_labeled(trend)
    require(norm["quality"]=="LIVE" and not norm["missing_minutes"],"TENCENT_LIVE_COVERAGE")
    totals=parse_summary(sym,summary)
    buy=totals["mainIn"]+totals["retailIn"]
    sell=totals["mainOut"]+totals["retailOut"]
    require(buy>0 and sell>0 and abs(buy-sell)<=2,"TENCENT_GROSS_BALANCE")
    require(abs((totals["retailIn"]-totals["retailOut"])+totals["mainNetIn"])<=2,"TENCENT_RETAIL_BALANCE")
    anchor={**{k:totals[v] for k,v in SUMMARY_FIELDS.items()},"amount_cny":min(buy,sell),
            "received_at":summary_received.isoformat(),"source":"tencent","provider_timestamp_verified":False}
    points=[{**x,"time":dt.datetime.combine(received.date(),dt.datetime.strptime(x["time"],"%H%M").time(),p.TZ).isoformat()} for x in norm["rows"]]
    return {"source":"tencent","symbol":sym,"quality":norm["quality"],"received_at":received.isoformat(),
            "last_minute_at":norm["asof"],"provider_asof":norm["provider_asof"],
            "time_convention":norm["time_convention"],"missing_minutes":norm["missing_minutes"],
            "excluded_future_times":norm["excluded_future"],"excluded_invalid_times":[],
            "excluded_unfinished_provider_labels":norm["excluded_unfinished_provider_labels"],
            "duplicate_boundary_provider_labels":norm["duplicate_boundary_provider_labels"],
            "unit":"CNY_candidate","cumulative_semantics_verified":False,
            "points":points,"summary_anchor":anchor,"tail_provisional":True}

def evidence(minute,flow,units,tencent_quote,*,slot=None):
    """Require turnover reconciliation; summary arrival is NOT a vendor timestamp."""
    out={"status":"UNVERIFIED","windows":{},"asof":None,"anchor_checked":False,
         "anchor_matches":False,"provider_timestamp_verified":False,"excluded_intervals":[],
         "comparable_intervals":0,"raw_bound_failures":0,"delta_bound_failures":0,"reason":"TURNOVER_ALIGNMENT_UNVERIFIED"}
    if not units:
        return out
    out["reason"]="MINUTE_OR_FLOW_COVERAGE_UNVERIFIED"
    if minute.get("quality")!="LIVE" or flow.get("quality")!="LIVE" or minute.get("missing_minutes") or flow.get("missing_minutes"):
        return out
    out["reason"]="COMPARABLE_INTERVALS_INSUFFICIENT"
    mp={r["time"]:r for r in minute.get("points",[])}
    fp={r["time"][11:16].replace(":",""):r for r in flow.get("points",[])}
    labels=sorted(set(mp)&set(fp))
    if len(labels)<2:
        return out
    def clock(t): return dt.datetime.strptime(t,"%H%M")
    def same(a,b): return ("0931"<=a<=b<="1130") or ("1301"<=a<=b<="1500")
    def amount(a,b): return mp[b]["cumulative_amount_raw"]-mp[a]["cumulative_amount_raw"]
    def diff(a,b): return {k:fp[b][k]-fp[a][k] for k in MINUTE_FIELDS}
    bad=set()
    clean_proofs=0
    for a,b in zip(labels,labels[1:]):
        if not same(a,b) or (clock(b)-clock(a)).total_seconds()!=60:
            continue
        av=amount(a,b)
        if av<=0:
            bad.add((a,b))
            continue
        out["comparable_intervals"]+=1
        raw_exceeds=abs(fp[b]["main_net"])>av*1.05
        out["raw_bound_failures"]+=raw_exceeds
        if any(abs(v)>av*1.05 for v in diff(a,b).values()):
            bad.add((a,b))
            out["delta_bound_failures"]+=1
        elif raw_exceeds:
            clean_proofs+=1
    out["excluded_intervals"]=[list(x) for x in sorted(bad)]
    n=out["comparable_intervals"]
    out["reason"]="CUMULATIVE_SEMANTICS_UNVERIFIED"
    isolated=len(bad)>max(1,n*.02)
    # Excluded intervals cannot supply the cumulative proof for a recovered window.
    proofs=clean_proofs if isolated else out["raw_bound_failures"]
    insufficient=proofs<max(3,n*.1)
    if n==0 or (insufficient and (bad or not context_quality.opening_slot(slot))):
        return out
    out["reason"]="FLOW_MINUTE_ENDPOINT_MISMATCH"
    end=labels[-1]
    if fp[end]["time"]!=flow.get("last_minute_at"):
        return out
    stamp=dt.datetime.fromisoformat(fp[end]["time"])
    try:
        anchor=flow["summary_anchor"]
        if isolated and (flow.get("source")!="tencent" or anchor.get("source")!="tencent"):
            out["reason"]="ANCHOR_SOURCE_MISMATCH"
            return out
        rx=dt.datetime.fromisoformat(anchor["received_at"])
        received=dt.datetime.fromisoformat(flow["received_at"])
        # Only reception time is known. Never synthesize quote_at.
        out["reason"]="ANCHOR_TIME_MISMATCH"
        if rx.date()!=stamp.date() or not 0<=(rx-stamp).total_seconds()<=60 or abs((rx-received).total_seconds())>15:
            return out
        qs=dt.datetime.fromisoformat(tencent_quote["quote_at"])
        if tencent_quote.get("quality")!="LIVE" or qs.date()!=stamp.date() or not 0<=(qs-stamp).total_seconds()<=60:
            return out
        out["reason"]="ANCHOR_TURNOVER_MISMATCH"
        quote_amount=p.number(tencent_quote["amount_raw"])*10000
        if quote_amount<=0 or abs(anchor["amount_cny"]-quote_amount)>max(10000,quote_amount*.01) or any(abs(anchor[k])>anchor["amount_cny"] for k in MINUTE_FIELDS):
            return out
        extra=anchor["amount_cny"]-mp[end]["cumulative_amount_raw"]
        out["additional_turnover_cny"]=extra
        if extra<0:
            return out
        out["max_anchor_difference_cny"]=max(abs(anchor[k]-fp[end][k]) for k in MINUTE_FIELDS)
        out["anchor_matches"]=out["max_anchor_difference_cny"]<=extra+2
        out["anchor_checked"]=True
    except (ValueError,TypeError,KeyError):
        return out
    if not out["anchor_matches"]:
        out["reason"]="ANCHOR_NET_DIFFERENCE_EXCEEDS_TURNOVER"
        return out
    # Do not use the latest candidate minute as a window endpoint.
    stable=(clock(end)-dt.timedelta(minutes=1)).strftime("%H%M")

    def window(length):
        start=(clock(stable)-dt.timedelta(minutes=length)).strftime("%H%M")
        seq=[(clock(start)+dt.timedelta(minutes=i)).strftime("%H%M") for i in range(length+1)]
        if not same(start,stable) or not all(x in mp and x in fp for x in seq):
            return None
        if any((a,b) in bad or amount(a,b)<=0 for a,b in zip(seq,seq[1:])):
            return None
        total=amount(start,stable)
        delta=diff(start,stable)
        if total<=0 or any(abs(v)>total*1.05 for v in delta.values()):
            return None
        return {"net_cny_candidate":delta,"turnover_cny":total,
            "main_net_pct_candidate":100*delta["main_net"]/total,"start":fp[start]["time"],"end":fp[stable]["time"]}

    if insufficient:
        out["reason"]="CUMULATIVE_SEMANTICS_UNVERIFIED"
        out=context_quality.opening_cumulative(slot,minute,flow,anchor,extra+2,out,provider="tencent")
        if out["status"]==context_quality.CUMULATIVE_ONLY:
            # Auxiliary evidence for the opening report. Only windows count toward full coverage.
            candidate=window(5)
            if candidate:
                out["research_5m_candidate"]=candidate
        return out
    out["reason"]="EXCESS_ABNORMAL_INTERVALS" if isolated else None
    # This is lower than LIVE_CROSSCHECKED_CANDIDATE: the anchor has no
    # provider timestamp, and the most recent completed minute can be revised.
    if not isolated:
        out["status"]="TENCENT_TURNOVER_BOUNDED_CANDIDATE"
    out["anchor_endpoint_asof"]=fp[end]["time"]
    if stable not in fp or stable not in mp or not same(stable,end):
        return out
    out["asof"]=fp[stable]["time"]
    out["latest_minute_excluded_from_windows"]=fp[end]["time"]
    for length in (5,15):
        candidate=window(length)
        if candidate:
            out["windows"][str(length)]=candidate
    return context_quality.isolate_windows(out,"tencent") if isolated else out
