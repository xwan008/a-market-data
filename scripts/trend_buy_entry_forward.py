"""Research-only prospective TOP1 price-band ledger. No trades or selection changes.

Read immutable, already published Git inputs; freeze before the verified next open;
score only the next completed session. Append-only evidence, never edit formal files.
"""
from __future__ import annotations
import argparse
from datetime import date, datetime, time
from hashlib import sha1
import json
import math
from pathlib import Path
import re
import subprocess
from statistics import mean
from zoneinfo import ZoneInfo

TZ = ZoneInfo("Asia/Shanghai")
LEDGER = Path("research/entry_forward_v1")
FORMAL = "research/trend_buy_formal_result.json"
HANDOFF = "research/trend_buy_handoff.json"
MIN_DAY = "2026-12-07"  # never replay the known historical cohort as prospective
VERSION = "ENTRY_FORWARD_V1"


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def pos(x):
    return type(x) in (int, float) and math.isfinite(x) and x > 0


def sha(raw):
    return sha1(("blob %d\0" % len(raw)).encode() + raw).hexdigest()


def read_git(commit, path):
    require(bool(re.fullmatch(r"[a-f0-9]{40}", commit)), "INVALID_SOURCE_COMMIT")
    raw = subprocess.check_output(["git", "show", f"{commit}:{path}"])
    return json.loads(raw), sha(raw)


def valid_ohlc(row):
    return (isinstance(row, dict) and
            all(pos(row.get(k)) for k in ("open", "high", "low", "close")) and
            row["low"] <= min(row["open"], row["close"]) <= max(row["open"], row["close"]) <= row["high"])


def zone(value):
    return value if isinstance(value, list) and len(value)==2 and all(map(pos,value)) and value[0]<=value[1] else None


def atr14(rows, day, close):
    # Match historical research: simple average of 14 true ranges, 15 completed bars.
    window=[r for r in rows if str(r.get("date",""))<=day][-15:]
    if (len(window)!=15 or window[-1].get("date")!=day
            or len({r.get("date") for r in window})!=15
            or [r["date"] for r in window]!=sorted(r["date"] for r in window)
            or not all(map(valid_ohlc,window)) or not pos(close)
            or abs(window[-1]["close"]-close)>0.001):
        return None
    value=mean(max(x["high"]-x["low"],abs(x["high"]-p["close"]),abs(x["low"]-p["close"]))
               for p,x in zip(window,window[1:]))
    return value if pos(value) else None


def scenarios(item):
    if item.get("status")=="READY":
        return [{"index":0,"mode":item.get("setup_type"),"zone":zone(item.get("entry_zone")),
                 "stop":item.get("invalidation_price"),"risk_zone":None,"kind":"FORMAL_CONDITIONAL"}]
    if item.get("status")!="WAIT":
        return []
    out=[]
    for i,s in enumerate((item.get("watch_reference") or {}).get("research_scenarios") or []):
        if s.get("verification")!="VERIFIED" or s.get("not_buy_order") is not True or s.get("mode") not in ("BREAKOUT","PULLBACK"):
            continue
        h=zone(s.get("hypothetical_entry_zone"))
        z=h or zone(s.get("observation_zone")) or ([s["anchor_price"]]*2 if pos(s.get("anchor_price")) else None)
        cap=zone(s.get("hypothetical_risk_feasible_zone"))
        out.append({"index":i,"mode":s["mode"],"zone":z,"kind":"RESEARCH_ONLY",
                    "anchor":s.get("anchor_price"),"stop":s.get("hypothetical_failure_price") if h else None,
                    "overhead":s.get("verified_overhead_price"),"risk_gate":s.get("hypothetical_risk_gate"),
                    "risk_zone":cap if h and cap and h[0]<=cap[0]<=cap[1]<=h[1] else None})
    return out


def write_once(path, payload):
    path.parent.mkdir(parents=True,exist_ok=True)
    # Exclusive create prevents later edits to the same prediction or outcome.
    with path.open("x",encoding="utf-8") as f:
        json.dump(payload,f,ensure_ascii=False,indent=2,allow_nan=False)
        f.write("\n")


def freeze(commit, root=LEDGER, now=None, calendar=None, read=read_git):
    from scripts.trend_buy_revision import next_exchange_session
    from scripts.trend_buy_handoff import validate_items
    now=(now or datetime.now(TZ)).astimezone(TZ)
    f,fs=read(commit,FORMAL)
    h,hs=read(commit,HANDOFF)
    day=f["trade_date"]
    if day<MIN_DAY:
        print("ENTRY_FORWARD_SKIP_PRE_FREEZE_DATE",day)
        return
    require(f.get("status")=="COMPLETE" and f.get("production_eligible") is True
            and f.get("selection_policy")=="MODEL_TOP1_V1_6_R1"
            and h.get("shadow") is False and h.get("trade_date")==day
            and h.get("source_run_id")==f.get("run_id") and h.get("source_formal_blob_sha")==fs,
            "FORMAL_PAIR_MISMATCH")
    validate_items(h)
    next_day=(calendar or next_exchange_session)(date.fromisoformat(day))
    require(next_day>date.fromisoformat(day),"INVALID_NEXT_SESSION")
    require(datetime.combine(date.fromisoformat(day),time(15),TZ)<=now<datetime.combine(next_day,time(9,30),TZ),
            "OUTSIDE_PROSPECTIVE_FREEZE_WINDOW")
    file=root/"frozen"/f"{day}-{hs}.json"
    if file.exists():
        print("ENTRY_FORWARD_ALREADY_FROZEN",file)
        return
    prov=f.get("fresh_mainline_provenance") or {}
    admission,admission_sha=read(commit,"research/trend_buy_candidates/latest.json")
    require(admission.get("trade_date")==day and prov.get("company_research_admission_sha")==admission_sha,
            "FROZEN_ADMISSION_MISMATCH")
    items={x["code"]:x for x in h["items"]}
    decisions=f.get("top1_decisions")
    require(isinstance(decisions,list),"MISSING_FORMAL_DECISIONS")
    require(set(items)=={x["top1_code"] for x in decisions if x.get("risk_status") in ("READY","WAIT")},"FORMAL_SCOPE_MISMATCH")
    rows=[]
    seen=set()
    for decision in decisions:
        code=decision.get("top1_code")
        if code is None:
            rows.append({"code":None,"industry":decision.get("industry_code"),"selection_status":decision.get("selection_status"),
                         "status":"NO_SELECTION_OR_INCOMPLETE","scenarios":[]})
            continue
        require(isinstance(code,str) and re.fullmatch(r"\d{6}",code) and code not in seen,"INVALID_OR_DUPLICATE_TOP1")
        seen.add(code)
        item=items.get(code) or decision.get("risk_result") or {}
        close=item.get("current_price")
        hist_sha=None
        basis=None
        atr=None
        reason=None
        try:
            shard,hist_sha=read(commit,f"data/history_shards/{code[:4]}.json")
            series=shard["stocks"][code]
            basis=series.get("history_basis")
            hist=series["history"]
            atr=atr14(hist,day,close)
            if atr is None: reason="ATR_OR_D_CLOSE_UNVERIFIED"
        except (KeyError,ValueError,TypeError,OSError,subprocess.CalledProcessError):
            reason="HISTORY_UNAVAILABLE"
        fixed=[close-.75*atr,close] if pos(close) and pos(atr) and close-.75*atr>0 else None
        rows.append({"code":code,"industry":decision.get("industry_code"),"status":decision.get("risk_status"),
                     "selection_status":decision.get("selection_status"),"market_state":item.get("market_state"),
                     "trend_state":item.get("trend_state"),"protection_state":item.get("protection_state"),
                     "close":close if pos(close) else None,"atr14":atr,"history_sha":hist_sha,"history_basis":basis,
                     "history_missing_reason":reason,"scenarios":scenarios(item),"fixed75":fixed,
                     "admid75":None,"admid75_status":"NOT_AVAILABLE_NOT_REPRODUCED"})
    write_once(file,{"version":VERSION,"research_only":True,"trade_date":day,"next_trade_date":next_day.isoformat(),
                     "frozen_at":now.isoformat(),"source_commit":commit,"formal_blob_sha":fs,"handoff_blob_sha":hs,
                     "run_id":f["run_id"],"admission_blob_sha":admission_sha,"code_version":read_git_blob_sha("scripts/trend_buy_entry_forward.py"),
                     "supersedes":f.get("manual_full_rerun") or f.get("preopen_recovery"),"rows":rows})
    print("ENTRY_FORWARD_FROZEN",day,len(rows),file)


def read_git_blob_sha(path):
    return subprocess.check_output(["git","rev-parse",f"HEAD:{path}"],text=True).strip()


def evaluate(z, mode, bar, atr, stop=None):
    if not zone(z) or mode not in ("PULLBACK","BREAKOUT") or not valid_ohlc(bar):
        return None
    lo,hi=z
    o,h,l,c=(bar[k] for k in ("open","high","low","close"))
    a,b=(l,o) if mode=="PULLBACK" else (o,h)
    hit=max(lo,a)<=min(hi,b)
    width=hi-lo
    target=b-a
    overlap=max(0,min(hi,b)-max(lo,a))
    return {"touch":hit,"day_touch":lo<=h and hi>=l,
            "recovery_proxy":hit and c>=hi and c>o,"close_below":hit and c<lo,
            "width_atr":width/atr if pos(atr) else None,"overlap_width":overlap,
            "precision":overlap/width if width else float(hit),"coverage":overlap/target if target else None,
            "iou":overlap/(width+target-overlap) if width and target else None,
            "stop_touched":l<=stop if pos(stop) else None,"zero_width":not width,"zero_target":not target}


def exact_outcome(commit, day, row, latest, latest_sha, read):
    code=row["code"]
    if latest.get("trade_date")==day:
        q=latest.get("stocks",{}).get(code,{})
        source=q.get("primary_source")
        bar={k:q.get(k) for k in ("open","high","low","prev_close","volume")}
        bar["close"]=q.get("price")
        valid=(source in ("sina","tencent") and q.get("source_dates",{}).get(source)==day
               and q.get("confidence") in ("high","medium"))
        blob=latest_sha
    else:
        try:
            shard,blob=read(commit,f"data/history_shards/{code[:4]}.json")
            history=shard["stocks"][code]["history"]
            matches=[r for r in history if r.get("date")==day]
            bar=matches[0] if len(matches)==1 else {}
            valid=(bar.get("basis")=="live_close" and bar.get("source") in ("sina","tencent")
                   and bar.get("confidence") in ("high","medium"))
        except (KeyError,ValueError,TypeError,OSError,subprocess.CalledProcessError):
            return None,None,"D1_HISTORY_UNAVAILABLE"
    if not valid or not valid_ohlc(bar) or not pos(bar.get("volume")):
        return None,blob,"D1_QUOTE_UNVERIFIED_OR_NO_VOLUME"
    if not pos(row.get("close")) or not pos(bar.get("prev_close")) or abs(bar["prev_close"]-row["close"])>0.001:
        return None,blob,"D_PRICE_BASIS_MISMATCH"
    return bar,blob,None


def score(commit, root=LEDGER, read=read_git):
    latest,ls=read(commit,"data/latest.json")
    require(latest.get("market_status")=="closed","MARKET_NOT_COMPLETED")
    for file in sorted((root/"frozen").glob("*.json")):
        p=json.loads(file.read_bytes())
        day=p["next_trade_date"]
        if latest["trade_date"]<day:
            continue
        out=root/"scored"/file.name
        if out.exists():
            continue
        require(p.get("version")==VERSION and p.get("research_only") is True,"UNKNOWN_LEDGER_VERSION")
        rows=[]
        for row in p["rows"]:
            code=row["code"]
            if code is None:
                rows.append({"code":None,"industry":row["industry"],"status":"NO_SELECTION_OR_INCOMPLETE"})
                continue
            bar,blob,reason=exact_outcome(commit,day,row,latest,ls,read)
            if bar is None:
                rows.append({"code":code,"status":"UNKNOWN","reason":reason,"quote_blob_sha":blob})
                continue
            atr=row.get("atr14")
            gap=abs(bar["open"]-row["close"])
            abnormal=gap/row["close"]>=.05 or (pos(atr) and gap/row["close"]>=.03 and gap/atr>=1)
            scored=[]
            for s in row["scenarios"]:
                scored.append({"index":s["index"],"mode":s["mode"],
                               "price":evaluate(s["zone"],s["mode"],bar,atr,s["stop"]),
                               "risk_subset":evaluate(s["risk_zone"],s["mode"],bar,atr,s["stop"])})
            valid=[s["price"] for s in scored if s["price"] is not None]
            rows.append({"code":code,"status":"SCORED_DAILY_PROXY","quote_blob_sha":blob,
                         "ohlc":{k:bar[k] for k in ("open","high","low","close")},"abnormal_open":abnormal,
                         "all_same":bar["high"]==bar["low"],"scenarios":scored,
                         "primary_touch":next((s["price"]["touch"] for s in scored if s["index"]==0 and s["price"] is not None),None),
                         "any_touch":any(x["touch"] for x in valid) if valid else None,
                         "any_recovery":any(x["recovery_proxy"] for x in valid) if valid else None,
                         "fixed75":evaluate(row["fixed75"],"PULLBACK",bar,atr),
                         "minutes":"UNKNOWN_NOT_COLLECTED","independent_operation":"UNKNOWN"})
        write_once(out,{"version":VERSION,"research_only":True,"trade_date":p["trade_date"],"outcome_date":day,
                        "freeze_blob_sha":sha(file.read_bytes()),"source_commit":commit,"latest_blob_sha":ls,
                        "scored_at":datetime.now(TZ).isoformat(),"rows":rows})
        print("ENTRY_FORWARD_SCORED",p["trade_date"],day,len(rows),out)


def summarize_scores(scores):
    groups={}
    paired=[]
    missing=0
    for row in scores:
        if row.get("status")!="SCORED_DAILY_PROXY":
            if row.get("code") is not None: missing+=1
            continue
        fixed=row.get("fixed75")
        if fixed is not None:
            groups.setdefault("fixed75",[]).append(fixed)
        for s in row["scenarios"]:
            label=("primary" if s["index"]==0 else "alternate")+"_"+s["mode"]
            if s["price"] is not None:
                groups.setdefault(label,[]).append(s["price"])
                if label=="primary_PULLBACK" and fixed is not None:
                    paired.append((s["price"],fixed))
            if s["risk_subset"] is not None:
                groups.setdefault("risk_subset_"+s["mode"],[]).append(s["risk_subset"])
    def metrics(items):
        return {"n":len(items),"touch":sum(x["touch"] for x in items),
                "day_touch":sum(x["day_touch"] for x in items),
                "recovery_proxy":sum(x["recovery_proxy"] for x in items),
                "close_below":sum(x["close_below"] for x in items),
                **{k+"_mean":mean(v) if (v:=[x[k] for x in items if x[k] is not None]) else None
                   for k in ("width_atr","precision","coverage","iou")},
                "stop_known":sum(x["stop_touched"] is not None for x in items),
                "stop_touched":sum(x["stop_touched"] is True for x in items)}
    return {"groups":{k:metrics(v) for k,v in sorted(groups.items())},
            "paired_primary_pullback_vs_fixed75":{"n":len(paired),
              "touch_delta":sum(a["touch"]-b["touch"] for a,b in paired),
              "recovery_delta":sum(a["recovery_proxy"]-b["recovery_proxy"] for a,b in paired),
              "close_below_delta":sum(a["close_below"]-b["close_below"] for a,b in paired)},
            "unknown_quotes":missing}


def summary(root=LEDGER):
    # Latest actually frozen revision per date; keep all original versions on disk.
    by_day={}
    for file in (root/"frozen").glob("*.json"):
        p=json.loads(file.read_bytes())
        if p["trade_date"] not in by_day or p["frozen_at"]>by_day[p["trade_date"]][0]["frozen_at"]:
            by_day[p["trade_date"]]=(p,file)
    priced=0
    matured=0
    unknown=0
    matured_days=0
    all_scores=[]
    by_date={}
    for p,file in sorted(by_day.values(),key=lambda x:x[0]["trade_date"]):
        codes={r["code"] for r in p["rows"] if r["code"] and any(s["zone"] for s in r["scenarios"])}
        priced+=len(codes)
        outcome=root/"scored"/file.name
        if outcome.exists():
            s=json.loads(outcome.read_bytes())
            require(s["freeze_blob_sha"]==sha(file.read_bytes()),"FROZEN_RECORD_CHANGED")
            matured_days+=1
            matured+=sum(r["status"]=="SCORED_DAILY_PROXY" and r["code"] in codes for r in s["rows"])
            unknown+=sum(r["status"]=="UNKNOWN" and r["code"] in codes for r in s["rows"])
            all_scores.extend(s["rows"])
            by_date[p["trade_date"]]=summarize_scores(s["rows"])
    result={"version":VERSION,"published_days":len(by_day),"priced_top1":priced,
            "matured_days":matured_days,"matured_priced_top1":matured,
            "unknown_priced_top1":unknown,
            "pending_priced_top1":priced-matured-unknown,
            "checkpoint_eligible":matured_days>=20 and matured>=30,
            "not_trade_authority":True,"daily_metrics":summarize_scores(all_scores),
            "normal_open_metrics":summarize_scores([r for r in all_scores if r.get("abnormal_open") is False and not r.get("all_same")]),
            "by_date":by_date}
    print(json.dumps(result,ensure_ascii=False,allow_nan=False))
    return result

if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("mode",choices=["freeze","score","summary"])
    parser.add_argument("--source-commit")
    args=parser.parse_args()
    if args.mode=="freeze": freeze(args.source_commit)
    elif args.mode=="score": score(args.source_commit)
    summary()
