"""Isolated historical replay of incremental financial hard filter. No publication."""
import json
import math
import sys
from pathlib import Path
from unittest.mock import patch
import prepare_trend_buy_candidates as admission
import trend_buy_prescreen_core as pre
import build_trend_buy_manual_research as scanner

def num(x):
    return isinstance(x,(float,int)) and not isinstance(x,bool) and math.isfinite(x)

def extra_reason(c):
    rev, profit = c.get("revenue_yoy"), c.get("deduct_net_profit_yoy")
    if num(rev) and rev < -30:
        return "REVENUE_SEVERE"
    if num(profit) and profit < -70:
        return "CORE_PROFIT_SEVERE"
    if num(rev) and num(profit) and rev < -15 and profit < -30:
        return "JOINT_DETERIORATION"
    return None

def test_boundaries():
    for r,p,expected in [
        (-30,0,None),(-30.01,0,"REVENUE_SEVERE"),
        (0,-70,None),(0,-70.01,"CORE_PROFIT_SEVERE"),
        (-15,-40,None),(-16,-30,None),(-15.01,-30.01,"JOINT_DETERIORATION"),
        (0,None,None),(-31,None,"REVENUE_SEVERE"),(-20,None,None),
        (30,-100,"CORE_PROFIT_SEVERE"),(0,float("nan"),None),
        (0,False,None)]:
        assert extra_reason({"revenue_yoy":r,"deduct_net_profit_yoy":p})==expected,(r,p)
    assert scanner.hard_reason({"name":"ST测试"})=="ST_OR_DELISTING"

def run():
    test_boundaries()
    root=Path.cwd()
    frozen=admission.read(root/"research/trend_buy_candidates/latest.json")
    day=frozen["trade_date"]
    finance=admission.read(root/"data/research/core_profit_refresh_latest.json")
    admission.validate_financial_source(finance,day)
    original=scanner.hard_reason
    captured={}
    removed={}
    missing=set()
    actual_rank=pre.rank_entry_first
    def capture(entries,*args,**kwargs):
        result=actual_rank(entries,*args,**kwargs)
        if entries:
            captured[entries[0]["industry_code"]]=[e["code"] for e in entries]
        return result
    with patch.object(pre,"rank_entry_first",capture):
        A=admission.prepare(root)
    assert A["trade_date"]==day and A["industries"]==frozen["industries"] and A["source"]==frozen["source"],"BASELINE_MISMATCH"
    scopeA=dict(captured)
    captured.clear()
    def stricter(c):
        fail=original(c)
        if fail:
            return fail
        overlay,_=admission.validated_core_patch(c,finance["records"].get(c["code"]),day)
        row={**c,**overlay}
        if not num(row.get("deduct_net_profit_yoy")):
            missing.add(c["code"])
        fail=extra_reason(row)
        if fail:
            removed[c["code"]]={"name":c["name"],"reason":fail,"revenue":row.get("revenue_yoy"),"core_profit":row.get("deduct_net_profit_yoy")}
        return fail
    with patch.object(scanner,"hard_reason",stricter), patch.object(pre,"rank_entry_first",capture):
        B=admission.prepare(root)
    assert set(g["industry_code"] for g in A["industries"])==set(g["industry_code"] for g in B["industries"]),"GROUP_SCOPE_CHANGED"
    by={g["industry_code"]:g for g in B["industries"]}
    groups=[]
    for a in A["industries"]:
        k=a["industry_code"]
        b=by[k]
        aa,bb=a["selected_codes"],b["selected_codes"]
        excluded=[c for c in scopeA[k] if c in removed]
        assert set(captured[k])==set(scopeA[k])-set(excluded),"UNIVERSE_DIFF"
        assert len(bb)<=5 and not set(bb)&set(removed) and len(bb)==len(set(bb))
        groups.append({"industry":k,"A":aa,"B":bb,"scope":len(scopeA[k]),"new_scope":len(captured[k]),"removed":{c:removed[c] for c in excluded},"missing_core":[c for c in scopeA[k] if c in missing],"changed":set(aa)!=set(bb)})
    print("FINANCIAL_REGRESSION "+json.dumps({"day":day,"boundary_tests":14,"baseline":"EXACT","groups":groups},ensure_ascii=False,allow_nan=False),flush=True)

if __name__=="__main__":
    run()
