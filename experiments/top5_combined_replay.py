"""Four-arm read-only production replay. Each arm runs in a fresh interpreter."""
import argparse, json
from pathlib import Path
from statistics import mean
from unittest.mock import patch
import prepare_trend_buy_candidates as admission
import trend_buy_prescreen_core as pre
ROOT=Path(__file__).resolve().parents[1]
SESSIONS=["2026-11-16","2026-11-17","2026-11-18","2026-11-19","2026-11-20","2026-11-23","2026-11-24","2026-11-25","2026-11-26","2026-11-27","2026-11-30"]
ARMS=["A_original","B_finance","C_rank","D_combined"]
def capture(arm, output):
    entries={}
    original=pre.rank_entry_first
    def observe(es,*a,**kw):
        result=original(es,*a,**kw)
        if es:
            k=es[0]["industry_code"]
            assert k not in entries and all(e["industry_code"]==k for e in es)
            entries[k]={e["code"]:e["asof_price"] for e in es}
        return result
    with patch.object(pre,"rank_entry_first",observe):
        data=admission.prepare(ROOT)
    admission.validate_admission(ROOT,data)
    frozen=admission.read(ROOT/"research/trend_buy_candidates/latest.json")
    assert data["trade_date"]==frozen["trade_date"] and data["source"]==frozen["source"],"SOURCE_MISMATCH"
    if arm=="A_original":
        assert data["industries"]==frozen["industries"],"BASELINE_NOT_REPRODUCED"
    groups={}
    for g in data["industries"]:
        k=g["industry_code"]
        roster=g["selected_codes"]
        pool=entries.get(k,{})
        assert len(roster)<=5 and len(set(roster))==len(roster) and set(roster)<=set(pool)
        groups[k]={"roster":roster,"pool":pool,"hard_eligible":g["source_hard_eligible_count"],"reason":g["reason"]}
    output.write_text(json.dumps({"arm":arm,"date":data["trade_date"],"groups":groups},allow_nan=False))
def evaluate(work, outcome_root, output):
    data={a:json.loads((work/(a+".json")).read_text()) for a in ARMS}
    day=data[ARMS[0]]["date"]
    assert all(v["date"]==day for v in data.values())
    groups=data[ARMS[0]]["groups"]
    assert all(set(v["groups"])==set(groups) for v in data.values()),"GROUP_SCOPE_CHANGED"
    future=SESSIONS[SESSIONS.index(day)+1:][:5]
    snapshots={}
    for d in [day]+future:
        p=outcome_root/"validation"/"prices"/(d+".json")
        snapshots[d]=json.loads(p.read_text()).get("stocks",{}) if p.exists() else {}
    cache={}
    report=[]
    for k in groups:
        arms={a:data[a]["groups"][k] for a in ARMS}
        base=arms["A_original"]["pool"]
        assert arms["C_rank"]["pool"]==base
        assert arms["B_finance"]["pool"]==arms["D_combined"]["pool"]
        assert set(arms["D_combined"]["pool"])<=set(base)
        assert all(base[c]==p for c,p in arms["D_combined"]["pool"].items())
        rosters={a:g["roster"] for a,g in arms.items()}
        union=set(c for cs in rosters.values() for c in cs)
        path={}
        sources={}
        for c in union:
            h=pre.history_for(outcome_root,c,cache).get("history") or []
            hh={r["date"]:r["close"] for r in h if pre.positive(r.get("close"))}
            for kind,series in (("validation_snapshots",{d:snapshots[d].get(c,{}).get("close") for d in [day]+future}),("current_history_shards",{d:hh.get(d) for d in [day]+future})):
                if pre.positive(series[day]) and abs(series[day]-base[c])<.0051:
                    n=0
                    for d in future:
                        if not pre.positive(series[d]): break
                        n+=1
                    if n>len(path.get(c,[])) or c not in path:
                        path[c]=[100*(series[d]/series[day]-1) for d in future[:n]]
                        sources[c]=kind
        outcomes={}
        for n in (1,3,5):
            if len(future)<n:
                outcomes[str(n)]={"status":"NOT_MATURE"}
                continue
            missing=sorted(c for c in union if len(path.get(c,[]))<n)
            if missing:
                outcomes[str(n)]={"status":"MISSING_PRICE","codes":missing}
                continue
            if not all(rosters.values()):
                outcomes[str(n)]={"status":"EMPTY_ROSTER","empty":[a for a,cs in rosters.items() if not cs]}
                continue
            ret={a:mean(path[c][n-1] for c in cs) for a,cs in rosters.items()}
            outcomes[str(n)]={"status":"OBSERVED","mean_pct":ret,"delta_pp":{a:ret[a]-ret["A_original"] for a in ARMS[1:]}}
        report.append({"industry":k,"scope":{a:len(g["pool"]) for a,g in arms.items()},"removed":sorted(set(base)-set(arms["D_combined"]["pool"])),"rosters":rosters,"outcomes":outcomes,"price_sources":sources})
    result={"date":day,"baseline_verified":True,"groups":report,"basis":"equal weighted close-to-close candidate returns, no costs; not trading returns"}
    output.write_text(json.dumps(result,ensure_ascii=False,allow_nan=False))
    print("COMBINED_RESULT",json.dumps(result,ensure_ascii=False,allow_nan=False),flush=True)
if __name__=="__main__":
    p=argparse.ArgumentParser()
    p.add_argument("--arm",choices=ARMS)
    p.add_argument("--output",type=Path,required=True)
    p.add_argument("--work",type=Path)
    p.add_argument("--outcome-root",type=Path)
    a=p.parse_args()
    if a.arm: capture(a.arm,a.output)
    else: evaluate(a.work,a.outcome_root,a.output)
