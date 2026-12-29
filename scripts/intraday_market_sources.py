"""Live market-provider transport and parsers for the scheduled collector."""
import calendar
import concurrent.futures as cf
import datetime as dt
import json
import math
import re
import subprocess
import sys
import time
import urllib.parse
import urllib.request
from zoneinfo import ZoneInfo

TZ = ZoneInfo("Asia/Shanghai")
SLOTS = ("09:37", "10:37", "13:17", "14:27")

def now():
    return dt.datetime.now(TZ)

def get(url, encoding="utf-8", referer="https://gu.qq.com/", *, attempts=2, timeout=6):
    errors = []
    for attempt in range(attempts):
        try:
            req = urllib.request.Request(url, headers={
                "User-Agent": "Mozilla/5.0", "Referer": referer,
                "Cache-Control": "no-cache", "Pragma": "no-cache"})
            with urllib.request.urlopen(req, timeout=timeout) as res:
                return res.read(4_000_000).decode(encoding), now()
        except Exception as exc:
            errors.append(type(exc).__name__+(":"+str(exc.code) if hasattr(exc,"code") else ""))
            if getattr(exc,"code",None) in (401,403,429):
                break
            if attempt+1 < attempts:
                time.sleep(.5)
    raise RuntimeError("HTTP_FAILED:" + ",".join(errors))

def number(value):
    v = float(value)
    if not math.isfinite(v):
        raise ValueError("NONFINITE")
    return v


def _akshare(script, *args, timeout=15):
    # AKShare does not bound the upstream HTTP wait for these two calls.
    run=subprocess.run([sys.executable,"-c",script,*args],capture_output=True,
                       check=True,text=True,timeout=timeout)
    return json.loads(run.stdout.strip().splitlines()[-1])


def sina_sessions():
    return _akshare("""import akshare as ak, json
print(json.dumps(ak.tool_trade_date_hist_sina()['trade_date'].astype(str).tolist()))""")


def _szse_month(first):
    month=first.strftime("%Y-%m")
    text,_=get("https://www.szse.cn/api/report/exchange/onepersistenthour/monthList?month="+month,
               referer="https://www.szse.cn/",timeout=4,attempts=1)
    rows=json.loads(text)["data"]
    days=calendar.monthrange(first.year,first.month)[1]
    if len(rows)!=days:
        raise ValueError("INCOMPLETE_MONTH")
    sessions=[]
    for n,row in enumerate(rows,1):
        day=first.replace(day=n)
        if row["jyrq"]!=day.isoformat() or row["jybz"] not in ("0","1"):
            raise ValueError("INVALID_CALENDAR_ROW")
        if row["jybz"]=="1":
            if day.weekday()>=5:
                raise ValueError("INVALID_SESSION")
            sessions.append(day)
    if not sessions:
        raise ValueError("EMPTY_MONTH")
    return sessions


def szse_sessions(day):
    months=[day.replace(day=1)]
    for _ in range(2):
        months.insert(0,(months[0]-dt.timedelta(days=1)).replace(day=1))
    with cf.ThreadPoolExecutor(max_workers=3) as pool:
        sessions=tuple(d for group in pool.map(_szse_month,months) for d in group)
    if sum(d<day for d in sessions)<20:
        raise ValueError("SHORT_CALENDAR")
    return sessions

def parse_tencent(text, symbol):
    match = re.search(r'v_'+symbol+r'="([^"]+)"', text)
    if not match:
        raise ValueError("QUOTE_SYMBOL_MISSING")
    f = match.group(1).split("~")
    if len(f) < 39 or f[2] != symbol[2:]:
        raise ValueError("QUOTE_SCHEMA")
    stamp = dt.datetime.strptime(f[30], "%Y%m%d%H%M%S").replace(tzinfo=TZ)
    p, prev = number(f[3]), number(f[4])
    state=f[40].strip() if len(f)>40 else ""
    halted=state=="S" and number(f[36])==0 and number(f[37])==0
    if prev <= 0 or (p <= 0 and not halted):
        raise ValueError("QUOTE_PRICE")
    return {"provider_trade_status":state,"suspension_marker":halted,"source":"tencent","symbol":symbol,"name":f[1],"quote_at":stamp.isoformat(),
            "price":p if p>0 else None,"prev_close":prev,"open":number(f[5]),"change_pct":(p/prev-1)*100 if p>0 else None,
            "high":number(f[33]),"low":number(f[34]),"turnover_pct":number(f[38]) if f[38] not in ("","-") else None,
            "volume_raw":f[36],"amount_raw":f[37],
            "volume_ratio_candidate":number(f[49]) if len(f)>49 and re.fullmatch(r"\d+(?:\.\d+)?",f[49]) else None,
            "average_price_candidate":number(f[51]) if len(f)>51 and re.fullmatch(r"\d+(?:\.\d+)?",f[51]) else None,
            "raw_field_units_unverified":True}

def parse_sina(text, symbol):
    match = re.search(r'hq_str_'+symbol+r'="([^"]+)"', text)
    if not match:
        raise ValueError("QUOTE_SYMBOL_MISSING")
    f = match.group(1).split(",")
    if len(f)<32:
        raise ValueError("QUOTE_SCHEMA")
    stamp = dt.datetime.fromisoformat(f[30]+"T"+f[31]).replace(tzinfo=TZ)
    p, prev = number(f[3]), number(f[2])
    state=f[32].strip() if len(f)>32 else ""
    halted=state in ("02","03") and number(f[8])==0 and number(f[9])==0
    if prev <= 0 or (p <= 0 and not halted):
        raise ValueError("QUOTE_PRICE")
    return {"provider_trade_status":state,"suspension_marker":halted,"source":"sina","symbol":symbol,"name":f[0],"quote_at":stamp.isoformat(),
            "price":p if p>0 else None,"prev_close":prev,"open":number(f[1]),"change_pct":(p/prev-1)*100 if p>0 else None,
            "high":number(f[4]),"low":number(f[5]),"volume_raw":f[8],"amount_raw":f[9],
            "raw_field_units_unverified":True}

def classify(stamp, received):
    if stamp.date()!=received.date() or stamp>received+dt.timedelta(seconds=2):
        return "STALE_OR_INVALID"
    hm=received.hour*60+received.minute
    age=(received-stamp).total_seconds()
    if 570<=hm<690 or 780<=hm<900:
        return "LIVE" if -2<=age<=60 else "STALE_OR_INVALID"
    return "STALE_OR_INVALID"

def quote(provider, symbol):
    if provider=="tencent":
        txt, received=get("https://qt.gtimg.cn/q="+symbol,"gb18030")
    else:
        txt, received=get("https://hq.sinajs.cn/list="+symbol,"gb18030","https://finance.sina.com.cn/")
    return quote_from_response(provider, symbol, txt, received)


def quote_from_response(provider, symbol, txt, received):
    row=(parse_tencent if provider=="tencent" else parse_sina)(txt,symbol)
    stamp=dt.datetime.fromisoformat(row["quote_at"])
    quality=classify(stamp,received)
    if stamp.date()==received.date() and stamp<=received+dt.timedelta(seconds=2) and row.get("suspension_marker"):
        quality="SUSPENDED"
    elif quality=="LIVE" and (number(row["volume_raw"])<=0 or number(row["amount_raw"])<=0):
        quality="NO_TRADE_UNVERIFIED"
    row.update(received_at=received.isoformat(),age_seconds=(received-stamp).total_seconds(),quality=quality)
    return row

def minute_boundary_tail(stamp, received, index, count):
    """Exclude, never consume, a single adjacent future minute label at the tail."""
    return (index == count - 1 and stamp > received
            and stamp == received.replace(second=0, microsecond=0) + dt.timedelta(minutes=1))


def timestamp_error(code, stamp, received):
    # Only public timestamp metadata, never response bodies or credentials.
    return ValueError(f"{code}:point={stamp.isoformat()},received={received.isoformat()}")


def completed_minute_labels(received):
    expected=[]
    for begin,end in [(570,690),(780,900)]:
        for hm in range(begin+1,end+1):
            t=dt.datetime.combine(received.date(),dt.time(hm//60,hm%60),TZ)
            if t<=received.replace(second=0,microsecond=0)-dt.timedelta(minutes=1):
                expected.append(t.strftime("%H%M"))
    return expected


def parse_minute(text, received, symbol):
    return minute_block(json.loads(text)["data"][symbol]["data"], received, "tencent")


def minute_block(block, received, source):
    date=dt.datetime.strptime(str(block["date"]).replace("-",""),"%Y%m%d").date()
    if date!=received.date():
        raise ValueError(f"MINUTE_DATE_MISMATCH:date={date},received={received.isoformat()}")
    rows=[]
    excluded_postclose=[]
    excluded_future=[]
    excluded_invalid=[]
    raw=block["data"]
    for index,s in enumerate(raw):
        f=s.split()
        if len(f)<3 or not re.fullmatch(r"\d{4}",f[0]):
            raise ValueError("MINUTE_SCHEMA")
        hhmm=dt.datetime.strptime(f[0],"%H%M").time()
        if hhmm>dt.time(15,0) and received.time()>=dt.time(15,0) and hhmm<=received.time():
            excluded_postclose.append(f[0])
            continue
        if not (dt.time(9,30)<=hhmm<=dt.time(11,30) or dt.time(13,0)<=hhmm<=dt.time(15,0)):
            raise ValueError("MINUTE_SESSION_INVALID:" + f[0])
        stamp=dt.datetime.combine(date,hhmm,TZ)
        if stamp>received:
            if minute_boundary_tail(stamp,received,index,len(raw)):
                excluded_future.append(f[0])
                continue
            raise timestamp_error("MINUTE_FUTURE",stamp,received)
        try:
            p,v=number(f[1]),number(f[2])
            a=number(f[3]) if len(f)>3 else None
            if p<=0 or v<0 or (a is not None and a<0):
                raise ValueError("MINUTE_VALUE_INVALID")
        except (ValueError,TypeError,OverflowError):
            excluded_invalid.append(f[0])
            continue
        if rows and (f[0]<=rows[-1]["time"] or v<rows[-1]["cumulative_volume_raw"] or
                     (a is not None and rows[-1]["cumulative_amount_raw"] is not None and a<rows[-1]["cumulative_amount_raw"])):
            raise ValueError("MINUTE_SEQUENCE_INVALID")
        rows.append({"time":f[0],"price":p,"cumulative_volume_raw":v,"cumulative_amount_raw":a})
    if not rows:
        raise ValueError("MINUTE_EMPTY")
    stamp=dt.datetime.combine(date,dt.datetime.strptime(rows[-1]["time"],"%H%M").time(),TZ)
    expected=completed_minute_labels(received)
    present={r["time"] for r in rows}
    # Invalid completed points remain explicit gaps; never invent a point or fill with zero.
    missing=sorted(set(t for t in expected if t not in present) | set(excluded_invalid))
    return {"source":source,"trade_date":str(date),"received_at":received.isoformat(),"last_minute_at":stamp.isoformat(),
            "quality":classify(stamp,received),"unit_conversion_verified":False,
            "expected_completed_minutes":len(expected),"missing_minutes":missing,
            "excluded_postclose_times":excluded_postclose,"excluded_future_times":excluded_future,
            "excluded_invalid_times":excluded_invalid,"points":rows}

def parse_east_minute(body, received, symbol):
    market=1 if symbol.startswith("sh") else 0
    if body.get("code")!=symbol[2:] or body.get("market")!=market:
        raise ValueError("MINUTE_IDENTITY_MISMATCH")
    # trends2 reports increments in lots and CNY, including the opening auction.
    # Accumulate only a single session. Never carry an amount across a gap.
    rows=[]
    lots=cents=0
    for line in body["trends"]:
        fields=line.split(",")
        if len(fields)!=8 or not re.fullmatch(r"\d{4}-\d{2}-\d{2} \d{2}:\d{2}",fields[0]):
            raise ValueError("MINUTE_SCHEMA")
        stamp,op,close,high,low,volume,amount,_=fields
        if stamp[:10]!=str(received.date()):
            raise ValueError("MINUTE_DATE_MISMATCH")
        label=stamp[11:].replace(":","")
        if label=="1300" or (not rows and label!="0930"):
            raise ValueError("MINUTE_SESSION_INVALID")
        if not re.fullmatch(r"\d+",volume) or not re.fullmatch(r"\d+(?:\.\d{1,2})?",amount):
            raise ValueError("MINUTE_INCREMENT_INVALID")
        o,c,h,l=map(number,(op,close,high,low))
        if not 0<l<=min(o,c)<=max(o,c)<=h:
            raise ValueError("MINUTE_PRICE_INVALID")
        yuan,_,fraction=amount.partition(".")
        cents+=int(yuan)*100+int(fraction.ljust(2,"0"))
        lots+=int(volume)
        rows.append(f"{label} {c} {lots} {cents//100}.{cents%100:02d}")
    result=minute_block({"date":str(received.date()),"data":rows},received,"eastmoney")
    result["endpoint"]="stock/trends2/get"
    return result


def minute(symbol):
    url="https://web.ifzq.gtimg.cn/appstock/app/minute/query?code="+symbol
    return retry_session_component(lambda: get(url),lambda text,received:parse_minute(text,received,symbol))


def retry_session_component(fetch, parse):
    """At most one new request for a time-related rejection or stale live-session data."""
    first_error=None
    partial=None
    for attempt in range(2):
        try:
            text,received=fetch()
            result=parse(text,received)
            if result["quality"]!="STALE_OR_INVALID" and not result.get("missing_minutes"):
                return result
            # Prefer a verified live partial result over a later invalid response.
            if result["quality"]=="LIVE":
                partial=result
            if attempt:
                return partial or result
        except ValueError as exc:
            if not str(exc).startswith(("MINUTE_FUTURE","MINUTE_DATE_MISMATCH","MINUTE_EMPTY")):
                if partial is not None:
                    return partial
                raise
            if attempt:
                if partial is not None:
                    return partial
                raise
            first_error=exc
        except RuntimeError:
            if partial is not None:
                return partial
            raise
        time.sleep(.5)
    if first_error is not None:
        raise first_error
    raise ValueError("SESSION_COMPONENT_UNAVAILABLE")

def _daily_rows(series,received,provider):
    rows=[]
    for f in series:
        day=dt.date.fromisoformat(f[0])
        if day>=received.date():
            continue
        o,c,h,l,v=map(number,f[1:6])
        if min(o,c,h,l)<=0 or h<max(o,c,l) or l>min(o,c,h) or v<0 or (rows and f[0]<=rows[-1]["date"]):
            raise ValueError("DAILY_INVALID")
        rows.append({"date":f[0],"open":o,"close":c,"high":h,"low":l,"volume_raw":v})
    if len(rows)<30:
        raise ValueError("DAILY_INCOMPLETE")
    return {"source":provider,"adjustment":"qfq","received_at":received.isoformat(),"bars":rows[-30:]}


def daily(symbol):
    url="https://web.ifzq.gtimg.cn/appstock/app/fqkline/get?param="+urllib.parse.quote(symbol+",day,,,40,qfq",safe=",")
    txt, received=get(url)
    block=json.loads(txt)["data"][symbol]
    # Never silently substitute an unadjusted series for qfq.
    if "qfqday" not in block:
        raise ValueError("ADJUSTMENT_UNCONFIRMED")
    return _daily_rows(block["qfqday"],received,"tencent")


def sina_daily(symbol,expected,sessions,quote):
    if quote.get("symbol")!=symbol or quote.get("quality")!="LIVE":
        raise ValueError("DAILY_IDENTITY_UNVERIFIED")
    end=dt.date.fromisoformat(expected)
    raw=_akshare("""import ast,sys
from akshare.stock import stock_zh_a_sina as sina
# The pinned adapter evaluates qfq.js. Accept only literal data in this worker.
sina.eval=ast.literal_eval
s,b,e=sys.argv[1:]
x=sina.stock_zh_a_daily(symbol=s,start_date=b,end_date=e,adjust='qfq')
x['date']=x.date.astype(str).str[:10]
print(x[['date','open','close','high','low','volume']].to_json(orient='values'))""",
                 symbol,(end-dt.timedelta(days=100)).strftime("%Y%m%d"),end.strftime("%Y%m%d"),timeout=25)
    # Sina volume is shares. The collector and the historical sample gate use lots.
    series=([*r[:5],number(r[5])/100] for r in raw)
    result=_daily_rows(series,now(),"sina")
    bars=result["bars"]
    if bars[-1]["date"]!=expected or any(dt.date.fromisoformat(r["date"]) not in sessions
                                        or r["volume_raw"]<=0 for r in bars):
        raise ValueError("DAILY_SESSION_MISMATCH")
    if abs(bars[-1]["close"]-number(quote["prev_close"]))>=.005:
        raise ValueError("DAILY_PREV_CLOSE_MISMATCH")
    return result


def fetch_eastmoney_flow(symbol):
    params={"secid":("1." if symbol.startswith("sh") else "0.")+symbol[2:],"klt":"1","lmt":"300","fields1":"f1,f2,f3,f7","fields2":"f51,f52,f53,f54,f55,f56,f57"}
    # eastmoney_flow owns the single retry across transport and data errors.
    return get("https://push2.eastmoney.com/api/qt/stock/fflow/kline/get?"+urllib.parse.urlencode(params),
               referer="https://quote.eastmoney.com/",attempts=1)


def eastmoney_flow(symbol):
    # Only the admitted live endpoint, at most one retry.
    partial=None
    errors=[]
    for attempt in range(2):
        try:
            text,received=fetch_eastmoney_flow(symbol)
            result=parse_eastmoney_flow(text,received,symbol)
            result["endpoint"]="push2"
            if result["quality"]=="LIVE" and not result["missing_minutes"]:
                result["endpoint_errors"]=errors
                return result
            if result["quality"]=="LIVE" and (partial is None or len(result["missing_minutes"])<len(partial["missing_minutes"])):
                partial=result
            errors.append("push2"+":INCOMPLETE_OR_STALE")
        except RuntimeError as exc:
            errors.append("push2"+":"+str(exc))
            if any(":"+str(code) in str(exc) for code in (401,403,429)):
                break
        except ValueError as exc:
            errors.append("push2"+":"+str(exc)[:100])
            if not str(exc).startswith(("FLOW_EMPTY","FLOW_DATE_MISMATCH","FLOW_FUTURE")):
                break
        if not attempt:
            time.sleep(.5)
    if partial is not None:
        partial["endpoint_errors"]=errors
        return partial
    raise ValueError("FLOW_ENDPOINTS_UNAVAILABLE:"+";".join(errors))


def parse_eastmoney_flow(txt,received,symbol):
    body=json.loads(txt)
    block=body.get("data")
    if body.get("rc")!=0 or not isinstance(block,dict) or str(block.get("code"))!=symbol[2:]:
        raise ValueError("FLOW_SCHEMA_OR_SYMBOL")
    rows=[]
    excluded_future=[]
    excluded_invalid=[]
    raw=block.get("klines") or []
    for index,line in enumerate(raw):
        f=line.split(",")
        if len(f)<6:
            raise ValueError("FLOW_COLUMNS")
        stamp=dt.datetime.fromisoformat(f[0]).replace(tzinfo=TZ)
        if stamp.date()!=received.date():
            raise timestamp_error("FLOW_DATE_MISMATCH",stamp,received)
        if stamp>received:
            if minute_boundary_tail(stamp,received,index,len(raw)) and (
                    dt.time(9,30)<=stamp.time()<=dt.time(11,30) or dt.time(13,0)<=stamp.time()<=dt.time(15,0)):
                excluded_future.append(stamp.isoformat())
                continue
            raise timestamp_error("FLOW_FUTURE",stamp,received)
        if not (dt.time(9,30)<=stamp.time()<=dt.time(11,30) or dt.time(13,0)<=stamp.time()<=dt.time(15,0)):
            continue
        if rows and stamp<=dt.datetime.fromisoformat(rows[-1]["time"]):
            raise ValueError("FLOW_ORDER")
        try:
            main,small,mid,large,superlarge=map(number,f[1:6])
            if abs(main-large-superlarge)>max(100,abs(main)*.001):
                raise ValueError("FLOW_MAIN_RECONCILIATION")
        except (ValueError,TypeError,OverflowError):
            excluded_invalid.append(stamp.isoformat())
            continue
        rows.append({"time":stamp.isoformat(),"main_net":main,"small_net":small,"mid_net":mid,"large_net":large,"super_net":superlarge})
    if not rows:
        raise ValueError("FLOW_EMPTY")
    stamp=dt.datetime.fromisoformat(rows[-1]["time"])
    present={dt.datetime.fromisoformat(row["time"]).strftime("%H%M") for row in rows}
    missing=sorted(set(t for t in completed_minute_labels(received) if t not in present) |
                   {dt.datetime.fromisoformat(t).strftime("%H%M") for t in excluded_invalid})
    return {"source":"eastmoney","received_at":received.isoformat(),"last_minute_at":stamp.isoformat(),
            "quality":classify(stamp,received),"missing_minutes":missing,
            "unit":"CNY_candidate","cumulative_semantics_verified":False,
            "excluded_future_times":excluded_future,"excluded_invalid_times":excluded_invalid,
            "points":rows}

def fetch_day_sessions(symbol):
    txt,received=get("https://web.ifzq.gtimg.cn/appstock/app/day/query?code="+symbol)
    block=json.loads(txt)["data"][symbol]["data"]
    if not isinstance(block,list):
        raise ValueError("FIVE_DAY_SCHEMA")
    return block,received


def day_minute(block,received):
    # Only the current session in this round's response, never a previous trading day.
    today=[x for x in block if str(x["date"]).replace("-","")==received.strftime("%Y%m%d")]
    if len(today)!=1:
        raise ValueError("MINUTE_CURRENT_SESSION_UNAVAILABLE")
    result=minute_block(today[0],received,"tencent")
    result["endpoint"]="day/query"
    return result


def parse_day_history(block,received):
    sessions=[]
    for item in block:
        date=dt.datetime.strptime(str(item["date"]).replace("-",""),"%Y%m%d").date()
        if date>=received.date():
            continue
        rows=[]
        for line in item["data"]:
            f=line.split()
            if len(f)<3:
                raise ValueError("HISTORY_COLUMNS")
            t=dt.datetime.strptime(f[0],"%H%M").time()
            if not (dt.time(9,30)<=t<=dt.time(11,30) or dt.time(13,0)<=t<=dt.time(15,0)):
                continue
            p,v=number(f[1]),number(f[2])
            a=number(f[3]) if len(f)>3 else None
            if p<=0 or v<0 or (rows and (f[0]<=rows[-1]["time"] or v<rows[-1]["volume_raw"])):
                raise ValueError("HISTORY_SEQUENCE")
            rows.append({"time":f[0],"price":p,"volume_raw":v,"amount_raw":a})
        if rows:
            sessions.append({"date":str(date),"points":rows})
    sessions.sort(key=lambda row:row["date"])
    if len(sessions)<3 or len({r["date"] for r in sessions})!=len(sessions):
        raise ValueError("HISTORY_INSUFFICIENT")
    return {"source":"tencent","received_at":received.isoformat(),"sessions":sessions,"volume_semantics_verified":False}
