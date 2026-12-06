"""Normalize collected evidence without granting publication eligibility.

Research-only: does not infer exchange trading days from weekdays. A verified
session manifest and independent price/contract checks are required before
production. Live captures after a historical cutoff must never be backfilled.
"""
from __future__ import annotations
import argparse
import datetime as dt
import json
import math
from pathlib import Path
from zoneinfo import ZoneInfo
from global_digest_source_probe import CN, YAHOO, positive

UTC=dt.timezone.utc
BJ=ZoneInfo("Asia/Shanghai")
FUTURES={"gold","silver","copper","brent"}

def stamp(x):
    v=dt.datetime.fromisoformat(x)
    if v.tzinfo is None:
        raise ValueError("NAIVE_TIME")
    return v

def normalize(probe, cutoff, expected_dates=None):
    if probe.get("mode")!="RESEARCH_ONLY" or probe.get("schema_version") not in (2,3):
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
                "observed_at":r["finished_at"],"source":r["source"],
                "quote_type":"supplier_latest_quote_candidate"}

    def bar_candidate(key):
        r=source("yahoo_"+key)
        if not r:
            return None
        q=r["data"]
        sym,kind,_,currency,unit=YAHOO[key]
        if (q["provider_symbol"],q["instrument_type"],q["expected_unit"])!=(sym,kind,unit):
            raise ValueError("BAR_IDENTITY_OR_UNIT")
        if key=="hstech":
            if q["provider_currency"] not in (None,"HKD") or q["provider_name"]!="Hang Seng TECH Index" or q["provider_timezone"]!="Asia/Hong_Kong":
                raise ValueError("HSTECH_IDENTITY_OR_UNIT")
        elif q["provider_currency"]!=currency:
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
        last=bars[-1]
        if stamp(last["bar_start_at"])>cutoff:
            raise ValueError("FUTURE_BAR")
        price=positive(last["close"])
        # Adjacent bars need not be adjacent exchange sessions. Contract rolls
        # also make cross-bar futures comparisons unsafe; omit percentage.
        return {"market_id":key,"provider":"yahoo","provider_symbol":sym,
                "provider_name":q["provider_name"],"provider_currency":q["provider_currency"],"reference_currency":currency,"price":price,"change_pct":None,
                "unit":unit,"trade_date":last["provider_local_date"],
                "bar_start_at":last["bar_start_at"],"observed_at":r["finished_at"],
                "source":r["source"],"quote_type":"supplier_daily_bar_close_candidate",
                "contract_roll":"UNVERIFIED" if key in FUTURES else None,
                "prior_bar":bars[-2] if len(bars)>1 else None}

    markets={}
    for key in YAHOO:
        errors=[]
        candidates=[]
        for name in (["cn_tencent_batch","cn_sina_batch"] if key in CN else ["yahoo"]):
            try:
                c=cn_candidate(key,name) if key in CN else bar_candidate(key)
                if c:
                    candidates.append(c)
            except (ValueError,KeyError,TypeError) as e:
                errors.append({"provider":name,"reason":str(e)[:100]})
        # Compare both valid A-share sources, but don't average conflicting data.
        # 0.05% is an exploratory precision tolerance, not a validated threshold.
        if len(candidates)==2:
            a,b=candidates
            if a["trade_date"]!=b["trade_date"] or abs(a["price"]/b["price"]-1)>0.0005:
                errors.append({"reason":"CROSS_SOURCE_CONFLICT"})
                candidates=[]
        if expected_dates.get(key):
            candidates=[c for c in candidates if c["trade_date"]==expected_dates[key]]
            if not candidates:
                errors.append({"reason":"EXPECTED_DATE_MISSING_OR_MISMATCH"})
        if not candidates:
            markets[key]={"status":"MISSING_OR_CONFLICT","errors":errors}
            continue
        chosen=candidates[0]
        reasons=["SESSION_CALENDAR_UNVERIFIED","QUOTE_CLOSE_SEMANTICS_UNVERIFIED"]
        if key in FUTURES:
            reasons.append("CONTRACT_UNIT_AND_ROLL_UNVERIFIED")
        if key=="hstech" and chosen.get("provider_currency") is None:
            reasons.append("PROVIDER_CURRENCY_ABSENT_INDEX_POINTS_ONLY")
        if stamp(chosen["observed_at"])>cutoff:
            reasons.append("OBSERVED_AFTER_CUTOFF")
        if not expected_dates.get(key):
            reasons.append("EXPECTED_TRADE_DATE_NOT_PROVIDED")
        markets[key]={"status":"CANDIDATE_ONLY","selected":chosen,
                      "alternate":candidates[1:],"blockers":reasons,"errors":errors}
    hot=source("hot_aggregate")
    hot_candidates=None
    if hot:
        data=hot["data"]
        hot_candidates={"observed_at":hot["finished_at"],"source":hot["source"],
                        "counts":data["counts"],"items":data.get("items",data.get("sample",{})),
                        "full_capture":"items" in data,
                        "status":"DISCOVERY_ONLY","publisher_update_verified":False,
                        "observed_by_cutoff":stamp(hot["finished_at"])<=cutoff,
                        "discussion_verified":False}
    calendar_sources=[{"name":k,"status":v["status"],"observed_at":v["finished_at"],
                       "data":v.get("data"),"errors":v.get("errors",[])}
                      for k,v in rows.items() if k.startswith(("bls_","nbs_"))]
    count=sum(x["status"]=="CANDIDATE_ONLY" for x in markets.values())
    return {"schema_version":1,"mode":"RESEARCH_ONLY","production_ready":False,
            "cutoff_at":cutoff.isoformat(),"probe_started_at":started.isoformat(),
            "probe_finished_at":finished.isoformat(),"market_candidates":markets,
            "candidate_count":count,"required_count":len(YAHOO),
            "verified_market_count":0,
            "missing_markets":[k for k,v in markets.items() if v["status"]!="CANDIDATE_ONLY"],
            "domestic_hotlist_candidates":hot_candidates,"calendar_sources":calendar_sources,
            "source_attempts":[{"name":v["name"],"status":v["status"],"source":v["source"],
                                "started_at":v["started_at"],"finished_at":v["finished_at"],
                                "errors":v.get("errors",v.get("prior_errors",[]))} for v in rows.values()],
            "publication_gate":"BLOCKED_RESEARCH_ONLY",
            "remaining":["market_session_calendars","HSTECH_identity_or_fallback",
                         "futures_contract_and_close_semantics","international_hotlists",
                         "china_and_international_calendar_normalization",
                         "macro_and_technology_scan","model_evidence_review"]}

def self_test():
    import copy
    start="2026-12-06T00:00:00+00:00"; finish="2026-12-06T00:01:00+00:00"
    sample={"schema_version":3,"mode":"RESEARCH_ONLY","started_at":start,"finished_at":finish,"results":[]}
    def add(name,price,date="2026-12-04"):
        sample["results"].append({"name":name,"source":name,"status":"PROBE_OK","started_at":start,"finished_at":finish,
            "data":{"candidates":{"sse":{"provider_symbol":"sh000001","provider_name":"上证指数","unit":"points","quote_at":date+"T15:00:00+08:00","price":price,"prev_close":100}}}})
    add("cn_tencent_batch",99); add("cn_sina_batch",99.001)
    result=normalize(sample,stamp(finish),{"sse":"2026-12-04"})
    assert result["candidate_count"]==1 and result["verified_market_count"]==0
    assert result["market_candidates"]["sse"]["selected"]["provider"]=="cn_tencent_batch"
    assert len(result["market_candidates"]["sse"]["alternate"])==1
    assert result["publication_gate"]=="BLOCKED_RESEARCH_ONLY"
    assert normalize(sample,stamp(finish),{"sse":"2026-12-03"})["candidate_count"]==0
    conflict=copy.deepcopy(sample); conflict["results"][1]["data"]["candidates"]["sse"]["price"]=101
    assert normalize(conflict,stamp(finish))["candidate_count"]==0
    missing=copy.deepcopy(sample); missing["results"]=missing["results"][1:]
    assert normalize(missing,stamp(finish))["market_candidates"]["sse"]["selected"]["provider"]=="cn_sina_batch"
    early=normalize(sample,stamp("2026-12-05T00:00:00+00:00"))
    assert "OBSERVED_AFTER_CUTOFF" in early["market_candidates"]["sse"]["blockers"]
    assert normalize(sample,stamp("2026-12-04T00:00:00+00:00"))["candidate_count"]==0
    print("9 snapshot research assertions passed")

def main():
    p=argparse.ArgumentParser()
    p.add_argument("--probe",type=Path)
    p.add_argument("--cutoff")
    p.add_argument("--expected-dates",type=Path)
    p.add_argument("--output",type=Path,default=Path("global_digest_snapshot_research.json"))
    p.add_argument("--self-test",action="store_true")
    a=p.parse_args()
    if a.self_test:
        self_test()
        return
    if not a.probe:
        p.error("--probe required")
    raw=json.loads(a.probe.read_text(encoding="utf-8"))
    cutoff=stamp(a.cutoff or raw["finished_at"])
    expected=json.loads(a.expected_dates.read_text(encoding="utf-8")) if a.expected_dates else None
    snapshot=normalize(raw,cutoff,expected)
    a.output.write_text(json.dumps(snapshot,ensure_ascii=False,indent=2,allow_nan=False),encoding="utf-8")
    print(json.dumps({k:snapshot[k] for k in ("mode","candidate_count","required_count","verified_market_count","missing_markets","publication_gate")},ensure_ascii=False))
if __name__=="__main__":
    main()
