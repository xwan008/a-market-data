"""Independent market-session research gate.

The pinned calendar packages are independent of the quotation provider but
not live exchange bulletins. No production authorization is created here.
"""
from __future__ import annotations
import argparse
import datetime as dt
import importlib.metadata
import hashlib
import json
import math
from pathlib import Path
from zoneinfo import ZoneInfo

from global_digest_snapshot_research import stamp, FUTURES
from global_digest_source_probe import CN, YAHOO, positive, contract_identity, PUBLIC_COMMODITIES

CALENDARS={**dict.fromkeys(CN,"XSHG"),"hsi":"XHKG","hstech":"XHKG",
           "nikkei":"XTKS","kospi":"XKRX","sp500":"XNYS",
           "nasdaq_composite":"XNYS","dow":"XNYS",
           **dict.fromkeys(FUTURES,"CMES")}
ZONES={"XSHG":"Asia/Shanghai","XHKG":"Asia/Hong_Kong","XTKS":"Asia/Tokyo",
       "XKRX":"Asia/Seoul","XNYS":"America/New_York","CMES":"America/Chicago"}
CALENDAR_VERSION="4.13.1"
FUTURES_CALENDAR_VERSION="5.7.0"
PRODUCT_CALENDARS={"wti":"CMEGlobex_Crude"}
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
    if key in FUTURES:
        import pandas_market_calendars as pmc
        version=importlib.metadata.version("pandas-market-calendars")
        if version!=FUTURES_CALENDAR_VERSION:
            raise ValueError("PRODUCT_CALENDAR_VERSION_MISMATCH")
        local=cutoff.astimezone(ZoneInfo("America/Chicago")).date()
        # Calendar package data is not a live exchange notice. Use only
        # currently researched 2026 calendar vintage; later years need review.
        if local.year!=2026:
            raise ValueError("PRODUCT_CALENDAR_YEAR_NOT_REVIEWED")
        name=PRODUCT_CALENDARS[key]
        c=pmc.get_calendar(name)
        schedule=c.schedule(start_date=local-dt.timedelta(days=30),end_date=local)
        completed=schedule[schedule["market_close"]<=pd.Timestamp(cutoff-BUFFER)]
        if len(completed)<2:
            raise ValueError("INSUFFICIENT_PRODUCT_CALENDAR_SESSIONS")
        session=completed.iloc[-1]
        return {"calendar":name,"calendar_version":version,"calendar_kind":"product_specific_library_calendar",
                "timezone":"America/Chicago","expected_trade_date":completed.index[-1].date().isoformat(),
                "prior_trade_date":completed.index[-2].date().isoformat(),
                "session_open_at":session["market_open"].isoformat(),"session_close_at":session["market_close"].isoformat(),
                "cutoff_at":cutoff.isoformat(),"official_notice_reviewed":False}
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
    return {"calendar":name,"calendar_version":version,"calendar_kind":"independent_library_calendar","timezone":ZONES[name],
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
            expected=YAHOO[key][0]
            if key in FUTURES:
                expected,month,exchange=contract_identity(key,q["provider_name"],observed)
                if q.get("contract_month")!=month or q.get("provider_exchange")!=exchange or q.get("continuous_alias")!=YAHOO[key][0] or q.get("contract_roll")!="NAMED_CONTRACT_SERIES":
                    raise ValueError("NAMED_CONTRACT_MISMATCH")
            if q["provider_symbol"]!=expected:
                raise ValueError("SYMBOL_MISMATCH")
            bt=stamp(q["bar_start_at"])
            if bt>observed or bt>cutoff:
                raise ValueError("FUTURE_BAR")
            # Yahoo metadata time/price is corroboration from the SAME provider
            # and must not be called independently verified settlement.
            mt=q.get("provider_market_time_raw")
            mp=q.get("provider_market_price_raw")
            later=q.get("later_bar_dates",[])
            historical=bool(later)
            if historical:
                # A newer bar must be strictly after the selected completed
                # date. A current quote is not comparable to its older close.
                if any(d<=q["trade_date"] for d in later) or later[-1]!=q.get("provider_latest_bar_date"):
                    raise ValueError("LATER_BAR_SEQUENCE_INVALID")
                if type(mt) not in (int,float) or not math.isfinite(mt):
                    reasons.append("PROVIDER_MARKET_TIME_MISSING")
                else:
                    actual=dt.datetime.fromtimestamp(mt,UTC)
                    if actual>observed or actual>cutoff:
                        raise ValueError("FUTURE_MARKET_TIME")
                    if actual<=close or actual.astimezone(ZoneInfo(q["provider_timezone"])).date().isoformat()<later[-1]:
                        reasons.append("NEWER_SESSION_METADATA_INCONSISTENT")
                # Explicitly retain the weaker historical evidence; do not
                # claim the latest marketPrice corroborates the prior close.
                corroboration="completed_historical_bar_not_latest_quote"
            else:
                if type(mt) not in (int,float) or not math.isfinite(mt):
                    reasons.append("PROVIDER_MARKET_TIME_MISSING")
                else:
                    actual=dt.datetime.fromtimestamp(mt,UTC)
                    if actual>observed or actual>cutoff:
                        raise ValueError("FUTURE_MARKET_TIME")
                    if actual.astimezone(ZoneInfo(reference["timezone"])).date().isoformat()!=q["trade_date"]:
                        reasons.append("PROVIDER_MARKET_DATE_MISMATCH")
                    if key not in FUTURES and actual<close:
                        reasons.append("PROVIDER_QUOTE_BEFORE_SESSION_CLOSE")
                try:
                    if abs(positive(mp)/price-1)>0.0005:
                        reasons.append("SAME_PROVIDER_CLOSE_PRICE_CONFLICT")
                except ValueError:
                    reasons.append("PROVIDER_MARKET_PRICE_MISSING")
                corroboration="same_provider_metadata_only"
            close_evidence="supplier_named_contract_daily_close_not_official_settlement" if key in FUTURES else "supplier_daily_bar_close_not_official_settlement"
        hstech_change=None
        if key in FUTURES and reference.get("calendar_kind")!="product_specific_library_calendar":
            reasons.append("PRODUCT_SPECIFIC_SESSION_NOT_VERIFIED")
        if key=="hstech":
            good=[]
            for ref in entry.get("independent_close",[]):
                if ref.get("market_id")!="hstech" or ref.get("unit")!="points" or ref.get("trade_date")!=q["trade_date"] or stamp(ref["observed_at"])>cutoff:
                    continue
                if abs(positive(ref["price"])/price-1)>0.0005:
                    reasons.append("HSTECH_INDEPENDENT_PRICE_CONFLICT")
                    continue
                if ref.get("quote_at") and not close<=stamp(ref["quote_at"])<=cutoff:
                    continue
                good.append(ref)
            if not good:
                reasons.append("HSTECH_INDEPENDENT_CLOSE_CONFIRMATION_REQUIRED")
            else:
                corroboration="independent_index_close_confirmed"
                hstech_change=good[0].get("change_pct")
        # This gate measures narrow mechanical evidence, never grants production.
        change=q.get("change_pct") if key in CN else None
        prior=q.get("prior_bar")
        if key not in CN and prior and prior.get("provider_local_date")==reference["prior_trade_date"]:
            change=(price/positive(prior["close"])-1)*100
        if hstech_change is not None: change=hstech_change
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
        if key in PUBLIC_COMMODITIES:
            entry=snapshot["market_candidates"].get(key,{})
            result[key]={"state":"MODEL_REVIEW_REQUIRED" if entry.get("status")=="CANDIDATE_ONLY" else "MISSING",
                         "blockers":["VERIFY_ACTUAL_SPOT_OR_LME_DAILY_REFERENCE_AND_LATEST_TRADING_DATE"],"production_verified":False}
            continue
        try:
            reference=session_reference(key,cutoff)
            result[key]=validate_one(key,snapshot["market_candidates"].get(key,{}),reference,cutoff)
        except (ValueError,KeyError,ImportError,TypeError) as exc:
            result[key]={"state":"CALENDAR_UNAVAILABLE","blockers":[type(exc).__name__+":"+str(exc)[:120]],"production_verified":False}
    return {"mode":"RESEARCH_ONLY","cutoff_at":cutoff.isoformat(),"calendar_version":CALENDAR_VERSION,
            "market_checks":result,"date_matches":sum(x["state"]=="SESSION_DATE_MATCH" for x in result.values()),
            "index_dates_matched":sum(x["state"]=="SESSION_DATE_MATCH" for k,x in result.items() if k not in FUTURES and k not in PUBLIC_COMMODITIES),
            "futures_product_dates_matched":sum(x["state"]=="SESSION_DATE_MATCH" for k,x in result.items() if k in FUTURES),
            "mechanical_checks_clear":sum(x["state"]=="SESSION_DATE_MATCH" and not x.get("blockers") for x in result.values()),
            "verified_market_count":0,"production_ready":False,"publication_gate":"BLOCKED_RESEARCH_ONLY"}

def self_test():
    import copy
    # Independent calendar behavior, not a data fixture pretending to be live.
    sunday=stamp("2026-12-06T07:45:00+08:00")
    for key in YAHOO:
        if key in PUBLIC_COMMODITIES: continue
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

    # Weekday evening: the next commodity session can be open, while its
    # latest completed close is still Friday. Latest live price is not used.
    evening=stamp("2026-12-07T19:45:00+08:00")
    gref=session_reference("wti",evening)
    assert gref["expected_trade_date"]=="2026-12-04"
    g={"status":"CANDIDATE_ONLY","selected":{"market_id":"wti","unit":YAHOO["wti"][4],"provider_symbol":"CLF27.NYM","provider_name":"Crude Oil Jan 27","provider_exchange":"NYM","continuous_alias":"CL=F","contract_month":"2027-01","contract_roll":"NAMED_CONTRACT_SERIES","trade_date":"2026-12-04","bar_start_at":"2026-12-04T05:00:00+00:00","observed_at":"2026-12-07T19:40:00+08:00","price":100,"prior_bar":{"provider_local_date":"2026-12-03","close":99},"later_bar_dates":["2026-12-07"],"provider_latest_bar_date":"2026-12-07","provider_timezone":"America/New_York","provider_market_time_raw":stamp("2026-12-07T19:39:00+08:00").timestamp(),"provider_market_price_raw":110}}
    reviewed=validate_one("wti",g,gref,evening)
    assert reviewed["state"]=="SESSION_DATE_MATCH" and not reviewed["blockers"]
    assert reviewed["price"]==100 and reviewed["corroboration"]=="completed_historical_bar_not_latest_quote"
    bad=copy.deepcopy(g);bad["selected"]["trade_date"]="2026-12-07"
    assert validate_one("wti",bad,gref,evening)["state"]=="REJECTED"
    bad=copy.deepcopy(g);bad["selected"]["provider_market_time_raw"]=stamp("2026-12-07T19:46:00+08:00").timestamp()
    assert validate_one("wti",bad,gref,evening)["state"]=="REJECTED"
    print("Weekday evening named-contract historical-close checks passed")


def main():
    p=argparse.ArgumentParser()
    p.add_argument("--self-test",action="store_true")
    p.add_argument("--snapshot",type=Path)
    p.add_argument("--output",type=Path,default=Path("global_digest_session_review.json"))
    a=p.parse_args()
    if a.self_test: self_test();return
    if not a.snapshot: p.error("--snapshot required")
    raw=a.snapshot.read_bytes()
    out=assess(json.loads(raw))
    out["input_snapshot_sha256"]=hashlib.sha256(raw).hexdigest()
    a.output.write_text(json.dumps(out,ensure_ascii=False,indent=2,allow_nan=False),encoding="utf-8")
    print(json.dumps({k:out[k] for k in ("date_matches","index_dates_matched","futures_product_dates_matched","mechanical_checks_clear","verified_market_count","publication_gate")}))
if __name__=="__main__":
    main()
