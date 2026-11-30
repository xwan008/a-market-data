"""Independent auxiliary evidence checks. No trading decisions or synthetic data."""
import datetime as dt
import math
import re
from io import StringIO
import on_demand_market_probe as p

FLOW_KEYS=("main_net","small_net","mid_net","large_net","super_net")

def flow_evidence(minute, flow, anchor, units):
    """Compare cumulative hypothesis against aligned turnover and same-source live totals.
    No unconditional promotion: close reconciliation remains a separate acceptance test.
    """
    out={"status":"UNVERIFIED","comparable_intervals":0,"raw_bound_failures":0,
         "delta_bound_failures":0,"anchor_checked":False,"anchor_matches":False,
         "windows":{},"asof":None}
    if not units or minute.get("quality")!="LIVE" or flow.get("quality")!="LIVE":
        return out
    if minute.get("missing_minutes") or flow.get("missing_minutes"):
        return out
    mp={x["time"]:x for x in minute.get("points",[])}
    fp={x["time"][11:16].replace(":",""):x for x in flow.get("points",[])}
    labels=sorted(set(mp)&set(fp))
    if len(labels)<21:
        return out
    def clock(label):
        return dt.datetime.strptime(label,"%H%M")
    def interval(a,b):
        return (clock(b)-clock(a)).total_seconds()/60
    def amount(a,b):
        return mp[b]["cumulative_amount_raw"]-mp[a]["cumulative_amount_raw"]
    for a,b in zip(labels,labels[1:]):
        if interval(a,b)!=1:
            continue
        value=amount(a,b)
        if value<=0:
            continue
        out["comparable_intervals"]+=1
        bound=value*1.05
        out["raw_bound_failures"]+=abs(fp[b]["main_net"])>bound
        out["delta_bound_failures"]+=any(abs(fp[b][k]-fp[a][k])>bound for k in FLOW_KEYS)
    end=labels[-1]
    out["asof"]=fp[end]["time"]
    n=out["comparable_intervals"]
    if n<20 or out["raw_bound_failures"]<max(3,n*.1) or out["delta_bound_failures"]>max(1,n*.02):
        return out
    out["status"]="CUMULATIVE_SUPPORTED"
    try:
        stamp=dt.datetime.fromisoformat(anchor["quote_at"])
        fstamp=dt.datetime.fromisoformat(fp[end]["time"])
        age=(stamp-fstamp).total_seconds()
        av=anchor["amount_cny"]
        mv=mp[end]["cumulative_amount_raw"]
        change=av-mv
        # The anchor can be slightly later; use the additional turnover as a physical bound.
        if anchor.get("quality")=="LIVE" and 0<=age<=60 and av>0 and change>=0:
            out["anchor_checked"]=True
            bound=change+max(100,0.002*av)
            out["anchor_matches"]=all(abs(anchor[k]-fp[end][k])<=bound for k in FLOW_KEYS)
    except (ValueError,TypeError,KeyError):
        pass
    if not out["anchor_matches"]:
        return out
    out["status"]="LIVE_CROSSCHECKED_CANDIDATE"
    # Still candidate until an independent completed-session replay reconciles endpoint semantics.
    for n in (5,15):
        start=(clock(end)-dt.timedelta(minutes=n)).strftime("%H%M")
        seq=[(clock(start)+dt.timedelta(minutes=i)).strftime("%H%M") for i in range(n+1)]
        if not all(t in mp and t in fp for t in seq):
            continue
        if start<"1300"<=end:
            continue
        total=amount(start,end)
        if total<=0:
            continue
        delta={k:fp[end][k]-fp[start][k] for k in FLOW_KEYS}
        if any(abs(v)>total*1.05 for v in delta.values()):
            continue
        if any(amount(a,b)<=0 or any(abs(fp[b][k]-fp[a][k])>amount(a,b)*1.05 for k in FLOW_KEYS)
               for a,b in zip(seq,seq[1:])):
            continue
        out["windows"][str(n)]={"net_cny_candidate":delta,"turnover_cny":total,
                                "main_net_pct_candidate":100*delta["main_net"]/total,
                                "start":fp[start]["time"],"end":fp[end]["time"]}
    return out

def parse_activity(html, received):
    """Legu describes its scope as Shanghai/Shenzhen; never relabel it as all A."""
    import pandas as pd
    from bs4 import BeautifulSoup
    frame=pd.read_html(StringIO(html))[0]
    values={}
    names={"上涨":"up","下跌":"down","平盘":"flat","停牌":"suspended",
           "涨停":"limit_up","跌停":"limit_down"}
    for i in range(0,min(frame.shape[1]-1,6),2):
        for name,value in zip(frame.iloc[:,i],frame.iloc[:,i+1]):
            key=names.get(str(name).strip())
            if key:
                num=float(str(value).replace(",",""))
                if not math.isfinite(num) or num<0 or not num.is_integer():
                    raise ValueError("ACTIVITY_COUNT_INVALID")
                if key in values and values[key]!=int(num):
                    raise ValueError("ACTIVITY_DUPLICATE")
                values[key]=int(num)
    if set(values)!=set(names.values()) or sum(values[k] for k in ("up","down","flat","suspended"))<3000:
        raise ValueError("ACTIVITY_COVERAGE_INVALID")
    if values["limit_up"]>values["up"] or values["limit_down"]>values["down"]:
        raise ValueError("ACTIVITY_COUNT_CONFLICT")
    meta=BeautifulSoup(html,"lxml").find("div",class_="market-activity-meta")
    match=re.search(r"\d{4}-\d{2}-\d{2}\s+\d{2}:\d{2}:\d{2}",meta.get_text(" ",strip=True) if meta else "")
    if not match:
        raise ValueError("ACTIVITY_TIME_UNVERIFIED")
    stamp=dt.datetime.fromisoformat(match.group()).replace(tzinfo=p.TZ)
    return {"source":"legulegu","scope":"provider_shanghai_shenzhen_scope_not_all_A_verified",
            "quote_at":stamp.isoformat(),"received_at":received.isoformat(),
            "quality":p.classify(stamp,received),"counts":values,
            "coverage_verified":False}

def market_activity():
    html,received=p.get("https://legulegu.com/stockdata/market-activity",referer="https://legulegu.com/")
    return parse_activity(html,received)
