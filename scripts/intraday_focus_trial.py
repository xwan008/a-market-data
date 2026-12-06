"""Scheduled intraday collector: real public quotes, private portfolio never printed."""
from __future__ import annotations
import concurrent.futures as cf
import datetime as dt
import hashlib
from functools import lru_cache
import json
import math
import os
from pathlib import Path
import re
import statistics
import threading
import urllib.parse
import urllib.request
import on_demand_market_probe as p
import intraday_focus_history as history
import intraday_suspension as suspension
import intraday_context_quality as context_quality
import intraday_tencent_fund as tencent_fund
from trend_buy_handoff import validate_items, project
from validate_trend_publication_pair import validate as validate_pair

ROOT=Path(__file__).resolve().parents[1]
INDEXES={"sh000001":"上证指数","sz399001":"深证成指","sz399006":"创业板指","sz399986":"中证银行指数（板块代理）"}
FIELDS=("股票代码","持仓股数","数据状态","持仓状态")
EAST_LOCK=threading.BoundedSemaphore(2)
UT="bd1d9ddb04089700cf9c27f6f7426281"

def wrapped(fn):
    try:
        return {"status":"ok","data":fn()}
    except Exception as exc:
        # Exceptions from private records or HTTP responses must not disclose their contents.
        return {"status":"failed","error":type(exc).__name__+":"+str(exc)[:100] if isinstance(exc,ValueError) else (str(exc)[:100] if isinstance(exc,RuntimeError) and str(exc).startswith("HTTP_FAILED:") else type(exc).__name__)}

def symbol(code):
    if not isinstance(code,str) or not re.fullmatch(r"\d{6}",code):
        raise ValueError("INVALID_CODE")
    if code.startswith(("60","68")):
        return "sh"+code
    if code.startswith(("00","30")):
        return "sz"+code
    raise ValueError("UNSUPPORTED_EXCHANGE")

def confirmed_positions(records):
    by={}
    unknown=0
    for row in records:
        f=row.get("fields") or {}
        code=f.get("股票代码")
        try:
            sym=symbol(code)
        except ValueError:
            unknown+=1
            continue
        by.setdefault(sym,[]).append(f)
    good=[]
    bad=unknown
    for sym,rows in by.items():
        if len(rows)!=1:
            bad+=1
            continue
        f=rows[0]
        q=f.get("持仓股数")
        confirmed=f.get("数据状态")=="用户已确认"
        integral=type(q) in (int,float) and math.isfinite(q) and q==int(q)
        if confirmed and f.get("持仓状态")=="持仓中" and integral and q>0:
            good.append(sym)
        elif not (confirmed and f.get("持仓状态")=="已清仓" and integral and q==0):
            bad+=1
    return sorted(good),bad

def holdings():
    token=os.environ.get("AIRTABLE_TOKEN")
    base=os.environ.get("AIRTABLE_BASE_ID")
    table=os.environ.get("FOCUS_HOLDINGS_TABLE_ID")
    if not token or not base or not table:
        raise ValueError("PORTFOLIO_CREDENTIALS_MISSING")
    records=[]; offset=None; seen=set()
    for _ in range(50):
        args=[("pageSize","100")]+[("fields[]",f) for f in FIELDS]
        if offset:
            args.append(("offset",offset))
        req=urllib.request.Request("https://api.airtable.com/v0/"+base+"/"+table+"?"+urllib.parse.urlencode(args),headers={"Authorization":"Bearer "+token})
        with urllib.request.urlopen(req,timeout=7) as res:
            x=json.load(res)
        if not isinstance(x.get("records"),list):
            raise ValueError("PORTFOLIO_SCHEMA")
        records.extend(x["records"])
        offset=x.get("offset")
        if not offset:
            good,bad=confirmed_positions(records)
            return {"symbols":good,"unknown_count":bad,"complete":bad==0}
        if offset in seen:
            raise ValueError("PORTFOLIO_PAGINATION")
        seen.add(offset)
    raise ValueError("PORTFOLIO_PAGINATION")

def baseline(expected):
    def load(name):
        raw=(ROOT/"research"/name).read_bytes()
        sha=hashlib.sha1(b"blob "+str(len(raw)).encode()+b"\0"+raw).hexdigest()
        return json.loads(raw),sha
    reg,reg_sha=load("trend_registry.json")
    sector,sector_sha=load("trend_handoff.json")
    if validate_pair(reg,sector):
        raise ValueError("BASELINE_SECTOR_PAIR")
    if sector.get("trade_date")!=expected:
        raise ValueError("BASELINE_SECTOR_DATE")
    source={"trade_date":expected,"registry_blob_sha":reg_sha,"sector_handoff_blob_sha":sector_sha}
    # A validated sector publication with no eligible trends legitimately does
    # not publish a new buy handoff. Never read yesterday's file in that case.
    if not sector["signals"]:
        return {**source,"scope_status":"NO_ELIGIBLE_TREND","run_id":None,"symbols":[],"industries":{}}
    h,h_sha=load("trend_buy_handoff.json")
    f,formal_sha=load("trend_buy_formal_result.json")
    if h.get("trade_date")!=expected or h.get("shadow") is not False:
        raise ValueError("BASELINE_BUY_DATE_OR_MODE")
    if project(f,formal_sha,shadow=False)!=h:
        raise ValueError("BASELINE_BUY_PAIR")
    rows=validate_items(h)
    # Identity-only projection: neither historical trade plans nor v3 price forecasts enter intraday decisions.
    return {**source,"scope_status":"TOP1_AVAILABLE" if rows else "NO_TOP1",
            "run_id":h["source_run_id"],"buy_handoff_blob_sha":h_sha,"formal_result_blob_sha":formal_sha,
            "symbols":[symbol(x["code"]) for x in rows],
            "industries":{symbol(x["code"]):x.get("industry_name") for x in rows}}

def provider_stamp(value):
    if value is None or value in ("","-"):
        raise ValueError("PROVIDER_TIME_MISSING")
    v=str(value)
    if re.fullmatch(r"\d{12}|\d{14}",v):
        return dt.datetime.strptime(v,"%Y%m%d%H%M" if len(v)==12 else "%Y%m%d%H%M%S").replace(tzinfo=p.TZ)
    return dt.datetime.fromtimestamp(p.number(value),p.TZ)

def east_request(path,params):
    params={**params,"ut":UT}
    url="https://push2.eastmoney.com/api/qt/"+path+"?"+urllib.parse.urlencode(params,safe="+:!,")
    with EAST_LOCK:
        txt,received=p.get(url,referer="https://quote.eastmoney.com/")
    body=json.loads(txt)
    if body.get("rc")!=0 or not isinstance(body.get("data"),dict):
        raise ValueError("EAST_RESPONSE_DATA_MISSING")
    return body["data"],received

def east_quote(sym):
    market="1" if sym.startswith("sh") else "0"
    fields="f57,f58,f43,f44,f45,f46,f60,f47,f48,f50,f168,f86,f127"
    d,received=east_request("stock/get",{"secid":market+"."+sym[2:],"fields":fields,"fltt":"2","invt":"2"})
    if str(d.get("f57"))!=sym[2:]:
        raise ValueError("EAST_QUOTE_ID")
    stamp=provider_stamp(d.get("f86"))
    def optional(key):
        return None if d.get(key) in (None,"-","") else p.number(d[key])
    return {"source":"eastmoney","quote_at":stamp.isoformat(),"received_at":received.isoformat(),"quality":p.classify(stamp,received),
            "price":optional("f43"),"prev_close":optional("f60"),"volume_lots_candidate":optional("f47"),
            "amount_cny_candidate":optional("f48"),"volume_ratio_candidate":optional("f50"),
            "turnover_pct_candidate":optional("f168"),"provider_industry":d.get("f127")}

def locked_flow(sym):
    with EAST_LOCK:
        return p.eastmoney_flow(sym)

def component_calls(sym):
    return {"tencent_quote":lambda:p.quote("tencent",sym),"sina_quote":lambda:p.quote("sina",sym),
            "minute":lambda:p.minute(sym),"daily":lambda:p.daily(sym),"fund_flow":lambda:tencent_fund.fetch(sym),
            "same_time_history":lambda:p.five_day_history(sym),"east_quote":lambda:east_quote(sym)}

def data(c,key):
    return c.get(key,{}).get("data") or {}

def turnover_alignment(c):
    """Check cumulative endpoints in time order, with quote rounding and price bounds."""
    m=data(c,"minute")
    q=data(c,"tencent_quote")
    if q.get("quality")!="LIVE":
        q=data(c,"sina_quote")
    points=m.get("points") or []
    out={"status":"UNVERIFIED","reason":"QUOTE_OR_MINUTE_UNAVAILABLE"}
    if not points or q.get("quality")!="LIVE" or m.get("quality")!="LIVE":
        return out
    try:
        qt=dt.datetime.fromisoformat(q["quote_at"])
        mt=dt.datetime.fromisoformat(m["last_minute_at"])
        out.update(quote_at=qt.isoformat(),minute_at=mt.isoformat(),quote_source=q["source"])
        if qt.date()!=mt.date() or not 0<=(qt-mt).total_seconds()<=60:
            return {**out,"reason":"ENDPOINT_TIME_MISMATCH"}
        tencent=q["source"]=="tencent"
        v=p.number(q["volume_raw"])*(100 if tencent else 1)
        a=p.number(q["amount_raw"])*(10000 if tencent else 1)
        mv=p.number(points[-1]["cumulative_volume_raw"])*100
        ma=p.number(points[-1]["cumulative_amount_raw"])
        low,high=p.number(q["low"]),p.number(q["high"])
        if not (0<low<=high and min(v,a,mv,ma)>0):
            return {**out,"reason":"TURNOVER_OR_PRICE_INVALID"}
        # Tencent quote quantization: at most one lot / one ten-thousand-yuan unit.
        # A later cumulative quote can legitimately exceed the completed minute.
        ve,ae=(100,10000) if tencent else (0,2)
        tolerance=ae+ve*high+2
        dv,da=v-mv,a-ma
        out.update(quote_volume_shares=v,quote_amount_cny=a,minute_volume_shares=mv,minute_amount_cny=ma,
                   delta_volume_shares=dv,delta_amount_cny=da)
        if dv < -ve or da < -ae:
            return {**out,"reason":"CUMULATIVE_REVERSED"}
        if not (mv*low-2<=ma<=mv*high+2 and v*low-tolerance<=a<=v*high+tolerance
                and dv*low-tolerance<=da<=dv*high+tolerance):
            return {**out,"reason":"TURNOVER_PRICE_BOUND_FAILED"}
        return {**out,"status":"VERIFIED","reason":None}
    except (ValueError,TypeError,KeyError,OverflowError):
        return {**out,"reason":"TURNOVER_SCHEMA_INVALID"}

def metrics(c):
    m=data(c,"minute"); h=data(c,"same_time_history")
    points=m.get("points") or []
    alignment=turnover_alignment(c)
    units=alignment["status"]=="VERIFIED"
    result={"volume_units_crosschecked":units,"turnover_alignment":alignment,"same_time_volume_ratio":None,"same_time_sample_count":0,
            "vwap_candidate":None,"window_volume_lots":{"5":None,"15":None},
            "minute_missing_count":len(m.get("missing_minutes") or []),
            "minute_future_excluded_count":len(m.get("excluded_future_times") or [])}
    if not points or not units or m.get("quality")!="LIVE":
        return result
    last=points[-1]
    # A verified cumulative endpoint is usable even when a local earlier point is missing.
    result["vwap_candidate"]=last["cumulative_amount_raw"]/(last["cumulative_volume_raw"]*100) if last["cumulative_volume_raw"] else None
    # Only exact, contiguous windows inside a single trading session; no zero-fill or lunch bridging.
    end=dt.datetime.strptime(last["time"],"%H%M")
    by_time={x["time"]:x for x in points}
    start_session=dt.time(9,30) if end.time()<=dt.time(11,30) else dt.time(13,0)
    for n in (5,15):
        start=end-dt.timedelta(minutes=n)
        if start.time()<start_session:
            continue
        labels=[(start+dt.timedelta(minutes=i)).strftime("%H%M") for i in range(n+1)]
        if all(label in by_time and label not in (m.get("missing_minutes") or []) for label in labels):
            result["window_volume_lots"][str(n)]=last["cumulative_volume_raw"]-by_time[labels[0]]["cumulative_volume_raw"]
    # Historical cumulative lots are checked against the same provider's last-day daily volume.
    daily={x["date"]:x["volume_raw"] for x in data(c,"daily").get("bars",[])}
    samples=[]
    for session in h.get("sessions",[]):
        ps=session["points"]
        end=ps[-1]
        hist=daily.get(session["date"])
        if len(ps)<240 or end["time"]!="1500" or not hist or abs(end["volume_raw"]-hist)/hist>.02:
            continue
        row=next((x for x in ps if x["time"]==last["time"]),None)
        if row and row["volume_raw"]>0:
            samples.append(row["volume_raw"])
    result["same_time_sample_count"]=len(samples)
    if len(samples)>=3:
        result["same_time_volume_ratio"]=last["cumulative_volume_raw"]/statistics.median(samples)
    return result

def collect(symbols):
    out={sym:{} for sym in symbols}
    calls={sym:component_calls(sym) for sym in symbols}
    # Quotes first: do not request Sina for an accepted Tencent quote.
    with cf.ThreadPoolExecutor(max_workers=12) as pool:
        def select_quote(sym):
            fs=calls[sym]
            if "tencent_quote" not in fs:
                return
            c=out[sym]
            c["tencent_quote"]=wrapped(fs.pop("tencent_quote"))
            fallback=fs.pop("sina_quote",None)
            if data(c,"tencent_quote").get("quality") not in ("LIVE","SUSPENDED") and fallback:
                c["sina_quote"]=wrapped(fallback)
            else:
                c["sina_quote"]={"status":"skipped","reason":"PRIMARY_ACCEPTED"}
        for job in [pool.submit(select_quote,sym) for sym in symbols]:
            job.result()
        for sym in symbols:
            if any(data(out[sym],k).get("quality")=="SUSPENDED" for k in ("tencent_quote","sina_quote")):
                for k in calls[sym]:
                    out[sym][k]={"status":"skipped","reason":"SUSPENDED"}
                calls[sym].clear()
        tasks={pool.submit(wrapped,fn):(sym,k) for sym in symbols for k,fn in calls[sym].items()}
        for future in cf.as_completed(tasks):
            sym,k=tasks[future]; out[sym][k]=future.result()
    # A new minute can arrive after the initial quote; retry only its chosen source once.
    def align(sym,c):
        metric=metrics(c)
        if metric.get("turnover_alignment",{}).get("reason")=="ENDPOINT_TIME_MISMATCH":
            key=next((k for k in ("tencent_quote","sina_quote") if data(c,k).get("quality")=="LIVE"),None)
            if key:
                new=wrapped(lambda:p.quote(key.split("_")[0],sym))
                if new.get("data",{}).get("quality")=="LIVE":
                    c[key]=new
                    metric=metrics(c)
        return {"components":c,"metrics":metric}
    with cf.ThreadPoolExecutor(max_workers=4) as pool:
        futures={sym:pool.submit(align,sym,c) for sym,c in out.items()}
        rows={sym:job.result() for sym,job in futures.items()}
    # Validate primary against independently collected current quotes and turnover.
    # Only a rejected primary requests Eastmoney; never splice providers.
    def choose(sym,row):
        cs=row["components"]
        if any(data(cs,k).get("quality")=="SUSPENDED" for k in ("tencent_quote","sina_quote")):
            row["fund_provider_selection"]={"primary":"tencent","primary_status":"skipped","reason":"SUSPENDED","fallback_requested":False}
            row["fund_flow_evidence"]={"status":"NOT_APPLICABLE","reason":"SUSPENDED","windows":{}}
            return
        primary=data(cs,"fund_flow")
        result=wrapped(lambda:tencent_fund.evidence(data(cs,"minute"),primary,
            row["metrics"]["volume_units_crosschecked"],data(cs,"tencent_quote")))
        evidence=result.get("data",{})
        ok=evidence.get("status")=="TENCENT_TURNOVER_BOUNDED_CANDIDATE"
        row["fund_provider_selection"]={"primary":"tencent","primary_status":"accepted_candidate" if ok else "rejected",
            "primary_error":cs.get("fund_flow",{}).get("error") or result.get("error"),
            "primary_diagnostics":{k:v for k,v in evidence.items() if k!="windows"},
            "fallback_requested":not ok}
        if ok:
            row["fund_flow_evidence"]=evidence
            return
        cs["fund_flow"]=wrapped(lambda:locked_flow(sym))
        row["fund_provider_selection"]["fallback_status"]=cs["fund_flow"]["status"]
    with cf.ThreadPoolExecutor(max_workers=4) as pool:
        jobs=[pool.submit(choose,sym,row) for sym,row in rows.items()]
        for job in jobs: job.result()
    return rows

def summary(row):
    cs=row["components"]
    return {"components":{k:v["status"] for k,v in cs.items()},
            "errors":{k:v.get("error") for k,v in cs.items() if v["status"]!="ok"},
            "quote_quality":[data(cs,k).get("quality") for k in ("tencent_quote","sina_quote")],
            "minute_points":len(data(cs,"minute").get("points",[])),
            "minute_diagnostics":{k:data(cs,"minute").get(k) for k in ("received_at","last_minute_at","missing_minutes","excluded_future_times","excluded_invalid_times")},
            "flow_points":len(data(cs,"fund_flow").get("points",[])),
            "flow_diagnostics":{k:data(cs,"fund_flow").get(k) for k in ("received_at","last_minute_at","missing_minutes","excluded_future_times","excluded_invalid_times")},
            "daily_bars":len(data(cs,"daily").get("bars",[])),
            "metrics":row["metrics"],"historical_fund_flow_status":row.get("historical_fund_flow",{}).get("status"),
            "historical_fund_flow_days":len(row.get("historical_fund_flow",{}).get("data",{}).get("daily",[])),
            "crossday_records":len(row.get("crossday_context",[]))}


@lru_cache(maxsize=1)
def exchange_sessions():
    """Fetch the current published exchange-session calendar via existing Sina/AKShare source."""
    try:
        import akshare as ak
        frame=ak.tool_trade_date_hist_sina()
        sessions=tuple(sorted({dt.date.fromisoformat(str(value)[:10])
                               for value in frame["trade_date"]}))
        if len(sessions)<2 or any(day.weekday()>=5 for day in sessions):
            raise ValueError("INVALID_SESSION_CALENDAR")
        return sessions
    except Exception as exc:
        raise ValueError("EXCHANGE_CALENDAR_UNAVAILABLE") from exc

def covered_sessions(day):
    sessions=exchange_sessions()
    if not sessions[0]<=day<=sessions[-1]:
        raise ValueError("EXCHANGE_CALENDAR_DATE_UNVERIFIED")
    return sessions

def planned_slot(start):
    if start.weekday()>=5:
        return None
    for slot in p.SLOTS:
        scheduled=dt.datetime.combine(start.date(),dt.time.fromisoformat(slot),p.TZ)
        if 0<=(start-scheduled).total_seconds()<=150:
            return scheduled if start.date() in covered_sessions(start.date()) else None
    return None

def previous_session(day):
    sessions=covered_sessions(day)
    if day not in sessions:
        raise ValueError("REFERENCE_SESSION_NOT_IN_CALENDAR")
    index=sessions.index(day)
    if index==0:
        raise ValueError("PREVIOUS_SESSION_UNVERIFIED")
    return sessions[index-1].isoformat()

def stock_gate(row,expected,sym=None,sessions=(),events=()):
    row.pop("daily_gap_validation",None)
    c=row["components"]
    if any(data(c,k).get("quality")=="SUSPENDED" for k in ("tencent_quote","sina_quote")):
        return "SUSPENDED"
    live=[data(c,k) for k in ("tencent_quote","sina_quote") if data(c,k).get("quality")=="LIVE"]
    if not live:
        return "NO_TRADE_UNVERIFIED" if any(data(c,k).get("quality")=="NO_TRADE_UNVERIFIED" for k in ("tencent_quote","sina_quote")) else "QUOTE_UNAVAILABLE"
    if len(live)==2:
        a,b=live
        if abs(a["prev_close"]-b["prev_close"])>.005 or abs(a["price"]-b["price"])>max(.02,a["price"]*.005):
            return "QUOTE_CONFLICT"
    m=data(c,"minute")
    if m.get("quality")!="LIVE" or m.get("missing_minutes") or not m.get("points"):
        return "MINUTE_UNAVAILABLE"
    bars=data(c,"daily").get("bars") or []
    if len(bars)<30:
        return "DAILY_UNAVAILABLE"
    if bars[-1]["date"]!=expected:
        validation=suspension.validate_gap(sym,bars,expected,sessions,live,events)
        row["daily_gap_validation"]=validation
        if validation["status"]!="VERIFIED_FULL_SESSION_SUSPENSION":
            return "DAILY_UNAVAILABLE"
    return "CORE_VALID"

def market_breadth():
    d,received=east_request("ulist.np/get",{"secids":"1.000001,0.399001,0.899050","fltt":2,"fields":"f12,f14,f104,f105,f106,f124"})
    rows=d.get("diff")
    if isinstance(rows,dict):
        rows=list(rows.values())
    if not isinstance(rows,list) or not rows:
        raise ValueError("BREADTH_SCHEMA")
    out=[]
    for row in rows:
        if not all(type(row.get(k)) is int and row[k]>=0 for k in ("f104","f105","f106")):
            continue
        try:
            ts=provider_stamp(row.get("f124"))
        except (ValueError,TypeError,OverflowError,OSError):
            ts=None
        out.append({"code":row.get("f12"),"name":row.get("f14"),"up":row["f104"],"down":row["f105"],"flat":row["f106"],
                    "quote_at":ts.isoformat() if ts else None,"quality":p.classify(ts,received) if ts else "TIME_UNVERIFIED"})
    if not out:
        raise ValueError("BREADTH_EMPTY")
    return {"source":"eastmoney","scope":"provider_index_market_counts_not_all_A_verified","received_at":received.isoformat(),"rows":out}

# Public provider code/name seeds, verified against live identity before use.
# Seeds verified against the existing Eastmoney quote/member endpoints. All
# other names are discovered only when needed; these are proxies, not SW indices.
BOARD_SEEDS={"通信设备":"BK0448","元件":"BK0459","工业金属":"BK1287","炼化及贸易":"BK1274"}
FINE_BOARD_SEEDS={"印制电路板":"BK1340","通信线缆及配套":"BK1592"}
BOARD_CACHE_DAYS=30
BOARD_CACHE_LIMIT=64
BOARD_MEMBER_LIMIT=500

def direct_board_quotes(wanted):
    if not wanted:
        return {}
    d,received=east_request("ulist.np/get",{"secids":",".join("90."+code for code in sorted(set(wanted.values()))),
                              "fltt":2,"fields":"f12,f14,f3,f6,f62,f104,f105,f124"})
    items=d.get("diff") or []
    if isinstance(items,dict):
        items=list(items.values())
    out={}
    for x in items:
        name=x.get("f14"); code=x.get("f12")
        if wanted.get(name)!=code or not name:
            continue
        try:
            stamp=provider_stamp(x.get("f124"))
            if p.classify(stamp,received)!="LIVE":
                continue
            change=p.number(x["f3"])
        except (ValueError,KeyError,TypeError,OverflowError,OSError):
            continue
        out[name]={"source":"eastmoney","board_code":code,"name":name,
                   "change_pct_candidate":change,"amount_candidate":x.get("f6"),
                   "main_flow_candidate":x.get("f62"),"up":x.get("f104"),"down":x.get("f105"),
                   "quote_at":stamp.isoformat(),"quality":"LIVE","lookup":"direct_code_identity_checked"}
    return out

def discover_board_code(name):
    """Exact-name Eastmoney security search; reject stock, fuzzy and ambiguous matches."""
    if not isinstance(name,str) or not name or len(name)>64:
        raise ValueError("BOARD_NAME")
    url="https://searchapi.eastmoney.com/api/suggest/get?"+urllib.parse.urlencode(
        {"input":name,"type":"14","count":10,"token":"D43BF722C8E33BDC906FB84D85E326E8"})
    with EAST_LOCK:
        raw,_=p.get(url,referer="https://quote.eastmoney.com/")
    d=json.loads(raw).get("QuotationCodeTable",{}).get("Data")
    if d is None:
        return None
    if not isinstance(d,list):
        raise ValueError("BOARD_SEARCH_SCHEMA")
    candidates=set()
    for x in d:
        code=x.get("Code")
        if (x.get("Name")==name and isinstance(code,str) and re.fullmatch(r"BK\d{4}",code)
                and x.get("Classify")=="BK" and str(x.get("MktNum"))=="90"
                and x.get("QuoteID")=="90."+code):
            candidates.add(code)
    if len(candidates)>1:
        raise ValueError("BOARD_SEARCH_AMBIGUOUS")
    return next(iter(candidates),None)

def board_members(code):
    """Public constituent identity only. No constituent prices or index calculation."""
    if not re.fullmatch(r"BK\d{4}",code):
        raise ValueError("BOARD_CODE")
    members=set(); total=None
    for page in range(1,6):
        d,_=east_request("clist/get",{"pn":page,"pz":100,"po":1,"np":1,"fltt":2,
                                     "fid":"f12","fs":"b:"+code,"fields":"f12,f13,f14"})
        n=d.get("total")
        if type(n) is not int or not 0<n<=BOARD_MEMBER_LIMIT or (total is not None and total!=n):
            raise ValueError("BOARD_MEMBER_TOTAL")
        total=n
        items=d.get("diff")
        if isinstance(items,dict):
            items=list(items.values())
        if not isinstance(items,list) or not items:
            raise ValueError("BOARD_MEMBER_SCHEMA")
        before=len(members)
        for x in items:
            c=str(x.get("f12","")); market=str(x.get("f13",""))
            if not re.fullmatch(r"\d{6}",c) or market not in ("0","1"):
                raise ValueError("BOARD_MEMBER_ID")
            members.add(("sh" if market=="1" else "sz")+c)
        if len(members)==total:
            return sorted(members)
        if len(members)>total or len(members)==before:
            break
    raise ValueError("BOARD_MEMBER_INCOMPLETE")

def target_industries(rows,formal):
    """Formal candidate classification takes precedence; use existing public index for holdings."""
    out={sym:name for sym,name in formal.items() if sym in rows and isinstance(name,str) and name}
    try:
        index=json.loads((ROOT/"data/research/company_industry_index.json").read_text(encoding="utf-8"))
        companies=index["companies"]
        for sym in rows:
            item=companies.get(sym[2:],{})
            name=item.get("sw_level3_name")
            if sym not in out and item.get("mapping_status")=="mapped" and isinstance(name,str) and name:
                out[sym]=name
    except (OSError,ValueError,TypeError,KeyError,AttributeError):
        pass
    return out

def checked_board_cache(previous,today):
    """Reuse classification only, never the previous board quote or its live timestamp."""
    out={}
    try:
        day=dt.date.fromisoformat(today)
        for name,item in previous.get("board_mapping_cache",{}).items():
            if len(out)>=BOARD_CACHE_LIMIT:
                break
            try:
                code=item["board_code"]; verified=dt.date.fromisoformat(item["verified_on"])
                members=item.get("members",[])
                if (not isinstance(name,str) or not name or item["name"]!=name or
                        not re.fullmatch(r"BK\d{4}",code) or not 0<=(day-verified).days<=BOARD_CACHE_DAYS or
                        not isinstance(members,list) or len(members)>BOARD_MEMBER_LIMIT or
                        len(set(members))!=len(members) or any(not re.fullmatch(r"(sh|sz)\d{6}",x) for x in members)):
                    continue
                if item.get("kind") not in ("member_verified","provider_name") or (item["kind"]=="member_verified" and not members):
                    continue
                out[name]={"name":name,"board_code":code,"verified_on":verified.isoformat(),"kind":item["kind"],"members":members}
            except (ValueError,KeyError,TypeError,AttributeError):
                continue
    except (ValueError,TypeError,AttributeError):
        pass
    return out

# Reviewed SW2021 exact-name parent mappings, restricted to real-probed groups.
# Code/name/level are also validated at every quote request. Unknown groups stay missing.
SW_PARENT_QUOTES={
    "印制电路板":(("801083","元件",2),("801080","电子",1)),
    "通信线缆及配套":(("801102","通信设备",2),("801770","通信",1)),
    "铜":(("801055","工业金属",2),("801050","有色金属",1)),
    "炼油化工":(("801963","炼化及贸易",2),("801960","石油石化",1)),
    "分立器件":(("801081","半导体",2),("801080","电子",1)),
}

def parse_tencent_board_quotes(raw,received,wanted,today):
    out={}
    for code,name,level in wanted:
        sym="pt01"+code
        matches=re.findall(r'v_'+sym+r'="([^"]*)"',raw)
        if len(matches)!=1:
            continue
        fields=matches[0].split("~")
        try:
            if len(fields)<38 or fields[1]!=name or fields[2]!=sym[2:] or "BK-HY-"+str(level) not in fields:
                continue
            stamp=dt.datetime.strptime(fields[30],"%Y%m%d%H%M%S").replace(tzinfo=p.TZ)
            if received.date().isoformat()!=today or p.classify(stamp,received)!="LIVE":
                continue
            price,prev,pct,high,low,volume,amount=map(p.number,(fields[3],fields[4],fields[32],fields[33],fields[34],fields[36],fields[37]))
            if min(price,prev,high,low,volume,amount)<=0 or not low<=price<=high or abs((price/prev-1)*100-pct)>.015:
                continue
            out[code]={"source":"tencent","board_code":code,"name":name,"sw_level":level,
                       "change_pct_candidate":pct,"quote_at":stamp.isoformat(),"received_at":received.isoformat(),
                       "quality":"LIVE","lookup":"sw2021_parent_index_identity_checked"}
        except (ValueError,TypeError,IndexError,OverflowError):
            continue
    return out

def tencent_board_quotes(wanted,today):
    if not wanted:
        return {}
    # One bounded request; only unresolved targets, never the entire industry universe.
    if len(wanted)>10:
        raise ValueError("TENCENT_BOARD_LIMIT")
    raw,received=p.get("https://qt.gtimg.cn/q="+",".join("pt01"+code for code,_,_ in sorted(wanted)),"gb18030")
    return parse_tencent_board_quotes(raw,received,wanted,today)

def fill_tencent_board_fallback(related,industries,today):
    pending={sym:SW_PARENT_QUOTES[industries[sym]] for sym,row in related.items()
             if row["status"]=="UNRESOLVED" and industries.get(sym) in SW_PARENT_QUOTES}
    if not pending:
        return {"status":"not_needed","requested":0,"resolved":0}
    wanted={entry for entries in pending.values() for entry in entries}
    result=wrapped(lambda:tencent_board_quotes(wanted,today))
    quotes=result.get("data",{})
    resolved=0
    for sym,entries in pending.items():
        for code,name,level in entries:
            q=quotes.get(code)
            if q and q.get("quality")=="LIVE" and q.get("name")==name and q.get("sw_level")==level:
                related[sym]={"taxonomy":"tencent_SW"+str(level)+"_parent_proxy_not_SW3",
                              "data":q,"status":"PROXY_ONLY"}
                resolved+=1
                break
    return {"status":result["status"],"requested":len(pending),"resolved":resolved,
            "error":result.get("error")}

def resolve_board_context(rows,formal,previous,indexes,today):
    industries=target_industries(rows,formal)
    provider={}
    for sym,row in rows.items():
        q=data(row["components"],"east_quote")
        name=q.get("provider_industry")
        if q.get("quality")=="LIVE" and isinstance(name,str) and name:
            provider[sym]=name
    cache=checked_board_cache(previous,today)
    fine=set(industries.values())
    # The broad fallback is the vendor's own live industry name. Normalize only
    # terminal Roman levels for this fallback, never for SW3 fine matching.
    broad={re.sub(r"[ⅠⅡⅢⅣⅤ]+$","",n).strip() for n in provider.values()}
    seeds={**BOARD_SEEDS,**FINE_BOARD_SEEDS}
    wanted={name:seeds.get(name) or cache.get(name,{}).get("board_code")
            for name in sorted(fine|broad) if name}
    unknown=[name for name in wanted if not wanted[name]]
    discovery={"status":"not_needed","attempted":0,"matched":0}
    # No full directory scan on each round. Discover only a bounded number of
    # new names (fine first), then query the resulting codes in a single batch.
    # A provider search failure never blocks the already known mappings.
    unknown=sorted(unknown,key=lambda n:(n not in fine,n))[:4]
    if unknown:
        with cf.ThreadPoolExecutor(max_workers=2) as pool:
            found=dict(zip(unknown,pool.map(lambda n:wrapped(lambda:discover_board_code(n)),unknown)))
        for name,result in found.items():
            if result.get("data"):
                wanted[name]=result["data"]
        discovery={"status":"ok" if all(x["status"]=="ok" for x in found.values()) else "partial",
                   "attempted":len(unknown),"matched":sum(bool(x.get("data")) for x in found.values())}
    wanted={name:code for name,code in wanted.items() if code}
    checks=[]
    for name in sorted(fine,key=lambda n:(n not in FINE_BOARD_SEEDS,n)):
        code=wanted.get(name)
        if not code:
            continue
        targets={sym for sym,n in industries.items() if n==name}
        old=cache.get(name,{})
        if old.get("board_code")==code and old.get("kind")=="member_verified" and targets.issubset(old.get("members",[])):
            continue
        if len(checks)<4:
            checks.append((name,code,targets))
    # Only fetch public member identities for uncached/new/expired classifications.
    # No whole-industry quote scan and no member-price queries.
    member_results={}
    if checks:
        with cf.ThreadPoolExecutor(max_workers=2) as pool:
            found=pool.map(lambda item:wrapped(lambda:board_members(item[1])),checks)
            member_results={item[0]:(item,result) for item,result in zip(checks,found)}
    # Quote request is last so the board timestamp is as fresh as possible.
    direct=wrapped(lambda:direct_board_quotes(wanted))
    quotes=direct.get("data",{})
    for name,(item,result) in member_results.items():
        _,code,targets=item
        if result["status"]!="ok":
            continue
        members=result.get("data",[])
        if not targets.intersection(members):
            # A successful current member list disproves an obsolete cached match.
            cache.pop(name,None)
        elif name in quotes and quotes[name]["board_code"]==code:
            cache[name]={"name":name,"board_code":code,"verified_on":today,"kind":"member_verified","members":members}
    for name in broad:
        if name in quotes and (name not in cache or cache[name]["board_code"]!=quotes[name]["board_code"]):
            cache[name]={"name":name,"board_code":quotes[name]["board_code"],"verified_on":today,"kind":"provider_name","members":[]}
    related={}
    for sym in rows:
        n=industries.get(sym); record=cache.get(n,{})
        quote=quotes.get(n)
        if (quote and record.get("kind")=="member_verified" and record.get("board_code")==quote["board_code"]
                and sym in record.get("members",[])):
            related[sym]={"taxonomy":"eastmoney_fine_member_verified_proxy_not_SW3","data":quote,"status":"ok"}
            continue
        original=provider.get(sym)
        name=re.sub(r"[ⅠⅡⅢⅣⅤ]+$","",original).strip() if original else None
        if name in quotes:
            related[sym]={"taxonomy":"eastmoney_proxy_not_SW3" if name==original else "eastmoney_normalized_name_proxy_not_SW3",
                          "data":quotes[name],"status":"ok"}
            continue
        bank=indexes.get("sz399986",{})
        if ("银行" in (name or "") or "银行" in (n or "")) and bank.get("status")=="ok" and bank.get("data",{}).get("quality")=="LIVE":
            related[sym]={"taxonomy":"CSI_BANK_PROXY_NOT_SW3","data":bank["data"],"status":"PROXY_ONLY"}
        else:
            related[sym]={"taxonomy":"UNRESOLVED","data":None,"status":"UNRESOLVED"}
    fallback=fill_tencent_board_fallback(related,industries,today)
    cache={name:item for name,item in sorted(cache.items(),key=lambda x:(x[1]["verified_on"],x[0]),reverse=True)[:BOARD_CACHE_LIMIT]}
    return {"related":related,"tencent_fallback":fallback,"cache":cache,"direct_status":direct["status"],"discovery":discovery,
            "member_checks":{"attempted":len(checks),"successful":sum(r["status"]=="ok" for _,r in member_results.values())},
            "direct_error":direct.get("error")}

def parse_flow_anchor(x,received,fields,stamp_field,source):
    stamp=provider_stamp(x[stamp_field])
    row={"quote_at":stamp.isoformat(),"quality":p.classify(stamp,received),
         "received_at":received.isoformat(),"source":source}
    for key,field in fields.items():
        row[key]=p.number(x[field])
    if row["quality"]!="LIVE" or row["amount_cny"]<=0:
        raise ValueError("FLOW_ANCHOR_NOT_LIVE")
    if abs(row["main_net"]-row["large_net"]-row["super_net"])>max(100,abs(row["main_net"])*.001):
        raise ValueError("FLOW_ANCHOR_CLASSIFICATION")
    # Live category totals can update asynchronously (observed in matching batch/single samples).
    # Retain the residual for audit, reject material imbalance; do not apply this
    # live tolerance to completed-day reconciliation.
    row["balance_residual_cny"]=row["main_net"]+row["mid_net"]+row["small_net"]
    if abs(row["balance_residual_cny"])>max(100,row["amount_cny"]*.0001):
        raise ValueError("FLOW_ANCHOR_BALANCE")
    if any(abs(row[k])>row["amount_cny"] for k in context_quality.FLOW_KEYS):
        raise ValueError("FLOW_ANCHOR_AMOUNT")
    return row

def live_flow_anchors(symbols):
    if not symbols:
        return {}
    secids=",".join(("1." if sym.startswith("sh") else "0.")+sym[2:] for sym in symbols)
    d,received=east_request("ulist.np/get",{"secids":secids,"fltt":2,
                   "fields":"f12,f13,f6,f62,f66,f72,f78,f84,f124"})
    items=d.get("diff") or []
    if isinstance(items,dict):
        items=list(items.values())
    out={}
    for x in items:
        try:
            sym={0:"sz",1:"sh"}[int(x["f13"])]+str(x["f12"])
            if sym not in symbols:
                continue
            out[sym]=parse_flow_anchor(x,received,{"amount_cny":"f6","main_net":"f62","super_net":"f66",
                "large_net":"f72","mid_net":"f78","small_net":"f84"},"f124","eastmoney_ulist")
        except (ValueError,KeyError,TypeError,OverflowError,OSError):
            continue
    return out

def single_flow_anchor(sym):
    d,received=east_request("stock/get",{"secid":("1." if sym.startswith("sh") else "0.")+sym[2:],
        "fields":"f57,f86,f48,f137,f140,f143,f146,f149","fltt":"2","invt":"2"})
    if str(d.get("f57"))!=sym[2:]:
        raise ValueError("FLOW_ANCHOR_IDENTITY")
    return parse_flow_anchor(d,received,{"amount_cny":"f48","main_net":"f137","super_net":"f140",
        "large_net":"f143","mid_net":"f146","small_net":"f149"},"f86","eastmoney_stock_get")

def anchor_alignment(row,anchor):
    try:
        cs=row["components"]
        flow=data(cs,"fund_flow")
        minute=data(cs,"minute")
        if flow.get("quality")!="LIVE" or minute.get("quality")!="LIVE":
            return False
        end=min(dt.datetime.fromisoformat(flow["last_minute_at"]),dt.datetime.fromisoformat(minute["last_minute_at"]))
        stamp=dt.datetime.fromisoformat(anchor["quote_at"])
        return anchor.get("quality")=="LIVE" and 0<=(stamp-end).total_seconds()<=60
    except (KeyError,TypeError,ValueError):
        return False

def resolve_flow_anchors(rows):
    # Query after live components, then only supplement missing/misaligned names.
    # An expired common endpoint cannot be rescued by a later quote.
    rows={sym:row for sym,row in rows.items() if data(row["components"],"fund_flow").get("source")=="eastmoney"}
    if not rows:
        return {}
    batch=wrapped(lambda:live_flow_anchors(sorted(rows)))
    candidates=batch.get("data",{})
    out={sym:anchor for sym,anchor in candidates.items() if anchor_alignment(rows[sym],anchor)}
    missing=[]
    for sym,row in rows.items():
        if sym in out:
            continue
        try:
            cs=row["components"]
            end=min(dt.datetime.fromisoformat(data(cs,"fund_flow")["last_minute_at"]),
                    dt.datetime.fromisoformat(data(cs,"minute")["last_minute_at"]))
            if 0<=(p.now()-end).total_seconds()<=60:
                missing.append(sym)
        except (KeyError,TypeError,ValueError):
            continue
    with cf.ThreadPoolExecutor(max_workers=2) as pool:
        jobs={sym:pool.submit(wrapped,lambda sym=sym:single_flow_anchor(sym)) for sym in missing}
        for sym,job in jobs.items():
            anchor=job.result().get("data",{})
            if anchor_alignment(rows[sym],anchor):
                out[sym]=anchor
    return out

def usable_fund_context(row):
    """Transport success is not usable financial evidence."""
    evidence=row.get("fund_flow_evidence",{})
    return (evidence.get("status") in ("LIVE_CROSSCHECKED_CANDIDATE","TENCENT_TURNOVER_BOUNDED_CANDIDATE")
            and bool(evidence.get("windows")))

def main():
    start=p.now()
    try:
        slot=planned_slot(start)
        if slot is None:
            print("FOCUS_SKIP_NON_TRADING_DAY_OR_SLOT")
            return
        expected=previous_session(start.date())
    except ValueError as exc:
        raise SystemExit("FOCUS_CALENDAR_BLOCKED:"+str(exc)) from exc
    if not 0<=(p.now()-slot).total_seconds()<=150:
        print("FOCUS_SKIP_SLOT_EXPIRED_AFTER_CALENDAR")
        return
    if not expected:
        raise SystemExit("EXPECTED_BASELINE_DATE_REQUIRED")
    today=start.date().isoformat()
    previous=history.previous_snapshot(ROOT,today)
    # History is optional context; run it in parallel with live quote collection
    # rather than extending the critical quote collection path serially.
    with cf.ThreadPoolExecutor(max_workers=6) as pool, cf.ThreadPoolExecutor(max_workers=4) as hist_pool:
        bf=pool.submit(wrapped,lambda:baseline(expected))
        hf=pool.submit(wrapped,holdings)
        breadthf=pool.submit(wrapped,market_breadth)
        activityf=pool.submit(wrapped,context_quality.market_activity)
        idxf={sym:pool.submit(wrapped,lambda sym=sym:p.quote("sina",sym)) for sym in INDEXES}
        b=bf.result(); h=hf.result()
        public=set(b.get("data",{}).get("symbols",[]))
        private=set(h.get("data",{}).get("symbols",[]))
        targets=sorted(public|private)
        try:
            dates=history.session_dates(covered_sessions(dt.date.fromisoformat(expected)),expected)
            frozen_rows=history.frozen_histories(ROOT,expected,targets,dates,b.get("data",{}).get("run_id"))
        except (ValueError,TypeError,KeyError):
            dates=[]; frozen_rows={}
        histories={sym:hist_pool.submit(wrapped,lambda sym=sym:history.resolve_history(sym,dates,today,frozen_rows,previous)) for sym in targets} if dates else {}
        rows=collect(targets)
        anchorf=pool.submit(wrapped,lambda:resolve_flow_anchors(rows))
        indexes={sym:f.result() for sym,f in idxf.items()}
        boardf=pool.submit(wrapped,lambda:resolve_board_context(rows,b.get("data",{}).get("industries",{}),previous,indexes,today))
        activity=activityf.result()
        anchors=anchorf.result()
        breadth=breadthf.result()
        board=boardf.result()
        for sym,row in rows.items():
            row["historical_fund_flow"]=histories[sym].result() if sym in histories else {"status":"failed","error":"HISTORY_CALENDAR_UNAVAILABLE"}
    archive,contexts,archive_status=history.archive_context(ROOT,previous,today,rows)
    for sym,row in rows.items():
        row["crossday_context"]=contexts.get(sym,[])
        hist=row["historical_fund_flow"].get("data",{})
        live=data(row["components"],"fund_flow")
        if row.get("fund_flow_evidence",{}).get("status")=="NOT_APPLICABLE":
            anchor={}
        elif live.get("source")=="tencent":
            anchor=live.get("summary_anchor",{})
        else:
            anchor=anchors.get("data",{}).get(sym,{})
            evidence=wrapped(lambda:context_quality.flow_evidence(data(row["components"],"minute"),live,anchor,row["metrics"]["volume_units_crosschecked"]))
            row["fund_flow_evidence"]=evidence.get("data",{"status":"UNVERIFIED","error":evidence.get("error")})
        row["fund_flow_live_anchor"]=anchor
        row["fund_flow_comparability"]={"historical_provider":hist.get("provider"),"intraday_provider":live.get("source"),
            "same_provider":bool(hist and live and hist.get("provider")==live.get("source")),
            "merge_allowed":False,"reason":"Completed-session and intraday semantics separate; live cumulative semantics not yet verified"}
    if archive is not None:
        # Only public previous-scan observations; no new personalized research or orders.
        target=ROOT/"research/intraday_crossday_archive.json"
        if archive!=history.load(target):
            Path("focus_trial_archive.json").write_text(json.dumps(archive,ensure_ascii=False,indent=2,allow_nan=False)+"\n",encoding="utf-8")
    # Publish public market quotes only, without position quantities, cost, personal plans,
    # or a role tag on individual stocks. Target codes still permit inference of holdings.
    board_data=board.get("data",{})
    related=board_data.get("related",{sym:{"taxonomy":"UNRESOLVED","data":None,"status":"UNRESOLVED"} for sym in rows})
    # Keep the market baseline unchanged. Only a trailing per-stock gap can
    # qualify, with independent, dated full-session suspension evidence.
    sessions=covered_sessions(start.date())
    events=suspension.official_events(ROOT/"research/intraday_suspension_evidence.json")
    for sym,row in rows.items():
        row["core_gate"]=stock_gate(row,expected,sym,sessions,events)
    unresolved=[sym for sym,row in rows.items()
                if row.get("daily_gap_validation",{}).get("status")=="UNVERIFIED_SUSPENSION"]
    if unresolved:
        # One bounded metadata request for unresolved targets only; never refresh quotes.
        extra=suspension.provider_events(unresolved,expected)
        for sym in unresolved:
            rows[sym]["core_gate"]=stock_gate(rows[sym],expected,sym,sessions,events+extra)
    valid_count=sum(row["core_gate"]=="CORE_VALID" for row in rows.values())
    no_targets=not rows and b["status"]=="ok" and h["status"]=="ok" and h["data"]["complete"]
    suspended_count=sum(row["core_gate"]=="SUSPENDED" for row in rows.values())
    status="NO_TARGETS" if no_targets else ("PARTIAL" if valid_count or suspended_count else "FAILED")
    if b["status"]=="ok" and h["status"]=="ok" and h["data"]["complete"] and rows and valid_count==len(rows) and breadth["status"]=="ok" and all(r["status"]=="ok" and r["data"].get("quality")=="LIVE" for r in related.values()) and all(usable_fund_context(row) and row["metrics"]["same_time_sample_count"]>=3 for row in rows.values()):
        status=history.FOCUS_COMPLETE_STATUS
    # The only portfolio metadata is source availability; never embed private records.
    result={"schema_version":history.FOCUS_SCHEMA_VERSION,"result_kind":history.FOCUS_RESULT_KIND,"mode":history.FOCUS_MODE,
            "slot":slot.isoformat(),"expected_baseline_date":expected,
            "run_id":str(os.environ.get("GITHUB_RUN_ID"))+"-"+str(os.environ.get("GITHUB_RUN_ATTEMPT","1")),
            "started_at":start.isoformat(),"finished_at":p.now().isoformat(),"trade_date":str(start.date()),
            "baseline":b if b["status"]=="ok" else {"status":"failed","error":b.get("error","BASELINE_UNAVAILABLE")},
            "holdings_source_status":"COMPLETE" if h["status"]=="ok" and h["data"]["complete"] else ("PARTIAL" if h["status"]=="ok" else "UNAVAILABLE"),
            "stocks":rows,"market_indexes":indexes,"market_breadth":breadth,
            "market_activity_candidate":activity,"board_source_status":board_data.get("direct_status","failed"),
            "board_mapping_cache":board_data.get("cache",checked_board_cache(previous,today)),
            "board_discovery":board_data.get("discovery",{"status":"failed"}),
            "board_tencent_fallback":board_data.get("tencent_fallback",{"status":"failed"}),
            "board_member_checks":board_data.get("member_checks",{}),
            "flow_anchor_status":anchors["status"],"flow_anchor_valid_count":len(anchors.get("data",{})),
            "flow_tencent_bounded_anchor_count":sum(r.get("fund_flow_evidence",{}).get("status")=="TENCENT_TURNOVER_BOUNDED_CANDIDATE" for r in rows.values()),
            "board_source_error":board.get("error") or board_data.get("direct_error"),
            "related_boards":related,"status":status,"live_core_valid_count":valid_count,
            "crossday_archive_status":archive_status,"completed_history_baseline":expected,
            "publication_prepared_at":p.now().isoformat(),"research_only":True}
    assert set(result["stocks"])==public|private
    text=json.dumps(result,ensure_ascii=False,allow_nan=False,separators=(",",":"))
    assert json.loads(text)==result
    Path("focus_trial_public.json").write_text(text,encoding="utf-8")
    assert json.loads(Path("focus_trial_public.json").read_text())==result
    print("FOCUS_TRIAL_SUMMARY "+json.dumps({k:v for k,v in result.items() if k not in ("stocks","market_indexes","market_breadth","related_boards")},ensure_ascii=False))
    print("FOCUS_TRIAL_COMPONENTS "+json.dumps({"stock_count":len(rows),"stock_components":{s:summary(r) for s,r in rows.items()},"indexes":{s:{"status":r["status"],"quality":r.get("data",{}).get("quality")} for s,r in indexes.items()},"board_status":{s:r["status"] for s,r in related.items()}},ensure_ascii=False))

if __name__=="__main__":
    main()
