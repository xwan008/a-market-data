"""Read-only live check of the actual industry discovery and member resolver."""
import json
import time
import intraday_focus_trial as f

CASES={
    "印制电路板":["sh603920","sh603386","sz000823","sz002913","sz002815"],
    "通信线缆及配套":["sh600105","sh601869","sh600487","sz000070","sz002491"],
    "铜":["sh601899"],
    "炼油化工":["sz000698"],
}

def emit(kind,**fields):
    print("BOARD_PROBE",json.dumps({"kind":kind,**fields},ensure_ascii=False),flush=True)

def main():
    start=time.monotonic()
    codes={}
    for name,samples in CASES.items():
        try:
            code=f.discover_board_code(name)
            if not code:
                emit("mapping",name=name,status="UNRESOLVED")
                continue
            members=f.board_members(code)
            codes[name]=code
            emit("mapping",name=name,code=code,member_count=len(members),
                 matched=[x for x in samples if x in members],
                 missing=[x for x in samples if x not in members])
        except Exception as e:
            emit("mapping",name=name,error=type(e).__name__+":"+str(e)[:100])
    if codes:
        try:
            d,t=f.east_request("ulist.np/get",{"secids":",".join("90."+c for c in codes.values()),
                 "fltt":2,"fields":"f12,f14,f3,f6,f62,f104,f105,f124"})
            items=d.get("diff") or []
            if isinstance(items,dict): items=list(items.values())
            for x in items:
                name=x.get("f14")
                stamp=f.provider_stamp(x.get("f124"))
                emit("quote",name=name,code=x.get("f12"),identity=codes.get(name)==x.get("f12"),
                     quality=f.p.classify(stamp,t),quote_at=stamp.isoformat(),received_at=t.isoformat(),change_pct=x.get("f3"))
        except Exception as e:
            emit("quote",error=type(e).__name__+":"+str(e)[:100])
    emit("elapsed",seconds=round(time.monotonic()-start,2))

if __name__=="__main__":
    main()
