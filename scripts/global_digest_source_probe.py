"""Research-only source probe. No production writes, no model calls, no schedule."""
from __future__ import annotations
import argparse
import concurrent.futures
import datetime as dt
import importlib.metadata
import json
import math
import re
from html.parser import HTMLParser
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urljoin
from zoneinfo import ZoneInfo
import subprocess
import sys
import time
from pathlib import Path
from urllib.parse import urlsplit
from urllib.request import Request, urlopen

NEWSNOW = "https://newsnow.busiyi.world/api/s?id="
BLS = "https://www.bls.gov/schedule/news_release/bls.ics"
NBS = "https://www.stats.gov.cn/sj/fbrc/bnxxfb/"
LIMIT = 4 * 1024 * 1024
UTC = dt.timezone.utc

def now():
    return dt.datetime.now(UTC).isoformat()

def get(url, referer=None):
    headers = {"User-Agent": "global-digest-research/0.2", "Accept": "*/*"}
    if referer:
        headers["Referer"] = referer
    request = Request(url, headers=headers)
    with urlopen(request, timeout=10) as response:
        raw = response.read(LIMIT + 1)
        if len(raw) > LIMIT:
            raise ValueError("RESPONSE_TOO_LARGE")
        return raw, response.headers.get_content_type()

def parse_hotlist(raw, expected):
    payload = json.loads(raw)
    if not isinstance(payload, dict) or payload.get("id") != expected:
        raise ValueError("HOTLIST_ID_MISMATCH")
    if payload.get("status") not in ("success", "cache"):
        raise ValueError("HOTLIST_STATUS_INVALID")
    rows = payload.get("items")
    if not isinstance(rows, list) or not rows:
        raise ValueError("HOTLIST_EMPTY_OR_INVALID")
    good = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        title, url = row.get("title"), row.get("url")
        if isinstance(title, str) and title.strip() and isinstance(url, str):
            u = urlsplit(url)
            if u.scheme in ("http", "https") and u.netloc:
                good.append({"title": title[:250], "url": url, "provider_id": row.get("id")})
    if not good:
        raise ValueError("HOTLIST_NO_VALID_ITEMS")
    # Cache update is not article publication time. Historical replay needs an
    # archived snapshot, not a fresh request made after the requested cutoff.
    return {"valid_items": len(good), "total_items": len(rows),
            "provider_updated_at_raw": payload.get("updatedTime"),
            "provider_status": payload.get("status"), "sample": good[:3],
            "temporal_eligibility": "UNVERIFIED"}

def parse_ics(raw):
    lines = raw.decode("utf-8-sig").splitlines()
    if not lines or lines[0].strip() != "BEGIN:VCALENDAR" or "END:VCALENDAR" not in lines:
        raise ValueError("INVALID_ICAL")
    unfolded = []
    for line in lines:
        if line.startswith((" ", "\t")) and unfolded:
            unfolded[-1] += line[1:]
        else:
            unfolded.append(line)
    events, current = [], None
    for line in unfolded:
        if line == "BEGIN:VEVENT":
            if current is not None:
                raise ValueError("NESTED_EVENT")
            current = {}
        elif line == "END:VEVENT":
            if current is None or not current.get("DTSTART") or not current.get("SUMMARY"):
                raise ValueError("INVALID_EVENT")
            events.append(current)
            current = None
        elif current is not None and ":" in line:
            key, value = line.split(":", 1)
            name = key.split(";", 1)[0]
            if name in ("DTSTART", "SUMMARY", "UID", "STATUS", "RRULE"):
                current[name] = value
                if name == "DTSTART":
                    current["DTSTART_PARAMS"] = key
    if not events or current is not None:
        raise ValueError("NO_COMPLETE_EVENTS")
    # Discovery only: recurrence, cancellations, timezone normalization,
    # calendar vintage and next-seven-day coverage are not yet certified.
    return {"events": len(events), "sample": events[:3],
            "temporal_eligibility": "UNVERIFIED"}

def hot(source):
    raw, kind = get(NEWSNOW + source)
    if kind != "application/json":
        raise ValueError("EXPECTED_JSON")
    return parse_hotlist(raw, source)

def bls():
    raw, _ = get(BLS)
    return parse_ics(raw)

def nbs():
    raw, kind = get(NBS)
    if kind != "text/html" or "发布日程" not in raw.decode("utf-8", errors="replace"):
        raise ValueError("NBS_EXPECTED_PAGE_NOT_FOUND")
    return {"bytes": len(raw), "page_marker": "发布日程", "scope": "DISCOVERY_ONLY"}

def ak_worker(name):
    import akshare as ak
    from zoneinfo import ZoneInfo
    start = (dt.datetime.now(ZoneInfo("Asia/Shanghai")).date() - dt.timedelta(days=14)).strftime("%Y%m%d")
    if name.startswith("cn_"):
        df = ak.index_zh_hist_em(symbol=name[3:], period="daily", start_date=start)
    elif name == "global_index_catalog":
        df = ak.index_global_spot_em()
    elif name == "global_futures_catalog":
        df = ak.futures_global_spot_em()
    elif name == "global_copper_history":
        df = ak.futures_global_hist_em(symbol="HG00Y")
    else:
        raise ValueError("UNKNOWN_PROBE")
    if df is None or df.empty:
        raise ValueError("EMPTY_TABLE")
    print(json.dumps({"akshare_version": importlib.metadata.version("akshare"),
        "rows": len(df), "columns": [str(x) for x in df.columns],
        "sample": json.loads((df.tail(3) if "catalog" not in name else df.head(100)).to_json(orient="records", force_ascii=False, date_format="iso")),
        "scope": "DISCOVERY_ONLY", "temporal_eligibility": "UNVERIFIED"}, ensure_ascii=False, allow_nan=False))

def ak_probe(name):
    # Separate process gives a hard timeout even when an SDK lacks timeout args.
    proc = subprocess.run([sys.executable, __file__, "--ak-worker", name],
                          capture_output=True, text=True, timeout=35)
    if proc.returncode:
        raise ValueError("AKSHARE_CALL_FAILED:" + (proc.stderr.strip().splitlines()[-1][:180] if proc.stderr.strip() else "NO_STDERR"))
    return json.loads(proc.stdout.strip().splitlines()[-1])

def run_one(name, fn, source):
    started = now()
    t = time.monotonic()
    errors = []
    for attempt in range(1, 3):
        try:
            data = fn()
            return {"name": name, "source": source, "status": "PROBE_OK",
                    "attempts": attempt, "prior_errors": errors, "started_at": started,
                    "finished_at": now(), "elapsed_s": round(time.monotonic()-t, 3), "data": data}
        except Exception as exc:
            # Keep diagnostics bounded; do not store full HTTP response bodies.
            errors.append(error_label(exc))
            if attempt == 1:
                time.sleep(1)
    return {"name": name, "source": source, "status": "PROBE_FAILED", "attempts": 2,
            "errors": errors, "started_at": started, "finished_at": now(),
            "elapsed_s": round(time.monotonic()-t, 3)}

def self_test():
    def must_reject(fn):
        try:
            fn()
        except (ValueError, TypeError):
            return
        raise AssertionError("expected rejection")
    hot_ok = {"id": "zhihu", "status": "success", "updatedTime": 1,
              "items": [{"title": "fixture", "url": "https://example.org/a", "id": 1}]}
    assert parse_hotlist(json.dumps(hot_ok).encode(), "zhihu")["valid_items"] == 1
    must_reject(lambda: parse_hotlist(b"<html>blocked</html>", "zhihu"))
    must_reject(lambda: parse_hotlist(json.dumps(hot_ok).encode(), "weibo"))
    must_reject(lambda: parse_hotlist(json.dumps({**hot_ok, "items": []}).encode(), "zhihu"))
    must_reject(lambda: parse_hotlist(json.dumps({**hot_ok, "status": "error"}).encode(), "zhihu"))
    must_reject(lambda: parse_hotlist(json.dumps({**hot_ok, "items": [{"title": "x", "url": "javascript:x"}]}).encode(), "zhihu"))
    ics = b"BEGIN:VCALENDAR\r\nBEGIN:VEVENT\r\nDTSTART;TZID=America/New_York:20261210T083000\r\nSUMMARY:Example\r\nEND:VEVENT\r\nEND:VCALENDAR\r\n"
    assert parse_ics(ics)["sample"][0]["DTSTART_PARAMS"] == "DTSTART;TZID=America/New_York"
    must_reject(lambda: parse_ics(b"<html>denied</html>"))
    must_reject(lambda: parse_ics(b"BEGIN:VCALENDAR\nEND:VCALENDAR"))
    must_reject(lambda: parse_ics(ics.replace(b"SUMMARY:Example\r\n", b"")))
    print("10 offline assertions passed; no live-source or production claim")

# Explicit research universe. A symbol candidate is not proof of identity.
CN = {"sse":"sh000001", "szse":"sz399001", "chinext":"sz399006", "star50":"sh000688"}
YAHOO = {
    "sse": ("000001.SS","INDEX","Asia/Shanghai","CNY","points"),
    "szse": ("399001.SZ","INDEX","Asia/Shanghai","CNY","points"),
    "chinext": ("399006.SZ","INDEX","Asia/Shanghai","CNY","points"),
    "star50": ("000688.SS","INDEX","Asia/Shanghai","CNY","points"),
    "hsi": ("^HSI","INDEX","Asia/Hong_Kong","HKD","points"),
    "hstech": ("HSTECH.HK","INDEX","Asia/Hong_Kong","HKD","points"),
    "nikkei": ("^N225","INDEX","Asia/Tokyo","JPY","points"),
    "kospi": ("^KS11","INDEX","Asia/Seoul","KRW","points"),
    "sp500": ("^GSPC","INDEX","America/New_York","USD","points"),
    "nasdaq_composite": ("^IXIC","INDEX","America/New_York","USD","points"),
    "dow": ("^DJI","INDEX","America/New_York","USD","points"),
    "gold": ("XAU/USD","SPOT","America/New_York","USD","USD/troy oz"),
    "silver": ("XAG/USD","SPOT","America/New_York","USD","USD/troy oz"),
    "copper": ("LME_CU_3M","LME_3M","Europe/London","USD","USD/metric tonne"),
    "wti": ("CL=F","FUTURE","America/New_York","USD","USD/bbl"),
}
# Yahoo is a new candidate, not a production dependency; a failed source
# remains failed, including HTTP restrictions, without attempts to bypass them.
YBASE = "https://query1.finance.yahoo.com/v8/finance/chart/"
HOT_AGG = "https://top.goodssoft.com/"
BLS_MIRROR = "https://blsmon1.bls.gov"
BLS_MAIN = "https://www.bls.gov"

def error_label(exc):
    if isinstance(exc, HTTPError):
        return "HTTP_" + str(exc.code)
    if isinstance(exc, URLError):
        return "URL_ERROR:" + type(exc.reason).__name__
    if isinstance(exc, subprocess.TimeoutExpired):
        return "SDK_TIMEOUT"
    return type(exc).__name__ + (":" + str(exc)[:200] if isinstance(exc, ValueError) else "")

def positive(value):
    if type(value) not in (int,float) or not math.isfinite(value) or value <= 0:
        raise ValueError("INVALID_PRICE")
    return float(value)

def parse_yahoo(raw, key, observed, expected_symbol=None, expected_name=None):
    alias, kind, tz, currency, unit = YAHOO[key]
    sym=expected_symbol or alias
    payload = json.loads(raw)
    chart = payload.get("chart", {})
    if chart.get("error") or not isinstance(chart.get("result"),list) or len(chart["result"]) != 1:
        raise ValueError("CHART_ERROR_OR_EMPTY")
    row = chart["result"][0]
    meta = row["meta"]
    if meta.get("symbol") != sym or meta.get("instrumentType") != kind:
        raise ValueError("SYMBOL_OR_INSTRUMENT_MISMATCH")
    raw_currency=meta.get("currency")
    # A price index is denominated in index points, not a currency amount.
    # This sole documented provider omission is accepted as a research
    # candidate only, under exact symbol, index type, name and exchange.
    # Never accept an explicit contradictory currency or an ETF.
    if key=="hstech":
        if (meta.get("longName") or meta.get("shortName"))!="Hang Seng TECH Index" or meta.get("exchangeName")!="HKG":
            raise ValueError("HSTECH_IDENTITY_MISMATCH")
        if raw_currency not in (None,"HKD"):
            raise ValueError("CURRENCY_MISMATCH")
    elif raw_currency != currency:
        raise ValueError("CURRENCY_MISMATCH")
    # For futures, exchange timezone can be Chicago; record provider timezone
    # rather than reinterpret bars in Beijing. Do not infer settlement.
    actual_tz = meta.get("exchangeTimezoneName")
    allowed_tz = {tz, "America/Chicago"} if kind == "FUTURE" else {tz}
    if actual_tz not in allowed_tz:
        raise ValueError("EXCHANGE_TIMEZONE_MISMATCH")
    zone = ZoneInfo(actual_tz)
    ts = row["timestamp"]
    bars = row["indicators"]["quote"][0]["close"]
    if not isinstance(ts,list) or not isinstance(bars,list) or len(ts) != len(bars) or not ts:
        raise ValueError("BARS_SHAPE")
    valid = []
    prior = None
    days = set()
    for t,p in zip(ts,bars):
        if type(t) not in (int,float) or not math.isfinite(t) or (prior is not None and t <= prior):
            raise ValueError("BAR_TIMESTAMP_INVALID")
        prior = t
        stamp = dt.datetime.fromtimestamp(t,UTC)
        if stamp > observed:
            raise ValueError("FUTURE_BAR")
        date = stamp.astimezone(zone).date().isoformat()
        if date in days:
            raise ValueError("DUPLICATE_TRADE_DATE")
        days.add(date)
        if p is not None:
            valid.append({"bar_start_at":stamp.isoformat(),"provider_local_date":date,"close":positive(p)})
    if not valid or bars[-1] is None:
        raise ValueError("LATEST_BAR_MISSING")
    name = meta.get("longName") or meta.get("shortName")
    if expected_name is not None and name!=expected_name:
        raise ValueError("NAMED_CONTRACT_NAME_MISMATCH")
    return {"market_id":key,"provider_symbol":sym,"provider_name":name,
            "provider_market_time_raw":meta.get("regularMarketTime"),"provider_market_price_raw":meta.get("regularMarketPrice"),"provider_exchange":meta.get("exchangeName"),
            "provider_currency":raw_currency,"reference_currency":currency,"provider_timezone":actual_tz,
            "expected_unit":unit,"instrument_type":kind,"bars":valid[-3:],
            "quote_type":"supplier_daily_bar_close_candidate",
            "session_validation":"UNVERIFIED","contract_roll":"UNVERIFIED" if kind=="FUTURE" else None,
            "temporal_eligibility":"UNVERIFIED"}

FUTURE_PRODUCTS={"wti":("CL","Crude Oil","NYM")}
MONTH_CODES=dict(zip(("Jan","Feb","Mar","Apr","May","Jun","Jul","Aug","Sep","Oct","Nov","Dec"),"FGHJKMNQUVXZ"))
def contract_identity(key,name,as_of):
    product,label,exchange=FUTURE_PRODUCTS[key]
    m=re.fullmatch(re.escape(label)+r" ([A-Z][a-z]{2}) (\d{2})",name or "")
    if not m or m.group(1) not in MONTH_CODES:
        raise ValueError("FUTURES_CONTRACT_NAME_UNPARSED")
    month,yy=m.groups()
    year=2000+int(yy)
    number=list(MONTH_CODES).index(month)+1
    local=as_of.astimezone(ZoneInfo("America/Chicago")).date()
    if not (0 <= (year-local.year)*12+number-local.month <= 18):
        raise ValueError("FUTURES_CONTRACT_MONTH_OUT_OF_RANGE")
    return product+MONTH_CODES[month]+yy+"."+exchange,f"{year}-{number:02d}",exchange

def yahoo(key):
    sym = YAHOO[key][0]
    url=YBASE+quote(sym,safe="")+"?range=1mo&interval=1d"
    raw, _ = get(url)
    observed=dt.datetime.now(UTC)
    data=parse_yahoo(raw,key,observed)
    if key not in FUTURE_PRODUCTS:
        return {**data,"source_url":url}
    # Resolve the displayed contract, but NEVER use the continuous-alias
    # historical close as that contract's price. The alias can roll while
    # the history still contains an expiring contract.
    contract,month,exchange=contract_identity(key,data["provider_name"],observed)
    if data["provider_exchange"]!=exchange:
        raise ValueError("FUTURES_ALIAS_EXCHANGE_MISMATCH")
    exact_url=YBASE+quote(contract,safe="")+"?range=1mo&interval=1d"
    exact_raw,_=get(exact_url)
    exact=parse_yahoo(exact_raw,key,dt.datetime.now(UTC),contract,data["provider_name"])
    if exact["provider_exchange"]!=exchange:
        raise ValueError("FUTURES_CONTRACT_EXCHANGE_MISMATCH")
    if exact["bars"][-1]["provider_local_date"]!=data["bars"][-1]["provider_local_date"]:
        raise ValueError("ALIAS_CONTRACT_DATE_MISMATCH")
    return {**exact,"source_url":exact_url,"continuous_alias":sym,"contract_month":month,
            "contract_selection":"supplier_displayed_named_contract",
            "quote_type":"supplier_named_contract_daily_bar_close_candidate",
            "contract_roll":"NAMED_CONTRACT_SERIES",
            "alias_history_close_diagnostic":data["bars"][-1]["close"],
            "alias_market_price_diagnostic":data.get("provider_market_price_raw")}


def parse_cn_quote(text, provider, symbol):
    # Reuse the field contract already used by the repository's intraday
    # collector. This research parser accepts INDEX quotes, not trade orders.
    prefix = "v_" if provider=="tencent" else "hq_str_"
    m = re.search(re.escape(prefix+symbol)+r'="([^"]+)"',text)
    if not m:
        raise ValueError("QUOTE_SYMBOL_MISSING")
    if provider=="tencent":
        f=m.group(1).split("~")
        if len(f)<39 or f[2]!=symbol[2:]:
            raise ValueError("QUOTE_SCHEMA")
        stamp=dt.datetime.strptime(f[30],"%Y%m%d%H%M%S")
        name,p,prev=f[1],float(f[3]),float(f[4])
    else:
        f=m.group(1).split(",")
        if len(f)<32:
            raise ValueError("QUOTE_SCHEMA")
        stamp=dt.datetime.fromisoformat(f[30]+"T"+f[31])
        name,p,prev=f[0],float(f[3]),float(f[2])
    stamp=stamp.replace(tzinfo=ZoneInfo("Asia/Shanghai"))
    expected={"sh000001":("上证指数","上证综指"),"sz399001":("深证成指","深成指"),
              "sz399006":("创业板指",),"sh000688":("科创50","科创板50","科创50指数")}
    if name.strip() not in expected[symbol]:
        raise ValueError("INDEX_NAME_MISMATCH:"+name[:60])
    if stamp>dt.datetime.now(UTC):
        raise ValueError("FUTURE_QUOTE")
    p,prev=positive(p),positive(prev)
    return {"provider_symbol":symbol,"provider_name":name,"quote_at":stamp.isoformat(),
            "price":p,"prev_close":prev,"change_pct":(p/prev-1)*100,
            "unit":"points","quote_type":"supplier_latest_quote_candidate",
            "session_validation":"UNVERIFIED","temporal_eligibility":"UNVERIFIED"}

def cn_batch(provider):
    base="https://qt.gtimg.cn/q=" if provider=="tencent" else "https://hq.sinajs.cn/list="
    source_url=base+",".join(CN.values())
    raw,_=get(source_url,None if provider=="tencent" else "https://finance.sina.com.cn/")
    text=raw.decode("gb18030")
    valid,errors={},{}
    for key,sym in CN.items():
        try:
            valid[key]={**parse_cn_quote(text,provider,sym),"source_url":source_url}
        except Exception as exc:
            errors[key]=error_label(exc)
    if not valid:
        raise ValueError("NO_VALID_INDEX_QUOTES:"+json.dumps(errors,ensure_ascii=False))
    return {"candidates":valid,"missing":errors,"valid_items":len(valid),
            "temporal_eligibility":"UNVERIFIED"}

class Links(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.links=[]
        self.current=None
    def handle_starttag(self,tag,attrs):
        if tag=="a":
            self.current=[dict(attrs).get("href",""),[]]
    def handle_data(self,data):
        if self.current is not None:
            self.current[1].append(data)
    def handle_endtag(self,tag):
        if tag=="a" and self.current is not None:
            href,parts=self.current
            self.links.append((href," ".join(" ".join(parts).split())))
            self.current=None

def parse_aggregate(raw,base=HOT_AGG):
    parser=Links()
    parser.feed(raw.decode("utf-8",errors="replace"))
    results={"weibo":[],"zhihu":[]}
    seen=set()
    for href,title in parser.links:
        u=urlsplit(urljoin(base,href))
        host=u.hostname or ""
        provider="weibo" if host=="s.weibo.com" else "zhihu" if host=="www.zhihu.com" and u.path.startswith("/question/") else None
        # Only outbound topic links, not generic entry/navigation links.
        if provider and u.scheme=="https" and len(title)>=5 and (provider!="weibo" or u.query) and u.geturl() not in seen:
            results[provider].append({"title_raw":title[:250],"url":u.geturl()})
            seen.add(u.geturl())
    if not any(results.values()):
        raise ValueError("NO_OUTBOUND_TOPIC_LINKS")
    return {"counts":{k:len(v) for k,v in results.items()},"missing_platforms":[k for k,v in results.items() if not v],"sample":{k:v[:5] for k,v in results.items()},"items":results,
            "temporal_eligibility":"UNVERIFIED","discussion_verified":False}

def hot_aggregate():
    raw,_=get(HOT_AGG)
    return parse_aggregate(raw)

def bls_month(base,year,month):
    url=f"{base}/schedule/{year}/{month:02d}_sched_list.htm"
    raw,kind=get(url)
    if kind!="text/html":
        raise ValueError("EXPECTED_HTML")
    txt=raw.decode("utf-8",errors="replace")
    # Discovery only: capture month and dated release list, not just a 200.
    import html
    clean=html.unescape(re.sub(r"<[^>]+>"," ",txt))
    clean=" ".join(clean.split())
    month_name=dt.date(year,month,1).strftime("%B")
    if not re.search(r"Schedule of Selected Releases",clean,re.I) or f"{month_name} {year}" not in clean:
        raise ValueError("BLS_MONTH_IDENTITY")
    patt=rf"(?:Monday|Tuesday|Wednesday|Thursday|Friday|Saturday|Sunday),?\s+{month_name}\s+\d{{1,2}},?\s+{year}\s+\d{{1,2}}:\d{{2}}\s+(?:AM|PM)"
    matches=list(re.finditer(patt,clean,re.I))
    if not matches:
        raise ValueError("BLS_NO_DATED_RELEASE_ROWS")
    return {"source_url":url,"month":f"{year}-{month:02d}","dated_rows":len(matches),
            "sample":[clean[m.start():min(m.end()+180,matches[i+1].start() if i+1<len(matches) else len(clean))] for i,m in enumerate(matches)],
            "timezone":"America/New_York","temporal_eligibility":"UNVERIFIED"}


def hstech_metadata():
    raw,kind=get(YBASE+quote("HSTECH.HK",safe="")+"?range=1mo&interval=1d")
    payload=json.loads(raw)
    chart=payload.get("chart",{})
    if chart.get("error") or not isinstance(chart.get("result"),list) or len(chart["result"])!=1:
        raise ValueError("CHART_ERROR_OR_EMPTY")
    row=chart["result"][0]
    meta=row["meta"]
    keys=("symbol","instrumentType","currency","exchangeTimezoneName","exchangeName","shortName","longName","regularMarketTime","regularMarketPrice")
    return {"metadata":{k:meta.get(k) for k in keys},
            "timestamps_tail":row.get("timestamp",[])[-3:],
            "closes_tail":row["indicators"]["quote"][0]["close"][-3:],
            "scope":"DIAGNOSTIC_ONLY","temporal_eligibility":"UNVERIFIED"}

def hstech_investing():
    url="https://hk.investing.com/indices/hang-seng-tech-historical-data"
    raw,kind=get(url)
    if kind!="text/html":
        raise ValueError("EXPECTED_HTML")
    import pandas as pd
    from io import StringIO
    text=raw.decode("utf-8",errors="replace")
    if "恒生科技" not in text and "恆生科技" not in text and "Hang Seng Tech" not in text:
        raise ValueError("INDEX_IDENTITY_NOT_FOUND")
    tables=pd.read_html(StringIO(text))
    candidates=[]
    for table in tables:
        columns=[str(x) for x in table.columns]
        if len(table)>=2 and any("日期" in x or "Date" in x for x in columns):
            candidates.append({"columns":columns,"sample":json.loads(table.head(5).to_json(orient="records",force_ascii=False,date_format="iso"))})
    if not candidates:
        raise ValueError("HISTORY_TABLE_NOT_FOUND")
    return {"source_url":url,"tables":candidates,"scope":"DIAGNOSTIC_ONLY","temporal_eligibility":"UNVERIFIED"}


def parse_nbs_calendar(raw,year):
    import pandas as pd
    from io import StringIO
    text=raw.decode("utf-8",errors="replace")
    if f"{year}年国家统计局主要统计信息发布日程表" not in text:
        # The title may contain markup or spacing.
        clean="".join(re.sub(r"<[^>]*>","",text).split())
        if f"{year}年国家统计局主要统计信息发布日程表" not in clean:
            raise ValueError("NBS_YEAR_IDENTITY")
    tables=pd.read_html(StringIO(text),header=None)
    wanted=["序号","内容"]+[f"{m}月" for m in range(1,13)]
    def compact(v):
        return "".join(str(v).replace("：",":").split())
    valid=[]
    for tab in tables:
        if len(tab.columns)!=14:
            continue
        vals=[[compact(v) for v in row] for row in tab.to_numpy().tolist()]
        headers=[compact(v) for v in tab.columns]
        if headers==wanted:
            body=vals
        else:
            ix=next((i for i,v in enumerate(vals) if v==wanted),None)
            if ix is None:
                continue
            body=vals[ix+1:]
        events=[]
        by_id={}
        for row in body:
            if not row[0].isdigit() or not row[1] or row[1]=="nan":
                continue
            key=(row[0],row[1])
            by_id.setdefault(key,[]).append(row[2:])
        if len(by_id)<10:
            continue
        for (_,title),rr in by_id.items():
            for m in range(1,13):
                cell=" ".join(dict.fromkeys(row[m-1] for row in rr))
                days=re.findall(r"(\d{1,2})/([一二三四五六日天])",cell)
                times=re.findall(r"(?<!\d)(\d{1,2}):(\d{2})(?!\d)",cell)
                days=list(dict.fromkeys(days)); times=list(dict.fromkeys(times))
                if not days and not times:
                    if not re.search(r"[0-9]",cell):
                        continue
                    raise ValueError("NBS_CELL_UNPARSED")
                if len(days)>1 and len(times)==1 and "采购经理指数" in title:
                    # NBS publishes two PMI dates in March 2026 (one delayed
                    # by Spring Festival, note 5), with a shared time cell.
                    # Reject arbitrary multi-date/one-time cells elsewhere.
                    if year==2026 and m==3 and days==[("4","三"),("31","二")] and times==[("9","30")]:
                        times=times*len(days)
                if len(days)!=len(times):
                    raise ValueError(f"NBS_DAY_TIME_PAIR_MISMATCH:{title[:30]}:{m}:{cell[:70]}")
                for (d,wd),(h,minute) in zip(days,times):
                    value=dt.datetime(year,m,int(d),int(h),int(minute),tzinfo=ZoneInfo("Asia/Shanghai"))
                    if "一二三四五六日"[value.weekday()]!=wd.replace("天","日"):
                        raise ValueError("NBS_WEEKDAY_MISMATCH")
                    events.append({"title":title,"beijing_at":value.isoformat(),"schedule_kind":"published_preliminary_plan"})
        if events:
            valid.append(events)
    if len(valid)!=1:
        raise ValueError("NBS_ANNUAL_TABLE_AMBIGUOUS_OR_MISSING")
    events=sorted(valid[0],key=lambda x:(x["beijing_at"],x["title"]))
    if len(events)!=len({(x["title"],x["beijing_at"]) for x in events}):
        raise ValueError("NBS_DUPLICATE_EVENT")
    return {"year":year,"events":events,"count":len(events),"schedule_kind":"published_preliminary_plan",
            "adjustments_verified":False,"source_url":NBS,"temporal_eligibility":"UNVERIFIED"}

def nbs_annual():
    raw,kind=get(NBS)
    if kind!="text/html":
        raise ValueError("EXPECTED_HTML")
    return parse_nbs_calendar(raw,dt.datetime.now(ZoneInfo("Asia/Shanghai")).year)

def parse_rss_candidates(raw,url):
    import xml.etree.ElementTree as ET
    from email.utils import parsedate_to_datetime
    root=ET.fromstring(raw)
    channel=root.find("channel")
    if channel is None:
        raise ValueError("NOT_RSS_CHANNEL")
    items=[]
    for item in channel.findall("item"):
        title=(item.findtext("title") or "").strip()
        link=(item.findtext("link") or "").strip()
        u=urlsplit(link)
        if not title or u.scheme not in ("https","http") or not u.netloc:
            continue
        pub=item.findtext("pubDate")
        published=None
        if pub:
            parsed=parsedate_to_datetime(pub)
            if parsed.tzinfo:
                published=parsed.isoformat()
        items.append({"title":title[:400],"url":link,"published_at":published,
                      "provider_date_raw":pub,"discussion_url":item.findtext("comments")})
    if not items:
        raise ValueError("NO_RSS_ITEMS")
    return {"source_url":url,"count":len(items),"items":items[:100],
            "scope":"DISCOVERY_ONLY","temporal_eligibility":"UNVERIFIED"}

def rss_probe(url):
    raw,_=get(url)
    return parse_rss_candidates(raw,url)



CUSTOMS_2026="https://www.yntw.com/2026/03/37321.html"
FED_CAL="https://www.federalreserve.gov/monetarypolicy/fomccalendars.htm"

def customs_calendar():
    import pandas as pd
    from io import StringIO
    year=dt.datetime.now(ZoneInfo("Asia/Shanghai")).year
    if year!=2026:
        raise ValueError("CUSTOMS_CURRENT_YEAR_SOURCE_REQUIRED")
    raw,kind=get(CUSTOMS_2026)
    text=raw.decode("utf-8",errors="replace")
    if kind!="text/html" or f"{year}年中国海关统计数据公布时间表" not in text:
        raise ValueError("CUSTOMS_YEAR_IDENTITY")
    matching=[]
    expected=["时间","快讯","月刊","在线查询数据","年鉴"]
    def clean_cell(value): return "".join(str(value).split())
    for tab in pd.read_html(StringIO(text),header=None):
        # Some reposts use a regular first row, others use <th>.
        # pandas may treat them differently, so locate the exact table header.
        if len(tab.columns)!=5:
            continue
        if [clean_cell(c) for c in tab.columns]==expected:
            values=tab.to_numpy().tolist()
        else:
            values=tab.to_numpy().tolist()
            index=next((i for i,row in enumerate(values) if [clean_cell(x) for x in row]==expected),None)
            if index is None: continue
            values=values[index+1:]
        events=[]; months=set()
        for values_row in values:
            row=dict(zip(expected,values_row))
            m=re.fullmatch(r"(\d{1,2})月",str(row["时间"]).strip())
            if not m: continue
            month=int(m.group(1))
            if month in months: raise ValueError("CUSTOMS_DUPLICATE_MONTH")
            months.add(month)
            for title in ("快讯","月刊","在线查询数据","年鉴"):
                v=str(row[title]).strip()
                if v in ("nan","–","-","—",""): continue
                d=re.fullmatch(r"(\d{1,2})日\s*星期([一二三四五六日天])",v)
                if not d: raise ValueError("CUSTOMS_CELL_UNPARSED:"+v[:40])
                date=dt.date(year,month,int(d.group(1)))
                if "一二三四五六日"[date.weekday()]!=d.group(2).replace("天","日"):
                    raise ValueError("CUSTOMS_WEEKDAY_MISMATCH")
                events.append({"title":"中国海关统计"+title,"beijing_date":date.isoformat(),"time_precision":"date"})
        if months==set(range(1,13)): matching.append(events)
    if len(matching)!=1:
        raise ValueError("CUSTOMS_TABLE_MISSING_OR_AMBIGUOUS")
    return {"year":year,"events":matching[0],"count":len(matching[0]),"source_url":CUSTOMS_2026,
            "official_announcement_url":"https://www.mofcom.gov.cn/zcfb/zgdwjjmywg/art/2026/art_f1be0183462142a28dbd9fd727220e3e.html",
            "schedule_kind":"reprinted_annual_calendar","adjustments_verified":False,"temporal_eligibility":"UNVERIFIED"}

def fed_calendar():
    import html,calendar
    year=dt.datetime.now(ZoneInfo("America/New_York")).year
    raw,kind=get(FED_CAL)
    if kind!="text/html": raise ValueError("FED_EXPECTED_HTML")
    txt=" ".join(html.unescape(re.sub(r"<[^>]+>"," ",raw.decode("utf-8",errors="replace"))).split())
    section=re.search(rf"\b{year} FOMC Meetings\b(.*?)(?:\b\d{{4}} FOMC Meetings\b|$)",txt)
    if not section: raise ValueError("FED_YEAR_SECTION_MISSING")
    names="|".join(calendar.month_name[1:])
    pattern=rf"\b({names})(?:/({names}))?\s+(\d{{1,2}})-(\d{{1,2}})(\*)?(?=\s|$)"
    events=[]
    for m in re.finditer(pattern,section.group(1)):
        first,second,d1,d2,projection=m.groups()
        mm=list(calendar.month_name).index(first)
        mm2=list(calendar.month_name).index(second) if second else mm
        start=dt.date(year,mm,int(d1));end=dt.date(year,mm2,int(d2))
        if (end-start).days not in (0,1,2): raise ValueError("FED_RANGE_INVALID")
        events.append({"title":"FOMC meeting","local_start_date":start.isoformat(),"local_end_date":end.isoformat(),
                       "timezone":"America/New_York","projection":bool(projection),"time_precision":"local_date_range"})
    if len(events)!=8: raise ValueError("FED_REGULAR_MEETING_COUNT:"+str(len(events)))
    return {"year":year,"events":events,"count":len(events),"source_url":FED_CAL,"schedule_kind":"official_meeting_calendar","temporal_eligibility":"UNVERIFIED"}

def nbs_release_candidates():
    url="https://www.stats.gov.cn/sj/zxfb/"
    raw,kind=get(url)
    if kind!="text/html": raise ValueError("EXPECTED_HTML")
    parser=Links(); parser.feed(raw.decode("utf-8",errors="replace"))
    items=[]; seen=set()
    for href,title in parser.links:
        u=urlsplit(urljoin(url,href))
        if u.hostname!="www.stats.gov.cn" or not re.search(r"/t\d{8}_\d+\.html$",u.path) or len(title)<8 or u.geturl() in seen: continue
        seen.add(u.geturl());items.append({"title":title[:400],"url":u.geturl(),"published_at":None})
    if not items: raise ValueError("NO_RELEASE_LINKS")
    return {"source_url":url,"count":len(items),"items":items[:100],"scope":"DISCOVERY_ONLY","temporal_eligibility":"UNVERIFIED"}


WEIBO_HOT="https://s.weibo.com/top/summary"
BAIDU_HOT="https://top.baidu.com/board?tab=realtime"
def weibo_fallback():
    raw,kind=get(WEIBO_HOT)
    if kind!="text/html": raise ValueError("EXPECTED_HTML")
    data=parse_aggregate(raw,WEIBO_HOT)
    if not data["counts"]["weibo"]: raise ValueError("NO_WEIBO_TOPIC_LINKS")
    return data

def baidu_fallback():
    raw,kind=get(BAIDU_HOT)
    if kind!="text/html": raise ValueError("EXPECTED_HTML")
    parser=Links();parser.feed(raw.decode("utf-8",errors="replace"))
    items=[];seen=set()
    for href,title in parser.links:
        u=urlsplit(urljoin(BAIDU_HOT,href))
        if u.hostname!="www.baidu.com" or u.path!="/s" or not u.query or len(title)<5 or u.geturl() in seen:
            continue
        seen.add(u.geturl());items.append({"title_raw":title[:250],"url":u.geturl()})
    if not items: raise ValueError("NO_BAIDU_TOPIC_LINKS")
    return {"count":len(items),"items":items[:100],"scope":"DISCOVERY_ONLY","temporal_eligibility":"UNVERIFIED"}



HSI_OFFICIAL="https://www.hsi.com.hk/en-hk/indexes/all-indexes/index-details/?seriesCode=hstech"
STOCKQ_HSTECH="https://en.stockq.org/index/HSTECH.php"
def hstech_official_close():
    import html
    raw,kind=get(HSI_OFFICIAL)
    if kind!="text/html": raise ValueError("EXPECTED_HTML")
    text=" ".join(html.unescape(re.sub(r"<[^>]+>"," ",raw.decode("utf-8",errors="replace"))).split())
    matches=list(re.finditer(r"Hang Seng TECH Index\s+([\d,]+\.\d+)\s+([+\-−]?[\d,]+\.\d+)\s+([+\-−]?[\d.]+)%\s+([\d,]+\.\d+)\s+([\d,]+\.\d+)\s+([\d,]+\.\d+)\s+(\d{2}-\d{2}-\d{4})\s+(\d{2}:\d{2})",text,re.I))
    if len(matches)!=1: raise ValueError("OFFICIAL_HSTECH_ROW_MISSING_OR_AMBIGUOUS")
    price,diff,pct,high,low,prev,date,clock=matches[0].groups()
    price,prev=positive(float(price.replace(",",""))),positive(float(prev.replace(",","")))
    q=dt.datetime.strptime(date+" "+clock,"%d-%m-%Y %H:%M").replace(tzinfo=ZoneInfo("Asia/Hong_Kong"))
    return {"market_id":"hstech","provider_name":"Hang Seng TECH Index","price":price,"prev_close":prev,
            "change_pct":(price/prev-1)*100,"trade_date":q.date().isoformat(),"quote_at":q.isoformat(),
            "unit":"points","source_url":HSI_OFFICIAL,"quote_type":"official_index_published_value"}

def hstech_stockq_close():
    import html
    raw,kind=get(STOCKQ_HSTECH)
    if kind!="text/html": raise ValueError("EXPECTED_HTML")
    txt=" ".join(html.unescape(re.sub(r"<[^>]+>"," ",raw.decode("utf-8",errors="replace"))).split())
    if "Hang Seng TECH Index" not in txt and "Hangseng TECH" not in txt:
        raise ValueError("STOCKQ_INDEX_IDENTITY_MISSING")
    rows=[]
    for m in re.finditer(r"(20\d{2}/\d{2}/\d{2})\s+([\d,]+\.\d+)\s+([+\-−]?[\d.]+)%",txt):
        date,price,pct=m.groups()
        rows.append({"trade_date":dt.datetime.strptime(date,"%Y/%m/%d").date().isoformat(),
                     "price":positive(float(price.replace(",",""))),"change_pct":float(pct.replace("−","-"))})
    if not rows: raise ValueError("STOCKQ_HISTORY_ROWS_MISSING")
    latest=max(x["trade_date"] for x in rows)
    latest_rows=[x for x in rows if x["trade_date"]==latest]
    if len({(x["price"],x["change_pct"]) for x in latest_rows})!=1: raise ValueError("STOCKQ_ROW_CONFLICT")
    return {**latest_rows[0],"market_id":"hstech","provider_name":"Hang Seng TECH Index","unit":"points",
            "source_url":STOCKQ_HSTECH,"quote_type":"secondary_supplier_historical_close"}


# Exact commodity series only. Spot uses the provider's USD-denominated
# bid D1 candles; LME uses the named 3-month reference column.
DUKA_BASE="https://datafeed.dukascopy.com/datafeed/"
PUBLIC_COMMODITIES={
    "gold":("https://www.dukascopy-node.app/instrument/xauusd","XAU/USD"),
    "silver":("https://www.dukascopy-node.app/instrument/xagusd","XAG/USD"),
    "copper":("https://www.westmetall.com/en/markdaten.php?action=table&field=LME_Cu_cash","LME Copper 3-month")}
def parse_lme_copper(raw,observed):
    import pandas as pd
    from io import StringIO
    import html
    url,identity=PUBLIC_COMMODITIES["copper"]
    text=raw.decode("utf-8",errors="replace")
    plain=" ".join(html.unescape(re.sub(r"<[^>]+>"," ",text)).split())
    if identity.lower() not in plain.lower():
        raise ValueError("LME_3M_IDENTITY_MISSING")
    today=observed.astimezone(ZoneInfo("Europe/London")).date()
    found={}
    for tab in pd.read_html(StringIO(text),header=None):
        # Westmetall uses separate monthly tables and sometimes regular
        # cells for header rows. Locate exact labels, never a column index
        # guessed from numeric values.
        rows=tab.to_numpy().tolist()
        def norm(v): return " ".join(str(v).split()).lower()
        head=[norm(c) for c in tab.columns]
        if "date" not in head or identity.lower() not in head:
            idx=next((i for i,row in enumerate(rows) if "date" in [norm(x) for x in row] and identity.lower() in [norm(x) for x in row]),None)
            if idx is None: continue
            head=[norm(v) for v in rows[idx]]
            rows=rows[idx+1:]
        di=head.index("date"); pi=head.index(identity.lower())
        for row in rows:
            d=str(row[di]).strip()
            if norm(d)=="date" or norm(d)=="nan": continue
            date=dt.datetime.strptime(d,"%d. %B %Y").date()
            if date>today: raise ValueError("FUTURE_COMMODITY_DATE")
            price=positive(float(str(row[pi]).replace(",","")))
            if date in found and found[date]!=price: raise ValueError("COMMODITY_DATE_CONFLICT")
            found[date]=price
    if not found: raise ValueError("LME_3M_HISTORY_MISSING")
    return {"market_id":"copper","provider_symbol":"LME_CU_3M","provider_name":identity,
            "instrument_type":"LME_3M","provider_currency":"USD","expected_unit":"USD/metric tonne",
            "provider_timezone":"Europe/London","source_url":url,
            "quote_type":"westmetall_lme_three_month_daily_reference",
            "bars":[{"provider_local_date":d.isoformat(),"close":found[d]} for d in sorted(found)[-5:]],
            "time_precision":"date","session_validation":"MODEL_REVIEW_REQUIRED"}

def parse_duka_daily(raw,key,year,observed):
    import lzma, struct
    sym,kind,_,currency,unit=YAHOO[key]
    if key not in ("gold","silver") or kind!="SPOT": raise ValueError("SPOT_IDENTITY")
    d=lzma.LZMADecompressor()
    unpacked=d.decompress(raw,max_length=65536)
    if not d.eof or d.unused_data or not unpacked or len(unpacked)%24:
        raise ValueError("DUKA_CANDLE_LENGTH")
    rows=[]
    origin=dt.datetime(year,1,1,tzinfo=UTC)
    prev=None
    for sec,o,c,lo,hi,vol in struct.iter_unpack(">5If",unpacked):
        t=origin+dt.timedelta(seconds=sec)
        if t.year!=year or sec%86400 or (prev and t<=prev):
            raise ValueError("DUKA_DATE_SEQUENCE")
        prev=t
        if t>observed: raise ValueError("FUTURE_COMMODITY_DATE")
        if not (0<lo<=min(o,c)<=max(o,c)<=hi and math.isfinite(vol) and vol>=0):
            raise ValueError("DUKA_INVALID_OHLC")
        # XAUUSD and XAGUSD use 3 decimal places in this feed.
        # Fixed divisor; no heuristic scale guessing.
        price=c/1000
        if not (200<price<30000 if key=="gold" else 1<price<500):
            raise ValueError("DUKA_PRICE_SCALE_CHECK")
        # Do not use a still-forming UTC day or weekend fragments.
        if t.date()>=observed.date() or t.weekday()>=5: continue
        rows.append({"provider_local_date":t.date().isoformat(),"close":price})
    if not rows: raise ValueError("DUKA_COMPLETED_BARS_MISSING")
    return rows[-5:]

STATMUSE_SPOT={
    "gold":"https://www.statmuse.com/money/ask/tell-me-about-gold-this-year",
    "silver":"https://www.statmuse.com/money/ask/about-silver-this-year"}
def parse_statmuse_spot(raw,key,observed):
    import pandas as pd
    from io import StringIO
    import html
    text=raw.decode("utf-8",errors="replace")
    sym,kind,_,currency,unit=YAHOO[key]
    plain=" ".join(html.unescape(re.sub(r"<[^>]+>"," ",text)).split())
    if not re.search(r"(?<![A-Z0-9])"+re.escape(sym)+r"(?![A-Z0-9])",plain):
        raise ValueError("STATMUSE_SPOT_PAIR_MISSING")
    found={}
    for tab in pd.read_html(StringIO(text),header=None):
        rows=tab.to_numpy().tolist()
        def norm(v): return " ".join(str(v).split()).upper()
        required={"DATE","OPEN","HIGH","LOW","CLOSE"}
        head=[norm(v) for v in tab.columns]
        if not required.issubset(head):
            idx=next((i for i,row in enumerate(rows) if required.issubset([norm(x) for x in row])),None)
            if idx is None: continue
            head=[norm(x) for x in rows[idx]]; rows=rows[idx+1:]
        if any(head.count(x)!=1 for x in required): raise ValueError("STATMUSE_AMBIGUOUS_TABLE")
        def price(x):
            return positive(float(str(x).strip().replace("$","").replace(",","")))
        for row in rows:
            value=str(row[head.index("DATE")]).strip()
            if norm(value) in ("DATE","NAN"): continue
            date=dt.datetime.strptime(value.replace(",",""),"%B %d %Y").date()
            if date>observed.date(): raise ValueError("FUTURE_COMMODITY_DATE")
            if date==observed.date() or date.weekday()>=5: continue
            o,h,l,c=(price(row[head.index(k)]) for k in ("OPEN","HIGH","LOW","CLOSE"))
            if not l<=min(o,c)<=max(o,c)<=h: raise ValueError("STATMUSE_INVALID_OHLC")
            if date in found and found[date]!=c: raise ValueError("COMMODITY_DATE_CONFLICT")
            found[date]=c
    if len(found)<2: raise ValueError("STATMUSE_COMPLETED_BARS_MISSING")
    return {"market_id":key,"provider_symbol":sym,"provider_name":sym,"instrument_type":kind,
            "provider_currency":currency,"expected_unit":unit,"provider_timezone":"UTC",
            "source_url":STATMUSE_SPOT[key],"quote_type":"statmuse_spot_daily_close",
            "bars":[{"provider_local_date":d.isoformat(),"close":found[d]} for d in sorted(found)[-5:]],
            "time_precision":"date","session_validation":"MODEL_REVIEW_REQUIRED"}

def statmuse_spot(key):
    raw,kind=get(STATMUSE_SPOT[key])
    if kind!="text/html": raise ValueError("EXPECTED_HTML")
    return parse_statmuse_spot(raw,key,dt.datetime.now(UTC))

# Direct, fixed quote endpoint. Keep spot-linked CFD quotes distinct from
# completed daily bars until the supplier session/trading-date is checked.
SINA_SPOT_URL="https://hq.sinajs.cn/list=hf_XAU,hf_XAG"
def parse_sina_spot_quotes(text,observed):
    result={}; errors={}
    for key,code,expected in (("gold","XAU","伦敦金"),("silver","XAG","伦敦银")):
        try:
            matches=re.findall(r'var\s+hq_str_hf_'+code+r'\s*=\s*"([^"]*)"\s*;',text)
            if len(matches)!=1: raise ValueError("SINA_SPOT_SYMBOL_MISSING_OR_AMBIGUOUS")
            f=matches[0].split(",")
            if len(f) not in (14,15) or expected not in f[13]:
                raise ValueError("SINA_SPOT_IDENTITY_OR_SCHEMA")
            price=positive(float(f[0])); prior=positive(float(f[7]))
            quote_date=dt.date.fromisoformat(f[12])
            quote_time=dt.time.fromisoformat(f[6])
            if quote_date>observed.astimezone(ZoneInfo("Asia/Shanghai")).date():
                raise ValueError("FUTURE_QUOTE_DATE")
            if not ((200<price<30000 and 200<prior<30000) if key=="gold" else (1<price<500 and 1<prior<500)):
                raise ValueError("SINA_SPOT_SCALE")
            result[key]={"provider_symbol":"hf_"+code,"provider_name":f[13],"price":price,
                         "prior_reference":prior,"change_pct":(price/prior-1)*100,
                         "provider_date_raw":quote_date.isoformat(),"provider_time_raw":quote_time.isoformat(),
                         "unit":"USD/troy oz","source_url":SINA_SPOT_URL,
                         "quote_type":"sina_london_spot_cfd_latest_quote",
                         "session_validation":"MODEL_REVIEW_REQUIRED"}
        except (ValueError,TypeError,IndexError) as exc:
            errors[key]=str(exc)[:180]
    if not result: raise ValueError("SINA_SPOT_NO_VALID_QUOTE:"+json.dumps(errors,ensure_ascii=False))
    return {"candidates":result,"missing":errors}
def sina_spot_quotes():
    raw,_=get(SINA_SPOT_URL,"https://finance.sina.com.cn/")
    return parse_sina_spot_quotes(raw.decode("gb18030"),dt.datetime.now(UTC))

def public_commodity(key):
    if key=="copper":
        raw,kind=get(PUBLIC_COMMODITIES[key][0])
        if kind!="text/html": raise ValueError("EXPECTED_HTML")
        return parse_lme_copper(raw,dt.datetime.now(UTC))
    try:
        return statmuse_spot(key)
    except Exception as exc:
        primary_error=error_label(exc)
    observed=dt.datetime.now(UTC)
    sym,kind,_,currency,unit=YAHOO[key]
    instrument=sym.replace("/","")
    year=observed.year
    url=f"{DUKA_BASE}{instrument}/{year}/BID_candles_day_1.bi5"
    try:
        raw,_=get(url)
        bars=parse_duka_daily(raw,key,year,observed)
    except Exception as exc:
        raise ValueError("STATMUSE:"+primary_error+";DUKASCOPY:"+error_label(exc)) from exc
    return {"market_id":key,"provider_symbol":sym,"provider_name":PUBLIC_COMMODITIES[key][1],
            "instrument_type":kind,"provider_currency":currency,"expected_unit":unit,
            "provider_timezone":"UTC","source_url":url,
            "quote_type":"dukascopy_spot_bid_daily_close","primary_error":primary_error,
            "bars":bars,"time_precision":"date","session_validation":"MODEL_REVIEW_REQUIRED"}

def extra_test():
    fixture={"chart":{"error":None,"result":[{"meta":{"symbol":"^IXIC","instrumentType":"INDEX","currency":"USD","exchangeTimezoneName":"America/New_York"},"timestamp":[1796394600,1796481000],"indicators":{"quote":[{"close":[100,102]}]}}]}}
    obs=dt.datetime.fromtimestamp(1796482000,UTC)
    assert parse_yahoo(json.dumps(fixture).encode(),"nasdaq_composite",obs)["bars"][-1]["close"]==102
    for key,at in [("sp500",obs),("nasdaq_composite",dt.datetime.fromtimestamp(1796394600,UTC))]:
        try: parse_yahoo(json.dumps(fixture).encode(),key,at)
        except ValueError: pass
        else: raise AssertionError("must reject wrong symbol or future bar")
    # Explicit reject ETF returned in place of the index.
    fixture["chart"]["result"][0]["meta"]["instrumentType"]="ETF"
    try: parse_yahoo(json.dumps(fixture).encode(),"nasdaq_composite",obs)
    except ValueError: pass
    else: raise AssertionError("ETF substitution")
    assert parse_aggregate(b'<a href="https://s.weibo.com/weibo?q=test">test topic</a>')["counts"]["weibo"]==1
    assert error_label(HTTPError("https://example.org",403,"Forbidden",{},None))=="HTTP_403"
    print("6 additional offline checks passed; no live-source claim")
    h={"chart":{"error":None,"result":[{"meta":{"symbol":"HSTECH.HK","instrumentType":"INDEX","currency":None,"exchangeTimezoneName":"Asia/Hong_Kong","exchangeName":"HKG","longName":"Hang Seng TECH Index"},"timestamp":[1796371714],"indicators":{"quote":[{"close":[3469.14]}]}}]}}
    hobs=dt.datetime.fromtimestamp(1796482000,UTC)
    assert parse_yahoo(json.dumps(h).encode(),"hstech",hobs)["provider_currency"] is None
    for field,wrong in (("currency","USD"),("longName","Hang Seng TECH ETF"),("exchangeName","NMS"),("instrumentType","ETF")):
        import copy
        bad=copy.deepcopy(h);bad["chart"]["result"][0]["meta"][field]=wrong
        try: parse_yahoo(json.dumps(bad).encode(),"hstech",hobs)
        except ValueError: pass
        else: raise AssertionError("must reject wrong HSTECH metadata")
    print("5 HSTECH identity checks passed")
    fixture_rss=b'<rss><channel><item><title>Example</title><link>https://example.org/a</link><pubDate>Fri, 04 Dec 2026 08:30:00 GMT</pubDate></item></channel></rss>'
    assert parse_rss_candidates(fixture_rss,"https://example.org/feed")["items"][0]["published_at"]=="2026-12-04T08:30:00+00:00"
    try: parse_rss_candidates(b"<html/>","https://example.org/feed")
    except ValueError: pass
    else: raise AssertionError("HTML is not RSS")
    print("2 RSS checks passed")
    for key,name,symbol in (("wti","Crude Oil Jan 27","CLF27.NYM"),):
        assert contract_identity(key,name,dt.datetime(2026,12,6,tzinfo=UTC))[0]==symbol
    try: contract_identity("wti","Gold Feb 27",dt.datetime(2026,12,6,tzinfo=UTC))
    except ValueError: pass
    else: raise AssertionError("wrong commodity contract")
    print("2 named oil contract mapping checks passed")
    assert YAHOO["gold"][:2]==("XAU/USD","SPOT") and YAHOO["silver"][:2]==("XAG/USD","SPOT")
    assert YAHOO["copper"][0]=="LME_CU_3M" and YAHOO["copper"][4]=="USD/metric tonne"
    assert set(FUTURE_PRODUCTS)=={"wti"}
    print("3 commodity universe checks passed")
    fixture='var hq_str_hf_XAU="3700,0,3699,3701,3710,3680,05:55:00,3650,3660,0,0,0,2026-12-05,伦敦金";var hq_str_hf_XAG="46,0,45.9,46.1,47,45,05:55:00,45,45.5,0,0,0,2026-12-05,伦敦银";'
    q=parse_sina_spot_quotes(fixture,dt.datetime(2026,12,6,3,tzinfo=UTC))
    assert len(q["candidates"])==2 and abs(q["candidates"]["silver"]["change_pct"]-100/45)<1e-8
    assert "gold" in parse_sina_spot_quotes(fixture.replace("伦敦金","COMEX黄金"),dt.datetime(2026,12,6,3,tzinfo=UTC))["missing"]
    print("Sina spot quote identity and previous-reference checks passed")
    import lzma, struct
    observed=dt.datetime(2026,12,6,3,tzinfo=UTC)
    sec=(dt.date(2026,12,4)-dt.date(2026,1,1)).days*86400
    fixture=lzma.compress(struct.pack(">5If",sec,3700000,3710000,3690000,3720000,1.0))
    assert parse_duka_daily(fixture,"gold",2026,observed)==[{"provider_local_date":"2026-12-04","close":3710.0}]
    print("Dukascopy fixed-scale completed-day parser check passed")




def main():
    p = argparse.ArgumentParser()
    p.add_argument("--self-test", action="store_true")
    p.add_argument("--ak-worker")
    p.add_argument("--output", type=Path, default=Path("global_digest_probe.json"))
    a = p.parse_args()
    if a.self_test:
        self_test()
        extra_test()
        return
    if a.ak_worker:
        ak_worker(a.ak_worker)
        return
    started = now()
    # Round 3: retire consistently failed/undated discovery routes from the
    # default probe; preserve original CI artifacts for comparison.
    jobs = [("nbs_calendar_page", nbs, NBS),
            ("nbs_annual_schedule",nbs_annual,NBS),
            ("customs_annual_schedule",customs_calendar,CUSTOMS_2026),
            ("fed_meeting_calendar",fed_calendar,FED_CAL),
            ("nbs_release_candidates",nbs_release_candidates,"https://www.stats.gov.cn/sj/zxfb/"),
            ("fed_press_rss",lambda:rss_probe("https://www.federalreserve.gov/feeds/press_all.xml"),"https://www.federalreserve.gov/feeds/press_all.xml"),
            ("google_trends_us_rss",lambda:rss_probe("https://trends.google.com/trending/rss?geo=US"),"https://trends.google.com/trending/rss?geo=US"),
            ("ithome_rss",lambda:rss_probe("https://www.ithome.com/rss/"),"https://www.ithome.com/rss/"),
            ("techmeme_rss",lambda:rss_probe("https://www.techmeme.com/feed.xml"),"https://www.techmeme.com/feed.xml"),
            ("hacker_news_rss",lambda:rss_probe("https://news.ycombinator.com/rss"),"https://news.ycombinator.com/rss"),
            ("hstech_official_close",hstech_official_close,HSI_OFFICIAL)]
    jobs += [("cn_tencent_batch",lambda:cn_batch("tencent"),"Tencent / independent quote source"),
             ("cn_sina_batch",lambda:cn_batch("sina"),"Sina / independent quote source"),
             ("hot_aggregate",hot_aggregate,HOT_AGG)]
    day=dt.datetime.now(ZoneInfo("America/New_York")).date()
    months={(day.year,day.month),((day+dt.timedelta(days=7)).year,(day+dt.timedelta(days=7)).month)}
    for yr,mo in sorted(months):
        for label,base in (("official_mirror",BLS_MIRROR),):
            jobs.append((f"bls_{label}_{yr}_{mo:02d}",lambda base=base,yr=yr,mo=mo:bls_month(base,yr,mo),base))
    jobs += [("yahoo_"+key,lambda key=key:yahoo(key),YBASE+quote(value[0],safe=""))
             for key,value in YAHOO.items() if key not in CN and key not in PUBLIC_COMMODITIES]
    jobs += [("public_"+key,lambda key=key:public_commodity(key),value[0]) for key,value in PUBLIC_COMMODITIES.items()]
    jobs.append(("sina_spot_quote_batch",sina_spot_quotes,SINA_SPOT_URL))
    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
        futures = [pool.submit(run_one, *job) for job in jobs]
        results = [f.result() for f in futures]
    # Only investigate fallback paths for the affected module. A partially
    # readable aggregator is not evidence of both platforms being scanned.
    if not any(r["name"]=="hstech_official_close" and r["status"]=="PROBE_OK" for r in results):
        results.append(run_one("hstech_stockq_close",hstech_stockq_close,STOCKQ_HSTECH))
    agg=next((r for r in results if r["name"]=="hot_aggregate"),{})
    counts=agg.get("data",{}).get("counts",{})
    if not counts.get("weibo"):
        backup=run_one("weibo_direct",weibo_fallback,WEIBO_HOT)
        results.append(backup)
        if backup.get("status")=="PROBE_OK":
            counts={**counts,"weibo":backup["data"]["counts"]["weibo"]}
    if not counts.get("weibo") or not counts.get("zhihu"):
        results.append(run_one("baidu_hot_fallback",baidu_fallback,BAIDU_HOT))
    report = {"schema_version": 3, "mode": "RESEARCH_ONLY",
              "production_ready": False, "started_at": started, "finished_at": now(),
              "results": results, "probe_ok": sum(r["status"]=="PROBE_OK" for r in results),
              "probe_total": len(results)}
    a.output.write_text(json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False), encoding="utf-8")
    print(json.dumps({k:v for k,v in report.items() if k != "results"}))

if __name__ == "__main__":
    main()
