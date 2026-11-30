"""Read-only diagnostic: existing Eastmoney API, no production snapshot, no private data."""
import json
import intraday_focus_trial as f

TARGETS={
    "BK1340":("印制电路板",["603920","603386","000823","002913","002815"]),
    "BK1592":("通信线缆及配套",["600105","601869","600487","000070","002491"]),
    "BK0459":("元件",[]),
    "BK0448":("通信设备",[]),
}
def emit(**kw):
    print(json.dumps(kw,ensure_ascii=False),flush=True)

def rows(d):
    x=d.get("diff")
    if isinstance(x,dict): x=list(x.values())
    if not isinstance(x,list): raise ValueError("DIFF_SCHEMA")
    return x

def probe_quotes():
    try:
        d,t=f.east_request("ulist.np/get",{"secids":",".join("90."+k for k in TARGETS),"fltt":2,"fields":"f12,f14,f2,f3,f6,f62,f104,f105,f124"})
        for x in rows(d):
            code=x.get("f12")
            try:
                stamp=f.provider_stamp(x.get("f124"))
                emit(kind="quote",code=code,identity=code in TARGETS and x.get("f14")==TARGETS[code][0],
                     name=x.get("f14"),quality=f.p.classify(stamp,t),quote_at=stamp.isoformat(),received_at=t.isoformat(),fields=x)
            except Exception as e: emit(kind="quote",code=code,error=str(e)[:100])
    except Exception as e: emit(kind="quotes",error=type(e).__name__+":"+str(e)[:120])

def probe_members(code,wanted):
    found={}
    try:
        total=None
        for page in range(1,6):
            d,t=f.east_request("clist/get",{"pn":page,"pz":100,"po":1,"np":1,"fltt":2,"fid":"f12","fs":"b:"+code,"fields":"f12,f13,f14"})
            total=int(d["total"])
            prior=len(found)
            for x in rows(d):
                found[str(x["f12"])]=x.get("f14")
            if len(found)>=total or len(found)==prior: break
        emit(kind="members",code=code,total=total,received=len(found),complete=len(found)==total,
             matched={x:found.get(x) for x in wanted if x in found},missing=[x for x in wanted if x not in found])
    except Exception as e: emit(kind="members",code=code,error=type(e).__name__+":"+str(e)[:120],partial=len(found))

def probe_catalog():
    try:
        catalog=f.board_quotes()
        emit(kind="catalog",count=len(catalog),matches={name:catalog.get(name) for name,_ in TARGETS.values()})
    except Exception as e: emit(kind="catalog",error=type(e).__name__+":"+str(e)[:120])

if __name__=="__main__":
    probe_quotes()
    for code,(name,wanted) in TARGETS.items():
        if wanted: probe_members(code,wanted)
    probe_catalog()
