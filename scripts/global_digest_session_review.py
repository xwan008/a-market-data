"""Independent market-session research gate.

The pinned calendar package is independent of the quotation provider but not
a live exchange bulletin. CME's general calendar is only a proxy for each
product. No production authorization is created by this script.
"""
from __future__ import annotations
import argparse
import datetime as dt
import importlib.metadata
import json
import math
from pathlib import Path
from zoneinfo import ZoneInfo

from global_digest_snapshot_research import stamp, FUTURES
from global_digest_source_probe import CN, YAHOO, positive

CALENDARS={**dict.fromkeys(CN,"XSHG"),"hsi":"XHKG","hstech":"XHKG",
           "nikkei":"XTKS","kospi":"XKRX","sp500":"XNYS",
           "nasdaq_composite":"XNYS","dow":"XNYS",
           **dict.fromkeys(FUTURES,"CMES")}
ZONES={"XSHG":"Asia/Shanghai","XHKG":"Asia/Hong_Kong","XTKS":"Asia/Tokyo",
       "XKRX":"Asia/Seoul","XNYS":"America/New_York","CMES":"America/Chicago"}
CALENDAR_VERSION="4.13.1"
UTC=dt.timezone.utc
# HK closing auction may extend after the core close. A conservative buffer
# also avoids mistaking a just-closed/unfinished provider bar for a final bar.
BUFFER=dt.timedelta(minutes=15)

def session_reference(key,cutoff):
    import exchange_calendars as xc
    import pandas as pd
    version=importlib.metadata.version("exchange-calendars")
    if version!=CALENDAR_VERSION:
        raise ValueError("CALENDAR_VERSION_MISMATCH")
    name=CALENDARS[key]
    c=xc.get_calendar(name)
    local=cutoff.astimezone(ZoneInfo(ZONES[name])).date()
    if not (c.first_session.date()<=local<=c.last_session.date()):
        raise ValueError("CALENDAR_COVERAGE_OUT_OF_RANGE")
    end=pd.Timestamp(local.isoformat())
    start=end-pd.Timedelta(days=30)
    schedule=c.schedule.loc[start:end]
    completed=schedule[schedule["close"]<=pd.Timestamp(cutoff-BUFFER)]
    if len(completed)<2:
        raise ValueError("INSUFFICIENT_CALENDAR_SESSIONS")
    session=completed.iloc[-1]
    date=completed.index[-1].date().isoformat()
    return {"calendar":name,"calendar_version":version,"calendar_kind":"general_futures_proxy" if key in FUTURES else "independent_library_calendar",
            "expected_trade_date":date,"prior_trade_date":completed.index[-2].date().isoformat(),
            "session_open_at":session["open"].isoformat(),"session_close_at":session["close"].isoformat(),
            "cutoff_at":cutoff.isoformat(),"official_notice_reviewed":False,
            "market_specific_limit":"SZ uses mainland Shanghai calendar; US indices use NYSE regular session" if key in ("szse","chinext","nasdaq_composite","sp500","dow") else None}

def validate_one(key,entry,reference,cutoff):
    reasons=[]
    if entry.get("status")!="CANDIDATE_ONLY":
        return {"state":"MISSING","blockers":["SOURCE_MISSING_OR_CONFLICT"],"session":reference}
    q=entry["selected"]
    try:
        price=positive(q["price"])
        if q["market_id"]!=key or q["unit"]!=YAHOO[key][4]:
            raise ValueError("INSTRUMENT_OR_UNIT_MISMATCH")
        if q["trade_date"]!=reference["expected_trade_date"]:
            raise ValueError("STALE_OR_WRONG_SESSION_DATE")
        close=stamp(reference["session_close_at"])
        if close+BUFFER>cutoff:
            raise ValueError("SESSION_NOT_COMPLETED")
        observed=stamp(q["observed_at"])
        if observed>cutoff:
            raise ValueError("AFTER_CUTOFF_RESEARCH_CAPTURE")
        if key in CN:
            if q["provider_symbol"]!=CN[key] or stamp(q["quote_at"])<close or stamp(q["quote_at"])>observed:
                raise ValueError("CN_QUOTE_SESSION_MISMATCH")
            close_evidence="dated_post_close_index_quote"
            # Cross-source conflict already removed in normalization.
            corroboration="second_provider_consistent" if entry.get("alternate") else "single_provider"
        else:
            if q["provider_symbol"]!=YAHOO[key][0]:
                raise ValueError("SYMBOL_MISMATCH")
            bt=stamp(q["bar_start_at"])
            if bt>observed or bt>cutoff:
                raise ValueError("FUTURE_BAR")
            # Yahoo metadata time/price is corroboration from the SAME provider
            # and must not be called independently verified settlement.
            mt=q.get("provider_market_time_raw")
            mp=q.get("provider_market_price_raw")
            if type(mt) not in (int,float) or not math.isfinite(mt):
                reasons.append("PROVIDER_MARKET_TIME_MISSING")
            else:
                actual=dt.datetime.fromtimestamp(mt,UTC)
                if actual>observed or actual>cutoff:
                    raise ValueError("FUTURE_MARKET_TIME")
                if actual.astimezone(ZoneInfo(ZONES[reference["calendar"]])).date().isoformat()!=q["trade_date"]:
                    reasons.append("PROVIDER_MARKET_DATE_MISMATCH")
                # A supplier last quote at the core session's end or closing
                # auction qualifies for consideration, not official close proof.
                if key not in FUTURES and actual<close:
                    reasons.append("PROVIDER_QUOTE_BEFORE_SESSION_CLOSE")
            try:
                if abs(positive(mp)/price-1)>0.0005:
                    reasons.append("SAME_PROVIDER_CLOSE_PRICE_CONFLICT")
            except ValueError:
                reasons.append("PROVIDER_MARKET_PRICE_MISSING")
            close_evidence="supplier_daily_bar_close_not_official_settlement"
            corroboration="same_provider_metadata_only"
        if key in FUTURES:
            reasons.extend(["PRODUCT_SPECIFIC_SESSION_NOT_VERIFIED","CONTRACT_MAPPING_AND_CLOSE_SEMANTICS_NOT_VERIFIED"])
        if key=="hstech":
            if q.get("provider_currency") is None:
                reasons.append("PROVIDER_CURRENCY_ABSENT_INDEX_POINTS_ONLY")
            reasons.append("HSTECH_INDEPENDENT_CLOSE_CONFIRMATION_REQUIRED")
        # This gate measures narrow mechanical evidence, never grants production.
        change=q.get("change_pct") if key in CN else None
        prior=q.get("prior_bar")
        if key not in CN and key not in FUTURES and prior and prior.get("provider_local_date")==reference["prior_trade_date"]:
            change=(price/positive(prior["close"])-1)*100
        return {"state":"SESSION_DATE_MATCH","session":reference,"price":price,
                "change_pct_candidate":change,"close_evidence":close_evidence,
                "corroboration":corroboration,"blockers":reasons,
                "production_verified":False}
    except (ValueError,KeyError,TypeError,OverflowError) as exc:
        return {"state":"REJECTED","session":reference,"blockers":[str(exc)[:160]],"production_verified":False}

def assess(snapshot):
    if snapshot.get("mode")!="RESEARCH_ONLY" or snapshot.get("publication_gate")!="BLOCKED_RESEARCH_ONLY":
        raise ValueError("RESEARCH_SNAPSHOT_REQUIRED")
    cutoff=stamp(snapshot["cutoff_at"])
    result={}
    for key in YAHOO:
        try:
            reference=session_reference(key,cutoff)
            result[key]=validate_one(key,snapshot["market_candidates"].get(key,{}),reference,cutoff)
        except (ValueError,KeyError,ImportError,TypeError) as exc:
            result[key]={"state":"CALENDAR_UNAVAILABLE","blockers":[type(exc).__name__+":"+str(exc)[:120]],"production_verified":False}
    return {"mode":"RESEARCH_ONLY","cutoff_at":cutoff.isoformat(),"calendar_version":CALENDAR_VERSION,
            "market_checks":result,"date_matches":sum(x["state"]=="SESSION_DATE_MATCH" for x in result.values()),
            "index_dates_matched":sum(x["state"]=="SESSION_DATE_MATCH" for k,x in result.items() if k not in FUTURES),
            "futures_proxy_dates_matched":sum(x["state"]=="SESSION_DATE_MATCH" for k,x in result.items() if k in FUTURES),
            "verified_market_count":0,"production_ready":False,"publication_gate":"BLOCKED_RESEARCH_ONLY"}

def self_test():
    import copy
    # Independent calendar behavior, not a data fixture pretending to be live.
    sunday=stamp("2026-12-06T07:45:00+08:00")
    for key in YAHOO:
        ref=session_reference(key,sunday)
        assert ref["expected_trade_date"]=="2026-12-04",(key,ref)
    assert session_reference("sse",stamp("2026-12-07T07:45:00+08:00"))["expected_trade_date"]=="2026-12-04"
    assert session_reference("sse",stamp("2026-12-07T19:45:00+08:00"))["expected_trade_date"]=="2026-12-07"
    assert session_reference("sp500",stamp("2026-12-07T19:45:00+08:00"))["expected_trade_date"]=="2026-12-04"
    assert session_reference("sp500",stamp("2026-11-27T07:45:00+08:00"))["expected_trade_date"]=="2026-11-25"
    assert session_reference("sp500",stamp("2026-11-28T07:45:00+08:00"))["expected_trade_date"]=="2026-11-27"
    assert session_reference("hsi",stamp("2026-12-26T07:45:00+08:00"))["expected_trade_date"]=="2026-12-24"
    ref=session_reference("sse",sunday)
    entry={"status":"CANDIDATE_ONLY","selected":{"market_id":"sse","provider_symbol":"sh000001","unit":"points","trade_date":"2026-12-04","quote_at":"2026-12-04T15:30:00+08:00","observed_at":"2026-12-06T07:40:00+08:00","price":3600,"change_pct":None}}
    assert validate_one("sse",entry,ref,sunday)["state"]=="SESSION_DATE_MATCH"
    for field,value in (("trade_date","2026-12-03"),("price",0),("unit","USD"),("observed_at","2026-12-06T07:46:00+08:00"),("quote_at","2026-12-04T14:30:00+08:00")):
        bad=copy.deepcopy(entry);bad["selected"][field]=value
        assert validate_one("sse",bad,ref,sunday)["state"]=="REJECTED",field
    assert validate_one("sse",{},ref,sunday)["state"]=="MISSING"
    print("Independent calendar and source-boundary regression checks passed (weekend, market-specific sessions, holidays, stale/future/invalid data)")

def main():
    p=argparse.ArgumentParser()
    p.add_argument("--self-test",action="store_true")
    p.add_argument("--snapshot",type=Path)
    p.add_argument("--output",type=Path,default=Path("global_digest_session_review.json"))
    a=p.parse_args()
    if a.self_test: self_test();return
    if not a.snapshot: p.error("--snapshot required")
    out=assess(json.loads(a.snapshot.read_text(encoding="utf-8")))
    a.output.write_text(json.dumps(out,ensure_ascii=False,indent=2,allow_nan=False),encoding="utf-8")
    print(json.dumps({k:out[k] for k in ("date_matches","index_dates_matched","futures_proxy_dates_matched","verified_market_count","publication_gate")}))
if __name__=="__main__":
    main()
