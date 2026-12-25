"""Normalize collected quotes, news, topics and dates for the daily digest."""
from __future__ import annotations
import argparse
import datetime as dt
import json
import math
from pathlib import Path
from global_digest_calendars import CALENDAR_PREFIXES, calendar_error
from zoneinfo import ZoneInfo
from global_digest_source_probe import CN, YAHOO, positive, contract_identity, PUBLIC_COMMODITIES, SINA_SPOT_URL, NEWS_FEEDS, ASIA_INDEX, eastmoney_url
from global_digest_source_probe import ASIA_PROVIDERS, NAVER_INDEX, naver_url, copper_year_url, METALSMARKET_URL, METALSMARKET_QUOTE

UTC=dt.timezone.utc
BJ=ZoneInfo("Asia/Shanghai")
FUTURES={"wti"}

def stamp(x):
    v=dt.datetime.fromisoformat(x)
    if v.tzinfo is None:
        raise ValueError("NAIVE_TIME")
    return v

def normalize(probe, cutoff, expected_dates=None):
    if probe.get("schema_version")!=3:
        raise ValueError("PROBE_IDENTITY")
    started,finished=stamp(probe["started_at"]),stamp(probe["finished_at"])
    if started>finished:
        raise ValueError("PROBE_TIME_ORDER")
    if cutoff.tzinfo is None:
        raise ValueError("NAIVE_CUTOFF")
    expected_dates=expected_dates or {}
    rows={}
    for item in probe["results"]:
        name=item["name"]
        if name in rows:
            raise ValueError("DUPLICATE_PROBE")
        a,b=stamp(item["started_at"]),stamp(item["finished_at"])
        if a>b or a<started or b>finished:
            raise ValueError("SOURCE_TIME_ORDER")
        rows[name]=item

    def source(name):
        x=rows.get(name)
        return x if x and x.get("status")=="PROBE_OK" else None

    def cn_candidate(key,name):
        r=source(name)
        if not r:
            return None
        q=r["data"]["candidates"].get(key)
        if q is None:
            return None
        if q["provider_symbol"]!=CN[key] or q["unit"]!="points":
            raise ValueError("CN_IDENTITY_OR_UNIT")
        t=stamp(q["quote_at"])
        if t>stamp(r["finished_at"]) or t>cutoff:
            raise ValueError("FUTURE_QUOTE")
        price,prev=positive(q["price"]),positive(q["prev_close"])
        return {"market_id":key,"provider":name,"provider_symbol":q["provider_symbol"],
                "provider_name":q["provider_name"],"price":price,
                "change_pct":(price/prev-1)*100,"unit":"points",
                "trade_date":t.astimezone(BJ).date().isoformat(),"quote_at":t.isoformat(),
                "observed_at":r["finished_at"],"source":q.get("source_url",r["source"]),
                "quote_type":"supplier_latest_quote_candidate"}

    def bar_candidate(key, provider="yahoo"):
        r=source(provider+"_"+key)
        if not r:
            return None
        q=r["data"]
        sym,kind,zone,currency,unit=YAHOO[key]
        if provider=="eastmoney":
            sym,names=ASIA_INDEX[key]
            if q.get("provider_name") not in names or q.get("source_url")!=eastmoney_url(key) or q.get("provider_timezone")!=zone:
                raise ValueError("BACKUP_INDEX_IDENTITY")
        if provider=="naver":
            sym = NAVER_INDEX[key]
            if q.get("source_url") != naver_url(key) or q.get("provider_timezone") != zone:
                raise ValueError("BACKUP_INDEX_IDENTITY")
        if key in FUTURES:
            expected,month,exchange=contract_identity(key,q["provider_name"],stamp(r["finished_at"]))
            if q.get("continuous_alias")!=sym or q.get("contract_month")!=month or q.get("provider_exchange")!=exchange or q.get("contract_selection")!="supplier_displayed_named_contract":
                raise ValueError("NAMED_CONTRACT_IDENTITY")
            sym=expected
        if (q["provider_symbol"],q["instrument_type"],q["expected_unit"])!=(sym,kind,unit):
            raise ValueError("BAR_IDENTITY_OR_UNIT")
        if q["provider_currency"]!=currency:
            raise ValueError("BAR_CURRENCY_MISMATCH")
        bars=q["bars"]
        if not bars:
            raise ValueError("NO_BARS")
        prev_stamp=None
        dates=set()
        for b in bars:
            t=stamp(b["bar_start_at"])
            if t>stamp(r["finished_at"]) or (prev_stamp and t<=prev_stamp):
                raise ValueError("BAR_TIME_ORDER")
            prev_stamp=t
            if b["provider_local_date"]!=t.astimezone(ZoneInfo(q["provider_timezone"])).date().isoformat() or b["provider_local_date"] in dates:
                raise ValueError("BAR_DATE_INVALID")
            dates.add(b["provider_local_date"])
            positive(b["close"])
        # The requested session comes from the independent exchange
        # calendar, not the last supplier bar. The latter can be unfinished
        # during the Beijing evening slot (especially CME futures).
        index=len(bars)-1
        if key in expected_dates:
            if not expected_dates[key]:
                raise ValueError("INDEPENDENT_CALENDAR_UNAVAILABLE")
            index=next((i for i,b in enumerate(bars) if b["provider_local_date"]==expected_dates[key]),-1)
            if index<0:
                raise ValueError("EXPECTED_COMPLETED_BAR_MISSING")
        last=bars[index]
        if stamp(last["bar_start_at"])>cutoff:
            raise ValueError("FUTURE_BAR")
        price=positive(last["close"])
        # Adjacent bars need not be adjacent exchange sessions. Contract rolls
        # also make cross-bar futures comparisons unsafe; omit percentage.
        return {"market_id":key,"provider":provider,"provider_symbol":sym,
                "provider_name":q["provider_name"],"provider_currency":q["provider_currency"],"reference_currency":currency,"price":price,"change_pct":None,
                "unit":unit,"trade_date":last["provider_local_date"],
                "bar_start_at":last["bar_start_at"],"observed_at":r["finished_at"],
                "source":q.get("source_url",r["source"]),"quote_type":q.get("quote_type","supplier_daily_bar_close_candidate"),
                "contract_month":q.get("contract_month"),
                "continuous_alias":q.get("continuous_alias"),"contract_selection":q.get("contract_selection"),
                "prior_bar":bars[index-1] if index>0 else None,
                "later_bar_dates":[b["provider_local_date"] for b in bars[index+1:]],
                "provider_latest_bar_date":bars[-1]["provider_local_date"],
                "provider_timezone":q["provider_timezone"],
                "provider_exchange":q.get("provider_exchange")}


    def public_candidate(key, series):
        if key in ("gold","silver"):
            r=source("sina_spot_quote_batch")
            if not r: return None
            q=r["data"]["candidates"].get(key)
            if q is None: return None
            code="hf_XAU" if key=="gold" else "hf_XAG"
            name="伦敦金" if key=="gold" else "伦敦银"
            if q["provider_symbol"]!=code or name not in q["provider_name"] or q["unit"]!="USD/troy oz" or q["source_url"]!=SINA_SPOT_URL or q["quote_type"]!="sina_london_spot_cfd_latest_quote":
                raise ValueError("SINA_SPOT_IDENTITY_OR_UNIT")
            price,prior=positive(q["price"]),positive(q["prior_reference"])
            if abs(q["change_pct"]-(price/prior-1)*100)>1e-8:
                raise ValueError("SINA_SPOT_CHANGE_MISMATCH")
            t=dt.datetime.combine(dt.date.fromisoformat(q["provider_date_raw"]),dt.time.fromisoformat(q["provider_time_raw"]),BJ)
            if t>stamp(r["finished_at"]) or t>cutoff:
                raise ValueError("FUTURE_SPOT_QUOTE")
            # Sina documents overnight winter close at 05:55 BJT
            # (04:55 in summer). The calendar date of the quote is not
            # necessarily the completed trading session's date.
            return {"market_id":key,"provider":"sina","provider_symbol":code,
                    "provider_name":q["provider_name"],"instrument_type":"SPOT_REFERENCE_CFD",
                    "provider_currency":"USD","unit":q["unit"],"price":price,
                    "prior_reference":prior,"change_pct":q["change_pct"],
                    "trade_date":None,"provider_date_raw":q["provider_date_raw"],
                    "quote_at":t.isoformat(),"observed_at":r["finished_at"],
                    "source":SINA_SPOT_URL,"quote_type":q["quote_type"],
                    "time_precision":"second","prior_reference_type":"supplier_previous_reference"}
        r=source(series+"_"+key)
        if not r: return None
        q=r["data"]
        sym,kind,zone,currency,unit=YAHOO[key]
        url,name=PUBLIC_COMMODITIES[key]
        if series == "annual":
            url = copper_year_url(started)
        expected_quote="westmetall_lme_three_month_daily_reference"
        provider="westmetall"
        if series == "metalsmarket":
            url, expected_quote, provider = METALSMARKET_URL, METALSMARKET_QUOTE, "metalsmarket"
        if (q["market_id"],q["provider_symbol"],q["instrument_type"],q["provider_currency"],q["expected_unit"],q["provider_name"],q["source_url"],q["provider_timezone"],q["quote_type"])!=(key,sym,kind,currency,unit,name,url,zone,expected_quote):
            raise ValueError("PUBLIC_COMMODITY_IDENTITY_OR_UNIT")
        if q.get("time_precision")!="date":
            raise ValueError("PUBLIC_COMMODITY_TIME_PRECISION")
        bars=q["bars"]
        days=[dt.date.fromisoformat(b["provider_local_date"]) for b in bars]
        if not days or days!=sorted(set(days)) or days[-1]>cutoff.astimezone(ZoneInfo(zone)).date():
            raise ValueError("PUBLIC_COMMODITY_DATE_ORDER")
        for b in bars: positive(b["close"])
        last=bars[-1]
        return {"market_id":key,"provider":provider,
                "provider_symbol":sym,"provider_name":name,"instrument_type":kind,
                "provider_currency":currency,"unit":unit,"price":positive(last["close"]),
                "change_pct":(positive(last["close"])/positive(bars[-2]["close"])-1)*100 if len(bars)>1 else None,"trade_date":last["provider_local_date"],"observed_at":r["finished_at"],
                "source":url,"quote_type":q["quote_type"],"time_precision":"date",
                "prior_bar":bars[-2] if len(bars)>1 else None}

    markets={}
    for key in YAHOO:
        errors=[]
        candidates=[]
        providers = (("cn_tencent_batch", "cn_sina_batch") if key in CN else
                     ("public", "annual", "metalsmarket") if key == "copper" else
                     ("public",) if key in PUBLIC_COMMODITIES else
                     ASIA_PROVIDERS if key in ASIA_INDEX else ("yahoo",))
        for name in providers:
            try:
                c=cn_candidate(key,name) if key in CN else public_candidate(key,name) if key in PUBLIC_COMMODITIES else bar_candidate(key,name)
                if c:
                    candidates.append(c)
                    if key in ASIA_INDEX:
                        break  # primary first; backup only if primary unusable
            except (ValueError,KeyError,TypeError) as e:
                errors.append({"provider":name,"reason":str(e)[:100]})
        if key == "copper" and candidates:
            # At equal dates prefer Westmetall with its own prior. Never splice series.
            newest = max(c["trade_date"] for c in candidates)
            latest = [c for c in candidates if c["trade_date"] == newest]
            if len({c["price"] for c in latest}) > 1:
                errors.append({"reason":"COPPER_REFERENCE_CONFLICT"})
                candidates = []
            else:
                candidates = latest[:1]
        # Compare both valid A-share sources, but don't average conflicting data.
        # Reject discrepancies greater than 0.05%.
        if len(candidates)==2:
            a,b=candidates
            if a["trade_date"]!=b["trade_date"] or abs(a["price"]/b["price"]-1)>0.0005:
                errors.append({"reason":"CROSS_SOURCE_CONFLICT"})
                candidates=[]
        if key in expected_dates and key not in PUBLIC_COMMODITIES:
            candidates=[c for c in candidates if c["trade_date"]==expected_dates[key]]
            if not candidates:
                errors.append({"reason":"EXPECTED_DATE_MISSING_OR_MISMATCH"})
        if not candidates:
            markets[key]={"status":"MISSING_OR_CONFLICT","errors":errors}
            continue
        markets[key]={"status":"CANDIDATE_ONLY","selected":candidates[0],"errors":errors}
    hot=source("hot_aggregate")
    hot_candidates=None
    if hot:
        data=hot["data"]
        hot_candidates={"observed_at":hot["finished_at"],"source":hot["source"],
                        "counts":data["counts"],"items":data["items"],
                        "observed_by_cutoff":stamp(hot["finished_at"])<=cutoff}
    supplemental_domestic=[]
    rr=source("baidu_hot_fallback")
    if rr:
        supplemental_domestic.append({"name":rr["name"],"data":rr["data"],"source":rr["source"],
                                         "observed_at":rr["finished_at"],"observed_by_cutoff":stamp(rr["finished_at"])<=cutoff})
    calendar_sources=[{"name":k,"status":v["status"],"observed_at":v["finished_at"],
                       "data":v.get("data"),"errors":v.get("errors",[])}
                      for k,v in rows.items() if k.startswith(CALENDAR_PREFIXES)]

    # BLS published release times use Eastern local time.
    import re
    import calendar
    upcoming=[]
    dated_only=[]
    schedule_errors=[]
    for row in calendar_sources:
        data=row.get("data") or {}
        if row["status"]!="PROBE_OK":
            continue
        timed_start, dated_start = len(upcoming), len(dated_only)
        try:
            if data.get("parse_error"):
                raise ValueError(data["parse_error"])
            if data.get("coverage_error"):
                row["status"] = "COVERAGE_LIMITED"
                row["errors"] = [*data.get("upstream_errors", []), data["coverage_error"]]
            if row["name"].startswith("intl_"):
                for event in data["events"]:
                    dest = upcoming if event.get("beijing_at") else dated_only
                    dest.append({**event, "observed_at":row["observed_at"]})
            elif row["name"].startswith("nbs_annual_schedule"):
                for e in data["events"]:
                    t=stamp(e["beijing_at"])
                    upcoming.append({"title":e["title"],"beijing_at":t.astimezone(BJ).isoformat(),
                                     "region":"China","source_url":data["source_url"],
                                     "observed_at":row["observed_at"],"schedule_kind":"published_preliminary_plan"})
            elif row["name"]=="customs_annual_schedule" or row["name"].startswith("customs_annual_schedule_"):
                for e in data["events"]:
                    d=dt.date.fromisoformat(e["beijing_date"])
                    if d.year != data["year"]:
                        raise ValueError("CUSTOMS_YEAR_IDENTITY")
                    dated_only.append({"title":e["title"],"beijing_date":d.isoformat(),"region":"China",
                                       "source_url":data["source_url"],"official_announcement_url":data.get("official_announcement_url"),
                                       "observed_at":row["observed_at"],"schedule_kind":data["schedule_kind"],
                                       "time_precision":"date"})
            elif row["name"].startswith("fed_meeting_calendar"):
                for e in data["events"]:
                    d1=dt.date.fromisoformat(e["local_start_date"])
                    d2=dt.date.fromisoformat(e["local_end_date"])
                    if d2<d1: raise ValueError("FED_DATE_RANGE_INVALID")
                    dated_only.append({"title":e["title"],"local_start_date":d1.isoformat(),"local_end_date":d2.isoformat(),
                                       "timezone":e["timezone"],"region":"US","projection":e["projection"],
                                       "source_url":data["source_url"],"observed_at":row["observed_at"],
                                       "schedule_kind":"official_meeting_calendar","time_precision":"local_date_range"})
            elif row["name"].startswith("bls_"):
                yr,mo=map(int,data["month"].split("-"))
                month_name=calendar.month_name[mo]
                pattern=rf"(Monday|Tuesday|Wednesday|Thursday|Friday|Saturday|Sunday),?\s+{month_name}\s+(\d{{1,2}}),?\s+{yr}\s+(\d{{1,2}}:\d{{2}}\s+(?:AM|PM))\s+(.+)"
                for raw in data["sample"]:
                    m=re.fullmatch(pattern,raw.strip(),re.I)
                    if not m:
                        raise ValueError("BLS_ROW_UNPARSED")
                    wd,d,clock,title=m.groups()
                    local=dt.datetime.strptime(f"{yr}-{mo:02d}-{int(d):02d} {clock.upper()}","%Y-%m-%d %I:%M %p").replace(tzinfo=ZoneInfo("America/New_York"))
                    if calendar.day_name[local.weekday()].lower()!=wd.lower():
                        raise ValueError("BLS_WEEKDAY_MISMATCH")
                    title=re.split(r"\s+(?:NOTE:|Last Modified Date:|(?:Monday|Tuesday|Wednesday|Thursday|Friday|Saturday|Sunday),?\s+"+month_name+r"\s+\d)",title,1)[0].strip()
                    if not title:
                        raise ValueError("BLS_TITLE_EMPTY")
                    upcoming.append({"title":title,"beijing_at":local.astimezone(BJ).isoformat(),
                                     "region":"US","source_url":data["source_url"],
                                     "observed_at":row["observed_at"],"schedule_kind":(
                                         "reprinted_release_calendar" if data.get("coverage_error") == "BLS_FRED_PARTIAL"
                                         else "published_release_calendar")})
        except (ValueError,TypeError,KeyError,IndexError,AttributeError,OverflowError) as exc:
            row["status"]="PARSE_FAILED"
            reason = data.get("parse_error") or calendar_error(exc)
            row["errors"] = [reason]
            schedule_errors.append({"source":row["name"],"reason":reason})
            # Roll back only this source, even if another period shares its URL.
            del upcoming[timed_start:]
            del dated_only[dated_start:]
    cutoff_local=cutoff.astimezone(BJ)
    until=cutoff_local+dt.timedelta(days=7)
    upcoming=sorted([e for e in upcoming if cutoff_local<stamp(e["beijing_at"])<=until],
                    key=lambda e:(e["beijing_at"],e["title"]))
    for e in upcoming:
        e["observed_by_cutoff"]=stamp(e["observed_at"])<=cutoff
        e["adjustments_verified"]=False
    # Dates without times must not acquire a guessed Beijing timestamp.
    # For local date-only ranges, preserve the original local dates; include if
    # any part overlaps the seven-day Beijing window, using local midnight
    # only for overlap arithmetic, not as an event time.
    date_candidates=[]
    for e in dated_only:
        if "beijing_date" in e:
            first=dt.date.fromisoformat(e["beijing_date"])
            last=first
            zone=BJ
        else:
            first=dt.date.fromisoformat(e["local_start_date"])
            last=dt.date.fromisoformat(e["local_end_date"])
            zone=ZoneInfo(e["timezone"]) if e["timezone"] else BJ
        begin=dt.datetime.combine(first,dt.time.min,tzinfo=zone)
        end=dt.datetime.combine(last+dt.timedelta(days=1),dt.time.min,tzinfo=zone)
        if end>cutoff_local and begin<=until:
            date_candidates.append({**e,"observed_by_cutoff":stamp(e["observed_at"])<=cutoff,
                                    "adjustments_verified":False})
    feeds=[]
    feed_scopes={"techmeme_rss":"tech_intl","hacker_news_rss":"tech_intl",
                 "nbs_release_candidates":"macro_cn","fed_press_rss":"macro_intl",
                 "google_trends_us_rss":"society_intl","ithome_rss":"tech_cn",
                 **{name:scope for name,(_,scope) in NEWS_FEEDS.items()}}
    for name,scope in feed_scopes.items():
        rr=source(name)
        if not rr:
            continue
        observed=stamp(rr["finished_at"])
        for item in rr["data"]["items"]:
            pub=item.get("published_at")
            eligible=False
            if pub:
                try:
                    eligible=cutoff-dt.timedelta(hours=12)<stamp(pub)<=cutoff and observed<=cutoff
                except ValueError:
                    pass
            feeds.append({**item,"source":rr["data"].get("source_url",rr["source"]),"source_id":name,"discovery_scope":scope,"observed_at":rr["finished_at"],
                          "within_window_candidate":eligible,"content_verified":False})

    feed_scopes["hot_aggregate"]="society_cn"
    if "baidu_hot_fallback" in rows:
        feed_scopes["baidu_hot_fallback"]="society_cn"
    count=sum(x["status"]=="CANDIDATE_ONLY" for x in markets.values())
    return {"schema_version":1,
            "cutoff_at":cutoff.isoformat(),"probe_started_at":started.isoformat(),
            "market_candidates":markets,
            "candidate_count":count,"required_count":len(YAHOO),
            "missing_markets":[k for k,v in markets.items() if v["status"]!="CANDIDATE_ONLY"],
            "domestic_hotlist_candidates":hot_candidates,"supplemental_domestic_candidates":supplemental_domestic,"calendar_sources":calendar_sources,
            "upcoming_schedule_candidates":upcoming,"date_only_schedule_candidates":date_candidates,"schedule_parse_errors":schedule_errors,
            "rss_candidates":feeds,
            "discovery_source_status":[{"name":name,"scope":scope,"status":rows.get(name,{}).get("status","NOT_RUN"),
                                        "source":rows.get(name,{}).get("data",{}).get("source_url",rows.get(name,{}).get("source")),
                                        "primary_error":rows.get(name,{}).get("data",{}).get("primary_error"),
                                        "rejected_titles":rows.get(name,{}).get("data",{}).get("rejected_titles",0)}
                                       for name,scope in feed_scopes.items()],
            "source_attempts":[{"name":v["name"],"status":v["status"],"source":v["source"],
                                "started_at":v["started_at"],"finished_at":v["finished_at"],
                                "errors":v.get("errors",v.get("prior_errors",[])),
                                "dates":[b["provider_local_date"] for b in (v.get("data") or {}).get("bars",[])
                                         if isinstance(b,dict) and "provider_local_date" in b]}
                               for v in rows.values()],
            }

def self_test():
    import copy
    start="2026-12-06T00:00:00+00:00"; finish="2026-12-06T00:01:00+00:00"
    sample={"schema_version":3,"started_at":start,"finished_at":finish,"results":[]}
    def add(name,price,date="2026-12-04"):
        sample["results"].append({"name":name,"source":name,"status":"PROBE_OK","started_at":start,"finished_at":finish,
            "data":{"candidates":{"sse":{"provider_symbol":"sh000001","provider_name":"上证指数","unit":"points","quote_at":date+"T15:00:00+08:00","price":price,"prev_close":100}}}})
    add("cn_tencent_batch",99); add("cn_sina_batch",99.001)
    result=normalize(sample,stamp(finish),{"sse":"2026-12-04"})
    assert result["candidate_count"]==1
    assert result["market_candidates"]["sse"]["selected"]["provider"]=="cn_tencent_batch"
    assert normalize(sample,stamp(finish),{"sse":"2026-12-03"})["candidate_count"]==0
    conflict=copy.deepcopy(sample); conflict["results"][1]["data"]["candidates"]["sse"]["price"]=101
    assert normalize(conflict,stamp(finish))["candidate_count"]==0
    missing=copy.deepcopy(sample); missing["results"]=missing["results"][1:]
    assert normalize(missing,stamp(finish))["market_candidates"]["sse"]["selected"]["provider"]=="cn_sina_batch"
    assert normalize(sample,stamp("2026-12-04T00:00:00+00:00"))["candidate_count"]==0
    print("Snapshot normalization checks passed")
    feed=copy.deepcopy(sample)
    feed["results"].append({"name":"huxiu_rss","source":"https://rss.huxiu.com/","status":"PROBE_OK",
        "started_at":start,"finished_at":finish,"data":{"source_url":"https://rss.huxiu.com/",
        "items":[{"title":"Huxiu fixture","url":"https://www.huxiu.com/article/123.html","published_at":start}]}})
    huxiu=normalize(feed,stamp(finish),{"sse":"2026-12-04"})
    assert huxiu["required_count"]==14 and "hsi" in huxiu["market_candidates"]
    assert any(x["source_id"]=="huxiu_rss" and x["within_window_candidate"] for x in huxiu["rss_candidates"])
    assert any(x["name"]=="huxiu_rss" and x["status"]=="PROBE_OK" for x in huxiu["discovery_source_status"])
    print("Market universe and Huxiu feed normalization checks passed")

    # Select the independently determined completed session.
    barsample={"schema_version":3,"started_at":"2026-12-07T11:00:00+00:00","finished_at":"2026-12-07T11:01:00+00:00","results":[{"name":"yahoo_wti","source":"https://example.org/fixture","status":"PROBE_OK","started_at":"2026-12-07T11:00:00+00:00","finished_at":"2026-12-07T11:01:00+00:00","data":{"provider_name":"Crude Oil Jan 27","provider_symbol":"CLF27.NYM","provider_exchange":"NYM","continuous_alias":"CL=F","contract_month":"2027-01","contract_selection":"supplier_displayed_named_contract","contract_roll":"NAMED_CONTRACT_SERIES","provider_currency":"USD","provider_timezone":"America/New_York","instrument_type":"FUTURE","expected_unit":YAHOO["wti"][4],"bars":[{"provider_local_date":"2026-12-03","bar_start_at":"2026-12-03T05:00:00+00:00","close":99},{"provider_local_date":"2026-12-04","bar_start_at":"2026-12-04T05:00:00+00:00","close":100},{"provider_local_date":"2026-12-07","bar_start_at":"2026-12-07T05:00:00+00:00","close":110}]}}]}
    bar_cut=stamp("2026-12-07T19:45:00+08:00")
    item=normalize(barsample,bar_cut,{"wti":"2026-12-04"})["market_candidates"]["wti"]["selected"]
    assert item["price"]==100 and item["prior_bar"]["close"]==99
    assert item["later_bar_dates"]==["2026-12-07"]
    assert normalize(barsample,bar_cut,{"wti":"2026-12-02"})["candidate_count"]==0
    assert normalize(barsample,bar_cut,{"wti":None})["candidate_count"]==0
    print("4 completed-session bar selection checks passed")
    for key,(code,names) in ASIA_INDEX.items():
        _,kind,zone,currency,unit=YAHOO[key]
        def bar(day,close):
            return {"provider_local_date":day,"bar_start_at":dt.datetime.combine(dt.date.fromisoformat(day),dt.time.min,ZoneInfo(zone)).isoformat(),"close":close}
        b={"schema_version":3,"started_at":start,"finished_at":finish,"results":[
            {"name":"eastmoney_"+key,"status":"PROBE_OK","source":eastmoney_url(key),"started_at":start,"finished_at":finish,
             "data":{"provider_symbol":code,"provider_name":names[0],"provider_currency":currency,"provider_timezone":zone,
                     "instrument_type":kind,"expected_unit":unit,"source_url":eastmoney_url(key),
                     "bars":[bar("2026-12-03",100),bar("2026-12-04",102)]}}]}
        assert normalize(b,stamp(finish),{key:"2026-12-04"})["market_candidates"][key]["selected"]["provider"]=="eastmoney"
        assert normalize(b,stamp(finish),{key:"2026-12-05"})["candidate_count"]==0
        assert normalize(b,stamp(finish),{key:None})["candidate_count"]==0
        primary=copy.deepcopy(b["results"][0])
        primary["name"]="yahoo_"+key
        primary["data"]["provider_symbol"]=YAHOO[key][0]
        primary["data"]["bars"]=[bar("2026-12-03",100)]
        b["results"].append(primary)
        assert normalize(b,stamp(finish),{key:"2026-12-04"})["market_candidates"][key]["selected"]["provider"]=="eastmoney"
        primary["data"]["bars"].append(bar("2026-12-04",103))
        assert normalize(b,stamp(finish),{key:"2026-12-04"})["market_candidates"][key]["selected"]["provider"]=="yahoo"
    print("Asia backup, primary priority and stale-date rejection checks passed")


def main():
    p=argparse.ArgumentParser()
    p.add_argument("--probe",type=Path)
    p.add_argument("--output",type=Path,default=Path("global_digest_snapshot_research.json"))
    p.add_argument("--self-test",action="store_true")
    a=p.parse_args()
    if a.self_test:
        self_test()
        return
    if not a.probe:
        p.error("--probe required")
    raw=json.loads(a.probe.read_text(encoding="utf-8"))
    cutoff=stamp(raw["finished_at"])
    sessions={}
    expected={}
    from global_digest_session_review import session_reference
    for key in YAHOO:
        if key in PUBLIC_COMMODITIES: continue
        try:
            sessions[key]=session_reference(key,cutoff)
            expected[key]=sessions[key]["expected_trade_date"]
        except (ValueError,KeyError,TypeError,ImportError): expected[key]=None
    snapshot=normalize(raw,cutoff,expected)
    snapshot["market_sessions"]=sessions
    # Only dates and bounded diagnostics, never titles, response bodies or prices.
    from urllib.parse import urlsplit
    print("BLS_CALENDARS", json.dumps({
        r["name"]: [urlsplit(r["data"]["source_url"]).hostname, r["data"].get("last_modified"),
                    [e["beijing_at"][:10] for e in snapshot["upcoming_schedule_candidates"]
                     if e["source_url"] == r["data"]["source_url"]]]
        for r in snapshot["calendar_sources"] if r["name"].startswith("bls_") and r["status"] in ("PROBE_OK", "COVERAGE_LIMITED")
    }))
    print("DIGEST_DATES", json.dumps({
        r["name"]: r["dates"] or [e.split(":")[0] for e in r["errors"]] for r in snapshot["source_attempts"]
        if r["name"].endswith(("_hsi", "_nikkei", "_kospi", "_copper"))
    }))
    print("DIGEST_SELECTION", json.dumps({
        k: [v["selected"]["provider"], v["selected"]["trade_date"]] if "selected" in v
        else [e["reason"] for e in v["errors"] if e["reason"].isupper() and e["reason"].replace("_","").isalpha()]
        for k,v in snapshot["market_candidates"].items()
        if k in ASIA_INDEX or k == "copper" or "selected" not in v
    }))
    a.output.write_text(json.dumps(snapshot,ensure_ascii=False,indent=2,allow_nan=False),encoding="utf-8")
    print(json.dumps({k:snapshot[k] for k in ("candidate_count","required_count","missing_markets")},ensure_ascii=False))
if __name__=="__main__":
    main()
