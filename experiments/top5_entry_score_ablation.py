"""Research-only single-variable TOP5 ablation, frozen inputs and production baseline."""
import argparse, copy, json, sys
from pathlib import Path
from statistics import mean
from unittest.mock import patch
import prepare_trend_buy_candidates as admission
import trend_buy_prescreen_core as pre

ROOT=Path(__file__).resolve().parents[1]
WEIGHTS={"B_exact":(20/35,15/35),"C_57_43":(.57,.43),"D_60_40":(.60,.40),"E_55_45":(.55,.45)}
SESSIONS=["2026-11-16","2026-11-17","2026-11-18","2026-11-19","2026-11-20","2026-11-23","2026-11-24","2026-11-25","2026-11-26","2026-11-27","2026-11-30"]

def run(outcome_root):
    captured={}
    original=pre.rank_entry_first
    def observe(entries,*a,**kw):
        result=original(entries,*a,**kw)
        if entries:
            c=entries[0]["industry_code"]
            if c in captured or any(e["industry_code"]!=c for e in entries):
                raise ValueError("SCOPE_CONFLICT")
            captured[c]=copy.deepcopy(entries)
        return result
    with patch.object(pre,"rank_entry_first",observe):
        baseline=admission.prepare(ROOT)
    frozen=admission.read(ROOT/"research/trend_buy_candidates/latest.json")
    if (baseline["trade_date"]!=frozen["trade_date"] or
        baseline["source"]!=frozen["source"] or
        baseline["industries"]!=frozen["industries"]):
        raise ValueError("BASELINE_NOT_REPRODUCED")
    day=baseline["trade_date"]
    future=SESSIONS[SESSIONS.index(day)+1:][:5]
    cache={}
    snapshots={}
    for d in [day]+future:
        p=outcome_root/"validation"/"prices"/(d+".json")
        snapshots[d]=json.loads(p.read_text()).get("stocks",{}) if p.exists() else {}
    groups=[]
    for g in baseline["industries"]:
        code=g["industry_code"]
        entries=captured[code]
        original_codes=g["selected_codes"]
        def rank(weights=None):
            def score(e):
                return e["entry_channel_score"] if weights is None else round(
                    weights[0]*e["price_structure_score"]+weights[1]*e["fundamental_score"],6)
            a=sorted((e for e in entries if e["entry_channel_eligible"]),
                key=lambda e:(-score(e),-e["leader_channel_score"],e["code"]))
            b=sorted((e for e in entries if not e["entry_channel_eligible"]),
                key=lambda e:(-e["leader_channel_score"],e["code"]))
            return [e["code"] for e in (a+b)[:5]]
        if rank()!=original_codes:
            raise ValueError("RANK_BASELINE_MISMATCH:"+code)
        rosters={"A_original":original_codes,**{k:rank(w) for k,w in WEIGHTS.items()}}
        union=set(c for r in rosters.values() for c in r)
        by={e["code"]:e for e in entries}
        path={}
        gaps={}
        sources={}
        for c in union:
            base=by[c]["asof_price"]
            h=pre.history_for(outcome_root,c,cache).get("history") or []
            hh={r["date"]:r["close"] for r in h if pre.positive(r.get("close"))}
            snap=snapshots[day].get(c,{})
            # Use a single consistent series for the full path; do not mix daily sources.
            for kind,series in (
                ("validation_snapshots",{d:snapshots[d].get(c,{}).get("close") for d in [day]+future}),
                ("current_history_shards",{d:hh.get(d) for d in [day]+future})):
                if pre.positive(series[day]) and abs(series[day]-base)<.0051:
                    n=0
                    for d in future:
                        if not pre.positive(series[d]): break
                        n+=1
                    prior=path.get(c,[])
                    if n>len(prior) or (c not in path and n==0):
                        path[c]=[100*(series[d]/series[day]-1) for d in future[:n]]
                        sources[c]=kind
            if len(path.get(c,[]))<len(future):
                gaps[c]={"available":len(path.get(c,[])),"expected":len(future)}
        outcomes={}
        for n in (1,3,5):
            if len(future)<n:
                outcomes[str(n)]={"status":"NOT_MATURE"}
                continue
            missing=sorted(c for c in union if len(path.get(c,[]))<n)
            if missing:
                outcomes[str(n)]={"status":"MISSING_PRICE","codes":missing}
                continue
            ret={k:mean(path[c][n-1] for c in cs) for k,cs in rosters.items()}
            outcomes[str(n)]={"status":"OBSERVED","mean_pct":ret,
                 "delta_pp":{k:v-ret["A_original"] for k,v in ret.items() if k!="A_original"}}
        groups.append({"industry":code,"eligible":len(entries),"rosters":rosters,
            "outcomes":outcomes,"price_sources":sources,"gaps":gaps,
            "peer_scores":[{k:e[k] for k in ("code","entry_channel_eligible","entry_reference_score","price_structure_score","fundamental_score","leader_channel_score","entry_channel_score")} for e in entries]})
    return {"date":day,"baseline_verified":True,"groups":groups,"price_basis":"frozen signal close to matching stored future close; no fees; not trading PnL"}

if __name__=="__main__":
    p=argparse.ArgumentParser()
    p.add_argument("--outcome-root",type=Path,required=True)
    p.add_argument("--output",type=Path,required=True)
    a=p.parse_args()
    result=run(a.outcome_root)
    a.output.write_text(json.dumps(result,ensure_ascii=False,indent=2,allow_nan=False))
    print("ABLATION_RESULT",json.dumps({**result,"groups":[{k:v for k,v in g.items() if k!="peer_scores"} for g in result["groups"]]},ensure_ascii=False),flush=True)
