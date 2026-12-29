"""Scheduled intraday collector: real public quotes, private portfolio never printed."""
from __future__ import annotations
import concurrent.futures as cf
import datetime as dt
from decimal import Decimal
import hashlib
from functools import lru_cache
import json
import math
import os
from pathlib import Path
import re
import statistics
import threading
import time
import urllib.parse
import urllib.request
import intraday_market_sources as p
import intraday_focus_history as history
from intraday_focus_view import same_time_samples
import intraday_suspension as suspension
import intraday_context_quality as context_quality
import intraday_tencent_fund as tencent_fund
from trend_buy_handoff import monitoring_items
from validate_trend_publication_pair import validate as validate_pair

ROOT=Path(__file__).resolve().parents[1]
INDEXES={"sh000001":"上证指数","sz399001":"深证成指","sz399006":"创业板指"}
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
    rows=monitoring_items(f,formal_sha,h)
    # A same-day upstream revision must not silently revive a locked old buy roster.
    provenance=f.get("fresh_mainline_provenance")
    if not isinstance(provenance,dict) or provenance.get("industry_handoff_sha")!=sector_sha:
        raise ValueError("BASELINE_BUY_UPSTREAM_VERSION_MISMATCH")
    # Formal identity and provenance only.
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

def locked_flow(sym):
    with EAST_LOCK:
        return p.eastmoney_flow(sym)

def component_calls(sym):
    return {"tencent_quote":lambda:p.quote("tencent",sym),"sina_quote":lambda:p.quote("sina",sym),
            "minute":lambda:p.minute(sym),"daily":lambda:p.daily(sym),"fund_flow":lambda:tencent_fund.fetch(sym),
            "day_sessions":lambda:p.fetch_day_sessions(sym)}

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
    m=data(c,"minute")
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
    _,samples=same_time_samples(c)
    result["same_time_sample_count"]=len(samples)
    if len(samples)>=3:
        result["same_time_volume_ratio"]=last["cumulative_volume_raw"]/statistics.median(samples)
    return result

def east_minute(sym):
    body,received=east_request("stock/trends2/get",{
        "secid":("1." if sym.startswith("sh") else "0.")+sym[2:],"ndays":1,"iscr":0,
        "fields1":"f1,f2,f3,f4,f5,f6,f7,f8,f9,f10,f11,f12,f13",
        "fields2":"f51,f52,f53,f54,f55,f56,f57,f58"})
    return p.parse_east_minute(body,received,sym)


def complete_minute(m):
    return m.get("quality")=="LIVE" and not m.get("missing_minutes") and bool(m.get("points"))


def check_backup_bounds(m,q):
    # In addition to normal endpoint alignment, reject impossible intraday jumps.
    low,high=p.number(q["low"]),p.number(q["high"])
    v=a=0
    for point in m["points"]:
        shares=p.number(point["cumulative_volume_raw"])*100
        amount=p.number(point["cumulative_amount_raw"])
        dv,da=shares-v,amount-a
        # A difference of two rounded cumulative lots can be off by up to one lot.
        if not (low<=point["price"]<=high and max(0,dv-100)*low-2<=da<=(dv+100)*high+2):
            raise ValueError("MINUTE_PRICE_BOUND_FAILED")
        v,a=shares,amount
    return True


def aligned_components(sym,c):
    # Extract historical and current sessions independently from the same HTTP response.
    days=c.pop("day_sessions",None)
    if days is not None:
        c["same_time_history"]=wrapped(lambda:p.parse_day_history(*days["data"])) if "data" in days else days
    key=next((k for k in ("tencent_quote","sina_quote") if data(c,k).get("quality")=="LIVE"),None)
    refreshed=False

    def aligned(candidate):
        nonlocal refreshed
        metric=metrics(candidate)
        if key and not refreshed and metric.get("turnover_alignment",{}).get("reason")=="ENDPOINT_TIME_MISMATCH":
            refreshed=True
            new=wrapped(lambda:p.quote(key.split("_")[0],sym))
            if new.get("data",{}).get("quality")=="LIVE":
                candidate[key]=new
                metric=metrics(candidate)
        return metric

    row={"components":c,"metrics":aligned(c)}
    if not key or "minute" not in c or complete_minute(data(c,"minute")):
        return row
    # Never splice sources. A failed backup leaves the original data and gate intact.
    attempts={"minute/query":c["minute"].get("error") or "INCOMPLETE_OR_STALE"}
    row["minute_provider_selection"]={"selected":None,"rejected":attempts}
    for endpoint in ("day/query","stock/trends2/get"):
        if endpoint=="day/query":
            if not days or "data" not in days:
                attempts[endpoint]=(days or {}).get("error") or "UNAVAILABLE"
                continue
            backup=wrapped(lambda:p.day_minute(*days["data"]))
        else:
            backup=wrapped(lambda:east_minute(sym))
        m=backup.get("data",{})
        if not complete_minute(m):
            attempts[endpoint]=backup.get("error") or "INCOMPLETE_OR_STALE"
            continue
        candidate={**c,"minute":backup}
        metric=aligned(candidate)
        if not metric["volume_units_crosschecked"]:
            attempts[endpoint]=metric["turnover_alignment"]["reason"]
            continue
        check=wrapped(lambda:check_backup_bounds(m,data(candidate,key)))
        if check["status"]!="ok":
            attempts[endpoint]=check["error"]
            continue
        row.update(components=candidate,metrics=metric)
        row["minute_provider_selection"]["selected"]=endpoint
        break
    return row


def collect(symbols, *, opening_primaries=None, isolated_primaries=None):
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
    with cf.ThreadPoolExecutor(max_workers=4) as pool:
        futures={sym:pool.submit(aligned_components,sym,c) for sym,c in out.items()}
        rows={sym:job.result() for sym,job in futures.items()}
    # Validate primary against independently collected current quotes and turnover.
    # An isolated window must not preempt a regular Eastmoney window.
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
        regular=evidence.get("status")=="TENCENT_TURNOVER_BOUNDED_CANDIDATE"
        ok=regular and bool(evidence.get("windows"))
        isolated=evidence.get("status")==context_quality.ISOLATED_WINDOWS
        if regular:
            primary_status="accepted_candidate" if ok else "no_valid_window"
        else:
            primary_status="isolated_candidate" if isolated else "rejected"
        row["fund_provider_selection"]={"primary":"tencent","primary_status":primary_status,
            "primary_error":cs.get("fund_flow",{}).get("error") or result.get("error"),
            "primary_diagnostics":{k:v for k,v in evidence.items() if k not in ("windows","auxiliary_windows")},
            "fallback_requested":not ok}
        if ok:
            row["fund_flow_evidence"]=evidence
            return
        # Keep the original component in memory only. Never suppress the fallback.
        if isolated and isolated_primaries is not None:
            isolated_primaries[sym]=(cs["fund_flow"],evidence)
        if opening_primaries is not None and evidence.get("reason")=="CUMULATIVE_SEMANTICS_UNVERIFIED":
            opening_primaries[sym]=cs["fund_flow"]
        cs["fund_flow"]=wrapped(lambda:locked_flow(sym))
        row["fund_provider_selection"]["fallback_status"]=cs["fund_flow"]["status"]
    with cf.ThreadPoolExecutor(max_workers=4) as pool:
        jobs=[pool.submit(choose,sym,row) for sym,row in rows.items()]
        for job in jobs: job.result()
    return rows

def history_result(sym, dates, today, frozen_rows, previous):
    errors = {}
    result = wrapped(lambda: history.resolve_history(sym, dates, today, frozen_rows, previous, errors))
    if errors:
        result["source_errors"] = errors
    return result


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
            "historical_fund_flow_errors":row.get("historical_fund_flow",{}).get("source_errors",{}),
            "crossday_records":len(row.get("crossday_context",[]))}


def exchange_sessions():
    """Fetch the current published exchange-session calendar via existing Sina/AKShare source."""
    try:
        sessions=tuple(sorted({dt.date.fromisoformat(str(value)[:10]) for value in p.sina_sessions()}))
        if len(sessions)<2 or any(day.weekday()>=5 for day in sessions):
            raise ValueError("INVALID_SESSION_CALENDAR")
        return sessions
    except Exception as exc:
        raise ValueError("EXCHANGE_CALENDAR_UNAVAILABLE") from exc

@lru_cache(maxsize=1)
def session_calendar(day):
    """Select one calendar for the entire run, including holidays and prior closes."""
    try:
        sessions=exchange_sessions()
        if not sessions[0]<=day<=sessions[-1]:
            raise ValueError("EXCHANGE_CALENDAR_DATE_UNVERIFIED")
        return sessions,"sina"
    except ValueError as primary:
        try:
            return p.szse_sessions(day),"szse"
        except Exception as exc:
            raise ValueError(f"{primary};SZSE_CALENDAR_FAILED:{type(exc).__name__}") from None

def planned_slot(start):
    if start.weekday()>=5:
        return None
    for slot in p.SLOTS:
        scheduled=dt.datetime.combine(start.date(),dt.time.fromisoformat(slot),p.TZ)
        if 0<=(start-scheduled).total_seconds()<=150:
            return scheduled if start.date() in session_calendar(start.date())[0] else None
    return None

def previous_session(day):
    sessions,_=session_calendar(day)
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
    if not complete_minute(m):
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


def restore_daily(sym,row,expected,sessions):
    if row["core_gate"]!="DAILY_UNAVAILABLE":
        return
    if row.get("daily_gap_validation",{}).get("status")=="CONFLICTING_SUSPENSION_EVIDENCE":
        return
    cs=row["components"]
    quote=next(data(cs,k) for k in ("tencent_quote","sina_quote") if data(cs,k).get("quality")=="LIVE")
    backup=wrapped(lambda:p.sina_daily(sym,expected,sessions,quote))
    reason=cs.get("daily",{}).get("error") or "DAILY_UNAVAILABLE"
    row["daily_fallback"]={"source":"sina","reason":reason,"status":backup["status"]}
    if backup["status"]!="ok":
        row["daily_fallback"]["error"]=backup["error"]
        return
    cs["daily"]=backup
    row["core_gate"]=stock_gate(row,expected,sym,sessions)
    row["metrics"]=metrics(cs)


def restore_same_time(sym,row,previous,slot,expected):
    """Only prior complete days from an earlier formal slot of this same day."""
    if (row["core_gate"]!="CORE_VALID" or row["metrics"]["same_time_sample_count"]>=3
            or not row["metrics"]["volume_units_crosschecked"]
            or previous.get("trade_date")!=slot.date().isoformat()
            or previous.get("expected_baseline_date")!=expected):
        return
    try:
        old=previous["stocks"][sym]
        old_cs=old["components"]
        history_data=data(old_cs,"same_time_history")
        received=dt.datetime.fromisoformat(history_data["received_at"])
        if (old["core_gate"]!="CORE_VALID" or old_cs["same_time_history"]["status"]!="ok"
                or history_data["source"]!="tencent" or received.date()!=slot.date()
                or not received<=dt.datetime.fromisoformat(previous["finished_at"])<slot
                or not any(data(old_cs,k).get("symbol")==sym for k in ("tencent_quote","sina_quote"))):
            return
        cs=row["components"]
        recent={b["date"] for b in data(cs,"daily")["bars"][-5:]}
        sessions=history_data["sessions"]
        dates=[s["date"] for s in sessions]
        if dates!=sorted(set(dates)) or not set(dates)<=recent or dates[-1]!=expected:
            return
        required=set(p.completed_minute_labels(slot.replace(hour=15,minute=1)))
        for session in sessions:
            points=session["points"]
            times=[pt["time"] for pt in points]
            volumes=[p.number(pt["volume_raw"]) for pt in points]
            if (times!=sorted(set(times)) or set(times)-{"0930","1300"}!=required
                    or volumes!=sorted(volumes) or min(volumes)<0):
                return
        # Recompute at the NEW minute and against this round's verified daily bars.
        backup={"status":"ok","data":{**history_data,"cached_from_run":previous["run_id"]}}
        updated=metrics({**cs,"same_time_history":backup})
        if updated["same_time_sample_count"]>=3:
            backup["fallback_reason"]=cs.get("same_time_history",{}).get("error") or "INSUFFICIENT_SAMPLES"
            cs["same_time_history"]=backup
            row["metrics"]=updated
    except (ValueError,TypeError,KeyError,IndexError,OverflowError,AttributeError):
        return


BREADTH_MARKETS={"sh000001":"上证指数","sz399001":"深证成指","bj899050":"北证50"}

def breadth_result(source,received,rows):
    # The two providers count different universes. Never fill a gap across providers.
    by_code={r["code"]:r for r in rows}
    if not {"000001","399001"} <= by_code.keys():
        raise ValueError("BREADTH_SH_SZ_INCOMPLETE")
    totals={k:sum(by_code[code][k] for code in ("000001","399001")) for k in ("up","down","flat")}
    totals["up_ratio"]=totals["up"]/sum(totals.values())
    return {"source":source,"scope":"provider_index_market_counts_not_all_A_verified",
            "received_at":received.isoformat(),"rows":rows,"sh_sz":totals}

def sina_market_batch():
    symbols=list(dict.fromkeys([*INDEXES,*BREADTH_MARKETS]))
    query=",".join(symbols+[sym+"_zdp" for sym in BREADTH_MARKETS])
    return p.get("https://hq.sinajs.cn/list="+query,"gb18030","https://finance.sina.com.cn/")


def index_quote(batch,provider,sym):
    if batch["status"]!="ok":
        return dict(batch)
    def read():
        text,received=batch["data"]
        prefix="hq_str_" if provider=="sina" else "v_"
        if text.count(prefix+sym+"=")!=1:
            raise ValueError("INDEX_MISSING_OR_DUPLICATE")
        q=p.quote_from_response(provider,sym,text,received)
        if q["name"]!=INDEXES[sym] or q["quality"]!="LIVE":
            raise ValueError("INDEX_IDENTITY_OR_TIME")
        return q
    return wrapped(read)


def market_indexes(batch):
    result={sym:index_quote(batch,"sina",sym) for sym in INDEXES}
    missing=[sym for sym,r in result.items() if r["status"]!="ok"]
    if missing:
        backup=wrapped(lambda:p.get("https://qt.gtimg.cn/q="+",".join(missing),"gb18030"))
        for sym in missing:
            result[sym]={**index_quote(backup,"tencent",sym),"fallback_reason":result[sym]["error"]}
    return result


def sina_breadth(text,received):
    rows=[]
    for sym,name in BREADTH_MARKETS.items():
        try:
            index=p.parse_sina(text,sym)
            stamp=dt.datetime.fromisoformat(index["quote_at"])
            if text.count("hq_str_"+sym+"=")!=1 or index["name"]!=name or p.classify(stamp,received)!="LIVE":
                raise ValueError("BREADTH_INDEX_INVALID")
            counts=re.findall(r'hq_str_'+sym+r'_zdp="([^"]*)"',text)
            fields=counts[0].split(",") if len(counts)==1 else []
            if len(fields) not in (3,6) or not all(re.fullmatch(r"[0-9]+",v) for v in fields):
                raise ValueError("BREADTH_COUNTS_INVALID")
            # Keep the original up/down/flat series. The appended triplet has a different scope.
            up,down,flat=map(int,fields[:3])
            if up+down+flat==0:
                raise ValueError("BREADTH_EMPTY")
        except ValueError:
            if sym=="bj899050":
                continue
            raise
        # _zdp carries no timestamp. The co-fetched index cannot date the counts.
        rows.append({"code":sym[2:],"name":name,"up":up,"down":down,"flat":flat,
                     "quote_at":None,"index_quote_at":index["quote_at"],"quality":"INDEX_TIME_ONLY"})
    return breadth_result("sina",received,rows)

def east_breadth():
    d,received=east_request("ulist.np/get",{"secids":"1.000001,0.399001,0.899050","fltt":2,"fields":"f12,f14,f104,f105,f106,f124"})
    rows=d.get("diff")
    if isinstance(rows,dict):
        rows=list(rows.values())
    if not isinstance(rows,list) or not rows:
        raise ValueError("BREADTH_SCHEMA")
    out=[]
    for sym,name in BREADTH_MARKETS.items():
        matches=[r for r in rows if isinstance(r,dict) and r.get("f12")==sym[2:]]
        if len(matches)!=1 or matches[0].get("f14")!=name:
            continue
        row=matches[0]
        counts=[row.get(k) for k in ("f104","f105","f106")]
        if not all(type(v) is int and v>=0 for v in counts) or not sum(counts):
            continue
        try:
            ts=provider_stamp(row.get("f124"))
        except (ValueError,TypeError,OverflowError,OSError):
            continue
        if p.classify(ts,received)=="LIVE":
            out.append({"code":sym[2:],"name":name,"up":counts[0],"down":counts[1],"flat":counts[2],
                        "quote_at":ts.isoformat(),"quality":"LIVE"})
    return breadth_result("eastmoney",received,out)

def market_breadth(batch):
    primary=wrapped(lambda:sina_breadth(*batch["data"])) if batch["status"]=="ok" else batch
    if primary["status"]=="ok":
        return primary["data"]
    fallback=wrapped(east_breadth)
    if fallback["status"]!="ok":
        raise ValueError(f"sina:{primary['error']};eastmoney:{fallback['error']}")
    return {**fallback["data"],"fallback_reason":primary["error"]}

# SW2021 classification codes mapped to index identities. Every requested
# quote must pass the current code, name, level, time and turnover checks.
SW1_INDEX={
    "S11":("801010","农林牧渔"),
    "S22":("801030","基础化工"),
    "S23":("801040","钢铁"),
    "S24":("801050","有色金属"),
    "S27":("801080","电子"),
    "S28":("801880","汽车"),
    "S33":("801110","家用电器"),
    "S34":("801120","食品饮料"),
    "S35":("801130","纺织服饰"),
    "S36":("801140","轻工制造"),
    "S37":("801150","医药生物"),
    "S41":("801160","公用事业"),
    "S42":("801170","交通运输"),
    "S43":("801180","房地产"),
    "S45":("801200","商贸零售"),
    "S46":("801210","社会服务"),
    "S48":("801780","银行"),
    "S49":("801790","非银金融"),
    "S51":("801230","综合"),
    "S61":("801710","建筑材料"),
    "S62":("801720","建筑装饰"),
    "S63":("801730","电力设备"),
    "S64":("801890","机械设备"),
    "S65":("801740","国防军工"),
    "S71":("801750","计算机"),
    "S72":("801760","传媒"),
    "S73":("801770","通信"),
    "S74":("801950","煤炭"),
    "S75":("801960","石油石化"),
    "S76":("801970","环保"),
    "S77":("801980","美容护理"),
}
SW2_INDEX={
    "S1101":("801016","种植业","S11"),
    "S1102":("801015","渔业","S11"),
    "S1103":("801011","林业Ⅱ","S11"),
    "S1104":("801014","饲料","S11"),
    "S1105":("801012","农产品加工","S11"),
    "S1107":("801017","养殖业","S11"),
    "S1108":("801018","动物保健Ⅱ","S11"),
    "S1109":("801019","农业综合Ⅱ","S11"),
    "S2202":("801033","化学原料","S22"),
    "S2203":("801034","化学制品","S22"),
    "S2204":("801032","化学纤维","S22"),
    "S2205":("801036","塑料","S22"),
    "S2206":("801037","橡胶","S22"),
    "S2208":("801038","农化制品","S22"),
    "S2209":("801039","非金属材料Ⅱ","S22"),
    "S2303":("801043","冶钢原料","S23"),
    "S2304":("801044","普钢","S23"),
    "S2305":("801045","特钢Ⅱ","S23"),
    "S2402":("801051","金属新材料","S24"),
    "S2403":("801055","工业金属","S24"),
    "S2404":("801053","贵金属","S24"),
    "S2405":("801054","小金属","S24"),
    "S2406":("801056","能源金属","S24"),
    "S2701":("801081","半导体","S27"),
    "S2702":("801083","元件","S27"),
    "S2703":("801084","光学光电子","S27"),
    "S2704":("801082","其他电子Ⅱ","S27"),
    "S2705":("801085","消费电子","S27"),
    "S2706":("801086","电子化学品Ⅱ","S27"),
    "S2802":("801093","汽车零部件","S28"),
    "S2803":("801092","汽车服务","S28"),
    "S2804":("801881","摩托车及其他","S28"),
    "S2805":("801095","乘用车","S28"),
    "S2806":("801096","商用车","S28"),
    "S3301":("801111","白色家电","S33"),
    "S3302":("801112","黑色家电","S33"),
    "S3303":("801113","小家电","S33"),
    "S3304":("801114","厨卫电器","S33"),
    "S3305":("801115","照明设备Ⅱ","S33"),
    "S3306":("801116","家电零部件Ⅱ","S33"),
    "S3307":("801117","其他家电Ⅱ","S33"),
    "S3404":("801124","食品加工","S34"),
    "S3405":("801125","白酒Ⅱ","S34"),
    "S3406":("801126","非白酒","S34"),
    "S3407":("801127","饮料乳品","S34"),
    "S3408":("801128","休闲食品","S34"),
    "S3409":("801129","调味发酵品Ⅱ","S34"),
    "S3501":("801131","纺织制造","S35"),
    "S3502":("801132","服装家纺","S35"),
    "S3503":("801133","饰品","S35"),
    "S3601":("801143","造纸","S36"),
    "S3602":("801141","包装印刷","S36"),
    "S3603":("801142","家居用品","S36"),
    "S3605":("801145","文娱用品","S36"),
    "S3701":("801151","化学制药","S37"),
    "S3702":("801155","中药Ⅱ","S37"),
    "S3703":("801152","生物制品","S37"),
    "S3704":("801154","医药商业","S37"),
    "S3705":("801153","医疗器械","S37"),
    "S3706":("801156","医疗服务","S37"),
    "S4101":("801161","电力","S41"),
    "S4103":("801163","燃气Ⅱ","S41"),
    "S4208":("801178","物流","S42"),
    "S4209":("801179","铁路公路","S42"),
    "S4210":("801991","航空机场","S42"),
    "S4211":("801992","航运港口","S42"),
    "S4301":("801181","房地产开发","S43"),
    "S4303":("801183","房地产服务","S43"),
    "S4502":("801202","贸易Ⅱ","S45"),
    "S4503":("801203","一般零售","S45"),
    "S4504":("801204","专业连锁Ⅱ","S45"),
    "S4506":("801206","互联网电商","S45"),
    "S4507":("801207","旅游零售Ⅱ","S45"),
    "S4606":("801216","体育Ⅱ","S46"),
    "S4607":("801217","本地生活服务Ⅱ","S46"),
    "S4608":("801218","专业服务","S46"),
    "S4609":("801219","酒店餐饮","S46"),
    "S4610":("801993","旅游及景区","S46"),
    "S4611":("801994","教育","S46"),
    "S4802":("801782","国有大型银行Ⅱ","S48"),
    "S4803":("801783","股份制银行Ⅱ","S48"),
    "S4804":("801784","城商行Ⅱ","S48"),
    "S4805":("801785","农商行Ⅱ","S48"),
    "S4806":("801786","其他银行Ⅱ","S48"),
    "S4901":("801193","证券Ⅱ","S49"),
    "S4902":("801194","保险Ⅱ","S49"),
    "S4903":("801191","多元金融","S49"),
    "S5101":("801231","综合Ⅱ","S51"),
    "S6101":("801711","水泥","S61"),
    "S6102":("801712","玻璃玻纤","S61"),
    "S6103":("801713","装修建材","S61"),
    "S6201":("801721","房屋建设Ⅱ","S62"),
    "S6202":("801722","装修装饰Ⅱ","S62"),
    "S6203":("801723","基础建设","S62"),
    "S6204":("801724","专业工程","S62"),
    "S6206":("801726","工程咨询服务Ⅱ","S62"),
    "S6301":("801731","电机Ⅱ","S63"),
    "S6303":("801733","其他电源设备Ⅱ","S63"),
    "S6305":("801735","光伏设备","S63"),
    "S6306":("801736","风电设备","S63"),
    "S6307":("801737","电池","S63"),
    "S6308":("801738","电网设备","S63"),
    "S6401":("801072","通用设备","S64"),
    "S6402":("801074","专用设备","S64"),
    "S6405":("801076","轨交设备Ⅱ","S64"),
    "S6406":("801077","工程机械","S64"),
    "S6407":("801078","自动化设备","S64"),
    "S6501":("801741","航天装备Ⅱ","S65"),
    "S6502":("801742","航空装备Ⅱ","S65"),
    "S6503":("801743","地面兵装Ⅱ","S65"),
    "S6504":("801744","航海装备Ⅱ","S65"),
    "S6505":("801745","军工电子Ⅱ","S65"),
    "S7101":("801101","计算机设备","S71"),
    "S7103":("801103","IT服务Ⅱ","S71"),
    "S7104":("801104","软件开发","S71"),
    "S7204":("801764","游戏Ⅱ","S72"),
    "S7205":("801765","广告营销","S72"),
    "S7206":("801766","影视院线","S72"),
    "S7207":("801767","数字媒体","S72"),
    "S7208":("801768","社交Ⅱ","S72"),
    "S7209":("801769","出版","S72"),
    "S7210":("801995","电视广播Ⅱ","S72"),
    "S7301":("801223","通信服务","S73"),
    "S7302":("801102","通信设备","S73"),
    "S7401":("801951","煤炭开采","S74"),
    "S7402":("801952","焦炭Ⅱ","S74"),
    "S7501":("801961","油气开采Ⅱ","S75"),
    "S7502":("801962","油服工程","S75"),
    "S7503":("801963","炼化及贸易","S75"),
    "S7601":("801971","环境治理","S76"),
    "S7602":("801972","环保设备Ⅱ","S76"),
    "S7701":("801981","个护用品","S77"),
    "S7702":("801982","化妆品","S77"),
    "S7703":("801983","医疗美容","S77"),
}

def board_name(name):
    # Vendors may omit the terminal level marker, but never fuzzy-match names.
    return re.sub(r"Ⅱ$","",name) if isinstance(name,str) else None

def target_board_indexes(rows,formal):
    """Derive target parents from the existing public SW classification only."""
    try:
        companies=json.loads((ROOT/"data/research/company_industry_index.json").read_text(encoding="utf-8"))["companies"]
    except (OSError,ValueError,TypeError,KeyError,AttributeError):
        return {}
    out={}
    for sym in rows:
        item=companies.get(sym[2:],{})
        if item.get("mapping_status")!="mapped":
            continue
        fine=item.get("sw_level3_name")
        if sym in formal and formal[sym]!=fine:
            continue
        l1=item.get("sw_level1_code"); l2=item.get("sw_level2_code"); l3=item.get("sw_level3_code")
        if not isinstance(l3,str) or not isinstance(l2,str) or not isinstance(l1,str) or not l3.startswith(l2) or not l2.startswith(l1):
            continue
        primary=SW2_INDEX.get(l2); parent=SW1_INDEX.get(l1)
        if primary and primary[1]==item.get("sw_level2_name") and primary[2]==l1 and parent and parent[1]==item.get("sw_level1_name"):
            out[sym]=((primary[0],primary[1],2),(parent[0],parent[1],1))
    return out

def parse_tencent_board_quotes(raw,received,wanted,today):
    out={}
    for code,name,level in wanted:
        sym="pt01"+code
        matches=re.findall(r'v_'+sym+r'="([^"]*)"',raw)
        if len(matches)!=1:
            continue
        fields=matches[0].split("~")
        try:
            if len(fields)<38 or board_name(fields[1])!=board_name(name) or fields[2]!=sym[2:] or "BK-HY-"+str(level) not in fields:
                continue
            stamp=dt.datetime.strptime(fields[30],"%Y%m%d%H%M%S").replace(tzinfo=p.TZ)
            if received.date().isoformat()!=today or stamp.date().isoformat()!=today or p.classify(stamp,received)!="LIVE":
                continue
            price,prev,pct,high,low,volume,amount=map(p.number,(fields[3],fields[4],fields[32],fields[33],fields[34],fields[36],fields[37]))
            if min(price,prev,high,low,volume,amount)<=0 or not low<=price<=high or abs((price/prev-1)*100-pct)>.015:
                continue
            out[code]={"source":"tencent","board_code":code,"name":name,"sw_level":level,
                       "price":price,"volume":volume,
                       "change_pct_candidate":pct,"quote_at":stamp.isoformat(),"received_at":received.isoformat(),
                       "quality":"LIVE","lookup":"sw2021_parent_index_identity_checked"}
        except (ValueError,TypeError,IndexError,OverflowError):
            continue
    return out

def tencent_board_quotes(wanted,today):
    if not wanted:
        return {}
    # One bounded request for the relevant target indices.
    if len(wanted)>10:
        raise ValueError("TENCENT_BOARD_LIMIT")
    raw,received=p.get("https://qt.gtimg.cn/q="+",".join("pt01"+code for code,_,_ in sorted(wanted)),"gb18030")
    return parse_tencent_board_quotes(raw,received,wanted,today)

def resolve_board_context(rows,formal,today):
    targets=target_board_indexes(rows,formal)
    related={sym:{"taxonomy":"UNRESOLVED","data":None,"status":"UNRESOLVED"} for sym in rows}
    errors=[]
    requested={1:0,2:0}; resolved={1:0,2:0}
    for level in (2,1):
        pending={sym:entries[0 if level==2 else 1] for sym,entries in targets.items()
                 if related[sym]["status"]=="UNRESOLVED"}
        wanted=sorted(set(pending.values()))
        requested[level]=len(wanted)
        quotes={}
        # Bounded batches only; failure of one batch does not discard others.
        for i in range(0,len(wanted),10):
            result=wrapped(lambda:tencent_board_quotes(set(wanted[i:i+10]),today))
            if result["status"]=="ok":
                quotes.update(result.get("data",{}))
            else:
                errors.append(result.get("error","TENCENT_BOARD_UNAVAILABLE"))
        for sym,(code,name,lev) in pending.items():
            q=quotes.get(code)
            if q and q.get("quality")=="LIVE" and q.get("board_code")==code and q.get("name")==name and q.get("sw_level")==lev:
                related[sym]={"taxonomy":"tencent_SW2_parent_proxy_not_SW3" if level==2 else "tencent_SW1_parent_proxy_not_SW3",
                              "data":q,"status":"ok" if level==2 else "PROXY_ONLY"}
                resolved[level]+=1
    count=resolved[1]+resolved[2]
    status="not_needed" if not rows else ("ok" if resolved[2]==len(rows) else ("partial" if count else "failed"))
    return {"related":related,"status":status,"error":";".join(errors) or None,
            "coverage":{"targets":len(rows),"mapped":len(targets),"sw2_requested":requested[2],
                        "sw2_resolved":resolved[2],"sw1_requested":requested[1],"sw1_resolved":resolved[1]}}


def fetch_board_rank(*, recheck=False):
    """One shared industry list. A lagging list gets at most one short recheck."""
    url=("https://proxy.finance.qq.com/cgi/cgi-bin/rank/pt/getRank"
         "?board_type=hy2&sort_type=priceChange&direct=down&offset=0&count=150")
    def read():
        raw,received=p.get(url,attempts=1,timeout=2) if recheck else p.get(url)
        body=json.loads(raw)
        rows=(body.get("data") or {}).get("rank_list")
        if body.get("code")!=0 or not isinstance(rows,list) or not rows:
            raise ValueError("BOARD_RANK_UNAVAILABLE")
        return rows,received
    start=time.monotonic()
    response=wrapped(read)
    response["elapsed_ms"]=round((time.monotonic()-start)*1000)
    return response


def sw2_quotes(related):
    return {item["data"]["board_code"]:item["data"] for item in related.values()
            if item["status"]=="ok" and item["data"]["sw_level"]==2 and item["data"]["quality"]=="LIVE"}


def within_rank_limit(value,reference):
    # Compare decimal quotes at the inclusive 0.1% boundary in both directions.
    ref=Decimal(str(reference))
    return abs(Decimal(str(value))-ref)*1000<=ref


def grade_board_breadth(participation,related,finished):
    """Grade the final rows after any recheck. Reception is not a vendor timestamp."""
    quotes=sw2_quotes(related)
    for code,item in participation["boards"].items():
        item["evidence_status"]="EXCLUDED"
        quote=quotes.get(code)
        if not quote:
            continue
        stamps=(quote["quote_at"],item["rank_received_at"])
        if not all(0<=(finished-dt.datetime.fromisoformat(t)).total_seconds()<=60 for t in stamps):
            continue
        if item["index_match"]:
            item["evidence_status"]="EXACT"
            continue
        if (within_rank_limit(item["rank_price"],quote["price"])
                and within_rank_limit(item["rank_volume"],quote["volume"])):
            item["evidence_status"]="ASYNC_AUXILIARY"


def board_breadth(response,board):
    """Keep only matched SW2 aggregates, separate from validated index quotes."""
    expected=board.get("coverage",{}).get("sw2_requested",0)
    result={"source":"tencent_hy2","requested":expected,"elapsed_ms":response["elapsed_ms"],
            "boards":{},"errors":{},"quote_at":None}
    if response["status"]!="ok":
        return {**result,"status":"failed","error":response["error"]}
    rows,received=response["data"]
    result["received_at"]=received.isoformat()
    quotes=sw2_quotes(board.get("related",{}))
    for code,q in quotes.items():
        matches=[r for r in rows if isinstance(r,dict) and r.get("code")=="pt01"+code]
        if len(matches)!=1:
            result["errors"][code]="MISSING" if not matches else "DUPLICATE"
            continue
        row=matches[0]
        if row.get("stock_type")!="BK-HY-2" or board_name(row.get("name"))!=board_name(q["name"]):
            result["errors"][code]="IDENTITY_MISMATCH"
            continue
        match=re.fullmatch(r"([0-9]{1,6})/([0-9]{1,6})",str(row.get("zgb")))
        if not match:
            result["errors"][code]="INVALID_ZGB"
            continue
        up,total=map(int,match.groups())
        if not total or up>total:
            result["errors"][code]="INVALID_ZGB"
            continue
        try:
            price,volume=p.number(row["zxj"]),p.number(row["volume"])
            if min(price,volume)<=0:
                raise ValueError
        except (KeyError,TypeError,ValueError,OverflowError):
            result["errors"][code]="INVALID_RANK_QUOTE"
            continue
        # An agreeing quote is corroboration only. Rank rows have no provider time.
        result["boards"][code]={"name":q["name"],"up":up,"total":total,"up_ratio":up/total,
                                "index_quote_at":q["quote_at"],"rank_received_at":received.isoformat(),
                                "rank_volume":volume,"rank_price":price,"volume_delta":volume-q["volume"],
                                "index_match":price==q["price"] and volume==q["volume"]}
    covered=len(result["boards"])
    result["status"]=("not_needed" if not expected else "ok" if covered==expected
                      else "partial" if covered else "unavailable")
    return result


def aligned_board_breadth(response,board):
    """Keep original index quotes and matched rows. Never infer a rank timestamp."""
    first=board_breadth(response,board)
    now=p.now()
    lagging=[code for code,item in first["boards"].items()
             if item["volume_delta"]<0 and p.classify(dt.datetime.fromisoformat(item["index_quote_at"]),now)=="LIVE"]
    if not lagging:
        return first
    second=board_breadth(fetch_board_rank(recheck=True),board)
    check={"lagging":lagging,"recovered":[],"elapsed_ms":second["elapsed_ms"]}
    first["recheck"]=check
    if second.get("error"):
        check["error"]=second["error"]
        return first
    for code in lagging:
        item=second["boards"].get(code)
        if not item or not item["index_match"]:
            continue
        received=dt.datetime.fromisoformat(item["rank_received_at"])
        if received<now or p.classify(dt.datetime.fromisoformat(item["index_quote_at"]),received)!="LIVE":
            continue
        first["boards"][code]=item
        check["recovered"].append(code)
    return first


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

def supplement_opening_flow(row,slot,primary):
    """Run only after normal selection and core validation, without new requests."""
    if not context_quality.opening_slot(slot) or row.get("core_gate")!="CORE_VALID":
        return
    evidence=row["fund_flow_evidence"]
    if evidence.get("status") in ("TENCENT_TURNOVER_BOUNDED_CANDIDATE","LIVE_CROSSCHECKED_CANDIDATE",context_quality.ISOLATED_WINDOWS):
        return
    cs=row["components"]
    minute=data(cs,"minute")
    units=row["metrics"]["volume_units_crosschecked"]
    live=data(cs,"fund_flow")
    # A timestamped same-source candidate takes priority over an untimestamped one.
    if live.get("source")=="eastmoney" and row["fund_flow_live_anchor"]:
        result=wrapped(lambda:context_quality.flow_evidence(
            minute,live,row["fund_flow_live_anchor"],units,slot=slot))
        # Keep the actual anchor check even when opening evidence stays unverified.
        if "data" in result:
            row["fund_flow_evidence"]=result["data"]
        if result.get("data",{}).get("status")==context_quality.CUMULATIVE_ONLY:
            row["fund_provider_selection"]["cumulative_only_source"]="eastmoney"
            return
    if not primary:
        return
    flow=primary["data"]
    result=wrapped(lambda:tencent_fund.evidence(minute,flow,units,data(cs,"tencent_quote"),slot=slot))
    # Keep the outcome of the second check distinct from the primary diagnostic.
    # Do not publish rejected raw points or reinterpret them as a time window.
    check=result.get("data",{})
    row["fund_provider_selection"]["tencent_opening_check"]={
        "status":check.get("status","UNVERIFIED"),
        "reason":check.get("reason") if check else "CHECK_FAILED",
        "anchor_checked":check.get("anchor_checked",False),
        "anchor_matches":check.get("anchor_matches",False)}
    if check.get("status")!=context_quality.CUMULATIVE_ONLY:
        return
    restore_tencent_flow(row,primary,check)
    row["fund_provider_selection"]["cumulative_only_source"]="tencent"


def restore_tencent_flow(row,primary,evidence):
    # Restore the whole source together, never pair Tencent points with an Eastmoney anchor.
    selection=row["fund_provider_selection"]
    fallback=row["fund_flow_evidence"]
    selection["fallback_evidence_status"]=fallback["status"]
    if fallback.get("reason"):
        selection["fallback_reason"]=fallback["reason"]
    error=row["components"]["fund_flow"].get("error") or fallback.get("error")
    if error:
        selection["fallback_error"]=error
    row["components"]["fund_flow"]=primary
    row["fund_flow_evidence"]=evidence
    row["fund_flow_live_anchor"]=primary["data"]["summary_anchor"]
    comparison=row["fund_flow_comparability"]
    comparison.update(intraday_provider="tencent",same_provider=comparison["historical_provider"]=="tencent")


def supplement_isolated_flow(row,primary):
    """Prefer an existing normal window or the timestamped fallback at equal grade."""
    fallback=row["fund_flow_evidence"]
    if (row["core_gate"]!="CORE_VALID" or usable_fund_context(row)
            or fallback.get("status")==context_quality.ISOLATED_WINDOWS):
        return
    restore_tencent_flow(row,*primary)


def usable_fund_context(row):
    """Transport success is not usable financial evidence."""
    evidence=row.get("fund_flow_evidence",{})
    return (evidence.get("status") in ("LIVE_CROSSCHECKED_CANDIDATE","TENCENT_TURNOVER_BOUNDED_CANDIDATE")
            and bool(evidence.get("windows")))

def main():
    start=p.now()
    session_calendar.cache_clear()
    try:
        slot=planned_slot(start)
        if slot is None:
            print("FOCUS_SKIP_NON_TRADING_DAY_OR_SLOT")
            return
        expected=previous_session(start.date())
        sessions,calendar_source=session_calendar(start.date())
        print("FOCUS_CALENDAR",calendar_source,expected)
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
        batchf=pool.submit(wrapped,sina_market_batch)
        breadthf=pool.submit(wrapped,lambda:market_breadth(batchf.result()))
        idxf=pool.submit(lambda:market_indexes(batchf.result()))
        b=bf.result(); h=hf.result()
        public=set(b.get("data",{}).get("symbols",[]))
        private=set(h.get("data",{}).get("symbols",[]))
        targets=sorted(public|private)
        try:
            dates=history.session_dates(sessions,expected)
            frozen_rows=history.frozen_histories(ROOT,expected,targets,dates,b.get("data",{}).get("run_id"))
        except (ValueError,TypeError,KeyError):
            dates=[]; frozen_rows={}
        histories={sym:hist_pool.submit(history_result,sym,dates,today,frozen_rows,previous) for sym in targets} if dates else {}
        opening_primaries={} if context_quality.opening_slot(slot) else None
        isolated_primaries={}
        rows=collect(targets,opening_primaries=opening_primaries,isolated_primaries=isolated_primaries)
        anchorf=pool.submit(wrapped,lambda:resolve_flow_anchors(rows))
        indexes=idxf.result()
        boardf=pool.submit(wrapped,lambda:resolve_board_context(rows,b.get("data",{}).get("industries",{}),today))
        def participation_for_round():
            rank=fetch_board_rank()
            return aligned_board_breadth(rank,boardf.result().get("data",{}))
        rankf=pool.submit(participation_for_round) if rows else None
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
            Path("focus_formal_archive.json").write_text(json.dumps(archive,ensure_ascii=False,indent=2,allow_nan=False)+"\n",encoding="utf-8")
    # Publish public market quotes only, without position quantities, cost, personal plans,
    # or a role tag on individual stocks. Target codes still permit inference of holdings.
    board_data=board.get("data",{})
    participation=rankf.result() if rankf else {"status":"not_needed","boards":{}}
    related=board_data.get("related",{sym:{"taxonomy":"UNRESOLVED","data":None,"status":"UNRESOLVED"} for sym in rows})
    # Keep the market baseline unchanged. Only a trailing per-stock gap can
    # qualify, with independent, dated full-session suspension evidence.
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
    missing=[sym for sym,row in rows.items() if row["core_gate"]=="DAILY_UNAVAILABLE"]
    if missing:
        with cf.ThreadPoolExecutor(max_workers=3) as pool:
            jobs=[pool.submit(restore_daily,sym,rows[sym],expected,sessions) for sym in missing]
            for job in jobs:
                job.result()
    for sym,row in rows.items():
        restore_same_time(sym,row,previous,slot,expected)
    for sym,primary in isolated_primaries.items():
        supplement_isolated_flow(rows[sym],primary)
    if opening_primaries is not None:
        for sym,row in rows.items():
            supplement_opening_flow(row,slot,opening_primaries.get(sym))
    valid_count=sum(row["core_gate"]=="CORE_VALID" for row in rows.values())
    no_targets=not rows and b["status"]=="ok" and h["status"]=="ok" and h["data"]["complete"]
    suspended_count=sum(row["core_gate"]=="SUSPENDED" for row in rows.values())
    status="NO_TARGETS" if no_targets else ("PARTIAL" if valid_count or suspended_count else "FAILED")
    if b["status"]=="ok" and h["status"]=="ok" and h["data"]["complete"] and rows and valid_count==len(rows) and breadth["status"]=="ok" and all(r["status"]=="ok" and r["data"].get("quality")=="LIVE" for r in related.values()) and all(usable_fund_context(row) and row["metrics"]["same_time_sample_count"]>=3 for row in rows.values()):
        status=history.FOCUS_COMPLETE_STATUS
    # The only portfolio metadata is source availability; never embed private records.
    finished=p.now()
    grade_board_breadth(participation,related,finished)
    result={"schema_version":history.FOCUS_SCHEMA_VERSION,"result_kind":history.FOCUS_RESULT_KIND,"mode":history.FOCUS_MODE,
            "slot":slot.isoformat(),"expected_baseline_date":expected,
            "run_id":str(os.environ.get("GITHUB_RUN_ID"))+"-"+str(os.environ.get("GITHUB_RUN_ATTEMPT","1")),
            "started_at":start.isoformat(),"finished_at":finished.isoformat(),"trade_date":str(start.date()),
            "baseline":b if b["status"]=="ok" else {"status":"failed","error":b.get("error","BASELINE_UNAVAILABLE")},
            "holdings_source_status":"COMPLETE" if h["status"]=="ok" and h["data"]["complete"] else ("PARTIAL" if h["status"]=="ok" else "UNAVAILABLE"),
            "stocks":rows,"market_indexes":indexes,"market_breadth":breadth,
            "board_breadth":participation,"board_source_status":board_data.get("status","failed"),
            "board_coverage":board_data.get("coverage",{}),
            "flow_anchor_status":anchors["status"],"flow_anchor_valid_count":len(anchors.get("data",{})),
            "flow_tencent_bounded_anchor_count":sum(r.get("fund_flow_evidence",{}).get("status")=="TENCENT_TURNOVER_BOUNDED_CANDIDATE" for r in rows.values()),
            "board_source_error":board.get("error") or board_data.get("error"),
            "related_boards":related,"status":status,"live_core_valid_count":valid_count,
            "crossday_archive_status":archive_status,
            "publication_prepared_at":p.now().isoformat(),"research_only":True}
    assert set(result["stocks"])==public|private
    text=json.dumps(result,ensure_ascii=False,allow_nan=False,separators=(",",":"))
    assert json.loads(text)==result
    Path("focus_formal_public.json").write_text(text,encoding="utf-8")
    assert json.loads(Path("focus_formal_public.json").read_text())==result
    print("FOCUS_FORMAL_SUMMARY "+json.dumps({k:v for k,v in result.items() if k not in ("stocks","market_indexes","market_breadth","board_breadth","related_boards")},ensure_ascii=False))
    print("FOCUS_FORMAL_COMPONENTS "+json.dumps({"stock_count":len(rows),"stock_components":{s:summary(r) for s,r in rows.items()},"indexes":{s:{"status":r["status"],"quality":r.get("data",{}).get("quality")} for s,r in indexes.items()},"board_status":{s:r["status"] for s,r in related.items()}},ensure_ascii=False))

if __name__=="__main__":
    main()
