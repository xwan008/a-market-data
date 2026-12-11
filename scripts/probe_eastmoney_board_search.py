"""Read-only live check of the actual industry discovery and member resolver."""
import json
import time
import intraday_focus_collector as f

CASES={
    "印制电路板":["sh603920","sh603386","sz000823","sz002913","sz002815"],
    "通信线缆及配套":["sh600105","sh601869","sh600487","sz000070","sz002491"],
    "铜":["sh601899"],
    "炼油化工":["sz000698"],
}

def emit(kind,**fields):
    print("BOARD_PROBE",json.dumps({"kind":kind,**fields},ensure_ascii=False),flush=True)

def probe_tencent_fallback():
    # Invoke the real production fallback with explicitly unresolved public samples.
    # No primary failure is claimed: it is a controlled fault-injection condition.
    cases={samples[0]:name for name,samples in CASES.items()}
    cases["sh600460"]="分立器件"
    related={sym:{"taxonomy":"UNRESOLVED","data":None,"status":"UNRESOLVED"} for sym in cases}
    start=f.p.now()
    result=f.fill_tencent_board_fallback(related,cases,start.date().isoformat())
    end=f.p.now()
    emit("tencent_fallback",controlled_primary_failure=True,started_at=start.isoformat(),
         finished_at=end.isoformat(),production_write=False,result=result,related=related)
    for row in related.values():
        if row["status"]!="UNRESOLVED":
            assert row["status"]=="PROXY_ONLY" and row["data"]["source"]=="tencent"
            assert row["data"]["sw_level"] in (1,2) and row["data"]["quality"]=="LIVE"

def main():
    start=time.monotonic()
    probe_tencent_fallback()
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
            for name,row in f.direct_board_quotes(codes).items():
                emit("quote",name=name,code=row["board_code"],quality=row["quality"],
                     quote_at=row["quote_at"],change_pct=row["change_pct_candidate"])
        except Exception as e:
            emit("quote",error=type(e).__name__+":"+str(e)[:100])
    emit("elapsed",seconds=round(time.monotonic()-start,2))

if __name__=="__main__":
    main()
