"""Collect the current global digest data from configured sources."""
from __future__ import annotations
import argparse
import calendar
import concurrent.futures
import datetime as dt
import hashlib
import json
import math
import re
from functools import partial
from html.parser import HTMLParser
from itertools import combinations, count
from threading import Lock
import global_digest_news as news
import global_digest_calendar_backups as backups
from global_digest_calendars import (BJ, NY, BLS_CORE, BLS_MIRROR, NBS_CORE, CALENDAR_PREFIXES,
                                     calendar_error, flat, ical_events, jobs as calendar_jobs, local_dates, table)
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urljoin
from zoneinfo import ZoneInfo
import time
from pathlib import Path
from urllib.parse import urlsplit
from urllib.request import Request, urlopen

NBS = "https://www.stats.gov.cn/sj/fbrc/bnxxfb/"
NBS_INDEX = "https://www.stats.gov.cn/xxgk/sjfb/fbrcb/"
HN_RSS = "https://news.ycombinator.com/rss"
LIMIT = 4 * 1024 * 1024
UTC = dt.timezone.utc

def now():
    return dt.datetime.now(UTC).isoformat()

def get(url, referer=None):
    headers = {"User-Agent": "global-digest-collector", "Accept": "*/*"}
    host = urlsplit(url).hostname
    if host == "www.ismworld.org":
        headers.update({"Accept": "text/html,application/xhtml+xml", "Accept-Language": "en-US,en;q=0.9"})
    if referer:
        headers["Referer"] = referer
    request = Request(url, headers=headers)
    with urlopen(request, timeout=10) as response:
        if host in backups.HOSTS and response.geturl() != url:
            raise URLError("Unexpected calendar redirect")
        if host == "api.stock.naver.com" and response.geturl() != url:
            raise ValueError("NAVER_INDEX_REDIRECT")
        if host == "www.bea.gov" and not response.geturl().startswith(("https://www.bea.gov/", "https://bea.gov/")):
            raise URLError("BEA cross-site redirect")
        if host in {"www.ismworld.org", "www.prnewswire.com"} and not response.geturl().startswith(f"https://{host}/"):
            raise URLError("ISM cross-site redirect")
        raw = response.read(LIMIT + 1)
        if len(raw) > LIMIT:
            raise ValueError("RESPONSE_TOO_LARGE")
        return raw, response.headers.get_content_type()

def run_one(name, fn, source):
    started = now()
    t = time.monotonic()
    errors = []
    calendar_job = name.startswith(CALENDAR_PREFIXES)
    for attempt in range(1, 3):
        if attempt > 1:
            time.sleep(1)
        try:
            data = fn()
        except Exception as exc:
            if name in news.PAGES or source == news.WALLSTREET:
                code = news.failure_code(exc)
                if code in {"HTTP_401", "HTTP_403", "HTTP_429"}:
                    errors.append(code)
                    parse_failed = False
                    break
            else:
                code = calendar_error(exc) if calendar_job else error_label(exc)
            errors.append(code)
            parse_failed = calendar_job and isinstance(exc, (ValueError, KeyError, OverflowError))
        else:
            if calendar_job and data.get("probe_errors"):
                errors.extend(data["probe_errors"])
                parse_failed = False
            elif calendar_job and data.get("parse_error"):
                errors.append(data["parse_error"])
                parse_failed = True
            else:
                status = "PROBE_OK"
                if name in news.PAGES or source == news.WALLSTREET:
                    if not data["items"]:
                        status = "PROBE_FAILED"
                    elif data["coverage"]["limited"]:
                        status = "PARTIAL"
                return {"name": name, "source": source, "status": status,
                        "attempts": attempt, "prior_errors": errors, "started_at": started,
                        "finished_at": now(), "elapsed_s": round(time.monotonic()-t, 3), "data": data}
    if parse_failed:
        errors = list(dict.fromkeys(errors))
    return {"name": name, "source": source, "status": "PARSE_FAILED" if parse_failed else "PROBE_FAILED",
            "attempts": attempt, "errors": errors, "started_at": started, "finished_at": now(),
            "elapsed_s": round(time.monotonic()-t, 3)}

# Configured market instruments.
CN = {"sse":"sh000001", "szse":"sz399001", "chinext":"sz399006", "star50":"sh000688"}
YAHOO = {
    "sse": ("000001.SS","INDEX","Asia/Shanghai","CNY","points"),
    "szse": ("399001.SZ","INDEX","Asia/Shanghai","CNY","points"),
    "chinext": ("399006.SZ","INDEX","Asia/Shanghai","CNY","points"),
    "star50": ("000688.SS","INDEX","Asia/Shanghai","CNY","points"),
    "hsi": ("^HSI","INDEX","Asia/Hong_Kong","HKD","points"),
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
# Failed sources remain missing; respect provider access restrictions.
YBASE = "https://query1.finance.yahoo.com/v8/finance/chart/"
ASIA_INDEX = {"hsi": ("HSI", ("恒生指数",)),
              "nikkei": ("N225", ("日经225", "日经225指数")),
              "kospi": ("KS11", ("韩国KOSPI", "韩国综合指数", "韩国KOSPI指数", "韩国综合"))}
EASTMONEY_KLINE = "https://push2his.eastmoney.com/api/qt/stock/kline/get"
BLS_PRIMARY = "https://www.bls.gov"
BLS_ICAL = BLS_PRIMARY + "/schedule/news_release/bls.ics"

def error_label(exc):
    if isinstance(exc, HTTPError):
        return "HTTP_" + str(exc.code)
    if isinstance(exc, URLError):
        return "URL_ERROR:" + type(exc.reason).__name__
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
    if raw_currency != currency:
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
    if not valid or (bars[-1] is None and key not in ASIA_INDEX):
        raise ValueError("LATEST_BAR_MISSING")
    name = meta.get("longName") or meta.get("shortName")
    if expected_name is not None and name!=expected_name:
        raise ValueError("NAMED_CONTRACT_NAME_MISMATCH")
    return {"market_id":key,"provider_symbol":sym,"provider_name":name,
            "provider_exchange":meta.get("exchangeName"),
            "provider_currency":raw_currency,"reference_currency":currency,"provider_timezone":actual_tz,
            "expected_unit":unit,"instrument_type":kind,"bars":valid[-3:],
            "quote_type":"supplier_daily_bar_close_candidate"}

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
            "contract_roll":"NAMED_CONTRACT_SERIES"}


def eastmoney_url(key):
    code, _ = ASIA_INDEX[key]
    return (EASTMONEY_KLINE + "?secid=100." + code +
            "&klt=101&fqt=0&lmt=10&end=20500101&fields1=f1,f2,f3,f4,f5,f6&fields2=f51,f52,f53")

def parse_eastmoney_index(raw, key, observed):
    code, names = ASIA_INDEX[key]
    _, kind, zone, currency, unit = YAHOO[key]
    data = json.loads(raw).get("data")
    if not isinstance(data, dict) or data.get("code") != code or data.get("market") != 100 or data.get("name") not in names:
        raise ValueError("EASTMONEY_INDEX_IDENTITY")
    bars = []
    for line in data.get("klines") or []:
        day, _, close = line.split(",")
        date = dt.date.fromisoformat(day)
        start = dt.datetime.combine(date, dt.time.min, ZoneInfo(zone))
        if start > observed or (bars and day <= bars[-1]["provider_local_date"]):
            raise ValueError("EASTMONEY_BAR_DATE")
        bars.append({"provider_local_date": day, "bar_start_at": start.isoformat(), "close": positive(float(close))})
    if not bars:
        raise ValueError("EASTMONEY_NO_BARS")
    return {"market_id":key, "provider_symbol":code, "provider_name":data["name"],
            "provider_currency":currency, "provider_timezone":zone, "instrument_type":kind,
            "expected_unit":unit, "bars":bars[-5:], "source_url":eastmoney_url(key),
            "quote_type":"supplier_daily_bar_close_candidate"}

def eastmoney_index(key):
    raw, _ = get(eastmoney_url(key))
    return parse_eastmoney_index(raw, key, dt.datetime.now(UTC))

NAVER_INDEX = {"hsi": ".HSI", "nikkei": ".N225", "kospi": "KOSPI"}
ASIA_PROVIDERS = ("yahoo", "eastmoney", "naver")


def naver_url(key):
    market = "domestic" if key == "kospi" else "foreign"
    return f"https://api.stock.naver.com/chart/{market}/index/{NAVER_INDEX[key]}?periodType=dayCandle"


def parse_naver_index(raw, key, observed):
    data = json.loads(raw)
    code = NAVER_INDEX[key]
    _, kind, zone, currency, unit = YAHOO[key]
    # Some charts identify the series only via the fixed, non-redirected URL.
    if not isinstance(data, dict) or data.get("reutersCode", data.get("symbolCode")) not in (None, code):
        raise ValueError("NAVER_INDEX_IDENTITY")
    prices = data.get("priceInfos")
    if not isinstance(prices, list) or not prices:
        raise ValueError("NAVER_NO_BARS")
    bars = []
    for row in prices[-10:]:
        if row.get("closePrice") is None:
            continue
        day = dt.date.fromisoformat(str(row["localDate"]))
        start = dt.datetime.combine(day, dt.time.min, ZoneInfo(zone))
        if start > observed or (bars and day.isoformat() <= bars[-1]["provider_local_date"]):
            raise ValueError("NAVER_BAR_DATE")
        bars.append({"provider_local_date": day.isoformat(), "bar_start_at": start.isoformat(),
                     "close": positive(row["closePrice"])})
    if not bars:
        raise ValueError("NAVER_NO_BARS")
    return {"market_id":key, "provider_symbol":code, "provider_name":ASIA_INDEX[key][1][0],
            "provider_currency":currency, "provider_timezone":zone, "instrument_type":kind,
            "expected_unit":unit, "bars":bars[-5:], "source_url":naver_url(key),
            "quote_type":"supplier_daily_bar_close_candidate"}


def naver_index(key):
    raw, _ = get(naver_url(key))
    return parse_naver_index(raw, key, dt.datetime.now(UTC))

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
            "unit":"points","quote_type":"supplier_latest_quote_candidate"}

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
    return {"candidates":valid,"missing":errors,"valid_items":len(valid)}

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

def period_jobs(periods, collect):
    """Share the same page (including failures) across periods, once per retry round."""
    pages = {}
    lock = Lock()

    def fetch(attempt, url):
        request = concurrent.futures.Future()
        with lock:
            shared = pages.setdefault((attempt, url), request)
        if shared is request:
            try:
                request.set_result(get(url))
            except Exception as exc:
                request.set_exception(exc)
        return shared.result()

    for period in periods:
        def run(period=period, attempts=count()):
            return collect(period, partial(fetch, next(attempts)))
        yield period, run


def bls_url(year, month, base=BLS_PRIMARY):
    return f"{base}/schedule/{year}/{month:02d}_sched_list.htm"


def bls_event(when, title, url):
    return {"title": title, "beijing_at": when.astimezone(BJ).isoformat(), "region": "US",
            "source_url": url, "schedule_kind": "published_release_calendar"}


def bls_month(base, year, month, today):
    url = bls_url(year, month, base)
    raw, kind = get(url)
    if kind != "text/html":
        raise ValueError("EXPECTED_HTML")
    html = raw.decode("utf-8", errors="replace")
    text = flat(html)
    label = f"{calendar.month_name[month]} {year}"
    if not re.search(r"Schedule of Selected Releases", text, re.I) or label not in text:
        raise ValueError("BLS_MONTH_IDENTITY")
    modified = re.search(r"Last Modified Date:\s*([A-Za-z]+ \d{1,2}, 20\d\d)", text, re.I)
    updated = dt.datetime.strptime(modified[1], "%B %d, %Y").date() if modified else None
    # A mirror can still serve last year's preliminary schedule with a valid heading.
    if base == BLS_MIRROR and not updated:
        raise ValueError("BLS_MIRROR_UNDATED")
    if updated and (updated > today or (base == BLS_MIRROR and (today - updated).days > 90)):
        raise ValueError("BLS_STALE_SCHEDULE")
    rows = []
    result = {"source_url": url, "events": rows, "last_modified": updated.isoformat() if updated else None}
    recognized = False
    # The row parser alone cannot see a truncated final row or a missing table end.
    markup = html.lower()
    if (markup.rfind("</table") < markup.rfind("<tr") or
            len(re.findall(r"<tr\b", html, re.I)) != len(re.findall(r"</tr\s*>", html, re.I))):
        result["coverage_error"] = "BLS_TABLE_INCOMPLETE"
    for cells in table(html):
        series = BLS_CORE.match(cells[-1])
        if series:
            recognized = True
        if not re.match(r"^\w+day,?\s", cells[0], re.I):
            if series:
                result["coverage_error"] = "BLS_ROW_UNPARSED"
            continue
        if len(cells) != 3 or not cells[2]:
            result["coverage_error"] = "BLS_ROW_UNPARSED"
            continue
        day, clock, title = cells
        if not clock and not series:  # Federal holiday.
            continue
        try:
            when = dt.datetime.strptime(day.replace(",", "") + " " + clock, "%A %B %d %Y %I:%M %p")
        except ValueError:
            result["coverage_error"] = "BLS_ROW_UNPARSED"
            continue
        if (when.year, when.month) != (year, month):
            raise ValueError("BLS_MONTH_IDENTITY")
        recognized = True
        if not series:
            continue
        if not day.lower().startswith(when.strftime("%A").lower()):
            result["coverage_error"] = "BLS_WEEKDAY_MISMATCH"
            continue
        rows.append(bls_event(when.replace(tzinfo=ZoneInfo(NY)), title, url))
    if not recognized:
        raise ValueError(result.get("coverage_error", "BLS_NO_DATED_RELEASE_ROWS"))
    return result


def bls_start(fields):
    head, start = fields["DTSTART"]
    tzid = re.search(r'TZID="?([^";]+)', head)
    if start.endswith("Z"):
        zone = UTC
    elif not tzid or tzid[1] in (NY, "Eastern Standard Time", "US/Eastern"):
        zone = ZoneInfo(NY)
    else:
        raise ValueError("BLS_UNKNOWN_TIMEZONE")
    instant = dt.datetime.strptime(start.rstrip("Z"), "%Y%m%dT%H%M%S").replace(tzinfo=zone)
    return instant.astimezone(ZoneInfo(NY))


def bls_ical(year, month, through, fetch):
    raw, _ = fetch(BLS_ICAL)
    rows = []
    result = {"source_url": BLS_ICAL, "events": rows}
    latest = dt.date.min
    recognized = False
    try:
        for fields in ical_events(raw.decode("utf-8-sig", errors="replace"), include_cancelled=True):
            title = fields.get("SUMMARY", ("", ""))[1].replace(r"\,", ",").strip()
            start = fields.get("DTSTART", ("", ""))[1]
            cancelled = fields.get("STATUS", ("", ""))[1].strip().upper() == "CANCELLED"
            if re.fullmatch(r"\d{8}", start):
                series = BLS_CORE.match(title)
                if series and start.startswith(f"{year}{month:02d}"):
                    recognized = True
                    if cancelled:
                        result.setdefault("cancelled", []).append((series.lastgroup, start))
                    else:
                        result["coverage_error"] = "BLS_TIME_MISSING"
                continue
            try:
                local = bls_start(fields)
            except (KeyError, ValueError, OverflowError) as exc:
                result["coverage_error"] = calendar_error(exc)
                continue
            if not cancelled:
                latest = max(latest, local.date())
            if (local.year, local.month) != (year, month):
                continue
            if not title:
                result["coverage_error"] = "BLS_TITLE_EMPTY"
                continue
            recognized = True
            series = BLS_CORE.match(title)
            if series and cancelled:
                result.setdefault("cancelled", []).append((series.lastgroup, local.astimezone(BJ).isoformat()))
            elif series:
                rows.append(bls_event(local, title, BLS_ICAL))
    except ValueError as exc:
        result["coverage_error"] = calendar_error(exc)
    if not recognized:
        raise ValueError(result.get("coverage_error", "BLS_ICAL_MONTH_NOT_LISTED"))
    # Unlike the official month table, a rolling feed can end mid-window.
    if latest < through or not rows:
        result.setdefault("coverage_error", "BLS_ICAL_INCOMPLETE")
    return result


def bls_conflicts(events):
    # A delayed release and the next issue can share a publication month.
    # Only explicit, different reference months disambiguate their times.
    issues = {}
    for key, row in events.items():
        month = re.search(r"\b([A-Za-z]+) (20\d{2})\b", row["title"])
        issues[key] = (month[1][:3].lower(), month[2]) if month else None
    conflicts = set()
    for a, b in combinations(issues, 2):
        if a[0] == b[0] and (not issues[a] or not issues[b] or issues[a] == issues[b]):
            conflicts.update((a, b))
    return conflicts


def bls_calendar(period, first, last, fetch):
    year, month = period
    through = min(last, dt.date(year, month, calendar.monthrange(year, month)[1]))
    errors = []
    incomplete = None
    known = {}
    cancelled = set()
    for label, load in (("primary", lambda: bls_month(BLS_PRIMARY, year, month, first)),
                        ("ical", lambda: bls_ical(year, month, through, fetch)),
                        ("mirror", lambda: bls_month(BLS_MIRROR, year, month, first))):
        try:
            data = load()
        except Exception as exc:
            errors.append(f"{label}:{calendar_error(exc)}")
            continue
        # Check the four series on the month before filtering to seven days.
        # Absence is a reason to recheck, never evidence of a release date.
        listed = {(BLS_CORE.match(r["title"]).lastgroup, r["beijing_at"]): r for r in data["events"]}
        cancelled.update(data.pop("cancelled", ()))
        # A stale schedule or mirror must not reinstate an explicitly cancelled time.
        # A different, officially rescheduled time can still be used.
        if cancelled:
            for entries in (known, listed):
                for code, when in list(entries):
                    day = dt.datetime.fromisoformat(when).astimezone(ZoneInfo(NY)).strftime("%Y%m%d")
                    if (code, when) in cancelled or (code, day) in cancelled:
                        del entries[code, when]
        if {series for series, _ in listed} != BLS_CORE.groupindex.keys():
            data.setdefault("coverage_error", "BLS_SERIES_INCOMPLETE")
        if not data.get("coverage_error") and known.keys() <= listed.keys() and not bls_conflicts(listed):
            return {**data, "events": list(listed.values())}
        if incomplete is None:
            incomplete = data
        for key, row in listed.items():
            known.setdefault(key, row)
    if incomplete is None:
        return {"probe_errors": errors}
    conflicts = bls_conflicts(known)
    unresolved = {code for code, _ in cancelled} - {code for code, _ in known}
    if conflicts:
        incomplete["coverage_error"] = "BLS_TIME_CONFLICT"
    elif unresolved:
        incomplete["coverage_error"] = "BLS_RELEASE_CANCELLED"
    blocked = unresolved | {code for code, _ in conflicts}
    if blocked:
        incomplete["blocked_slots"] = sorted(f"{year}-{month:02d}/{code}" for code in blocked)
    return {**incomplete, "events": [row for key, row in known.items() if key not in conflicts]}


def bls_jobs(as_of):
    first, last = local_dates(as_of, NY)
    periods = sorted({(d.year, d.month) for d in (first, last)})
    for (year, month), job in period_jobs(periods, lambda p, fetch: bls_calendar(p, first, last, fetch)):
        yield f"bls_{year}_{month:02d}", job, bls_url(year, month)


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
            if not title.startswith(NBS_CORE):
                continue
            for m in range(1,13):
                cell=" ".join(dict.fromkeys(row[m-1] for row in rr))
                days=re.findall(r"(\d{1,2})/([一二三四五六日天])",cell)
                times=re.findall(r"(?<!\d)(\d{1,2}):(\d{2})(?!\d)",cell)
                days=list(dict.fromkeys(days)); times=list(dict.fromkeys(times))
                if not days and not times:
                    if not re.search(r"[0-9]",cell):
                        continue
                    raise ValueError("NBS_CELL_UNPARSED")
                if m == 3 and title == "采购经理指数月度报告" and len(days) == 2 and len(times) == 1:
                    # The cited note must confirm the delayed February PMI before sharing March's clock.
                    (day, weekday), (_, last_weekday) = days
                    clock = ":".join(times[0])
                    ref = re.fullmatch(rf"{day}/{weekday}注(\d+)31/{last_weekday} {clock}", cell)
                    if ref:
                        note = re.search(rf"(?<!\d){ref[1]}\.[^。]*2月份{title}[^。]*。", compact(flat(text)))
                        if note and f"3月{int(day)}日" in note[0]:
                            times *= 2
                if len(days)!=len(times):
                    raise ValueError("NBS_DAY_TIME_PAIR_MISMATCH")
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
            "adjustments_verified":False,"source_url":NBS}

def nbs_annual(year, fetch):
    # The current page may already have moved forward, or not yet switched.
    try:
        raw, kind = fetch(NBS)
        if kind != "text/html":
            raise ValueError("EXPECTED_HTML")
        return parse_nbs_calendar(raw, year)
    except Exception as exc:
        primary = calendar_error(exc)
    try:
        index, _ = fetch(NBS_INDEX)
    except Exception as exc:
        return {"probe_errors": ["current:" + primary, "index:" + calendar_error(exc)]}
    links = re.findall(r"""<a\b[^>]*?\shref\s*=\s*["']([^"']+)["'][^>]*>(.*?)</a>""",
                       index.decode("utf-8", errors="replace"), re.I | re.S)
    years = {}
    for href, title in links:
        match = re.fullmatch(r"(20\d\d)年国家统计局主要统计信息发布日程表", "".join(flat(title).split()))
        url = urljoin(NBS_INDEX, href)
        if match and urlsplit(url).hostname == "www.stats.gov.cn" and urlsplit(url).scheme == "https":
            years[int(match[1])] = url
    if year not in years:
        if years and primary == "NBS_YEAR_IDENTITY":
            return {"events": [], "coverage_error": "NBS_YEAR_NOT_LISTED"}
        if not years:
            raise ValueError("NBS_INDEX_UNRECOGNIZED")
        return {"probe_errors": [primary, "NBS_YEAR_NOT_LISTED"]}
    url = years[year]
    try:
        raw, _ = fetch(url)
        return {**parse_nbs_calendar(raw, year), "source_url": url}
    except Exception as exc:
        return {"probe_errors": ["current:" + primary, "archive:" + calendar_error(exc)]}


def annual_jobs(name, first, last, collect, url):
    for year, job in period_jobs(range(first.year, last.year + 1), collect):
        key = name if year == first.year else f"{name}_{year}"
        yield key, job, url


def parse_rss_candidates(raw,url):
    from global_digest_research_material import material, related_news, rss_title
    import xml.etree.ElementTree as ET
    from email.utils import parsedate_to_datetime
    root=ET.fromstring(raw)
    channel=root.find("channel")
    if channel is None:
        raise ValueError("NOT_RSS_CHANNEL")
    items=[]
    rejected = 0
    entries = channel.findall("item")
    for item in entries:
        node = item.find("title")
        title = rss_title(node)
        if not title:
            if node is not None and (len(node) or (node.text or "").strip()):
                rejected += 1
            continue
        link=(item.findtext("link") or "").strip()
        if url == news.WALLSTREET and not re.fullmatch(r"https://wallstreetcn\.com/articles/\d+", link):
            continue
        u=urlsplit(link)
        if u.scheme not in ("https","http") or not u.netloc:
            continue
        pub=item.findtext("pubDate")
        published=None
        if pub:
            try:
                parsed=parsedate_to_datetime(pub)
                if parsed.tzinfo:
                    published=parsed.isoformat()
            except (ValueError, TypeError, OverflowError):
                pass
        short = material(item,title)
        if url == news.WALLSTREET and not (published and news.distinct_summary(title, short["text"])):
            continue
        items.append({"title":title,"url":link,"published_at":published,
                      "provider_date_raw":pub,
                      "research_material":short,
                      "related_news":related_news(item)})
    if not items:
        raise ValueError("NO_SAFE_RSS_TITLES" if rejected else "NO_RSS_ITEMS")
    result = {"source_url": url, "count": len(items), "items": items, "rejected_titles": rejected}
    if url == news.WALLSTREET:
        result["coverage"] = {"links": len(entries), "complete": len(items),
                              "incomplete": len(entries)-len(items), "limited": False}
    elif url not in (ITHOME, CNS_FINANCE, NEWS_FEEDS["huxiu_rss"][0]):
        result["items"] = items[:100]
    return result

def rss_probe(url):
    raw = news.fetch(url) if url == news.WALLSTREET else get(url)[0]
    return parse_rss_candidates(raw,url)

FED_PRESS_PAGE="https://www.federalreserve.gov/newsevents/pressreleases.htm"
FED_PRESS_FEED="https://www.federalreserve.gov/feeds/press_all.xml"
ITHOME = "https://www.ithome.com/rss/"
CNS_FINANCE = "https://www.chinanews.com.cn/rss/finance.xml"
NEWS_FEEDS={
    "wallstreetcn_rss":(news.WALLSTREET,"macro_intl"),
    "huxiu_rss":("https://rss.huxiu.com/","society_cn"),
    "cns_finance_rss":(CNS_FINANCE,"macro_cn"),
    "bbc_business_rss":("https://feeds.bbci.co.uk/news/business/rss.xml","macro_intl"),
    "cns_society_rss":("https://www.chinanews.com.cn/rss/society.xml","society_cn"),
    "bbc_world_rss":("https://feeds.bbci.co.uk/news/world/rss.xml","society_intl"),
}
def parse_fed_press_page(raw):
    parser=Links()
    parser.feed(raw.decode("utf-8",errors="replace"))
    items=[]; seen=set()
    for href,title in parser.links:
        u=urlsplit(urljoin(FED_PRESS_PAGE,href))
        if u.hostname!="www.federalreserve.gov" or not re.fullmatch(r"/newsevents/pressreleases/[a-z]+\d{8}[a-z]*\.htm",u.path,re.I):
            continue
        if len(title)<15 or u.geturl() in seen: continue
        seen.add(u.geturl())
        # URL date is discovery evidence, not a verified publication timestamp.
        items.append({"title":title[:400],"url":u.geturl(),"published_at":None})
    if not items: raise ValueError("FED_PRESS_ARTICLE_LINKS_MISSING")
    return {"source_url":FED_PRESS_PAGE,"count":len(items),"items":items[:100]}
def fed_press():
    try:
        return rss_probe(FED_PRESS_FEED)
    except Exception as exc:
        raw,kind=get(FED_PRESS_PAGE)
        if kind!="text/html": raise ValueError("FED_PRESS_EXPECTED_HTML")
        return {**parse_fed_press_page(raw),"primary_error":error_label(exc)}




# The published schedule year can differ from the announcement year.
CUSTOMS_REPRINTS = {
    2026: ("https://www.yntw.com/2026/03/37321.html",
           "https://www.mofcom.gov.cn/zcfb/zgdwjjmywg/art/2026/art_f1be0183462142a28dbd9fd727220e3e.html"),
    2027: ("https://np-newspic.dfcfw.com/download/D22132424111877722112_w963h1368.jpg",
           "https://www.hunan.gov.cn/zqt/zcsd/202612/t20261215_34126645.html"),
}
# https://finance.eastmoney.com/a/202612143954817957.html
# Printed fields in the published table, in CUSTOMS_HEADER order. Keep the
# weekdays for independent validation. No event time is published.
CUSTOMS_IMAGE_TABLES = {
    2027: ("f4368223f3c0cb7cda00fdea0665dbacf67d776e7f3738399a6c9e9c0e390aea", (
        ("1月", "14日星期四", "18日星期一", "20日星期三", ""),
        ("2月", "", "", "", ""),
        ("3月", "10日星期三", "18日星期四", "20日星期六", ""),
        ("4月", "14日星期三", "18日星期日", "20日星期二", ""),
        ("5月", "10日星期一", "18日星期二", "20日星期四", ""),
        ("6月", "9日星期三", "18日星期五", "20日星期日", ""),
        ("7月", "14日星期三", "18日星期日", "20日星期二", ""),
        ("8月", "9日星期一", "18日星期三", "20日星期五", ""),
        ("9月", "8日星期三", "18日星期六", "20日星期一", "30日星期四"),
        ("10月", "14日星期四", "18日星期一", "20日星期三", ""),
        ("11月", "8日星期一", "18日星期四", "20日星期六", ""),
        ("12月", "8日星期三", "18日星期六", "20日星期一", ""),
    )),
}
CUSTOMS_HEADER = ["时间", "快讯", "月刊", "在线查询数据", "年鉴"]
FED_CAL="https://www.federalreserve.gov/monetarypolicy/fomccalendars.htm"


def customs_source(year):
    if year in CUSTOMS_REPRINTS:
        return CUSTOMS_REPRINTS[year][0]
    filename = quote(f"{year}年中国海关统计数据公布时间表.doc")
    return f"https://www.customs.gov.cn/customs/attachDir/{year-1}/12/{filename}"


def customs_jobs(day):
    last = day + dt.timedelta(days=7)
    for year in range(day.year, last.year + 1):
        name = "customs_annual_schedule" if year == day.year else f"customs_annual_schedule_{year}"
        yield name, lambda year=year: customs_calendar(year), customs_source(year)


def customs_html_rows(text):
    import pandas as pd
    from io import StringIO
    for tab in pd.read_html(StringIO(text), header=None):
        if len(tab.columns) != len(CUSTOMS_HEADER):
            continue
        rows = [list(tab.columns), *tab.to_numpy().tolist()]
        for i, row in enumerate(rows):
            if ["".join(str(c).split()) for c in row] == CUSTOMS_HEADER:
                yield rows[i+1:]
                break


def customs_doc_rows(raw, year):
    # Only accept the complete, contiguous UTF-16 Word table. A cell and a
    # row both end in U+0007. Never infer a missing column from nearby dates.
    if not raw.startswith(bytes.fromhex("d0cf11e0a1b11ae1")):
        raise ValueError("CUSTOMS_DOC_FORMAT")
    text = raw.decode("utf-16le", errors="replace")
    title = f"{year}年中国海关统计数据公布时间表"
    header = "\x07".join(CUSTOMS_HEADER) + "\x07\x07"
    compact = "".join(text.split())
    prefix, sep, body = compact.partition(header)
    if not sep or header in body or not prefix.endswith(title):
        raise ValueError("CUSTOMS_DOC_IDENTITY")
    width = len(CUSTOMS_HEADER) + 1
    total = 12 * width
    cells = body.split("\x07", total)
    if len(cells) != total+1 or any(cells[width-1:total:width]):
        raise ValueError("CUSTOMS_DOC_COLUMNS")
    yield [cells[i:i+width-1] for i in range(0, total, width)]


def customs_events(tables, year):
    matching = []
    for rows in tables:
        events = []
        months = set()
        for values in rows:
            m = re.fullmatch(r"(\d{1,2})月", str(values[0]).strip())
            if not m:
                continue
            month = int(m[1])
            if month in months:
                raise ValueError("CUSTOMS_DUPLICATE_MONTH")
            months.add(month)
            # Only the first publication carries the new trade figures.
            if len(values) != len(CUSTOMS_HEADER):
                raise ValueError("CUSTOMS_DOC_COLUMNS")
            value = "".join(str(values[1]).split())
            if value in ("nan", "–", "-", "—", ""):
                continue
            d = re.fullmatch(r"(\d{1,2})日星期([一二三四五六日天])", value)
            if not d:
                raise ValueError("CUSTOMS_CELL_UNPARSED")
            date = dt.date(year, month, int(d[1]))
            if "一二三四五六日"[date.weekday()] != d[2].replace("天", "日"):
                raise ValueError("CUSTOMS_WEEKDAY_MISMATCH")
            events.append({"title":"中国海关统计快讯", "beijing_date":date.isoformat(), "time_precision":"date"})
        if months == set(range(1, 13)) and events:
            matching.append(events)
    if len(matching) != 1:
        raise ValueError("CUSTOMS_TABLE_MISSING_OR_AMBIGUOUS")
    return matching[0]


def customs_calendar(year):
    url = customs_source(year)
    raw, kind = get(url)
    if year in CUSTOMS_IMAGE_TABLES:
        digest, rows = CUSTOMS_IMAGE_TABLES[year]
        if hashlib.sha256(raw).hexdigest() != digest:
            raise ValueError("CUSTOMS_IMAGE_CHANGED")
        tables = [rows]
    elif url.endswith(".doc"):
        tables = customs_doc_rows(raw, year)
    else:
        text = raw.decode("utf-8", errors="replace")
        if kind != "text/html" or f"{year}年中国海关统计数据公布时间表" not in text:
            raise ValueError("CUSTOMS_YEAR_IDENTITY")
        tables = customs_html_rows(text)
    events = customs_events(tables, year)
    result = {"year":year, "events":events, "count":len(events), "source_url":url,
              "schedule_kind":"official_annual_calendar", "adjustments_verified":False}
    if year in CUSTOMS_REPRINTS:
        result.update(schedule_kind="reprinted_annual_calendar", official_announcement_url=CUSTOMS_REPRINTS[year][1])
    return result


def fed_calendar(year, fetch):
    import html
    raw,kind=fetch(FED_CAL)
    if kind!="text/html": raise ValueError("FED_EXPECTED_HTML")
    txt=" ".join(html.unescape(re.sub(r"<[^>]+>"," ",raw.decode("utf-8",errors="replace"))).split())
    section=re.search(rf"\b{year} FOMC Meetings\b(.*?)(?:\b\d{{4}} FOMC Meetings\b|$)",txt)
    if not section:
        if re.search(r"\b20\d\d FOMC Meetings\b", txt):
            return {"events": [], "coverage_error": "FED_YEAR_NOT_LISTED"}
        raise ValueError("FED_YEAR_SECTION_MISSING")
    months = {name: i for names in (calendar.month_name, calendar.month_abbr) for i, name in enumerate(names) if i}
    names = "|".join(months)
    pattern=rf"\b({names})(?:/({names}))?\s+(\d{{1,2}})-(\d{{1,2}})(\*)?(?=\s|$)"
    events=[]
    for m in re.finditer(pattern,section.group(1)):
        first,second,d1,d2,projection=m.groups()
        mm = months[first]
        mm2 = months[second] if second else mm
        start=dt.date(year,mm,int(d1));end=dt.date(year + (mm2 < mm),mm2,int(d2))
        if (end-start).days not in (0,1,2): raise ValueError("FED_RANGE_INVALID")
        events.append({"title":"FOMC meeting","local_start_date":start.isoformat(),"local_end_date":end.isoformat(),
                       "timezone":"America/New_York","projection":bool(projection),"time_precision":"local_date_range"})
    if len(events)!=8: raise ValueError("FED_REGULAR_MEETING_COUNT:"+str(len(events)))
    return {"year":year,"events":events,"count":len(events),"source_url":FED_CAL,"schedule_kind":"official_meeting_calendar"}

# Sina spot-linked reference quotes and LME three-month daily reference.
PUBLIC_COMMODITIES={
    "gold":("https://finance.sina.com.cn/futures/quotes/XAU.shtml","XAU/USD"),
    "silver":("https://finance.sina.com.cn/futures/quotes/XAG.shtml","XAG/USD"),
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
    return copper_series(url, "westmetall_lme_three_month_daily_reference", found)


METALSMARKET_URL = "https://www.metalsmarket.net/w_lme3MSett.html"
METALSMARKET_QUOTE = "metalsmarket_lme_three_month_ask"


def copper_series(url, quote_type, found):
    return {"market_id":"copper","provider_symbol":"LME_CU_3M","provider_name":PUBLIC_COMMODITIES["copper"][1],
            "instrument_type":"LME_3M","provider_currency":"USD","expected_unit":"USD/metric tonne",
            "provider_timezone":"Europe/London","source_url":url,"quote_type":quote_type,
            "bars":[{"provider_local_date":d.isoformat(),"close":found[d]} for d in sorted(found)[-5:]],
            "time_precision":"date"}


def parse_metalsmarket(raw, observed):
    rows = list(table(raw.decode("utf-8", errors="replace").upper()))
    for i, row in enumerate(rows):
        if row[:2] != ["3 MON", "USD"] or len(row) != 3:
            continue
        if not i or rows[i-1][0] != "LME 3 MONTH SETTLEMENTS":
            continue
        if rows[i+1:i+2] != [["METAL", "BID", "ASK"]]:
            continue
        day = dt.datetime.strptime(row[2], "%d/%m/%Y").date()
        if day > observed.astimezone(ZoneInfo("Europe/London")).date():
            raise ValueError("FUTURE_COMMODITY_DATE")
        if i+2 < len(rows) and len(rows[i+2]) == 3 and rows[i+2][0] == "COPPER":
            bid, ask = (positive(float(x.replace(",", ""))) for x in rows[i+2][1:])
            if bid > ask:
                raise ValueError("INVALID_COPPER_SPREAD")
            return copper_series(METALSMARKET_URL, METALSMARKET_QUOTE, {day: ask})
    raise ValueError("METALSMARKET_3M_ASK_MISSING")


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
                         "quote_type":"sina_london_spot_cfd_latest_quote"}
        except (ValueError,TypeError,IndexError) as exc:
            errors[key]=str(exc)[:180]
    if not result: raise ValueError("SINA_SPOT_NO_VALID_QUOTE:"+json.dumps(errors,ensure_ascii=False))
    return {"candidates":result,"missing":errors}
def sina_spot_quotes():
    raw,_=get(SINA_SPOT_URL,"https://finance.sina.com.cn/")
    return parse_sina_spot_quotes(raw.decode("gb18030"),dt.datetime.now(UTC))

def copper_year_url(at):
    year = at.astimezone(ZoneInfo("Europe/London")).year
    return PUBLIC_COMMODITIES["copper"][0] + f"&year={year}"


def lme_copper(url):
    raw,kind=get(url)
    if kind!="text/html": raise ValueError("EXPECTED_HTML")
    if url == METALSMARKET_URL:
        return parse_metalsmarket(raw, dt.datetime.now(UTC))
    return {**parse_lme_copper(raw,dt.datetime.now(UTC)), "source_url":url}

def self_test():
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
    assert error_label(HTTPError("https://example.org",403,"Forbidden",{},None))=="HTTP_403"
    print("6 source parser checks passed")
    assert len(YAHOO)==14 and YAHOO["hsi"][0]=="^HSI"
    print("14 configured markets including HSI")
    for key, (code, names) in ASIA_INDEX.items():
        sym, kind, zone, currency, _ = YAHOO[key]
        times = [dt.datetime(2026,12,d,9,tzinfo=ZoneInfo(zone)).timestamp() for d in (9,10,11)]
        observed = dt.datetime(2026,12,11,12,tzinfo=UTC)
        fixture = {"chart":{"result":[{"meta":{"symbol":sym,"instrumentType":kind,"currency":currency,"exchangeTimezoneName":zone},
                   "timestamp":times,"indicators":{"quote":[{"close":[100,102,None]}]}}]}}
        assert parse_yahoo(json.dumps(fixture).encode(),key,observed)["bars"][-1]["close"]==102
        em = {"data":{"code":code,"market":100,"name":names[0],"klines":["2026-12-09,99,100","2026-12-10,101,102"]}}
        assert parse_eastmoney_index(json.dumps(em).encode(),key,observed)["bars"][-1]["close"]==102
        em["data"]["code"]="WRONG"
        try: parse_eastmoney_index(json.dumps(em).encode(),key,observed)
        except ValueError: pass
        else: raise AssertionError("wrong backup index identity")
    print("Asia index empty tail and independent backup parser checks passed")
    fixture_rss=b'<rss><channel><item><title>Example</title><link>https://example.org/a</link><pubDate>Fri, 04 Dec 2026 08:30:00 GMT</pubDate></item></channel></rss>'
    assert parse_rss_candidates(fixture_rss,"https://example.org/feed")["items"][0]["published_at"]=="2026-12-04T08:30:00+00:00"
    try: parse_rss_candidates(b"<html/>","https://example.org/feed")
    except ValueError: pass
    else: raise AssertionError("HTML is not RSS")
    print("2 RSS checks passed")
    p=b'<a href="/newsevents/pressreleases/monetary20261209a.htm">Federal Reserve policy release fixture</a><a href="/newsevents/pressreleases.htm">Press releases archive</a>'
    f=parse_fed_press_page(p)
    assert f["count"]==1 and f["items"][0]["published_at"] is None
    print("Fed fallback preserves article identity without invented timestamp")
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





def schedule_jobs(as_of):
    first, last = local_dates(as_of, "Asia/Shanghai")
    yield from annual_jobs("nbs_annual_schedule", first, last, nbs_annual, NBS)
    yield from customs_jobs(first)
    yield from annual_jobs("fed_meeting_calendar", *local_dates(as_of, NY), fed_calendar, FED_CAL)
    yield from calendar_jobs(first, get, as_of=as_of)
    yield from bls_jobs(as_of)


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--self-test", action="store_true")
    p.add_argument("--output", type=Path, default=Path("global_digest_probe.json"))
    p.add_argument("--check-calendar-backups", action="store_true", help="Exercise standby parsers in PR checks")
    a = p.parse_args()
    if a.self_test:
        self_test()
        return
    started = now()
    jobs = [(name, partial(news.page_feed, name), spec[0]) for name, spec in news.PAGES.items()]
    jobs += [*schedule_jobs(dt.datetime.fromisoformat(started)),
            ("fed_press_rss",fed_press,FED_PRESS_FEED),
            ("google_trends_us_rss",lambda:rss_probe("https://trends.google.com/trending/rss?geo=US"),"https://trends.google.com/trending/rss?geo=US"),
            ("ithome_rss",lambda:rss_probe(ITHOME),ITHOME),
            ("techmeme_rss",lambda:rss_probe("https://www.techmeme.com/feed.xml"),"https://www.techmeme.com/feed.xml"),
            ("hacker_news_rss",lambda:rss_probe(HN_RSS),HN_RSS)]
    jobs += [(name,lambda url=url:rss_probe(url),url) for name,(url,scope) in NEWS_FEEDS.items()]
    jobs += [("cn_tencent_batch",lambda:cn_batch("tencent"),"Tencent / independent quote source"),
             ("cn_sina_batch",lambda:cn_batch("sina"),"Sina / independent quote source")]
    jobs += [("yahoo_"+key,lambda key=key:yahoo(key),YBASE+quote(value[0],safe=""))
             for key,value in YAHOO.items() if key not in CN and key not in PUBLIC_COMMODITIES]
    jobs += [("eastmoney_"+key,lambda key=key:eastmoney_index(key),eastmoney_url(key)) for key in ASIA_INDEX]
    jobs += [("naver_"+key,lambda key=key:naver_index(key),naver_url(key)) for key in ASIA_INDEX]
    for name,url in (("public_copper", PUBLIC_COMMODITIES["copper"][0]),
                     ("annual_copper", copper_year_url(dt.datetime.fromisoformat(started))),
                     ("metalsmarket_copper", METALSMARKET_URL)):
        jobs.append((name, lambda url=url:lme_copper(url), url))
    jobs.append(("sina_spot_quote_batch",sina_spot_quotes,SINA_SPOT_URL))
    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
        futures = [pool.submit(run_one, *job) for job in jobs]
        results = [f.result() for f in futures]
    extra = backups.collect(results, dt.datetime.fromisoformat(started), get, check_all=a.check_calendar_backups)
    report = {"schema_version": 3, "started_at": started, "finished_at": now(), "calendar_backups": extra,
              "results": results, "probe_ok": sum(r["status"]=="PROBE_OK" for r in results),
              "probe_total": len(results)}
    a.output.write_text(json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False), encoding="utf-8")
    print(json.dumps({k:v for k,v in report.items() if k != "results"}))

if __name__ == "__main__":
    main()
