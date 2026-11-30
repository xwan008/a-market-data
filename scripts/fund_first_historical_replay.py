"""Historical full-universe fund-first replay, research only. No publication."""
import argparse
import json
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import urlencode
from statistics import mean
import time

import fund_first_top5_shadow as shadow
import fund_first_tencent_quote_shadow as quotes
import freeze_trend_buy_fund_flow as flow
import trend_buy_prescreen_core as pre

# Actual completed signal and outcome sessions in the fixed archive.
SESSIONS = ["2026-11-16","2026-11-17","2026-11-18","2026-11-19","2026-11-20","2026-11-23","2026-11-24","2026-11-25","2026-11-26","2026-11-27","2026-11-30"]


def tencent_history(code, days):
    url = flow.QQ+"?"+urlencode({"code":flow.symbol(code),"type":"historyFundFlow","klineNeedDay":days})
    obj = json.loads(flow.get(url,"https://gu.qq.com/"))
    flow.require(obj.get("code")==0,"HISTORY_RESPONSE")
    data=(obj.get("data") or {}).get("historyFundFlow")
    flow.require(isinstance(data,dict),"HISTORY_PAYLOAD")
    if data.get("stockCode") is not None:
        flow.require(data["stockCode"]==flow.symbol(code),"HISTORY_IDENTITY")
    raw=data.get("oneDayKlineList") or []
    returned=[r["date"] for r in raw]
    flow.require(returned and returned==sorted(set(returned)),"HISTORY_EMPTY_OR_UNSORTED")
    return url, raw


def probe(code):
    results={}
    for n in (20,25,30,60):
        try:
            _, rows=tencent_history(code,n)
            results[str(n)]={"status":"OK","count":len(rows),"first":rows[0]["date"],"last":rows[-1]["date"]}
        except Exception as exc:
            results[str(n)]={"status":"FAILED","error":str(exc)[:350]}
    print("TENCENT_RANGE_PROBE",json.dumps({"code":code,"results":results},ensure_ascii=False),flush=True)
    valid=[int(n) for n,v in results.items() if v["status"]=="OK"]
    return max(valid,key=lambda n:(results[str(n)]["count"],-n)) if valid else None


def historical_funds(code, dates, frozen_price, archived, days):
    # Recovered later from the same vendor, not a point-in-time snapshot for non-A names.
    url, raw = tencent_history(code, days)
    returned=[r["date"] for r in raw]
    mapping={r["date"]:r for r in raw if r["date"] in dates}
    frozen={r["date"]:r for r in archived.get("daily",[])}
    missing=sorted(set(dates)-set(mapping)-set(frozen))
    if missing:
        raise ValueError("HISTORY_COVERAGE:missing="+str(missing)+";returned="+str(returned))
    q=quotes.parse_tencent(flow.get(quotes.tencent_url(code,dates),"https://gu.qq.com/"),code,dates)
    flow.require(abs(q[dates[-1]]["close"]-frozen_price)<.005,"HISTORY_SIGNAL_PRICE_CONFLICT")
    rows=[]
    for d in dates:
        r=mapping.get(d)
        old=frozen.get(d)
        if r:
            flow.require(abs(flow.numeric(r["price"])-q[d]["close"])<.005,"HISTORY_PRICE_CONFLICT:"+d)
            net=flow.numeric(r["mainNetIn"])
        else:
            flow.require(old is not None,"HISTORY_MISSING")
            net=old["main_net_cny"]
        amount=q[d]["amount"]
        if old:
            flow.require(abs(net-old["main_net_cny"])<=2,"HISTORICAL_FROZEN_NET_REVISION:"+d)
            flow.require(abs(amount/old["amount_cny"]-1)<=.001,"HISTORICAL_FROZEN_AMOUNT_CONFLICT:"+d)
            # Preserve original observed data when available.
            amount=old["amount_cny"]
            net=old["main_net_cny"]
        flow.require(amount>0 and abs(net)<=amount,"HISTORY_AMOUNT_INVALID")
        rows.append({"date":d,"main_net_cny":net,"amount_cny":amount})
    return {"code":code,"provider":"tencent","daily":rows,"windows":flow.metrics(rows),
            "recovered_sessions":sum(d not in frozen for d in dates),
            "archive_overlap_sessions":len(set(frozen)&set(mapping)&set(dates)),
            "sources":[url,quotes.tencent_url(code,dates)]}


def eastmoney_historical(code, dates, frozen_price):
    secid=("1." if flow.symbol(code).startswith("sh") else "0.")+code
    url=flow.EM+"?"+urlencode({"secid":secid,"fields1":"f1,f2,f3,f7",
         "fields2":"f51,f52,f53,f54,f55,f56,f57,f58,f59,f60,f61,f62,f63",
         "lmt":120,"klt":101,"ut":"b2884a393a59ad64002292a3e90d46a5"})
    obj=json.loads(flow.get(url,"https://data.eastmoney.com/"))
    flow.require(obj.get("rc")==0,"EM_HIST_RESPONSE")
    data=obj.get("data") or {}
    flow.require(data.get("code")==code and data.get("market")==int(secid[0]),"EM_HIST_IDENTITY")
    raw=[r.split(",") for r in data.get("klines") or []]
    returned=[r[0] for r in raw]
    flow.require(returned and returned==sorted(set(returned)),"EM_HIST_EMPTY_OR_UNSORTED")
    mapping={r[0]:r for r in raw if r[0] in dates}
    flow.require(set(mapping)==set(dates),"EM_HIST_COVERAGE:missing="+str(sorted(set(dates)-set(mapping)))+";available="+str([returned[0],returned[-1]]))
    q=quotes.parse_tencent(flow.get(quotes.tencent_url(code,dates),"https://gu.qq.com/"),code,dates)
    flow.require(abs(q[dates[-1]]["close"]-frozen_price)<.005,"EM_HIST_SIGNAL_PRICE")
    rows=[]
    for d in dates:
        net,small,mid,big,xl,pct,sp,mp,bp,xp,close,change=map(flow.numeric,mapping[d][1:])
        amount=q[d]["amount"]
        flow.require(amount>0 and abs(net)<=amount and abs(net-big-xl)<=1
            and abs(net+small+mid)<=max(64,amount*1e-7)
            and abs(pct-net/amount*100)<=.0051 and abs(close-q[d]["close"])<.005,
            "EM_HIST_FUND_OR_QUOTE_CONFLICT:"+d)
        rows.append({"date":d,"main_net_cny":net,"amount_cny":amount})
    return {"code":code,"provider":"eastmoney","daily":rows,"windows":flow.metrics(rows),
            "recovered_sessions":len(rows),"archive_overlap_sessions":0,
            "sources":[url,quotes.tencent_url(code,dates)]}


def evaluate(entries, comparison, outcome_root, day):
    # Outcomes only read after A/B/C are fixed; never passed to selector.
    expected=SESSIONS[SESSIONS.index(day)+1:][:5]
    dates=[day]+expected
    cache={}
    controls={}
    for e in entries:
        code=e["code"]
        h=pre.history_for(outcome_root,code,cache).get("history") or []
        controls[code]={r["date"]:r["close"] for r in h
                        if r["date"] in dates and pre.positive(r.get("close"))}

    def one(e):
        code=e["code"]
        raw=quotes.parse_tencent(flow.get(quotes.tencent_url(code,dates),"https://gu.qq.com/"),code,dates)
        flow.require(abs(raw[day]["close"]-e["asof_price"])<.005,
                     "RAW_OUTCOME_SIGNAL_PRICE_CONFLICT:"+code)
        by=controls[code]
        gaps={d:{"archive_close":by.get(d),"raw_close":raw[d]["close"]}
              for d in dates if d not in by or abs(by[d]-raw[d]["close"])>=.005}
        independent=None
        if gaps:
            em=quotes.eastmoney_quotes(code,dates)
            independent=quotes.compare_rows(raw,em)
            flow.require(independent["status"]=="VERIFIED" and independent["days"]==len(dates)
                         and independent["max_close_gap"] is not None,
                         "INDEPENDENT_RAW_OUTCOME_CONFLICT:"+code+":"+str(independent))
        # Raw price return, excluding dividend/distribution adjustment.
        seq=[raw[d]["close"]/raw[day]["close"]-1 for d in expected]
        diagnostic={"archive_mismatch":gaps,"independent_control":independent,
                    "source":quotes.tencent_url(code,dates)}
        return code,seq,diagnostic
    out={}
    diagnostic={}
    with ThreadPoolExecutor(max_workers=3) as ex:
        for code,seq,info in ex.map(one,entries):
            out[code]=seq
            diagnostic[code]=info
    result={}
    for n in (1,3,5):
        if len(expected)<n:
            result[str(n)]={"status":"NOT_MATURE"}
            continue
        ret={c:100*seq[n-1] for c,seq in out.items()}
        bench=mean(ret.values())
        best=max(ret.values())
        def mdd(c):
            path=[1]+[1+x for x in out[c][:n]]
            peak=1
            worst=0
            for p in path:
                peak=max(p,peak)
                worst=min(worst,p/peak-1)
            return 100*worst
        result[str(n)]={"status":"OBSERVED","peer_mean_pct":bench,
            "schemes":{k:{"mean_pct":mean(ret[c] for c in comparison[k]),
                "alpha_pp":mean(ret[c] for c in comparison[k])-bench,
                "best_peer_covered":any(abs(ret[c]-best)<1e-9 for c in comparison[k]),
                "mean_stock_close_mdd_pct":mean(mdd(c) for c in comparison[k])}
                for k in ("A","B","C")},
            "peer_returns_pct":ret}
    result["price_validation"]={"basis":"UNADJUSTED_CLOSE_TO_CLOSE_EX_DIVIDENDS",
        "peer_count":len(entries),"archive_mismatch_count":sum(bool(x["archive_mismatch"]) for x in diagnostic.values()),
        "independently_verified_mismatch_count":sum(x["independent_control"] is not None for x in diagnostic.values()),
        "mismatches":{c:v for c,v in diagnostic.items() if v["archive_mismatch"]}}
    return result


def main():
    p=argparse.ArgumentParser()
    p.add_argument("--outcome-root",required=True,type=Path)
    p.add_argument("--output",required=True,type=Path)
    a=p.parse_args()
    root=shadow.ROOT
    if root==a.output.resolve() or root in a.output.resolve().parents:
        raise ValueError("RESEARCH_OUTPUT_MUST_BE_OUTSIDE_ASOF_REPO")
    baseline,captured,roster=shadow.full_scope(root)
    day=roster["trade_date"]
    flow.require(day in SESSIONS[:-1],"ASOF_DATE_NOT_IN_PILOT")
    original=flow.read(root/"research/trend_buy_candidates/latest.json")
    frozen={g["industry_code"]:g for g in (original.get("fund_flow") or {}).get("groups",[])}
    cache={}
    groups=[]
    start=time.monotonic()
    probe_code=roster["industries"][0]["selected_codes"][0]
    max_days=probe(probe_code)
    for g in baseline["industries"]:
        sector=g["industry_code"]
        es=captured[sector]
        old=frozen.get(sector,{})
        # Earlier Python intake predates frozen fund collection; recover uniformly
        # from the retrospective vendor, explicitly record absent archival controls.
        archived_stocks=old.get("stocks",{}) if old.get("status")=="VERIFIED" and old.get("provider")=="tencent" else {}
        dates_by={}
        for e in es:
            h=pre.history_for(root,e["code"],cache).get("history") or []
            dates=sorted({r["date"] for r in h if r["date"]<=day})[-20:]
            flow.require(len(dates)==20 and dates[-1]==day,"ASOF_SESSION_COVERAGE")
            dates_by[e["code"]]=dates
        attempts=[]
        stocks={}
        errors={}
        chosen=None
        for provider in ("tencent","eastmoney"):
            if provider=="tencent" and max_days is None:
                attempts.append({"provider":provider,"status":"NO_VALID_RANGE"})
                continue
            def job(e):
                c=e["code"]
                try:
                    if provider=="tencent":
                        stock=historical_funds(c,dates_by[c],e["asof_price"],archived_stocks.get(c,{}),max_days)
                    else:
                        stock=eastmoney_historical(c,dates_by[c],e["asof_price"])
                    return c,stock,None
                except Exception as exc:
                    return c,None,str(exc)[:650]
            with ThreadPoolExecutor(max_workers=3) as ex:
                results=list(ex.map(job,es))
            stocks={c:s for c,s,error in results if s is not None}
            errors={c:error for c,s,error in results if error}
            attempts.append({"provider":provider,"verified":len(stocks),"errors":errors})
            if not errors and len(stocks)==len(es):
                chosen=provider
                break
        if chosen is None:
            # No cross-source splicing. Preserve attempts; refuse incomplete comparison.
            stocks={}
        comparison=shadow.compare(es,stocks,g["selected_codes"])
        outcome={}
        if comparison["status"]=="OBSERVATION_ONLY":
            try:
                outcome=evaluate(es,comparison,a.outcome_root.resolve(),day)
            except Exception as exc:
                outcome={"status":"BLOCKED_OUTCOME","error":str(exc)}
        groups.append({"industry_code":sector,"industry_bucket":("DEFENSIVE_PROXY" if sector.startswith(("S48","S33")) else "TECH_PROXY" if sector.startswith("S27") or sector=="S730205" else "OTHER"),
                       "has_selection_choice":len(es)>5,"archived_fund_control_count":len(archived_stocks),
                       "eligible_count":len(es),"verified_count":len(stocks),
                       "errors":errors,"provider":chosen,"attempts":attempts,"comparison":comparison,"outcomes":outcome,
                       "funds":stocks})
    report={"trade_date":day,"mode":"RETROSPECTIVE_RECONSTRUCTION_NOT_POINT_IN_TIME_FUND_SNAPSHOT",
            "source":baseline["source"],"elapsed_seconds":time.monotonic()-start,
            "groups":groups}
    a.output.write_text(json.dumps(report,ensure_ascii=False,indent=2,allow_nan=False)+"\n")
    print("HISTORICAL_REPLAY",json.dumps({**report,"groups":[{k:v for k,v in g.items() if k!="funds"} for g in groups]},ensure_ascii=False),flush=True)
    return 0 if all(g["comparison"]["status"]=="OBSERVATION_ONLY" and g["outcomes"].get("1",{}).get("status")=="OBSERVED" for g in groups) else 2


if __name__=="__main__":
    raise SystemExit(main())
