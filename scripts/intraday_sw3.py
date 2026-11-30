"""Read-only, target-scoped SW2021 L3 index adapter for intraday shadow research."""
import concurrent.futures as cf
import datetime as dt
import json
import re
import urllib.parse
import urllib.request
import urllib.error
import ssl
import socket
import time
import on_demand_market_probe as p

BASE="https://www.swsresearch.com/institute-sw/api/index_publish/"
REF="https://www.swsresearch.com/institute_sw/allIndex/releasedIndex"

def load_json(path):
    return json.loads(path.read_text(encoding="utf-8"))

def mappings(root, symbols, baseline, expected):
    """Use existing formal handoff and stock classification; no upstream writes."""
    catalog=load_json(root/"data/research/intraday_sw3_index_catalog.json")
    if catalog.get("taxonomy")!="SW2021_L3":
        raise ValueError("SW3_CATALOG_SCHEMA")
    ref=catalog["industries"]
    try:
        company_index=load_json(root/"data/research/company_industry_index.json")
        date=str(company_index.get("trade_date_reference") or "")[:10]
        if not date or dt.date.fromisoformat(date)>dt.date.fromisoformat(expected):
            raise ValueError("SW3_COMPANY_MAPPING_DATE")
        companies=company_index["companies"]
        if not isinstance(companies,dict):
            raise ValueError("SW3_COMPANY_MAPPING_SCHEMA")
    except (OSError,ValueError,TypeError,KeyError):
        companies={}; date=None
    out={}
    formal=baseline.get("industry_codes",{})
    names=baseline.get("industries",{})
    for sym in symbols:
        code=formal.get(sym); name=names.get(sym)
        item=companies.get(sym[2:]) or {}
        local_code=item.get("sw_level3_code") if item.get("mapping_status")=="mapped" else None
        local_name=item.get("sw_level3_name") if local_code else None
        if code:
            source="formal_handoff"
            if local_code and (local_code!=code or local_name!=name):
                out[sym]={"status":"MAPPING_CONFLICT","industry_code":code,"local_industry_code":local_code}
                continue
        else:
            source="existing_company_index"
            code=local_code; name=local_name
        row=ref.get(code) or {}
        if not code or not name or name!=row.get("name"):
            out[sym]={"status":"MAPPING_UNRESOLVED","industry_code":code,"industry_name":name}
            continue
        idx=row.get("index_code")
        if not isinstance(idx,str) or not re.fullmatch(r"[0-9]{6}",idx):
            out[sym]={"status":"INDEX_CODE_UNRESOLVED","industry_code":code,"industry_name":name}
            continue
        out[sym]={"status":"MAPPED","industry_code":code,"industry_name":name,
                  "index_code":idx,"mapping_source":source,
                  "mapping_reference_date":expected if source=="formal_handoff" else date,
                  "published_in_2021_table":row.get("published_in_2021_table")}
    return out

def sw_get(path,params):
    # Normal HTTPS certificate validation; never disable TLS to obtain trading data.
    url=BASE+path+"?"+urllib.parse.urlencode(params)
    req=urllib.request.Request(url,headers={"User-Agent":"Mozilla/5.0","Referer":REF,
                                            "Cache-Control":"no-cache"})
    for attempt in range(2):
        try:
            with urllib.request.urlopen(req,timeout=6) as response:
                text=response.read(4_000_000).decode("utf-8")
                received=p.now()
            break
        except urllib.error.HTTPError as exc:
            raise RuntimeError("SW3_HTTP_STATUS:"+str(exc.code)) from exc
        except urllib.error.URLError as exc:
            reason=exc.reason
            if isinstance(reason,ssl.SSLCertVerificationError):
                raise RuntimeError("SW3_TLS_CERT_VERIFY:"+str(reason.verify_code)) from exc
            if isinstance(reason,ssl.SSLError):
                raise RuntimeError("SW3_TLS_ERROR") from exc
            if isinstance(reason,socket.gaierror):
                code="SW3_DNS_ERROR"
            elif isinstance(reason,TimeoutError):
                code="SW3_TIMEOUT"
            elif isinstance(reason,ConnectionRefusedError):
                code="SW3_CONNECTION_REFUSED"
            else:
                code="SW3_NETWORK_"+type(reason).__name__
            if attempt:
                raise RuntimeError(code) from exc
        except (TimeoutError,ConnectionError) as exc:
            if attempt:
                raise RuntimeError("SW3_NETWORK_"+type(exc).__name__) from exc
        time.sleep(.5)
    obj=json.loads(text)
    if not isinstance(obj,dict) or not isinstance(obj.get("data"),list) or not obj["data"]:
        raise ValueError("SW3_EMPTY_OR_SCHEMA")
    return obj["data"],received

def normalize_name(name):
    return re.sub(r"(?:（申万）|\(申万\)|（申万行业）|\(申万行业\))$","",str(name).strip())

def parse_timeline(rows,received,index_code,name):
    points={}; excluded=[]
    for row in rows:
        if str(row.get("l1"))!=index_code or normalize_name(row.get("l2"))!=name:
            raise ValueError("SW3_INDEX_IDENTITY")
        day=dt.date.fromisoformat(str(row["trading_date"])[:10])
        if day!=received.date():
            raise ValueError("SW3_DATE_MISMATCH")
        raw=str(row["trading_time"]).strip()
        if re.fullmatch(r"\d{6}",raw):
            raw=raw[:2]+":"+raw[2:4]+":"+raw[4:]
        if not re.fullmatch(r"\d{2}:\d{2}(?::\d{2})?",raw):
            raise ValueError("SW3_TIME_SCHEMA")
        stamp=dt.datetime.combine(day,dt.time.fromisoformat(raw),p.TZ)
        t=stamp.time()
        if not (dt.time(9,30)<=t<=dt.time(11,30) or dt.time(13)<=t<=dt.time(15)):
            continue
        if stamp>received:
            excluded.append(stamp.isoformat()); continue
        price=p.number(row["l8"])
        if price<=0:
            raise ValueError("SW3_PRICE")
        key=stamp.isoformat()
        if key in points and points[key]!=price:
            raise ValueError("SW3_DUPLICATE_CONFLICT")
        points[key]=price
    if not points:
        raise ValueError("SW3_NO_VALID_POINTS")
    ordered=[{"time":k,"price":v} for k,v in sorted(points.items())]
    last=dt.datetime.fromisoformat(ordered[-1]["time"])
    return {"source":"swsresearch","taxonomy":"SW2021_L3","index_code":index_code,
            "name":name,"trade_date":received.date().isoformat(),"quote_at":last.isoformat(),
            "received_at":received.isoformat(),"quality":p.classify(last,received),
            "points":ordered,"excluded_future_times":excluded}

def prev_close(rows,index_code,expected):
    values=set()
    for row in rows:
        if str(row.get("swindexcode"))!=index_code:
            raise ValueError("SW3_DAILY_IDENTITY")
        if str(row.get("bargaindate",""))[:10]==expected:
            x=p.number(row["closeindex"])
            if x<=0:
                raise ValueError("SW3_PREV_CLOSE_PRICE")
            values.add(x)
    if len(values)!=1:
        raise ValueError("SW3_PREV_CLOSE_UNAVAILABLE")
    return values.pop()

def fetch_index(index_code,name,expected):
    raw,received=sw_get("details/timelines/",{"swindexcode":index_code})
    result=parse_timeline(raw,received,index_code,name)
    result.update(prev_close=None,prev_close_date=None,change_pct=None,baseline_status="UNAVAILABLE")
    if result["quality"]!="LIVE":
        return result
    try:
        daily,_=sw_get("trend/",{"swindexcode":index_code,"period":"DAY"})
        close=prev_close(daily,index_code,expected)
        result.update(prev_close=close,prev_close_date=expected,
                      change_pct=100*(result["points"][-1]["price"]/close-1),baseline_status="VERIFIED")
    except (OSError,RuntimeError,ValueError,TypeError,KeyError) as exc:
        result["baseline_error"]=type(exc).__name__+":"+str(exc)[:80]
    return result

def guarded(fn):
    try:
        return {"status":"ok","data":fn()}
    except Exception as exc:
        return {"status":"failed","error":type(exc).__name__+":"+str(exc)[:100]
                if isinstance(exc,(ValueError,RuntimeError)) else type(exc).__name__}

def collect(root,symbols,baseline,expected):
    mapped=mappings(root,symbols,baseline,expected)
    wanted={r["index_code"]:r["industry_name"] for r in mapped.values() if r["status"]=="MAPPED"}
    with cf.ThreadPoolExecutor(max_workers=4) as pool:
        futures={idx:pool.submit(guarded,lambda idx=idx,name=name:fetch_index(idx,name,expected))
                 for idx,name in wanted.items()}
        indexes={idx:f.result() for idx,f in futures.items()}
    return {"mappings":mapped,"indexes":indexes}

def relative(row,index):
    """Same-session stock and index comparison, at a common verified observation time."""
    out={"status":"UNAVAILABLE","asof":None,"stock_return_pct":None,
         "industry_return_pct":None,"relative_strength_pp":None}
    if index.get("quality")!="LIVE" or index.get("baseline_status")!="VERIFIED":
        return out
    cs=row.get("components",{})
    minute=cs.get("minute",{}).get("data") or {}
    quotes=[cs.get(k,{}).get("data") or {} for k in ("tencent_quote","sina_quote")]
    quotes=[q for q in quotes if q.get("quality")=="LIVE"]
    if not quotes or minute.get("quality")!="LIVE" or minute.get("missing_minutes"):
        return out
    previous=p.number(quotes[0]["prev_close"])
    if previous<=0 or any(abs(p.number(q["prev_close"])-previous)>.005 for q in quotes):
        return out
    day=minute.get("trade_date")
    if day!=index.get("trade_date"):
        return out
    for pt in reversed(minute.get("points",[])):
        t=dt.datetime.combine(dt.date.fromisoformat(day),dt.time(int(pt["time"][:2]),int(pt["time"][2:])),p.TZ)
        match=next((x for x in reversed(index["points"]) if dt.datetime.fromisoformat(x["time"])<=t),None)
        if not match:
            continue
        age=(t-dt.datetime.fromisoformat(match["time"])).total_seconds()
        if age>60:
            continue
        # Compare only the latest common interval, not an old historical overlap.
        if (dt.datetime.fromisoformat(minute["last_minute_at"])-t).total_seconds()>60 or (dt.datetime.fromisoformat(index["quote_at"])-t).total_seconds()>60:
            return out
        stock_ret=100*(p.number(pt["price"])/previous-1)
        ind_ret=100*(match["price"]/index["prev_close"]-1)
        return {"status":"VERIFIED_ALIGNED","asof":t.isoformat(),"industry_asof":match["time"],
                "stock_return_pct":stock_ret,"industry_return_pct":ind_ret,"relative_strength_pp":stock_ret-ind_ret}
    return out

def preferred(row,mapping,indexes,proxy):
    if mapping.get("status")=="MAPPED":
        result=indexes.get(mapping["index_code"],{})
        data=result.get("data") or {}
        if data.get("quality")=="LIVE" and data.get("baseline_status")=="VERIFIED":
            comparison=guarded(lambda:relative(row,data))
            return {"taxonomy":"SW2021_L3","status":"ok","data":data,"mapping":mapping,
                    "relative_strength":comparison.get("data",{"status":"UNAVAILABLE"}),
                    "eastmoney_or_other_proxy":proxy}
        return {**proxy,"mapping":mapping,"sw3_status":data.get("quality") or result.get("error") or "UNAVAILABLE",
                "sw3_baseline_status":data.get("baseline_status"),"sw3_primary_available":False}
    return {**proxy,"mapping":mapping,"sw3_status":mapping.get("status","MAPPING_UNRESOLVED"),
            "sw3_primary_available":False}

if __name__=="__main__":
    # Public probe only; no Airtable, production write or trading workflow.
    import sys
    for spec in sys.argv[1:]:
        code,name=spec.split(":",1)
        try:
            rows,received=sw_get("details/timelines/",{"swindexcode":code})
            value=parse_timeline(rows,received,code,name)
            print(json.dumps({"index_code":code,"name":name,"quality":value["quality"],
                              "points":len(value["points"]),"quote_at":value["quote_at"],
                              "received_at":value["received_at"]},ensure_ascii=False))
        except Exception as exc:
            print(json.dumps({"index_code":code,"name":name,"status":"UNAVAILABLE",
                              "error":type(exc).__name__+":"+str(exc)[:100]},ensure_ascii=False))
